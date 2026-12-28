# Host interface

A microcontroller controls the chip over SPI: mode 0, most significant bit first, SCK at most clk / 8.

| Pin | Signal | Pin | Signal |
|---|---|---|---|
| `ui[0]` | SCK | `uo[3:0]` | Data out, `uo[0]` = MISO |
| `ui[1]` | CS# | `uo[4]` | IRQ: a flag 0-3 is set in some core |
| `ui[5:2]` | Data in, `ui[2]` = MOSI | `uo[5]` | RX_READY: some core has received data |
| `uio[7:0]` | Protocol pins | `uo[6]` | TX_FULL: TX FIFO of the core last addressed |
| | | `uo[7]` | RUNNING: some core is running |

## Transfers
CS# low, command byte, address byte, data words, CS# high. Data words can repeat, and the address goes up by one each time.

Command byte: `[7:4]` operation, `[3]` 1 = data on four wires, `[1:0]` core. The command and address bytes always use one wire.

| Op | Name | Data | Effect |
|---|---|---|---|
| 1 | WR_PROG | 16 bits | Write instructions, ignored while the core runs |
| 2 | WR_CFG | 16 bits | Write config words, ignored while the core runs |
| 3 | RD_PROG | 16 bits | Read instructions, only valid while the core is stopped |
| 4 | RD_CFG | 16 bits | Read config words |
| 5 | TX_PUSH | 32 bits | Add to the TX FIFO, ignored if it is full |
| 6 | RX_POP | 32 bits | Read from the RX FIFO, 0 if it is empty |
| 7 | RUN | 8 bits | Bits 3:0 = run bit of each core |
| 8 | FLUSH | 8 bits, any value | Empty both FIFOs |
| 9 | IRQ_SET | 8 bits | Set the flags that are 1 |
| A | IRQ_CLR | 8 bits | Clear the flags that are 1 |
| B | STATUS | 16 bits | `[15:8]` flags, `[7]` running, `[6:4]` RX words, `[2:0]` TX words |
| F | ID | 16 bits | Always `0x5045` |

If CS# goes high in the middle of a word, that word is ignored. An RX word is removed only once it is fully read.

## Example: send "H" from a UART on core 0
```
F0 00 | read 2 bytes            expect 50 45
10 00 | 8188 E200 6401 00C2 E601 0000      program (peasm.py examples/uart_tx.pe)
20 00 | 16 config words
50 00 | 00000048                data
70 00 | 01                      run core 0
```

## Notes
- Data can be loaded into the TX FIFO before the core starts.
- Stopping a core does not empty its FIFOs. Use FLUSH before loading another program.
- RUN sets all four run bits at once, so include the cores that should keep running.
- For fast streams, keep one four-wire TX_PUSH transfer open, and check TX_FULL at least 8 clocks after each word.
  Ethernet needs this: it uses one word every 192 clocks.

`test/pe.py` has a working host driver in Python (`Chip`) that can be ported to a microcontroller.
