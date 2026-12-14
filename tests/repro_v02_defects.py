#!/usr/bin/env python3
"""Defects C and D of the v0.2 models (independent review), reproduced as written in the
review, then the same scenarios on the current models. Output: results/repro_v02_defects.txt"""
import os, sys, importlib.util
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.join(HERE, "..")
def load(path, name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, path)); m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m); return m
versions = [("v0.2", "models/v02/iotc_models_v02.py"), ("v0.3", "models/iotc_models.py")]
for label, path in versions:
    if not os.path.exists(os.path.join(ROOT, path)): continue
    m = load(path, "m_" + label.replace(".", ""))
    print(f"=== {label} models ===")
    # Defect C: two min_throughput 3/4 contracts on a component that accepts one request per cycle
    io = m.IOTC(m.LockedCache(K=2))
    a, wa = io.request(m.Contract(1, 1, 1, {"min_throughput": (3, 4)}, priority=1, rate=(3, 4)))
    if wa == "": io.activate(a)
    b, wb = io.request(m.Contract(2, 2, 2, {"min_throughput": (3, 4)}, priority=0, rate=(3, 4)))
    if wb == "": io.activate(b)
    print(f"[C] A admitted: {wa == ''} ({wa!r}); B admitted: {wb == ''} ({wb!r})")
    act = io.run(cycles=1000, seed=1, env={"rate": 1.0})
    for c in act:
        print(f"[C]  SD{c.sdid} granted {c.granted.get('min_throughput')} observed {c.observed.get('min_throughput')} state {c.state} {getattr(c, 'cause', '')}")
    # Defect D: clock change before activation
    s = m.IOTC(m.CreditPipeline())
    c = m.Contract(1, 0, 0, {"verdict_latency": 8})
    cid, why = s.request(c)
    r = s.clock_change(100)
    ra = s.activate(cid)
    print(f"[D] request {why!r}; clock_change(100) -> {r!r}; activate -> {ra!r}; state {s.contracts[cid].state}")
