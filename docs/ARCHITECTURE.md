# Architecture

```mermaid
flowchart LR
  MCU[Microcontroller] -- "SPI, 1 or 4 data wires" --> HOST[host_spi]
  HOST --> C0[core 0]
  HOST --> C1[core 1]
  HOST --> C2[core 2]
  HOST --> C3[core 3]
  C0 & C1 & C2 & C3 <-- "shared flags 4-7" --> FL((flags))
  C0 & C1 & C2 & C3 --> MASK[pin masks, then OR]
  MASK --> PINS[8 protocol pins]
  PINS --> SYNC[2-stage synchronizer]
  SYNC --> C0 & C1 & C2 & C3
```

Inside one core:

```mermaid
flowchart LR
  PM[prog_mem 32 x 16] --> CPU[fullcpu]
  CFG[cfg_regs 16 x 16] --> CPU
  TX[TX FIFO 4 x 32] --> OSR[OSR]
  OSR --> LU[line unit]
  LU --> OUT[pins]
  IN[pins] --> LU
  LU --> ISR[ISR]
  ISR --> RX[RX FIFO 4 x 32]
  CPU --- OSR
  CPU --- ISR
```

| File | Contents |
|---|---|
| `src/project.v` | Chip pins, reset and pin synchronizers, four cores, pin sharing |
| `src/host_spi.v` | SPI slave that loads and controls the cores |
| `src/storage.v` | Latch storage, program memory, config registers, FIFOs, and `core`, which joins them to the CPU |
| `src/fullcpu.v` | Decoder, CPU and line unit |

## CPU
One instruction takes one clock, plus its delay, plus any stall. State per core:

- `X`, `Y`: 32-bit scratch registers
- `OSR`: 32-bit output shift register, filled by `PULL`, emptied by `OUT`
- `ISR`: 32-bit input shift register, filled by `IN`, emptied by `PUSH`
- a bit counter and threshold for each shift register, which drive the `!OSRE` and `!ISRF` jumps
- eight flags

There is no interrupt, stack or general arithmetic. `X--` and `Y--` in jumps are the only counters.

The program memory has one read port, always addressed by `pc`. While a core is stopped, its `pc` follows the host's address, which
is how the host reads a program back. A core starts and stops one clock after its run bit changes.

## Delay table
Each instruction has a 3-bit delay field. It picks 0 or one of seven 16-bit values from the config words,
so one instruction can wait up to 65,535 extra clocks. RP2040 PIO instead puts the delay in the instruction,
up to 31 clocks, and slows the whole state machine with a clock divider. With the table, a program can mix a
UART bit time and a one-clock step without a divider.

## Line unit
The line unit sits between the shift registers and the pins, and acts only on single-bit `OUT PINS` and `IN PINS`.

- **Stuffing, transmit.** After `stuff_len` equal bits, the next `OUT PINS, 1` sends the opposite bit and leaves the
  OSR alone. While a stuff bit is due, `!OSRE` stays true, so the loop runs once more, even after the last data bit.
- **Stuffing, receive.** The matching `IN PINS, 1` drops the stuff bit. If that bit is wrong, flag 3 is set, and bits
  are dropped until the line changes.
- **CRC.** A 32-bit register with a programmable polynomial takes one bit per step and skips stuff bits. Polynomials
  are written bit-reversed, so the first CRC bit on the wire is always bit 0, for any width up to 32.
- **NRZI, inversion, differential output.** Applied last on output and first on input.
- **Flip.** `SET LINE, flip` inverts the output pin, which makes the second half of a Manchester bit.

A normal two-instruction bit loop (`OUT`, `JMP !OSRE`) therefore gets stuffing and CRC with no extra instructions.

## WAIT that can end early
A `WAIT` can also end when a second pin meets a condition, or after a set number of clocks. Both jump to `abort_addr`.
The SPI slave uses the first to notice chip select going high in the middle of a byte. The USB receiver uses the
second to sample bits that have no edge.

## Storage in latches
Programs, config words and the TX FIFO are only written by the host, so they are stored in latches, which are much smaller than
flip-flops. A latch follows its input while its enable is high, so the enable must have no glitches and the data must stay still
until the enable is low again. Each row's enable comes straight from a flip-flop and lasts one clock, and the host's data register
does not change for several clocks after a write. During reset every row is open and the data is 0, which clears everything.

The RX FIFO uses flip-flops, because the CPU can push into it on consecutive clocks with changing data.

## Cores working together
- **Pins.** Each core has a pin mask. A core drives a pin only if its mask and its output enable are both 1. The masked
  outputs are ORed, so two cores should not own the same pin.
- **Flags 4-7.** Raising one raises it in every core in the same clock, so one core can start the others together.
  Flags 0-3 are private to a core, and set the chip's `IRQ` pin.

## Timing at the pins
- An output changes on the clock edge that ends its instruction.
- An input passes through two flip-flops, so a program sees it 2 to 3 clocks late.
