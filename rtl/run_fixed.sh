#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
obj=$(mktemp -d)
trap 'rm -rf "$obj"' EXIT
verilator --binary --timing -Wno-fatal --top-module tb_fixed_verdict -Mdir "$obj" rv_iotc_fixed_verdict.sv tb_fixed_verdict.sv -j 2
"$obj/Vtb_fixed_verdict"
