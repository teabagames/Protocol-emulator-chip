![](../../workflows/gds/badge.svg) ![](../../workflows/test/badge.svg) ![](../../workflows/examples/badge.svg) ![](../../workflows/docs/badge.svg)

# Four-core protocol emulator

A chip that can be programmed to speak serial protocols. Four small CPUs, each with its own program, share
eight protocol pins. CRC, bit stuffing and line coding are done in hardware inside the normal bit loop.
Built for Tiny Tapeout (IHP CMOS5L, 8x4 tiles) and Jane Street's protocol emulator competition.

| Protocol | Program | Instructions |
|---|---|---|
| UART transmit / receive | `uart_tx.pe`, `uart_rx.pe` | 6 / 8 |
| SPI master, modes 0-3, full duplex | `spi_master.pe` | 8 |
| SPI slave receive | `spi_slave.pe` | 8 |
| I2C master, clock stretching, repeated start | `i2c_master.pe` | 18 |
| 10BASE-T Ethernet transmit | `eth_tx.pe` | 29 |
| USB low-speed transmit / receive | `usb_ls_tx.pe`, `usb_ls_rx.pe` | 27 / 17 |
| CAN 2.0A transmit | `can_tx.pe` | 22 |

All of these are tested in simulation. None has run on real hardware yet.

## Documentation
- [Write-up](WRITEUP.md): design choices, verification, results and limits
- [Architecture](docs/ARCHITECTURE.md)
- [Instruction set and config words](docs/ISA.md)
- [Assembler](docs/ASSEMBLER.md)
- [Host interface](docs/HOST.md)
- [Example programs](docs/PROGRAMS.md)

## Quick start
```sh
python3 tools/peasm.py examples/uart_tx.pe -D pin=3        # assemble, print a listing
python3 tools/peasm.py examples/uart_tx.pe -f c            # C header for a microcontroller

pip install -r test/requirements.txt                       # plus Icarus Verilog
cd test && make                                            # chip-level tests
make COCOTB_TEST_MODULES=test_examples                     # the same tests, programs built from examples/*.pe
make -C unit                                               # unit tests
```

## Layout
`src/` Verilog, `tools/` assembler, `examples/` programs, `test/` tests, `docs/` documentation.

Licence: Apache-2.0.
