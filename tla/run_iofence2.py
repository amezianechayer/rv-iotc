#!/usr/bin/env python3
"""IOFENCE_SD2.tla: each change x each fence variant -> ../results/iofence2_results.csv
Reference variant: OBSERVE, SCOPE pipeline, POINT ordered, MFENCE.PA and IOMMU invalidation + IOFENCE.C.
Each other row weakens one element of the old_only sequence."""
import subprocess, re, csv, os, sys
JAR = os.environ.get("TLA2TOOLS", "tla2tools.jar")
HERE = os.path.dirname(os.path.abspath(__file__)); RES = os.path.join(HERE, "..", "results")
os.makedirs(os.path.join(HERE, "cfg"), exist_ok=True); os.makedirs(os.path.join(RES, "tlc"), exist_ok=True)
MAXID = int(os.environ.get("MAXID", "3"))
REF = dict(STRATEGY="old_only", SCOPE="pipeline", POINT="ordered", OBSERVE="TRUE", MFENCE="TRUE", IOMMUF="TRUE")
VARIANTS = [("global_ref", dict(STRATEGY="global")), ("old_only_ref", {}),
            ("new_only", dict(STRATEGY="new_only")), ("changed", dict(STRATEGY="changed")),
            ("single", dict(STRATEGY="single")),
            ("scope_classified", dict(SCOPE="classified")), ("scope_authorized", dict(SCOPE="authorized")),
            ("point_sent", dict(POINT="sent")), ("no_observe", dict(OBSERVE="FALSE")),
            ("no_mfence", dict(MFENCE="FALSE")), ("no_iommu_fence", dict(IOMMUF="FALSE"))]
CHANGES = ["mpt", "share", "sdcl", "hartmpt", "remap"]
w = csv.writer(open(os.path.join(RES, "iofence2_results.csv"), "w"))
w.writerow(["change", "variant", "Safe", "NeverFenced(witness)", "distinct_states", "max_ids"])
def tlc(name, consts, inv):
    cfg = "INIT Init\nNEXT Next\nCONSTANTS\n" + "".join(f"  {k} = {v}\n" for k, v in consts.items()) \
          + f"INVARIANT {inv}\nCHECK_DEADLOCK FALSE\n"
    f = os.path.join(HERE, "cfg", f"if2_{name}_{inv}.cfg"); open(f, "w").write(cfg)
    out = subprocess.run(["java", "-XX:+UseParallelGC", "-cp", JAR, "tlc2.TLC", "-workers", "4",
                          "-metadir", f"/tmp/tlcstates/if2_{name}_{inv}", "-config", f, "IOFENCE_SD2.tla"],
                         cwd=HERE, capture_output=True, text=True, timeout=3000).stdout
    open(os.path.join(RES, "tlc", f"if2_{name}_{inv}.log"), "w").write(out)
    ds = re.findall(r"([\d,]+) distinct states found", out)
    res = "OK" if "No error has been found" in out else ("VIOLATED" if "is violated" in out else "ERROR")
    return res, (ds[-1] if ds else "?")
for ch in CHANGES:
    for vn, delta in VARIANTS:
        c = dict(REF); c.update(delta)
        consts = {"CHANGE": f'"{ch}"', **{k: (f'"{v}"' if k in ("STRATEGY", "SCOPE", "POINT") else v) for k, v in c.items()},
                  "MaxId": MAXID}
        safe, ds = tlc(f"{ch}_{vn}", consts, "Safe")
        wit = tlc(f"{ch}_{vn}", consts, "NeverFenced")[0] if vn.endswith("_ref") else "-"
        w.writerow([ch, vn, safe, wit, ds, MAXID]); print(ch, vn, safe, wit, ds, flush=True)
