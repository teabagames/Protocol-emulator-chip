`default_nettype none

module fullcpu (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         run,             // 0 = stopped, 1 = execute
    input  wire [4:0]   stop_pc,         // pc while stopped; must be 0 in the clock before run goes high

    // program memory
    input  wire [15:0]  inst,            // instruction at address pc
    output wire [4:0]   pc,

    // configuration (written by the host before run = 1)
    input  wire [111:0] delay_table,     // entries 001..111, 16 bits each (entry 000 = 0)
    input  wire [4:0]   isr_thresh_cfg,  // 0 = 32
    input  wire [4:0]   osr_thresh_cfg,  // 0 = 32
    input  wire         isr_shift_right, // 1 = LSB-first (UART), 0 = MSB-first (SPI, I2C)
    input  wire         osr_shift_right,
    input  wire         side_en,
    input  wire         side_pindir,     // 0 = side-set drives the level, 1 = drives OE (open-drain, I2C)
    input  wire [2:0]   side_pin,
    input  wire [2:0]   out_base,
    input  wire [2:0]   set_base,
    input  wire [2:0]   in_base,
    input  wire [2:0]   jmp_pin,
    input  wire [2:0]   set_count,       // pins written by SET pins/pindirs (1..5)
    input  wire [3:0]   out_count,       // pins written by MOV pins (1..8)
    input  wire [7:0]   init_oe,         // pin directions applied while run = 0 (1 = output)
    input  wire [7:0]   init_out,        // pin levels applied while run = 0
    input  wire [2:0]   abort_pin,       // pin watched by WAITs with imm5[3] = 1
    input  wire [1:0]   abort_cond,      // 00 low, 01 high, 10 falling, 11 rising
    input  wire [4:0]   abort_addr,      // where an aborted / timed-out WAIT jumps
    input  wire [15:0]  wait_timeout,    // max cycles for WAITs with imm5[4] = 1 (0 = off)
    input  wire [15:0]  line_cfg,        // line coding, see LINE UNIT below
    input  wire [31:0]  crc_poly,        // CRC polynomial, bit-reversed form

    // pins (pins_in must already be synchronized)
    input  wire [7:0]   pins_in,
    output wire [7:0]   pins_out,
    output wire [7:0]   pins_oe,         // 1 = drive, 0 = release

    // TX FIFO (host -> chip)
    input  wire [31:0]  tx_data,
    input  wire         tx_empty,
    output wire         tx_pop,

    // RX FIFO (chip -> host)
    output wire [31:0]  rx_data,
    input  wire         rx_full,
    output wire         rx_push,

    // IRQ flags
    input  wire [7:0]   irq_clr_ext,     // host clears flags
    input  wire [7:0]   irq_set_ext,     // host sets flags
    output wire [7:0]   irq_flags,
    output wire [7:0]   irq_raise        // flags this CPU is raising right now (for the other cores)
);

// ________________________________DECODER________________________________
wire [2:0] opcode;
wire       ss;
wire [2:0] delay;
wire       blk, clr, stall;
wire [1:0] op;
wire [2:0] dest;
reg  [2:0] cond, src;
wire [4:0] imm5;

always @(*) begin
    // JMP: cond = [8:6]   WAIT: cond = [8:7]
    if (inst[13]) cond = {1'b0, inst[8:7]};
    else          cond = inst[8:6];

    // MOV: src = [5:3]   IN: src = [8:6]   WAIT: src = [6:5]
    if      (inst[15]) src = inst[5:3];
    else if (inst[14]) src = inst[8:6];
    else               src = {1'b0, inst[6:5]};
end

assign opcode = inst[15:13];
assign ss     = inst[12];
assign delay  = inst[11:9];
assign blk    = inst[7];   // PUSH / PULL
assign clr    = inst[8];   // IRQ clear; also PUSH (0) / PULL (1)
assign stall  = inst[7];   // IRQ wait
assign op     = inst[2:1];
assign dest   = inst[8:6];
assign imm5   = inst[4:0];

// ________________________________CONTROL_UNIT________________________________
ControlUnit cu (
    .clk(clk), .rst_n(rst_n), .run(run), .stop_pc(stop_pc),
    .opcode(opcode), .ss(ss), .delay(delay),
    .blk(blk), .clr(clr), .stall(stall),
    .op(op), .dest(dest), .cond(cond), .src(src), .imm5(imm5),
    .delay_table(delay_table),
    .isr_thresh_cfg(isr_thresh_cfg), .osr_thresh_cfg(osr_thresh_cfg),
    .isr_shift_right(isr_shift_right), .osr_shift_right(osr_shift_right),
    .side_en(side_en), .side_pindir(side_pindir), .side_pin(side_pin),
    .out_base(out_base), .set_base(set_base), .in_base(in_base), .jmp_pin(jmp_pin),
    .set_count(set_count), .out_count(out_count),
    .init_oe(init_oe), .init_out(init_out),
    .abort_pin(abort_pin), .abort_cond(abort_cond), .abort_addr(abort_addr), .wait_timeout(wait_timeout),
    .pins_in(pins_in), .pins_out(pins_out), .pins_oe(pins_oe),
    .tx_data(tx_data), .tx_empty(tx_empty), .tx_pop(tx_pop),
    .rx_data(rx_data), .rx_full(rx_full), .rx_push(rx_push),
    .irq_clr_ext(irq_clr_ext), .irq_set_ext(irq_set_ext), .irq_flags(irq_flags), .irq_raise(irq_raise),
    .line_cfg(line_cfg), .crc_poly(crc_poly),
    .pc(pc)
);

endmodule


// ============================================================================
// ControlUnit: executes one decoded instruction.
// Each instruction takes 1 cycle + its delay + any stall.
// ============================================================================
module ControlUnit (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         run,
    input  wire [4:0]   stop_pc,

    // from the decoder
    input  wire [2:0]   opcode,
    input  wire         ss,
    input  wire [2:0]   delay,
    input  wire         blk, clr, stall,
    input  wire [1:0]   op,
    input  wire [2:0]   dest,
    input  wire [2:0]   cond,
    input  wire [2:0]   src,
    input  wire [4:0]   imm5,

    // configuration
    input  wire [111:0] delay_table,
    input  wire [4:0]   isr_thresh_cfg,
    input  wire [4:0]   osr_thresh_cfg,
    input  wire         isr_shift_right,
    input  wire         osr_shift_right,
    input  wire         side_en,
    input  wire         side_pindir,
    input  wire [2:0]   side_pin,
    input  wire [2:0]   out_base,
    input  wire [2:0]   set_base,
    input  wire [2:0]   in_base,
    input  wire [2:0]   jmp_pin,
    input  wire [2:0]   set_count,
    input  wire [3:0]   out_count,
    input  wire [7:0]   init_oe,
    input  wire [7:0]   init_out,
    input  wire [2:0]   abort_pin,       // pin watched by WAITs with imm5[3] = 1
    input  wire [1:0]   abort_cond,      // 00 low, 01 high, 10 falling, 11 rising
    input  wire [4:0]   abort_addr,      // where an aborted / timed-out WAIT jumps
    input  wire [15:0]  wait_timeout,    // max cycles for WAITs with imm5[4] = 1 (0 = off)
    input  wire [15:0]  line_cfg,        // line coding, see LINE UNIT below
    input  wire [31:0]  crc_poly,        // CRC polynomial, bit-reversed form

    // pins
    input  wire [7:0]   pins_in,
    output reg  [7:0]   pins_out,
    output reg  [7:0]   pins_oe,

    // FIFOs
    input  wire [31:0]  tx_data,
    input  wire         tx_empty,
    output wire         tx_pop,
    output wire [31:0]  rx_data,
    input  wire         rx_full,
    output wire         rx_push,

    // IRQ
    input  wire [7:0]   irq_clr_ext,
    input  wire [7:0]   irq_set_ext,
    output reg  [7:0]   irq_flags,
    output wire [7:0]   irq_raise,

    output reg  [4:0]   pc
);

    // opcodes
    localparam JMP  = 3'b000, WAIT = 3'b001, IN  = 3'b010, OUT = 3'b011,
               PSPL = 3'b100, MOV  = 3'b101, IRQ = 3'b110, SET = 3'b111;

    // ---------------- state ----------------
    reg [31:0] x, y;                    // scratch registers
    reg [31:0] isr, osr;                // shift registers
    reg [5:0]  isr_cnt, osr_cnt;        // bits shifted in / out (0..32)
    reg [5:0]  isr_thresh, osr_thresh;  // "full" / "empty" points (1..32)
    reg [15:0] delay_cnt;               // cycles of delay left
    reg [7:0]  pins_prev;               // last cycle's pins, for edge detection
    reg        irq_waiting;             // IRQ wait: flag already raised

    // ---------------- LINE UNIT: CRC, bit stuffing, NRZI, inversion, differential ----------------
    // It works on single-bit OUT PINS / IN PINS, so a normal bit loop needs no extra instructions.
    //   line_cfg[0]   nrzi       0 = toggle the line, 1 = hold it
    //   line_cfg[1]   out_inv    invert OUT PINS / OUT PINDIRS
    //   line_cfg[2]   diff       single-bit OUT PINS also drives out_base+1 with the opposite level
    //   line_cfg[5:3] stuff_len  insert / remove a bit after this many equal bits (0 = off)
    //   line_cfg[6]   stuff_any  0 = count only 1s (USB, HDLC), 1 = count 0s and 1s (CAN)
    //   line_cfg[8:7] crc_src    [0] = feed bits from OUT n=1, [1] = feed bits from IN n=1
    // SET LINE (dest 011): imm[1] load CRC with imm[0] (all 1s or all 0s), imm[2] restart stuffing
    //   and set the NRZI level to imm[4], imm[3] flip the output pin (Manchester second half)
    wire       nrzi      = line_cfg[0];
    wire       out_inv   = line_cfg[1];
    wire       diff      = line_cfg[2];
    wire [2:0] stuff_len = line_cfg[5:3];
    wire       stuff_any = line_cfg[6];
    wire [1:0] crc_src   = line_cfg[8:7];

    reg [31:0] crc;
    reg [2:0]  tx_run, rx_run;              // equal bits in a row so far
    reg        tx_last, rx_last;            // last bit sent / received
    reg        tx_lvl, rx_lvl;              // last line level (NRZI)

    wire tx_due = (stuff_len != 0) && (tx_run == stuff_len);  // next sent bit must be a stuff bit
    wire rx_due = (stuff_len != 0) && (rx_run == stuff_len);  // next received bit is a stuff bit

    // ---------------- helpers ----------------
    wire       executing = rst_n && run && (delay_cnt == 0);

    // bit count / threshold: 00000 means 32
    wire [5:0] n = (imm5 == 5'd0) ? 6'd32 : {1'b0, imm5};

    // A pending stuff bit keeps the bit loop going for one more pass.
    wire isr_full  = (isr_cnt >= isr_thresh) && !rx_due;
    wire osr_empty = (osr_cnt >= osr_thresh) && !tx_due;

    // input pins rotated so in_base is bit 0
    wire [7:0] pins_rot = (pins_in >> in_base) | (pins_in << (4'd8 - in_base));

    // delay table lookup (code 000 = 0 cycles)
    wire [15:0] delay_val = (delay == 3'd0) ? 16'd0
                                             : delay_table[(delay - 3'd1) * 16 +: 16];

    // ---------------- JMP condition ----------------
    reg take;
    always @(*) begin
        case (cond)
            3'b000: take = 1'b1;               // always
            3'b001: take = (x == 0);           // !X
            3'b010: take = (x != 0);           // X--
            3'b011: take = !isr_full;          // !ISRF
            3'b100: take = (y != 0);           // Y--
            3'b101: take = (x != y);           // X!=Y
            3'b110: take = pins_in[jmp_pin];   // PIN
            3'b111: take = !osr_empty;         // !OSRE
            default: take = 1'b0;
        endcase
    end

    // ---------------- WAIT condition ----------------
    // src[1:0]: 00 GPIO (absolute), 01 PIN (from in_base), 10 IRQ, 11 PIN, either edge (cond ignored)
    // cond[1:0]: 00 low, 01 high, 10 falling edge, 11 rising edge
    wire [2:0] wait_pin = (src[1:0] == 2'b00) ? imm5[2:0] : (in_base + imm5[2:0]);
    reg wait_now, wait_old;
    always @(*) begin
        if (src[1:0] == 2'b10) begin           // IRQ: level only
            wait_now = irq_flags[imm5[2:0]];
            wait_old = irq_flags[imm5[2:0]];
        end else begin                          // pin
            wait_now = pins_in[wait_pin];
            wait_old = pins_prev[wait_pin];
        end
    end

    reg wait_ok;
    always @(*) begin
        case (cond[1:0])
            2'b00: wait_ok = !wait_now;              // low
            2'b01: wait_ok =  wait_now;              // high
            2'b10: wait_ok =  wait_old && !wait_now; // falling edge
            2'b11: wait_ok = !wait_old &&  wait_now; // rising edge
        endcase
        if (src[1:0] == 2'b11) wait_ok = (wait_old != wait_now);
    end

    // ---------------- WAIT escape: abort pin or timeout ----------------
    reg  [15:0] wait_cnt;                   // cycles this WAIT has been stalled
    wire abort_now = pins_in[abort_pin];
    wire abort_old = pins_prev[abort_pin];
    reg  abort_hit;
    always @(*) begin
        case (abort_cond)
            2'b00: abort_hit = !abort_now;
            2'b01: abort_hit =  abort_now;
            2'b10: abort_hit =  abort_old && !abort_now;
            2'b11: abort_hit = !abort_old &&  abort_now;
        endcase
    end
    wire timeout_hit = (wait_timeout != 0) && (wait_cnt == wait_timeout - 16'd1);
    // wait_ok wins if both happen in the same cycle
    wire wait_escape = (opcode == WAIT) && !wait_ok &&
                       ((imm5[3] && abort_hit) || (imm5[4] && timeout_hit));

    // ---------------- source value (IN and MOV) ----------------
    reg [31:0] src_val;
    always @(*) begin
        case (src)
            3'b000: src_val = {24'd0, pins_rot};   // PINS
            3'b001: src_val = x;
            3'b010: src_val = y;
            3'b011: src_val = 32'd0;               // NULL
            3'b100: src_val = crc;                 // CRC
            3'b101: src_val = {32{tx_empty}};      // STATUS (MOV only): all 1s if TX FIFO empty
            3'b110: src_val = isr;
            3'b111: src_val = osr;
            default: src_val = 32'd0;              // reserved
        endcase
    end

    // MOV op: 00 none, 01 invert, 10 bit-reverse
    reg [31:0] mov_val;
    integer k;
    always @(*) begin
        case (op)
            2'b01:   mov_val = ~src_val;
            2'b10:   for (k = 0; k < 32; k = k + 1) mov_val[k] = src_val[31 - k];
            default: mov_val = src_val;
        endcase
    end

    wire        rx_bit;                                      // decoded input bit (line unit)
    wire [31:0] in_val = (src == 3'b000 && n == 6'd1) ? {31'd0, rx_bit} : src_val;

    // ---------------- shift amounts ----------------
    // A shift by n (1..32) is a shift by imm5, or all zeros when imm5 = 0 (n = 32).
    // 32 - n always fits in 5 bits and equals -imm5. This keeps every shift to one 5-bit shifter.
    wire        all32    = (imm5 == 5'd0);
    wire [4:0]  rest     = -imm5;                            // 32 - n
    wire [31:0] mask     = 32'hFFFF_FFFF >> rest;            // the bottom n bits

    // ---------------- IN: shift n bits of src_val into the ISR ----------------
    // LSB-first: new bits enter at the top. MSB-first: new bits enter at the bottom.
    wire [31:0] isr_next = isr_shift_right ? ((all32 ? 32'd0 : isr >> imm5) | (in_val << rest))
                                           : ((all32 ? 32'd0 : isr << imm5) | (in_val & mask));

    // ---------------- OUT: shift n bits out of the OSR ----------------
    wire [31:0] out_data = osr_shift_right ? (osr & mask)     // LSB-first: bottom n bits
                                           : (osr >> rest);   // MSB-first: top n bits
    wire [31:0] osr_next = all32 ? 32'd0 : osr_shift_right ? (osr >> imm5) : (osr << imm5);

    // ---------------- line unit data path ----------------
    wire one      = (n == 6'd1);
    wire out_line = (opcode == OUT) && one && (dest == 3'b000);
    wire in_line  = (opcode == IN)  && one && (src  == 3'b000);

    wire tx_bit  = tx_due ? ~tx_last : out_data[0];             // a stuff bit is always the opposite
    wire tx_next = nrzi ? (tx_bit ? tx_lvl : ~tx_lvl) : tx_bit; // before inversion
    wire tx_pin  = tx_next ^ out_inv;

    wire rx_raw  = pins_rot[0];
    assign rx_bit = nrzi ? (rx_raw == rx_lvl) : rx_raw;

    function [2:0] next_run(input [2:0] run_now, input last, input b, input any);
        if (any) next_run = (b == last && run_now != 0) ? run_now + 3'd1 : 3'd1;
        else     next_run = b ? run_now + 3'd1 : 3'd0;
    endfunction

    // CRC, one bit per step, first bit on the wire = crc[0]
    wire crc_feed = one && ((opcode == OUT && crc_src[0] && !(out_line && tx_due)) ||
                            (opcode == IN  && crc_src[1] && !(in_line  && rx_due)));
    wire crc_fb   = crc[0] ^ ((opcode == OUT) ? out_data[0] : in_val[0]);
    reg  [31:0] crc_ones;                   // 1s up to the CRC's width
    integer m;
    always @(*) begin
        crc_ones[31] = crc_poly[31];
        for (m = 30; m >= 0; m = m - 1) crc_ones[m] = crc_poly[m] | crc_ones[m+1];
    end

    // raise the same flag in the other cores (top module uses bits 7:4)
    wire raising = executing && (opcode == IRQ) && !clr && (!stall || !irq_waiting);
    assign irq_raise = raising ? (8'd1 << imm5[2:0]) : 8'd0;

    // ---------------- can this instruction finish this cycle? ----------------
    // PUSH and PULL have their own signals, so the shift registers and FIFOs do not wait for the
    // slower WAIT logic inside go.
    wire pull_go = !(blk && tx_empty);                        // PULL: blocked on empty
    wire push_go = !(blk && rx_full);                         // PUSH: blocked on full
    reg go;
    always @(*) begin
        case (opcode)
            WAIT:    go = wait_ok || wait_escape;
            PSPL:    go = clr ? pull_go : push_go;
            IRQ:     go = (clr || !stall) ? 1'b1
                                          : (irq_waiting && !irq_flags[imm5[2:0]]); // IRQ wait
            default: go = 1'b1;
        endcase
    end

    // ---------------- next PC ----------------
    reg [4:0] next_pc;
    always @(*) begin
        next_pc = pc + 5'd1;                                  // wraps 31 -> 0
        if (opcode == JMP && take)                next_pc = imm5;
        if (wait_escape)                          next_pc = abort_addr;
        if (opcode == OUT && dest == 3'b101)      next_pc = out_data[4:0]; // OUT PC
        if (opcode == MOV && dest == 3'b101)      next_pc = mov_val[4:0];  // MOV PC
    end

    // ---------------- FIFO handshakes ----------------
    // The FIFO pops / captures on the same clock edge the OSR loads / ISR clears.
    assign tx_pop  = executing && (opcode == PSPL) &&  clr && !tx_empty;
    assign rx_push = executing && (opcode == PSPL) && !clr && !rx_full;
    assign rx_data = isr;

    // ---------------- write n bits to pins starting at base ----------------
    task write_pins(input [31:0] val, input [2:0] base, input [5:0] cnt, input to_oe);
        integer i;
        reg [2:0] p;
        begin
            for (i = 0; i < 8; i = i + 1) begin
                p = base + i;                    // wraps around the 8 pins
                if (i < cnt) begin
                    if (to_oe) pins_oe[p]  <= val[i];
                    else       pins_out[p] <= val[i];
                end
            end
        end
    endtask

    // ---------------- execute ----------------
    integer q;
    always @(posedge clk) begin
        pins_prev <= pins_in;
        irq_flags <= (irq_flags & ~irq_clr_ext) | irq_set_ext;   // host clears / sets flags

        if (!rst_n || !run) begin
            pc          <= stop_pc;
            x           <= 32'd0;
            y           <= 32'd0;
            isr         <= 32'd0;
            osr         <= 32'd0;
            isr_cnt     <= 6'd0;
            osr_cnt     <= 6'd32;                 // OSR starts empty
            isr_thresh  <= (isr_thresh_cfg == 5'd0) ? 6'd32 : {1'b0, isr_thresh_cfg};
            osr_thresh  <= (osr_thresh_cfg == 5'd0) ? 6'd32 : {1'b0, osr_thresh_cfg};
            delay_cnt   <= 16'd0;
            wait_cnt    <= 16'd0;
            crc         <= 32'd0;
            {tx_run, rx_run, tx_last, rx_last, tx_lvl, rx_lvl} <= 10'd0;
            irq_waiting <= 1'b0;
            if (!rst_n) begin
                pins_out  <= 8'd0;
                pins_oe   <= 8'd0;
                irq_flags <= 8'd0;
            end else begin                        // run = 0: pins start where the config says
                irq_flags <= 8'd0;                // no stale flags for the next program
                pins_out  <= init_out;
                pins_oe   <= init_oe;
            end

        end else if (delay_cnt != 0) begin
            delay_cnt <= delay_cnt - 16'd1;       // still in the previous instruction's delay

        end else begin
            case (opcode)
                JMP: begin
                    if (cond == 3'b010) x <= x - 32'd1;   // X-- (always decrements)
                    if (cond == 3'b100) y <= y - 32'd1;   // Y--
                end

                WAIT: begin
                    wait_cnt <= go ? 16'd0 : wait_cnt + 16'd1;
                    // waiting for an IRQ flag to be high clears it
                    if (wait_ok && src[1:0] == 2'b10 && cond[1:0] == 2'b01)
                        irq_flags[imm5[2:0]] <= 1'b0;
                end

                IN: begin
                    if (!(in_line && rx_due)) begin       // stuff bits are dropped
                        isr     <= isr_next;
                        isr_cnt <= ({1'b0, isr_cnt} + n > 7'd32) ? 6'd32 : isr_cnt + n;
                    end
                    if (in_line) begin
                        rx_lvl <= rx_raw;
                        if (rx_due && rx_bit == rx_last)
                            irq_flags[3] <= 1'b1;         // stuffing error: stay here until a different bit
                        else begin
                            rx_last <= rx_bit;
                            rx_run  <= next_run(rx_run, rx_last, rx_bit, stuff_any);
                        end
                    end
                end

                OUT: begin
                    if (!(out_line && tx_due)) begin      // a stuff bit uses no data
                        osr     <= osr_next;
                        osr_cnt <= ({1'b0, osr_cnt} + n > 7'd32) ? 6'd32 : osr_cnt + n;
                    end
                    case (dest)
                        3'b000: if (one) begin                           // PINS, one bit: line unit
                            pins_out[out_base] <= tx_pin;
                            if (diff) pins_out[out_base + 3'd1] <= ~tx_pin;
                            tx_lvl  <= tx_next;
                            tx_last <= tx_bit;
                            tx_run  <= next_run(tx_run, tx_last, tx_bit, stuff_any);
                        end else
                            write_pins(out_data ^ {32{out_inv}}, out_base, n, 1'b0); // PINS
                        3'b001: x <= out_data;                           // X
                        3'b010: y <= out_data;                           // Y
                        3'b100: write_pins(out_data ^ {32{out_inv}}, out_base, n, 1'b1); // PINDIRS
                        3'b110: begin isr <= out_data; isr_cnt <= n; end // ISR
                        default: ;  // 011 NULL, 101 PC (next_pc), 111 EXEC (not implemented)
                    endcase
                end

                PSPL: begin
                    if (push_go && !clr) begin                 // PUSH
                        isr        <= 32'd0;
                        isr_cnt    <= 6'd0;
                        isr_thresh <= n;
                    end
                    if (pull_go && clr) begin                  // PULL
                        osr        <= tx_empty ? x : tx_data;  // non-blocking + empty -> copy X
                        osr_cnt    <= 6'd0;
                        osr_thresh <= n;
                    end
                end

                MOV: begin
                    case (dest)
                        3'b000: write_pins(mov_val, out_base, {2'd0, out_count}, 1'b0); // PINS
                        3'b001: x <= mov_val;                              // X
                        3'b010: y <= mov_val;                              // Y
                        3'b110: begin isr <= mov_val; isr_cnt <= 6'd0; end // ISR
                        3'b111: begin osr <= mov_val; osr_cnt <= 6'd0; end // OSR
                        default: ;  // 011 reserved, 100 EXEC (not implemented), 101 PC (next_pc)
                    endcase
                end

                IRQ: begin
                    if (clr)
                        irq_flags[imm5[2:0]] <= 1'b0;             // clear
                    else if (!stall)
                        irq_flags[imm5[2:0]] <= 1'b1;             // set
                    else if (!irq_waiting) begin                  // set, then wait
                        irq_flags[imm5[2:0]] <= 1'b1;
                        irq_waiting          <= 1'b1;
                    end else if (go)
                        irq_waiting <= 1'b0;                      // flag was cleared
                end

                SET: begin
                    case (dest)
                        3'b000: write_pins({27'd0, imm5}, set_base, {3'd0, set_count}, 1'b0); // PINS
                        3'b001: x <= {27'd0, imm5};                              // X
                        3'b010: y <= {27'd0, imm5};                              // Y
                        3'b011: begin                                            // LINE
                            if (imm5[1]) crc <= imm5[0] ? crc_ones : 32'd0;
                            if (imm5[2]) begin
                                tx_run <= 3'd0;     rx_run <= 3'd0;
                                tx_lvl <= imm5[4];  rx_lvl <= imm5[4];
                            end
                            if (imm5[3]) begin
                                pins_out[out_base] <= ~pins_out[out_base];
                                if (diff) pins_out[out_base + 3'd1] <= ~pins_out[out_base + 3'd1];
                            end
                        end
                        3'b100: write_pins({27'd0, imm5}, set_base, {3'd0, set_count}, 1'b1); // PINDIRS
                        default: ;
                    endcase
                end
            endcase

            if (crc_feed) crc <= (crc >> 1) ^ (crc_fb ? crc_poly : 32'd0);

            // a flag set from outside is never lost to a clear in the same cycle
            for (q = 0; q < 8; q = q + 1)
                if (irq_set_ext[q]) irq_flags[q] <= 1'b1;

            // finished: move on and start this instruction's delay
            if (go) begin
                pc        <= next_pc;
                delay_cnt <= wait_escape ? 16'd0 : delay_val;  // no delay after an escape
            end

            // side-set: drive the clock pin (overrides any pin write above)
            if (side_en) begin
                if (side_pindir) pins_oe[side_pin]  <= ss;   // open-drain: 1 = pull low, 0 = let go
                else             pins_out[side_pin] <= ss;   // normal: drive the level
            end
        end
    end

endmodule
