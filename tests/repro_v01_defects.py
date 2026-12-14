#!/usr/bin/env python3
"""Reproduce the two defects of the v0.1 models (independent review), then run the same
scenarios on the v0.2 models. Output: results/repro_v01_defects.txt"""
import sys, os, importlib.util
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.join(HERE, "..")
def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path); m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m); return m
for label, path in (("v0.1", "models/v01/iotc_models_v01.py"), ("current (v0.3)", "models/iotc_models.py")):
    m = load(os.path.join(ROOT, path), "m_" + label.replace(".", ""))
    print(f"=== {label} models ===")
    # Defect A: two fixed-priority contracts with admission_wait=4, continuous traffic
    io = m.IOTC(m.LockedCache(K=2))
    kw = {} if label == "v0.1" else {"rate": (1, 8)}
    a, wa = io.request(m.Contract(1, 1, 1, {"admission_wait": 4, "_entries": 8}, priority=0, **kw))
    if wa == "": io.activate(a)
    kwb = {} if label == "v0.1" else {"rate": (4, 8)}
    b, wb = io.request(m.Contract(2, 2, 2, {"admission_wait": 4, "_entries": 8}, priority=1, **kwb))
    if wb == "": io.activate(b)
    print(f"[A] A admitted: {wa == ''} ({wa!r}); B admitted: {wb == ''} ({wb!r})")
    act = io.run(cycles=4000, seed=1, env={"rate": 1.0})
    for c in act:
        print(f"[A]  SD{c.sdid} granted {c.granted} observed admission_wait {c.observed.get('admission_wait')} state {c.state}")
    if label == "v0.1":
        # the v0.1 monitor only measures completed requests; replay the same v0.1 policy
        # (fixed priority, one acceptance per cycle, rate 1.0, seed 1) with an age monitor
        import random
        rnd = random.Random(1); order = sorted(act, key=lambda c: -c.priority)
        pend = {c.cid: None for c in act}; served = {c.cid: 0 for c in act}; age = {c.cid: 0 for c in act}
        for t in range(4000):
            for c in act:
                if pend[c.cid] is None and rnd.random() < 1.0: pend[c.cid] = t
            for c in order:
                if pend[c.cid] is not None:
                    pend[c.cid] = None; served[c.cid] += 1; break
            for c in act:
                if pend[c.cid] is not None: age[c.cid] = max(age[c.cid], t - pend[c.cid])
        for c in act:
            print(f"[A]  replay with age monitor: SD{c.sdid} served {served[c.cid]} times, oldest waiting request {age[c.cid]} cycles (granted {c.granted.get('admission_wait')})")
    # Defect B: K=1, the contract is violated by an injected latency, then a second contract asks
    io = m.IOTC(m.CreditPipeline(K=1))
    c1, w1 = io.request(m.Contract(1, 1, 1, {"verdict_latency": 8})); io.activate(c1)
    io.run(cycles=2000, seed=1, env={"extra_lat": 3})
    print(f"[B] c1 state: {io.contracts[c1].state}")
    c2, w2 = io.request(m.Contract(2, 2, 2, {"verdict_latency": 8}))
    print(f"[B] second contract accepted without RELEASE: {w2 == ''} ({w2!r})")
