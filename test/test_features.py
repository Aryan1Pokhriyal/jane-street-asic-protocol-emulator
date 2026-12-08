"""Tests for the capture unit and the receive-side programs (UART RX, SPI slave)."""
import os
import sys

import cocotb
from cocotb.triggers import ClockCycles

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from pemu_asm import assemble  # noqa: E402
from test import (CTRL, RXFIFO, STATUS, TXFIFO, hread, hwrite, load, pincfg0,  # noqa: E402
                  pincfg1, start)

CAPCFG, CAPFIFO = 0x0A, 0x0B


def capcfg(base=0, presc=0, en=1, clr=0):
    return base | (presc << 4) | (en << 8) | (clr << 9)


async def cap_read_all(b):
    await hwrite(b, CAPCFG, 0)                          # stop capturing (FIFO keeps its records)
    recs = []
    while not ((await hread(b, STATUS)) >> 9) & 1:     # until cap_empty
        recs.append(await hread(b, CAPFIFO))
    return recs


@cocotb.test()
async def test_capture_deltas_and_saturation(dut):
    b = await start(dut)
    await hwrite(b, CAPCFG, capcfg(base=3, presc=0))     # watch ui_in[3..7], uio_in[0..2]
    await ClockCycles(dut.clk, 20)
    b.setbit(3, 1)
    await ClockCycles(dut.clk, 10)
    b.setbit(4, 1)
    await ClockCycles(dut.clk, 25)
    b.setbit(3, 0)
    await ClockCycles(dut.clk, 300)                      # long gap -> saturation record
    b.setbit(5, 1)
    await ClockCycles(dut.clk, 5)
    recs = await cap_read_all(b)
    dut._log.info("capture records (delta,pins): %s", [(r >> 8, r & 0xFF) for r in recs])
    assert [(r >> 8, r & 0xFF) for r in recs][1:5] == [(10, 0x03), (25, 0x02), (255, 0x02), (45, 0x06)]
    assert recs[0] & 0xFF == 0x01 and len(recs) == 5


@cocotb.test()
async def test_capture_prescaler(dut):
    b = await start(dut)
    await hwrite(b, CAPCFG, capcfg(base=3, presc=3))     # 1 tick = 8 clocks
    await ClockCycles(dut.clk, 40)
    b.setbit(3, 1)
    await ClockCycles(dut.clk, 160)
    b.setbit(3, 0)
    await ClockCycles(dut.clk, 20)
    recs = await cap_read_all(b)
    d = [(r >> 8, r & 0xFF) for r in recs]
    dut._log.info("prescaled records: %s", d)
    assert d[0][1] == 0x01 and d[1][1] == 0x00
    assert abs(d[1][0] - 20) <= 1, "160 clocks / 8 = 20 ticks"


@cocotb.test()
async def test_capture_overflow_and_clear(dut):
    b = await start(dut)
    await hwrite(b, CAPCFG, capcfg(base=3, presc=0))
    await ClockCycles(dut.clk, 10)
    for i in range(12):                                   # 12 edges, FIFO holds 8
        b.setbit(3, i & 1)
        await ClockCycles(dut.clk, 3)
    st = await hread(b, STATUS)
    assert (st >> 10) & 1, "FIFO should be full"
    assert (st >> 11) & 1, "overflow flag should be set"
    await hwrite(b, CAPCFG, capcfg(base=3, presc=0, clr=1))
    st = await hread(b, STATUS)
    assert (st >> 9) & 1 and not (st >> 10) & 1 and not (st >> 11) & 1, "clear flushes FIFO+flag"


UART_RX = """
.wrap_target
    wait 0 pin 3         ; start bit
    set x, 7 [10]        ; move to the middle of data bit 0
bitloop:
    in pins, 1 [6]       ; sample, 8 ticks per bit
    jmp x--, bitloop
    wait 1 pin 3         ; stop bit / idle
    push block
.wrap
"""


async def uart_send(b, byte, clks=8):
    b.setbit(3, 0)
    await ClockCycles(b.dut.clk, clks)
    for i in range(8):
        b.setbit(3, (byte >> i) & 1)
        await ClockCycles(b.dut.clk, clks)
    b.setbit(3, 1)
    await ClockCycles(b.dut.clk, 2 * clks)


@cocotb.test()
async def test_program_uart_rx(dut):
    b = await start(dut)
    b.setbit(3, 1)                                         # idle high
    await ClockCycles(dut.clk, 5)
    prog = assemble(UART_RX)
    await load(b, prog, clkdiv=0, pincfg0=pincfg0(), pincfg1=pincfg1(in_base=3, isr_right=1))
    for byte in (0x55, 0xA3, 0x00, 0xFF, 0x81):
        await uart_send(b, byte)
        for _ in range(100):
            if not ((await hread(b, STATUS)) >> 2) & 1:
                break
        got = (await hread(b, RXFIFO)) >> 8                # LSB-first fills ISR from the top
        dut._log.info("uart rx: sent 0x%02X got 0x%02X", byte, got)
        assert got == byte


SPI_SLAVE = """
.wrap_target
    pull block           ; reply byte (MSB first, top byte of the word)
    wait 0 pin 4         ; CS_N low
    set x, 7
bitloop:
    out pins, 1          ; present MISO before SCK rises
    wait 1 pin 5         ; SCK high
    in pins, 1           ; sample MOSI
    wait 0 pin 5         ; SCK low
    jmp x--, bitloop
    wait 1 pin 4         ; CS_N high
    push block
.wrap
"""


async def spi_master_byte(b, tx, hh=6):
    """Mode-0 master: CS_N=ui[4], SCK=ui[5], MOSI=ui[6]; MISO read from uo[3]."""
    clk = b.dut.clk
    b.setbit(4, 0)
    await ClockCycles(clk, 8)
    rx = 0
    for i in range(8):
        b.setbit(6, (tx >> (7 - i)) & 1)
        await ClockCycles(clk, hh)
        b.setbit(5, 1)
        await ClockCycles(clk, hh)
        rx = (rx << 1) | ((b.uo() >> 3) & 1)
        b.setbit(5, 0)
        await ClockCycles(clk, hh)
    await ClockCycles(clk, 4)
    b.setbit(4, 1)
    await ClockCycles(clk, 4)
    return rx


@cocotb.test()
async def test_program_spi_slave(dut):
    b = await start(dut)
    b.setbit(4, 1)                                         # CS_N idle high
    prog = assemble(SPI_SLAVE)
    await load(b, prog, clkdiv=0, pincfg0=pincfg0(out_base=3, out_cnt=1), pincfg1=pincfg1(in_base=6))
    for tx, reply in ((0x3C, 0xA5), (0xC3, 0x5A), (0x00, 0xFF)):
        await hwrite(b, TXFIFO, reply << 8)
        await ClockCycles(dut.clk, 10)
        got_master = await spi_master_byte(b, tx)
        for _ in range(100):
            if not ((await hread(b, STATUS)) >> 2) & 1:
                break
        got_slave = (await hread(b, RXFIFO)) & 0xFF
        dut._log.info("spi slave: master sent 0x%02X got 0x%02X; slave received 0x%02X",
                      tx, got_master, got_slave)
        assert got_slave == tx
        assert got_master == reply
