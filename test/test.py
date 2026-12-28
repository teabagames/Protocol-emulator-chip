# SPDX-License-Identifier: Apache-2.0
"""Chip-level tests. Everything goes through the chip pins, so they also run on the gate-level netlist."""
import random
import cocotb
from protocols import *

rng = random.Random(7)
def level(chip, pin, start=0): return [v[0] >> pin & 1 for v in chip.log[start:]]
def wave(pin, w):                                    # play a waveform into a pin
    it = iter(w); return lambda bus, o, e: bus & ~(1 << pin) & 0xff | next(it, 1) << pin
def wire(src, dst): return lambda bus, o, e: bus & ~(1 << dst) & 0xff | (bus >> src & 1) << dst

@cocotb.test()
async def host_memory(dut):
    """Every program and config word of all four cores reads back; a running core is locked."""
    c = await Chip(dut).start(); want = []
    for k in range(4): assert await c.read(4, k, 16) == [0]*16
    for k in range(4):
        p, g = [rng.getrandbits(16) for _ in range(32)], [rng.getrandbits(16) for _ in range(16)]
        await c.frame(1, k, 0, p, 16, quad=k % 2 == 0); await c.frame(2, k, 0, g, 16, quad=k % 2 == 1); want.append((p, g))
    for k in range(4):
        assert await c.read(3, k, 32, quad=k % 2 == 1) == want[k][0]; assert await c.read(4, k, 16, quad=k % 2 == 0) == want[k][1]
    assert await c.read(4, 2, 3, addr=5) == want[2][1][5:8]
    # lock: overwrite while running
    P, g = [JMP('al', 0)] + want[1][0][1:], config()
    await c.load(1, P, g); await c.run(0b0010); assert (await c.status(1))['run'] == 1 and (await c.status(0))['run'] == 0
    await c.load(1, [0xffff]*32, [0xffff]*16); assert await c.read(4, 1, 16) == g
    await c.run(0); assert await c.read(3, 1, 32) == P

@cocotb.test()
async def host_fifo(dut):
    """FIFO levels, overflow, empty reads, aborted reads and flush over SPI, on one and four wires."""
    c = await Chip(dut).start()
    await c.load(3, [PULL(), MOV('isr', 'osr'), PUSH(), JMP('al', 0)], config())
    w = [rng.getrandbits(32) for _ in range(12)]
    await c.push(3, w[:5], quad=False)                        # the 5th does not fit
    assert (await c.status(3))['tx'] == 4
    await c.run(8); assert await c.recv(3, 4) == w[:4]; assert await c.read(6, 3, 2) == [0, 0]
    await c.push(3, w[5:7]); 
    # CS goes high in the middle of a word: that word must stay in the FIFO
    c.d.ui_in.value = 0; await c.clk(4); await c._bits(0x63, 8); await c._bits(0, 8); await c._bits(0, 20)
    c.d.ui_in.value = 0b10; await c.clk(8)
    assert (await c.status(3))['rx'] == 2; assert await c.read(6, 3, 2) == w[5:7]
    await c.push(3, w[7:10]); await c.clk(20); assert (await c.status(3))['rx'] == 3
    await c.frame(8, 3, 0, [0], 8); s = await c.status(3); assert (s['rx'], s['tx']) == (0, 0)

@cocotb.test()
async def uart_full_duplex(dut):
    """Two cores: send and receive different data at the same time. 115200 baud at 60 MHz."""
    B = 520; c = await Chip(dut).start(); a, b = [0x55, 0xA3, 0x00, 0xFF], [0x17, 0xE8, 0x00, 0x7F]
    await c.load(0, *uart_tx(0, B)); await c.load(1, *uart_rx(1, B)); await c.push(0, a)
    c.models.append(wave(1, [1]*400 + uart_wave(b, B))); t = len(c.log)
    await c.run(0b0011); assert [v >> 24 for v in await c.recv(1, 4)] == b
    await c.clk(B*4); assert uart_decode(level(c, 0, t), B) == a; assert (await c.status(1))['irq'] == 0

@cocotb.test()
async def spi_master_modes(dut):
    c = await Chip(dut).start(); tx, so = [0xA5, 0x3C, 0x81], [0x96, 0x0F, 0xE1]
    for m in range(4):
        await c.run(0); c.models = [SpiSlave(4, m >> 1, m & 1, so)]
        await c.load(2, *spi_master(4, m >> 1, m & 1, 6)); await c.push(2, [v << 24 for v in tx]); await c.run(0b0100)
        assert [v & 255 for v in await c.recv(2, 3)] == so, m
        assert c.models[0].got == tx, m

@cocotb.test()
async def spi_slave_cs_drop(dut):
    c = await Chip(dut).start(); await c.load(0, *spi_slave(0))
    def send(v, nb): return [0]*20 + [x for k in range(nb) for x in [(v >> 7-k & 1) << 1]*10 + [(v >> 7-k & 1) << 1 | 1]*10] + [0]*10 + [4]*30
    it = iter([4]*1200 + send(0xFF, 3) + send(0xA5, 8) + send(0x3C, 8)); c.models.append(lambda bus, o, e: bus & 0xf8 | next(it, 4))
    await c.run(1); assert [v & 255 for v in await c.recv(0, 2)] == [0xA5, 0x3C]

@cocotb.test()
async def i2c_write_read(dut):
    c = await Chip(dut).start(); dev = I2cSlave(2, [0xC3, 0x5A]); c.models.append(dev)
    await c.load(1, *i2c_master(2, 70)); await c.run(2)
    await c.send(1, [I2C_START, i2c_byte(0xA0, 1), i2c_byte(0x42, 1), I2C_RESTART, i2c_byte(0xA1, 1)])
    r = await c.recv(1, 3); await c.send(1, [i2c_byte(0xFF, 0), i2c_byte(0xFF, 1), I2C_STOP]); r += await c.recv(1, 2)
    await c.clk(500)
    assert dev.ev == ['S', (0xA0, 0), (0x42, 0), 'S', (0xA1, 0), (0xC3, 0), (0x5A, 1), 'P'], dev.ev
    assert [v >> 1 & 255 for v in r[3:]] == [0xC3, 0x5A]

@cocotb.test()
async def ethernet_tx(dut):
    """10 Mbit/s frames at 60 MHz: Manchester and FCS made by the chip, data fed live over 4-wire SPI."""
    c = await Chip(dut).start(); await c.load(0, *eth_tx(0)); await c.run(1); c.idle = 0
    for _ in range(2):
        f = [255]*6 + [rng.getrandbits(8) for _ in range(58)]
        w = [int.from_bytes(bytes(f[i:i+4]), 'little') for i in range(0, 64, 4)]
        t = len(c.log); await c.push(0, [15] + w[:3]); await c.stream(0, w[3:]); await c.drained(0); await c.clk(600)
        got = eth_decode([(b & 1, e & 1) for b, e in c.log[t:]])
        assert got[:-4] == f; assert crc_bits(lsb(got), 0xEDB88320, 0xFFFFFFFF) == 0xDEBB20E3

@cocotb.test()
async def usb_ls_transmit(dut):
    """Low-speed DATA packets, including payloads full of 1s and one ending in a stuffed CRC."""
    c = await Chip(dut).start(); await c.load(1, *usb_ls_tx(0)); await c.run(2); c.idle = 2
    # find a payload whose CRC ends in six 1s: the stuff bit then comes after the last data bit
    tail = next(d for d in ([x, y] for x in range(256) for y in range(256)) if (crc_bits(lsb(d), 0xA001, 0xFFFF) ^ 0xFFFF) >> 10 == 63)
    for data in ([0xFF]*8, tail, [rng.getrandbits(8) for _ in range(8)], [0x00]):
        t = len(c.log); await c.push(1, [len(data)-1, 0x80 | 0xC3 << 8]); await c.send(1, data); await c.drained(1); await c.clk(40*32)
        w = [b & 3 for b, e in c.log[t:] if e & 3 == 3]; ref = usb_line_bits(data)
        s = next(i for i, v in enumerate(w) if v == 1)            # first K
        want = [p | m << 1 for p, m in ref]
        assert [w[s+20+40*i] for i in range(len(want))] == want, data
        # every bit exactly 40 clocks long
        assert all(w[s+40*i] == v and w[s+40*i+39] == v for i, v in enumerate(want[:-1]))

@cocotb.test()
async def usb_ls_receive(dut):
    """Decode packets from a sender whose clock is 1.5% off, in both directions. A bad CRC must show."""
    c = await Chip(dut).start(); await c.load(0, *usb_ls_rx(0)); await c.run(1); wavef = []; 
    c.models.append(lambda bus, o, e: bus & 0xfc | (wavef.pop(0) if wavef else 2))
    for bit, data, bad in ((40.6, [0xFF]*4, 0), (39.4, [rng.getrandbits(8) for _ in range(8)], 0), (40, [1, 2, 3], 1)):
        sym = usb_line_bits(data); n = len(data) + 4; await c.push(0, [n-1])
        if bad: sym = usb_line_bits([1, 2, 3 ^ 4])[:-3]; good = usb_line_bits(data); sym = sym[:-17] + good[-20:]
        wavef += [p | m << 1 for k, (p, m) in enumerate(sym) for _ in range(int((k+1)*bit) - int(k*bit))]
        r = await c.recv(0, n+1); by = [v >> 24 for v in r[:-1]]
        if bad: assert r[-1] != 0xB001
        else: assert by[:2] == [0x80, 0xC3] and by[2:-2] == data and r[-1] == 0xB001, (by, hex(r[-1]))
        await c.clk(300)
        await c.run(0); await c.run(1)

@cocotb.test()
async def can_transmit(dut):
    c = await Chip(dut).start(); T = 120; await c.load(2, *can_tx(0, 1, T)); await c.run(4)
    ack = [True]
    def bus(b, o, e): return b & 0xfd | (0 if ack[0] and bus.slot else b & 1) << 1
    bus.slot = False; c.models.append(bus)
    for ident, data, a in ((0x000, [0, 0, 0, 0], True), (0x7FF, [0xFF]*8, True), (0x555, [], False), (0x123, [rng.getrandbits(8) for _ in range(5)], True)):
        ack[0] = a; bus.slot = a; t = len(c.log)
        await c.send(2, [len(data), can_header(ident, len(data))] + [d << 24 for d in data] + [0])
        await c.drained(2); await c.clk(T*45)
        i, d, _ = can_decode(level(c, 0, t), T); assert (i, d) == (ident, data)
        assert (await c.status(2))['irq'] & 1 == (0 if a else 1); await c.frame(0xA, 2, 0, [0xff], 8)

@cocotb.test()
async def core_to_core(dut):
    """Flags 4-7 are shared: core 0 starts cores 1-3 in the same clock. Pin masks keep cores apart."""
    c = await Chip(dut).start(); c.idle = 0
    await c.load(0, [PULL(), IRQ(5), JMP('al', 0)], config(pin_mask=0, init_oe=0xff, init_out=0xff))
    for k in (1, 2, 3):
        await c.load(k, [WAIT('high', 'irq', 5), SET('pins', 1), SET('pins', 0), JMP('al', 0)], config(set_base=k, init_oe=0xff, pin_mask=1 << k))
    await c.run(15)
    for _ in range(3):
        t = len(c.log); await c.push(0, [0]); await c.clk(20)
        w = [b for b, e in c.log[t:]]; assert [v for v in w if v] == [0b1110], w     # one clock, all together
    # host can raise and clear flags too, on one core only
    t = len(c.log); await c.frame(9, 2, 0, [0x20], 8); await c.clk(10); assert [v[0] for v in c.log[t:] if v[0]] == [0b0100]

@cocotb.test()
async def four_protocols_at_once(dut):
    """Ethernet TX, UART TX, I2C and SPI running together on eight pins."""
    c = await Chip(dut).start(); dev, spi = I2cSlave(2, [0x3E]), SpiSlave(4, 0, 0, [0xB7, 0x2D]); c.models += [dev, spi]; B = 130
    await c.load(0, *eth_tx(0)); await c.load(1, *uart_tx(1, B)); await c.load(2, *i2c_master(2, 40)); await c.load(3, *spi_master(4, 0, 0, 9))
    f = [rng.getrandbits(8) for _ in range(64)]; w = [int.from_bytes(bytes(f[i:i+4]), 'little') for i in range(0, 64, 4)]
    await c.push(1, [0x48, 0x69, 0x21]); await c.push(3, [0x5A << 24, 0xC4 << 24]); await c.push(0, [15] + w[:3])
    await c.push(2, [I2C_START, i2c_byte(0xA1, 1), i2c_byte(0xFF, 1), I2C_STOP]); t = len(c.log)
    await c.run(15); await c.stream(0, w[3:]); await c.drained(0)
    assert [v & 255 for v in await c.recv(3, 2)] == [0xB7, 0x2D]; r = await c.recv(2, 2); await c.clk(B*12)
    assert spi.got == [0x5A, 0xC4]; assert uart_decode(level(c, 1, t), B) == [0x48, 0x69, 0x21]
    assert r[1] >> 1 & 255 == 0x3E and dev.ev == ['S', (0xA1, 0), (0x3E, 1), 'P'], dev.ev
    got = eth_decode([(b & 1, e & 1) for b, e in c.log[t:]]); assert got[:-4] == f and crc_bits(lsb(got), 0xEDB88320, 0xFFFFFFFF) == 0xDEBB20E3
