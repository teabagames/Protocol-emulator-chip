# A protocol emulator that does CRC and bit stuffing inside the bit loop

Haitham A Natsheh

## Summary
This chip has four small CPUs that emulate serial protocols on eight shared pins. The instruction set starts from the
RP2040's PIO, which is good at moving bits with exact timing but leaves CRCs, bit stuffing and line coding to
software or the host. I kept the short programs and added hardware for those jobs, placed so that a normal bit loop uses it
without extra instructions.

In simulation it sends 10 Mbit/s Ethernet, UART, I2C and SPI at the same time. It also sends and receives USB
low-speed packets and sends CAN frames.

## Why start from PIO
Fixed UART, SPI and I2C blocks are fast to build, but each one does a single job. A general CPU can do anything, but is too
slow to control pins every few clocks. PIO sits in between: a few instructions that shift bits, wait for pins and jump, each
taking one clock. That makes timing something you can count.

I wanted to keep that property and remove the limits I hit while writing real protocols.

## What is new compared with PIO

### 1. A delay table instead of a clock divider
In PIO a delay is at most 31 clocks, so slow protocols need a clock divider that slows down the whole program. Here each
instruction has a 3-bit field that picks one of seven 16-bit delays. A UART bit of 520 clocks and a one-clock step can sit in
the same loop. The cost is 112 config bits per core. The limit is seven different delays per program, and the
largest example uses five.

### 2. Bit stuffing that the program does not see
USB and CAN add an extra bit after a run of equal bits. In software this means counting and branching on every bit.

Here, when a stuff bit is due, the next single-bit `OUT` sends it and leaves the data alone. The hard case is a stuff bit
after the *last* data bit, because the loop has already run out of data. I solved it by making the "not empty" condition
stay true while a stuff bit is due. The usual loop then runs one more time without knowing why:

```
send:  out pins 1   [delay]
       jmp !osre send
```

Receiving works the same way in reverse. The CRC skips stuff bits in both directions.

### 3. One CRC unit for every width
The CRC register shifts right and uses a bit-reversed polynomial. The first CRC bit on the wire is then always bit 0, so the
same hardware handles CRC5 up to CRC32. The all-ones start value is worked out from the top bit of the
polynomial, so no width setting is needed. I tested CRC15 (CAN), CRC16 (USB) and CRC32 (Ethernet).

### 4. WAIT that can give up
A PIO `WAIT` watches one thing and can hang forever. An SPI slave waiting for a clock edge then never notices that chip
select went away. Here a `WAIT` can also end on a second pin or after a timeout.

My first design used a single on/off setting and a pin level. It could not detect an I2C STOP, which is SDA *rising* while
SCL is high: SDA is also high during every normal 1 bit. So the second condition can be an edge, and each `WAIT` chooses for
itself, using two instruction bits that were unused.

The timeout turned out to be a simple form of clock recovery. The USB receiver waits for an edge, and lines up again whenever
one arrives. If none comes within a bit time, it samples anyway. In simulation it accepts a sender that is 1.5% fast or
slow.

### 5. Four separate programs, started in the same clock
PIO's four state machines share 32 instructions. Here each core has its own 32. Flags 4-7 are shared, and raising one starts
every waiting core in the same clock.

## Results

| | Value |
|---|---|
| Process and size | IHP CMOS5L, 8x4 tiles |
| Cores | 4 |
| Standard cells after layout | 38,705, including 2,758 hold buffers |
| Cell area after layout | 0.556 mm² of 1.208 mm² (46.0% utilization) |
| Setup slack at 60 MHz, slow corner (1.08 V, 125 °C) | +1.20 ns |
| Setup slack at 60 MHz, typical corner (1.20 V, 25 °C) | +6.79 ns |
| Worst hold slack, fast corner (1.32 V, -40 °C) | +0.099 ns |
| Setup, hold, DRC, LVS and antenna violations | 0 |
| Estimated power, typical corner | 12.2 mW (the tool's default activity, not a measured workload) |
| GDS, precheck, gate-level test | Pass, commit `0a56f3a`: [gds workflow](https://github.com/teabagames/Protocol-emulator-chip/actions/workflows/gds.yaml) |

One warning remains: 760 pins at the slow corner have edges slower than the 0.75 ns target. That target is a setting in this project's own
config, there to guide the tools, and setup and hold still pass with those edges included.

### Making four cores fit
The first official run failed in placement. The cells took 1.03 mm² of the 1.21 mm² available, and with room for pins the
placer counted 92%. Two changes fixed the size without removing a feature:

1. **Synthesis setting.** The flow's default strategy, `DELAY 4`, aims for speed and added tens of thousands of buffers. This design does
   not need the speed. `AREA 0` brought the estimate down to 0.63 mm².
2. **Latches instead of flip-flops** for the 3,584 bits that only the host writes. That brought it to 0.49 mm², and the shorter
   shifters described below to 0.455 mm². Layout then added buffers, for a final 0.556 mm². The write timing that makes the latches safe is
   described in `docs/ARCHITECTURE.md`.

### Closing timing
The second official run fitted and passed DRC, LVS, antenna and hold checks, but missed setup by 7.9 ns at the slow corner (1.08 V, 125 °C). At
the typical corner it met 60 MHz with 1.3 ns to spare. The slowest path showed small gates driving long wires, with signal edges of up to
4.7 ns. There were two causes:

- **Wire load.** The process file gives about 0.09 fF per µm of wire. Extracting a small routed block gave about 0.155, so the flow planned
  for wires 40% too light and its timing repair added no buffers.
- **Slow edges.** The cell library allows edges of 2.5 ns, so weak gates on long wires counted as acceptable.

The fix is in `src/config.json`: a heavier wire load for the slow corner only, a 0.75 ns edge limit, timing-driven placement and 2 ns of extra
setup margin. The fast corner keeps the light value, because that is the safe side for hold.

That cut the miss from 7.9 ns to 1.1 ns, and the typical corner now had 5.4 ns to spare. All 164 failing paths started at one core's run bit,
so the rest was fixed in the Verilog:

- **Instruction fetch.** The program memory address was chosen between `pc` and the host's address, using the run bit, on every fetch. Now
  `pc` is the only address, and it follows the host while the core is stopped.
- **`IN` shifter.** It used two barrel shifters in a row. Since 32 - n is just -n in 5 bits, one is enough.
- **`PUSH` and `PULL`** no longer wait for the `WAIT` logic.

Yosys proved that the last two changes leave the CPU's behavior the same for every state and input. The next official run passed, with
1.20 ns to spare at the slow corner.

Before the first official run I did a trial layout of a one-core version with OpenROAD. After global routing it met 60 MHz with 3.9 ns
of setup slack. I stopped it before detailed routing finished, so this is an estimate and not a sign-off result.
The trial also showed that layout added 44% to the cell area, mostly buffers that fix hold timing. That made area, not speed,
the main risk for four cores.

## Verification

| Level | What | Result |
|---|---|---|
| Unit | CPU: 15 tests. Storage: 3 tests. FIFO: 5,000 random clocks against a Python queue | Pass |
| Chip | 12 tests that use only the chip's pins | Pass |
| Chip, assembled | The same 12 tests, with every program built by the assembler from `examples/` | Pass |
| Gates | The same 12 tests on the synthesized netlist, using IHP's cell models | Pass |
| Gates after layout | The same 12 tests on the final netlist, run by the Tiny Tapeout flow | Pass |

**Testing through the pins.** The chip tests load programs over SPI and watch the pins, as a real host would. They never look
at internal signals, so the same files run on the Verilog and on the gates.

**Independent models.** Each protocol is checked by a Python model of the other side: a slave that stretches the I2C clock, a
Manchester decoder, a CAN decoder that removes stuffing, and a USB encoder compared bit by bit. CRCs are checked
in software.

**Aiming at hard cases.** The USB test searches for a payload whose CRC ends in six 1s, which forces a stuff bit after the last
bit of the packet. The CAN test sends all-0 and all-1 data. The host test cuts a read off in the middle of a word and
checks that nothing is lost.

### Bugs found
| Bug | How it showed | Fix |
|---|---|---|
| Bit counters were 6 bits, so 32 + 32 wrapped to 0 | A full register looked empty | Compare in 7 bits |
| The host could clear flags but not set them | A program waiting for the host hung forever | Added a set input |
| Flags survived a stop | The next program could start with an old flag | Clear them on stop |
| Edge waits miss an edge during the previous instruction | Sweep of edge timing against the program | Kept, documented, and examples use level waits where it matters |
| The first layout did not fit | Placement failed at 92% full | Area-first synthesis, latches for host-written storage |
| Setup missed by 7.9 ns, then 1.1 ns, at the slow corner | Timing reports of the second and third layouts | Realistic wire load and edge limit in the flow settings, then shorter paths in the CPU |
| Ethernet test failed after 8 words | The test host polled too slowly and the FIFO ran dry | Stream using the TX_FULL pin |

### What was not verified
- No formal proof that the CPU meets its specification (only that the timing changes kept its behavior), no coverage measurements and no random instruction testing against a CPU model.
- No timing-annotated gate simulation.
- Nothing has run on an FPGA or against real devices.

## Limits
- Ethernet and CAN only transmit, and CAN has no arbitration.
- The USB receiver needs the packet length in advance and a restart after each packet.
- The FIFOs hold four words, so fast streams need a host that keeps up.
- There is no automatic push or pull, so tight loops need extra instructions at word boundaries. PIO is better here.

## Use of AI tools
I used Claude (Anthropic):

- **My part:** choosing PIO as the base and putting a delay in every instruction, and the first version of the CPU, the `WAIT` escapes, line unit, storage, top module
- **Written by Claude, at my direction:** the review of that CPU and its fixes, host interface, assembler, example programs, tests, documentation, the area and timing fixes, and the first draft of this write-up.

Other tools: Icarus Verilog, cocotb, Verilator (lint), Yosys, OpenROAD, and the Tiny Tapeout flow.
