/*
 * PEMU core: a small programmable state machine (PIO-style) for bit-banging
 * protocols. 16-bit instructions, 32-word instruction memory, 16-bit
 * registers, 4-deep TX/RX FIFOs.
 */

`default_nettype none

module pemu_fifo #(
    parameter W  = 16,
    parameter AW = 2
) (
    input  wire         clk,
    input  wire         rst,      // synchronous, active high
    input  wire         push,
    input  wire [W-1:0] din,
    input  wire         pop,
    output wire [W-1:0] dout,
    output wire         full,
    output wire         empty
);
  reg [W-1:0] mem[0:(1<<AW)-1];
  reg [AW:0] wp, rp;

  assign empty = (wp == rp);
  assign full  = (wp[AW] != rp[AW]) && (wp[AW-1:0] == rp[AW-1:0]);
  assign dout  = mem[rp[AW-1:0]];

  always @(posedge clk) begin
    if (rst) begin
      wp <= 0;
      rp <= 0;
    end else begin
      if (push && !full) begin
        mem[wp[AW-1:0]] <= din;
        wp <= wp + 1'b1;
      end
      if (pop && !empty) rp <= rp + 1'b1;
    end
  end

`ifdef FORMAL
  // ---- formal properties (SymbiYosys; see formal/fifo.sby) ----
  reg f_past_valid;
  initial f_past_valid = 1'b0;
  always @(posedge clk) f_past_valid <= 1'b1;
  always @* if (!f_past_valid) assume (rst);        // design starts in reset

  wire [AW:0] f_occ  = wp - rp;
  wire        f_push = push && !full;
  wire        f_pop  = pop && !empty;

  always @* if (f_past_valid) begin
    assert (f_occ <= (1 << AW));                    // never over capacity
    assert (empty == (f_occ == 0));
    assert (full  == (f_occ == (1 << AW)));
    assert (!(empty && full));
  end

  always @(posedge clk) if (f_past_valid && $past(f_past_valid)) begin
    if ($past(rst)) assert (empty);
    else if ($past(f_push) && !$past(f_pop)) assert (f_occ == $past(f_occ) + 1);
    else if (!$past(f_push) && $past(f_pop)) assert (f_occ == $past(f_occ) - 1);
    else assert (f_occ == $past(f_occ));            // push+pop, or ignored ops
  end

  // data integrity: one tracked word goes in and must come out unchanged, in order
  (* anyconst *) reg [AW:0]  f_idx;
  (* anyconst *) reg [W-1:0] f_val;
  reg f_in;
  initial f_in = 1'b0;
  always @(posedge clk) begin
    if (rst) f_in <= 1'b0;
    else begin
      if (f_push && wp == f_idx) f_in <= 1'b1;
      if (f_pop && rp == f_idx) f_in <= 1'b0;
    end
  end
  always @* if (f_push && wp == f_idx) assume (din == f_val);
  wire [AW:0] f_off = f_idx - rp;
  always @* if (f_past_valid && f_in) begin
    assert (f_off < f_occ);                         // tracked word is inside the occupied region
    assert (mem[f_idx[AW-1:0]] == f_val);           // and is still stored intact
  end
  always @* if (f_past_valid && f_in && !empty && rp == f_idx) assert (dout == f_val);
`endif
endmodule


module pemu_core (
    input  wire        clk,
    input  wire        rst_n,
    // configuration (from host registers)
    input  wire        enable,
    input  wire        sm_reset,    // 1-cycle pulse: reset state machine + FIFOs
    input  wire [15:0] clkdiv,      // one instruction tick every clkdiv+1 clocks
    input  wire [15:0] pincfg0,     // [3:0] out_base [8:4] out_cnt [12:9] set_base [15:13] set_cnt
    input  wire [15:0] pincfg1,     // [3:0] in_base [7:4] jmp_pin [8] osr_right [9] isr_right
    input  wire [9:0]  wrap,        // [4:0] wrap_bottom [9:5] wrap_top
    // instruction memory write port
    input  wire        imem_we,
    input  wire [4:0]  imem_waddr,
    input  wire [15:0] imem_wdata,
    // FIFO host side
    input  wire        host_tx_push,
    input  wire [15:0] host_tx_din,
    input  wire        host_rx_pop,
    output wire [15:0] host_rx_dout,
    output wire        tx_empty,
    output wire        tx_full,
    output wire        rx_empty,
    output wire        rx_full,
    // pins
    input  wire [15:0] in_vec,
    output reg  [15:0] pin_state,
    output reg  [15:0] pin_dir,
    output reg  [4:0]  pc
);

  // ---------------------------------------------------------------- config
  wire [3:0] out_base = pincfg0[3:0];
  wire [4:0] out_cnt  = pincfg0[8:4];
  wire [3:0] set_base = pincfg0[12:9];
  wire [2:0] set_cnt  = pincfg0[15:13];
  wire [3:0] in_base  = pincfg1[3:0];
  wire [3:0] jmp_pin  = pincfg1[7:4];
  wire       osr_right = pincfg1[8];
  wire       isr_right = pincfg1[9];
  wire [4:0] wrap_bot = wrap[4:0];
  wire [4:0] wrap_top = wrap[9:5];

  // ---------------------------------------------------------------- helpers
  function [15:0] rotl16(input [15:0] v, input [3:0] b);
    reg [31:0] t;
    begin
      t = {v, v} << b;
      rotl16 = t[31:16];
    end
  endfunction

  function [15:0] rotr16(input [15:0] v, input [3:0] b);
    reg [31:0] t;
    begin
      t = {v, v} >> b;
      rotr16 = t[15:0];
    end
  endfunction

  function [15:0] lowmask(input [4:0] n);
    begin
      lowmask = (n >= 5'd16) ? 16'hFFFF : ((16'h0001 << n) - 16'h0001);
    end
  endfunction

  function [15:0] bitrev(input [15:0] v);
    integer i;
    begin
      for (i = 0; i < 16; i = i + 1) bitrev[i] = v[15-i];
    end
  endfunction

  // write 'cnt' low bits of 'data' into 'cur' starting at bit 'base' (wrapping)
  function [15:0] pin_merge(input [15:0] cur, input [15:0] data, input [3:0] base,
                            input [4:0] cnt);
    reg [15:0] m, d;
    begin
      m = rotl16(lowmask(cnt), base);
      d = rotl16(data, base);
      pin_merge = (cur & ~m) | (d & m);
    end
  endfunction

  // ---------------------------------------------------------------- state
  reg [15:0] imem[0:31];
  always @(posedge clk) if (imem_we) imem[imem_waddr] <= imem_wdata;

  reg [15:0] x, y, isr, osr;
  reg [4:0]  isr_cnt, osr_cnt;     // bits shifted in/out so far, 0..16
  reg [4:0]  delay;
  reg [15:0] divcnt;

  wire [15:0] tx_dout;
  wire        tx_pop, rx_push;

  // ---------------------------------------------------------------- decode
  wire [15:0] instr = imem[pc];
  wire [2:0]  op    = instr[15:13];
  wire [4:0]  dly   = instr[12:8];
  wire [7:0]  arg   = instr[7:0];
  wire [2:0]  f_hi  = arg[7:5];
  wire [4:0]  f_lo  = arg[4:0];
  wire [4:0]  nbits = (f_lo == 5'd0) ? 5'd16 : f_lo;

  wire [4:0]  pc_inc  = (pc == wrap_top) ? wrap_bot : (pc + 5'd1);
  wire [15:0] pins_in = rotr16(in_vec, in_base);

  wire tick = enable && (divcnt == clkdiv);
  wire exec = tick && (delay == 5'd0);

  // JMP condition
  reg jmp_taken;
  always @* begin
    case (f_hi)
      3'd0: jmp_taken = 1'b1;
      3'd1: jmp_taken = (x == 16'd0);
      3'd2: jmp_taken = (x != 16'd0);
      3'd3: jmp_taken = (y == 16'd0);
      3'd4: jmp_taken = (y != 16'd0);
      3'd5: jmp_taken = (x != y);
      3'd6: jmp_taken = in_vec[jmp_pin];
      default: jmp_taken = (osr_cnt < 5'd16);
    endcase
  end

  // IN
  reg [15:0] in_src;
  always @* begin
    case (f_hi)
      3'd0: in_src = pins_in;
      3'd1: in_src = x;
      3'd2: in_src = y;
      3'd7: in_src = osr;
      default: in_src = 16'd0;
    endcase
  end
  wire [15:0] in_data = in_src & lowmask(nbits);
  wire [15:0] isr_next = isr_right ? ((isr >> nbits) | (in_data << (5'd16 - nbits)))
                                   : ((isr << nbits) | in_data);
  wire [5:0]  isr_sum = {1'b0, isr_cnt} + {1'b0, nbits};
  wire [4:0]  isr_cnt_next = (isr_sum > 6'd16) ? 5'd16 : isr_sum[4:0];

  // OUT
  wire [15:0] out_data = osr_right ? (osr & lowmask(nbits)) : (osr >> (5'd16 - nbits));
  wire [15:0] osr_next = osr_right ? (osr >> nbits) : (osr << nbits);
  wire [5:0]  osr_sum = {1'b0, osr_cnt} + {1'b0, nbits};
  wire [4:0]  osr_cnt_next = (osr_sum > 6'd16) ? 5'd16 : osr_sum[4:0];
  wire [4:0]  out_n = (nbits < out_cnt) ? nbits : out_cnt;

  // MOV
  reg [15:0] mov_src, mov_val;
  always @* begin
    case (f_lo[2:0])
      3'd0: mov_src = pins_in;
      3'd1: mov_src = x;
      3'd2: mov_src = y;
      3'd4: mov_src = {12'd0, rx_full, rx_empty, tx_full, tx_empty};
      3'd5: mov_src = isr;
      3'd6: mov_src = osr;
      default: mov_src = 16'd0;
    endcase
    case (f_lo[4:3])
      2'd1: mov_val = ~mov_src;
      2'd2: mov_val = bitrev(mov_src);
      default: mov_val = mov_src;
    endcase
  end

  // PUSH / PULL FIFO control (decided combinationally, applied by the FIFOs)
  wire is_pushpull = exec && (op == 3'd4);
  wire push_nop = arg[6] && (isr_cnt < 5'd16);   // "iffull" and not full
  wire pull_nop = arg[6] && (osr_cnt < 5'd16);   // "ifempty" and not empty
  assign rx_push = is_pushpull && !arg[7] && !push_nop;
  assign tx_pop  = is_pushpull &&  arg[7] && !pull_nop;

  pemu_fifo #(.W(16), .AW(2)) u_txf (
      .clk(clk), .rst(!rst_n || sm_reset),
      .push(host_tx_push), .din(host_tx_din),
      .pop(tx_pop), .dout(tx_dout), .full(tx_full), .empty(tx_empty));

  pemu_fifo #(.W(16), .AW(2)) u_rxf (
      .clk(clk), .rst(!rst_n || sm_reset),
      .push(rx_push), .din(isr),
      .pop(host_rx_pop), .dout(host_rx_dout), .full(rx_full), .empty(rx_empty));

  // ---------------------------------------------------------------- execute
  reg       stall;
  reg [4:0] npc;

  always @(posedge clk) begin
    if (!rst_n || sm_reset) begin
      pc        <= 5'd0;
      x         <= 16'd0;
      y         <= 16'd0;
      isr       <= 16'd0;
      osr       <= 16'd0;
      isr_cnt   <= 5'd0;
      osr_cnt   <= 5'd16;       // OSR starts empty
      delay     <= 5'd0;
      divcnt    <= 16'd0;
      pin_state <= 16'hFFFF;
      pin_dir   <= 16'd0;
    end else if (!enable) begin
      divcnt <= 16'd0;
    end else begin
      divcnt <= (divcnt == clkdiv) ? 16'd0 : (divcnt + 16'd1);

      if (tick && delay != 5'd0) delay <= delay - 5'd1;

      if (exec) begin
        stall = 1'b0;
        npc   = pc_inc;
        case (op)
          3'd0: begin  // JMP
            if (f_hi == 3'd2) x <= x - 16'd1;
            if (f_hi == 3'd4) y <= y - 16'd1;
            if (jmp_taken) npc = f_lo;
          end
          3'd1: begin  // WAIT pol(arg[7]) pin(arg[3:0])
            if (in_vec[arg[3:0]] != arg[7]) stall = 1'b1;
          end
          3'd2: begin  // IN
            isr     <= isr_next;
            isr_cnt <= isr_cnt_next;
          end
          3'd3: begin  // OUT
            osr     <= osr_next;
            osr_cnt <= osr_cnt_next;
            case (f_hi)
              3'd0: pin_state <= pin_merge(pin_state, out_data, out_base, out_n);
              3'd1: x <= out_data;
              3'd2: y <= out_data;
              3'd4: pin_dir <= pin_merge(pin_dir, out_data, out_base, out_n);
              3'd5: npc = out_data[4:0];
              3'd6: begin
                isr     <= out_data;
                isr_cnt <= nbits;
              end
              default: ;
            endcase
          end
          3'd4: begin  // PUSH / PULL
            if (!arg[7]) begin
              if (push_nop) begin
              end else if (!rx_full || !arg[5]) begin
                isr     <= 16'd0;   // pushed (or discarded if non-blocking & full)
                isr_cnt <= 5'd0;
              end else stall = 1'b1;
            end else begin
              if (pull_nop) begin
              end else if (!tx_empty) begin
                osr     <= tx_dout;
                osr_cnt <= 5'd0;
              end else if (!arg[5]) begin
                osr     <= x;       // non-blocking pull on empty copies X
                osr_cnt <= 5'd0;
              end else stall = 1'b1;
            end
          end
          3'd5: begin  // MOV dst(f_hi) op(f_lo[4:3]) src(f_lo[2:0])
            case (f_hi)
              3'd0: pin_state <= pin_merge(pin_state, mov_val, out_base, out_cnt);
              3'd1: x <= mov_val;
              3'd2: y <= mov_val;
              3'd3: pin_dir <= pin_merge(pin_dir, mov_val, out_base, out_cnt);
              3'd4: npc = mov_val[4:0];
              3'd5: begin
                isr     <= mov_val;
                isr_cnt <= 5'd0;
              end
              3'd6: begin
                osr     <= mov_val;
                osr_cnt <= 5'd0;
              end
              default: ;
            endcase
          end
          3'd6: begin  // SET dst(f_hi) data(f_lo)
            case (f_hi)
              3'd0: pin_state <= pin_merge(pin_state, {11'd0, f_lo}, set_base, {2'd0, set_cnt});
              3'd1: x <= {11'd0, f_lo};
              3'd2: y <= {11'd0, f_lo};
              3'd4: pin_dir <= pin_merge(pin_dir, {11'd0, f_lo}, set_base, {2'd0, set_cnt});
              default: ;
            endcase
          end
          default: ;  // 7: reserved (NOP)
        endcase

        if (!stall) begin
          pc    <= npc;
          delay <= dly;
        end
      end
    end
  end

endmodule
