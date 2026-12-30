`default_nettype none
// ============================================================================
// host_spi: SPI slave (mode 0, MSB first) through which a microcontroller loads
// and controls the chip. SCK must be at most clk / 8.
//
// Frame:  CS low, command byte, address byte, data..., CS high
// Command byte: [7:4] operation  [3] 1 = data phase uses 4 wires  [1:0] core
// The data phase can repeat; the address moves on by one after each word.
//
//  op  name      data                     op  name      data
//  1   WR_PROG   16-bit instructions      7   RUN       8 bits, one run bit per core
//  2   WR_CFG    16-bit config words      8   FLUSH     8 bits (ignored), empties both FIFOs
//  3   RD_PROG   16 bits (core stopped)   9   IRQ_SET   8 bits, 1 = set flag
//  4   RD_CFG    16 bits                  A   IRQ_CLR   8 bits, 1 = clear flag
//  5   TX_PUSH   32-bit words             B   STATUS    16 bits, see below
//  6   RX_POP    32-bit words             F   ID        16 bits, 0x5045
//
// STATUS: [15:8] IRQ flags  [7] running  [6:4] RX words waiting  [2:0] TX words waiting
// ============================================================================
module host_spi (
    input  wire         clk, rst_n,
    input  wire         sck_pin, cs_n_pin,
    input  wire [3:0]   d_pin,           // d[0] = MOSI
    output wire [3:0]   q_pin,           // q[0] = MISO
    // to the cores
    output reg  [3:0]   run,
    output wire [1:0]   sel,             // core being addressed
    output reg  [4:0]   addr,
    output wire [4:0]   addr_next,       // what addr becomes at the next clock
    output reg  [31:0]  wdata,
    output wire         prog_we, cfg_we, tx_push, rx_pop, flush, irq_set, irq_clr,
    // from the addressed core
    input  wire [15:0]  prog_rdata, cfg_rdata,
    input  wire [31:0]  rx_rdata,
    input  wire [2:0]   rx_count, tx_count,
    input  wire [7:0]   irq_flags
);
    localparam WR_PROG = 4'h1, WR_CFG = 4'h2, RD_PROG = 4'h3, RD_CFG = 4'h4, TX_PUSH = 4'h5,
               RX_POP  = 4'h6, RUN    = 4'h7, FLUSH   = 4'h8, IRQ_SET = 4'h9, IRQ_CLR = 4'hA,
               STATUS  = 4'hB, ID     = 4'hF;

    // ---------------- synchronize the pins into clk ----------------
    reg [1:0] sck_s, cs_s;
    reg [3:0] d_s0, d_s1;
    reg       sck_old;
    always @(posedge clk) begin
        sck_s <= {sck_s[0], sck_pin};
        cs_s  <= {cs_s[0], cs_n_pin};
        d_s0  <= d_pin;  d_s1 <= d_s0;
        sck_old <= sck_s[1];
    end
    wire selected = !cs_s[1];
    wire rise     = selected && sck_s[1] && !sck_old;

    // ---------------- receive ----------------
    reg [1:0] phase;                     // 0 command, 1 address, 2 data
    reg [7:0] cmd;
    reg [5:0] cnt;                       // bits received in this byte / word
    reg       fire;                      // a full data word is in wdata
    reg       load;                      // put the next read word in the output register
    wire [3:0] op   = cmd[7:4];
    wire       quad = cmd[3] && (phase == 2'd2);
    assign     sel  = cmd[1:0];

    reg [5:0] size;
    always @(*) begin
        if (phase != 2'd2) size = 6'd8;
        else case (op)
            TX_PUSH, RX_POP:                              size = 6'd32;
            WR_PROG, WR_CFG, RD_PROG, RD_CFG, STATUS, ID: size = 6'd16;
            default:                                      size = 6'd8;
        endcase
    end
    wire [31:0] shifted = quad ? {wdata[27:0], d_s1} : {wdata[30:0], d_s1[0]};
    wire [5:0]  cnt_new = cnt + (quad ? 6'd4 : 6'd1);
    wire        last    = rise && (cnt_new == size);

    assign addr_next = !rst_n                               ? 5'd0 :
                       fire                                 ? addr + 5'd1 :
                       (selected && last && phase == 2'd1)  ? shifted[4:0] : addr;
    always @(posedge clk) addr <= addr_next;

    always @(posedge clk) begin
        fire <= 1'b0;
        load <= 1'b0;
        if (!rst_n) begin
            phase <= 2'd0; cnt <= 6'd0; cmd <= 8'd0; wdata <= 32'd0; run <= 4'd0;
        end else begin
            if (!selected) begin
                phase <= 2'd0;
                cnt   <= 6'd0;
            end else if (rise) begin
                wdata <= shifted;
                cnt   <= last ? 6'd0 : cnt_new;
                if (last) case (phase)
                    2'd0:    begin cmd  <= shifted[7:0]; phase <= 2'd1; end
                    2'd1:    begin phase <= 2'd2; load <= 1'b1; end
                    default: fire <= 1'b1;
                endcase
            end
            if (fire) begin              // the word is used in this cycle
                load <= 1'b1;
                if (op == RUN) run <= wdata[3:0];
            end
        end
    end

    // ---------------- actions, one cycle each ----------------
    reg rx_valid;                        // the word being read really came from the FIFO
    assign prog_we = fire && (op == WR_PROG);
    assign cfg_we  = fire && (op == WR_CFG);
    assign tx_push = fire && (op == TX_PUSH);
    assign rx_pop  = fire && (op == RX_POP) && rx_valid;   // only once fully read
    assign flush   = fire && (op == FLUSH);
    assign irq_set = fire && (op == IRQ_SET);
    assign irq_clr = fire && (op == IRQ_CLR);

    // ---------------- send ----------------
    reg [31:0] out;
    always @(posedge clk) begin
        if (load) begin
            rx_valid <= (rx_count != 3'd0);
            case (op)
                RD_PROG: out <= {prog_rdata, 16'd0};
                RD_CFG:  out <= {cfg_rdata, 16'd0};
                RX_POP:  out <= (rx_count != 3'd0) ? rx_rdata : 32'd0;
                STATUS:  out <= {irq_flags, run[sel], rx_count, 1'b0, tx_count, 16'd0};
                ID:      out <= {16'h5045, 16'd0};
                default: out <= 32'd0;
            endcase
        end else if (rise && phase == 2'd2)     // the host sampled this bit; show the next one
            out <= quad ? {out[27:0], 4'd0} : {out[30:0], 1'b0};
    end
    assign q_pin = quad ? out[31:28] : {3'd0, out[31]};
endmodule
