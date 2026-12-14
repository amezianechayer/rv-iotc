#!/bin/bash
set -eu
cd "$(dirname "$0")"
obj=$(mktemp -d)
trap 'rm -rf "$obj"' EXIT
verilator --binary --timing -Wno-fatal --top-module tb_port -Mdir "$obj" tb_port.sv verdict_port.sv rv_iotc_fixed_verdict.sv -j 2
"$obj/Vtb_port"
