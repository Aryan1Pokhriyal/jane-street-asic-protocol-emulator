"""Cycle-accurate Python golden model of the PEMU core (pemu_core.v).

step(ports) models ONE rising clock edge. 'ports' is a dict with the core's
input values sampled just before the edge:
  rst_n enable sm_reset clkdiv pincfg0 pincfg1 wrap imem_we imem_waddr imem_wdata
  host_tx_push host_tx_din host_rx_pop in_vec
It is written independently from the RTL (from the ISA description), so
disagreements between the two point at a bug in one of them.
"""
import random
from collections import Counter

M16 = 0xFFFF


def lowmask(n):
    return M16 if n >= 16 else (1 << n) - 1


def rotl16(v, b):
    return ((v << b) | (v >> (16 - b))) & M16


def rotr16(v, b):
    return ((v >> b) | (v << (16 - b))) & M16


def bitrev(v):
    return int(format(v & M16, "016b")[::-1], 2)


def pin_merge(cur, data, base, cnt):
    m = rotl16(lowmask(cnt), base)
    d = rotl16(data & M16, base)
    return (cur & ~m & M16) | (d & m)


class PemuModel:
    DEPTH = 4

    def __init__(self):
        self.imem = [0] * 32
        self.cov = Counter()
        self.reset_state()
        self.tx, self.rx = [], []

    def reset_state(self):
        self.pc = 0
        self.x = self.y = self.isr = self.osr = 0
        self.isr_cnt = 0
        self.osr_cnt = 16
        self.delay = 0
        self.divcnt = 0
        self.pin_state = 0xFFFF
        self.pin_dir = 0

    # flags (pre-edge)
    @property
    def tx_empty(self): return not self.tx
    @property
    def tx_full(self): return len(self.tx) == self.DEPTH
    @property
    def rx_empty(self): return not self.rx
    @property
    def rx_full(self): return len(self.rx) == self.DEPTH

    def step(self, p):
        imem_old = list(self.imem)
        if p["imem_we"]:
            self.imem[p["imem_waddr"] & 31] = p["imem_wdata"] & M16

        if (not p["rst_n"]) or p["sm_reset"]:
            self.reset_state()
            self.tx, self.rx = [], []
            return

        instr = imem_old[self.pc]
        op, dly, arg = instr >> 13, (instr >> 8) & 31, instr & 255
        f_hi, f_lo = arg >> 5, arg & 31
        nbits = 16 if f_lo == 0 else f_lo

        pcfg0, pcfg1 = p["pincfg0"], p["pincfg1"]
        out_base, out_cnt = pcfg0 & 15, (pcfg0 >> 4) & 31
        set_base, set_cnt = (pcfg0 >> 9) & 15, (pcfg0 >> 13) & 7
        in_base, jmp_pin = pcfg1 & 15, (pcfg1 >> 4) & 15
        osr_right, isr_right = (pcfg1 >> 8) & 1, (pcfg1 >> 9) & 1
        wrap_bot, wrap_top = p["wrap"] & 31, (p["wrap"] >> 5) & 31
        in_vec = p["in_vec"] & M16
        pins_in = rotr16(in_vec, in_base)

        enable = p["enable"]
        tick = bool(enable) and self.divcnt == p["clkdiv"]
        execute = tick and self.delay == 0

        # pre-edge FIFO flags
        txe, txf, rxe, rxf = self.tx_empty, self.tx_full, self.rx_empty, self.rx_full
        tx_dout = self.tx[0] if self.tx else 0
        is_pp = execute and op == 4
        push_nop = bool((arg >> 6) & 1) and self.isr_cnt < 16
        pull_nop = bool((arg >> 6) & 1) and self.osr_cnt < 16
        rx_push = is_pp and not (arg >> 7) & 1 and not push_nop
        tx_pop = is_pp and (arg >> 7) & 1 and not pull_nop
        isr_pre = self.isr

        # next-state (start from current)
        n = dict(pc=self.pc, x=self.x, y=self.y, isr=self.isr, osr=self.osr,
                 isr_cnt=self.isr_cnt, osr_cnt=self.osr_cnt, delay=self.delay,
                 pin_state=self.pin_state, pin_dir=self.pin_dir)

        if not enable:
            n_divcnt = 0
        else:
            n_divcnt = 0 if self.divcnt == p["clkdiv"] else (self.divcnt + 1) & M16
            if tick and self.delay != 0:
                n["delay"] = self.delay - 1
            if execute:
                self.cov[(op, f_hi if op in (0, 3, 5, 6) else ((arg >> 5) & 7 if op == 4 else 0))] += 1
                stall = False
                pc_inc = wrap_bot if self.pc == wrap_top else (self.pc + 1) & 31
                npc = pc_inc
                if op == 0:
                    taken = [True, self.x == 0, self.x != 0, self.y == 0, self.y != 0,
                             self.x != self.y, bool((in_vec >> jmp_pin) & 1),
                             self.osr_cnt < 16][f_hi]
                    if f_hi == 2: n["x"] = (self.x - 1) & M16
                    if f_hi == 4: n["y"] = (self.y - 1) & M16
                    self.cov[("corner", "jmp_taken" if taken else "jmp_not_taken", f_hi)] += 1
                    if taken: npc = f_lo
                elif op == 1:
                    if ((in_vec >> (arg & 15)) & 1) != (arg >> 7):
                        stall = True
                        self.cov[("corner", "wait_stall")] += 1
                    else:
                        self.cov[("corner", "wait_pass")] += 1
                elif op == 2:
                    src = {0: pins_in, 1: self.x, 2: self.y, 7: self.osr}.get(f_hi, 0)
                    d = src & lowmask(nbits)
                    if isr_right:
                        n["isr"] = ((self.isr >> nbits) | (d << (16 - nbits))) & M16
                    else:
                        n["isr"] = ((self.isr << nbits) | d) & M16
                    n["isr_cnt"] = min(self.isr_cnt + nbits, 16)
                elif op == 3:
                    if osr_right:
                        od = self.osr & lowmask(nbits)
                        n["osr"] = self.osr >> nbits
                    else:
                        od = self.osr >> (16 - nbits)
                        n["osr"] = (self.osr << nbits) & M16
                    n["osr_cnt"] = min(self.osr_cnt + nbits, 16)
                    out_n = min(nbits, out_cnt)
                    if f_hi == 0: n["pin_state"] = pin_merge(self.pin_state, od, out_base, out_n)
                    elif f_hi == 1: n["x"] = od
                    elif f_hi == 2: n["y"] = od
                    elif f_hi == 4: n["pin_dir"] = pin_merge(self.pin_dir, od, out_base, out_n)
                    elif f_hi == 5: npc = od & 31
                    elif f_hi == 6:
                        n["isr"] = od
                        n["isr_cnt"] = nbits
                elif op == 4:
                    if not (arg >> 7) & 1:      # PUSH
                        if push_nop:
                            self.cov[("corner", "push_iffull_nop")] += 1
                        elif (not rxf) or (not (arg >> 5) & 1):
                            n["isr"], n["isr_cnt"] = 0, 0
                            self.cov[("corner", "push_ok" if not rxf else "push_noblock_full_discard")] += 1
                        else:
                            stall = True
                            self.cov[("corner", "push_block_stall")] += 1
                    else:                       # PULL
                        if pull_nop:
                            self.cov[("corner", "pull_ifempty_nop")] += 1
                        elif not txe:
                            n["osr"], n["osr_cnt"] = tx_dout, 0
                            self.cov[("corner", "pull_ok")] += 1
                        elif not (arg >> 5) & 1:
                            n["osr"], n["osr_cnt"] = self.x, 0
                            self.cov[("corner", "pull_noblock_empty_copies_x" if self.x != self.y else "pull_noblock_empty_x_eq_y")] += 1
                        else:
                            stall = True
                            self.cov[("corner", "pull_block_stall")] += 1
                elif op == 5:
                    s = f_lo & 7
                    status = (int(rxf) << 3) | (int(rxe) << 2) | (int(txf) << 1) | int(txe)
                    src = {0: pins_in, 1: self.x, 2: self.y, 4: status,
                           5: self.isr, 6: self.osr}.get(s, 0)
                    mop = (f_lo >> 3) & 3
                    val = (~src & M16) if mop == 1 else (bitrev(src) if mop == 2 else src)
                    if f_hi == 0: n["pin_state"] = pin_merge(self.pin_state, val, out_base, out_cnt)
                    elif f_hi == 1: n["x"] = val
                    elif f_hi == 2: n["y"] = val
                    elif f_hi == 3: n["pin_dir"] = pin_merge(self.pin_dir, val, out_base, out_cnt)
                    elif f_hi == 4: npc = val & 31
                    elif f_hi == 5: n["isr"], n["isr_cnt"] = val, 0
                    elif f_hi == 6: n["osr"], n["osr_cnt"] = val, 0
                elif op == 6:
                    if f_hi == 0: n["pin_state"] = pin_merge(self.pin_state, f_lo, set_base, set_cnt)
                    elif f_hi == 1: n["x"] = f_lo
                    elif f_hi == 2: n["y"] = f_lo
                    elif f_hi == 4: n["pin_dir"] = pin_merge(self.pin_dir, f_lo, set_base, set_cnt)
                if not stall:
                    n["pc"], n["delay"] = npc, dly

        # FIFOs (decisions use pre-edge flags)
        if p["host_tx_push"] and not txf:
            self.tx.append(p["host_tx_din"] & M16)
        if tx_pop and not txe:
            self.tx.pop(0)
        if rx_push and not rxf:
            self.rx.append(isr_pre)
        if p["host_rx_pop"] and not rxe:
            self.rx.pop(0)

        for k, v in n.items():
            setattr(self, k, v)
        self.divcnt = n_divcnt


def random_instr(rng):
    """A random *legal* instruction word (valid per the ISA description)."""
    op = rng.choices(range(8), weights=[14, 8, 12, 14, 18, 14, 14, 1])[0]
    dly = rng.choice([0, 0, 0, 0, 1, 2, 3, 7, 31])
    if op == 0:
        arg = (rng.randrange(8) << 5) | rng.randrange(32)
    elif op == 1:
        arg = (rng.randrange(2) << 7) | rng.randrange(16)
    elif op == 2:
        arg = (rng.choice([0, 1, 2, 3, 7]) << 5) | rng.randrange(17)
    elif op == 3:
        arg = (rng.randrange(7) << 5) | rng.randrange(17)
    elif op == 4:
        arg = (rng.randrange(2) << 7) | (rng.randrange(2) << 6) | ((1 if rng.random() < 0.25 else 0) << 5)
    elif op == 5:
        arg = (rng.randrange(7) << 5) | (rng.randrange(3) << 3) | rng.randrange(7)
    elif op == 6:
        arg = (rng.choice([0, 1, 2, 4]) << 5) | rng.randrange(32)
    else:
        arg = rng.randrange(256)
    return (op << 13) | (dly << 8) | arg


def random_config(rng):
    pincfg0 = rng.randrange(16) | (rng.randrange(17) << 4) | (rng.randrange(16) << 9) | (rng.randrange(6) << 13)
    pincfg1 = rng.randrange(16) | (rng.randrange(16) << 4) | (rng.randrange(2) << 8) | (rng.randrange(2) << 9)
    wrap = rng.randrange(32) | (rng.randrange(32) << 5)
    clkdiv = rng.choice([0, 0, 0, 1, 2])
    return pincfg0, pincfg1, wrap, clkdiv


CORNER_POINTS = [
    ("corner", "wait_stall"), ("corner", "wait_pass"),
    ("corner", "push_ok"), ("corner", "push_iffull_nop"),
    ("corner", "push_noblock_full_discard"), ("corner", "push_block_stall"),
    ("corner", "pull_ok"), ("corner", "pull_ifempty_nop"),
    ("corner", "pull_noblock_empty_copies_x"), ("corner", "pull_block_stall"),
] + [("corner", t, c) for t in ("jmp_taken", "jmp_not_taken") for c in range(8)
     if not (t == "jmp_not_taken" and c == 0)]
