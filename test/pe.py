"""Protocol emulator: instruction encoders, config packer and host driver (chip pins only)."""
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ClockCycles
import cocotb

# ---------------- instructions ----------------
def _i(op, ss, d, f): return (op << 13) | (ss << 12) | (d << 9) | f
_C = dict(al=0, nx=1, xd=2, nisrf=3, yd=4, xney=5, pin=6, nosre=7)
_S = dict(pins=0, x=1, y=2, null=3, crc=4, status=5, isr=6, osr=7)
_D = dict(pins=0, x=1, y=2, null=3, pindirs=4, pc=5, isr=6)
_M = dict(pins=0, x=1, y=2, pc=5, isr=6, osr=7)
def JMP(c, a, ss=0, d=0): return _i(0, ss, d, _C[c] << 6 | a)
def WAIT(pol, src, i, ss=0, d=0, ab=0, to=0):
    s = 3 if pol == 'edge' else dict(gpio=0, pin=1, irq=2)[src]
    return _i(1, ss, d, dict(low=0, high=1, fall=2, rise=3, edge=0)[pol] << 7 | s << 5 | to << 4 | ab << 3 | i)
def IN(s, n, ss=0, d=0): return _i(2, ss, d, _S[s] << 6 | n & 31)
def OUT(s, n, ss=0, d=0): return _i(3, ss, d, _D[s] << 6 | n & 31)
def PUSH(n=0, blk=1, ss=0, d=0): return _i(4, ss, d, blk << 7 | n & 31)
def PULL(n=0, blk=1, ss=0, d=0): return _i(4, ss, d, 1 << 8 | blk << 7 | n & 31)
def MOV(dst, s, op=0, ss=0, d=0): return _i(5, ss, d, _M[dst] << 6 | _S[s] << 3 | op << 1)   # op 1 = invert, 2 = reverse
def IRQ(i, clr=0, w=0, ss=0, d=0): return _i(6, ss, d, clr << 8 | w << 7 | i)
def SET(dst, v, ss=0, d=0): return _i(7, ss, d, dict(pins=0, x=1, y=2, line=3, pindirs=4)[dst] << 6 | v)
CRC1, CRC0, RESTART, FLIP, LVL1 = 3, 2, 4, 8, 16      # SET line bits

# ---------------- config ----------------
FIELDS = {7: [('wait_timeout', 16)],
  8: [('isr_thresh', 5), ('osr_thresh', 5), ('isr_right', 1), ('osr_right', 1), ('side_en', 1), ('side_pindir', 1), ('abort_cond', 2)],
  9: [('side_pin', 3), ('out_base', 3), ('set_base', 3), ('in_base', 3), ('jmp_pin', 3)],
  10: [('set_count', 3), ('out_count', 4), ('abort_pin', 3), ('abort_addr', 5)],
  11: [('init_oe', 8), ('init_out', 8)], 12: [('pin_mask', 8)],
  13: [('nrzi', 1), ('out_inv', 1), ('diff', 1), ('stuff_len', 3), ('stuff_any', 1), ('crc_out', 1), ('crc_in', 1)]}
def config(delays=(), crc_poly=0, **kw):
    kw.setdefault('set_count', 1); kw.setdefault('out_count', 1)
    w = [0] * 16
    for i, v in enumerate(delays): w[i] = v
    for a, fs in FIELDS.items():
        p = 0
        for n, b in fs:
            v = kw.pop(n, 0); assert 0 <= v < (1 << b), n
            w[a] |= v << p; p += b
    assert not kw, kw
    w[14], w[15] = crc_poly & 0xffff, crc_poly >> 16
    return w

def num(sig, default=0):
    try: return int(sig.value)
    except ValueError: return int(''.join(c if c in '01' else str(default) for c in str(sig.value)), 2)

# ---------------- host (the microcontroller) ----------------
class Chip:
    """Drives the host SPI pins and runs one pin model per device, in parallel."""
    def __init__(s, dut, half=4):
        s.d, s.h, s.models, s.log, s.host, s.ext = dut, half, [], [], 0b10, 0xff
        s.idle = 0xff                                     # level seen on released pins
    async def start(s):
        d = s.d
        cocotb.start_soon(Clock(d.clk, 16, unit='ns').start())
        d.ena.value = 1; d.ui_in.value = 0b10; d.uio_in.value = 0xff; d.rst_n.value = 0
        await ClockCycles(d.clk, 5); await FallingEdge(d.clk)
        d.rst_n.value = 1
        await ClockCycles(d.clk, 5); await FallingEdge(d.clk)
        s.task = cocotb.start_soon(s._pins())
        assert await s.read(0xF, 0, 1) == [0x5045]
        return s
    async def _pins(s):
        while True:
            await FallingEdge(s.d.clk)
            o, e = num(s.d.uio_out), num(s.d.uio_oe)
            bus = (o & e) | (s.idle & ~e & 0xff)
            for m in s.models: bus = m(bus, o, e)         # each device may change its own pins
            s.d.uio_in.value = bus; s.log.append((bus, e))
    async def clk(s, n): 
        for _ in range(n): await FallingEdge(s.d.clk)
    async def _bits(s, v, n, quad=False):
        r = 0; k = 4 if quad else 1
        for i in range(n - k, -1, -k):
            s.d.ui_in.value = ((v >> i) & (15 if quad else 1)) << 2
            await s.clk(s.h)
            q = num(s.d.uo_out); r = r << k | (q & (15 if quad else 1))
            s.d.ui_in.value = ((v >> i) & (15 if quad else 1)) << 2 | 1
            await s.clk(s.h)
        return r
    async def frame(s, op, core, addr, words, size, quad=False):
        s.d.ui_in.value = 0; await s.clk(s.h)
        await s._bits(op << 4 | quad << 3 | core, 8); await s._bits(addr, 8)
        r = [await s._bits(w, size, quad) for w in words]
        s.d.ui_in.value = 0; await s.clk(s.h); s.d.ui_in.value = 0b10; await s.clk(s.h)
        return r
    async def read(s, op, core, n, addr=0, quad=False):
        return await s.frame(op, core, addr, [0] * n, 32 if op == 6 else 16, quad)
    async def load(s, core, prog, cfg):
        assert len(prog) <= 32, len(prog)
        await s.frame(1, core, 0, prog, 16, True); await s.frame(2, core, 0, cfg, 16, True)
    async def run(s, mask): await s.frame(7, 0, 0, [mask], 8)
    async def push(s, core, words, quad=True): await s.frame(5, core, 0, words, 32, quad)
    async def status(s, core):
        v = (await s.read(0xB, core, 1))[0]
        return dict(irq=v >> 8, run=v >> 7 & 1, rx=v >> 4 & 7, tx=v & 7)
    async def send(s, core, words):                        # respects the 4-word FIFO
        words = list(words)
        while words:
            free = 4 - (await s.status(core))['tx']
            if free: await s.push(core, words[:free]); words = words[free:]
    async def stream(s, core, words):
        """One long 4-wire TX_PUSH frame, paced by the 'TX full' pin uo[6]. Fast enough for Ethernet."""
        s.d.ui_in.value = 0; await s.clk(s.h); await s._bits(0x58 | core, 8); await s._bits(0, 8)
        for w in words:
            await s.clk(8)                                # let the previous word reach the FIFO
            while num(s.d.uo_out) >> 6 & 1: await s.clk(1)
            await s._bits(w, 32, True)
        s.d.ui_in.value = 0; await s.clk(s.h); s.d.ui_in.value = 0b10; await s.clk(s.h)
    async def recv(s, core, n, tries=4000):
        got = []
        while len(got) < n:
            k = (await s.status(core))['rx']; tries -= 1
            assert tries, f"core {core}: only {len(got)} of {n} words: {got}"
            if k: got += await s.read(6, core, min(k, n - len(got)), quad=True)
        return got
    async def drained(s, core, tries=4000):
        while (await s.status(core))['tx']: tries -= 1; assert tries
