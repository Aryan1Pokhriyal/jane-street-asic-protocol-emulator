# SPDX-License-Identifier: Apache-2.0
import os
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from pemu_asm import assemble  # noqa: E402

HALF = 4  # host SPI half period in clocks

# host register addresses
CTRL, CLKDIV, PINCFG0, PINCFG1, WRAP, TXFIFO, RXFIFO, STATUS, PINS, PINDIR = range(0, 10)
IMEM = 0x20


class Board:
    """Drives ui_in bit by bit so several coroutines can share it."""

    def __init__(self, dut):
        self.dut = dut
        self.ui = 0b00000010  # CS_N high

    def setbit(self, n, v):
        self.ui = (self.ui & ~(1 << n)) | ((v & 1) << n)
        self.dut.ui_in.value = self.ui

    def uo(self):
        return int(self.dut.uo_out.value)


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="us").start())
    b = Board(dut)
    dut.ena.value = 1
    dut.uio_in.value = 0
    dut.ui_in.value = b.ui
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 5)
    return b


async def spi_xfer(b, word):
    b.setbit(1, 0)
    await ClockCycles(b.dut.clk, HALF)
    rx = 0
    for i in range(24):
        b.setbit(2, (word >> (23 - i)) & 1)
        await ClockCycles(b.dut.clk, HALF)
        b.setbit(0, 1)
        await ClockCycles(b.dut.clk, HALF)
        rx = (rx << 1) | ((b.uo() >> 7) & 1)
        b.setbit(0, 0)
    await ClockCycles(b.dut.clk, HALF)
    b.setbit(1, 1)
    await ClockCycles(b.dut.clk, HALF)
    return rx & 0xFFFF


async def hwrite(b, addr, data):
    await spi_xfer(b, ((0x80 | addr) << 16) | (data & 0xFFFF))


async def hread(b, addr):
    return await spi_xfer(b, addr << 16)


async def load(b, prog, clkdiv=0, pincfg0=0, pincfg1=0):
    for i, w in enumerate(prog.words):
        await hwrite(b, IMEM + i, w)
    await hwrite(b, WRAP, prog.wrap_reg)
    await hwrite(b, CLKDIV, clkdiv)
    await hwrite(b, PINCFG0, pincfg0)
    await hwrite(b, PINCFG1, pincfg1)
    await hwrite(b, CTRL, 0b11)  # reset state machine + FIFOs
    await hwrite(b, CTRL, 0b01)  # run


def pincfg0(out_base=0, out_cnt=0, set_base=0, set_cnt=0):
    return out_base | (out_cnt << 4) | (set_base << 9) | (set_cnt << 13)


def pincfg1(in_base=0, jmp_pin=0, osr_right=0, isr_right=0):
    return in_base | (jmp_pin << 4) | (osr_right << 8) | (isr_right << 9)


@cocotb.test()
async def test_host_registers(dut):
    b = await start(dut)
    await hwrite(b, CLKDIV, 0x1234)
    await hwrite(b, PINCFG0, 0xBEEF)
    assert await hread(b, CLKDIV) == 0x1234
    assert await hread(b, PINCFG0) == 0xBEEF
    st = await hread(b, STATUS)
    assert st & 0b0101 == 0b0101, "tx and rx FIFOs should start empty: 0x%x" % st


UART_TX = """
.wrap_target
    pull block
    set x, 7
    set pins, 0 [7]      ; start bit (8 ticks)
bitloop:
    out pins, 1 [6]      ; data bit, LSB first (7 + 1 ticks)
    jmp x--, bitloop
    set pins, 1 [7]      ; stop bit
.wrap
"""


async def uart_receive(b, clks_per_bit):
    dut = b.dut
    for _ in range(2000):
        await ClockCycles(dut.clk, 1)
        if b.uo() & 1 == 0:
            break
    else:
        assert False, "no start bit"
    await ClockCycles(dut.clk, clks_per_bit // 2)
    assert b.uo() & 1 == 0
    v = 0
    for i in range(8):
        await ClockCycles(dut.clk, clks_per_bit)
        v |= (b.uo() & 1) << i
    await ClockCycles(dut.clk, clks_per_bit)
    assert b.uo() & 1 == 1, "stop bit"
    return v


@cocotb.test()
async def test_program_uart_tx(dut):
    b = await start(dut)
    prog = assemble(UART_TX)
    await load(b, prog, clkdiv=0, pincfg0=pincfg0(0, 1, 0, 1), pincfg1=pincfg1(osr_right=1))
    for byte in (0x55, 0xA3, 0x00, 0xFF):
        rx = cocotb.start_soon(uart_receive(b, 8))
        await hwrite(b, TXFIFO, byte)
        got = await rx
        dut._log.info("uart tx: sent 0x%02X got 0x%02X", byte, got)
        assert got == byte


SPI_MASTER = """
    set pins, 0              ; SCK idle low (mode 0)
.wrap_target
    pull block
    set x, 7
bitloop:
    out pins, 1 [1]          ; MOSI setup, MSB first
    set pins, 1 [1]          ; SCK high
    in pins, 1               ; sample MISO while SCK is high
    set pins, 0              ; SCK low
    jmp x--, bitloop
    push block
.wrap
"""


async def spi_slave(b, reply, sent):
    """Mode-0 slave: SCK=uo[1], MOSI=uo[2]; drives MISO on ui_in[3]."""
    dut = b.dut
    idx = 0
    mosi_val = 0
    prev = (b.uo() >> 1) & 1
    b.setbit(3, (reply >> 7) & 1)
    while True:
        await ClockCycles(dut.clk, 1)
        sck = (b.uo() >> 1) & 1
        if sck and not prev:      # rising: sample MOSI
            mosi_val = (mosi_val << 1) | ((b.uo() >> 2) & 1)
            idx += 1
        if prev and not sck:      # falling: present next MISO bit
            if idx >= 8:
                sent.append(mosi_val & 0xFF)
                idx, mosi_val = 0, 0
            b.setbit(3, (reply >> (7 - idx)) & 1)
        prev = sck


@cocotb.test()
async def test_program_spi_master(dut):
    b = await start(dut)
    prog = assemble(SPI_MASTER)
    sent = []
    # SCK = set pin uo[1]; MOSI = out pin uo[2]; MISO = in pin 3 (ui_in[3]); MSB first
    await load(b, prog, clkdiv=0, pincfg0=pincfg0(out_base=2, out_cnt=1, set_base=1, set_cnt=1),
               pincfg1=pincfg1(in_base=3))
    await ClockCycles(dut.clk, 20)       # let the program drive SCK low
    cocotb.start_soon(spi_slave(b, 0xA5, sent))
    await hwrite(b, TXFIFO, 0x3C << 8)   # MSB-first: data in top byte of the 16-bit word
    for _ in range(400):
        await ClockCycles(dut.clk, 10)
        if not ((await hread(b, STATUS)) >> 2) & 1:
            break
    rx = await hread(b, RXFIFO)
    dut._log.info("spi master: slave saw 0x%02X, master read 0x%02X", sent[0] if sent else -1, rx)
    assert sent and sent[0] == 0x3C
    assert rx & 0xFF == 0xA5


I2C_WRITE = """
    mov pins, null           ; SDA output value = 0 (we only ever pull low)
    set pins, 0              ; SCL output value = 0
.wrap_target
    pull block
    mov osr, !osr            ; inverted data: 1 => drive SDA low
    mov pindirs, !null [3]   ; START: SDA low while SCL high
    set pindirs, 1 [3]       ; SCL low
    set x, 7
bitloop:
    out pindirs, 1 [1]       ; SDA (open-drain), MSB first
    set pindirs, 0 [3]       ; SCL released (high)
    set pindirs, 1 [1]       ; SCL low
    jmp x--, bitloop
    mov pindirs, null [1]    ; release SDA for ACK
    set pindirs, 0 [3]       ; SCL high
    in pins, 1               ; sample SDA (0 = ACK)
    set pindirs, 1 [1]       ; SCL low
    mov pindirs, !null [1]   ; SDA low
    set pindirs, 0 [3]       ; SCL high
    mov pindirs, null [3]    ; SDA released while SCL high = STOP
    push block
.wrap
"""


async def i2c_bus_and_slave(dut, result):
    """Open-drain bus (pull-ups) + a slave that ACKs. SDA=uio[0], SCL=uio[1]."""
    prev_sda, prev_scl = 1, 1
    started, rises, byte, acked, pull = False, 0, 0, False, False
    while True:
        await ClockCycles(dut.clk, 1)
        oe = int(dut.uio_oe.value)
        out = int(dut.uio_out.value)
        m_sda_low = (oe & 1) and not (out & 1)
        m_scl_low = ((oe >> 1) & 1) and not ((out >> 1) & 1)
        sda = 0 if (m_sda_low or pull) else 1
        scl = 0 if m_scl_low else 1
        dut.uio_in.value = sda | (scl << 1)
        if scl and prev_scl and prev_sda and not sda:           # START
            started, rises, byte, acked = True, 0, 0, False
        elif started and scl and not prev_scl:                   # SCL rising
            rises += 1
            if rises <= 8:
                byte = (byte << 1) | sda
        elif started and not scl and prev_scl:                   # SCL falling
            if rises == 8 and not acked:
                pull, acked = True, True                         # drive ACK
            elif rises == 9:
                pull, started = False, False
                result.append(byte)
        prev_sda, prev_scl = sda, scl


@cocotb.test()
async def test_program_i2c_write(dut):
    b = await start(dut)
    prog = assemble(I2C_WRITE)
    seen = []
    cocotb.start_soon(i2c_bus_and_slave(dut, seen))
    # SDA: out/in pin 8 (uio[0]); SCL: set pin 9 (uio[1])
    await load(b, prog, clkdiv=0, pincfg0=pincfg0(out_base=8, out_cnt=1, set_base=9, set_cnt=1),
               pincfg1=pincfg1(in_base=8))
    await hwrite(b, TXFIFO, 0xA6 << 8)   # e.g. address 0x53 + write bit
    for _ in range(400):
        await ClockCycles(dut.clk, 10)
        if not ((await hread(b, STATUS)) >> 2) & 1:
            break
    ack = await hread(b, RXFIFO)
    dut._log.info("i2c: slave received 0x%02X, ack bit=%d", seen[0] if seen else -1, ack & 1)
    assert seen and seen[0] == 0xA6
    assert ack & 1 == 0, "expected ACK (SDA low)"
