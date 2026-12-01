# SPDX-License-Identifier: Apache-2.0

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge

CLKS_PER_BIT = 8  # must match src/project.v


def tx_bit(dut):
    return int(dut.uo_out.value) & 1


def busy(dut):
    return (int(dut.uo_out.value) >> 1) & 1


async def send_byte(dut, value):
    # wait until the transmitter is idle
    while busy(dut):
        await RisingEdge(dut.clk)
    dut.ui_in.value = value
    dut.uio_in.value = 1
    await ClockCycles(dut.clk, 1)
    dut.uio_in.value = 0


async def receive_byte(dut):
    # wait for the start bit (TX goes low)
    for _ in range(100):
        await RisingEdge(dut.clk)
        if tx_bit(dut) == 0:
            break
    else:
        assert False, "no start bit seen"

    # move to the middle of the start bit
    await ClockCycles(dut.clk, CLKS_PER_BIT // 2)
    assert tx_bit(dut) == 0, "start bit is not low"

    value = 0
    for i in range(8):
        await ClockCycles(dut.clk, CLKS_PER_BIT)
        value |= tx_bit(dut) << i

    await ClockCycles(dut.clk, CLKS_PER_BIT)
    assert tx_bit(dut) == 1, "stop bit is not high"
    return value


@cocotb.test()
async def test_uart_tx(dut):
    dut._log.info("Start")
    clock = Clock(dut.clk, 10, unit="us")
    cocotb.start_soon(clock.start())

    # Reset
    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)

    assert tx_bit(dut) == 1, "TX line should idle high"

    for byte in (0x55, 0xA3, 0x00, 0xFF):
        await send_byte(dut, byte)
        got = await receive_byte(dut)
        dut._log.info(f"sent 0x{byte:02X}, received 0x{got:02X}")
        assert got == byte
