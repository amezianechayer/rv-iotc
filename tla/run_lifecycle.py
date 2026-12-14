#!/usr/bin/env python3
"""ContractLifecycle.tla v0.3: correct model, the two v0.1 defects and the v0.2 clock defect -> ../results/lifecycle_results.csv"""
import subprocess, re, csv, os
JAR = os.environ.get("TLA2TOOLS", "tla2tools.jar")
HERE = os.path.dirname(os.path.abspath(__file__)); RES = os.path.join(HERE, "..", "results")
os.makedirs(os.path.join(HERE, "cfg"), exist_ok=True); os.makedirs(os.path.join(RES, "tlc"), exist_ok=True)
w = csv.writer(open(os.path.join(RES, "lifecycle_results.csv"), "w"))
w.writerow(["variant", "property", "result", "distinct_states"])
C = 'Contracts = {"c1", "c2", "c3"}\n  CAP = 2\n  Base = 1\n  Want <- WantDef\n'
for name, bc, bp, bk in (("v03", "FALSE", "FALSE", "FALSE"), ("v01_count", "TRUE", "FALSE", "FALSE"),
                          ("v01_preserve", "FALSE", "TRUE", "FALSE"), ("v02_clock", "FALSE", "FALSE", "TRUE")):
    for prop, kind in (("ResourceSafety", "INVARIANT"), ("BoundsPreserved", "INVARIANT"),
                       ("NoReleaseInFlight", "INVARIANT"), ("ActiveImpliesClockOK", "INVARIANT"), ("ReleaseEnds", "PROPERTY")):
        spec = "SPECIFICATION LSpec\n" if kind == "PROPERTY" else "INIT Init\nNEXT Next\n"
        cfg = spec + "CONSTANTS\n  " + C + f"  BUGGY_COUNT = {bc}\n  BUGGY_PRESERVE = {bp}\n  BUGGY_CLOCK = {bk}\n{kind} {prop}\nCHECK_DEADLOCK FALSE\n"
        f = os.path.join(HERE, "cfg", f"lc_{name}_{prop}.cfg"); open(f, "w").write(cfg)
        out = subprocess.run(["java", "-cp", JAR, "tlc2.TLC", "-workers", "2", "-metadir", f"/tmp/tlcstates/lc_{name}_{prop}",
                              "-config", f, "ContractLifecycle.tla"], cwd=HERE, capture_output=True, text=True, timeout=600).stdout
        open(os.path.join(RES, "tlc", f"lc_{name}_{prop}.log"), "w").write(out)
        ds = re.findall(r"([\d,]+) distinct states found", out)
        res = "OK" if "No error has been found" in out else ("VIOLATED" if "violated" in out else "ERROR")
        w.writerow([name, prop, res, ds[-1] if ds else "?"]); print(name, prop, res, ds[-1] if ds else "?")
