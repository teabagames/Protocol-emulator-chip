# Example programs

Speeds assume a 60 MHz clock. The header of each file in `examples/` gives its pins, parameters and data format.

| Program | Speed | How it is set | Checked against |
|---|---|---|---|
| `uart_tx`, `uart_rx` | 115,200 baud (0.16% off) | `baud`, or `bit` in clocks | UART encoder and decoder |
| `spi_master` | 4.3 MHz at `half` = 6 | clock / (2 x `half` + 2) | SPI slave model, all four modes |
| `spi_slave` | 3 MHz tested | set by the other side | bytes, including one cut short |
| `i2c_master` | 408 kHz at `quarter` = 70 | clock / (2 x `quarter` + 7), measured with no stretching | I2C slave model that stretches the clock |
| `eth_tx` | 10 Mbit/s | fixed | Manchester decoder, CRC32 |
| `usb_ls_tx` | 1.5 Mbit/s | fixed | bit-exact against a software encoder |
| `usb_ls_rx` | 1.5 Mbit/s | fixed | packets from a sender 1.5% fast and 1.5% slow, and a bad CRC |
| `can_tx` | 500 kbit/s | `rate`, or `bit` in clocks | CAN decoder with destuffing and CRC15 |

For I2C at 400 kHz or below use `quarter` = 72 or more; for 100 kHz use 297.

## Limits
- **I2C**: single master only. It does not check whether another master is using the bus.
- **SPI slave**: receive only, mode 0.
- **Ethernet**: transmit only, frames in multiples of 4 bytes, and the host must keep the FIFO filled.
- **USB receive**: the host gives the packet length first, and restarts the core after each packet.
- **USB**: packets only. Handshakes and the rest of the USB protocol are up to the host.
- **CAN**: transmit only, standard IDs, no arbitration, so the chip must be the only sender.
