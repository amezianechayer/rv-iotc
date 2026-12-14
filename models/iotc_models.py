#!/usr/bin/env python3
"""RV-IOTC v0.3: reference model of the contract interface and two implementation models.

Changes from v0.2 (defects reproduced by an independent review):
  C. Throughput over-allocation (LockedCache): two min_throughput (3, 4) contracts were both
     admitted on a component that accepts one request per cycle. min_throughput is now granted
     only from a per-window supply analysis: in every window of the contract (windows aligned
     on the reference clock, as the token buckets are), the cycles left by the contracts of
     higher or equal-and-earlier priority, counted as sum over their windows of
     min(n_j, overlap), must leave at least n cycles. The sum of the declared rates must not
     exceed the acceptance capacity (necessary, not sufficient). A rate with n > W, n < 1 or
     W < 1 is refused (IMPOSSIBLE_RATE / BAD_OPERAND); a throughput request whose window is not
     the declared rate window is refused (THROUGHPUT_WINDOW).
  D. Clock change before activation: the frequency was not kept, so a RESERVED contract could
     be activated while the clock was out of range. The model now keeps the current frequency;
     REQUEST, ACTIVATE and RESUME are refused (CLOCK) while it is out of range; a change out of
     range suspends ACTIVE contracts; RESUME re-checks the clock and the bounds.
  LockedCache now measures sync_bound and revoke_commit (one walker, LW cycles per entry,
  memory block and overlapping operations reported as condition breaches) and the age of
  operations still blocked at the end of a run.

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


class ServiceWindow:
    """One clock-aligned window. Demand is sampled before input arbitration."""
    def __init__(self, contract):
        self.target, self.width = contract.granted["min_throughput"]
        self.count = 0
        self.saturated = True
        self.minimum = None
        self.first_miss = None

    def tick(self, cycle, offered, accepted):
        if self.count < self.target and not offered:
            self.saturated = False
        self.count += int(accepted)
        if (cycle + 1) % self.width == 0:
            if self.saturated:
                self.minimum = self.count if self.minimum is None else min(self.minimum, self.count)
                if self.count < self.target and self.first_miss is None:
                    self.first_miss = (cycle + 1 - self.width, cycle + 1)
            self.count = 0
            self.saturated = True

    def record(self, observation):
        if self.minimum is not None:
            observation["min_throughput"] = (self.minimum, self.width)
        observation["first_missed_window"] = self.first_miss


from itertools import count
from copy import deepcopy


class Backend:
    name = "abstract"
    clock = {"f_min_mhz": 500, "f_max_mhz": 1000}
    def capabilities(self): raise NotImplementedError
    def resources_ok(self, held): raise NotImplementedError
    def bounds(self, c, held): raise NotImplementedError       # kind -> (bound, conditions) or None
    def simulate(self, contracts, cycles=20000, seed=1, env=None):
        stream = self.ticks(contracts, seed, env)
        for _ in range(cycles):
            next(stream)
        obs, breach, _ = next(stream)
        return obs, breach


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
        out = {
            "verdict_latency": (L, ()),
            "transmission": (tx, ("BUS_GLOBAL",)),
            # credit back within L + tx + R; at most one turn of each other held class per credit
            "admission_wait": (2 * (L + tx + R) * n + self.K, ("BUS_GLOBAL",)),
            "availability": (self.DMAX + L + 1, ("MEM_READ_BOUNDED", "ONE_SYNC_AT_A_TIME")),
            # One service per worst-case credit return and input round.
            # Only complete integer quanta in the requested window are usable.
            "min_throughput": ((1, L + tx + R + self.K + 1), ("BUS_GLOBAL",)),
            "sync_bound": (self.DMAX + L, ("MEM_READ_BOUNDED",)),
            "revoke_commit": (L + 1, ()),
            "revoke_drain": (tx + R, ("BUS_GLOBAL", "DRAIN_BOUNDED")),
        }
        if "min_throughput" in c.want:
            W = c.want["min_throughput"][1]
            gap = out["min_throughput"][0][1]
            out["min_throughput"] = ((W // gap, W), ("BUS_GLOBAL",))
        # v0.3: every bound is in cycles of the reference clock: CLOCK_STABLE applies to all of them
        return {k: (v[0], tuple(v[1]) + ("CLOCK_STABLE",)) for k, v in out.items()}
    def ticks(self, contracts, seed=1, env=None):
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
        windows = {c.cid: ServiceWindow(c) for c in contracts if "min_throughput" in c.granted}
        out_next = 0
        stall, presented = 0, None
        sync = None          # (class, start, end, fast)
        overlay = {}         # class -> start of the deny window
        revoke = None        # (class, t0, last_old_verdict, drained_at)
        old_tag_inflight = {}
        sync_at = dict(env.get("sync_at", {}))
        revoke_at = dict(env.get("revoke_at", {}))
        for t in count():
            for cid, window in windows.items():
                window.record(obs[cid])
            yield obs, breach, {c.cid: res[k] + sum(b[0] == k for b in bus) for k, c in enumerate(contracts)}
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
            offered = {ports[i] for i, since in enumerate(pend) if since is not None}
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
            for cid, window in windows.items():
                window.tick(t, cid in offered, acc is not None and ports[acc] == cid)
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
                    k = (out_next + kk) % K if env.get("out_rr", True) else kk
                    if outq[k]:
                        presented = ("C", k, outq[k].pop(0))
                        out_next = (k + 1) % K
                        break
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



class LockedCache(Backend):
    """Model B: MPT cache with the entries of contracted domains locked, one acceptance per
    cycle, fixed priority between contracts (equal priority: order of admission), token-bucket
    policing of the declared rates."""
    name = "B-locked-cache"
    def __init__(self, LH=3, LW=40, C=64, K=4):
        self.LH, self.LW, self.C, self.K = LH, LW, C, K
    def capabilities(self):
        return {"backend": self.name, "classes": self.K, "clock": self.clock, "accept_per_cycle": 1,
                "kinds": ["verdict_latency", "admission_wait", "min_throughput", "sync_bound", "revoke_commit"],
                "conditions": {"verdict_latency": ("LOCKED_ENTRIES_FIT", "CLOCK_STABLE"),
                               "admission_wait": ("RATE_RESPECTED", "CLOCK_STABLE"),
                               "min_throughput": ("RATE_RESPECTED", "CLOCK_STABLE"),
                               "sync_bound": ("MEM_READ_BOUNDED", "ONE_SYNC_AT_A_TIME", "CLOCK_STABLE"),
                               "revoke_commit": ("MEM_READ_BOUNDED", "ONE_SYNC_AT_A_TIME", "CLOCK_STABLE")}}
    @staticmethod
    def hp_supply_gap(c, hp):
        """Worst number of acceptance cycles taken by the contracts hp in a window of c.
        Windows are aligned on cycle 0 (as the token buckets are refilled at t % W == 0). For each
        window [kW, kW + W) of c over one hyperperiod, a window of j that overlaps it by l cycles
        can take at most min(n_j, l) of them."""
        n, W = c.rate
        H = W
        for x in hp: H = H * x.rate[1] // math.gcd(H, x.rate[1])
        worst = 0
        for k in range(H // W):
            lo, hi = k * W, k * W + W
            taken = 0
            for x in hp:
                nj, Wj = x.rate
                s = (lo // Wj) * Wj
                while s < hi:
                    taken += min(nj, min(hi, s + Wj) - max(lo, s))
                    s += Wj
            worst = max(worst, min(W, taken))
        return worst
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
            # v0.3 (defect C): the throughput that can be guaranteed in each window of c
            n, W = c.rate
            out["min_throughput"] = (min(n, W - self.hp_supply_gap(c, hp)), W), caps["min_throughput"]
        return out
    def utilization_ok(self, held):
        """Necessary condition: the declared rates fit in one acceptance per cycle."""
        from fractions import Fraction
        return sum((Fraction(x.rate[0], x.rate[1]) for x in held if x.rate), Fraction(0)) <= 1
    def ticks(self, contracts, seed=1, env=None):
        env = env or {}
        rnd = random.Random(seed)
        order = sorted(contracts, key=lambda x: (-x.priority, x.cid))
        pend = {c.cid: None for c in contracts}
        elig = {c.cid: None for c in contracts}     # first cycle where the request has a token
        tokens = {c.cid: (c.rate[0] if c.rate else 1 << 30) for c in contracts}
        obs = {c.cid: {"verdict_latency": 0, "admission_wait": 0, "min_throughput": None} for c in contracts}
        breach = {c.cid: set() for c in contracts}
        windows = {c.cid: ServiceWindow(c) for c in contracts if "min_throughput" in c.granted}
        # v0.3: one table walker, LW cycles per entry (more with extra_lat, none while the memory
        # is blocked). ops: list of (t, "sync" | "revoke", cid); FIFO. An operation issued while
        # another is in progress breaks ONE_SYNC_AT_A_TIME for both contracts.
        ops = sorted(env.get("ops", []))
        queue, cur = [], None          # cur = [kind, cid, t_issue, entries_left, cycles_left]
        byid = {c.cid: c for c in contracts}
        for c in contracts:
            obs[c.cid]["sync_bound"] = 0; obs[c.cid]["revoke_commit"] = 0
        mem_block = env.get("mem_block_window")          # (t0, t1): the memory refuses every read
        for t in count():
            for cid, window in windows.items():
                window.record(obs[cid])
            yield obs, breach, {c.cid: 0 for c in contracts}
            while ops and ops[0][0] == t:
                _, kind, cid = ops.pop(0)
                if cid not in byid: continue
                if cur is not None or queue:
                    breach[cid].add("ONE_SYNC_AT_A_TIME")
                    if cur is not None: breach[cur[1]].add("ONE_SYNC_AT_A_TIME")
                n_ent = byid[cid].want.get("_entries", 8) if kind == "sync" else 1
                queue.append([kind, cid, t, n_ent, 0])
            if cur is None and queue:
                cur = queue.pop(0); cur[4] = self.LW + env.get("extra_lat", 0)
            if cur is not None:
                blocked = mem_block is not None and mem_block[0] <= t < mem_block[1]
                if blocked:
                    breach[cur[1]].add("MEM_READ_BOUNDED")
                else:
                    cur[4] -= 1
                    if cur[4] == 0:
                        cur[3] -= 1
                        if cur[3] == 0:
                            key = "sync_bound" if cur[0] == "sync" else "revoke_commit"
                            obs[cur[1]][key] = max(obs[cur[1]][key], t + 1 - cur[2])
                            cur = None
                        else:
                            cur[4] = self.LW + env.get("extra_lat", 0)
            for c in contracts:
                if c.rate and t % c.rate[1] == 0:
                    tokens[c.cid] = c.rate[0]
                over = env.get("overrate", {}).get(c.cid, False)
                # v0.3: "late" {cid: phi or (phi_0, phi_1, ...)}: the contract asks only from offset
                # phi of each of its windows (a tuple gives one offset per window, cyclically):
                # adversarial placement of a higher-priority contract's service
                late = env.get("late", {}).get(c.cid)
                if late is not None and c.rate:
                    phi = late[(t // c.rate[1]) % len(late)] if isinstance(late, tuple) else late
                    if t % c.rate[1] < phi:       # no request presented before the offset
                        pend[c.cid] = None; elig[c.cid] = None
                        continue
                if pend[c.cid] is None and rnd.random() < env.get("rate", 0.3):
                    pend[c.cid] = t
            for c in contracts:
                if pend[c.cid] is not None and elig[c.cid] is None and (tokens[c.cid] > 0 or env.get("no_policing")):
                    elig[c.cid] = t
            offered = {cid for cid, since in pend.items() if since is not None}
            accepted = None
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
                tokens[c.cid] -= 1; accepted = c.cid; pend[c.cid] = None; elig[c.cid] = None
                break
            for cid, window in windows.items():
                window.tick(t, cid in offered, cid == accepted)
            for c in contracts:                   # monitor: ages of the eligible waiting requests
                if elig[c.cid] is not None:
                    o = obs[c.cid]; o["admission_wait"] = max(o["admission_wait"], t - elig[c.cid])
            # monitor: age of the walker operations still waiting or in progress
            for q in ([cur] if cur is not None else []) + queue:
                key = "sync_bound" if q[0] == "sync" else "revoke_commit"
                obs[q[1]][key] = max(obs[q[1]][key], t + 1 - q[2])



class IOTC:
    """Reference model of the RV-IOTC interface on top of one backend."""
    def __init__(self, backend):
        self.b, self.contracts, self.next_id = backend, {}, 0
        self._stream = None
        self.elapsed = 0
        self.f_mhz = backend.clock["f_max_mhz"]          # v0.3: current reference frequency
    def clock_ok(self):
        cl = self.b.clock
        return cl["f_min_mhz"] <= self.f_mhz <= cl["f_max_mhz"]
    @staticmethod
    def bad_operand(c):
        if c.rate is not None:
            n, W = c.rate
            if not (isinstance(n, int) and isinstance(W, int)) or n < 1 or W < 1: return "BAD_OPERAND:rate"
            if n > W: return "IMPOSSIBLE_RATE"
        for k, v in c.want.items():
            if k.startswith("_"): continue
            if k not in KINDS: return "KIND_NOT_SUPPORTED:" + k
            if k == "min_throughput":
                if not (isinstance(v, tuple) and len(v) == 2 and all(type(x) is int and x >= 1 for x in v)): return "BAD_OPERAND:" + k
                if v[0] > v[1]: return "IMPOSSIBLE_RATE"
            elif not isinstance(v, int) or v < 0:
                return "BAD_OPERAND:" + k
        return ""
    def held(self):
        return [x for x in self.contracts.values() if x.state in HOLDING]
    def discover(self):
        return self.b.capabilities()
    def request(self, c):
        c.cid = self.next_id; self.next_id += 1
        self.contracts[c.cid] = c
        bad = self.bad_operand(c)
        if bad:
            return self._reject(c, bad)
        if not self.clock_ok():                          # v0.3 (defect D)
            return self._reject(c, "CLOCK")
        held = self.held() + [c]
        ok, why = self.b.resources_ok(held)
        if not ok:
            return self._reject(c, why)
        if hasattr(self.b, "utilization_ok") and not self.b.utilization_ok(held):
            return self._reject(c, "CAPACITY")
        mt = c.want.get("min_throughput")
        if mt is not None and c.rate is not None and mt[1] != c.rate[1]:
            return self._reject(c, "THROUGHPUT_WINDOW")
        nb = self.b.bounds(c, held)
        for k, v in c.want.items():
            if k.startswith("_"): continue
            if k not in nb:
                return self._reject(c, ("NEEDS_RATE:" if k in ("admission_wait", "min_throughput") else "KIND_NOT_SUPPORTED:") + k)
            b = nb[k][0]
            if k == "min_throughput":
                if b[1] != v[1] or b[0] < v[0]: return self._reject(c, "THROUGHPUT")
            elif v < b:
                return self._reject(c, "BOUND_TOO_LOW:" + k)
        # preservation: nothing already granted may get worse
        for x in held[:-1]:
            xb = self.b.bounds(x, held)
            for k, g in x.granted.items():
                if k not in xb:
                    return self._reject(c, f"PRESERVE:{x.cid}:{k}")
                b = xb[k][0]
                worse = (b[1] != g[1] or b[0] < g[0]) if k == "min_throughput" else (b > g)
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
        if not self.clock_ok(): return "CLOCK"          # v0.3 (defect D)
        c.state = "ACTIVE"; return ""
    def resume(self, cid):
        """SUSPENDED -> ACTIVE once the clock is back in range and every granted bound still holds."""
        c = self.contracts[cid]
        if c.state != "SUSPENDED": return "BAD_STATE"
        if not self.clock_ok(): return "CLOCK"
        nb = self.b.bounds(c, self.held())
        for k, g in c.granted.items():
            if k not in nb: return "BOUND:" + k
            b = nb[k][0]
            worse = (b[1] != g[1] or b[0] < g[0]) if k == "min_throughput" else (b > g)
            if worse: return "BOUND:" + k
        c.state = "ACTIVE"; c.events.append(("RESUMED",)); return ""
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
        """Records the new frequency. Out of range: every ACTIVE contract is SUSPENDED (cause
        CLOCK); RESERVED contracts stay RESERVED but cannot be activated until the clock is back
        in range. Returns the identifiers of the contracts suspended by this change."""
        self.f_mhz = f_mhz
        out = []
        if not self.clock_ok():
            for c in self.contracts.values():
                if c.state == "ACTIVE":
                    c.state = "SUSPENDED"; c.events.append(("SUSPENDED", "CLOCK")); out.append(c.cid)
        return out
    def run(self, cycles=20000, seed=1, env=None):
        act = [c for c in self.contracts.values() if c.state in ("ACTIVE", "VIOLATED")]
        obs, breach = self.b.simulate(act, cycles, seed, env)
        return self._observe(act, obs, breach)

    def advance(self, cycles, *, seed=None, env=None):
        """Continue one fixed-cohort experiment. Set seed and traffic only on its first call."""
        if type(cycles) is not int or cycles < 0:
            raise ValueError("cycles must be a nonnegative integer")
        act = [c for c in self.contracts.values() if c.state in ("ACTIVE", "VIOLATED")]
        signature = (self.f_mhz, tuple((c.cid, c.priority, c.rate, deepcopy(c.granted))
                                        for c in act), tuple(c.cid for c in self.held()))
        if self._stream is None:
            self._signature = signature
            self._stream = self.b.ticks(act, 1 if seed is None else seed, deepcopy(env))
            self._sample = next(self._stream)
        elif seed is not None or env is not None or signature != self._signature:
            raise ValueError("continuous experiment requires stable configuration and clock")
        for _ in range(cycles):
            self._sample = next(self._stream)
        self.elapsed += cycles
        obs, breach, inflight = self._sample
        result = self._observe(act, obs, breach)
        for c in act:
            c.inflight = inflight[c.cid]
        return result

    def _observe(self, act, obs, breach):
        for c in act:
            c.observed = obs[c.cid]
            if not self.clock_ok():
                breach[c.cid].add("CLOCK_STABLE")
            for k, g in c.granted.items():
                v = obs[c.cid].get(k)
                if v is None: continue
                bad = (v[1] != g[1] or v[0] < g[0]) if k == "min_throughput" else (v > g)
                if bad:
                    conds = set(c.conditions.get(k, ())) & breach[c.cid]
                    cause = "CONDITION:" + ",".join(sorted(conds)) if conds else "BOUND"
                    event = ("VIOLATED", k, v, g, cause)
                    c.state = "VIOLATED"
                    if event not in c.events: c.events.append(event)
            c.inflight = 1 if c.state == "VIOLATED" else c.inflight
        return act
