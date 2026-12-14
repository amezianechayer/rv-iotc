#!/bin/bash
set -eu
cd "$(dirname "$0")"
d=$(mktemp -d)
trap 'rm -rf "$d"' EXIT
for n in 2 3;do
 "$YOSYS" -Q -p "read_slang --single-unit -j 1 -DFORMAL --top reservation -G L=$n reservation.sv; prep -top reservation -flatten; async2sync; chformal -lower; opt; sat -set-assumes -set-init-zero -seq 2 -tempinduct -maxsteps 6 -prove-asserts -verify"
done
verilator --binary --timing -Wno-fatal --top-module tb_res -Mdir "$d" reservation.sv tb_res.sv -j 2
"$d/Vtb_res"
