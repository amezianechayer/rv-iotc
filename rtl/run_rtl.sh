#!/bin/sh
# RV-IOTC v0.3 reference RTL: build with Verilator, run the testbench with the cross-check vectors.
cd "$(dirname "$0")"
python3 gen_vectors.py vectors.txt > /dev/null || exit 1
verilator --binary --timing --assert -Wno-fatal -Wno-WIDTH -Wno-DECLFILENAME -Wno-BLKSEQ -Wno-SYNCASYNCNET \
  --top-module tb_iotc -Mdir obj_iotc tb_iotc.sv rv_iotc_ref.sv -j 2 > build.log 2>&1 || { tail -30 build.log; exit 1; }
./obj_iotc/Vtb_iotc +VEC=vectors.txt > sim.txt 2>&1
tail -3 sim.txt
