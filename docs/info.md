<!---
This file is used to generate your project datasheet.
-->

## How it works

A programmable protocol emulator: a small CPU-style core with an instruction set for reading pins, writing pins, counting cycles and shifting data, so protocols such as UART, SPI and I2C can be implemented in firmware instead of fixed logic. (Work in progress.)

## How to test

Load a program into the instruction memory from the host, release reset, and observe the output pins. Test programs and an assembler will be provided in this repository. (Work in progress.)

## External hardware

None required yet. A USB-UART adapter or logic analyzer is useful for checking waveforms.
