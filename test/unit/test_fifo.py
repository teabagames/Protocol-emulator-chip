import cocotb, random
from collections import deque
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly

@cocotb.test()
async def fifo_random_vs_model(d):
    cocotb.start_soon(Clock(d.clk,2,'ns').start())
    for s in 'push pop flush wdata rst_n'.split(): getattr(d,s).value=0
    for _ in range(3): await FallingEdge(d.clk)
    d.rst_n.value=1; await FallingEdge(d.clk)
    random.seed(2); q=deque(); f=d; full=empty=both=0
    for n in range(5000):
        bias=0.8 if (n//200)%2 else 0.2
        pu,po,fl,v=random.random()<bias,random.random()<1-bias,random.random()<.002,random.getrandbits(32)
        d.push.value=int(pu); d.wdata.value=v; d.flush.value=int(fl); f.pop.value=int(po)
        await ReadOnly()
        assert int(f.count.value)==len(q) and int(f.empty.value)==(not q) and int(f.full.value)==(len(q)==4)
        if q: assert int(f.rdata.value)==q[0]
        full+=pu and len(q)==4; empty+=po and not q; both+=pu and po and 0<len(q)<4
        a,b_=pu and len(q)<4, po and len(q)>0
        await FallingEdge(d.clk)
        if b_: q.popleft()
        if a: q.append(v)
        if fl: q.clear()
    assert min(full,empty,both)>100
    d._log.info(f"FIFO ok: push-when-full {full}, pop-when-empty {empty}, push+pop {both}")
