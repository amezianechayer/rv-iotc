#!/usr/bin/env python3
"""Cross-check vectors for the RV-IOTC v0.3 reference RTL, computed by the Python reference model
(models/iotc_models.py, IOTC over LockedCache with K = 4, power-of-two windows only).
Line format: op n l p wn wl kinds slot expected_error expected_slot
  op 1 REQUEST, 2 ACTIVATE, 3 RELEASE (followed by the drain), 4 RESUME, 8 clock out of range, 9 clock back.
The RTL slot of a contract is predicted as the lowest free slot at admission.
Usage: gen_vectors.py OUT [N] [SEED]"""
import os, random, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "models"))
from iotc_models import IOTC, Contract, LockedCache

CODES = {"": 0, "BAD_OPERAND": 1, "IMPOSSIBLE_RATE": 2, "CLOCK": 3, "NO_CLASS": 4, "CAPACITY": 5,
         "THROUGHPUT_WINDOW": 6, "THROUGHPUT": 7, "PRESERVE": 8, "BAD_STATE": 9, "KIND_NOT_SUPPORTED": 10,
         "BAD_OP": 11, "BOUND": 12}
def code(why): return CODES[why.split(":")[0]]

def main(out, N=3000, seed=5):
    rnd = random.Random(seed)
    io = IOTC(LockedCache(K=4))
    slot_of, free = {}, [0, 1, 2, 3]
    lines, clock_ok, stats = [], True, {}
    live = lambda: [c for c in io.contracts.values() if c.state in ("RESERVED", "ACTIVE", "VIOLATED", "SUSPENDED")]
    for _ in range(N):
        r = rnd.random()
        # clock: leaves its range now and then, comes back quickly (otherwise every request is CLOCK)
        if (clock_ok and rnd.random() < 0.04) or (not clock_ok and rnd.random() < 0.35):
            clock_ok = not clock_ok
            io.clock_change(800 if clock_ok else 100)
            lines.append(f"{9 if clock_ok else 8} 0 0 0 0 0 0 0 0 0")
        elif r < 0.5 or not live():
            l = rnd.randint(0, 5); W = 1 << l
            n = rnd.randint(1, W) if rnd.random() > 0.04 else rnd.choice([0, W + 1])
            p = rnd.randint(0, 3)
            mt = rnd.random() < 0.85
            wl = l if rnd.random() > 0.05 else min(5, l + 1)
            wn = rnd.randint(1, max(1, n)) if rnd.random() > 0.05 else rnd.choice([0, max(1, n) + 1])
            want = {"min_throughput": (wn, 1 << wl)} if mt else {}
            cid, why = io.request(Contract(1, 2, 3, want, priority=p, rate=(n, W)))
            e = code(why); s = 0
            if why == "":
                s = min(free); free.remove(s); slot_of[cid] = s
            elif e == 8:
                s = slot_of[int(why.split(":")[1])]
            lines.append(f"1 {n} {l} {p} {wn if mt else 0} {wl if mt else 0} {16 if mt else 0} 0 {e} {s}")
        elif r < 0.66:
            c = rnd.choice(live()); why = io.activate(c.cid)
            lines.append(f"2 0 0 0 0 0 0 {slot_of[c.cid]} {code(why)} {slot_of[c.cid]}")
        elif r < 0.78:
            c = rnd.choice(live()); why = io.release(c.cid)
            if why == "":
                io.drained(c.cid); free.append(slot_of[c.cid])
            lines.append(f"3 0 0 0 0 0 0 {slot_of[c.cid]} {code(why)} {slot_of[c.cid]}")
        elif r < 0.92:
            c = rnd.choice(live()); why = io.resume(c.cid)
            lines.append(f"4 0 0 0 0 0 0 {slot_of[c.cid]} {code(why)} {slot_of[c.cid]}")
        else:
            # release twice in a row: the second one is refused
            c = rnd.choice(live()); why = io.release(c.cid)
            if why == "":
                io.drained(c.cid); free.append(slot_of[c.cid])
            lines.append(f"3 0 0 0 0 0 0 {slot_of[c.cid]} {code(why)} {slot_of[c.cid]}")
        k = lines[-1].split()[0] + ":" + lines[-1].split()[8]
        stats[k] = stats.get(k, 0) + 1
    open(out, "w").write("\n".join(lines) + "\n")
    print(f"{len(lines)} vectors; op:expected_error counts {dict(sorted(stats.items()))}")

if __name__ == "__main__":
    a = sys.argv[1:]
    main(a[0], int(a[1]) if len(a) > 1 else 3000, int(a[2]) if len(a) > 2 else 5)
