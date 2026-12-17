# SPDX-License-Identifier: Apache-2.0
"""Protocol coverage: real baud rates and bus speeds (via the clock divider), SPI modes 0-3,
I2C read, and JTAG (IDCODE read through an independent TAP model).

Assumed clock for the speed figures: 60 MHz (the clock Tiny Tapeout confirmed for the demo board)."""
import os
import sys

import cocotb
from cocotb.triggers import ClockCycles

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from pemu_asm import assemble  # noqa: E402
from test import (I2C_WRITE, SPI_MASTER, UART_TX, RXFIFO, STATUS, TXFIFO, hread,  # noqa: E402
                  hwrite, load, pincfg0, pincfg1, start)
from test_features import UART_RX, uart_send  # noqa: E402

CLK_HZ = 60_000_000
GATE_LEVEL = os.environ.get("GATES") == "yes"   # gate-level runs skip the slowest case


def program(name):
    path = os.path.join(os.path.dirname(__file__), "..", "programs", name + ".asm")
    with open(path) as f:
        return assemble(f.read())


async def uart_receive_slow(b, clks_per_bit):
    """Like test.uart_receive but with a start-bit timeout that scales with the bit time."""
    dut = b.dut
    for _ in range(6 * clks_per_bit + 2000):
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


async def wait_rx(b, tries=400):
    for _ in range(tries):
        if not ((await hread(b, STATUS)) >> 2) & 1:
            return
    assert False, "timed out waiting for the RX FIFO"


# ------------------------------------------------------------------ UART at real baud rates
@cocotb.test()
async def test_uart_tx_baud_rates(dut):
    b = await start(dut)
    # 8 ticks per bit: tick = (clkdiv+1) clocks.  115200 baud: 60e6/115200/8 = 65.1 clocks
    cases = [(115200, 64, (0x55, 0xE1))] + ([] if GATE_LEVEL else [(9600, 780, (0xA5,))])
    for baud, clkdiv, data in cases:
        await load(b, assemble(UART_TX), clkdiv=clkdiv, pincfg0=pincfg0(0, 1, 0, 1),
                   pincfg1=pincfg1(osr_right=1))
        clks_per_bit = 8 * (clkdiv + 1)
        real = CLK_HZ / clks_per_bit
        assert abs(real - baud) / baud < 0.01, "baud error %.2f%%" % (100 * (real - baud) / baud)
        for byte in data:
            rx = cocotb.start_soon(uart_receive_slow(b, clks_per_bit))
            await hwrite(b, TXFIFO, byte)
            got = await rx
            dut._log.info("uart tx @%d baud (clkdiv %d, actual %.0f): 0x%02X -> 0x%02X", baud, clkdiv, real, byte, got)
            assert got == byte


@cocotb.test()
async def test_uart_rx_115200(dut):
    b = await start(dut)
    b.setbit(3, 1)
    await ClockCycles(dut.clk, 5)
    clkdiv = 64
    await load(b, assemble(UART_RX), clkdiv=clkdiv, pincfg0=pincfg0(),
               pincfg1=pincfg1(in_base=3, isr_right=1))
    for byte in (0x55, 0x0F, 0xF0):
        await uart_send(b, byte, clks=8 * (clkdiv + 1))
        await wait_rx(b)
        got = (await hread(b, RXFIFO)) >> 8
        dut._log.info("uart rx @115200: sent 0x%02X got 0x%02X", byte, got)
        assert got == byte


# ------------------------------------------------------------------ I2C at 100 kHz and 400 kHz
async def i2c_bus(dut, st):
    """Open-drain bus + ACKing slave. Records SCL rise/fall times (in clocks) and received byte."""
    prev_sda, prev_scl, t = 1, 1, 0
    started, rises, byte, acked, pull = False, 0, 0, False, False
    while True:
        await ClockCycles(dut.clk, 1)
        t += 1
        oe, out = int(dut.uio_oe.value), int(dut.uio_out.value)
        m_sda_low = (oe & 1) and not (out & 1)
        m_scl_low = ((oe >> 1) & 1) and not ((out >> 1) & 1)
        sda = 0 if (m_sda_low or pull) else 1
        scl = 0 if m_scl_low else 1
        dut.uio_in.value = sda | (scl << 1)
        if scl and not prev_scl:
            st["rise"].append(t)
        if prev_scl and not scl:
            st["fall"].append(t)
        if scl and prev_scl and prev_sda and not sda:
            started, rises, byte, acked = True, 0, 0, False
        elif started and scl and not prev_scl:
            rises += 1
            if rises <= 8:
                byte = (byte << 1) | sda
        elif started and not scl and prev_scl:
            if rises == 8 and not acked:
                pull, acked = True, True
            elif rises == 9:
                pull, started = False, False
                st["byte"] = byte
        prev_sda, prev_scl = sda, scl


@cocotb.test()
async def test_i2c_speeds(dut):
    b = await start(dut)
    st = {"rise": [], "fall": []}
    cocotb.start_soon(i2c_bus(dut, st))
    # I2C write program: 9 ticks per bit (SCL high 4 ticks, low 5 ticks)
    for name, clkdiv, f_hz, min_high_us, min_low_us in (("100 kHz", 66, 100e3, 4.0, 4.7),
                                                          ("400 kHz", 16, 400e3, 0.6, 1.3)):
        st["rise"].clear(); st["fall"].clear(); st.pop("byte", None)
        await load(b, assemble(I2C_WRITE), clkdiv=clkdiv,
                   pincfg0=pincfg0(out_base=8, out_cnt=1, set_base=9, set_cnt=1), pincfg1=pincfg1(in_base=8))
        await hwrite(b, TXFIFO, 0xA6 << 8)
        await wait_rx(b, tries=1500)
        await hread(b, RXFIFO)
        rises = st["rise"]
        period = [rises[i + 1] - rises[i] for i in range(1, 8)]          # inside the address byte
        ev = sorted([(x, "r") for x in st["rise"]] + [(x, "f") for x in st["fall"]])
        highs = [b2[0] - a[0] for a, b2 in zip(ev, ev[1:]) if a[1] == "r" and b2[1] == "f"][1:8]
        lows = [b2[0] - a[0] for a, b2 in zip(ev, ev[1:]) if a[1] == "f" and b2[1] == "r"][1:8]
        mean_p = sum(period) / len(period)
        actual = CLK_HZ / mean_p
        high_us = min(highs) / CLK_HZ * 1e6
        low_us = min(lows) / CLK_HZ * 1e6
        dut._log.info("i2c %s: SCL %.1f kHz, min high %.2f us, min low %.2f us, slave got 0x%02X",
                      name, actual / 1e3, high_us, low_us, st.get("byte", -1))
        assert st.get("byte") == 0xA6
        assert actual <= f_hz * 1.001 and actual >= f_hz * 0.93, "SCL frequency out of range"
        assert high_us >= min_high_us and low_us >= min_low_us, "violates I2C minimum high/low time"


# ------------------------------------------------------------------ I2C read
@cocotb.test()
async def test_i2c_read(dut):
    b = await start(dut)
    resp = 0xC9
    seen = {}

    async def slave():
        prev_sda, prev_scl = 1, 1
        started, rises, addr, low = False, 0, 0, False
        while True:
            await ClockCycles(dut.clk, 1)
            oe, out = int(dut.uio_oe.value), int(dut.uio_out.value)
            m_sda_low = (oe & 1) and not (out & 1)
            m_scl_low = ((oe >> 1) & 1) and not ((out >> 1) & 1)
            sda = 0 if (m_sda_low or low) else 1
            scl = 0 if m_scl_low else 1
            dut.uio_in.value = sda | (scl << 1)
            if scl and prev_scl and prev_sda and not sda:
                started, rises, addr, low = True, 0, 0, False
            elif started and scl and not prev_scl:
                rises += 1
                if rises <= 8:
                    addr = (addr << 1) | sda
                seen["addr"] = addr
            elif started and not scl and prev_scl:
                if rises == 8:
                    low = True                                   # ACK
                elif rises == 9:
                    low = not ((resp >> 7) & 1)                  # data bit 7
                elif 10 <= rises <= 17:
                    k = rises - 9
                    low = (not ((resp >> (7 - k)) & 1)) if k < 8 else False
                else:
                    low = False
            prev_sda, prev_scl = sda, scl

    cocotb.start_soon(slave())
    prog = program("i2c_read")
    await load(b, prog, clkdiv=0, pincfg0=pincfg0(out_base=8, out_cnt=1, set_base=9, set_cnt=1),
               pincfg1=pincfg1(in_base=8))
    await hwrite(b, TXFIFO, 0xA7 << 8)                           # address 0x53, read bit
    await wait_rx(b, tries=800)
    word = await hread(b, RXFIFO)
    dut._log.info("i2c read: slave saw address byte 0x%02X, master got ack=%d data=0x%02X",
                  seen.get("addr", -1), (word >> 8) & 1, word & 0xFF)
    assert seen.get("addr") == 0xA7
    assert (word >> 8) & 1 == 0, "expected ACK"
    assert word & 0xFF == resp


# ------------------------------------------------------------------ SPI modes 0-3
async def spi_mode_slave(b, mode, reply, got):
    """Generic mode-0..3 slave on SCK=uo[1], MOSI=uo[2]; drives MISO on ui[3]."""
    cpol, cpha = mode >> 1, mode & 1
    clk = b.dut.clk
    leading_rising = (cpol == 0)
    idx, mosi_val = 0, 0
    prev = (b.uo() >> 1) & 1
    if cpha == 0:
        b.setbit(3, (reply >> 7) & 1)                            # first bit ready before the first edge
    while True:
        await ClockCycles(clk, 1)
        sck = (b.uo() >> 1) & 1
        if sck == prev:
            continue
        rising = (sck == 1)
        leading = (rising == leading_rising)
        sample = leading if cpha == 0 else not leading
        if sample:
            mosi_val = (mosi_val << 1) | ((b.uo() >> 2) & 1)
            idx += 1
            if idx == 8:
                got.append(mosi_val & 0xFF)
                idx, mosi_val = 0, 0
        else:                                                    # shift edge: present the next MISO bit
            b.setbit(3, (reply >> (7 - idx)) & 1)
        prev = sck


@cocotb.test()
async def test_spi_modes(dut):
    b = await start(dut)
    sources = {0: assemble(SPI_MASTER), 1: program("spi_master_mode1"),
               2: program("spi_master_mode2"), 3: program("spi_master_mode3")}
    for mode in range(4):
        got = []
        # re-load program (also resets the state machine and pins), then start the slave on the idle level
        await load(b, sources[mode], clkdiv=0,
                   pincfg0=pincfg0(out_base=2, out_cnt=1, set_base=1, set_cnt=1), pincfg1=pincfg1(in_base=3))
        await ClockCycles(dut.clk, 20)
        task = cocotb.start_soon(spi_mode_slave(b, mode, 0x96, got))
        for tx in (0x3C, 0xA5):
            await hwrite(b, TXFIFO, tx << 8)
            await wait_rx(b, tries=600)
            rx = (await hread(b, RXFIFO)) & 0xFF
            dut._log.info("spi mode %d: master sent 0x%02X got 0x%02X; slave saw %s", mode, tx, rx,
                          ["0x%02X" % g for g in got])
            assert got and got[-1] == tx, "slave received wrong byte in mode %d" % mode
            assert rx == 0x96, "master received wrong byte in mode %d" % mode
        task.cancel()


# ------------------------------------------------------------------ JTAG
TAP_NEXT = {  # state: (next if TMS=0, next if TMS=1)
    "TLR": ("RTI", "TLR"), "RTI": ("RTI", "SELDR"), "SELDR": ("CAPDR", "SELIR"),
    "CAPDR": ("SHDR", "EX1DR"), "SHDR": ("SHDR", "EX1DR"), "EX1DR": ("PAUSEDR", "UPDR"),
    "PAUSEDR": ("PAUSEDR", "EX2DR"), "EX2DR": ("SHDR", "UPDR"), "UPDR": ("RTI", "SELDR"),
    "SELIR": ("CAPIR", "TLR"), "CAPIR": ("SHIR", "EX1IR"), "SHIR": ("SHIR", "EX1IR"),
    "EX1IR": ("PAUSEIR", "UPDIR"), "PAUSEIR": ("PAUSEIR", "EX2IR"), "EX2IR": ("SHIR", "UPDIR"),
    "UPDIR": ("RTI", "SELDR"),
}
IDCODE = 0x4BA00477


async def jtag_tap(b, log):
    """IEEE 1149.1 TAP (16-state FSM) with an IDCODE data register. TDI=uo[0], TMS=uo[1], TCK=uo[2]; TDO=ui[3]."""
    state, shift = "TLR", 0
    prev = (b.uo() >> 2) & 1
    while True:
        await ClockCycles(b.dut.clk, 1)
        u = b.uo()
        tck, tdi, tms = (u >> 2) & 1, u & 1, (u >> 1) & 1
        if tck and not prev:                                     # rising edge
            if state == "CAPDR":
                shift = IDCODE
            elif state == "SHDR":
                shift = (shift >> 1) | (tdi << 31)
            state = TAP_NEXT[state][tms]
            log.append(state)
        elif prev and not tck:                                   # falling edge: TDO updates
            b.setbit(3, (shift & 1) if state == "SHDR" else 0)
        prev = tck


@cocotb.test()
async def test_jtag_idcode(dut):
    b = await start(dut)
    states = []
    prog = program("jtag_idcode")
    await load(b, prog, clkdiv=0, pincfg0=pincfg0(out_base=0, out_cnt=2, set_base=2, set_cnt=1),
               pincfg1=pincfg1(in_base=3, isr_right=1, osr_right=1))
    await ClockCycles(dut.clk, 20)
    cocotb.start_soon(jtag_tap(b, states))

    # TMS/TDI symbol stream: 5x TMS=1 (reset), then to Shift-DR, 32 shift clocks, then back to Run-Test/Idle
    tms = [1] * 5 + [0, 1, 0, 0] + [0] * 31 + [1] + [1, 0]
    tms += [0] * (-len(tms) % 8)
    samples = []
    for w in range(len(tms) // 8):
        word = 0
        for j in range(8):
            word |= (tms[8 * w + j] << 1) << (2 * j)             # TDI = 0
        await hwrite(b, TXFIFO, word)
        await wait_rx(b, tries=800)
        byte = (await hread(b, RXFIFO)) >> 8
        samples += [(byte >> j) & 1 for j in range(8)]
    bits = samples[9:41]
    got = sum(bit << i for i, bit in enumerate(bits))
    dut._log.info("jtag: IDCODE read 0x%08X (expected 0x%08X); TAP visited %s...", got, IDCODE, states[:12])
    assert "SHDR" in states and states[-1] == "RTI"
    assert got == IDCODE
