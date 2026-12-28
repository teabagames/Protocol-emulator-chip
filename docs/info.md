<!---
This file is used to generate your project datasheet.
-->

## How it works

Four small CPUs run 16-bit instructions based on the RP2040 PIO set. Each has its own 32-instruction
program, 16 config words, and 4-word TX and RX FIFOs. Any protocol pin can be given to any core.

On top of PIO-style bit handling, each core has:

- a delay field on every instruction that looks up one of seven 16-bit delays
- `WAIT` that can be ended by a second pin or by a timeout
- a line unit that does CRC (any polynomial up to 32 bits), bit stuffing, NRZI, inversion and
  differential output on single-bit `OUT` / `IN`, so a normal bit loop needs no extra instructions
- four flags (4-7) shared by all cores, so cores can start each other in the same clock

A microcontroller loads programs and moves data over SPI (mode 0, SCK at most clk / 8). The data part
of a transfer can use one or four wires. The command list is at the top of `src/host_spi.v` and the
config map is in `src/storage.v`.

## How to test

`cd test && make` runs the chip-level tests. The example programs are in `examples/` and are built with
`tools/peasm.py`: UART, SPI master and slave, I2C master,
10BASE-T transmit, USB low-speed transmit and receive, and CAN transmit.

On hardware: reset, read the ID (command 0xF0, address 0, expect 0x5045), load a program and config
into a stopped core, push data, then set its run bit.

## External hardware

- I2C: pull-up resistors on SDA and SCL
- CAN, USB and Ethernet: the matching transceiver or line driver
