#!/usr/bin/env python3
"""RV-IOTC v0.1: reference model of the contract interface and two implementation models.

Reference model (class IOTC): discovery, request, reservation, activation, monitoring,
violation handling and release of timing contracts, independent of the micro-architecture
(spec/RV-IOTC-v0.1.md, sections 3 to 7). An implementation is a backend that declares its
capabilities, decides admission and runs a cycle simulation.

Backend A, "credit pipeline": per contract class a fixed number of credits reserved at
  acceptance, a check pipeline of fixed length L that never stalls, two-level round robin
  at the input, round robin between classes at the output (non-critical last).
Backend B, "locked cache": a conventional checker with an MPT cache in which the entries of
  contracted domains are locked; fixed priority between contracts at the input.

The bounds a backend declares are ITS claims, written as formulas of its parameters and of
the validity conditions. The conformance suite (conformance/) tries to falsify them in
simulation; passing it does not prove them.
"""
import random
from dataclasses import dataclass, field

KINDS = ("verdict_latency", "admission_wait", "transmission", "sync_bound", "revoke_commit",
         "revoke_drain", "min_throughput", "availability")
CONDITIONS = ("BUS_GLOBAL", "BUS_PERDOM", "BUS_CRITONLY", "BUS_NONE", "MEM_READ_BOUNDED",
              "ABORT_PORT_BOUNDED", "DRAIN_BOUNDED", "RATE_RESPECTED", "NO_GLOBAL_RECONFIG")
STATES = ("REQUESTED", "RESERVED", "ACTIVE", "VIOLATED", "SUSPENDED", "RELEASED", "REJECTED")


@dataclass
class Contract:
    sdid: int
    rcid: int                      # CBQRI resource control ID of the stream
    mcid: int                      # CBQRI monitoring counter ID
    want: dict                     # kind -> requested bound (cycles); min_throughput: (n, window)
    priority: int = 0
    state: str = "REQUESTED"
    granted: dict = field(default_factory=dict)
    conditions: tuple = ()
    cid: int = -1
    observed: dict = field(default_factory=dict)
    events: list = field(default_factory=list)


class Backend:
    name = "abstract"
    def capabilities(self): raise NotImplementedError
    def admit(self, c, active): raise NotImplementedError
    def simulate(self, contracts, cycles, seed, env): raise NotImplementedError


class CreditPipeline(Backend):
    """Model A. Parameters: L (pipeline), CS (credits per class), K (classes), BSTALL, RMAX."""
    name = "A-credit-pipeline"
    def __init__(self, L=8, CS=2, K=2, BSTALL=1, RMAX=4, DMAX=48):
        self.L, self.CS, self.K, self.BSTALL, self.RMAX, self.DMAX = L, CS, K, BSTALL, RMAX, DMAX
    def bound(self, kind, n_active):
        L, CS, B, R = self.L, self.CS, self.BSTALL, self.RMAX
        tx = (B + 1) * (self.K * CS + 1)                 # one presented transaction may not be withdrawn
        return {
            "verdict_latency": L,
            "transmission": tx,
            # a credit comes back within L + tx + R; two-level round robin: at most one turn
            # of each other class and of the other port of the class (conservative)
            "admission_wait": 2 * (L + tx + R) * max(1, n_active) + self.K,
            "sync_bound": self.DMAX + L,
            "revoke_commit": L + 1,
            "revoke_drain": tx + R,
            "min_throughput": (CS, L + tx + R),
            "availability": 0,
        }[kind]
    def capabilities(self):
        return {"backend": self.name, "classes": self.K, "kinds": list(KINDS),
                "conditions": {"verdict_latency": [], "transmission": ["BUS_GLOBAL"],
                               "admission_wait": ["BUS_GLOBAL", "RATE_RESPECTED"],
                               "sync_bound": ["MEM_READ_BOUNDED"], "revoke_commit": [],
                               "revoke_drain": ["BUS_GLOBAL", "DRAIN_BOUNDED"],
                               "min_throughput": ["BUS_GLOBAL"], "availability": ["NO_GLOBAL_RECONFIG"]}}
    def admit(self, c, active):
        if len(active) >= self.K:
            return False, "NO_CLASS", {}
        g = {}
        for k, v in c.want.items():
            b = self.bound(k, len(active) + 1)
            if k == "min_throughput":
                if v[0] * b[1] > b[0] * v[1]:
                    return False, "THROUGHPUT", {}
                g[k] = b
            else:
                if v < b:
                    return False, "BOUND_TOO_LOW:" + k, {}
                g[k] = b
        return True, "", g
    def simulate(self, contracts, cycles=20000, seed=1, env=None):
        env = env or {}
        rnd = random.Random(seed)
        K, L, CS = self.K, self.L, self.CS
        cls = {c.cid: i for i, c in enumerate(contracts)}
        ports = [(c.cid, c.sdid) for c in contracts for _ in range(env.get("ports_per_class", 1))]
        pend = [None] * len(ports)            # issue cycle of the waiting request
        res = [0] * K; pipe = [[] for _ in range(K)]; outq = [[] for _ in range(K)]; nc_q = []
        bus = []                              # (class, completion)
        rrk, rrp = 0, [0] * K
        obs = {c.cid: {"verdict_latency": 0, "admission_wait": 0, "transmission": 0} for c in contracts}
        stall, presented, breach = 0, None, False
        for t in range(cycles):
            # arrivals
            for i in range(len(ports)):
                if pend[i] is None and rnd.random() < env.get("rate", 0.6):
                    pend[i] = t
            if rnd.random() < env.get("nc_rate", 0.8):
                nc_q.append(t)
            # input: two-level round robin among classes with credits
            acc = None
            for j in range(K):
                k = (rrk + j) % K
                if k >= len(contracts) or res[k] + len([b for b in bus if b[0] == k]) >= CS:
                    continue
                cand = [i for i in range(len(ports)) if pend[i] is not None and cls[ports[i][0]] == k]
                if cand:
                    cand.sort(key=lambda i: (i - rrp[k]) % len(ports))
                    acc = cand[0]; rrk = (k + 1) % K; rrp[k] = (acc + 1) % len(ports); break
            if acc is not None:
                k = cls[ports[acc][0]]
                o = obs[ports[acc][0]]
                o["admission_wait"] = max(o["admission_wait"], t - pend[acc])
                pipe[k].append([t, t + L + env.get("extra_lat", 0)]); res[k] += 1; pend[acc] = None   # extra_lat: injected fault
            # verdicts after exactly L cycles
            for k in range(K):
                done = [p for p in pipe[k] if p[1] == t]
                for p in done:
                    pipe[k].remove(p)
                    obs[contracts[k].cid]["verdict_latency"] = max(obs[contracts[k].cid]["verdict_latency"], t - p[0])
                    outq[k].append([t, k])
            # output port: critical classes round robin, non-critical last; presented one held
            if presented is None:
                for k in range(K):
                    if outq[k]:
                        presented = ("C", k, outq[k].pop(0)); break
                if presented is None and nc_q:
                    presented = ("U", -1, [nc_q.pop(0), -1])
            if presented is not None:
                mode = env.get("bus", "global")
                ready = rnd.random() < 0.6
                if mode == "global" and stall >= self.BSTALL: ready = True
                if mode == "critonly" and presented[0] == "U" and env.get("hold_nc", False): ready = False
                if mode == "critonly" and presented[0] == "C" and stall >= self.BSTALL: ready = True
                if not ready:
                    stall += 1
                    if stall > self.BSTALL: breach = True        # the BUS_GLOBAL condition is broken
                else:
                    if presented[0] == "C":
                        k = presented[1]
                        o = obs[contracts[k].cid]
                        o["transmission"] = max(o["transmission"], t - presented[2][0])
                        res[k] -= 1; bus.append((k, t + 1 + rnd.randrange(self.RMAX)))
                    presented, stall = None, 0
            bus = [b for b in bus if b[1] > t]
            # monitor: age of what is still waiting, not only latency of what completed
            # (a transaction that never completes must still be reported)
            for i in range(len(ports)):
                if pend[i] is not None:
                    o = obs[ports[i][0]]; o["admission_wait"] = max(o["admission_wait"], t - pend[i])
            for k in range(K):
                for q in outq[k]:
                    o = obs[contracts[k].cid]; o["transmission"] = max(o["transmission"], t - q[0])
            if presented is not None and presented[0] == "C":
                o = obs[contracts[presented[1]].cid]; o["transmission"] = max(o["transmission"], t - presented[2][0])
        return obs, breach


class LockedCache(Backend):
    """Model B. Parameters: LH (hit), LW (walk), C (lockable entries), fixed priority input."""
    name = "B-locked-cache"
    def __init__(self, LH=3, LW=40, C=64, K=4):
        self.LH, self.LW, self.C, self.K = LH, LW, C, K
    def capabilities(self):
        return {"backend": self.name, "classes": self.K,
                "kinds": ["verdict_latency", "admission_wait", "sync_bound", "revoke_commit"],
                "conditions": {"verdict_latency": ["LOCKED_ENTRIES_FIT"], "admission_wait": ["RATE_RESPECTED"],
                               "sync_bound": ["MEM_READ_BOUNDED"], "revoke_commit": ["MEM_READ_BOUNDED"]}}
    def admit(self, c, active):
        if len(active) >= self.K:
            return False, "NO_CLASS", {}
        need = c.want.get("_entries", 8)
        if sum(a.want.get("_entries", 8) for a in active) + need > self.C:
            return False, "CACHE_FULL", {}
        higher = [a for a in active if a.priority >= c.priority]
        g = {}
        for k, v in c.want.items():
            if k.startswith("_"):
                continue
            if k == "verdict_latency": b = self.LH
            elif k == "admission_wait":
                if higher:                       # fixed priority: no bound below another contract
                    return False, "NO_BOUND_AT_THIS_PRIORITY", {}
                b = 1 + self.LH
            elif k == "sync_bound": b = self.LW * need
            elif k == "revoke_commit": b = self.LW
            else:
                return False, "KIND_NOT_SUPPORTED:" + k, {}
            if v < b:
                return False, "BOUND_TOO_LOW:" + k, {}
            g[k] = b
        return True, "", g
    def simulate(self, contracts, cycles=20000, seed=1, env=None):
        env = env or {}
        rnd = random.Random(seed)
        order = sorted(contracts, key=lambda c: -c.priority)
        pend = {c.cid: None for c in contracts}
        obs = {c.cid: {"verdict_latency": 0, "admission_wait": 0} for c in contracts}
        busy_until, inflight = 0, []
        for t in range(cycles):
            for c in contracts:
                if pend[c.cid] is None and rnd.random() < env.get("rate", 0.3):
                    pend[c.cid] = t
            if t >= busy_until:
                for c in order:                   # fixed priority
                    if pend[c.cid] is not None:
                        o = obs[c.cid]
                        o["admission_wait"] = max(o["admission_wait"], t - pend[c.cid])
                        lat = self.LH if not env.get("evict", False) else self.LW
                        o["verdict_latency"] = max(o["verdict_latency"], lat)
                        pend[c.cid] = None; busy_until = t + 1
                        break
        return obs, bool(env.get("evict", False))


class IOTC:
    """Reference model of the RV-IOTC interface on top of one backend."""
    def __init__(self, backend):
        self.b, self.contracts, self.next_id = backend, {}, 0
    def discover(self):
        return self.b.capabilities()
    def request(self, c):
        active = [x for x in self.contracts.values() if x.state in ("RESERVED", "ACTIVE")]
        ok, why, g = self.b.admit(c, active)
        c.cid = self.next_id; self.next_id += 1
        self.contracts[c.cid] = c
        if not ok:
            c.state = "REJECTED"; c.events.append(("REJECTED", why)); return c.cid, why
        c.granted = g
        caps = self.b.capabilities()["conditions"]
        c.conditions = tuple(sorted({x for k in g for x in caps.get(k, [])}))
        c.state = "RESERVED"
        return c.cid, ""
    def activate(self, cid):
        c = self.contracts[cid]
        if c.state != "RESERVED": return "BAD_STATE"
        c.state = "ACTIVE"; return ""
    def release(self, cid):
        c = self.contracts[cid]
        if c.state in ("RELEASED", "REJECTED"): return "BAD_STATE"
        c.state = "RELEASED"; return ""
    def run(self, cycles=20000, seed=1, env=None):
        act = [c for c in self.contracts.values() if c.state == "ACTIVE"]
        obs, breach = self.b.simulate(act, cycles, seed, env)
        for c in act:
            c.observed = obs[c.cid]
            for k, v in obs[c.cid].items():
                if k in c.granted and isinstance(c.granted[k], int) and v > c.granted[k]:
                    cause = "CONDITION" if breach else "BOUND"
                    c.state = "VIOLATED"; c.events.append(("VIOLATED", k, v, c.granted[k], cause))
        return act
