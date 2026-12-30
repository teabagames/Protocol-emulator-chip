`default_nettype none

// ============================================================================
// Latch storage. Latches are much smaller than flip-flops, so everything the host writes
// (programs, config, TX data) is kept in them.
//
// Write rule: wdata must stay still for the clock after `we`. host_spi guarantees this, because
// its data register only changes when the next SPI bit arrives, several clocks later.
//   clock 0: we = 1, the row is decoded
//   clock 1: that row's enable (straight from a flip-flop, so no glitches) is high, the row follows wdata
//   clock 2: the enable is low, the row holds the value
// During reset every row is open and wdata is 0, so everything starts at 0.
// ============================================================================
module latch_word #(parameter W = 16) (
    input  wire         open,
    input  wire [W-1:0] d,
    output reg  [W-1:0] q
);
    /* verilator lint_off LATCH */
    always @(*) if (open) q = d;
    /* verilator lint_on LATCH */
endmodule

module latch_rows #(parameter ROWS = 32, parameter AW = 5, parameter W = 16) (
    input  wire              clk, rst_n,
    input  wire              we,
    input  wire [AW-1:0]     addr,
    input  wire [W-1:0]      wdata,
    output wire [ROWS*W-1:0] q            // all rows, row 0 at the bottom
);
    reg [ROWS-1:0] open;
    genvar r;
    generate for (r = 0; r < ROWS; r = r + 1) begin : rows
        always @(posedge clk) open[r] <= !rst_n || (we && addr == r[AW-1:0]);
        latch_word #(.W(W)) row (.open(open[r]), .d(wdata), .q(q[r*W +: W]));
    end endgenerate
endmodule

// ============================================================================
// prog_mem: 32 instructions x 16 bits.
// One read port, always addressed by the CPU's pc. While the core is stopped, pc follows the host's
// address, so the host reads back through the same port. (Choosing between pc and the host address
// here instead would put that choice on every instruction fetch.)
// ============================================================================
module prog_mem (
    input  wire        clk, rst_n,
    input  wire        run,
    input  wire        we,       // ignored while run = 1
    input  wire [4:0]  addr,     // host write address
    input  wire [15:0] wdata,
    input  wire [4:0]  pc,
    output wire [15:0] inst      // instruction at pc
);
    wire [511:0] mem;
    latch_rows #(.ROWS(32), .AW(5), .W(16)) rows (.clk(clk), .rst_n(rst_n), .we(we && !run),
        .addr(addr), .wdata(wdata), .q(mem));
    assign inst = mem[{pc, 4'd0} +: 16];
endmodule

// ============================================================================
// cfg_regs: 16 words x 16 bits holding every CPU setting.
//  0-6  delay_table codes 1..7
//  7    wait_timeout
//  8    [4:0] isr_thresh  [9:5] osr_thresh  [10] isr_shift_right  [11] osr_shift_right
//       [12] side_en  [13] side_pindir  [15:14] abort_cond
//  9    [2:0] side_pin  [5:3] out_base  [8:6] set_base  [11:9] in_base  [14:12] jmp_pin
//  10   [2:0] set_count  [6:3] out_count  [9:7] abort_pin  [14:10] abort_addr
//  11   [7:0] init_oe  [15:8] init_out
//  12   [7:0] pin_mask: chip pins this core is allowed to drive
//  13   line_cfg (see LINE UNIT in fullcpu.v)
//  14   crc_poly[15:0]     15   crc_poly[31:16]
// ============================================================================
module cfg_regs (
    input  wire         clk, rst_n, run,
    input  wire         we,      // ignored while run = 1
    input  wire [3:0]   addr,
    input  wire [15:0]  wdata,
    output wire [15:0]  rdata,
    output wire [111:0] delay_table,
    output wire [15:0]  wait_timeout,
    output wire [4:0]   isr_thresh_cfg, osr_thresh_cfg,
    output wire         isr_shift_right, osr_shift_right, side_en, side_pindir,
    output wire [1:0]   abort_cond,
    output wire [2:0]   side_pin, out_base, set_base, in_base, jmp_pin,
    output wire [2:0]   set_count,
    output wire [3:0]   out_count,
    output wire [2:0]   abort_pin,
    output wire [4:0]   abort_addr,
    output wire [7:0]   init_oe, init_out,
    output wire [7:0]   pin_mask,
    output wire [15:0]  line_cfg,
    output wire [31:0]  crc_poly
);
    wire [255:0] all;
    latch_rows #(.ROWS(16), .AW(4), .W(16)) rows (.clk(clk), .rst_n(rst_n), .we(we && !run),
        .addr(addr), .wdata(wdata), .q(all));
    wire [15:0] r [0:15];
    genvar i;
    generate for (i = 0; i < 16; i = i + 1) begin : words
        assign r[i] = all[i*16 +: 16];
    end endgenerate
    assign rdata = r[addr];

    assign delay_table  = {r[6], r[5], r[4], r[3], r[2], r[1], r[0]};
    assign wait_timeout = r[7];
    assign {abort_cond, side_pindir, side_en, osr_shift_right, isr_shift_right,
            osr_thresh_cfg, isr_thresh_cfg} = r[8];
    assign {jmp_pin, in_base, set_base, out_base, side_pin} = r[9][14:0];
    assign {abort_addr, abort_pin, out_count, set_count}    = r[10][14:0];
    assign {init_out, init_oe} = r[11];
    assign pin_mask = r[12][7:0];
    assign line_cfg = r[13];
    assign crc_poly = {r[15], r[14]};
endmodule

// ============================================================================
// fifo: 4 words x 32 bits. The oldest word is always visible on rdata;
// pop moves on to the next one. Push when full and pop when empty are ignored.
// ============================================================================
module fifo (
    input  wire        clk, rst_n,
    input  wire        flush,    // empty the FIFO
    input  wire        push,
    input  wire [31:0] wdata,
    input  wire        pop,
    output wire [31:0] rdata,
    output wire        empty, full,
    output reg  [2:0]  count     // 0..4
);
    reg [31:0] mem [0:3];
    reg [1:0]  wp, rp;           // write / read positions, wrap 3 -> 0
    wire do_push = push && !full;
    wire do_pop  = pop  && !empty;
    assign empty = (count == 3'd0);
    assign full  = (count == 3'd4);
    assign rdata = mem[rp];
    always @(posedge clk) begin
        if (do_push) mem[wp] <= wdata;
        if (!rst_n || flush) begin
            wp <= 2'd0; rp <= 2'd0; count <= 3'd0;
        end else begin
            if (do_push) wp <= wp + 2'd1;
            if (do_pop)  rp <= rp + 2'd1;
            count <= count + {2'd0, do_push} - {2'd0, do_pop};
        end
    end
endmodule

// ============================================================================
// tx_fifo: like fifo, but stored in latches. A pushed word becomes visible one clock later than in
// fifo, once its latch has closed. Pushes must be at least 2 clocks apart (host_spi: 8 or more).
// ============================================================================
module tx_fifo (
    input  wire        clk, rst_n,
    input  wire        flush,
    input  wire        push,
    input  wire [31:0] wdata,
    input  wire        pop,
    output wire [31:0] rdata,
    output wire        empty,
    output reg  [2:0]  count     // 0..4
);
    reg  [1:0] wp, rp;
    reg        written;          // the row at wp is open now and counts from the next clock
    wire       do_push = push && (count != 3'd4);
    wire       do_pop  = pop && !empty;
    wire [127:0] mem;
    latch_rows #(.ROWS(4), .AW(2), .W(32)) rows (.clk(clk), .rst_n(rst_n), .we(do_push),
        .addr(wp), .wdata(wdata), .q(mem));
    assign empty = (count == 3'd0);
    assign rdata = mem[{rp, 5'd0} +: 32];
    always @(posedge clk) begin
        if (!rst_n || flush) begin
            wp <= 2'd0; rp <= 2'd0; count <= 3'd0; written <= 1'b0;
        end else begin
            written <= do_push;
            if (written) wp <= wp + 2'd1;
            if (do_pop)  rp <= rp + 2'd1;
            count <= count + {2'd0, written} - {2'd0, do_pop};
        end
    end
endmodule

// ============================================================================
// core: CPU + its storage. The host loader drives the host_* side.
// ============================================================================
module core (
    input  wire        clk, rst_n, run,
    // program and config
    input  wire        prog_we, cfg_we,
    input  wire [4:0]  host_addr,
    input  wire [4:0]  host_addr_next, // value host_addr will have after this clock
    input  wire [15:0] host_wdata,
    output wire [15:0] prog_rdata,     // valid while run = 0
    output wire [15:0] cfg_rdata,
    // data
    input  wire        fifo_flush,
    input  wire        tx_push,
    input  wire [31:0] tx_wdata,
    output wire [2:0]  tx_count,
    input  wire        rx_pop,
    output wire [31:0] rx_rdata,
    output wire [2:0]  rx_count,
    // flags and pins
    input  wire [7:0]  irq_clr, irq_set,
    output wire [7:0]  irq_flags, irq_raise,
    input  wire [7:0]  pins_in,        // already synchronized
    output wire [7:0]  pins_out, pins_oe,
    output wire [7:0]  pin_mask
);
    wire [15:0]  inst;
    wire [4:0]   pc;
    wire [111:0] delay_table;
    wire [15:0]  wait_timeout;
    wire [4:0]   isr_th, osr_th, abort_addr;
    wire         isr_sr, osr_sr, side_en, side_pindir;
    wire [1:0]   abort_cond;
    wire [2:0]   side_pin, out_base, set_base, in_base, jmp_pin, set_count, abort_pin;
    wire [3:0]   out_count;
    wire [7:0]   init_oe, init_out;
    wire [15:0]  line_cfg;
    wire [31:0]  crc_poly;
    wire [31:0]  tx_data, rx_data;
    wire         tx_empty, tx_pop, rx_full, rx_push;

    assign prog_rdata = inst;

    // The CPU starts and stops one clock after run. While stopped, pc tracks host_addr for read-back;
    // in the first clock of run it returns to 0, so the CPU starts at address 0.
    reg cpu_run;
    always @(posedge clk) cpu_run <= rst_n && run;
    wire [4:0] stop_pc = run ? 5'd0 : host_addr_next;

    prog_mem pm (.clk(clk), .rst_n(rst_n), .run(run), .we(prog_we), .addr(host_addr), .wdata(host_wdata),
                 .pc(pc), .inst(inst));

    // addresses 16-31 are not config registers
    cfg_regs cr (.clk(clk), .rst_n(rst_n), .run(run), .we(cfg_we && !host_addr[4]),
        .addr(host_addr[3:0]), .wdata(host_wdata), .rdata(cfg_rdata),
        .delay_table(delay_table), .wait_timeout(wait_timeout),
        .isr_thresh_cfg(isr_th), .osr_thresh_cfg(osr_th),
        .isr_shift_right(isr_sr), .osr_shift_right(osr_sr),
        .side_en(side_en), .side_pindir(side_pindir), .abort_cond(abort_cond),
        .side_pin(side_pin), .out_base(out_base), .set_base(set_base), .in_base(in_base),
        .jmp_pin(jmp_pin), .set_count(set_count), .out_count(out_count),
        .abort_pin(abort_pin), .abort_addr(abort_addr), .init_oe(init_oe), .init_out(init_out),
        .pin_mask(pin_mask), .line_cfg(line_cfg), .crc_poly(crc_poly));

    tx_fifo tx (.clk(clk), .rst_n(rst_n), .flush(fifo_flush), .push(tx_push), .wdata(tx_wdata),
             .pop(tx_pop), .rdata(tx_data), .empty(tx_empty), .count(tx_count));
    fifo rx (.clk(clk), .rst_n(rst_n), .flush(fifo_flush), .push(rx_push), .wdata(rx_data),
             .pop(rx_pop), .rdata(rx_rdata), .empty(), .full(rx_full), .count(rx_count));

    fullcpu cpu (.clk(clk), .rst_n(rst_n), .run(cpu_run), .stop_pc(stop_pc), .inst(inst), .pc(pc),
        .delay_table(delay_table), .isr_thresh_cfg(isr_th), .osr_thresh_cfg(osr_th),
        .isr_shift_right(isr_sr), .osr_shift_right(osr_sr), .side_en(side_en),
        .side_pindir(side_pindir), .side_pin(side_pin), .out_base(out_base), .set_base(set_base),
        .in_base(in_base), .jmp_pin(jmp_pin), .set_count(set_count), .out_count(out_count),
        .init_oe(init_oe), .init_out(init_out), .abort_pin(abort_pin), .abort_cond(abort_cond),
        .abort_addr(abort_addr), .wait_timeout(wait_timeout),
        .pins_in(pins_in), .pins_out(pins_out), .pins_oe(pins_oe),
        .tx_data(tx_data), .tx_empty(tx_empty), .tx_pop(tx_pop),
        .rx_data(rx_data), .rx_full(rx_full), .rx_push(rx_push),
        .irq_clr_ext(irq_clr), .irq_set_ext(irq_set), .irq_flags(irq_flags),
        .irq_raise(irq_raise), .line_cfg(line_cfg), .crc_poly(crc_poly));
endmodule
