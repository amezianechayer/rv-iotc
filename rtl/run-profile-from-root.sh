#!/usr/bin/env bash
set -euo pipefail
cd "$1/rtl"
obj=$(mktemp -d)
trap 'rm -rf "$obj"' EXIT
verilator --binary --timing --assert -Wno-fatal -Wno-WIDTH -Wno-DECLFILENAME -Wno-BLKSEQ -Wno-SYNCASYNCNET --top-module tb_iotc -Mdir "$obj" tb_iotc.sv rv_iotc_ref.sv -j 2
"$obj/Vtb_iotc" +VEC=vectors.txt | tee "$obj/sim.log"
grep -Eq '^PASS: [0-9]+ checks, 0 errors$' "$obj/sim.log"
grep -qx "cross-check: 3000 vectors, 0 mismatches" "$obj/sim.log"
"$obj/Vtb_iotc" +ARG_WRAP | tee "$obj/wrap.log"
grep -Eq '^ARG_WRAP: [0-9]+ checks, 0 errors$' "$obj/wrap.log"

"$obj/Vtb_iotc" +OCCUPANCY
