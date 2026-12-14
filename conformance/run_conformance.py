#!/usr/bin/env python3
"""RV-IOTC v0.3 conformance suite. Falsification tests in simulation on the two implementation
models and on the fence rule: a PASS means that no counterexample was found, not that a bound
is proven. Run: python3 conformance/run_conformance.py   (exit code 1 on failure)"""
import os, random, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "models"))
from iotc_models import IOTC, Contract, CreditPipeline, LockedCache, KINDS, CONDITIONS, HOLDING
from fence_rule import fence_plan

R = []
def check(tid, name, cond, detail=""):
    R.append((tid, name, bool(cond), detail))
    print(f"{'PASS' if cond else 'FAIL'} {tid} {name}" + (f"  ({detail})" if detail else ""))

def all8(sd, **over):
    w = {"verdict_latency": 100, "admission_wait": 1000, "transmission": 100, "availability": 1000,
         "min_throughput": (1, 1000), "sync_bound": 1000, "revoke_commit": 100, "revoke_drain": 100}
    w.update(over)
    return Contract(sd, sd, sd, w)

def worse(k, v, g):
    return (v[0] * g[1] < g[0] * v[1]) if k == "min_throughput" else (v > g)

# ---------------- C1 to C3: discovery, refusals, reservation ----------------
for B in (CreditPipeline(), LockedCache()):
    t = B.name[0]
    io = IOTC(B); caps = io.discover()
    check(f"C1{t}", f"{B.name}: discovery: known kinds, conditions per kind, reference clock",
          all(k in KINDS for k in caps["kinds"]) and all(k in caps["conditions"] for k in caps["kinds"])
          and "f_min_mhz" in caps["clock"])
    _, why = io.request(Contract(1, 1, 1, {"verdict_latency": 0}, rate=(1, 10)))
    check(f"C2{t}", f"{B.name}: a bound below the capability is refused with its reason", why.startswith("BOUND_TOO_LOW"), why)
    io = IOTC(B)
    ids = [io.request(Contract(s, s, s, {"verdict_latency": 100}, rate=(1, 50))) for s in range(1, B.K + 2)]
    check(f"C2{t}", f"{B.name}: one contract more than the classes: refused", ids[-1][1] == "NO_CLASS", ids[-1][1])

# ---------------- C12: defect A (retroactive admission), now refused ----------------
io = IOTC(LockedCache(K=2))
a, wa = io.request(Contract(1, 1, 1, {"admission_wait": 4, "_entries": 8}, priority=0)); io.activate(a)
b, wb = io.request(Contract(2, 2, 2, {"admission_wait": 4, "_entries": 8}, priority=1))
check("C12", "defect A: contract without declared rate gets no fixed-priority admission bound",
      wa.startswith("NEEDS_RATE"), wa)
io = IOTC(LockedCache(K=2))
a, wa = io.request(Contract(1, 1, 1, {"admission_wait": 4, "_entries": 8}, priority=0, rate=(1, 8))); io.activate(a)
b, wb = io.request(Contract(2, 2, 2, {"admission_wait": 4, "_entries": 8}, priority=1, rate=(4, 8)))
check("C12", "defect A: a higher-priority contract whose rate would break A's bound is refused (PRESERVE)",
      wa == "" and wb.startswith("PRESERVE"), f"A '{wa}', B rate 4/8: '{wb}'")
b, wb = io.request(Contract(2, 2, 2, {"admission_wait": 4, "_entries": 8}, priority=1, rate=(1, 8)))
check("C12", "defect A: with rate 1/8, B leaves A within its bound and is admitted", wb == "", wb)
if wb == "": io.activate(b)
act = io.run(cycles=6000, seed=1, env={"rate": 1.0})
bad = [(c.sdid, k, c.observed.get(k), g) for c in act for k, g in c.granted.items()
       if c.observed.get(k) is not None and worse(k, c.observed[k], g)]
check("C12", "defect A scenario, continuous traffic: no admitted bound broken",
      not bad, str(bad) if bad else ", ".join(f"SD{c.sdid} wait {c.observed['admission_wait']}/{c.granted.get('admission_wait')}" for c in act))
# the v0.1 behaviour (no policing, no preservation) does starve A: kept as a reference
io0 = IOTC(LockedCache(K=2))
x, _ = io0.request(Contract(1, 1, 1, {"verdict_latency": 10, "_entries": 8}, priority=0, rate=(1, 8))); io0.activate(x)
y, _ = io0.request(Contract(2, 2, 2, {"verdict_latency": 10, "_entries": 8}, priority=1, rate=(1, 8))); io0.activate(y)
act = io0.run(cycles=3000, seed=1, env={"rate": 1.0, "no_policing": True})
starved = [c for c in act if c.sdid == 1][0].observed["admission_wait"]
check("C17", "monitor: the age of a starved request is measured (v0.1 policy, no policing)", starved > 1000, f"SD1 waits {starved}")

# ---------------- C13: defect B (resources reused before release and drain) ----------------
io = IOTC(CreditPipeline(K=1))
c1, _ = io.request(Contract(1, 1, 1, {"verdict_latency": 8})); io.activate(c1)
io.run(cycles=2000, seed=1, env={"extra_lat": 3})
check("C13", "defect B: the faulty contract is VIOLATED", io.contracts[c1].state == "VIOLATED")
c2, w2 = io.request(Contract(2, 2, 2, {"verdict_latency": 8}))
check("C13", "defect B: a new contract is refused while the violated one holds the class", w2 == "NO_CLASS", w2)
io.release(c1)
c3, w3 = io.request(Contract(3, 3, 3, {"verdict_latency": 8}))
check("C13", "defect B: still refused while the released contract drains (RELEASING)",
      io.contracts[c1].state == "RELEASING" and w3 == "NO_CLASS", f"{io.contracts[c1].state} {w3}")
io.drained(c1)
c4, w4 = io.request(Contract(4, 4, 4, {"verdict_latency": 8}))
check("C13", "defect B: accepted once the drain is over", w4 == "" and io.contracts[c1].state == "RELEASED", w4)

# ---------------- C14: the eight guarantees of model A ----------------
io = IOTC(CreditPipeline())
c1, w1 = io.request(all8(1)); c2, w2 = io.request(all8(2))
io.activate(c1); io.activate(c2)
seen = {k: [] for k in KINDS}; bad = []
for seed in range(1, 6):
    for c in (c1, c2): io.contracts[c].state = "ACTIVE"; io.contracts[c].events = []
    act = io.run(cycles=6000, seed=seed, env={"bus": "global", "ports_per_class": 2, "rate": 1.0,
                                             "sync_at": {1000: (0, True), 3000: (1, False)},
                                             "revoke_at": {2000: 0, 4500: 1}})
    for c in act:
        b = io.b.bounds(c, act)
        for k in KINDS:
            v = c.observed.get(k)
            if v is None: continue
            seen[k].append(v)
            if worse(k, v, b[k][0]): bad.append((c.sdid, k, v, b[k][0]))
check("C14", "model A: the eight guarantees, observed within the declared bounds (5 seeds)", not bad and all(seen[k] for k in KINDS),
      str(bad[:3]) if bad else "; ".join(f"{k} max {max(seen[k])}" if k != "min_throughput" else f"{k} min {min(seen[k])}" for k in KINDS))

# ---------------- C8: violations with their cause ----------------
for c in (c1, c2): io.contracts[c].state = "ACTIVE"; io.contracts[c].events = []
act = io.run(cycles=3000, seed=1, env={"bus": "critonly", "hold_nc": True})
ev = [e for c in act for e in c.events]
check("C8", "bus availability broken: VIOLATED with cause CONDITION:BUS_GLOBAL",
      any(e[0] == "VIOLATED" and "BUS_GLOBAL" in e[4] for e in ev), str(ev[:1]))
for c in (c1, c2): io.contracts[c].state = "ACTIVE"; io.contracts[c].events = []
for c in (c1, c2): io.contracts[c].granted["sync_bound"] = io.b.bounds(io.contracts[c], [io.contracts[c1], io.contracts[c2]])["sync_bound"][0]
act = io.run(cycles=3000, seed=1, env={"bus": "global", "sync_at": {500: (0, False)}, "mem_block": True})
ev = [e for c in act for e in c.events]
check("C8", "table memory blocked: sync bound VIOLATED with cause CONDITION:MEM_READ_BOUNDED",
      any(e[0] == "VIOLATED" and e[1] == "sync_bound" and "MEM_READ_BOUNDED" in e[4] for e in ev), str(ev[:1]))
for c in (c1, c2): io.contracts[c].state = "ACTIVE"; io.contracts[c].events = []
for c in (c1, c2): io.contracts[c].granted["verdict_latency"] = io.b.L
act = io.run(cycles=3000, seed=1, env={"bus": "global", "extra_lat": 3})
ev = [e for c in act for e in c.events]
check("C8", "injected latency fault: VIOLATED with cause BOUND", any(e[0] == "VIOLATED" and e[4] == "BOUND" for e in ev), str(ev[:1]))

# ---------------- C15: RATE_RESPECTED, policing protects the others ----------------
io = IOTC(LockedCache(K=2))
hi, _ = io.request(Contract(1, 1, 1, {"admission_wait": 10, "_entries": 8}, priority=1, rate=(1, 6))); io.activate(hi)
lo, wl = io.request(Contract(2, 2, 2, {"admission_wait": 10, "_entries": 8}, priority=0, rate=(1, 6))); io.activate(lo)
act = io.run(cycles=6000, seed=2, env={"rate": 1.0, "overrate": {hi: True}})
low = [c for c in act if c.sdid == 2][0]; high = [c for c in act if c.sdid == 1][0]
check("C15", "a contract over its rate is policed: the lower-priority contract keeps its bound",
      wl == "" and low.state == "ACTIVE" and low.observed["admission_wait"] <= low.granted["admission_wait"],
      f"low wait {low.observed['admission_wait']}/{low.granted.get('admission_wait')}, high state {high.state}")

# ---------------- C16: preservation over random admission sequences ----------------
viol = 0; tried = 0
for seed in range(1, 301):
    rnd = random.Random(seed)
    B = rnd.choice([CreditPipeline(K=3), LockedCache(K=4)])
    io = IOTC(B)
    for i in range(6):
        if isinstance(B, LockedCache):
            c = Contract(i, i, i, {"admission_wait": rnd.choice([4, 8, 16, 32, 64]), "_entries": 8},
                         priority=rnd.randrange(3), rate=(1, rnd.choice([4, 8, 16, 32])))
        else:
            c = Contract(i, i, i, {"admission_wait": rnd.choice([60, 120, 200, 400])})
        cid, why = io.request(c); tried += 1
        if why == "": io.activate(cid)
        if rnd.random() < 0.2 and io.held():
            x = rnd.choice(io.held()); io.release(x.cid); io.drained(x.cid)
        for x in io.held():
            xb = B.bounds(x, io.held())
            for k, g in x.granted.items():
                if k not in xb or worse(k, xb[k][0], g): viol += 1
check("C16", "preservation: after every admission, every held contract still meets its granted bounds (300 random sequences)",
      viol == 0, f"{tried} requests, {viol} broken")

# ---------------- C18: clock ----------------
io = IOTC(CreditPipeline()); c, _ = io.request(all8(1)); io.activate(c)
io.clock_change(400)
check("C18", "a frequency change outside the declared range suspends the contracts (cause CLOCK)",
      io.contracts[c].state == "SUSPENDED" and ("SUSPENDED", "CLOCK") in io.contracts[c].events)
_, w0 = io.request(all8(2))
check("C18", "v0.3: no reservation while the clock is out of range", w0 == "CLOCK", w0)
io.clock_change(800)
_, w = io.request(all8(3))
check("C18", "a suspended contract keeps its class (K=2: the second contract fits, a third does not)",
      w == "" and len(io.held()) == 2 and io.request(all8(4))[1] == "NO_CLASS", w)

# ---------------- C10: release ----------------
io = IOTC(CreditPipeline()); c, _ = io.request(all8(1)); io.activate(c)
check("C10", "release, then a second release is refused", io.release(c) == "" and io.release(c) == "BAD_STATE")


# ---------------- C19 to C23 (v0.3): throughput admission, defect C ----------------
def sat_run(io, cycles=4000):
    return {c.cid: c for c in io.run(cycles=cycles, seed=3, env={"rate": 1.0})}
io = IOTC(LockedCache(K=2))
a, wa = io.request(Contract(1, 1, 1, {"min_throughput": (3, 4)}, priority=1, rate=(3, 4))); io.activate(a)
b, wb = io.request(Contract(2, 2, 2, {"min_throughput": (3, 4)}, priority=0, rate=(3, 4)))
check("C19", "defect C: second (3,4) contract refused on a one-request-per-cycle component", wa == "" and wb == "CAPACITY", f"A '{wa}', B '{wb}'")
r = sat_run(io)
check("C19", "defect C: the admitted contract keeps (3,4) under saturated traffic", r[a].state == "ACTIVE" and r[a].observed["min_throughput"] == (3, 4), str(r[a].observed.get("min_throughput")))
# utilization 1, yet no window of B can get 2 cycles: the sum of rates is not sufficient
io = IOTC(LockedCache(K=2))
a, wa = io.request(Contract(1, 1, 1, {"min_throughput": (3, 6)}, priority=1, rate=(3, 6))); io.activate(a)
b, wb = io.request(Contract(2, 2, 2, {"min_throughput": (2, 4)}, priority=0, rate=(2, 4)))
check("C20", "rates summing to the capacity (3/6 + 2/4) but infeasible per window: refused (THROUGHPUT)", wb == "THROUGHPUT", wb)
# the same pair forced in (admission bypassed) does violate: the refusal is not over-cautious here
io2 = IOTC(LockedCache(K=2))
a2, _ = io2.request(Contract(1, 1, 1, {"min_throughput": (3, 6)}, priority=1, rate=(3, 6))); io2.activate(a2)
cB = Contract(2, 2, 2, {"min_throughput": (2, 4)}, priority=0, rate=(2, 4)); cB.cid = 99
cB.granted = {"min_throughput": (2, 4)}; cB.conditions = {"min_throughput": ("RATE_RESPECTED",)}; cB.state = "ACTIVE"
io2.contracts[99] = cB
r = sat_run(io2)
check("C20", "the same pair admitted by force: B observed below (2,4), so the refusal is necessary", r[99].state == "VIOLATED", str(r[99].observed.get("min_throughput")))
# burst: a higher-priority bucket of 4 at the start of each window of 8
io = IOTC(LockedCache(K=2))
a, _ = io.request(Contract(1, 1, 1, {"min_throughput": (4, 8)}, priority=1, rate=(4, 8))); io.activate(a)
_, wb = io.request(Contract(2, 2, 2, {"min_throughput": (2, 4)}, priority=0, rate=(2, 4)))
check("C21", "burst: (4,8) above (2,4) leaves no cycle in the first half-window: refused", wb == "THROUGHPUT", wb)
_, wb2 = io.request(Contract(3, 3, 3, {"min_throughput": (4, 8)}, priority=0, rate=(4, 8)))
check("C21", "burst: (4,8) below (4,8), same window: admitted", wb2 == "", wb2)
# impossible or malformed requests
io = IOTC(LockedCache(K=4))
whys = [io.request(Contract(1, 1, 1, {"min_throughput": (5, 4)}, rate=(5, 4)))[1],
        io.request(Contract(2, 2, 2, {"min_throughput": (0, 4)}, rate=(1, 4)))[1],
        io.request(Contract(3, 3, 3, {"min_throughput": (1, 4)}, rate=(1, 0)))[1],
        io.request(Contract(4, 4, 4, {"min_throughput": (1, 8)}, rate=(1, 4)))[1],
        io.request(Contract(5, 5, 5, {"verdict_latency": -1}))[1],
        io.request(Contract(6, 6, 6, {"bogus": 3}))[1]]
check("C22", "impossible rate, bad operands, window mismatch, negative bound, unknown kind: refused with their reasons",
      whys == ["IMPOSSIBLE_RATE", "BAD_OPERAND:min_throughput", "BAD_OPERAND:rate", "THROUGHPUT_WINDOW",
               "BAD_OPERAND:verdict_latency", "KIND_NOT_SUPPORTED:bogus"], str(whys))
# soundness and pessimism over random contract sets
rnd = random.Random(7); n_adm = n_bad = n_ref = n_ref_ok = 0
for trial in range(250):
    io = IOTC(LockedCache(K=3)); cs = []
    for k in range(3):
        W = rnd.choice([2, 3, 4, 6, 8]); n = rnd.randint(1, W)
        c = Contract(k + 1, k, k, {"min_throughput": (n, W)}, priority=rnd.randint(0, 2), rate=(n, W))
        cid, why = io.request(c)
        if why == "": io.activate(cid); cs.append(c)
        elif why in ("THROUGHPUT", "CAPACITY"): n_ref += 1
    if not cs: continue
    r = sat_run(io, 2000)
    n_adm += len(cs); n_bad += sum(1 for c in cs if r[c.cid].state == "VIOLATED")
check("C23", "soundness: 250 random sets, saturated traffic: no admitted throughput contract violated",
      n_bad == 0 and n_adm > 100, f"{n_adm} admitted, {n_bad} violated, {n_ref} refused")

# ---------------- C24, C25 (v0.3): clock state, defect D ----------------
s2 = IOTC(CreditPipeline())
cid, why = s2.request(Contract(1, 0, 0, {"verdict_latency": 8}))
s2.clock_change(100)
ra = s2.activate(cid)
check("C24", "defect D: activation refused while the clock is out of range, contract stays RESERVED",
      why == "" and ra == "CLOCK" and s2.contracts[cid].state == "RESERVED", f"activate '{ra}', {s2.contracts[cid].state}")
s2.clock_change(800)
check("C24", "defect D: activation accepted once the clock is back in range", s2.activate(cid) == "" and s2.contracts[cid].state == "ACTIVE")
io = IOTC(CreditPipeline()); c, _ = io.request(all8(1)); io.activate(c)
sus = io.clock_change(300)
check("C25", "clock out of range: ACTIVE suspended, RESUME refused while out of range", sus == [c] and io.resume(c) == "CLOCK")
io.clock_change(600)
check("C25", "clock back in range: RESUME re-checks the bounds and reactivates", io.resume(c) == "" and io.contracts[c].state == "ACTIVE")
io = IOTC(CreditPipeline()); c, _ = io.request(Contract(1, 1, 1, {"verdict_latency": 8})); io.activate(c)
io.clock_change(2000); io.contracts[c].state = "ACTIVE"   # forced: an ACTIVE contract under a bad clock
act = io.run(cycles=2000, seed=1, env={"bus": "global", "extra_lat": 3})
ev = [e for e in io.contracts[c].events if e[0] == "VIOLATED"]
check("C25", "a violation while the clock is out of range is attributed to CLOCK_STABLE", any("CLOCK_STABLE" in e[4] for e in ev), str(ev[:1]))

# ---------------- C26 (v0.3): LockedCache sync_bound and revoke_commit measured ----------------
def lc_pair():
    io = IOTC(LockedCache(LW=40, K=2))
    a, _ = io.request(Contract(1, 1, 1, {"sync_bound": 320, "revoke_commit": 40, "_entries": 8})); io.activate(a)
    b, _ = io.request(Contract(2, 2, 2, {"sync_bound": 160, "revoke_commit": 40, "_entries": 4})); io.activate(b)
    return io, a, b
io, a, b = lc_pair()
r = {c.cid: c for c in io.run(cycles=3000, seed=1, env={"rate": 0.3, "ops": [(100, "sync", a), (600, "revoke", b), (900, "sync", b), (1400, "revoke", a)]})}
check("C26", "model B: sync_bound and revoke_commit measured and within their bounds",
      r[a].state == "ACTIVE" and r[b].state == "ACTIVE" and r[a].observed["sync_bound"] == 320 and r[b].observed["revoke_commit"] == 40,
      f"A {r[a].observed.get('sync_bound')}/{r[a].observed.get('revoke_commit')}, B {r[b].observed.get('sync_bound')}/{r[b].observed.get('revoke_commit')}")
io, a, b = lc_pair()
r = {c.cid: c for c in io.run(cycles=3000, seed=1, env={"rate": 0.3, "ops": [(100, "sync", a)], "mem_block_window": (150, 900)})}
ev = [e for e in r[a].events if e[0] == "VIOLATED"]
check("C26", "model B: memory blocked during a sync: VIOLATED, cause CONDITION:MEM_READ_BOUNDED", any(e[1] == "sync_bound" and "MEM_READ_BOUNDED" in e[4] for e in ev), str(ev[:1]))
io, a, b = lc_pair()
r = {c.cid: c for c in io.run(cycles=3000, seed=1, env={"rate": 0.3, "ops": [(100, "revoke", b)], "extra_lat": 5})}
ev = [e for e in r[b].events if e[0] == "VIOLATED"]
check("C26", "model B: slower walk without broken condition: revoke_commit VIOLATED, cause BOUND", any(e[1] == "revoke_commit" and e[4] == "BOUND" for e in ev), str(ev[:1]))
io, a, b = lc_pair()
r = {c.cid: c for c in io.run(cycles=3000, seed=1, env={"rate": 0.3, "ops": [(100, "sync", a), (110, "revoke", b)]})}
ev = [e for e in r[b].events if e[0] == "VIOLATED"]
check("C26", "model B: revocation issued during another contract's sync: cause CONDITION:ONE_SYNC_AT_A_TIME", any(e[1] == "revoke_commit" and "ONE_SYNC_AT_A_TIME" in e[4] for e in ev), str(ev[:1]))
io, a, b = lc_pair()
r = {c.cid: c for c in io.run(cycles=1000, seed=1, env={"rate": 0.3, "ops": [(100, "sync", a)], "mem_block_window": (150, 10000)})}
check("C26", "model B: a sync still blocked at the end of the run is measured by its age", r[a].observed["sync_bound"] >= 850, str(r[a].observed["sync_bound"]))

# ---------------- C27 (v0.3): resources being released still count ----------------
io = IOTC(LockedCache(K=3))
a, _ = io.request(Contract(1, 1, 1, {"min_throughput": (3, 4)}, priority=1, rate=(3, 4))); io.activate(a)
io.contracts[a].inflight = 2; io.release(a)
_, w1 = io.request(Contract(2, 2, 2, {"min_throughput": (2, 4)}, priority=0, rate=(2, 4)))
io.drained(a)
_, w2 = io.request(Contract(3, 3, 3, {"min_throughput": (2, 4)}, priority=0, rate=(2, 4)))
check("C27", "a RELEASING contract still counts in the capacity; its rate is free once drained",
      io.contracts[a].state == "RELEASED" and w1 == "CAPACITY" and w2 == "", f"while releasing '{w1}', after '{w2}'")

# ---------------- C28 (v0.3): the per-window analysis is reached by an arrival pattern ----------------
io = IOTC(LockedCache(K=3))
h1, _ = io.request(Contract(1, 1, 1, {"min_throughput": (1, 3)}, rate=(1, 3))); io.activate(h1)
h2, _ = io.request(Contract(2, 2, 2, {"min_throughput": (1, 3)}, rate=(1, 3))); io.activate(h2)
_, wv = io.request(Contract(3, 3, 3, {"min_throughput": (1, 4)}, rate=(1, 4)))
check("C28", "utilization 2/3 + 1/4 < 1, yet (1,4) after two (1,3) of equal priority is refused (THROUGHPUT)", wv == "THROUGHPUT", wv)
v = Contract(3, 3, 3, {"min_throughput": (1, 4)}, rate=(1, 4)); v.cid = 9; v.state = "ACTIVE"
v.granted = {"min_throughput": (1, 4)}; v.conditions = {"min_throughput": ()}; io.contracts[9] = v
r = {c.cid: c for c in io.run(cycles=48, seed=1, env={"rate": 1.0, "late": {h1: (0, 1, 0, 0), h2: (0, 2, 1, 0)}})}
check("C28", "forced in, the window [4, 8) of the (1,4) contract is fully taken by the two (1,3) contracts (offsets 1,0 and 2,1)",
      r[9].state == "VIOLATED" and r[9].observed["min_throughput"] == (0, 4), str(r[9].observed.get("min_throughput")))

# ---------------- C11: local or global fence ----------------
cases = [
    ({"kind": "mpt", "sdids": {1}}, ("local", {1})),
    ({"kind": "sdcl_move", "old": {1}, "new": {2}}, ("local", {1})),
    ({"kind": "page_shared", "sdids": {1, 2}}, ("local", {1, 2})),
    ({"kind": "mode"}, ("global", None)),
    ({"kind": "root_ppn", "sdids": {1}}, ("global", None)),
    ({"kind": "sdcl_move", "old": None, "new": {2}}, ("global", None)),
]
for ch, want in cases:
    got = fence_plan([ch])
    check("C11", f"fence plan {ch}", (got["fence"], got.get("sdids")) == want, str(got))

fails = [r for r in R if not r[2]]
print(f"{len(R) - len(fails)}/{len(R)} conformance checks passed")
sys.exit(1 if fails else 0)
