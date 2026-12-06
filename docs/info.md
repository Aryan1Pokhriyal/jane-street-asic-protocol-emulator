<!---
This file is used to generate your project datasheet.
-->

## How it works

PEMU is a small programmable state machine for bit-banging protocols (UART, SPI, I2C, ...) from firmware instead of fixed logic. It has 16-bit instructions, 32 words of instruction memory, scratch registers X/Y, 16-bit input/output shift registers (ISR/OSR), 4-deep TX/RX FIFOs, an adjustable clock divider, and a per-instruction delay field (0-31 extra ticks) for exact timing.

Instruction word: `[15:13] opcode | [12:8] delay | [7:0] operands`.

| Opcode | Instruction | Operands |
|---|---|---|
| 0 | JMP | `[7:5]` cond (always, !x, x--, !y, y--, x!=y, pin, !osre), `[4:0]` address |
| 1 | WAIT | `[7]` polarity, `[3:0]` input pin index |
| 2 | IN | `[7:5]` source (pins, x, y, null, osr), `[4:0]` bit count (0 = 16) |
| 3 | OUT | `[7:5]` dest (pins, x, y, null, pindirs, pc, isr), `[4:0]` bit count (0 = 16) |
| 4 | PUSH/PULL | `[7]` pull, `[6]` iffull/ifempty, `[5]` block |
| 5 | MOV | `[7:5]` dest, `[4:3]` op (none, invert, bit-reverse), `[2:0]` source |
| 6 | SET | `[7:5]` dest (pins, x, y, pindirs), `[4:0]` 5-bit value |
| 7 | reserved (NOP) | |

Pins: the host talks SPI on ui[0] SCK, ui[1] CS_N, ui[2] MOSI, uo[7] MISO. Programs see 16 input pins (ui[7:0] then uio[7:0]) and drive 16 output pins (uo[6:0], then uio[7:0] with per-pin direction, which gives open-drain behaviour for I2C).

Host registers (24-bit SPI frame: write bit, 7-bit address, 16-bit data): 0x00 control, 0x01 clock divider, 0x02/0x03 pin configuration, 0x04 wrap, 0x05 TX FIFO, 0x06 RX FIFO, 0x07 status, 0x08/0x09 pin state/direction, 0x20-0x3F instruction memory. See the header comment in `src/project.v` for bit fields.

The assembler is `tools/pemu_asm.py`. Example programs (UART TX, SPI master, I2C write) are in `test/test.py`.

## How to test

Load a program over the host SPI port (write instruction memory, wrap, clock divider and pin configuration, then set enable in CTRL), write data words to the TX FIFO and read results from the RX FIFO. In simulation run `make` in `test/`.

## External hardware

None required. For I2C, add external pull-up resistors to the SDA/SCL lines.
