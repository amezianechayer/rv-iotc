// One non-stealable parity slot per source. Contract held until joint reset.
// A previously allocated G5 port is incompatible. The parent must honor owned.
module reservation #(parameter int L=2,T=16)(
 input logic clk,rst_n,prior_claim,ready,
 input logic [1:0] reserve,offer,input logic [1:0][7:0] max_wait,max_verdict,
 output logic [1:0] active,rejected,accept,output logic owned,
 output logic [T:0] issue_tag,input logic rsp_valid,input logic [T:0] rsp_tag,
 output logic wait_fault,tag_fault,service_fault);
 logic turn;
 logic [T-1:0] serial;
 logic [1:0] missed;
 logic [L-1:0] valid;
 logic [L-1:0][T:0] expected;
 assign owned=|active;
 assign issue_tag={serial,turn};
 always_comb begin
  accept='0;
  accept[turn]=rst_n && active[turn] && offer[turn] && ready;
 end
 always_ff @(posedge clk)begin
  if(!rst_n)begin
   turn<=0;active<=0;rejected<=0;serial<=0;expected<=0;valid<=0;missed<=0;
   wait_fault<=0;tag_fault<=0;service_fault<=0;
  end else begin
   turn<=~turn;
   for(int i=0;i<2;i++)begin
    rejected[i]<=0;
    if(reserve[i])begin
     if(active[i] || prior_claim || max_wait[i]<1 || max_verdict[i]<L) rejected[i]<=1;
     else active[i]<=1;
    end
    missed[i]<=active[i] && offer[i] && !accept[i];
    if(missed[i] && offer[i] && !accept[i])wait_fault<=1;
   end
   if(owned && (prior_claim || !ready))service_fault<=1;
   if(|accept)serial<=serial+1'b1;
   valid<={valid[L-2:0],|accept};expected[0]<=issue_tag;
   for(int j=1;j<L;j++)expected[j]<=expected[j-1];
   if(valid[L-1]!=rsp_valid || (rsp_valid && expected[L-1]!=rsp_tag))tag_fault<=1;
  end
 end
`ifdef FORMAL
 logic past;
 always_ff @(posedge clk)begin
  past<=1;
  if(!past) assume(!rst_n);
  if(past && rst_n)begin
   assert(accept!=3);
   for(int i=0;i<2;i++)begin
    if(accept[i])assert(active[i] && ready && offer[i]);
    if($past(rst_n))begin
     if($past(active[i]))assert(active[i]);
     if($past(!active[i] && reserve[i] && (prior_claim || max_wait[i]==0 || max_verdict[i]<L)))assert(!active[i]);
     if($past(!active[i] && reserve[i] && !prior_claim && max_wait[i]>=1 && max_verdict[i]>=L))assert(active[i]);
     if($past(active[i] && offer[i] && ready && !accept[i]) && offer[i] && ready)assert(accept[i]);
    end
   end
  end
 end
`endif
endmodule

// Exclusive FIFO path. Tickets are captured at successful verdicts, consumed by
// target valid && ready. A bypass transfer is legal when the queue is empty.
module xmit_watch #(parameter int T=17,DEPTH=8,B=4,localparam int W=$clog2(DEPTH))(
 input logic clk,rst_n,grant,tx_valid,tx_ready,
 input logic [T-1:0] grant_tag,tx_tag,output logic late,bad);
 logic [T-1:0] ids[DEPTH];
 logic [15:0] age[DEPTH];logic [DEPTH-1:0] live;
 logic [W-1:0] head,tail;
 logic [W:0] count;
 wire take=tx_valid && tx_ready;
 wire bypass=take && count==0 && grant;
 wire push=grant && !bypass && (count<DEPTH || take);
 wire pop=take && count!=0;
 always_ff @(posedge clk)begin
  if(!rst_n)begin head<=0;tail<=0;live<=0;count<=0;late<=0;bad<=0;end
  else begin
   if((take && !pop && !bypass) || (grant && !push && !bypass) ||
      (bypass && grant_tag!=tx_tag) || (pop && ids[head]!=tx_tag))bad<=1;
   if(B==0 && grant && !bypass)late<=1;
   for(int i=0;i<DEPTH;i++)if(live[i])begin
    if(age[i]>=B && !(pop && i==head))late<=1;
    if(!(&age[i]))age[i]<=age[i]+1'b1;
   end
   if(pop)begin head<=head+1'b1;live[head]<=0;end
   if(push)begin tail<=tail+1'b1;ids[tail]<=grant_tag;live[tail]<=1;age[tail]<=1;end
   count<=count+push-pop;
  end
 end
endmodule
