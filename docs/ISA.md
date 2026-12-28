# Instruction set and config words

The base is the RP2040 PIO instruction set. The encodings are not compatible with it.

```
 15 14 13 | 12   | 11 10 9 | 8 ... 0
 opcode   | side | delay   | operands
```

- **side**: with `side_en` = 1, this bit goes to the side pin in every clock the instruction runs or stalls, and it wins
  over any other write to that pin. With `side_pindir` = 1 it drives the pin's output enable instead (open drain).
- **delay**: 0 = none, 1 to 7 = config word 0 to 6. The delay starts after the instruction finishes.
- A **bit count** of 32 is written as 0.

| Opcode | Instruction | Bits 8:0 |
|---|---|---|
| 000 | `JMP` | `[8:6]` condition, `[4:0]` address |
| 001 | `WAIT` | `[8:7]` level, `[6:5]` source, `[4]` timeout, `[3]` abort, `[2:0]` index |
| 010 | `IN` | `[8:6]` source, `[4:0]` bit count |
| 011 | `OUT` | `[8:6]` destination, `[4:0]` bit count |
| 100 | `PUSH` / `PULL` | `[8]` 0 = PUSH, 1 = PULL, `[7]` block, `[4:0]` new threshold |
| 101 | `MOV` | `[8:6]` destination, `[5:3]` source, `[2:1]` operation |
| 110 | `IRQ` | `[8]` clear, `[7]` wait, `[2:0]` flag |
| 111 | `SET` | `[8:6]` destination, `[4:0]` value |

Codes:

| Code | JMP condition | IN / MOV source | OUT destination | MOV destination | SET destination |
|---|---|---|---|---|---|
| 0 | always | PINS | PINS | PINS | PINS |
| 1 | `!X` X is 0 | X | X | X | X |
| 2 | `X--` X not 0, then subtract 1 | Y | Y | Y | Y |
| 3 | `!ISRF` ISR not full | NULL (0) | NULL (discard) | none | LINE |
| 4 | `Y--` Y not 0, then subtract 1 | CRC | PINDIRS | none | PINDIRS |
| 5 | `X!=Y` | STATUS | PC | PC | none |
| 6 | `PIN` jmp_pin is high | ISR | ISR | ISR | none |
| 7 | `!OSRE` OSR not empty | OSR | none | OSR | none |

"None" has no effect on a register or pin (`OUT` still shifts the OSR).

## Details

**JMP.** `X--` and `Y--` test the old value and always subtract. After address 31, the program continues at 0.

**WAIT.** Level: 0 low, 1 high, 2 falling edge, 3 rising edge. Source: 0 GPIO (pin number), 1 PIN (`in_base` + index),
2 IRQ flag (low or high only), 3 PIN on either edge (level ignored).
- Waiting for a flag to be high clears it.
- With bit 3 set, the `abort_pin` meeting `abort_cond` ends the wait. With bit 4 set, `wait_timeout` clocks end it.
  Either one jumps to `abort_addr` and skips the delay. If the normal condition is true in the same clock, it wins.
- An edge that arrives while the previous instruction or its delay is still running is missed. Use a level when timing
  is tight.

**IN.** Shifts bits into the ISR, from the top if `isr_right` = 1, from the bottom otherwise. PINS starts at `in_base`.

**OUT.** Shifts bits out of the OSR, from the bottom if `osr_right` = 1, from the top otherwise. PINS starts at `out_base`.

**PUSH.** Sends the ISR to the RX FIFO, clears it, and sets the ISR threshold. If the FIFO is full: blocking waits,
non-blocking loses the word.

**PULL.** Loads the OSR from the TX FIFO and sets the OSR threshold. If the FIFO is empty: blocking waits, non-blocking
copies X into the OSR.

**MOV.** Operation: 0 copy, 1 invert, 2 reverse the bits. STATUS is all 1s when the TX FIFO is empty. Writing the ISR or
OSR sets its bit counter to 0. PINS writes `out_count` pins.

**IRQ.** Sets or clears a flag. With wait, it sets the flag, then stalls until the flag is cleared. Setting flags 4-7
sets them in all cores.

**SET LINE.** The bits can be combined: 
| Bit | Name | Effect |
|---|---|---|
| 0, 1 | `crc_zeros` = 2, `crc_ones` = 3 | Load the CRC with all 0s or all 1s |
| 2 | `restart` = 4 | Restart stuffing and set the NRZI level to bit 4 |
| 3 | `flip` = 8 | Invert the pin at `out_base` (and the next pin if `diff` = 1) |
| 4 | `level1` = 16 | The NRZI level used by `restart` |

## Config words
Sixteen words of 16 bits per core. They can only be written while the core is stopped, and are 0 after reset.

| Word | Bits | Field | Meaning |
|---|---|---|---|
| 0-6 | 15:0 | | Delay codes 1 to 7 |
| 7 | 15:0 | `wait_timeout` | Clocks before a WAIT times out, 0 = never |
| 8 | 4:0 | `isr_thresh` | ISR full after this many bits, 0 = 32, until the first PUSH |
| 8 | 9:5 | `osr_thresh` | OSR empty after this many bits, 0 = 32, until the first PULL |
| 8 | 10, 11 | `isr_right`, `osr_right` | 1 = shift right (least significant bit first) |
| 8 | 12 | `side_en` | Use the side bit |
| 8 | 13 | `side_pindir` | Side bit drives the output enable |
| 8 | 15:14 | `abort_cond` | 0 low, 1 high, 2 falling, 3 rising |
| 9 | 2:0, 5:3, 8:6, 11:9, 14:12 | `side_pin`, `out_base`, `set_base`, `in_base`, `jmp_pin` | Pin numbers |
| 10 | 2:0 | `set_count` | Pins written by SET |
| 10 | 6:3 | `out_count` | Pins written by MOV PINS |
| 10 | 9:7 | `abort_pin` | Pin watched during a WAIT |
| 10 | 14:10 | `abort_addr` | Where an ended WAIT jumps |
| 11 | 7:0, 15:8 | `init_oe`, `init_out` | Output enables and levels while stopped |
| 12 | 7:0 | `pin_mask` | Pins this core may drive |
| 13 | 0 | `nrzi` | 0 toggles the line, 1 holds it |
| 13 | 1 | `out_inv` | Invert OUT PINS and OUT PINDIRS |
| 13 | 2 | `diff` | Single-bit OUT PINS also drives the next pin, inverted |
| 13 | 5:3 | `stuff_len` | Equal bits before a stuff bit, 0 = off |
| 13 | 6 | `stuff_any` | 0 = count only 1s, 1 = count 0s and 1s |
| 13 | 7, 8 | `crc_out`, `crc_in` | Feed the CRC from single-bit OUT, from single-bit IN |
| 14, 15 | | `crc_poly` | Polynomial, low then high half, bit-reversed |

Bit-reversed polynomials: CRC32 `0xEDB88320`, CRC16-USB `0xA001`, CRC15-CAN `0x4CD1`.

Starting a core (run 0 to 1) begins at address 0 with X, Y, ISR, OSR, CRC and flags all 0, and the OSR empty.
