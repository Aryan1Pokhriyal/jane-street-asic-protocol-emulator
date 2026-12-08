#!/usr/bin/env python3
"""Write the example programs used by the tests to programs/*.asm (run from the repo root)."""
import os
import sys

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(root, "test"))
sys.path.insert(0, os.path.join(root, "tools"))
import test as t1            # noqa: E402
import test_features as t2   # noqa: E402

PROGRAMS = {
    "uart_tx": ("UART transmitter, 8N1, 8 clocks per bit. pincfg: out/set base 0, count 1, OSR shifts right.", t1.UART_TX),
    "uart_rx": ("UART receiver, 8N1, 8 clocks per bit. RX on pin 3 (in_base=3), ISR shifts right; byte is in bits [15:8].", t2.UART_RX),
    "spi_master": ("SPI master mode 0, MSB first. SCK = set pin 1, MOSI = out pin 2, MISO = in pin 3.", t1.SPI_MASTER),
    "spi_slave": ("SPI slave mode 0, MSB first. CS_N pin 4, SCK pin 5, MOSI pin 6 (in_base=6), MISO = out pin 3.", t2.SPI_SLAVE),
    "i2c_write": ("I2C master: START, one byte, read ACK, STOP. SDA = pin 8 (out/in), SCL = pin 9 (set), open-drain via pin directions.", t1.I2C_WRITE),
}

os.makedirs(os.path.join(root, "programs"), exist_ok=True)
for name, (desc, src) in PROGRAMS.items():
    with open(os.path.join(root, "programs", name + ".asm"), "w") as f:
        f.write("; %s\n" % desc)
        f.write(src.strip("\n") + "\n")
    print("wrote programs/%s.asm" % name)
