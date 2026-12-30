/*
 * Copyright (c) 2026 Haitham A Natsheh
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

// Protocol emulator: four small programmable CPUs share 8 protocol pins.
// ui_in: [0] host SCK  [1] host CS#  [5:2] host data in (ui[2] = MOSI)
// uo_out: [3:0] host data out (uo[0] = MISO)  [4] an IRQ flag 0-3 is set
//         [5] a core has RX data  [6] TX FIFO of the addressed core is full  [7] a core is running
// uio: protocol pins 0-7
module tt_um_teabagames_protocol_emulator (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);
    localparam N = 4;

    // ---------------- reset and pin synchronizers ----------------
    reg [1:0] rst_s;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) rst_s <= 2'b00;
        else        rst_s <= {rst_s[0], 1'b1};
    wire rst_ok = rst_s[1];

    reg [7:0] pins_s0, pins_s1;
    always @(posedge clk) begin
        pins_s0 <= uio_in;
        pins_s1 <= pins_s0;
    end

    // ---------------- host interface ----------------
    wire [3:0]  run;
    wire [1:0]  sel;
    wire [4:0]  addr, addr_next;
    wire [31:0] wdata;
    wire        prog_we, cfg_we, tx_push, rx_pop, flush, irq_set, irq_clr;
    wire [15:0] prog_rdata [0:N-1], cfg_rdata [0:N-1];
    wire [31:0] rx_rdata [0:N-1];
    wire [2:0]  rx_count [0:N-1], tx_count [0:N-1];
    wire [7:0]  irq_flags [0:N-1], irq_raise [0:N-1];
    wire [7:0]  core_out [0:N-1], core_oe [0:N-1], mask [0:N-1];
    wire [3:0]  q;

    host_spi host (.clk(clk), .rst_n(rst_ok), .sck_pin(ui_in[0]), .cs_n_pin(ui_in[1]),
        .d_pin(ui_in[5:2]), .q_pin(q), .run(run), .sel(sel), .addr(addr), .addr_next(addr_next), .wdata(wdata),
        .prog_we(prog_we), .cfg_we(cfg_we), .tx_push(tx_push), .rx_pop(rx_pop),
        .flush(flush), .irq_set(irq_set), .irq_clr(irq_clr),
        .prog_rdata(prog_rdata[sel]), .cfg_rdata(cfg_rdata[sel]), .rx_rdata(rx_rdata[sel]),
        .rx_count(rx_count[sel]), .tx_count(tx_count[sel]), .irq_flags(irq_flags[sel]));

    // ---------------- cores ----------------
    wire [7:0] raise_all [0:N];           // OR of the flags raised by all cores
    wire [7:0] out_all [0:N], oe_all [0:N];
    wire [N-1:0] has_rx, has_irq;
    assign raise_all[0] = 8'd0;
    assign out_all[0]   = 8'd0;
    assign oe_all[0]    = 8'd0;

    genvar g;
    generate for (g = 0; g < N; g = g + 1) begin : cores
        wire me = (sel == g);
        core c (.clk(clk), .rst_n(rst_ok), .run(run[g]),
            .prog_we(prog_we && me), .cfg_we(cfg_we && me), .host_addr(addr), .host_addr_next(addr_next),
            .host_wdata(wdata[15:0]), .prog_rdata(prog_rdata[g]), .cfg_rdata(cfg_rdata[g]),
            .fifo_flush(flush && me), .tx_push(tx_push && me), .tx_wdata(wdata),
            .tx_count(tx_count[g]), .rx_pop(rx_pop && me), .rx_rdata(rx_rdata[g]),
            .rx_count(rx_count[g]),
            .irq_clr((irq_clr && me) ? wdata[7:0] : 8'd0),
            // flags 4-7 are shared: raising one raises it in every core
            .irq_set(((irq_set && me) ? wdata[7:0] : 8'd0) | {raise_all[N][7:4], 4'd0}),
            .irq_flags(irq_flags[g]), .irq_raise(irq_raise[g]),
            .pins_in(pins_s1), .pins_out(core_out[g]), .pins_oe(core_oe[g]), .pin_mask(mask[g]));

        wire [7:0] drive = core_oe[g] & mask[g];      // a core only drives pins it owns
        assign raise_all[g+1] = raise_all[g] | irq_raise[g];
        assign out_all[g+1]   = out_all[g] | (core_out[g] & drive);
        assign oe_all[g+1]    = oe_all[g] | drive;
        assign has_rx[g]      = (rx_count[g] != 3'd0);
        assign has_irq[g]     = (irq_flags[g][3:0] != 4'd0);
    end endgenerate

    assign uio_out = out_all[N];
    assign uio_oe  = oe_all[N];
    assign uo_out  = {|run, (tx_count[sel] == 3'd4), |has_rx, |has_irq, q};

    wire _unused = &{ena, ui_in[7:6], 1'b0};
endmodule
