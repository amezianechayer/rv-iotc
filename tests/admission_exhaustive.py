#!/usr/bin/env python3
"""Exhaustive check of the v0.3 throughput admission of model B on small instances.
All ordered pairs of contracts with W in {1, 2, 3, 4, 6}, 1 <= n <= W, priority in {0, 1}, and all
ordered triples with W in {1, 2, 3, 4}, priority in {0, 1}. Each contract asks min_throughput = rate.
Admitted contracts are simulated over 4 hyperperiods (aligned windows, at least 64 cycles):
first with every contract saturated, then, for each contract taken as the victim (saturated),
with every combination of late offsets phi_j in [0, W_j) for the others (each other contract
asks only from offset phi_j of its windows: an adversarial placement of its service).
  soundness : no admitted contract is observed below its granted throughput
  pessimism : refused contracts forced in; the refusal is 'necessary' if some victim is then
              observed below its guarantee in one of these runs, 'not shown necessary' otherwise
              (the search is not exhaustive over arrival patterns: such a refusal may still be
              necessary for a pattern that is not a late offset).
Output: results/admission_exhaustive.txt"""
import os, sys, math, itertools
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "models"))
from iotc_models import IOTC, Contract, LockedCache

def rates(Ws): return [(n, W) for W in Ws for n in range(1, W + 1)]
def adversarial(io, cyc):
    """True if some contract is observed below its granted throughput, saturated or as a victim."""
    held = [c for c in io.contracts.values() if c.state == "ACTIVE"]
    envs = [{"rate": 1.0}]
    for v in held:
        others = [c for c in held if c is not v]
        for phis in itertools.product(*[range(c.rate[1]) for c in others]):
            envs.append({"rate": 1.0, "late": {c.cid: p for c, p in zip(others, phis)}})
    return any_violation(io, cyc, envs)
def any_violation(io, cyc, envs):
    held = [c for c in io.contracts.values() if c.state == "ACTIVE"]
    for env in envs:
        for c in held: c.state = "ACTIVE"; c.events = []
        act = io.run(cycles=cyc, seed=1, env=env)
        if any(c.state == "VIOLATED" for c in act): 
            for c in held: c.state = "ACTIVE"
            return True
    return False
def run(combo):
    io = IOTC(LockedCache(K=len(combo))); adm, forced, why_all = [], [], []
    for k, ((n, W), p) in enumerate(combo):
        c = Contract(k + 1, k, k, {"min_throughput": (n, W)}, priority=p, rate=(n, W))
        cid, why = io.request(c); why_all.append(why)
        if why == "": io.activate(cid); adm.append(c)
        elif why in ("THROUGHPUT", "CAPACITY"): forced.append(c)
    H = 1
    for (n, W), _ in combo: H = H * W // math.gcd(H, W)
    cyc = 4 * H if 4 * H >= 64 else H * math.ceil(64 / H)
    sound = not adversarial(io, cyc)
    nec = None
    if forced:
        io2 = IOTC(LockedCache(K=len(combo)))
        for c in adm:
            cid, w = io2.request(Contract(c.sdid, c.rcid, c.mcid, dict(c.want), priority=c.priority, rate=c.rate)); io2.activate(cid)
        for c in forced:
            f = Contract(c.sdid, c.rcid, c.mcid, dict(c.want), priority=c.priority, rate=c.rate)
            f.cid = 100 + c.sdid; f.granted = {"min_throughput": c.rate}; f.conditions = {"min_throughput": ()}; f.state = "ACTIVE"
            io2.contracts[f.cid] = f
        nec = adversarial(io2, cyc)
    return sound, nec, why_all

def per_window(io, cyc, cap=20000):
    """Adversary with one offset per window of each non-victim contract over one hyperperiod."""
    held = [c for c in io.contracts.values() if c.state == "ACTIVE"]
    H = 1
    for c in held: H = H * c.rate[1] // math.gcd(H, c.rate[1])
    envs = []
    for v in held:
        others = [c for c in held if c is not v]
        spaces = [list(itertools.product(range(c.rate[1]), repeat=H // c.rate[1])) for c in others]
        for k, offs in enumerate(itertools.product(*spaces)):
            if k >= cap: break
            envs.append({"rate": 1.0, "late": {c.cid: o for c, o in zip(others, offs)}})
    return any_violation(io, cyc, envs), len(envs)
out = []; pess_cases = []
for label, size, Ws in (("pairs", 2, (1, 2, 3, 4, 6)), ("triples", 3, (1, 2, 3, 4))):
    R = rates(Ws); tot = unsound = refused_sets = nec = pes = 0; reasons = {}
    for rs in itertools.product(R, repeat=size):
        for ps in itertools.product((0, 1), repeat=size):
            s, n_, whys = run(list(zip(rs, ps))); tot += 1
            for w in whys: reasons[w or "ADMITTED"] = reasons.get(w or "ADMITTED", 0) + 1
            if not s: unsound += 1; out.append(f"UNSOUND {label} {list(zip(rs, ps))}")
            if n_ is not None:
                refused_sets += 1
                if n_: nec += 1
                else: pes += 1; pess_cases.append((label, list(zip(rs, ps)), whys))
    line = (f"{label}: {tot} sequences; admitted contracts violated in {unsound}; sequences with a refusal {refused_sets}: "
            f"necessary {nec}, not shown necessary {pes}; outcomes {dict(sorted(reasons.items()))}")
    print(line); out.insert(0, line)
# second pass on the refusals not shown necessary: one offset per window (exhaustive over one
# hyperperiod, capped at 20000 environments per case)
nec2 = 0
for label, combo, whys in pess_cases:
    io2 = IOTC(LockedCache(K=len(combo)))
    for k, ((n, W), p) in enumerate(combo):
        f = Contract(k + 1, k, k, {"min_throughput": (n, W)}, priority=p, rate=(n, W))
        f.cid = k; f.granted = {"min_throughput": (n, W)}; f.conditions = {"min_throughput": ()}; f.state = "ACTIVE"
        io2.contracts[k] = f
    H = 1
    for (n, W), _ in combo: H = H * W // math.gcd(H, W)
    cyc = 4 * H if 4 * H >= 64 else H * math.ceil(64 / H)
    v, ne = per_window(io2, cyc)
    nec2 += v
    out.append(f"{'NECESSARY (per-window adversary)' if v else 'NOT SHOWN NECESSARY'} {label} {combo} {whys} ({ne} environments)")
line = f"refusals not shown necessary by constant offsets: {len(pess_cases)}; shown necessary by per-window offsets: {nec2}; still not shown: {len(pess_cases) - nec2}"
print(line); out.insert(2, line)
open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results", "admission_exhaustive.txt"), "w").write("\n".join(out) + "\n")
