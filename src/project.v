/*
 * Copyright (c) 2026 Aryan Pokhriyal
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

module tt_um_example (
    input  wire [7:0] ui_in,    // Dedicated inputs: byte to send
    output wire [7:0] uo_out,   // Dedicated outputs: [0]=TX, [1]=busy
    input  wire [7:0] uio_in,   // IOs: Input path: [0]=send strobe
    output wire [7:0] uio_out,  // IOs: Output path
    output wire [7:0] uio_oe,   // IOs: Enable path (active high: 0=input, 1=output)
    input  wire       ena,      // always 1 when the design is powered, so you can ignore it
    input  wire       clk,      // clock
    input  wire       rst_n     // reset_n - low to reset
);

  // Clocks per UART bit. Small value so simulation is fast;
  // e.g. 60 MHz / 115200 baud would be about 521.
  localparam CLKS_PER_BIT = 8;

  wire send = uio_in[0];

  reg        busy;
  reg [15:0] cnt;
  reg [3:0]  bit_idx;
  reg [9:0]  shreg;  // {stop, data[7:0], start}, shifted out LSB first

  wire tx = busy ? shreg[0] : 1'b1;

  always @(posedge clk) begin
    if (!rst_n) begin
      busy    <= 1'b0;
      cnt     <= 16'd0;
      bit_idx <= 4'd0;
      shreg   <= 10'h3FF;
    end else if (!busy) begin
      if (send) begin
        shreg   <= {1'b1, ui_in, 1'b0};
        busy    <= 1'b1;
        cnt     <= 16'd0;
        bit_idx <= 4'd0;
      end
    end else begin
      if (cnt == CLKS_PER_BIT - 1) begin
        cnt     <= 16'd0;
        shreg   <= {1'b1, shreg[9:1]};
        bit_idx <= bit_idx + 4'd1;
        if (bit_idx == 4'd9) busy <= 1'b0;
      end else begin
        cnt <= cnt + 16'd1;
      end
    end
  end

  assign uo_out  = {6'b0, busy, tx};
  assign uio_out = 8'b0;
  assign uio_oe  = 8'b0;

  // List all unused inputs to prevent warnings
  wire _unused = &{ena, uio_in[7:1], 1'b0};

endmodule
