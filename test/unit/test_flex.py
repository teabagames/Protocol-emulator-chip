import cocotb, random
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, FallingEdge, ReadOnly
from asm import *
CFG=dict(isr_thresh_cfg=0,osr_thresh_cfg=0,isr_shift_right=0,osr_shift_right=0,side_en=0,side_pindir=0,side_pin=0,out_base=0,set_base=0,in_base=0,jmp_pin=0,set_count=1,out_count=1,init_oe=0,init_out=0,abort_pin=0,abort_cond=0,abort_addr=0,wait_timeout=0)
class H:
    def __init__(s,dut,prog,delays=(),tx=(),ext=None,**cfg):
        s.d=dut;s.p=prog+[0]*(32-len(prog));s.tx=list(tx);s.rx=[];s.ext=ext or (lambda o,e:0xff);s.cyc=0;s.log=[];s.clr=0;s.set=0
        s.rxfull=0
        assert len(prog)<=32
        dut.delay_table.value=sum(v<<(16*i) for i,v in enumerate(delays))
        for k,v in {**CFG,**cfg}.items(): getattr(dut,k).value=v
    async def go(s):
        d=s.d
        cocotb.start_soon(Clock(d.clk,2,'ns').start())
        d.rst_n.value=0;d.run.value=0;d.pins_in.value=255;d.tx_empty.value=1;d.tx_data.value=0;d.rx_full.value=0;d.irq_clr_ext.value=0;d.irq_set_ext.value=0;d.line_cfg.value=0;d.stop_pc.value=0;d.crc_poly.value=0;d.inst.value=0
        for i in range(3): await FallingEdge(d.clk)
        d.rst_n.value=1
        for i in range(3): await FallingEdge(d.clk)
        d.run.value=1; s.sync=[255,255]; s.drive()
    def drive(s):
        d=s.d
        d.inst.value=s.p[int(d.pc.value)]
        d.tx_empty.value=int(not s.tx); d.tx_data.value=s.tx[0] if s.tx else 0
        d.irq_clr_ext.value=s.clr; s.clr=0; d.irq_set_ext.value=s.set; s.set=0
    async def step(s):
        # state sampled just before posedge
        d=s.d
        await ReadOnly()
        pop,push=int(d.tx_pop.value),int(d.rx_push.value)
        if push: s.rx.append(int(d.rx_data.value))
        await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        if pop: s.tx.pop(0)
        o,e=int(d.pins_out.value),int(d.pins_oe.value)
        bus=s.ext(o,e)
        s.log.append(bus); s.bus=bus; s.cyc+=1
        d.pins_in.value=s.sync[0]; s.sync=[s.sync[1],bus]   # 2-cycle synchroniser
        s.drive()
    async def run(s,n):
        for _ in range(n): await s.step()
def res(o,e,ext=0xff): return (o&e)|(ext&~e&0xff)

@cocotb.test()
async def uart_tx(d):
    B=520
    P=[PULL(8),SET('pins',0,d=1),OUT('pins',1,d=2),JMP('nosre',2),SET('pins',1,d=3)]
    P.append(JMP('al',0))
    data=[0x55,0xA3,0x00,0xFF]
    h=H(d,P,[B-1,B-2,B-3],data,lambda o,e:res(o,e),osr_shift_right=1,init_oe=1,init_out=1)
    await h.go(); await h.run(B*45)
    got=[];i=0;l=h.log
    while i<len(l)-10*B:
        if l[i]&1: i+=1;continue
        got.append(sum((l[i+B//2+B*(k+1)]&1)<<k for k in range(8))); assert l[i+B//2+9*B]&1; i+=B//2+9*B
    assert got==data; d._log.info(f"UART TX ok, {len(P)} instr")
@cocotb.test()
async def uart_rx(d):
    B=520
    P=[WAIT('low','pin',0,d=1),IN('pins',1,d=2),JMP('nisrf',1),JMP('pin',5),IRQ(0),PUSH(8),WAIT('high','pin',0),JMP('al',0)]
    data=[0x55,0xA3,0x00,0xFF,0x17]
    w=[1]*50+sum([[0]*B+[v for k in range(8) for v in [(x>>k)&1]*B]+[1]*B for x in data],[])+[1]*B
    h=H(d,P,[B*3//2-3,B-2],[],None,isr_shift_right=1,isr_thresh_cfg=8)
    h.ext=lambda o,e:w[min(h.cyc,len(w)-1)]
    await h.go(); await h.run(len(w))
    assert [v>>24 for v in h.rx]==data; assert int(d.irq_flags.value)==0
    d._log.info(f"UART RX ok, {len(P)} instr, back-to-back")
async def spi(d,cpol,cpha,dl):
    # SCK=0 MOSI=1 CS=2 MISO=3
    I=cpol; a,c=(I,1-I) if not cpha else (1-I,I)
    P=[SET('pins',1,ss=I),PULL(8,ss=I),SET('pins',0,ss=I,d=1),
       OUT('pins',1,ss=a,d=1),IN('pins',1,ss=c,d=2),JMP('nosre',3,ss=c),PUSH(8,ss=I),JMP('al',0,ss=I)]
    tx=[0xA5,0x3C,0x81]; so=[0x96,0x0F,0xE1]; st=dict(sck=cpol,cs=1,n=0,sh=0,miso=0,got=[],w=0)
    def dev(o,e):
        sck,mosi,cs=o&1,o>>1&1,o>>2&1
        if cs: st.update(n=0,sh=0)
        elif st['cs'] and not cs and not cpha: st['miso']=so[st['w']]>>7&1
        if not cs and sck!=st['sck']:
            lead=(sck!=cpol)
            if lead!=bool(cpha):
                st['sh']=st['sh']<<1|mosi; st['n']+=1
                if st['n']==8: st['got'].append(st['sh']); st['w']+=1
            else:
                k=st['n']
                if k<8: st['miso']=so[st['w']]>>(7-k)&1
        st['sck']=sck;st['cs']=cs
        return o|st['miso']<<3
    h=H(d,P,[dl,dl-1],[t<<24 for t in tx],dev,side_en=1,side_pin=0,out_base=1,set_base=2,in_base=3,init_oe=7,init_out=4|cpol)
    await h.go(); await h.run(400+dl*80)
    assert st['got']==tx, st; assert [v&255 for v in h.rx]==so,(h.rx)
    return len(P)
@cocotb.test()
async def spi_modes(d):
    for m in range(4):
        n=await spi(d,m>>1,m&1,6)
        d.rst_n.value=0
        d._log.info(f"SPI mode {m} full duplex ok, {n} instr")
@cocotb.test()
async def i2c(d):
    # SDA=0 SCL=1, open drain. word: [31:27]=routine address, then 9 bits (inverted)
    ST,BY,RS,SP=2,5,11,14
    P=[PULL(14,ss=0),OUT('pc',5,ss=0),SET('pindirs',1,ss=0,d=1),PULL(14,ss=1,d=1),OUT('pc',5,ss=1),
       OUT('pindirs',1,ss=1,d=1),WAIT('high','pin',1,ss=0,d=1),IN('pins',1,ss=0),JMP('nosre',5,ss=1),PUSH(ss=1),JMP('al',3,ss=1),
       SET('pindirs',0,ss=1,d=1),SET('pindirs',0,ss=0,d=1),JMP('al',2,ss=0),
       SET('pindirs',1,ss=1,d=1),SET('pindirs',1,ss=0,d=1),SET('pindirs',0,ss=0,d=1),JMP('al',0,ss=0)]
    op=lambda a:a<<27
    by=lambda v,ack:BY<<27|((~v&255)<<1|ack)<<18
    tx=[op(ST),by(0x50<<1,0),by(0x42,0),op(RS),by(0x50<<1|1,0),by(0xff,1),by(0xff,0),op(SP)]
    mem=[0xC3,0x5A]; ev=[]; s=dict(sda=1,scl=1,n=-1,sh=0,pull=0,rd=0,first=0,k=0,st=0)
    def dev(o,e):
        scl_m=0 if e&2 else 1
        if scl_m and not s['scl'] and s['st']==0 and s['n']==4 and len(ev)==1: s['st']=300   # stretch once
        if s['st']>0: s['st']-=1; scl=0 if s['st'] else scl_m; 
        else: scl=scl_m
        if s['st']==0 and scl_m and not s['scl']: s['st']=0
        sda=0 if (e&1 or s['pull']) else 1
        if scl and s['scl']:
            if s['sda'] and not sda: ev.append('S'); s.update(n=0,sh=0,rd=0,first=1,pull=0)
            if not s['sda'] and sda: ev.append('P'); s.update(n=-1)
        elif scl and not s['scl'] and s['n']>=0:
            if s['n']<8: s['sh']=s['sh']<<1|sda
            else: ev.append((s['sh']&255,sda))
            s['n']+=1
        elif not scl and s['scl'] and s['n']>=0:
            if s['n']==9:
                if s['first']: s['rd']=s['sh']&1
                elif s['rd']: s['k']+=1
                s.update(n=0,sh=0,first=0)
            slave_tx=s['rd'] and not s['first']
            if s['n']<8: s['pull']=int(bool(slave_tx) and s['k']<2 and not (mem[s['k']]>>(7-s['n']))&1)
            else: s['pull']=int(not slave_tx)
            sda=0 if (e&1 or s['pull']) else 1
        s['sda'],s['scl']=sda,scl
        return sda|scl<<1|0xfc
    h=H(d,P,[70],tx,dev,side_en=1,side_pindir=1,side_pin=1,isr_thresh_cfg=9)
    await h.go(); await h.run(16000)
    d._log.info(f"I2C events {ev} rx {[hex(v) for v in h.rx]}")
    assert ev==['S',(0xA0,0),(0x42,0),'S',(0xA1,0),(0xC3,0),(0x5A,1),'P']
    assert h.rx[3]>>1==0xC3 and h.rx[4]>>1==0x5A
    d._log.info(f"I2C master ok (stretch, rep start, read+write), {len(P)} instr")
@cocotb.test()
async def raw20M(d):
    P=[OUT('pins',1),JMP('nosre',5),PULL(),OUT('pins',1),JMP('al',5),JMP('al',0)]
    random.seed(1); w=[random.getrandbits(32) for _ in range(8)]
    h=H(d,P,[],w,lambda o,e:o,osr_shift_right=1,init_oe=1)
    await h.go(); await h.run(3*32*8+20)
    bits=[(v>>k)&1 for v in w for k in range(32)]
    ok=any([h.log[o+3*i]&1 for i in range(250)]==bits[:250] and [h.log[o+3*i+2]&1 for i in range(250)]==bits[:250] for o in range(12))
    assert ok; d._log.info("gapless 3-cycle symbols (20 Mbaud @60MHz = Manchester 10BASE-T TX, host-encoded) ok")
@cocotb.test()
async def usb_ls_tx(d):
    P=[PULL(),OUT('pins',2,d=1),JMP('nosre',4),JMP('al',0),JMP('al',1)]  # 40 cycles/bit
    P=[OUT('pins',2,d=1),JMP('nosre',4),PULL(),JMP('al',0,d=2),JMP('al',0,d=3)]
    random.seed(2); w=[random.getrandbits(32) for _ in range(4)]
    h=H(d,P,[36,0,0+1],w,lambda o,e:o,osr_shift_right=1,init_oe=3,out_count=2)
    await h.go(); await h.run(40*16*4+60)
    sy=[(v>>(2*k))&3 for v in w for k in range(16)]
    assert any([h.log[o+40*i]&3 for i in range(60)]==sy[:60] and [h.log[o+40*i+39]&3 for i in range(60)]==sy[:60] for o in range(80))
    d._log.info("USB-LS rate differential TX (host-encoded) ok")
@cocotb.test()
async def bug_count32(d):
    # IN 32 twice: ISR must still read full
    P=[IN('x',32),IN('x',32),JMP('nisrf',5),SET('pins',1),JMP('al',4),SET('pins',2),JMP('al',6)]
    h=H(d,P,[],[],lambda o,e:o,set_count=2,init_oe=3); await h.go(); await h.run(12)
    assert int(d.cu.isr_cnt.value)==32 and h.bus==1
    d._log.info(f"BUGCHECK count 32+32: isr_cnt={int(d.cu.isr_cnt.value)} -> {'BUG' if h.bus==2 else 'fine'}")
@cocotb.test()
async def edge_missed(d):
    # falling edge lands while previous instruction is executing
    out=[]
    for t in range(0,12):
        P=[SET('x',0,d=1),WAIT('fall','pin',0),SET('pins',1),JMP('al',3)]
        h=H(d,P,[4],[],None,set_base=1,init_oe=2); h.ext=lambda o,e:(0 if h.cyc>=t else 1)|(o&2)
        await h.go(); await h.run(40); out.append((t,h.bus>>1&1)); d.rst_n.value=0
    d._log.info(f"EDGE seen by drop-cycle: {out}")
@cocotb.test()
async def status_live_loopback(d):
    # IRQ handshake: IRQ wait released by host clear; stale flag survives run=0
    P=[IRQ(3,w=1),SET('pins',1),IRQ(2),JMP('al',3)]
    h=H(d,P,[],[],lambda o,e:o,init_oe=1); await h.go(); await h.run(10); a=h.bus; h.clr=8; await h.run(6); b_=h.bus
    d.run.value=0; await h.run(4); f=int(d.irq_flags.value)
    assert (a,b_,f)==(0,1,0)
    d._log.info(f"IRQWAIT before={a} after={b_}; flags after run=0: {f:#x}")

@cocotb.test()
async def step1_osr_count32(d):
    P=[PULL(),OUT('null',32),OUT('null',32),JMP('nosre',5),SET('pins',1),JMP('al',5)]
    h=H(d,P,[],[5],lambda o,e:o,init_oe=1); await h.go(); await h.run(12)
    assert h.bus==1 and int(d.cu.osr_cnt.value)==32
@cocotb.test()
async def step1_irq_set(d):
    P=[WAIT('high','irq',3),SET('pins',1),JMP('al',2)]
    h=H(d,P,[],[],lambda o,e:o,init_oe=1); await h.go(); await h.run(20); assert h.bus==0
    h.set=8; await h.run(5); assert h.bus==1 and int(d.irq_flags.value)==0
@cocotb.test()
async def step1_timeout(d):
    for T in (1,2,10,300):
        # pin never falls: escape after exactly T cycles, skipping the WAIT's delay
        P=[WAIT('low','pin',1,d=1,to=1),SET('pins',2),JMP('al',2),SET('pins',1),JMP('al',4)]
        h=H(d,P,[50],[],lambda o,e:o|2,init_oe=1,set_count=1,abort_addr=3,wait_timeout=T)
        await h.go(); await h.run(T+5)
        assert h.log.index(3)==T, (T,h.log.index(3)); d.rst_n.value=0
    # to=0 ignores the timeout
    P[0]=WAIT('low','pin',1)
    h=H(d,P,[],[],lambda o,e:o|2,init_oe=1,abort_addr=3,wait_timeout=10); await h.go(); await h.run(60); assert h.bus==2
@cocotb.test()
async def step1_wait_wins_tie(d):
    # pin0 falls and abort pin1 falls in the same cycle -> normal path
    P=[WAIT('low','pin',0,ab=1),SET('pins',1),JMP('al',2),SET('pins',2),JMP('al',4)]
    h=H(d,P,[],[],None,set_base=4,set_count=2,init_oe=0x30,abort_pin=1,abort_cond=0,abort_addr=3)
    h.ext=lambda o,e:(0 if h.cyc>=9 else 3)|o&0x30
    await h.go(); await h.run(20); assert h.bus>>4==1
@cocotb.test()
async def step1_spi_slave_cs_drop(d):
    # SCK=0 MOSI=1 CS=2. Mode 0 receive. First byte is cut after 3 bits, next one is complete.
    P=[MOV('isr','null'),WAIT('low','gpio',2),WAIT('low','gpio',0,ab=1),WAIT('high','gpio',0,ab=1),IN('pins',1),JMP('nisrf',2),PUSH(8),JMP('al',2)]
    w=[4]*20
    def send(v,nb): 
        r=[0]*20
        for k in range(nb): b=(v>>(7-k))&1; r+=[b<<1]*10+[b<<1|1]*10
        return r+[0]*10+[4]*30
    w+=send(0xFF,3)+send(0xA5,8)+send(0x3C,8)
    h=H(d,P,[],[],None,in_base=1,isr_thresh_cfg=8,abort_pin=2,abort_cond=1,abort_addr=0)
    h.ext=lambda o,e:w[min(h.cyc,len(w)-1)]
    await h.go(); await h.run(len(w)+10); assert h.rx==[0xA5,0x3C],h.rx
    d._log.info(f"SPI slave survives CS drop ok, {len(P)} instr")
@cocotb.test()
async def step1_i2c_stop(d):
    # SDA=0 SCL=1. Only the "wait for SCL low" uses ab: SDA rising while SCL is high = STOP.
    P=[WAIT('high','gpio',1),IN('pins',1),WAIT('low','gpio',1,ab=1),JMP('al',0),IRQ(1),JMP('al',5)]
    w=[]
    for b in (0,1,0,1,1): w+=[b]*10+[b|2]*10     # SDA rises while SCL is low: not a STOP
    n0=len(w); w+=[0]*10+[2]*10; n1=len(w); w+=[3]*30
    h=H(d,P,[],[],None,abort_pin=0,abort_cond=3,abort_addr=4)
    h.ext=lambda o,e:w[min(h.cyc,len(w)-1)]
    await h.go(); await h.run(n1); assert int(d.irq_flags.value)==0
    await h.run(10); assert int(d.irq_flags.value)==2
    d._log.info("I2C STOP detected ok, no false triggers")
