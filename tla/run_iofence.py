#!/usr/bin/env python3
"""IOFENCE_SD.tla: Safe for every change and fence strategy -> ../results/iofence_results.csv"""
import subprocess, re, csv, os
JAR = os.environ.get("TLA2TOOLS", "tla2tools.jar")
HERE = os.path.dirname(os.path.abspath(__file__)); RES = os.path.join(HERE, "..", "results")
os.makedirs(os.path.join(HERE, "cfg"), exist_ok=True); os.makedirs(os.path.join(RES, "tlc"), exist_ok=True)
w = csv.writer(open(os.path.join(RES, "iofence_results.csv"), "w"))
w.writerow(["change", "strategy", "Safe", "distinct_states", "fence_set"])
sets = {("mpt", "changed"): "{s1}", ("sdcl", "changed"): "{s1, s2}", ("share", "changed"): "{s1, s2}",
        ("mpt", "target"): "{s1}", ("mpt", "old_only"): "{s1}", ("sdcl", "old_only"): "{s1}", ("sdcl", "target"): "{s2}", ("share", "target"): "{s1}"}
for ch in ("mpt", "sdcl", "share"):
    for st in ("global", "changed", "old_only", "target"):
        name = f"{ch}_{st}"
        cfg = f'INIT Init\nNEXT Next\nCONSTANTS\n  CHANGE = "{ch}"\n  STRATEGY = "{st}"\n  MaxInf = 2\nINVARIANT Safe\nCHECK_DEADLOCK FALSE\n'
        f = os.path.join(HERE, "cfg", name + ".cfg"); open(f, "w").write(cfg)
        out = subprocess.run(["java", "-cp", JAR, "tlc2.TLC", "-workers", "2", "-metadir", f"/tmp/tlcstates/iof_{name}",
                              "-config", f, "IOFENCE_SD.tla"], cwd=HERE, capture_output=True, text=True, timeout=600).stdout
        open(os.path.join(RES, "tlc", name + ".log"), "w").write(out)
        ds = re.findall(r"([\d,]+) distinct states found", out)
        res = "OK" if "No error has been found" in out else ("VIOLATED" if "is violated" in out else "ERROR")
        row = [ch, st, res, ds[-1] if ds else "?", sets.get((ch, st), "{s1, s2}")]
        w.writerow(row); print(*row)
