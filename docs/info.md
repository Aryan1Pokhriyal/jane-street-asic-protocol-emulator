<!---
This file is used to generate your project datasheet.
-->

## How it works

PEMU (Protocol EMUlator) is a small programmable processor for bit-banging protocols from firmware: UART, SPI (controller and target), I2C and others run as programs on the same hardware. It has 16-bit instructions, 32 words of instruction memory, scratch registers X/Y, 16-bit input/output shift registers (ISR/OSR), 4-deep TX/RX FIFOs, an adjustable clock divider, and a per-instruction delay field (0-31 extra ticks) for exact timing. A separate edge-timestamp capture unit works as a mini logic analyzer.

Instruction word: [15:13] opcode, [12:8] delay, [7:0] operands.

Opcode 0, JMP: [7:5] condition (always, !x, x--, !y, y--, x!=y, pin, !osre), [4:0] address.
Opcode 1, WAIT: [7] polarity, [3:0] input pin index. Stalls until the pin has that level.
Opcode 2, IN: [7:5] source (pins, x, y, null, osr), [4:0] bit count (0 means 16).
Opcode 3, OUT: [7:5] destination (pins, x, y, null, pindirs, pc, isr), [4:0] bit count (0 means 16).
Opcode 4, PUSH/PULL: [7] pull, [6] iffull/ifempty, [5] block.
Opcode 5, MOV: [7:5] destination (pins, x, y, pindirs, pc, isr, osr), [4:3] operation (none, invert, bit-reverse), [2:0] source (pins, x, y, null, status, isr, osr).
Opcode 6, SET: [7:5] destination (pins, x, y, pindirs), [4:0] 5-bit value.
Opcode 7: reserved (NOP).

Pins: the host talks SPI on ui[0] SCK, ui[1] CS_N, ui[2] MOSI and uo[7] MISO. Programs see 16 input pins (ui[7:0], then uio[7:0]) and drive 16 output pins (uo[6:0], then uio[7:0] with per-pin direction, which gives open-drain behaviour for I2C). All inputs pass through 2-flop synchronizers.

Host registers (24-bit SPI frame: write bit, 7-bit address, 16-bit data, SPI mode 0, SCK at most clk/8): 0x00 control, 0x01 clock divider, 0x02/0x03 pin configuration, 0x04 wrap, 0x05 TX FIFO, 0x06 RX FIFO, 0x07 status, 0x08/0x09 pin state/direction, 0x0A capture configuration, 0x0B capture FIFO, 0x20-0x3F instruction memory. The bit fields are listed in the header comment of src/project.v.

Capture unit: watches 8 consecutive input pins and records every change as a 16-bit record (8-bit tick delta, 8-bit pin values) in an 8-deep FIFO. One tick is 2^prescale clocks. If nothing changes for 255 ticks, a marker record with delta 255 is emitted, so absolute time can always be rebuilt by summing the deltas. It runs independently of the processor.

Reset: everything is initialised by rst_n. Outputs idle high and bidirectional pins start as inputs. The instruction memory is not cleared by reset and must be reloaded after power-up.

Tools: tools/pemu_asm.py assembles programs. programs/*.asm has working examples for UART TX/RX, SPI master (modes 0-3) and slave, I2C write and read, and a JTAG bit-stream engine.

## How to test

Load a program over the host SPI port (write the instruction memory, wrap, clock divider and pin configuration, then set enable in CTRL), write data words to the TX FIFO and read results from the RX FIFO. For simulation, run make in test/. See README.md for the verification approach.

## External hardware

None required. For I2C, add external pull-up resistors to the SDA and SCL lines.
