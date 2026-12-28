# Assembler

`tools/peasm.py` turns a `.pe` file into 16-bit instructions and config words. It needs only Python 3.8 or later.

```sh
python3 tools/peasm.py FILE [-D NAME=VALUE]... [-f list|c|json|hex] [-o OUTPUT]
```
`-D` changes a `.param` without editing the file. `c` writes a header with the program, the config and the address of
every label. `hex` writes 32 program words followed by 16 config words.

## A complete program
```
.program blink
.param pin = 0
.config set_base pin
.config init_oe  1 << pin       ; output
.config pin_mask 1 << pin       ; this core owns the pin

loop:  set pins 1  [999]        ; high for 1000 clocks
       set pins 0  [998]        ; low for 999, plus the jump
       jmp loop
```

## Lines
| Line | Meaning |
|---|---|
| `.program name` | Name used in the output |
| `.param name = value` | A constant that `-D` can change |
| `.def name = value` | A fixed constant |
| `.config field value` | A config field from [ISA.md](ISA.md). `set_count` and `out_count` default to 1, the rest to 0 |
| `label:` | Names the next instruction |
| `; text` | Comment |

Values are whole-number expressions with `+ - * // % << >> & | ^ ~ ( )`. Config values can use labels, and `abort_cond`
accepts `low`, `high`, `fall` and `rise`.

## Instructions
```
jmp [!x | x-- | !isrf | y-- | x!=y | pin | !osre] target
wait low|high|fall|rise gpio|pin|irq index [abort] [timeout]
wait edge pin index [abort] [timeout]
in   pins|x|y|null|crc|status|isr|osr  count
out  pins|x|y|null|pindirs|pc|isr      count
push [threshold] [noblock]
pull [threshold] [noblock]
mov  pins|x|y|pc|isr|osr  [~|::]source        ~ inverts, :: reverses the bits
irq  set|wait|clear flag
set  pins|x|y|pindirs value
set  line crc_zeros | crc_ones | restart | flip | level1     (join with |)
nop
```
After any instruction:
- `side 0` or `side 1` sets the side pin. With `.config side_en 1`, every instruction needs it.
- `[n]` adds n clocks. The assembler puts the value in the delay table. A program can use up to seven different
  delays, and `[0]` is free.

The assembler rejects programs over 32 instructions, too many delays, values out of range, unknown or repeated names,
and missing side values. Errors give the file and line.

## Writing a new protocol
1. Set the pins: `pin_mask`, the base pins, and `init_oe` / `init_out` for the idle state.
2. Write the loop for one bit, and count its clocks: one per instruction plus delays.
3. Give every path through the loop the same length. `eth_tx.pe` and `usb_ls_tx.pe` show how, using small detours.
4. Use `PULL n` and `PUSH n` to set how many bits each word holds.
5. If the protocol has stuffing or a CRC, turn on the line unit and use single-bit `OUT PINS` or `IN PINS`.
