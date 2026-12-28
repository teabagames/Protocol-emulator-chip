# SPDX-License-Identifier: Apache-2.0
"""Runs the chip-level tests again with every program assembled from examples/*.pe by tools/peasm.py.
   make COCOTB_TEST_MODULES=test_examples"""
import os, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, os.path.join(ROOT, 'tools'))
from peasm import assemble_file
import protocols

def ex(name, **p):
    r = assemble_file(os.path.join(ROOT, 'examples', name + '.pe'), **p); return r.code, r.config
hand = {n: getattr(protocols, n) for n in 'uart_tx uart_rx spi_master spi_slave i2c_master eth_tx usb_ls_tx usb_ls_rx can_tx'.split()}
asm = dict(uart_tx=lambda pin, B: ex('uart_tx', pin=pin, bit=B), uart_rx=lambda pin, B: ex('uart_rx', pin=pin, bit=B),
    spi_master=lambda p, o, a, d: ex('spi_master', base=p, cpol=o, cpha=a, half=d), spi_slave=lambda p: ex('spi_slave', base=p),
    i2c_master=lambda p, d: ex('i2c_master', base=p, quarter=d), eth_tx=lambda p: ex('eth_tx', pin=p),
    usb_ls_tx=lambda p: ex('usb_ls_tx', base=p), usb_ls_rx=lambda p: ex('usb_ls_rx', pin=p),
    can_tx=lambda t, r, T: ex('can_tx', tx=t, rx=r, bit=T))
for n, f in asm.items(): setattr(protocols, n, f)
from test import *          # picks up the assembled versions
