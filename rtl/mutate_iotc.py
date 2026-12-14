#!/usr/bin/env python3
"""Mutation testing of the RV-IOTC v0.3 reference RTL: each mutant removes or weakens one rule;
the testbench (directed tests, random admitted sets, cross-check vectors) must fail on each.
Output: mutants.txt"""
import os, shutil, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
MUT = [
 ("M1  capacity check removed", "cap_ok = usum <= ((GW+LMAX+1)'(1) << LMAX);", "cap_ok = 1'b1;"),
 ("M2  per-window throughput check removed (sum of rates only)",
  "tp_ok = !a_mt || (a_wn <= a_n &&", "tp_ok = !a_mt || (a_wn <= a_n) || (a_wn <= a_n &&"),
 ("M3  want above the declared rate accepted", "tp_ok = !a_mt || (a_wn <= a_n &&", "tp_ok = !a_mt || (1'b1 &&"),
 ("M4  preservation removed", "v_fail = holds(st[pv]) && gn[pv] != '0 &&", "v_fail = 1'b0 && gn[pv] != '0 &&"),
 ("M5  larger windows ignored in the supply gap", "return (GW'(nj) < w) ? GW'(nj) : w;", "return '0;"),
 ("M6  larger windows counted as n per window of the victim, no min (over-cautious)",
  "return (GW'(nj) < w) ? GW'(nj) : w;", "return GW'(nj) << 1;"),
 ("M7  equal priority not served first (admission order ignored)",
  "return (px > py) || (px == py && sx < sy);", "return (px > py);"),
 ("M8  VIOLATED and RELEASING contracts not counted (defect B)",
  "return s == S_RESERVED || s == S_ACTIVE || s == S_VIOLATED || s == S_SUSPENDED || s == S_RELEASING;",
  "return s == S_RESERVED || s == S_ACTIVE || s == S_SUSPENDED;"),
 ("M9  no policing", "elig[j] = req_valid[j] && (st[j] == S_ACTIVE || st[j] == S_VIOLATED) && tok[j] != '0;",
  "elig[j] = req_valid[j] && (st[j] == S_ACTIVE || st[j] == S_VIOLATED);"),
 ("M10 monitor never reports", "            if (cnt < gn[j]) begin\n              st[j] <= S_VIOLATED;",
  "            if (1'b0) begin\n              st[j] <= S_VIOLATED;"),
 ("M11 release without drain", "if (st[j] == S_RELEASING && infl[j] == 16'd0 && !acc) st[j] <= S_FREE;",
  "if (st[j] == S_RELEASING) st[j] <= S_FREE;"),
 ("M12 no suspension when the clock leaves its range", "if (!ck_ok && st[j] == S_ACTIVE) begin st[j] <= S_SUSPENDED;",
  "if (1'b0 && st[j] == S_ACTIVE) begin st[j] <= S_SUSPENDED;"),
 ("M13 REQUEST does not look at the clock", "              else if (!ck_ok)\n                begin result <= {1'b1, 23'd0, E_CLOCK};",
  "              else if (1'b0)\n                begin result <= {1'b1, 23'd0, E_CLOCK};"),
 ("M14 ACTIVATE does not look at the clock (defect D)",
  "              // MUT:ACTCLK\n              else if (!ck_ok)", "              // MUT:ACTCLK\n              else if (1'b0)"),
 ("M15 RESUME does not look at the clock",
  "              // MUT:RESCLK\n              else if (!ck_ok)", "              // MUT:RESCLK\n              else if (1'b0)"),
 ("M16 THROUGHPUT_WINDOW not checked", "else if (a_mt && a_wl != a_l)", "else if (1'b0)"),
 ("M17 victim reported: last failing instead of earliest admitted",
  "if (v_fail && (!p_fail || rank_q[pv] < p_vseq))", "if (v_fail)"),
 ("M18 windows not aligned (refill at activation phase)", "return (t & ((16'd1 << l) - 16'd1)) == 16'd0;",
  "return ((t + 16'd1) & ((16'd1 << l) - 16'd1)) == 16'd0;"),
 ("M19 condition break not attributed", "cause[j] <= (cbrk[j] || !accept_en) ? C_ACCEPT_EVERY_CYCLE : C_BOUND;",
  "cause[j] <= C_BOUND;"),
 ("M20 accept while the component cannot accept", "      if (accept_en && elig[j]", "      if (elig[j]"),
]
def main():
    src = open(os.path.join(HERE, "rv_iotc_ref.sv")).read()
    tmp = os.path.join(HERE, "mut_work"); os.makedirs(tmp, exist_ok=True)
    shutil.copy(os.path.join(HERE, "tb_iotc.sv"), tmp); shutil.copy(os.path.join(HERE, "vectors.txt"), tmp)
    rows, survivors = [], 0
    for name, old, new in MUT:
        if src.count(old) != 1:
            rows.append(f"{name}: PATTERN NOT FOUND ({src.count(old)})"); survivors += 1; continue
        open(os.path.join(tmp, "rv_iotc_ref.sv"), "w").write(src.replace(old, new))
        b = subprocess.run(["verilator", "--binary", "--timing", "--assert", "-Wno-fatal", "-Wno-WIDTH", "-Wno-DECLFILENAME",
                            "-Wno-BLKSEQ", "-Wno-SYNCASYNCNET", "--top-module", "tb_iotc", "-Mdir", "obj", "tb_iotc.sv",
                            "rv_iotc_ref.sv", "-j", "2"], cwd=tmp, capture_output=True, text=True)
        if b.returncode != 0:
            rows.append(f"{name}: BUILD ERROR"); survivors += 1; continue
        try:
            r = subprocess.run(["./obj/Vtb_iotc", "+VEC=vectors.txt"], cwd=tmp, capture_output=True, text=True, timeout=900).stdout
        except subprocess.TimeoutExpired:
            r = "TIMEOUT"
        fails = [l for l in r.splitlines() if l.startswith("FAIL") or "%Error" in l or "Assertion failed" in l]
        killed = bool(fails) or "PASS" not in r
        first = fails[0][:150] if fails else r.strip().splitlines()[-1][:150]
        rows.append(f"{name}: {'KILLED' if killed else 'SURVIVED'}  [{first}]")
        survivors += not killed
        print(rows[-1], flush=True)
        shutil.rmtree(os.path.join(tmp, "obj"), ignore_errors=True)
    rows.append(f"{len(MUT) - survivors}/{len(MUT)} mutants killed")
    open(os.path.join(HERE, "mutants.txt"), "w").write("\n".join(rows) + "\n")
    print(rows[-1])
main()
