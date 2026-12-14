#!/usr/bin/env python3
"""How pessimistic is the v0.3 throughput admission of model B? For random sets of three
min_throughput contracts, every contract refused for THROUGHPUT is forced in, and the set is
simulated under saturated traffic. A refusal is 'necessary' if some contract is then observed
below its guarantee, 'pessimistic' otherwise. Output: results/admission_pessimism.txt"""
import os, sys, random
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "models"))
from iotc_models import IOTC, Contract, LockedCache
rnd = random.Random(11); nec = pes = 0
for trial in range(400):
    io = IOTC(LockedCache(K=3)); forced = []
    for k in range(3):
        W = rnd.choice([2, 3, 4, 6, 8]); n = rnd.randint(1, W)
        c = Contract(k + 1, k, k, {"min_throughput": (n, W)}, priority=rnd.randint(0, 2), rate=(n, W))
        cid, why = io.request(c)
        if why == "": io.activate(cid)
        elif why == "THROUGHPUT":
            c.granted = {"min_throughput": (n, W)}; c.conditions = {"min_throughput": ()}; c.state = "ACTIVE"; forced.append(c)
    if not forced: continue
    act = io.run(cycles=2000, seed=3, env={"rate": 1.0})
    if any(c.state == "VIOLATED" for c in act): nec += 1
    else: pes += 1
print(f"sets with a THROUGHPUT refusal: {nec + pes}; refusal necessary (a violation once forced in): {nec}; "
      f"pessimistic (no violation observed): {pes}")
