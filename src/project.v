/*
 *
 * Top level: SPI-slave host interface + PEMU programmable core.
 *
 * Pins
 *   ui_in[0]  host SCK     (SPI mode 0, keep SCK <= clk/8)
 *   ui_in[1]  host CS_N
 *   ui_in[2]  host MOSI
 *   uo_out[7] host MISO
 *   Protocol pins ("pin space" used by programs):
 *     inputs  : index 0..7  = ui_in[0..7],  index 8..15 = uio_in[0..7]
 *     outputs : index 0..6  = uo_out[0..6] (always driven),
 *               index 8..15 = uio[0..7] (driven when pin_dir bit set)
 *
 * Host frame (24 bits, MSB first):  [23] 1=write 0=read, [22:16] address, [15:0] data
 *   0x00 CTRL    [0] enable  [1] reset state machine/FIFOs (self-clearing)
 *   0x01 CLKDIV  one instruction every CLKDIV+1 clocks
 *   0x02 PINCFG0 [3:0] out_base [8:4] out_cnt [12:9] set_base [15:13] set_cnt
 *   0x03 PINCFG1 [3:0] in_base [7:4] jmp_pin [8] osr_right [9] isr_right
 *   0x04 WRAP    [4:0] wrap_bottom [9:5] wrap_top
 *   0x05 TXFIFO  write: push word          (state machine reads with PULL)
 *   0x06 RXFIFO  read : pop word           (state machine writes with PUSH)
 *   0x07 STATUS  read : [0] tx_empty [1] tx_full [2] rx_empty [3] rx_full [8:4] pc
 *                       [9] cap_empty [10] cap_full [11] cap_overflow
 *   0x08 PINS    read : current pin_state
 *   0x09 PINDIR  read : current pin_dir
 *   0x0A CAPCFG  [3:0] first pin of the 8 watched pins [7:4] prescale (tick = 2^n clocks)
 *                [8] capture enable [9] clear FIFO + overflow (write 1, self-clearing)
 *   0x0B CAPFIFO read : pop one capture record {delta[7:0], pins[7:0]}
 *   0x20..0x3F   instruction memory (write only)
 */

`default_nettype none

module tt_um_aryan1pokhriyal_pemu (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);

  // ------------------------------------------------ input synchronizer (2 flops per pin)
  reg [15:0] in_s1, in_s2;
  always @(posedge clk) begin
    in_s1 <= {uio_in, ui_in};
    in_s2 <= in_s1;
  end
  wire [15:0] in_vec = in_s2;

  // ------------------------------------------------ host SPI slave
  reg [2:0] sck_sr;
  reg [1:0] csn_sr, mosi_sr;
  always @(posedge clk) begin
    sck_sr  <= {sck_sr[1:0], ui_in[0]};
    csn_sr  <= {csn_sr[0], ui_in[1]};
    mosi_sr <= {mosi_sr[0], ui_in[2]};
  end
  wire sck_rise = (sck_sr[2:1] == 2'b01);
  wire sck_fall = (sck_sr[2:1] == 2'b10);
  wire csn  = csn_sr[1];
  wire mosi = mosi_sr[1];

  reg [22:0] shin;
  reg [4:0]  bitcnt;
  reg [15:0] shout;
  reg        is_wr;
  reg [6:0]  haddr;
  reg        wr_en;
  reg [6:0]  wr_addr;
  reg [15:0] wr_data;
  reg        host_rx_pop;
  reg        cap_pop;

  // read mux (address = last command byte being received)
  wire [6:0] cmd_addr = {shin[5:0], mosi};
  wire [15:0] rx_dout;
  wire tx_empty, tx_full, rx_empty, rx_full;
  wire [15:0] pin_state, pin_dir;
  wire [4:0]  pc;
  reg         enable;
  reg  [15:0] clkdiv, pincfg0, pincfg1;
  reg  [9:0]  wrapr;
  reg  [8:0]  capcfg;
  reg         cap_clr;
  wire [15:0] cap_dout;
  wire        cap_empty, cap_full, cap_overflow;

  reg [15:0] rd_data;
  always @* begin
    case (cmd_addr)
      7'h00:   rd_data = {15'd0, enable};
      7'h01:   rd_data = clkdiv;
      7'h02:   rd_data = pincfg0;
      7'h03:   rd_data = pincfg1;
      7'h04:   rd_data = {6'd0, wrapr};
      7'h06:   rd_data = rx_dout;
      7'h07:   rd_data = {4'd0, cap_overflow, cap_full, cap_empty, pc,
                          rx_full, rx_empty, tx_full, tx_empty};
      7'h08:   rd_data = pin_state;
      7'h09:   rd_data = pin_dir;
      7'h0A:   rd_data = {7'd0, capcfg};
      7'h0B:   rd_data = cap_dout;
      default: rd_data = 16'd0;
    endcase
  end

  always @(posedge clk) begin
    wr_en       <= 1'b0;
    host_rx_pop <= 1'b0;
    cap_pop     <= 1'b0;
    if (!rst_n) begin
      bitcnt <= 5'd0;
      shout  <= 16'd0;
      is_wr  <= 1'b0;
    end else if (csn) begin
      bitcnt <= 5'd0;
    end else begin
      if (sck_rise) begin
        shin   <= {shin[21:0], mosi};
        bitcnt <= bitcnt + 5'd1;
        if (bitcnt == 5'd7) begin
          is_wr <= shin[6];
          haddr <= cmd_addr;
          if (shin[6]) shout <= 16'd0;
          else begin
            shout <= rd_data;
            if (cmd_addr == 7'h06) host_rx_pop <= 1'b1;
            if (cmd_addr == 7'h0B) cap_pop     <= 1'b1;
          end
        end
        if (bitcnt == 5'd23) begin
          wr_en   <= is_wr;
          wr_addr <= haddr;
          wr_data <= {shin[14:0], mosi};
        end
      end
      if (sck_fall && bitcnt >= 5'd9) shout <= {shout[14:0], 1'b0};
    end
  end

  wire miso = csn ? 1'b0 : shout[15];

  // ------------------------------------------------ host registers
  reg sm_reset, tx_push;
  reg [15:0] tx_din;

  always @(posedge clk) begin
    sm_reset <= 1'b0;
    tx_push  <= 1'b0;
    cap_clr  <= 1'b0;
    if (!rst_n) begin
      capcfg  <= 9'd0;
      enable  <= 1'b0;
      clkdiv  <= 16'd0;
      pincfg0 <= 16'd0;
      pincfg1 <= 16'd0;
      wrapr   <= {5'd31, 5'd0};
    end else if (wr_en) begin
      case (wr_addr)
        7'h00: begin
          enable   <= wr_data[0];
          sm_reset <= wr_data[1];
        end
        7'h01:   clkdiv  <= wr_data;
        7'h02:   pincfg0 <= wr_data;
        7'h03:   pincfg1 <= wr_data;
        7'h04:   wrapr   <= wr_data[9:0];
        7'h05: begin
          tx_push <= 1'b1;
          tx_din  <= wr_data;
        end
        7'h0A: begin
          capcfg  <= wr_data[8:0];
          cap_clr <= wr_data[9];
        end
        default: ;
      endcase
    end
  end

  // ------------------------------------------------ core
  pemu_core u_core (
      .clk(clk), .rst_n(rst_n),
      .enable(enable), .sm_reset(sm_reset), .clkdiv(clkdiv),
      .pincfg0(pincfg0), .pincfg1(pincfg1), .wrap(wrapr),
      .imem_we(wr_en && (wr_addr[6:5] == 2'b01)),
      .imem_waddr(wr_addr[4:0]), .imem_wdata(wr_data),
      .host_tx_push(tx_push), .host_tx_din(tx_din),
      .host_rx_pop(host_rx_pop), .host_rx_dout(rx_dout),
      .tx_empty(tx_empty), .tx_full(tx_full), .rx_empty(rx_empty), .rx_full(rx_full),
      .in_vec(in_vec),
      .pin_state(pin_state), .pin_dir(pin_dir), .pc(pc));

  pemu_capture u_cap (
      .clk(clk), .rst_n(rst_n),
      .en(capcfg[8]), .clr(cap_clr), .base(capcfg[3:0]), .presc(capcfg[7:4]),
      .in_vec(in_vec), .pop(cap_pop), .dout(cap_dout),
      .empty(cap_empty), .full(cap_full), .overflow(cap_overflow));

  assign uo_out  = {miso, pin_state[6:0]};
  assign uio_out = pin_state[15:8];
  assign uio_oe  = pin_dir[15:8];

  wire _unused = &{ena, pin_state[7], pin_dir[7:0], 1'b0};

endmodule
