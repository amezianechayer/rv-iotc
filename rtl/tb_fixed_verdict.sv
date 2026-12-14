module tb_fixed_verdict;
 logic clk=0;always #5 clk=!clk;
 logic rst_n,accepted,verdict_valid,violation;
 logic [1:0] accepted_id,verdict_id;
 rv_iotc_fixed_verdict dut(.*);
 task tick;@(posedge clk);#1;endtask
 initial begin
  for(int fault=0;fault<4;fault++)begin
    rst_n=0;accepted=0;verdict_valid=0;tick();rst_n=1;
    accepted=1;accepted_id=2;tick();accepted=0;
    verdict_valid=fault==3;verdict_id=2;tick();
    verdict_valid=fault!=1;verdict_id=fault==2?1:2;tick();
    verdict_valid=0;tick();if(violation!=(fault!=0)) $fatal;
  end
  $display("PASS fixed-verdict on-time, missing, wrong source, extra early");$finish;
 end
endmodule
