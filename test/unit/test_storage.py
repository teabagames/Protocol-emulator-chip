import cocotb, random
from collections import deque
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly
from asm import *
FIELDS={7:[('wait_timeout',16)],8:[('isr_thresh_cfg',5),('osr_thresh_cfg',5),('isr_shift_right',1),('osr_shift_right',1),('side_en',1),('side_pindir',1),('abort_cond',2)],
 9:[('side_pin',3),('out_base',3),('set_base',3),('in_base',3),('jmp_pin',3)],10:[('set_count',3),('out_count',4),('abort_pin',3),('abort_addr',5)],11:[('init_oe',8),('init_out',8)]}
def cfg_words(delays=(),**kw):
    w=[0]*16
    for i,v in enumerate(delays): w[i]=v
    for a,fs in FIELDS.items():
        p=0
        for n,b_ in fs:
            v=kw.pop(n,0); assert v<(1<<b_); w[a]|=v<<p; p+=b_
    assert not kw,kw
    return w
async def start(d):
    cocotb.start_soon(Clock(d.clk,2,'ns').start())
    for s in 'run prog_we cfg_we host_addr host_addr_next host_wdata fifo_flush tx_push tx_wdata rx_pop irq_clr irq_set'.split(): getattr(d,s).value=0
    d.pins_in.value=255; d.rst_n.value=0
    for _ in range(3): await FallingEdge(d.clk)
    d.rst_n.value=1; await FallingEdge(d.clk)
async def wr(d,which,a,v):
    d.host_addr.value=a; d.host_addr_next.value=a; d.host_wdata.value=v; getattr(d,which).value=1
    await FallingEdge(d.clk); getattr(d,which).value=0; await FallingEdge(d.clk)      # data stays still for the clock after we
async def rd(d,which,a):
    d.host_addr_next.value=a; await FallingEdge(d.clk); d.host_addr.value=a; await ReadOnly(); v=int(getattr(d,which).value); await FallingEdge(d.clk); return v
async def push(d,v):
    d.tx_wdata.value=v; d.tx_push.value=1; await FallingEdge(d.clk); d.tx_push.value=0; await FallingEdge(d.clk)
async def load(d,prog,cfg):
    for i,v in enumerate(prog): await wr(d,'prog_we',i,v)
    for i,v in enumerate(cfg): await wr(d,'cfg_we',i,v)

@cocotb.test()
async def memory_readback_and_lock(d):
    await start(d); random.seed(1)
    assert all([await rd(d,'cfg_rdata',i)==0 for i in range(16)])
    p=[random.getrandbits(16) for _ in range(32)]; c=[random.getrandbits(16) for _ in range(16)]
    await load(d,p,c)
    for a in range(16,32): await wr(d,'cfg_we',a,0xDEAD)      # invalid addresses must do nothing
    assert [await rd(d,'prog_rdata',i) for i in range(32)]==p
    assert [await rd(d,'cfg_rdata',i) for i in range(16)]==c
    # every field reaches the right CPU input
    for i in range(7): assert (int(d.cpu.delay_table.value)>>(16*i))&0xffff==c[i]
    for a,fs in FIELDS.items():
        pos=0
        for n,b_ in fs: assert int(getattr(d.cpu,n).value)==(c[a]>>pos)&((1<<b_)-1),n; pos+=b_
    # writes while running are ignored
    d.run.value=1; await FallingEdge(d.clk)
    for i in range(32): await wr(d,'prog_we',i,0)
    for i in range(16): await wr(d,'cfg_we',i,0)
    d.run.value=0; await FallingEdge(d.clk); await FallingEdge(d.clk)
    assert [await rd(d,'prog_rdata',i) for i in range(32)]==p
    assert [await rd(d,'cfg_rdata',i) for i in range(16)]==c

@cocotb.test()
async def spi_loopback_through_storage(d):
    # program, config and data all come from storage. MOSI wired to MISO; 7 words > FIFO depth.
    await start(d)
    P=[SET('pins',1),PULL(8),SET('pins',0),OUT('pins',1,ss=0,d=1),IN('pins',1,ss=1,d=1),JMP('nosre',3,ss=1),PUSH(8),JMP('al',0)]
    await load(d,P,cfg_words([4],side_en=1,side_pin=0,out_base=1,set_base=2,in_base=3,set_count=1,out_count=1,init_oe=7,init_out=4))
    data=[0xA5,0x3C,0x81,0xFF,0x00,0x7E,0x12]; todo=data[:]; got=[]
    for _ in range(4): await push(d,todo.pop(0)<<24)            # preload before run
    assert int(d.tx_count.value)==4
    d.run.value=1; hist=[255,255]
    for t in range(2500):
        o=int(d.pins_out.value); hist.append((o&7)|((o>>1&1)<<3)); d.pins_in.value=hist[-3]
        d.tx_push.value=0; d.rx_pop.value=0
        if todo and t%4==0 and int(d.tx_count.value)<4: d.tx_wdata.value=todo.pop(0)<<24; d.tx_push.value=1
        if int(d.rx_count.value): got.append(int(d.rx_rdata.value)); d.rx_pop.value=1
        await FallingEdge(d.clk)
    assert got==data,got
    d._log.info("SPI loopback from stored program ok")

@cocotb.test()
async def rx_full_stalls_cpu(d):
    # host never reads: PUSH must block at 4 words, lose nothing, then resume
    await start(d)
    await load(d,[SET('x',0),MOV('isr','x'),PUSH(),JMP('xd',4),JMP('al',1)],cfg_words())
    d.run.value=1
    for _ in range(100): await FallingEdge(d.clk)
    assert int(d.rx_count.value)==4
    got=[]
    for _ in range(100):
        d.rx_pop.value=0
        if int(d.rx_count.value) and len(got)<10: got.append(int(d.rx_rdata.value)); d.rx_pop.value=1
        await FallingEdge(d.clk)
    assert got==[(-i)&0xffffffff for i in range(10)],got
