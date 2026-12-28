#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""peasm: assembler for the protocol emulator. Needs only Python 3.8+. Syntax: docs/ASSEMBLER.md

  peasm.py examples/uart_tx.pe                      listing
  peasm.py examples/uart_tx.pe -D pin=3 -f c        C header, with a parameter changed
Formats: list, c, json, hex (32 program words, then 16 config words)."""
import argparse, ast, json, operator, re, sys

class AsmError(Exception): pass

# ---------------- expressions: integers, names and + - * // % << >> & | ^ ~ ( ) ----------------
_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.FloorDiv: operator.floordiv,
        ast.Mod: operator.mod, ast.LShift: operator.lshift, ast.RShift: operator.rshift,
        ast.BitAnd: operator.and_, ast.BitOr: operator.or_, ast.BitXor: operator.xor}
_UN = {ast.USub: operator.neg, ast.UAdd: operator.pos, ast.Invert: operator.invert}
LINE = dict(crc_zeros=2, crc_ones=3, restart=4, flip=8, level1=16)

def evaluate(text, names):
    def go(n):
        if isinstance(n, ast.Expression): return go(n.body)
        if isinstance(n, ast.Constant) and type(n.value) is int: return n.value
        if isinstance(n, ast.Name):
            if n.id in names: return names[n.id]
            raise AsmError(f"unknown name '{n.id}'")
        if isinstance(n, ast.BinOp) and type(n.op) in _BIN:
            a, b = go(n.left), go(n.right)
            if type(n.op) in (ast.FloorDiv, ast.Mod) and b == 0: raise AsmError("division by zero")
            if type(n.op) in (ast.LShift, ast.RShift) and not 0 <= b <= 64: raise AsmError("bad shift")
            return _BIN[type(n.op)](a, b)
        if isinstance(n, ast.UnaryOp) and type(n.op) in _UN: return _UN[type(n.op)](go(n.operand))
        raise AsmError(f"cannot evaluate '{text}'")
    try: return go(ast.parse(text.strip(), mode='eval'))
    except SyntaxError: raise AsmError(f"bad expression '{text}'") from None

# ---------------- config words: {word: [(name, bits), ...]} from bit 0 up ----------------
FIELDS = {7: [('wait_timeout', 16)],
  8: [('isr_thresh', 5), ('osr_thresh', 5), ('isr_right', 1), ('osr_right', 1), ('side_en', 1), ('side_pindir', 1), ('abort_cond', 2)],
  9: [('side_pin', 3), ('out_base', 3), ('set_base', 3), ('in_base', 3), ('jmp_pin', 3)],
  10: [('set_count', 3), ('out_count', 4), ('abort_pin', 3), ('abort_addr', 5)],
  11: [('init_oe', 8), ('init_out', 8)], 12: [('pin_mask', 8)],
  13: [('nrzi', 1), ('out_inv', 1), ('diff', 1), ('stuff_len', 3), ('stuff_any', 1), ('crc_out', 1), ('crc_in', 1)]}
WIDTH = {n: b for fs in FIELDS.values() for n, b in fs}; WIDTH['crc_poly'] = 32
DEFAULTS = dict(set_count=1, out_count=1)

JMP = {'!x': 1, 'x--': 2, '!isrf': 3, 'y--': 4, 'x!=y': 5, 'pin': 6, '!osre': 7}
SRC = dict(pins=0, x=1, y=2, null=3, crc=4, status=5, isr=6, osr=7)
OUT = dict(pins=0, x=1, y=2, null=3, pindirs=4, pc=5, isr=6)
MOV = dict(pins=0, x=1, y=2, pc=5, isr=6, osr=7)
SET = dict(pins=0, x=1, y=2, line=3, pindirs=4)
LEVEL = dict(low=0, high=1, fall=2, rise=3)
COND = dict(low=0, high=1, fall=2, rise=3)               # also usable as abort_cond values

class Program:
    def __init__(s): s.name, s.code, s.config, s.delays, s.labels, s.lines = 'program', [], [], [], {}, []

def _pick(table, word, what):
    if word not in table: raise AsmError(f"{what} must be one of: {', '.join(table)}")
    return table[word]
def _range(v, lo, hi, what):
    if not lo <= v <= hi: raise AsmError(f"{what} is {v}, must be {lo} to {hi}")
    return v

def _encode(op, a, ev, here):
    """Returns the instruction without its delay and side bits."""
    def need(k):
        if len(a) < k: raise AsmError(f"'{op}' needs more operands")
    def count(t): return _range(ev(t), 1, 32, "bit count") & 31
    def tail(k):                                         # everything from k on is one expression
        return ' '.join(a[k:])
    if op == 'nop':
        if a: raise AsmError("'nop' takes no operands")
        return 0xA000 | 2 << 6 | 2 << 3                  # mov y y
    if op == 'jmp':
        need(1); c = 0
        if a[0] in JMP and len(a) > 1: c = JMP[a[0]]; a = a[1:]
        return c << 6 | _range(ev(' '.join(a)), 0, 31, "jump address")
    if op == 'wait':
        need(3); esc = 0
        while a[-1] in ('abort', 'timeout'): esc |= dict(abort=8, timeout=16)[a.pop()]
        need(3); i = _range(ev(tail(2)), 0, 7, "index")
        if a[0] == 'edge':
            if a[1] != 'pin': raise AsmError("'wait edge' only works on 'pin'")
            return 0x2000 | 3 << 5 | esc | i
        lvl, src = _pick(LEVEL, a[0], "level"), _pick(dict(gpio=0, pin=1, irq=2), a[1], "source")
        if src == 2 and lvl > 1: raise AsmError("IRQ flags can only be waited on as low or high")
        return 0x2000 | lvl << 7 | src << 5 | esc | i
    if op == 'in':  need(2); return 0x4000 | _pick(SRC, a[0], "source") << 6 | count(tail(1))
    if op == 'out': need(2); return 0x6000 | _pick(OUT, a[0], "destination") << 6 | count(tail(1))
    if op in ('push', 'pull'):
        blk = 1
        if a and a[-1] == 'noblock': blk = 0; a = a[:-1]
        return 0x8000 | (op == 'pull') << 8 | blk << 7 | (count(' '.join(a)) if a else 0)
    if op == 'mov':
        need(2); s, m = ''.join(a[1:]), 0
        if s.startswith('~'): s, m = s[1:], 1
        elif s.startswith('::'): s, m = s[2:], 2
        return 0xA000 | _pick(MOV, a[0], "destination") << 6 | _pick(SRC, s, "source") << 3 | m << 1
    if op == 'irq':
        need(2); return 0xC000 | _pick(dict(set=0, wait=128, clear=256), a[0], "action") | _range(ev(tail(1)), 0, 7, "flag")
    if op == 'set': need(2); return 0xE000 | _pick(SET, a[0], "destination") << 6 | _range(ev(tail(1)), 0, 31, "value")
    raise AsmError(f"unknown instruction '{op}'")

def assemble(text, params=None, filename='<text>'):
    """Assemble source text. params overrides .param values. Returns a Program."""
    p, names, given, cfg, ins = Program(), dict(LINE), dict(params or {}), {}, []
    unused, no = set(given), 0
    def fail(e): raise AsmError(f"{filename}:{no}: {e}")
    def define(n, v):
        if not re.fullmatch(r'[A-Za-z_]\w*', n): raise AsmError(f"bad name '{n}'")
        if n in names or n in p.labels: raise AsmError(f"'{n}' is defined twice")
        names[n] = v
    try:
        for no, raw in enumerate(text.splitlines(), 1):             # pass 1: names and labels
            s = raw.split(';')[0].strip()
            m = re.match(r'([A-Za-z_]\w*):\s*(.*)', s)
            if m:
                if m[1] in names or m[1] in p.labels: raise AsmError(f"'{m[1]}' is defined twice")
                p.labels[m[1]] = len(ins); s = m[2]
            if not s: continue
            if s[0] == '.':
                d, _, rest = s.partition(' ')
                if d == '.program': p.name = rest.strip()
                elif d in ('.param', '.def'):
                    n, eq, v = rest.partition('=')
                    if not eq: raise AsmError(f"use: {d} name = value")
                    n = n.strip(); v = evaluate(v, names)
                    if d == '.param' and n in given: v = given[n]; unused.discard(n)
                    define(n, v)
                elif d == '.config':
                    n, _, v = rest.strip().partition(' ')
                    if n not in WIDTH: raise AsmError(f"unknown config field '{n}'")
                    if n in cfg: raise AsmError(f"config field '{n}' is set twice")
                    cfg[n] = (no, v)
                else: raise AsmError(f"unknown directive '{d}'")
            else: ins.append((no, s))
        no = 0
        if unused: raise AsmError(f"no such .param: {', '.join(sorted(unused))}")
        if not ins: raise AsmError("no instructions")
        if len(ins) > 32: raise AsmError(f"{len(ins)} instructions, the limit is 32")
        names.update(p.labels); ev = lambda t: evaluate(t, names)
        val = dict(DEFAULTS); names_c = {**names, **{k: v for k, v in COND.items() if k not in names}}
        for n, (no, v) in cfg.items(): val[n] = _range(evaluate(v, names_c), 0, (1 << WIDTH[n]) - 1, n)
        for pc, (no, s) in enumerate(ins):                         # pass 2: encode
            d, side = 0, None
            m = re.search(r'\[(.*)\]\s*$', s)
            if m: d = _range(ev(m[1]), 0, 65535, "delay"); s = s[:m.start()].strip()
            m = re.search(r'\sside\s+(\S.*)$', s)
            if m: side = _range(ev(m[1]), 0, 1, "side value"); s = s[:m.start()].strip()
            if val.get('side_en') and side is None: raise AsmError("side_en is on, so every instruction needs 'side 0' or 'side 1'")
            if side is not None and not val.get('side_en'): raise AsmError("'side' needs .config side_en 1")
            if d and d not in p.delays:
                p.delays.append(d)
                if len(p.delays) > 7: raise AsmError("more than 7 different delays in one program")
            w = s.split(); word = _encode(w[0], w[1:], ev, pc)
            p.code.append(word | (side or 0) << 12 | (p.delays.index(d) + 1 if d else 0) << 9)
            p.lines.append((no, ins[pc][1]))
    except AsmError as e: fail(e)
    c = [0] * 16
    for i, d in enumerate(p.delays): c[i] = d
    for a, fs in FIELDS.items():
        pos = 0
        for n, b in fs: c[a] |= val.get(n, 0) << pos; pos += b
    c[14], c[15] = val.get('crc_poly', 0) & 0xFFFF, val.get('crc_poly', 0) >> 16
    p.config = c
    return p

def assemble_file(path, **params):
    with open(path) as f: return assemble(f.read(), params, path)

# ---------------- output ----------------
def listing(p):
    at = {}
    for n, a in p.labels.items(): at.setdefault(a, []).append(n)
    out = [f"; {p.name}: {len(p.code)} of 32 instructions, {len(p.delays)} of 7 delays"]
    for a, (w, (_, src)) in enumerate(zip(p.code, p.lines)):
        out += [f"{n}:" for n in at.get(a, [])] + [f"  {a:2}  {w:04x}   {src}"]
    return '\n'.join(out + ["; config words 0-15"] + ['  ' + ' '.join(f"{v:04x}" for v in p.config[i:i+8]) for i in (0, 8)])
def c_header(p):
    n = re.sub(r'\W', '_', p.name); row = lambda v: ', '.join(f"0x{x:04X}" for x in v)
    return '\n'.join(["#pragma once", "#include <stdint.h>", f"// Generated by peasm.py from {p.name}. Do not edit.",
        f"#define {n.upper()}_LEN {len(p.code)}", *[f"#define {n.upper()}_ADDR_{l.upper()} {a}" for l, a in p.labels.items()],
        f"static const uint16_t {n}_program[] = {{{row(p.code)}}};", f"static const uint16_t {n}_config[16] = {{{row(p.config)}}};"])

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('source'); ap.add_argument('-D', action='append', default=[], metavar='NAME=VALUE', help="set a .param")
    ap.add_argument('-f', choices=['list', 'c', 'json', 'hex'], default='list'); ap.add_argument('-o', help="output file")
    a = ap.parse_args()
    try:
        par = {}
        for d in a.D:
            n, eq, v = d.partition('=')
            if not eq: raise AsmError(f"-D {d}: use NAME=VALUE")
            par[n] = evaluate(v, {})
        p = assemble_file(a.source, **par)
    except (AsmError, OSError) as e: sys.exit(f"error: {e}")
    if a.f == 'list': t = listing(p)
    elif a.f == 'c': t = c_header(p)
    elif a.f == 'json': t = json.dumps(dict(name=p.name, program=p.code, config=p.config, labels=p.labels))
    else: t = '\n'.join(f"{v:04x}" for v in p.code + [0] * (32 - len(p.code)) + p.config)
    if a.o:
        with open(a.o, 'w') as f: f.write(t + '\n')
    else: print(t)

if __name__ == '__main__': main()
