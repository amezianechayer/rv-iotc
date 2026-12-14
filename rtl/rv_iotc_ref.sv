// RV-IOTC v0.3 reference RTL: contract table, admission engine, rate policing, arbitration,
// throughput monitor, clock gate, release with drain.
//
// Scope (see spec section 10): one guarantee kind, min_throughput, on a component that accepts
// at most one request per cycle (the profile of model B). Windows are powers of two (W = 2^L),
// aligned on a free-running counter, so the per-window analysis of section 5.4 is exact and has a
// closed form: no hyperperiod enumeration. Every other guarantee kind is refused
// (KIND_NOT_SUPPORTED). Not synthesized, not timed: a functional reference.
//
// Register interface: 32-bit, APB-like (psel, penable, pwrite, paddr, pwdata, prdata), no wait state.
module rv_iotc_ref #(
  parameter int K    = 4,            // contract slots
  parameter int NB   = 8,            // bits of n
  parameter int LMAX = 15            // largest window exponent
) (
  input  logic          clk,
  input  logic          rst_n,
  // register interface
  input  logic          psel,
  input  logic          penable,
  input  logic          pwrite,
  input  logic [11:0]   paddr,
  input  logic [31:0]   pwdata,
  output logic [31:0]   prdata,
  // reference clock state, from the clock controller: 1 while the frequency is in [f_min, f_max]
  input  logic          clk_in_range,
  // request path: one request port per contract slot, one acceptance per cycle in total
  // the component can accept a request this cycle (downstream ready, pipeline not stalled);
  // the throughput guarantee holds under the condition ACCEPT_EVERY_CYCLE (accept_en always 1)
  input  logic          accept_en,
  input  logic [K-1:0]  req_valid,
  output logic [K-1:0]  req_accept,
  output logic          idle_cycle,  // no contracted request accepted this cycle (best-effort slot)
  input  logic [K-1:0]  done,        // completion of an accepted request of the slot
  output logic          irq
);
  localparam logic [7:0] VERSION = 8'h03;
  localparam int SW = $clog2(K) > 0 ? $clog2(K) : 1;
  localparam int GW = NB + LMAX + 3;             // width of the supply-gap sums
  // states
  localparam logic [2:0] S_FREE = 3'd0, S_RESERVED = 3'd1, S_ACTIVE = 3'd2, S_VIOLATED = 3'd3,
                         S_SUSPENDED = 3'd4, S_RELEASING = 3'd5;
  // operations
  localparam logic [3:0] OP_REQUEST = 4'd1, OP_ACTIVATE = 4'd2, OP_RELEASE = 4'd3, OP_RESUME = 4'd4;
  // error codes
  localparam logic [7:0] E_OK = 8'd0, E_BAD_OPERAND = 8'd1, E_IMPOSSIBLE_RATE = 8'd2, E_CLOCK = 8'd3,
                         E_NO_CLASS = 8'd4, E_CAPACITY = 8'd5, E_THROUGHPUT_WINDOW = 8'd6,
                         E_THROUGHPUT = 8'd7, E_PRESERVE = 8'd8, E_BAD_STATE = 8'd9,
                         E_KIND_NOT_SUPPORTED = 8'd10, E_BAD_OP = 8'd11, E_BOUND = 8'd12;
  localparam logic [7:0] KIND_MT = 8'h10;         // bit 4: min_throughput (order of section 4.2)
  // violation causes
  localparam logic [3:0] C_BOUND = 4'd1, C_ACCEPT_EVERY_CYCLE = 4'd2;

  // ---------------- contract table ----------------
  logic [2:0]      st    [K];
  logic [3:0]      prio  [K];
  logic [NB-1:0]   rn    [K];   // declared rate: n per window
  logic [3:0]      rl    [K];   // declared rate: window 2^rl
  logic [NB-1:0]   gn    [K];   // granted min_throughput n (0: none), window 2^rl
  logic [15:0]     seq   [K];   // admission order (ties between equal priorities)
  logic [31:0]     ids   [K];   // SDID[7:0], RCID[19:8], MCID[31:20], stored as written
  logic [NB-1:0]   tok   [K];   // tokens left in the current window
  logic [NB-1:0]   acnt  [K];   // acceptances in the current window
  logic            sat   [K];   // the window is saturated so far (section 4.2)
  logic            full  [K];   // the slot was ACTIVE since the start of the window
  logic            cbrk  [K];   // ACCEPT_EVERY_CYCLE broken during the current window of the slot
  logic [NB-1:0]   omin  [K];   // smallest count over the saturated full windows (observed)
  logic            oseen [K];
  logic [3:0]      cause [K];
  logic [K-1:0]    unexpected_done; // sticky diagnostic, write one to clear at 0x028
  logic [15:0]     infl  [K];   // accepted requests not yet completed
  logic [15:0]     seq_ctr; // diagnostic serial, wraps modulo 65536
  logic [SW-1:0]   rank_q [K]; // permutation, least rank is oldest
  logic [31:0]     cmd_arg0, cmd_arg1, cmd_arg2;
  logic [15:0]     tcnt;        // free-running reference counter (2^16 is a multiple of every window)

  logic [31:0] arg0, arg1, arg2;
  logic [31:0] result;          // [7:0] error, [8+SW-1:8] slot, [31] done
  logic        busy;
  logic        cmd_dropped;
  logic [K-1:0] irq_viol, irq_susp, irq_en_viol, irq_en_susp;

  // synchronized clock state
  logic ck_s1, ck_ok;
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) begin ck_s1 <= 1'b1; ck_ok <= 1'b1; end
    else begin ck_s1 <= clk_in_range; ck_ok <= ck_s1; end

  function automatic logic holds(input logic [2:0] s);
    // MUT:HOLDS
    return s == S_RESERVED || s == S_ACTIVE || s == S_VIOLATED || s == S_SUSPENDED || s == S_RELEASING;
  endfunction

  // service a contract with window 2^lj can take in one window 2^lt of another contract
  // (both aligned): nested windows, so the overlap is either whole windows of j or one part of one
  function automatic logic [GW-1:0] term(input logic [NB-1:0] nj, input logic [3:0] lj, input logic [3:0] lt);
    logic [GW-1:0] w;
    w = GW'(1) << lt;
    if (lj <= lt) return GW'(nj) << (lt - lj);
    // MUT:TERM
    return (GW'(nj) < w) ? GW'(nj) : w;
  endfunction

  // x is served before y (higher priority, or equal priority admitted earlier)
  function automatic logic served_first(input logic [3:0] px, input logic [15:0] sx, input logic [3:0] py, input logic [15:0] sy);
    // MUT:BEFORE
    return (px > py) || (px == py && sx < sy);
  endfunction

  // command latch
  logic [3:0]      c_op;
  logic [SW-1:0]   c_slot;
  logic [SW:0]     p_idx;          // preservation loop index
  logic            p_fail;
  logic [SW-1:0]   p_vict;
  logic [15:0]     p_vseq;
  logic [SW-1:0]   c_free;
  typedef enum logic [1:0] {E_IDLE, E_CHECK, E_PRES, E_COMMIT} est_t;
  est_t est;

  wire [NB-1:0] a_n   = cmd_arg1[NB-1:0];
  wire [3:0]    a_l   = cmd_arg1[11:8];
  wire [3:0]    a_p   = cmd_arg1[15:12];
  wire [NB-1:0] a_wn  = cmd_arg1[16+NB-1:16];
  wire [3:0]    a_wl  = cmd_arg1[27:24];
  wire [7:0]    a_k   = cmd_arg2[7:0];       // kinds requested (bit per kind, order of section 4.2)
  wire          a_mt  = a_k[4];

  // ---------------- combinational admission checks ----------------
  // capacity: sum of n_j / 2^l_j over held contracts and the candidate, exact in fixed point
  logic [GW+LMAX:0] usum;
  logic             cap_ok;
  logic [GW-1:0]    gap_c;          // supply taken from the candidate's windows by the held ones
  logic             tp_ok;
  logic             have_free;
  always_comb begin
    usum = (GW+LMAX+1)'(a_n) << (LMAX - int'(a_l));
    have_free = 1'b0; c_free = '0;
    gap_c = '0;
    for (int j = K - 1; j >= 0; j--) begin
      if (st[j] == S_FREE) begin have_free = 1'b1; c_free = SW'(j); end
    end
    for (int j = 0; j < K; j++) begin
      if (holds(st[j])) begin
        usum = usum + ((GW+LMAX+1)'(rn[j]) << (LMAX - int'(rl[j])));
        // every held contract was admitted earlier: it is served before the candidate unless
        // its priority is lower
        if (prio[j] >= a_p) gap_c = gap_c + term(rn[j], rl[j], a_l);
      end
    end
    // MUT:CAP
    cap_ok = usum <= ((GW+LMAX+1)'(1) << LMAX);
    // granted n = want n; it must not exceed the declared rate, and the windows must leave it:
  // want_n <= min(n, 2^l - min(2^l, gap))
    // MUT:TP
    tp_ok = !a_mt || (a_wn <= a_n &&
             (GW'(a_wn) + ((gap_c < (GW'(1) << a_l)) ? gap_c : (GW'(1) << a_l))) <= (GW'(1) << a_l));
  end

  // preservation of the victim p_idx: gap of its windows with the candidate added
  logic [GW-1:0] gap_v;
  logic          v_fail;
  logic [SW-1:0] pv;
  always_comb begin
    pv = p_idx[SW-1:0];
    gap_v = '0;
    for (int j = 0; j < K; j++)
      if (j != int'(pv) && holds(st[j]) && served_first(prio[j], 16'(rank_q[j]), prio[pv], 16'(rank_q[pv])))
        gap_v = gap_v + term(rn[j], rl[j], rl[pv]);
    if (a_p > prio[pv]) gap_v = gap_v + term(a_n, a_l, rl[pv]);
    // MUT:PRES
    v_fail = holds(st[pv]) && gn[pv] != '0 &&
             ((GW'(gn[pv]) + ((gap_v < (GW'(1) << rl[pv])) ? gap_v : (GW'(1) << rl[pv]))) > (GW'(1) << rl[pv]));
  end

  // RESUME re-check: the granted throughput still fits the windows of the slot
  logic [GW-1:0] gap_r;
  logic          r_ok;
  always_comb begin
    gap_r = '0;
    for (int j = 0; j < K; j++)
      if (j != int'(c_slot) && holds(st[j]) && served_first(prio[j], 16'(rank_q[j]), prio[c_slot], 16'(rank_q[c_slot])))
        gap_r = gap_r + term(rn[j], rl[j], rl[c_slot]);
    r_ok = (GW'(gn[c_slot]) + ((gap_r < (GW'(1) << rl[c_slot])) ? gap_r : (GW'(1) << rl[c_slot]))) <= (GW'(1) << rl[c_slot]);
  end

  // ---------------- arbitration with policing ----------------
  logic [K-1:0] elig;
  logic [SW-1:0] win;
  logic          win_v;
  always_comb begin
    for (int j = 0; j < K; j++)
      // MUT:POLICE
      elig[j] = req_valid[j] && (st[j] == S_ACTIVE || st[j] == S_VIOLATED) && tok[j] != '0 && (infl[j] != 16'hffff || done[j]);
    win_v = 1'b0; win = '0;
    for (int j = 0; j < K; j++)
      if (accept_en && elig[j] && (!win_v || served_first(prio[j], 16'(rank_q[j]), prio[win], 16'(rank_q[win])))) begin win_v = 1'b1; win = SW'(j); end
    req_accept = '0;
    if (win_v) req_accept[win] = 1'b1;
    idle_cycle = !win_v;
  end

  // window boundaries: the window of slot j starts when the low rl[j] bits of tcnt are 0
  function automatic logic wstart(input logic [15:0] t, input logic [3:0] l);
    return (t & ((16'd1 << l) - 16'd1)) == 16'd0;
  endfunction
  wire [15:0] tnext = tcnt + 16'd1;

  // ---------------- register write strobes ----------------
  wire wr = psel && penable && pwrite;
  wire cmd_wr = wr && paddr == 12'h010;

  // ---------------- sequential ----------------
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      for (int j = 0; j < K; j++) begin
        rank_q[j] <= SW'(j); st[j] <= S_FREE; prio[j] <= '0; rn[j] <= '0; rl[j] <= '0; gn[j] <= '0; seq[j] <= '0; ids[j] <= '0;
        tok[j] <= '0; acnt[j] <= '0; sat[j] <= 1'b0; full[j] <= 1'b0; omin[j] <= '0; oseen[j] <= 1'b0;
        cause[j] <= '0; infl[j] <= '0; cbrk[j] <= 1'b0;
      end
      cmd_arg0 <= '0; cmd_arg1 <= '0; cmd_arg2 <= '0;
      seq_ctr <= '0; tcnt <= '0; arg0 <= '0; arg1 <= '0; arg2 <= '0; result <= '0; busy <= 1'b0;
      unexpected_done <= '0; cmd_dropped <= 1'b0; irq_viol <= '0; irq_susp <= '0; irq_en_viol <= '0; irq_en_susp <= '0;
      est <= E_IDLE; c_op <= '0; c_slot <= '0; p_idx <= '0; p_fail <= 1'b0; p_vict <= '0; p_vseq <= '0;
    end else begin
      tcnt <= tnext;
      // ---- register writes (other than CMD) ----
      if (wr) begin
        case (paddr)
          12'h008: arg0 <= pwdata;
          12'h00C: arg1 <= pwdata;
          12'h020: arg2 <= pwdata;
          12'h028: unexpected_done <= unexpected_done & ~pwdata[K-1:0];
          12'h018: begin irq_viol <= irq_viol & ~pwdata[K-1:0]; irq_susp <= irq_susp & ~pwdata[16+K-1:16]; end
          12'h01C: begin irq_en_viol <= pwdata[K-1:0]; irq_en_susp <= pwdata[16+K-1:16]; end
          12'h004: if (pwdata[8]) cmd_dropped <= 1'b0;
          default: ;
        endcase
      end
      // ---- per-slot datapath: tokens, counts, monitor, in-flight ----
      for (int j = 0; j < K; j++) begin
        logic acc;
        logic [NB-1:0] cnt;
        acc = req_accept[j];
        cnt = acnt[j] + (acc ? NB'(1) : NB'(0));
        infl[j] <= infl[j] + (acc ? 16'd1 : 16'd0) - ((done[j] && infl[j] != 0) ? 16'd1 : 16'd0);
        if (done[j] && infl[j] == 0) unexpected_done[j] <= 1'b1;
        if (wstart(tnext, rl[j])) begin
          // end of the current window: check, then start the next one
          if (st[j] == S_ACTIVE && full[j] && (sat[j] && (req_valid[j] || cnt >= gn[j]))) begin
            if (!oseen[j] || cnt < omin[j]) omin[j] <= cnt;
            oseen[j] <= 1'b1;
            // MUT:MON
            if (cnt < gn[j]) begin
              st[j] <= S_VIOLATED; irq_viol[j] <= 1'b1;
              cause[j] <= (cbrk[j] || !accept_en) ? C_ACCEPT_EVERY_CYCLE : C_BOUND;
            end
          end
          tok[j] <= rn[j]; acnt[j] <= '0; sat[j] <= 1'b1; full[j] <= (st[j] == S_ACTIVE); cbrk[j] <= 1'b0;
        end else begin
          tok[j] <= tok[j] - (acc ? NB'(1) : NB'(0));
          acnt[j] <= cnt;
          // saturated: a request is presented at every cycle until the granted count is reached
          if (!req_valid[j] && cnt < gn[j]) sat[j] <= 1'b0;
          if (!accept_en) cbrk[j] <= 1'b1;
          if (st[j] != S_ACTIVE) full[j] <= 1'b0;
        end
        // drain: RELEASING becomes FREE once nothing of the slot is in flight
        // MUT:DRAIN
        if (st[j] == S_RELEASING && infl[j] == 16'd0 && !acc) st[j] <= S_FREE;
        // clock out of range: every ACTIVE contract is suspended (level-sensitive)
        // MUT:SUSP
        if (!ck_ok && st[j] == S_ACTIVE) begin st[j] <= S_SUSPENDED; irq_susp[j] <= 1'b1; full[j] <= 1'b0; end
      end
      // ---- command engine ----
      if (cmd_wr) begin
        if (busy) cmd_dropped <= 1'b1;
        else begin
          cmd_arg0 <= arg0; cmd_arg1 <= arg1; cmd_arg2 <= arg2;
          busy <= 1'b1; result <= '0; c_op <= pwdata[3:0]; c_slot <= pwdata[8+SW-1:8]; est <= E_CHECK;
        end
      end
      case (est)
        E_IDLE: ;
        E_CHECK: begin
          case (c_op)
            OP_REQUEST: begin
              // operand checks in the order of the reference model: rate, kinds, throughput operand
              if (a_n == '0 || a_l > 4'(LMAX))
                begin result <= {1'b1, 23'd0, E_BAD_OPERAND}; busy <= 1'b0; est <= E_IDLE; end
              else if (GW'(a_n) > (GW'(1) << a_l))
                begin result <= {1'b1, 23'd0, E_IMPOSSIBLE_RATE}; busy <= 1'b0; est <= E_IDLE; end
              else if ((a_k & ~KIND_MT) != 8'd0)
                begin result <= {1'b1, 23'd0, E_KIND_NOT_SUPPORTED}; busy <= 1'b0; est <= E_IDLE; end
              else if (a_mt && (a_wn == '0 || a_wl > 4'(LMAX)))
                begin result <= {1'b1, 23'd0, E_BAD_OPERAND}; busy <= 1'b0; est <= E_IDLE; end
              else if (a_mt && (GW'(a_wn) > (GW'(1) << a_wl)))
                begin result <= {1'b1, 23'd0, E_IMPOSSIBLE_RATE}; busy <= 1'b0; est <= E_IDLE; end
              // MUT:RQCLK
              else if (!ck_ok)
                begin result <= {1'b1, 23'd0, E_CLOCK}; busy <= 1'b0; est <= E_IDLE; end
              else if (!have_free)
                begin result <= {1'b1, 23'd0, E_NO_CLASS}; busy <= 1'b0; est <= E_IDLE; end
              else if (!cap_ok)
                begin result <= {1'b1, 23'd0, E_CAPACITY}; busy <= 1'b0; est <= E_IDLE; end
              else if (a_mt && a_wl != a_l)
                begin result <= {1'b1, 23'd0, E_THROUGHPUT_WINDOW}; busy <= 1'b0; est <= E_IDLE; end
              else if (!tp_ok)
                begin result <= {1'b1, 23'd0, E_THROUGHPUT}; busy <= 1'b0; est <= E_IDLE; end
              else begin p_idx <= '0; p_fail <= 1'b0; c_slot <= c_free; est <= E_PRES; end
            end
            OP_ACTIVATE: begin
              if (st[c_slot] != S_RESERVED) result <= {1'b1, 15'd0, 8'(c_slot), E_BAD_STATE};
              // MUT:ACTCLK
              else if (!ck_ok) result <= {1'b1, 15'd0, 8'(c_slot), E_CLOCK};
              else begin st[c_slot] <= S_ACTIVE; full[c_slot] <= 1'b0; result <= {1'b1, 15'd0, 8'(c_slot), E_OK}; end
              busy <= 1'b0; est <= E_IDLE;
            end
            OP_RESUME: begin
              if (st[c_slot] != S_SUSPENDED) result <= {1'b1, 15'd0, 8'(c_slot), E_BAD_STATE};
              // MUT:RESCLK
              else if (!ck_ok) result <= {1'b1, 15'd0, 8'(c_slot), E_CLOCK};
              else if (!r_ok) result <= {1'b1, 15'd0, 8'(c_slot), E_BOUND};
              else begin st[c_slot] <= S_ACTIVE; full[c_slot] <= 1'b0; result <= {1'b1, 15'd0, 8'(c_slot), E_OK}; end
              busy <= 1'b0; est <= E_IDLE;
            end
            OP_RELEASE: begin
              if (st[c_slot] == S_RESERVED || st[c_slot] == S_ACTIVE || st[c_slot] == S_VIOLATED || st[c_slot] == S_SUSPENDED) begin
                st[c_slot] <= S_RELEASING; result <= {1'b1, 15'd0, 8'(c_slot), E_OK};
              end else result <= {1'b1, 15'd0, 8'(c_slot), E_BAD_STATE};
              busy <= 1'b0; est <= E_IDLE;
            end
            default: begin result <= {1'b1, 23'd0, E_BAD_OP}; busy <= 1'b0; est <= E_IDLE; end
          endcase
        end
        E_PRES: begin
          // one held contract per cycle; reported victim: the earliest admitted one that fails
          if (v_fail && (!p_fail || rank_q[pv] < p_vseq)) begin p_fail <= 1'b1; p_vict <= pv; p_vseq <= 16'(rank_q[pv]); end
          if (int'(p_idx) == K - 1) est <= E_COMMIT;
          p_idx <= p_idx + 1'b1;
        end
        E_COMMIT: begin
          if (p_fail) result <= {1'b1, 15'd0, 8'(p_vict), E_PRESERVE};
          else begin
            st[c_slot] <= S_RESERVED; prio[c_slot] <= a_p; rn[c_slot] <= a_n; rl[c_slot] <= a_l;
            gn[c_slot] <= a_mt ? a_wn : '0; seq[c_slot] <= seq_ctr; ids[c_slot] <= cmd_arg0;
            tok[c_slot] <= '0; acnt[c_slot] <= '0; sat[c_slot] <= 1'b0; full[c_slot] <= 1'b0;
            omin[c_slot] <= '0; oseen[c_slot] <= 1'b0; cause[c_slot] <= '0;
            // Move the admitted slot to the back, preserving the order of every other slot.
            for (int j = 0; j < K; j++)
              if (rank_q[j] > rank_q[c_slot]) rank_q[j] <= rank_q[j] - 1'b1;
            rank_q[c_slot] <= SW'(K-1);
            seq_ctr <= seq_ctr + 16'd1;
            result <= {1'b1, 15'd0, 8'(c_slot), E_OK};
          end
          busy <= 1'b0; est <= E_IDLE;
        end
        default: est <= E_IDLE;
      endcase
    end
  end

  // ---------------- register reads ----------------
  always_comb begin
    prdata = '0;
    case (paddr)
      12'h000: prdata = {8'd0, KIND_MT, 4'(LMAX), 4'(K), VERSION};
      12'h004: prdata = {23'd0, cmd_dropped, 5'd0, irq, busy, ck_ok};
      12'h008: prdata = arg0;
      12'h00C: prdata = arg1;
      12'h014: prdata = result;
      12'h018: prdata = {(16-K)'(0), irq_susp, (16-K)'(0), irq_viol};
      12'h01C: prdata = {(16-K)'(0), irq_en_susp, (16-K)'(0), irq_en_viol};
      12'h020: prdata = arg2;
      12'h028: prdata = 32'(unexpected_done);
      12'h024: prdata = {16'd0, tcnt};
      default: begin
        for (int j = 0; j < K; j++) begin
          if (paddr == 12'h040 + 12'(j * 16)) prdata = {4'd0, 8'(gn[j]), 4'(rl[j]), 8'(rn[j]), prio[j], 1'b0, st[j]};
          if (paddr == 12'h044 + 12'(j * 16)) prdata = ids[j];
          if (paddr == 12'h048 + 12'(j * 16)) prdata = {infl[j], cause[j], 3'd0, oseen[j], 8'(omin[j])};
          if (paddr == 12'h04C + 12'(j * 16)) prdata = {16'd0, seq[j]};
        end
      end
    endcase
  end
  assign irq = |(irq_viol & irq_en_viol) || |(irq_susp & irq_en_susp);

`ifndef NO_ASSERT
  // clock gate: an ACTIVE slot implies that the clock was in range at the previous cycle
  logic ck_ok_d;
  always_ff @(posedge clk or negedge rst_n) if (!rst_n) ck_ok_d <= 1'b1; else ck_ok_d <= ck_ok;
  always_ff @(posedge clk) if (rst_n)
    for (int j = 0; j < K; j++)
      assert (!(st[j] == S_ACTIVE && !ck_ok_d)) else $error("ACTIVE slot %0d while the clock is out of range", j);
  // one acceptance per cycle, only for slots that hold a token
  always_ff @(posedge clk) if (rst_n) begin
    assert ($onehot0(req_accept)) else $error("more than one acceptance in a cycle");
    for (int j = 0; j < K; j++)
      assert (!(req_accept[j] && tok[j] == '0)) else $error("slot %0d accepted without a token", j);
  end
`endif
endmodule
