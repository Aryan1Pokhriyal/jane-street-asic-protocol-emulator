/*
 * Edge-timestamp capture unit ("mini logic analyzer").
 * Watches 8 consecutive input pins (starting at 'base') and, whenever any of
 * them changes, pushes a 16-bit record {delta[7:0], pins[7:0]} into an 8-deep FIFO.
 *   delta = capture ticks since the previous record (1 tick = 2^presc clocks),
 *           saturating at 255: if no edge arrives for 255 ticks a record with
 *           delta=255 and unchanged pins is emitted, so absolute time can always be
 *           rebuilt by summing deltas.
 *   Records are dropped (and 'overflow' latches) if the FIFO is full.
 */

`default_nettype none

module pemu_capture (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        en,
    input  wire        clr,       // 1-cycle pulse: flush FIFO and overflow flag
    input  wire [3:0]  base,
    input  wire [3:0]  presc,
    input  wire [15:0] in_vec,
    input  wire        pop,
    output wire [15:0] dout,
    output wire        empty,
    output wire        full,
    output reg         overflow
);
  wire [31:0] dbl = {in_vec, in_vec};
  wire [15:0] rot = dbl >> base;
  wire [7:0]  cur = rot[7:0];

  reg [7:0]  prev;
  reg        armed;       // first enabled cycle only loads 'prev' (no spurious edge)
  reg [7:0]  delta;       // ticks since last record, 0..254
  reg [14:0] psc;         // free-running prescaler

  wire [14:0] mask   = (15'd1 << presc) - 15'd1;
  wire        tickc  = ((psc & mask) == mask);
  wire        edge_ev = armed && (cur != prev);
  wire        sat_ev  = !edge_ev && tickc && (delta == 8'd254);
  wire [8:0]  dsum    = {1'b0, delta} + {8'd0, tickc};
  wire        push    = en && (edge_ev || sat_ev);

  pemu_fifo #(.W(16), .AW(3)) u_fifo (
      .clk(clk), .rst(!rst_n || clr),
      .push(push), .din({dsum[7:0], cur}),
      .pop(pop), .dout(dout), .full(full), .empty(empty));

  always @(posedge clk) begin
    if (!rst_n || clr || !en) begin
      prev  <= cur;
      armed <= 1'b0;
      delta <= 8'd0;
      psc   <= 15'd0;
    end else begin
      armed <= 1'b1;
      psc <= psc + 15'd1;
      if (!armed) begin
        prev <= cur;                 // first enabled cycle: re-sample with the final pin selection
      end else if (edge_ev) begin
        prev  <= cur;
        delta <= 8'd0;
      end else if (tickc) begin
        delta <= sat_ev ? 8'd0 : (delta + 8'd1);
      end
    end
    if (!rst_n || clr) overflow <= 1'b0;
    else if (push && full) overflow <= 1'b1;
  end
endmodule
