"""Example programs for the chip, with a software model of the device on the other side."""
from pe import *

# ---------------- UART 8N1 ----------------
def uart_tx(pin, B):
    P = [PULL(8), SET('pins', 0, d=1), OUT('pins', 1, d=2), JMP('nosre', 2), SET('pins', 1, d=3), JMP('al', 0)]
    return P, config([B-1, B-2, B-3], osr_right=1, out_base=pin, set_base=pin, init_oe=1 << pin, init_out=1 << pin, pin_mask=1 << pin)
def uart_rx(pin, B):
    P = [WAIT('low', 'pin', 0, d=1), IN('pins', 1, d=2), JMP('nisrf', 1), JMP('pin', 5), IRQ(0), PUSH(8), WAIT('high', 'pin', 0), JMP('al', 0)]
    return P, config([B*3//2-3, B-2], isr_right=1, isr_thresh=8, in_base=pin, jmp_pin=pin)
def uart_wave(data, B, gap=0): 
    return [b for x in data for b in [0]*B + [v for k in range(8) for v in [(x >> k) & 1]*B] + [1]*(B+gap)]
def uart_decode(w, B):
    got, i = [], 0
    while i < len(w) - 10*B:
        if w[i]: i += 1; continue
        assert w[i+B//2+9*B], "framing"
        got.append(sum(w[i+B//2+B*(k+1)] << k for k in range(8))); i += B//2 + 9*B
    return got

# ---------------- SPI master, any mode, full duplex. pins p..p+3 = SCK MOSI CS# MISO ----------------
def spi_master(p, cpol, cpha, dl):
    I = cpol; a, c = (I, 1-I) if not cpha else (1-I, I)
    P = [SET('pins', 1, ss=I), PULL(8, ss=I), SET('pins', 0, ss=I, d=1), OUT('pins', 1, ss=a, d=1),
         IN('pins', 1, ss=c, d=2), JMP('nosre', 3, ss=c), PUSH(8, ss=I), JMP('al', 0, ss=I)]
    return P, config([dl, dl-1], side_en=1, side_pin=p, out_base=p+1, set_base=p+2, in_base=(p+3) % 8,
                     init_oe=7 << p, init_out=(4 | cpol) << p, pin_mask=7 << p)
class SpiSlave:
    def __init__(s, p, cpol, cpha, so): s.p, s.cpol, s.cpha, s.so, s.sck, s.cs, s.n, s.sh, s.miso, s.got = p, cpol, cpha, so, cpol, 1, 0, 0, 0, []
    def __call__(s, bus, o, e):
        sck, mosi, cs = bus >> s.p & 1, bus >> s.p+1 & 1, bus >> s.p+2 & 1
        cur = s.so[len(s.got)] if len(s.got) < len(s.so) else 0
        if cs: s.n = s.sh = 0
        elif s.cs and not s.cpha: s.miso = cur >> 7 & 1
        if not cs and sck != s.sck:
            if (sck != s.cpol) != bool(s.cpha):
                s.sh = s.sh << 1 | mosi; s.n += 1
                if s.n == 8: s.got.append(s.sh)
            elif s.n < 8: s.miso = cur >> (7 - s.n) & 1
        s.sck, s.cs = sck, cs
        return bus & ~(8 << s.p) & 0xff | s.miso << s.p+3

# ---------------- SPI slave, mode 0. pins p..p+2 = SCK MOSI CS# ----------------
def spi_slave(p):
    P = [MOV('isr', 'null'), WAIT('low', 'gpio', p+2), WAIT('low', 'gpio', p, ab=1), WAIT('high', 'gpio', p, ab=1),
         IN('pins', 1), JMP('nisrf', 2), PUSH(8), JMP('al', 2)]
    return P, config(in_base=p+1, isr_thresh=8, abort_pin=p+2, abort_cond=1, abort_addr=0)

# ---------------- I2C master. pins p, p+1 = SDA SCL ----------------
def i2c_master(p, dl):
    ST, BY, RS, SP = 2, 5, 11, 14
    P = [PULL(14), OUT('pc', 5), SET('pindirs', 1, d=1), PULL(14, ss=1, d=1), OUT('pc', 5, ss=1),
         OUT('pindirs', 1, ss=1, d=1), WAIT('high', 'pin', 1, d=1), IN('pins', 1), JMP('nosre', 5, ss=1), PUSH(ss=1), JMP('al', 3, ss=1),
         SET('pindirs', 0, ss=1, d=1), SET('pindirs', 0, d=1), JMP('al', 2),
         SET('pindirs', 1, ss=1, d=1), SET('pindirs', 1, d=1), SET('pindirs', 0, d=1), JMP('al', 0)]
    return P, config([dl], side_en=1, side_pindir=1, side_pin=p+1, out_base=p, set_base=p, in_base=p, isr_thresh=9, out_inv=1, pin_mask=3 << p)
I2C_START, I2C_RESTART, I2C_STOP = 2 << 27, 11 << 27, 14 << 27
def i2c_byte(v, ack): return 5 << 27 | (v << 1 | ack) << 18      # ack: 0 = pull SDA low, 1 = release
class I2cSlave:
    """Acknowledges everything, returns mem on reads, stretches the clock once."""
    def __init__(s, p, mem): s.p, s.mem, s.ev = p, mem, []; s.sda = s.scl = 1; s.n = -1; s.sh = s.pull = s.rd = s.first = s.k = s.st = 0; s.stretched = False
    def __call__(s, bus, o, e):
        sda_m, scl_m = bus >> s.p & 1, bus >> s.p+1 & 1
        if scl_m and not s.scl and s.n == 4 and not s.stretched: s.st, s.stretched = 300, True
        scl = scl_m
        if s.st: s.st -= 1; scl = 0 if s.st else scl_m
        sda = 0 if s.pull else sda_m
        if scl and s.scl:
            if s.sda and not sda: s.ev.append('S'); s.n = s.sh = s.rd = s.pull = 0; s.first = 1
            if not s.sda and sda: s.ev.append('P'); s.n = -1
        elif scl and not s.scl and s.n >= 0:
            if s.n < 8: s.sh = s.sh << 1 | sda
            else: s.ev.append((s.sh & 255, sda))
            s.n += 1
        elif not scl and s.scl and s.n >= 0:
            if s.n == 9:
                if s.first: s.rd = s.sh & 1
                elif s.rd: s.k += 1
                s.n = s.sh = s.first = 0
            tx = s.rd and not s.first
            s.pull = int(bool(tx) and s.k < len(s.mem) and not s.mem[s.k] >> (7 - s.n) & 1) if s.n < 8 else int(not tx)
            sda = 0 if s.pull else sda_m
        s.sda, s.scl = sda, scl
        return bus & ~(3 << s.p) & 0xff | sda << s.p | scl << s.p+1

# ---------------- CRC in software, for checking ----------------
def crc_bits(bits, poly, init):
    c = init
    for b in bits: c = (c >> 1) ^ (poly if (c ^ b) & 1 else 0)
    return c
def lsb(data): return [x >> k & 1 for x in data for k in range(8)]

# ---------------- 10BASE-T transmit: Manchester + CRC32 in hardware, 6 clocks per bit ----------------
def eth_tx(pin):
    # Host sends: number of data words - 1, then the frame without preamble and FCS, LSB first.
    P = [PULL(), MOV('y', 'osr'), SET('x', 30), SET('pindirs', 1),        # 0-3
         SET('pins', 0, d=2), SET('pins', 1, d=3),                        # 4,5   preamble: 31 x "1 0"
         SET('pins', 0, d=1), JMP('xd', 4),                               # 6,7
         SET('pins', 0, d=2), SET('pins', 1, d=2), SET('pins', 0, d=2),   # 8-10  start delimiter: "1 1"
         SET('pins', 1), SET('line', CRC1), PULL(),                       # 11-13 (13 is also the word loop)
         OUT('pins', 1), JMP('nosre', 26, d=1),                           # 14,15 first half of a data bit
         SET('line', FLIP), JMP('yd', 13), MOV('osr', 'crc', op=1),       # 16-18 second half, end of a word
         OUT('pins', 1, d=2), SET('line', FLIP), JMP('nosre', 28),        # 19-21 FCS
         JMP('al', 23), SET('pins', 1, d=4), SET('pindirs', 0), JMP('al', 0),  # 22-25 end of frame
         SET('line', FLIP, d=1), JMP('al', 14), JMP('al', 19)]            # 26-28
    return P, config([1, 2, 5, 17], osr_right=1, out_base=pin, set_base=pin, out_inv=1, crc_out=1,
                     crc_poly=0xEDB88320, pin_mask=1 << pin)
def eth_decode(w):
    """w: (level, driven) per clock. Returns (preamble ok, frame bytes incl. FCS)."""
    i = next(k for k, v in enumerate(w) if v[1]) 
    while w[i][0]: i += 1
    while not w[i][0]: i += 1                      # middle of the first bit
    i -= 3
    bits = []
    while w[i+1][1]:
        a, b = [x[0] for x in w[i:i+3]], [x[0] for x in w[i+3:i+6]]
        if a == [1]*3 and b == [1]*3: break        # end of frame marker
        assert a in ([0]*3, [1]*3) and b == [1-a[0]]*3, f"bad Manchester at bit {len(bits)}: {a}{b}"
        bits.append(b[0]); i += 6
    assert bits[:64] == [1, 0]*31 + [1, 1], bits[:64]
    d = bits[64:]; assert len(d) % 8 == 0
    return [sum(b << k for k, b in enumerate(d[j:j+8])) for j in range(0, len(d), 8)]

# ---------------- USB low speed. pins p, p+1 = D+ D-. NRZI, stuffing and CRC16 in hardware ----------------
def usb_ls_tx(p):
    # Host sends: data bytes - 1, SYNC | PID << 8, then one byte per word.
    P = [PULL(), MOV('y', 'osr'), SET('line', RESTART), PULL(16), SET('pindirs', 3),       # 0-4
         OUT('pins', 1, d=1), JMP('nosre', 22), SET('line', CRC1), PULL(8, d=2),           # 5-8   SYNC, PID
         OUT('pins', 1, d=1), JMP('nosre', 23), JMP('yd', 25), MOV('osr', 'crc', op=1),    # 9-12  data
         SET('x', 1),                                                                      # 13
         OUT('pins', 1, d=1), JMP('nosre', 24), MOV('osr', 'osr'), JMP('xd', 14, d=2),     # 14-17 CRC16, 2 x 8 bits
         SET('pins', 0, d=4), SET('pins', 2, d=5), SET('pindirs', 0), JMP('al', 0),        # 18-21 EOP: SE0 for 2 bits, then J
         JMP('al', 5, d=3), JMP('al', 9, d=3), JMP('al', 14, d=3),                         # 22-24
         PULL(8), JMP('al', 9)]                                                            # 25,26
    return P, config([35, 1, 2, 79, 39], osr_right=1, out_base=p, set_base=p, set_count=2, init_out=2 << p,
                     nrzi=1, diff=1, stuff_len=6, crc_out=1, crc_poly=0xA001, pin_mask=3 << p)
def usb_ls_rx(p):
    # Host sends: packet bytes - 1 (SYNC, PID, data, CRC16). Pushes every byte, then the CRC register,
    # which must be 0xB001 for a good DATA packet.
    P = [PULL(), MOV('y', 'osr'), SET('x', 1), SET('line', RESTART),          # 0-3
         WAIT('edge', 'pin', 0, d=1),                                        # 4     first edge
         IN('pins', 1), JMP('nisrf', 12), PUSH(8), JMP('yd', 14),            # 5-8   sample in mid-bit
         MOV('isr', 'crc'), PUSH(8), JMP('al', 0),                           # 9-11
         WAIT('edge', 'pin', 0, d=2, to=1), JMP('al', 5),                    # 12,13 resync on an edge, or time out to 5
         JMP('xd', 12), SET('line', CRC1), JMP('al', 12)]                    # 14-16 CRC starts after SYNC and PID
    return P, config([17, 16], isr_right=1, isr_thresh=8, in_base=p, nrzi=1, stuff_len=6, crc_in=1, crc_poly=0xA001,
                     wait_timeout=38, abort_addr=5)
def usb_line_bits(data, pid=0xC3):
    """Reference encoder: list of (D+, D-) symbols for a DATA packet."""
    crc = crc_bits(lsb(data), 0xA001, 0xFFFF) ^ 0xFFFF
    raw = lsb([0x80, pid] + data + [crc & 255, crc >> 8]); st, ones = [], 0
    for b in raw:
        st.append(b); ones = ones+1 if b else 0
        if ones == 6: st.append(0); ones = 0
    lvl, sym = 0, []
    for b in st:
        if not b: lvl ^= 1
        sym.append((lvl, 1-lvl))
    return sym + [(0, 0)]*2 + [(0, 1)]


# ---------------- CAN 2.0A transmit: stuffing and CRC15 in hardware ----------------
CAN_POLY = int(f"{0x4599:015b}"[::-1], 2)
def can_tx(tx, rx, T):
    # Host sends: data byte count, the 19 bits from SOF to DLC (top aligned), each data byte (top aligned), one dummy word.
    # IRQ 0 = nobody acknowledged. No arbitration: use it when this chip is the only sender.
    P = [PULL(8), MOV('y', 'osr'), SET('line', RESTART | CRC0), PULL(19),     # 0-3
         OUT('pins', 1, d=1), JMP('nosre', 16), JMP('yd', 17),               # 4-6   header and data
         PULL(15), MOV('osr', 'crc', op=2),                                  # 7,8   dummy word sets the length to 15
         OUT('pins', 1, d=1), JMP('nosre', 19), JMP('al', 12, d=2),          # 9-11  CRC
         SET('pins', 1, d=3), JMP('pin', 20),                                # 12,13 delimiter, then look at the ACK slot
         SET('pins', 1, d=4), JMP('al', 0),                                  # 14,15 end of frame + gap
         JMP('al', 4, d=2), PULL(8), JMP('al', 4), JMP('al', 9, d=2),        # 16-19
         IRQ(0), JMP('al', 14)]                                              # 20,21
    return P, config([T-5, 2, T*3//2, T*11], out_base=tx, set_base=tx, jmp_pin=rx, init_oe=1 << tx, init_out=1 << tx,
                     pin_mask=1 << tx, stuff_len=5, stuff_any=1, crc_out=1, crc_poly=CAN_POLY)
def can_header(ident, dlc): return (ident << 7 | dlc) << 13           # SOF 0, id, RTR 0, IDE 0, r0 0, DLC
def can_decode(w, T):
    """Destuffs one frame, checks CRC. Returns (id, data, ack slot level)."""
    i = w.index(0) + T//2; raw = []; last, run = None, 0; need = 19; hdr = None
    while len(raw) < need or run == 5:
        b = w[i]; i += T
        if run == 5: assert b != last, "stuff error"; last, run = b, 1; continue
        run = run+1 if b == last else 1; last = b; raw.append(b)
        if len(raw) == 19: need = 19 + 8*int(''.join(map(str, raw[15:19])), 2) + 15
    assert crc_bits(raw, CAN_POLY, 0) == 0, "CRC"
    assert w[i] == 1                                                  # CRC delimiter
    v = lambda x: int(''.join(map(str, x)), 2)
    return v(raw[1:12]), [v(raw[k:k+8]) for k in range(19, need-15, 8)], w[i+T]
