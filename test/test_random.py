# SPDX-License-Identifier: Apache-2.0
"""Coverage-driven differential random testing: the RTL core is compared, every clock cycle,
against the independent Python golden model (tools/pemu_model.py).

RTL-only test (it reads internal signals), so it is skipped for gate-level runs.
Knobs: PEMU_SEED, PEMU_PROGS (minimum programs), PEMU_MAXPROGS (cap), PEMU_CYCLES (cycles each).
"""
import os
import random
import sys

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from pemu_model import CORNER_POINTS, PemuModel, random_config, random_instr  # noqa: E402
from test import CTRL, CLKDIV, IMEM, PINCFG0, PINCFG1, RXFIFO, STATUS, TXFIFO, WRAP  # noqa: E402
from test import hread, hwrite, start  # noqa: E402

GATE_LEVEL = os.environ.get("GATES") == "yes"

BIT_PORTS = ["rst_n", "enable", "sm_reset", "imem_we", "host_tx_push", "host_rx_pop"]
INT_PORTS = ["clkdiv", "pincfg0", "pincfg1", "wrap", "imem_waddr", "imem_wdata",
             "host_tx_din", "in_vec"]
STATE = ["pc", "x", "y", "isr", "osr", "isr_cnt", "osr_cnt", "delay", "pin_state", "pin_dir"]
FLAGS = ["tx_empty", "tx_full", "rx_empty", "rx_full"]


def rd(sig):
    try:
        return int(sig.value)
    except ValueError:
        return None


async def cosim(dut, model, errs, stats):
    core = dut.user_project.u_core
    started = False
    while True:
        await FallingEdge(dut.clk)
        if started and not errs:
            for n in STATE:
                if rd(getattr(core, n)) != getattr(model, n):
                    errs.append("cycle %d: %s RTL=%s model=%s" % (
                        stats["cycles"], n, rd(getattr(core, n)), getattr(model, n)))
            for n in FLAGS:
                if rd(getattr(core, n)) != int(getattr(model, n)):
                    errs.append("cycle %d: %s RTL=%s model=%s" % (
                        stats["cycles"], n, rd(getattr(core, n)), int(getattr(model, n))))
            if model.rx and rd(core.host_rx_dout) != model.rx[0]:
                errs.append("cycle %d: rx FIFO head RTL=%s model=%s" % (
                    stats["cycles"], rd(core.host_rx_dout), model.rx[0]))
        ports = {}
        for n in BIT_PORTS + INT_PORTS:
            v = rd(getattr(core, n))
            ports[n] = 0 if v is None else v
        model.step(ports)
        started = True
        stats["cycles"] += 1


async def rand_inputs(b, rng):
    """Random pin stimulus (ui_in[7:3] and uio_in); ui_in[2:0] belong to the host SPI."""
    while True:
        await ClockCycles(b.dut.clk, 1)
        if rng.random() < 0.4:
            b.ui = (b.ui & 0b111) | (rng.randrange(32) << 3)
            b.dut.ui_in.value = b.ui
            b.dut.uio_in.value = rng.randrange(256)


async def rand_host(b, rng):
    """Random host traffic on the FIFOs while the program runs."""
    while True:
        await ClockCycles(b.dut.clk, rng.randrange(20, 200))
        r = rng.random()
        if r < 0.20:
            await hwrite(b, TXFIFO, rng.randrange(65536))
        elif r < 0.50:
            await hread(b, RXFIFO)
        elif r < 0.60:
            await hread(b, STATUS)
        else:                                          # rewrite one instruction while running
            await hwrite(b, IMEM + rng.randrange(32), random_instr(rng))


@cocotb.test(skip=GATE_LEVEL)
async def test_random_programs(dut):
    seed = int(os.environ.get("PEMU_SEED", "1"))
    n_progs = int(os.environ.get("PEMU_PROGS", "6"))        # minimum number of programs
    max_progs = int(os.environ.get("PEMU_MAXPROGS", "60"))  # cap while chasing coverage
    n_cycles = int(os.environ.get("PEMU_CYCLES", "1500"))
    rng = random.Random(seed)

    model = PemuModel()
    errs, stats = [], {"cycles": 0}
    cocotb.start_soon(cosim(dut, model, errs, stats))
    b = await start(dut)

    k = -1
    while True:
        k += 1
        if k >= max_progs:
            break
        if k >= n_progs and not [p for p in CORNER_POINTS if model.cov[p] == 0]:
            break                                      # coverage closed
        await hwrite(b, CTRL, 0)                       # stop
        for i in range(32):
            await hwrite(b, IMEM + i, random_instr(rng))
        pc0, pc1, wrap, div = random_config(rng)
        await hwrite(b, WRAP, wrap)
        await hwrite(b, CLKDIV, div)
        await hwrite(b, PINCFG0, pc0)
        await hwrite(b, PINCFG1, pc1)
        await hwrite(b, CTRL, 0b10)                    # reset core + FIFOs, stay stopped
        for _ in range(rng.randrange(0, 4)):
            await hwrite(b, TXFIFO, rng.randrange(65536))
        await hwrite(b, CTRL, 0b01)                    # run
        t1 = cocotb.start_soon(rand_inputs(b, rng))
        t2 = cocotb.start_soon(rand_host(b, rng))
        await ClockCycles(dut.clk, n_cycles)
        t1.cancel()
        t2.cancel()
        assert not errs, "seed %d program %d: %s" % (seed, k, errs[0])
        dut._log.info("random program %d OK (clkdiv=%d, %d cycles compared so far)",
                      k + 1, div, stats["cycles"])

    isa = [k for k in model.cov if k[0] != "corner"]
    dut._log.info("instruction coverage: %d distinct (opcode, sub-field) combinations, %d executed",
                  len(isa), sum(model.cov[k] for k in isa))
    dut._log.info("corner counts: %s", {k[1:]: v for k, v in sorted(model.cov.items(), key=str) if k[0] == "corner"})
    missing = [k for k in CORNER_POINTS if model.cov[k] == 0]
    dut._log.info("corner-case coverage: %d/%d points hit", len(CORNER_POINTS) - len(missing),
                  len(CORNER_POINTS))
    assert not missing, "corner cases never exercised: %s" % missing
