module tb_res;
 logic clk=0,rst_n,prior_claim,ready,rsp_valid,owned,wait_fault,tag_fault,service_fault;
 always #5 clk=!clk;
 logic [1:0] reserve,offer,active,rejected,accept;
 logic [1:0][7:0] max_wait,max_verdict;
 logic [16:0] issue_tag,rsp_tag,a,b,grant_tag,tx_tag;
 logic grant,tx_valid,tx_ready,late,bad;
 reservation dut(.*);
 xmit_watch #(.B(2)) meter(.*);
 task tick;@(posedge clk);#1;endtask
 task reset;
  rst_n=0;reserve=0;offer=0;ready=1;prior_claim=0;max_wait='h0101;max_verdict='h0202;
  rsp_valid=0;tx_valid=0;tx_ready=0;grant=0;tick();rst_n=1;
 endtask
 initial begin
  reset();reserve=3;prior_claim=1;tick();if(active || rejected!=3)$fatal;
  prior_claim=0;max_wait[0]=0;max_verdict[1]=1;tick();if(active || rejected!=3)$fatal;
  max_wait='h0101;max_verdict='h0202;tick();if(active!=3)$fatal;reserve=0;
  offer=3;#1;repeat(256)begin if(accept!=1 && accept!=2)$fatal;a=issue_tag;tick();if(issue_tag[0]==a[0])$fatal;end
  if(wait_fault || service_fault)$fatal;
  ready=0;repeat(2)tick();if(!wait_fault || !service_fault)$fatal;
  for(int mode=0;mode<5;mode++)begin
   reset();reserve=1;tick();reserve=0;offer=1;#1;
   while(!accept)tick();a=issue_tag;tick();tick();b=issue_tag;
   if(a==b || a[0]!=b[0])$fatal;
   rsp_tag=mode==1 ? b:a;rsp_valid=mode!=2;tick();offer=0;rsp_valid=0;
   tick();rsp_tag=mode==3 ? a:b;rsp_valid=1;tick();rsp_valid=mode==4;tick();
   if(tag_fault!=(mode!=0))$fatal;
  end
  reset();grant=1;grant_tag=7;tick();grant=0;tx_valid=1;tx_tag=7;tick();tx_ready=1;tick();
  if(late || bad)$fatal;
  tx_valid=0;grant=1;tick();grant=0;repeat(2)tick();if(!late)$fatal;
  tx_valid=1;tx_tag=8;tick();if(!bad)$fatal;
  $display("PASS admission, exclusion, alternating 256 slots, outage, tagged same-source swaps, loss, duplicate, extra, G3 handshake");$finish;
 end
endmodule
