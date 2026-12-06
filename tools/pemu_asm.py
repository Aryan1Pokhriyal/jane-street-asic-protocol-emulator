#!/usr/bin/env python3
"""Assembler for the PEMU protocol-emulator core.

Syntax (one instruction per line, ';' starts a comment, optional delay '[n]'):

    label:
    jmp [cond,] target      cond: always(default) !x  x--  !y  y--  x!=y  pin  !osre
    wait <0|1> pin <n>      stall until input pin n == 0/1
    in   <src>, <1..16>     src: pins x y null osr
    out  <dst>, <1..16>     dst: pins x y null pindirs pc isr
    push [iffull] [block|noblock]
    pull [ifempty] [block|noblock]
    mov  <dst>, [!|::]<src> dst: pins x y pindirs pc isr osr
                            src: pins x y null status isr osr   (! invert, :: bit-reverse)
    set  <dst>, <0..31>     dst: pins x y pindirs
    nop
    .wrap_target / .wrap    mark the wrap range (default: whole program)
"""
import re
import sys
from dataclasses import dataclass

JMP_COND = {"always": 0, "!x": 1, "x--": 2, "!y": 3, "y--": 4, "x!=y": 5, "pin": 6, "!osre": 7}
IN_SRC = {"pins": 0, "x": 1, "y": 2, "null": 3, "osr": 7}
OUT_DST = {"pins": 0, "x": 1, "y": 2, "null": 3, "pindirs": 4, "pc": 5, "isr": 6}
MOV_DST = {"pins": 0, "x": 1, "y": 2, "pindirs": 3, "pc": 4, "isr": 5, "osr": 6}
MOV_SRC = {"pins": 0, "x": 1, "y": 2, "null": 3, "status": 4, "isr": 5, "osr": 6}
SET_DST = {"pins": 0, "x": 1, "y": 2, "pindirs": 4}


@dataclass
class Program:
    words: list
    wrap_bottom: int
    wrap_top: int

    @property
    def wrap_reg(self):
        return (self.wrap_top << 5) | self.wrap_bottom


class AsmError(Exception):
    pass


def _int(s):
    return int(s, 0)


def assemble(text):
    lines = []  # (lineno, mnemonic, rest, delay)
    labels = {}
    wrap_target = None
    wrap_end = None
    for no, raw in enumerate(text.splitlines(), 1):
        line = raw.split(";")[0].strip()
        while True:
            m = re.match(r"^([A-Za-z_]\w*):\s*(.*)$", line)
            if not m:
                break
            labels[m.group(1)] = len(lines)
            line = m.group(2)
        if not line:
            continue
        if line == ".wrap_target":
            wrap_target = len(lines)
            continue
        if line == ".wrap":
            wrap_end = len(lines) - 1
            continue
        delay = 0
        m = re.search(r"\[(\d+)\]\s*$", line)
        if m:
            delay = int(m.group(1))
            line = line[: m.start()].strip()
        parts = line.split(None, 1)
        lines.append((no, parts[0].lower(), parts[1] if len(parts) > 1 else "", delay))

    if len(lines) > 32:
        raise AsmError("program has %d instructions, max is 32" % len(lines))

    words = []
    for no, mn, rest, delay in lines:
        try:
            if delay > 31:
                raise AsmError("delay > 31")
            args = [a.strip() for a in rest.split(",")] if rest else []
            toks = rest.split()
            if mn == "jmp":
                cond, target = ("always", args[0]) if len(args) == 1 else (args[0].lower(), args[1])
                addr = labels[target] if target in labels else _int(target)
                op, arg = 0, (JMP_COND[cond] << 5) | addr
            elif mn == "wait":
                if len(toks) != 3 or toks[1] != "pin":
                    raise AsmError("use: wait <0|1> pin <n>")
                op, arg = 1, (_int(toks[0]) << 7) | _int(toks[2])
            elif mn in ("in", "out"):
                n = _int(args[1])
                if not 1 <= n <= 16:
                    raise AsmError("bit count must be 1..16")
                tbl = IN_SRC if mn == "in" else OUT_DST
                op, arg = (2 if mn == "in" else 3), (tbl[args[0].lower()] << 5) | (n % 16 if n != 16 else 0)
            elif mn in ("push", "pull"):
                flag = any(t in toks for t in (("iffull",) if mn == "push" else ("ifempty",)))
                block = "noblock" not in toks
                arg = ((1 if mn == "pull" else 0) << 7) | (int(flag) << 6) | (int(block) << 5)
                op = 4
            elif mn == "mov":
                dst = MOV_DST[args[0].lower()]
                s = args[1].lower()
                mop = 0
                if s.startswith("!"):
                    mop, s = 1, s[1:]
                elif s.startswith("::"):
                    mop, s = 2, s[2:]
                op, arg = 5, (dst << 5) | (mop << 3) | MOV_SRC[s]
            elif mn == "set":
                v = _int(args[1])
                if not 0 <= v <= 31:
                    raise AsmError("set value must be 0..31")
                op, arg = 6, (SET_DST[args[0].lower()] << 5) | v
            elif mn == "nop":
                op, arg = 5, (2 << 5) | MOV_SRC["y"]  # mov y, y
            else:
                raise AsmError("unknown instruction '%s'" % mn)
        except (KeyError, IndexError, ValueError) as e:
            raise AsmError("line %d: bad operand (%r) in '%s %s'" % (no, e, mn, rest))
        except AsmError as e:
            raise AsmError("line %d: %s" % (no, e))
        words.append((op << 13) | (delay << 8) | arg)

    wb = wrap_target if wrap_target is not None else 0
    wt = wrap_end if wrap_end is not None else len(words) - 1
    return Program(words, wb, wt)


if __name__ == "__main__":
    prog = assemble(open(sys.argv[1]).read())
    print("wrap_bottom=%d wrap_top=%d" % (prog.wrap_bottom, prog.wrap_top))
    for i, w in enumerate(prog.words):
        print("%2d: %04x" % (i, w))
