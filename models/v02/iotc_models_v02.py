#!/usr/bin/env python3
"""RV-IOTC v0.2: reference model of the contract interface and two implementation models.

Changes from v0.1 (defects reproduced by an independent review):
  A. Admission was not preserving: a later contract could break the admission-wait bound of
     an earlier one (LockedCache, fixed priority). Admission now re-evaluates every contract
     that holds resources against the new set and refuses the newcomer (PRESERVE) if any
     granted bound would no longer hold. Fixed-priority bounds use a response-time analysis
     that needs the declared rate of every contract of equal or higher priority
     (RATE_RESPECTED, defined below), and the component polices those rates.
  B. Resources were counted only for RESERVED and ACTIVE contracts. Every state that holds
     resources now counts: RESERVED, ACTIVE, VIOLATED, SUSPENDED, RELEASING. RELEASE goes
     through RELEASING (drain of the in-flight requests of the contract) before RELEASED.
  Monitoring: both models measure the age of every waiting request, not only completed ones.

RATE_RESPECTED (per contract): the contract declares (n, W). The component admits at most n
requests of the contract in any window [kW, (k+1)W) of its reference clock (token bucket of
size n refilled at each window start). A request beyond the budget waits for the next window:
that wait is not covered by the contract's own admission bound (the contract broke its rate,
cause RATE), and it does not delay any other contract (policing).

Time: every bound is in cycles of the component reference clock, declared in the capabilities
with its frequency range [f_min, f_max]. A bound in nanoseconds is bound_cycles / f_min. A
frequency change outside the declared range, or any clock-domain change of the reference clock,
is a global reconfiguration: active contracts go to SUSPENDED (cause CLOCK).

The bounds a backend declares are formulas of its parameters; the conformance suite tries to
falsify them in simulation. Passing it does not prove them.
"""
import math, random
from dataclasses import dataclass, field

KINDS = ("verdict_latency", "admission_wait", "transmission", "availability", "min_throughput",
         "sync_bound", "revoke_commit", "revoke_drain")
CONDITIONS = ("BUS_GLOBAL", "BUS_PERDOM", "BUS_CRITONLY", "BUS_NONE", "MEM_READ_BOUNDED",
              "ABORT_PORT_BOUNDED", "DRAIN_BOUNDED", "RATE_RESPECTED", "NO_GLOBAL_RECONFIG",
              "CLOCK_STABLE", "LOCKED_ENTRIES_FIT", "ONE_SYNC_AT_A_TIME")
HOLDING = ("RESERVED", "ACTIVE", "VIOLATED", "SUSPENDED", "RELEASING")
STATES = ("REQUESTED",) + HOLDING + ("RELEASED", "REJECTED")


@dataclass
class Contract:
    sdid: int
    rcid: int                      # CBQRI resource control ID
    mcid: int                      # CBQRI monitoring counter ID
    want: dict                     # kind -> requested bound; min_throughput -> (n, W)
    priority: int = 0
    rate: tuple = None             # declared (n, W): RATE_RESPECTED
    state: str = "REQUESTED"
    granted: dict = field(default_factory=dict)
    conditions: dict = field(default_factory=dict)   # kind -> tuple of conditions
    cid: int = -1
    observed: dict = field(default_factory=dict)
    events: list = field(default_factory=list)
    inflight: int = 0


def rta(hp_rates, own_service=1, limit=1_000_000):
    """Fixed-priority wait of one request with one acceptance per cycle: smallest w with
    w >= own_service + sum_j (ceil(w / W_j) + 1) * n_j  (the +1 covers a full bucket just
    before a window boundary). None if no such w below the limit."""
    w = own_service
    while w < limit:
        nw = own_service + sum((math.ceil(w / W) + 1) * n for n, W in hp_rates)
        if nw == w:
            return w
        w = nw
    return None


class Backend:
    name = "abstract"
    clock = {"f_min_mhz": 500, "f_max_mhz": 1000}
    def capabilities(self): raise NotImplementedError
    def resources_ok(self, held): raise NotImplementedError
    def bounds(self, c, held): raise NotImplementedError       # kind -> (bound, conditions) or None
    def simulate(self, contracts, cycles, seed, env): raise NotImplementedError


class CreditPipeline(Backend):
    """Model A: per contract a class with CS credits reserved at acceptance, check pipeline of
    fixed length L that never stalls, two-level round robin at the input, round robin between
    classes at the output (non-critical last), one presented transaction held until handshake,
    one derivation engine for synchronisations (DMAX = READS * MEMLAT), deny overlay during a
    fast revocation until the rebuild ends."""
    name = "A-credit-pipeline"
    def __init__(self, L=8, CS=2, K=2, BSTALL=1, RMAX=4, READS=12, MEMLAT=4):
        self.L, self.CS, self.K, self.BSTALL, self.RMAX = L, CS, K, BSTALL, RMAX
        self.READS, self.MEMLAT = READS, MEMLAT
        self.DMAX = READS * MEMLAT
    def tx(self):
        return (self.BSTALL + 1) * (self.K * self.CS + 1)
    def capabilities(self):
        return {"backend": self.name, "classes": self.K, "kinds": list(KINDS), "clock": self.clock,
                "conditions": {k: self.bounds(Contract(0, 0, 0, {}), [Contract(0, 0, 0, {})])[k][1] for k in KINDS}}
    def resources_ok(self, held):
        return (len(held) <= self.K), "NO_CLASS"
    def bounds(self, c, held):
        L, R, n = self.L, self.RMAX, max(1, len(held))
        tx = self.tx()
        return {
            "verdict_latency": (L, ()),
            "transmission": (tx, ("BUS_GLOBAL",)),
            # credit back within L + tx + R; at most one turn of each other held class per credit
            "admission_wait": (2 * (L + tx + R) * n + self.K, ("BUS_GLOBAL",)),
            "availability": (self.DMAX + L + 1, ("MEM_READ_BOUNDED", "ONE_SYNC_AT_A_TIME")),
            "min_throughput": ((self.CS, L + tx + R), ("BUS_GLOBAL",)),
            "sync_bound": (self.DMAX + L, ("MEM_READ_BOUNDED",)),
            "revoke_commit": (L + 1, ()),
            "revoke_drain": (tx + R, ("BUS_GLOBAL", "DRAIN_BOUNDED")),
        }
    def simulate(self, contracts, cycles=20000, seed=1, env=None):
        env = env or {}
        rnd = random.Random(seed)
        K, L, CS = self.K, self.L, self.CS
        cls = {c.cid: i for i, c in enumerate(contracts)}
        ports = [c.cid for c in contracts for _ in range(env.get("ports_per_class", 1))]
        pend = [None] * len(ports)
        res = [0] * K; pipe = [[] for _ in range(K)]; outq = [[] for _ in range(K)]; nc_q = []
        bus = []                                  # (class, completion, tag)
        rrk, rrp = 0, [0] * K
        obs = {c.cid: {"verdict_latency": 0, "admission_wait": 0, "transmission": 0, "availability": 0,
                       "min_throughput": None, "sync_bound": 0, "revoke_commit": 0, "revoke_drain": 0}
               for c in contracts}
        breach = {c.cid: set() for c in contracts}
        acc_times = {c.cid: [] for c in contracts}
        stall, presented = 0, None
        sync = None          # (class, start, end, fast)
        overlay = {}         # class -> start of the deny window
        revoke = None        # (class, t0, last_old_verdict, drained_at)
        old_tag_inflight = {}
        sync_at = dict(env.get("sync_at", {}))
        revoke_at = dict(env.get("revoke_at", {}))
        for t in range(cycles):
            # synchronisation (exact or fast with deny overlay), one at a time
            if t in sync_at and sync is None:
                k, fast = sync_at[t]
                if k < len(contracts):
                    dur = sum(1 + rnd.randrange(self.MEMLAT) for _ in range(self.READS))
                    if env.get("mem_block"):
                        dur += 500; breach[contracts[k].cid].add("MEM_READ_BOUNDED")
                    sync = (k, t, t + dur + L, fast)
                    if fast: overlay[k] = t
            if sync and t >= sync[2]:
                k = sync[0]; o = obs[contracts[k].cid]
                o["sync_bound"] = max(o["sync_bound"], t - sync[1])
                if sync[3]:
                    o["availability"] = max(o["availability"], t - overlay.pop(k))
                sync = None
            if sync and sync[3]:                    # deny window still open: age it
                k = sync[0]; o = obs[contracts[k].cid]
                o["availability"] = max(o["availability"], t - overlay[k])
                o["sync_bound"] = max(o["sync_bound"], t - sync[1])
            elif sync:
                o = obs[contracts[sync[0]].cid]; o["sync_bound"] = max(o["sync_bound"], t - sync[1])
            if t in revoke_at and revoke is None:
                k = revoke_at[t]
                if k < len(contracts):
                    revoke = [k, t, t, None]
            # arrivals
            for i in range(len(ports)):
                if pend[i] is None and rnd.random() < env.get("rate", 0.6):
                    pend[i] = t
            if rnd.random() < env.get("nc_rate", 0.8):
                nc_q.append(t)
            # input: two-level round robin
            acc = None
            for j in range(K):
                k = (rrk + j) % K
                if k >= len(contracts) or res[k] + len([b for b in bus if b[0] == k]) >= CS:
                    continue
                cand = [i for i in range(len(ports)) if pend[i] is not None and cls[ports[i]] == k]
                if cand:
                    cand.sort(key=lambda i: (i - rrp[k]) % len(ports))
                    acc = cand[0]; rrk = (k + 1) % K; rrp[k] = (acc + 1) % len(ports); break
            if acc is not None:
                k = cls[ports[acc]]; o = obs[ports[acc]]
                o["admission_wait"] = max(o["admission_wait"], t - pend[acc])
                pipe[k].append([t, t + L + env.get("extra_lat", 0)]); res[k] += 1; pend[acc] = None
                acc_times[ports[acc]].append(t)
            # verdicts (overlay and revocation are applied at the verdict)
            for k in range(K):
                for p in [p for p in pipe[k] if p[1] == t]:
                    pipe[k].remove(p)
                    o = obs[contracts[k].cid]
                    o["verdict_latency"] = max(o["verdict_latency"], t - p[0])
                    old_right = revoke is None or revoke[0] != k
                    if revoke and revoke[0] == k and p[0] < revoke[1]:
                        old_right = False         # re-checked at the verdict: new right applies
                    outq[k].append([t, k, "old" if (revoke and revoke[0] == k and old_right) else "x"])
            # output port
            if presented is None:
                for kk in range(K):
                    k = (t + kk) % K if env.get("out_rr", True) else kk
                    if outq[k]:
                        presented = ("C", k, outq[k].pop(0)); break
                if presented is None and nc_q:
                    presented = ("U", -1, [nc_q.pop(0), -1, ""])
            if presented is not None:
                mode = env.get("bus", "global")
                ready = rnd.random() < 0.6
                if mode == "global" and stall >= self.BSTALL: ready = True
                if mode == "critonly" and presented[0] == "U" and env.get("hold_nc", False): ready = False
                if mode == "critonly" and presented[0] == "C" and stall >= self.BSTALL: ready = True
                if not ready:
                    stall += 1
                    if stall > self.BSTALL:
                        for c in contracts: breach[c.cid].add("BUS_GLOBAL")
                else:
                    if presented[0] == "C":
                        k = presented[1]; o = obs[contracts[k].cid]
                        o["transmission"] = max(o["transmission"], t - presented[2][0])
                        res[k] -= 1
                        tag = "pre" if (revoke and revoke[0] == k) else ""
                        bus.append((k, t + 1 + rnd.randrange(self.RMAX), tag))
                    presented, stall = None, 0
            bus = [b for b in bus if b[1] > t]
            # revocation: commit as soon as no verdict can use the old right; drain of what is in flight
            if revoke:
                k = revoke[0]; o = obs[contracts[k].cid]
                o["revoke_commit"] = max(o["revoke_commit"], 1)   # applied at the next verdict
                left = any(b[0] == k for b in bus) or any(q for q in outq[k]) or \
                       (presented is not None and presented[0] == "C" and presented[1] == k)
                o["revoke_drain"] = max(o["revoke_drain"], t - revoke[1])
                if not left:
                    revoke = None
            # monitor: ages of everything that waits
            for i in range(len(ports)):
                if pend[i] is not None:
                    o = obs[ports[i]]; o["admission_wait"] = max(o["admission_wait"], t - pend[i])
            for k in range(K):
                for q in outq[k]:
                    o = obs[contracts[k].cid]; o["transmission"] = max(o["transmission"], t - q[0])
            if presented is not None and presented[0] == "C":
                o = obs[contracts[presented[1]].cid]; o["transmission"] = max(o["transmission"], t - presented[2][0])
        # minimum acceptances per window, after a warm-up, for saturated contracts
        for c in contracts:
            n, W = self.bounds(c, contracts)["min_throughput"][0]
            ts = acc_times[c.cid]
            if env.get("rate", 0.6) >= 1.0 and ts:
                lo = 200
                worst = min(sum(1 for x in ts if s <= x < s + W) for s in range(lo, cycles - W, 7))
                obs[c.cid]["min_throughput"] = (worst, W)
        return obs, breach


class LockedCache(Backend):
    """Model B: MPT cache with the entries of contracted domains locked, one acceptance per
    cycle, fixed priority between contracts (equal priority: order of admission), token-bucket
    policing of the declared rates."""
    name = "B-locked-cache"
    def __init__(self, LH=3, LW=40, C=64, K=4):
        self.LH, self.LW, self.C, self.K = LH, LW, C, K
    def capabilities(self):
        return {"backend": self.name, "classes": self.K, "clock": self.clock,
                "kinds": ["verdict_latency", "admission_wait", "min_throughput", "sync_bound", "revoke_commit"],
                "conditions": {"verdict_latency": ("LOCKED_ENTRIES_FIT",), "admission_wait": ("RATE_RESPECTED",),
                               "min_throughput": ("RATE_RESPECTED",), "sync_bound": ("MEM_READ_BOUNDED",),
                               "revoke_commit": ("MEM_READ_BOUNDED",)}}
    def resources_ok(self, held):
        if len(held) > self.K: return False, "NO_CLASS"
        if sum(x.want.get("_entries", 8) for x in held) > self.C: return False, "CACHE_FULL"
        return True, ""
    def bounds(self, c, held):
        order = sorted(held, key=lambda x: (-x.priority, x.cid if x.cid >= 0 else 1 << 30))
        hp = [x for x in order if x is not c and (x.priority > c.priority or
              (x.priority == c.priority and order.index(x) < order.index(c)))]
        caps = self.capabilities()["conditions"]
        out = {"verdict_latency": (self.LH, caps["verdict_latency"]),
               "sync_bound": (self.LW * c.want.get("_entries", 8), caps["sync_bound"]),
               "revoke_commit": (self.LW, caps["revoke_commit"])}
        if all(x.rate for x in hp) and c.rate:
            w = rta([x.rate for x in hp])
            if w is not None:
                out["admission_wait"] = (w, caps["admission_wait"])
                out["min_throughput"] = (c.rate, caps["min_throughput"])
        return out
    def simulate(self, contracts, cycles=20000, seed=1, env=None):
        env = env or {}
        rnd = random.Random(seed)
        order = sorted(contracts, key=lambda x: (-x.priority, x.cid))
        pend = {c.cid: None for c in contracts}
        elig = {c.cid: None for c in contracts}     # first cycle where the request has a token
        tokens = {c.cid: (c.rate[0] if c.rate else 1 << 30) for c in contracts}
        obs = {c.cid: {"verdict_latency": 0, "admission_wait": 0, "min_throughput": None} for c in contracts}
        breach = {c.cid: set() for c in contracts}
        acc = {c.cid: [] for c in contracts}
        for t in range(cycles):
            for c in contracts:
                if c.rate and t % c.rate[1] == 0:
                    tokens[c.cid] = c.rate[0]
                over = env.get("overrate", {}).get(c.cid, False)
                if pend[c.cid] is None and rnd.random() < env.get("rate", 0.3):
                    pend[c.cid] = t
            for c in contracts:
                if pend[c.cid] is not None and elig[c.cid] is None and (tokens[c.cid] > 0 or env.get("no_policing")):
                    elig[c.cid] = t
            for c in order:                       # fixed priority, policed
                if pend[c.cid] is None:
                    continue
                if tokens[c.cid] <= 0:
                    if env.get("overrate", {}).get(c.cid):
                        breach[c.cid].add("RATE_RESPECTED")
                    if env.get("no_policing"):
                        pass                      # v0.1 behaviour: no policing
                    else:
                        continue
                o = obs[c.cid]
                # the wait covered by the contract starts when the request is within its rate
                o["admission_wait"] = max(o["admission_wait"], t - (elig[c.cid] if elig[c.cid] is not None else t))
                o["verdict_latency"] = max(o["verdict_latency"], self.LW if env.get("evict") else self.LH)
                if env.get("evict"): breach[c.cid].add("LOCKED_ENTRIES_FIT")
                tokens[c.cid] -= 1; acc[c.cid].append(t); pend[c.cid] = None; elig[c.cid] = None
                break
            for c in contracts:                   # monitor: ages of the eligible waiting requests
                if elig[c.cid] is not None:
                    o = obs[c.cid]; o["admission_wait"] = max(o["admission_wait"], t - elig[c.cid])
        for c in contracts:
            if c.rate and env.get("rate", 0.3) >= 1.0:
                n, W = c.rate
                ts = acc[c.cid]
                worst = min(sum(1 for x in ts if s <= x < s + W) for s in range(0, cycles - W, W))
                obs[c.cid]["min_throughput"] = (worst, W)
        return obs, breach


class IOTC:
    """Reference model of the RV-IOTC interface on top of one backend."""
    def __init__(self, backend):
        self.b, self.contracts, self.next_id = backend, {}, 0
    def held(self):
        return [x for x in self.contracts.values() if x.state in HOLDING]
    def discover(self):
        return self.b.capabilities()
    def request(self, c):
        c.cid = self.next_id; self.next_id += 1
        self.contracts[c.cid] = c
        held = self.held() + [c]
        ok, why = self.b.resources_ok(held)
        if not ok:
            return self._reject(c, why)
        nb = self.b.bounds(c, held)
        for k, v in c.want.items():
            if k.startswith("_"): continue
            if k not in nb:
                return self._reject(c, ("NEEDS_RATE:" if k in ("admission_wait", "min_throughput") else "KIND_NOT_SUPPORTED:") + k)
            b = nb[k][0]
            if k == "min_throughput":
                if v[0] * b[1] > b[0] * v[1]: return self._reject(c, "THROUGHPUT")
            elif v < b:
                return self._reject(c, "BOUND_TOO_LOW:" + k)
        # preservation: nothing already granted may get worse
        for x in held[:-1]:
            xb = self.b.bounds(x, held)
            for k, g in x.granted.items():
                if k not in xb:
                    return self._reject(c, f"PRESERVE:{x.cid}:{k}")
                b = xb[k][0]
                worse = (b[0] * g[1] < g[0] * b[1]) if k == "min_throughput" else (b > g)
                if worse:
                    return self._reject(c, f"PRESERVE:{x.cid}:{k}")
        c.granted = {k: v for k, v in c.want.items() if not k.startswith("_")}
        c.conditions = {k: nb[k][1] for k in c.granted}
        c.state = "RESERVED"
        return c.cid, ""
    def _reject(self, c, why):
        c.state = "REJECTED"; c.events.append(("REJECTED", why))
        return c.cid, why
    def activate(self, cid):
        c = self.contracts[cid]
        if c.state != "RESERVED": return "BAD_STATE"
        c.state = "ACTIVE"; return ""
    def release(self, cid):
        """Starts the release: the contract keeps its resources until its in-flight requests drain."""
        c = self.contracts[cid]
        if c.state not in ("RESERVED", "ACTIVE", "VIOLATED", "SUSPENDED"): return "BAD_STATE"
        c.state = "RELEASING"
        if c.inflight == 0:
            c.state = "RELEASED"
        return ""
    def drained(self, cid):
        c = self.contracts[cid]
        if c.state == "RELEASING":
            c.inflight = 0; c.state = "RELEASED"
    def clock_change(self, f_mhz):
        cl = self.b.clock
        if not (cl["f_min_mhz"] <= f_mhz <= cl["f_max_mhz"]):
            for c in self.contracts.values():
                if c.state == "ACTIVE":
                    c.state = "SUSPENDED"; c.events.append(("SUSPENDED", "CLOCK"))
    def run(self, cycles=20000, seed=1, env=None):
        act = [c for c in self.contracts.values() if c.state in ("ACTIVE", "VIOLATED")]
        obs, breach = self.b.simulate(act, cycles, seed, env)
        for c in act:
            c.observed = obs[c.cid]
            for k, g in c.granted.items():
                v = obs[c.cid].get(k)
                if v is None: continue
                bad = (v[0] * g[1] < g[0] * v[1]) if k == "min_throughput" else (v > g)
                if bad:
                    conds = set(c.conditions.get(k, ())) & breach[c.cid]
                    cause = "CONDITION:" + ",".join(sorted(conds)) if conds else "BOUND"
                    c.state = "VIOLATED"; c.events.append(("VIOLATED", k, v, g, cause))
            c.inflight = 1 if c.state == "VIOLATED" else c.inflight
        return act
