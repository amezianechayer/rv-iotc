// RV-IOTC v0.3 reference RTL testbench: directed tests (defects C and D, operands, preservation,
// drain, policing, suspension), saturated and adversarial traffic on admitted sets, and a
// cross-check of every admission result against the Python reference model (+VEC=<file>).
`timescale 1ns/1ps
module tb_iotc;
  localparam int K = 4, NB = 8, LMAX = 15;
  logic clk = 0, rst_n = 0;
  always #5 clk = ~clk;
  logic psel = 0, penable = 0, pwrite = 0;
  logic [11:0] paddr = 0;
  logic [31:0] pwdata = 0, prdata;
  logic clk_in_range = 1, accept_en = 1;
  logic [K-1:0] req_valid = 0, req_accept, done;
  logic idle_cycle, irq;
  rv_iotc_ref #(.K(K), .NB(NB), .LMAX(LMAX)) dut (.*);

  int errors = 0, checks = 0;
  task automatic check(input bit cond, input string what);
    checks++;
    if (!cond) begin errors++; $display("FAIL %s", what); end
  endtask

  // ---------------- register access ----------------
  task automatic wr(input logic [11:0] a, input logic [31:0] d);
    @(negedge clk); psel = 1; pwrite = 1; paddr = a; pwdata = d; penable = 0;
    @(negedge clk); penable = 1;
    @(negedge clk); psel = 0; penable = 0; pwrite = 0;
  endtask
  task automatic rd(input logic [11:0] a, output logic [31:0] d);
    @(negedge clk); psel = 1; pwrite = 0; paddr = a; penable = 0;
    @(negedge clk); penable = 1; #1 d = prdata;
    @(negedge clk); psel = 0; penable = 0;
  endtask
  task automatic cmd(input int op, input int slot, output int err, output int rslot);
    logic [31:0] r;
    wr(12'h010, 32'(op) | (32'(slot) << 8));
    for (int i = 0; i < 100; i++) begin
      rd(12'h014, r);
      if (r[31]) break;
    end
    err = int'(r[7:0]); rslot = int'(r[15:8]);
  endtask
  task automatic request(input int n, input int l, input int p, input int wn, input int wl, input int kinds,
                         output int err, output int slot);
    wr(12'h008, 32'h00ABC012);
    wr(12'h00C, 32'(n) | (32'(l) << 8) | (32'(p) << 12) | (32'(wn) << 16) | (32'(wl) << 24));
    wr(12'h020, 32'(kinds));
    cmd(1, 0, err, slot);
  endtask
  function automatic int state_of(input int s); return int'(dut.st[s]); endfunction
  task automatic clock(input bit ok);
    clk_in_range = ok; repeat (4) @(posedge clk);
  endtask
  // release every slot and wait for the drain
  task automatic clear_all();
    int e, s;
    mode = '{default: 0}; hold_done = 0;
    for (int j = 0; j < K; j++) if (state_of(j) != 0) cmd(3, j, e, s);
    repeat (20) @(posedge clk);
    for (int j = 0; j < K; j++) check(state_of(j) == 0, $sformatf("slot %0d free after release", j));
  endtask

  // ---------------- traffic ----------------
  // mode 0: no request; 1: saturated; 2: requests only from offset phi[j] of each window of the slot,
  // where phi is taken from a per-window table (adversarial placement of a higher-priority flow)
  int mode [K] = '{default: 0};
  int phis [K][16];
  int nphi [K];
  bit [K-1:0] hold_done = 0, drain_pulse = 0;
  logic [K-1:0] a1 = 0, a2 = 0, a3 = 0;
  int unsigned tb_t = 0;
  int pend [K];                     // accepted, completion pending (completion held)
  always_ff @(posedge clk) begin
    if (rst_n) tb_t <= tb_t + 1;
    a1 <= req_accept; a2 <= a1; a3 <= a2;
  end
  always_comb begin
    for (int j = 0; j < K; j++) done[j] = (a3[j] && !hold_done[j]) || drain_pulse[j];
  end
  always_comb begin
    for (int j = 0; j < K; j++) begin
      int l, w, off;
      l = int'(dut.rl[j]); w = 1 << l;
      off = int'(dut.tcnt) % w;
      case (mode[j])
        1: req_valid[j] = 1'b1;
        2: req_valid[j] = off >= phis[j][(int'(dut.tcnt) / w) % (nphi[j] > 0 ? nphi[j] : 1)];
        default: req_valid[j] = 1'b0;
      endcase
    end
  end
  // policing: never more than n acceptances of a slot in one aligned window
  int wcnt [K];
  int unsigned widx [K];
  always_ff @(posedge clk) if (rst_n) begin
    for (int j = 0; j < K; j++) begin
      int unsigned wi;
      wi = int'(dut.tcnt) >> int'(dut.rl[j]);
      if (wi != widx[j]) begin widx[j] = wi; wcnt[j] = 0; end
      if (req_accept[j]) begin
        wcnt[j] = wcnt[j] + 1;
        if (wcnt[j] > int'(dut.rn[j])) begin errors++; $display("FAIL policing: slot %0d over its rate", j); end
      end
    end
  end

  int e, s, s0, s1, s2, s3;
  logic [31:0] r;
  string vec;
  int fd, nvec, nbad;

  initial begin
    repeat (3) @(posedge clk); rst_n = 1; repeat (2) @(posedge clk);
    if ($test$plusargs("OCCUPANCY")) begin
      @(negedge clk); drain_pulse[0]=1; @(negedge clk); drain_pulse=0;
      rd(12'h028,r); check(r[0] && dut.infl[0]==0,"empty completion recorded, zero retained");
      wr(12'h028,1);rd(12'h028,r);check(!r[0],"clear diagnostic");
      request(1,0,0,1,0,16,e,s0);check(e==0,"admit 1 per cycle");
      cmd(2,s0,e,s);check(e==0,"activate");
      @(negedge clk);hold_done[s0]=1;mode[s0]=1;
      repeat(65535) @(negedge clk);
      #1;check(dut.infl[s0]==16'hffff && !req_accept[s0],"no wrap under offered traffic at capacity");
      drain_pulse[s0]=1;#1;check(req_accept[s0],"retire and issue at capacity");
      @(negedge clk);drain_pulse=0;mode[s0]=0;
      check(dut.infl[s0]==16'hffff,"replacement preserves occupancy");
      cmd(3,s0,e,s);check(state_of(s0)==5,"release waits");
      @(negedge clk);drain_pulse[s0]=1;repeat(65534) @(negedge clk);
      check(dut.infl[s0]==1 && state_of(s0)==5,"last outstanding retains slot");
      @(negedge clk);drain_pulse=0;
      repeat(2) @(negedge clk);check(state_of(s0)==0 && dut.infl[s0]==0,"free after last retirement");
      $display("OCCUPANCY: %0d checks, %0d errors",checks,errors);
      if(errors) $fatal; $finish;
    end
    if ($test$plusargs("ARG_WRAP")) begin
      int oldslot, newcomer;
      for (int which = 0; which < 3; which++) begin
        wr(12'h008, 32'h123456);
        wr(12'h00c, 32'h02010201); // n=1 per four, want 1 per four
        wr(12'h020, 32'h10);
        wr(12'h010, 1);
        case (which)
          0: wr(12'h008, 32'h2468);
          1: wr(12'h00c, 32'h02020202);
          2: wr(12'h020, 0);
        endcase
        repeat (12) @(posedge clk);
        check(dut.ids[0] == 32'h123456 && dut.rn[0] == 1 && dut.gn[0] == 1,
              $sformatf("ARG%0d stable for accepted REQUEST", which));
        clear_all();
      end
      // Align a held request at raw sequence 4 and its competitor at 0.
      request(1,2,0,1,2,16,e,s);
      cmd(3,s,e,s1);
      request(1,2,0,1,2,16,e,oldslot);
      for (int j=5; j<65536; j++) begin
        request(1,2,0,1,2,16,e,s);
        if (e != 0) $fatal(1,"iteration %0d, request error %0d",j,e);
        cmd(3,s,e,s1);
        if (e != 0) $fatal(1,"iteration %0d, release error %0d",j,e);
      end
      request(1,2,0,1,2,16,e,newcomer);
      check(e == 0 && dut.seq[newcomer] == 0 && dut.seq[oldslot] == 4,
            "65537 successful admissions crossed raw counter wrap");
      cmd(2,oldslot,e,s); cmd(2,newcomer,e,s);
      do @(negedge clk); while (dut.tcnt[1:0] != 0);
      mode[oldslot]=1; mode[newcomer]=1;
      #1;
      check(req_accept[oldslot] && !req_accept[newcomer],"oldest held slot wins equal priority after wrap");
      $display("ARG_WRAP: %0d checks, %0d errors",checks,errors);
      if (errors) $fatal(1,"directed checks failed");
      $finish;
    end
    // ---------------- T0 reset values and capabilities ----------------
    rd(12'h000, r); check(r == {8'd0, 8'h10, 4'(LMAX), 4'(K), 8'h03}, $sformatf("CAP register %h", r));
    rd(12'h004, r); check(r[0] == 1 && r[1] == 0, "STATUS after reset: clock in range, not busy");
    rd(12'h014, r); check(r == 32'd0, "RESULT reset value 0");
    for (int j = 0; j < K; j++) begin rd(12'h040 + 12'(16 * j), r); check(r == 32'd0, "slot registers reset to FREE"); end

    // ---------------- T1 defect C (one acceptance per cycle) ----------------
    request(3, 2, 1, 3, 2, 'h10, e, s0); check(e == 0, "C: A (3,4) priority 1 admitted");
    request(3, 2, 0, 3, 2, 'h10, e, s1); check(e == 5, $sformatf("C: B (3,4) priority 0 refused CAPACITY (got %0d)", e));
    cmd(2, s0, e, s); check(e == 0, "C: A activated");
    mode[s0] = 1; repeat (400) @(posedge clk);
    rd(12'h048 + 12'(16 * s0), r);
    check(state_of(s0) == 2 && r[8] && r[7:0] >= 3, $sformatf("C: A keeps (3,4) under saturation (min %0d)", r[7:0]));
    clear_all();

    // ---------------- T2 rates that fit but windows that do not (burst) ----------------
    request(4, 3, 1, 4, 3, 'h10, e, s0); check(e == 0, "burst: (4,8) priority 1 admitted");
    request(2, 2, 0, 2, 2, 'h10, e, s1); check(e == 7, $sformatf("burst: (2,4) below it refused THROUGHPUT (got %0d)", e));
    request(4, 3, 0, 4, 3, 'h10, e, s1); check(e == 0, "burst: (4,8) below (4,8) admitted");
    request(1, 3, 0, 2, 3, 'h10, e, s2); check(e == 5, $sformatf("burst: full component refuses CAPACITY (got %0d)", e));
    cmd(2, s0, e, s); cmd(2, s1, e, s);
    mode[s0] = 1; mode[s1] = 1; repeat (400) @(posedge clk);
    rd(12'h048 + 12'(16 * s1), r);
    check(state_of(s1) == 2 && r[7:0] == 4, $sformatf("burst: lower (4,8) gets 4 per window (min %0d)", r[7:0]));
    clear_all();

    // ---------------- T3 operands ----------------
    request(0, 2, 0, 1, 2, 'h10, e, s); check(e == 1, "rate n = 0: BAD_OPERAND");
    request(5, 2, 0, 1, 2, 'h10, e, s); check(e == 2, "rate 5 per 4: IMPOSSIBLE_RATE");
    request(1, 2, 0, 0, 2, 'h10, e, s); check(e == 1, "want n = 0: BAD_OPERAND");
    request(4, 2, 0, 5, 2, 'h10, e, s); check(e == 2, "want 5 per 4: IMPOSSIBLE_RATE");
    request(1, 2, 0, 1, 3, 'h10, e, s); check(e == 6, "want window different from rate window: THROUGHPUT_WINDOW");
    request(1, 2, 0, 2, 2, 'h10, e, s); check(e == 7, "want above the declared rate: THROUGHPUT");
    request(1, 2, 0, 1, 2, 'h11, e, s); check(e == 10, "verdict_latency requested: KIND_NOT_SUPPORTED");
    cmd(7, 0, e, s); check(e == 11, "unknown operation: BAD_OP");
    cmd(2, 0, e, s); check(e == 9, "ACTIVATE of a free slot: BAD_STATE");
    cmd(3, 0, e, s); check(e == 9, "RELEASE of a free slot: BAD_STATE");
    cmd(4, 0, e, s); check(e == 9, "RESUME of a free slot: BAD_STATE");
    for (int j = 0; j < K; j++) check(state_of(j) == 0, "refused requests take no slot");

    // ---------------- T4 defect D (clock change before activation) ----------------
    request(1, 3, 0, 1, 3, 'h10, e, s0); check(e == 0, "D: request admitted");
    clock(0);
    cmd(2, s0, e, s); check(e == 3 && state_of(s0) == 1, "D: ACTIVATE refused CLOCK, contract stays RESERVED");
    request(1, 3, 0, 1, 3, 'h10, e, s); check(e == 3, "D: REQUEST refused CLOCK while out of range");
    clock(1);
    cmd(2, s0, e, s); check(e == 0 && state_of(s0) == 2, "D: ACTIVATE accepted once the clock is back");
    // suspension and resume
    wr(12'h01C, 32'h000F_000F);
    clock(0);
    check(state_of(s0) == 4 && irq, "clock out of range: ACTIVE becomes SUSPENDED, interrupt raised");
    cmd(4, s0, e, s); check(e == 3, "RESUME refused CLOCK while out of range");
    clock(1);
    cmd(4, s0, e, s); check(e == 0 && state_of(s0) == 2, "RESUME accepted once the clock is back");
    rd(12'h018, r); wr(12'h018, r); rd(12'h018, r); check(r == 0 && !irq, "interrupt cleared by write-one-to-clear");
    clear_all();

    // ---------------- T5 preservation ----------------
    request(1, 1, 0, 1, 1, 'h10, e, s0); check(e == 0, "P: (1,2) priority 0 admitted");
    request(2, 2, 1, 2, 2, 'h10, e, s1);
    check(e == 8 && s1 == s0, $sformatf("P: (2,4) priority 1 would leave 0 cycle in a window of 2: PRESERVE victim %0d (got %0d/%0d)", s0, e, s1));
    request(1, 2, 1, 1, 2, 'h10, e, s1); check(e == 0, "P: (1,4) priority 1 leaves one cycle per window of 2: admitted");
    cmd(2, s0, e, s); cmd(2, s1, e, s);
    mode[s0] = 1; mode[s1] = 1; repeat (400) @(posedge clk);
    check(state_of(s0) == 2 && state_of(s1) == 2, "P: both keep their guarantee under saturation");
    clear_all();

    // ---------------- T6 adversarial placement (C28 analogue with power-of-two windows) ----------------
    // (1,4) and (1,4) of priority 1, then (2,8) of priority 0: windows of 8 hold two windows of 4,
    // so the higher ones take at most 4 of every 8 cycles: (2,8) fits (leftover 4)
    request(1, 2, 1, 1, 2, 'h10, e, s0); request(1, 2, 1, 1, 2, 'h10, e, s1);
    request(2, 3, 0, 2, 3, 'h10, e, s2); check(e == 0, "A: (2,8) below two (1,4) admitted");
    request(1, 1, 0, 1, 1, 'h10, e, s3); check(e == 5, $sformatf("A: (1,2) on top: CAPACITY (got %0d)", e));
    cmd(2, s0, e, s); cmd(2, s1, e, s); cmd(2, s2, e, s);
    mode[s0] = 2; mode[s1] = 2; mode[s2] = 1;
    nphi[s0] = 4; nphi[s1] = 4;
    phis[s0][0] = 3; phis[s0][1] = 0; phis[s0][2] = 1; phis[s0][3] = 3;
    phis[s1][0] = 2; phis[s1][1] = 3; phis[s1][2] = 0; phis[s1][3] = 1;
    repeat (600) @(posedge clk);
    rd(12'h048 + 12'(16 * s2), r);
    check(state_of(s2) == 2 && r[7:0] >= 2, $sformatf("A: (2,8) keeps 2 per window under late arrivals (min %0d)", r[7:0]));
    clear_all();

    // ---------------- T7 release with drain ----------------
    for (int j = 0; j < K; j++) begin request(1, 2, 0, 0, 0, 'h00, e, s); cmd(2, s, e, s); end
    request(1, 2, 0, 0, 0, 'h00, e, s); check(e == 4, "R: all slots held: NO_CLASS");
    hold_done[0] = 1; mode[0] = 1; repeat (20) @(posedge clk); mode[0] = 0; repeat (5) @(posedge clk);
    check(dut.infl[0] > 0, "R: slot 0 has requests in flight");
    cmd(3, 0, e, s); check(e == 0 && state_of(0) == 5, "R: RELEASE gives RELEASING");
    request(1, 2, 0, 0, 0, 'h00, e, s); check(e == 4, "R: still NO_CLASS while slot 0 drains");
    cmd(3, 0, e, s); check(e == 9, "R: a second RELEASE is refused BAD_STATE");
    repeat (50) @(posedge clk); check(state_of(0) == 5, "R: no completion, the slot stays RELEASING");
    // complete the requests in flight one by one
    while (dut.infl[0] != 0) begin @(negedge clk); drain_pulse[0] = 1; @(negedge clk); drain_pulse[0] = 0; end
    hold_done = 0; repeat (3) @(posedge clk);
    check(state_of(0) == 0, "R: drained slot becomes FREE");
    request(1, 2, 0, 0, 0, 'h00, e, s); check(e == 0 && s == 0, "R: the drained slot is reused");
    clear_all();
    // a RELEASING contract keeps its rate in the capacity count until it is drained
    request(3, 2, 0, 3, 2, 'h10, e, s0); cmd(2, s0, e, s);
    hold_done[s0] = 1; mode[s0] = 1; repeat (12) @(posedge clk); mode[s0] = 0; repeat (4) @(posedge clk);
    cmd(3, s0, e, s); check(e == 0 && state_of(s0) == 5, "R: (3,4) RELEASING with requests in flight");
    request(2, 2, 0, 2, 2, 'h10, e, s1); check(e == 5, $sformatf("R: (2,4) refused CAPACITY while (3,4) drains (got %0d)", e));
    while (dut.infl[s0] != 0) begin @(negedge clk); drain_pulse[s0] = 1; @(negedge clk); drain_pulse[s0] = 0; end
    hold_done = 0; repeat (3) @(posedge clk);
    request(2, 2, 0, 2, 2, 'h10, e, s1); check(e == 0, "R: (2,4) admitted once (3,4) is drained");
    clear_all();

    // ---------------- T8 policing ----------------
    request(1, 3, 1, 1, 3, 'h10, e, s0); request(6, 3, 0, 6, 3, 'h10, e, s1);
    check(e == 0, "Q: (1,8) above (6,8) admitted");
    cmd(2, s0, e, s); cmd(2, s1, e, s);
    mode[s0] = 1; mode[s1] = 1; repeat (800) @(posedge clk);
    rd(12'h048 + 12'(16 * s1), r);
    check(state_of(s1) == 2 && r[7:0] == 6, $sformatf("Q: a saturating higher flow is policed to 1/8, lower keeps 6 (min %0d)", r[7:0]));
    clear_all();

    // ---------------- T9 monitor: a guarantee broken by a fault is reported ----------------
    request(2, 2, 0, 2, 2, 'h10, e, s0); cmd(2, s0, e, s);
    wr(12'h01C, 32'h000F_000F);
    mode[s0] = 1; repeat (40) @(posedge clk);
    // the component cannot accept for 12 cycles (downstream stalled): condition broken
    @(negedge clk); accept_en = 0; repeat (12) @(negedge clk); accept_en = 1;
    repeat (20) @(posedge clk);
    rd(12'h048 + 12'(16 * s0), r);
    check(state_of(s0) == 3 && r[15:12] == 2 && irq,
          $sformatf("M: stalled saturated window: VIOLATED, cause CONDITION:ACCEPT_EVERY_CYCLE, interrupt (state %0d cause %0d)", state_of(s0), r[15:12]));
    // a VIOLATED contract keeps its rate in the capacity count
    request(3, 2, 0, 3, 2, 'h10, e, s); check(e == 5, $sformatf("M: (3,4) on top of a VIOLATED (2,4): CAPACITY (got %0d)", e));
    mode[s0] = 0; clear_all();
    wr(12'h01C, 0); rd(12'h018, r); wr(12'h018, r);

    // ---------------- T10 random admitted sets, saturated and adversarial ----------------
    for (int trial = 0; trial < 60; trial++) begin
      int adm [$];
      adm.delete();
      for (int k = 0; k < K; k++) begin
        int l, n, p;
        l = $urandom_range(0, 4); n = $urandom_range(1, 1 << l); p = $urandom_range(0, 2);
        request(n, l, p, n, l, 'h10, e, s);
        if (e == 0) begin cmd(2, s, e, s0); adm.push_back(s); end
      end
      // saturated
      foreach (adm[i]) mode[adm[i]] = 1;
      repeat (300) @(posedge clk);
      foreach (adm[i]) check(state_of(adm[i]) == 2, $sformatf("T10 trial %0d saturated: slot %0d keeps its guarantee", trial, adm[i]));
      // each admitted slot as the victim, the others late by random per-window offsets
      foreach (adm[v]) begin
        foreach (adm[i]) begin
          if (i == v) mode[adm[i]] = 1;
          else begin
            mode[adm[i]] = 2; nphi[adm[i]] = 16;
            for (int q = 0; q < 16; q++) phis[adm[i]][q] = $urandom_range(0, (1 << int'(dut.rl[adm[i]])) - 1);
          end
        end
        repeat (300) @(posedge clk);
        check(state_of(adm[v]) == 2, $sformatf("T10 trial %0d adversarial: victim slot %0d keeps its guarantee", trial, adm[v]));
      end
      clear_all();
    end

    // ---------------- T11 cross-check against the Python reference model ----------------
    if ($value$plusargs("VEC=%s", vec)) begin
      int op, n, l, p, wn, wl, kinds, slot, xe, xs;
      fd = $fopen(vec, "r"); nvec = 0; nbad = 0;
      while ($fscanf(fd, "%d %d %d %d %d %d %d %d %d %d\n", op, n, l, p, wn, wl, kinds, slot, xe, xs) == 10) begin
        nvec++;
        if (op == 8) begin clock(0); continue; end
        if (op == 9) begin clock(1); continue; end
        if (op == 1) request(n, l, p, wn, wl, kinds, e, s);
        else cmd(op, slot, e, s);
        if (e != xe || ((xe == 0 && op == 1) || xe == 8) && s != xs) begin
          nbad++;
          if (nbad <= 10) $display("FAIL vector %0d: op %0d (%0d,%0d,%0d,%0d,%0d) slot %0d: RTL %0d/%0d, model %0d/%0d",
                                   nvec, op, n, l, p, wn, wl, slot, e, s, xe, xs);
        end
      end
      checks++; if (nbad != 0) errors++;
      $display("cross-check: %0d vectors, %0d mismatches", nvec, nbad);
    end

    $display("%s: %0d checks, %0d errors", errors == 0 ? "PASS" : "FAIL", checks, errors);
    $finish;
  end
  initial begin #50_000_000; $display("TIMEOUT"); $finish; end
endmodule
