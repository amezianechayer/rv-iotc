module tb_port;
 logic clk=0;always #5 clk=!clk;
 logic rst_n,reserve,retire,accepted,verdict_valid,enabled,rejected,occupied,violation;
 logic [15:0] bound,wait_cycles;
 logic [1:0] accepted_id,verdict_id;
 logic eligible,timeout_seen;
 verdict_port #(.H2(1),.CAP(4)) dut(.*);
 wait_meter met(.*,.violation(timeout_seen));
 task tick;@(posedge clk);#1;endtask
 task arm;
   rst_n=0;accepted=0;verdict_valid=0;retire=0;tick();rst_n=1;
   reserve=1;bound=2;tick();if(!rejected || enabled)$fatal;
   bound=3;tick();if(!enabled)$fatal;tick();if(!rejected)$fatal;reserve=0;
 endtask
 initial begin
   for(int mode=0;mode<5;mode++) begin
     arm();accepted=1;accepted_id=1;tick();accepted_id=2;tick();accepted=0;
     retire=1;tick();retire=0;if(!occupied || enabled)$fatal;
     verdict_valid=mode!=1;verdict_id=mode==2?2:1;tick();
     verdict_id=mode==3?1:2;tick();
     if(!occupied)$fatal;
     verdict_valid=mode==4;tick();
     if((mode==0 && occupied) || violation!=(mode!=0)) $fatal;
   end
   arm();eligible=1;repeat(3)tick();if(timeout_seen)$fatal;
   tick();if(!timeout_seen)$fatal;
   $display("PASS admission, release, missing, reordered, repeated and extra responses, wait threshold");$finish;
 end
endmodule
