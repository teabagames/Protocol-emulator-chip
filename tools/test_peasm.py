# SPDX-License-Identifier: Apache-2.0
"""Checks the assembler: python3 tools/test_peasm.py (needs cocotb installed for the hand-coded programs)."""
import os, sys
R = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path[:0] = [os.path.join(R, 'tools'), os.path.join(R, 'test')]
from peasm import assemble, AsmError
import pe, test_examples as t

def plain(code, cfg): return [(w & ~0xE00, cfg[(w >> 9 & 7) - 1] if w >> 9 & 7 else 0) for w in code], cfg[7:]
cases = [('uart_tx', (3, 520)), ('uart_rx', (1, 520)), ('spi_slave', (0,)), ('i2c_master', (2, 70)), ('eth_tx', (0,)),
         ('usb_ls_tx', (0,)), ('usb_ls_rx', (0,)), ('can_tx', (0, 1, 120))] + [('spi_master', (4, m >> 1, m & 1, 6)) for m in range(4)]
for n, a in cases: assert plain(*t.asm[n](*a)) == plain(*t.hand[n](*a)), n
print(f"{len(cases)} example programs match the hand-coded versions")

one = lambda s: assemble(s).code[0]
enc = {'jmp x!=y 7': pe.JMP('xney', 7), 'jmp !x 3': pe.JMP('nx', 3), 'wait rise gpio 6 abort timeout': pe.WAIT('rise', 'gpio', 6, ab=1, to=1),
  'wait high irq 5': pe.WAIT('high', 'irq', 5), 'wait edge pin 2 timeout': pe.WAIT('edge', 'pin', 2, to=1), 'in crc 32': pe.IN('crc', 32),
  'out null 7': pe.OUT('null', 7), 'push noblock': pe.PUSH(blk=0), 'pull 9 noblock': pe.PULL(9, blk=0), 'mov pc x': pe.MOV('pc', 'x'),
  'mov x ::osr': pe.MOV('x', 'osr', 2), 'mov y ~status': pe.MOV('y', 'status', 1), 'irq wait 3': pe.IRQ(3, w=1), 'irq clear 7': pe.IRQ(7, clr=1),
  'set line flip | crc_ones': pe.SET('line', 11), 'nop': pe.MOV('y', 'y')}
for s, w in enc.items(): assert one(s) == w, (s, hex(one(s)), hex(w))
bad = ['jmp 32', 'jmp nowhere', 'set x 32', 'out pins 33', 'out pins 0', 'mov crc x', 'wait rise irq 1', 'frob', 'set pins 1 side 1', '.config foo 1',
       '.config stuff_len 8\nnop', 'nop\n' * 33, 'a: nop\na: nop', 'nop [70000]', '\n'.join(f'nop [{i}]' for i in range(1, 9)), '.config side_en 1\nnop', '', 'wait edge irq 1', 'set x 1 // 0']
for s in bad:
    try: assemble(s)
    except AsmError: continue
    raise SystemExit(f"accepted bad input: {s!r}")
print(f"{len(enc)} encodings and {len(bad)} error cases ok")
