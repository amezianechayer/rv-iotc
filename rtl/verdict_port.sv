// One contract owns the complete in-order, one-beat-per-cycle port.
// Acceptance slots, not source IDs, identify operations. No response stalls.
module verdict_port #(parameter bit H2=0,parameter int CAP=4, ID_W=2,
 localparam int L=H2 ? $clog2(CAP)+1 : 2)(
 input logic clk,rst_n,reserve,retire,
 input logic [15:0] bound,
 input logic accepted,verdict_valid,
 input logic [ID_W-1:0] accepted_id,verdict_id,
 output logic enabled,rejected,occupied,violation);
 logic closing,wrong_use,late;
 logic [L-1:0] slots;
 assign enabled=rst_n && occupied && !closing && !retire && !violation;
 assign violation=wrong_use || late;
 rv_iotc_fixed_verdict #(.DELAY(L),.ID_W(ID_W)) scoreboard(
    .clk,.rst_n,.accepted,.accepted_id,.verdict_valid,.verdict_id,.violation(late));
 always_ff @(posedge clk or negedge rst_n) begin
   if(!rst_n) begin
     slots<=0;closing<=0;occupied<=0;rejected<=0;wrong_use<=0;
   end else begin
     slots<={slots[L-2:0],accepted};
     rejected<=0;
     if(accepted && !enabled) wrong_use<=1;
     if(reserve) begin
       if(occupied || retire || bound<L || violation) rejected<=1;
       else occupied<=1;
     end
     if(retire && occupied) closing<=1;
     if(closing && slots==0 && !violation) begin occupied<=0;closing<=0;end
   end
 end
endmodule

// Eligible continuously while valid & selected for this monitored class.
// Cancellation ends an episode. Demand must remain unchanged while pending.
module wait_meter #(parameter int B=3)(
 input logic clk,rst_n,eligible,accepted,output logic [15:0] wait_cycles,
 output logic violation);
 always_ff @(posedge clk or negedge rst_n)
   if(!rst_n) begin wait_cycles<=0;violation<=0;end
   else begin
     if(!eligible || accepted) wait_cycles<=0;
     else begin
       if(wait_cycles>=B) violation<=1;
       if(!(&wait_cycles)) wait_cycles<=wait_cycles+1'b1;
     end
   end
endmodule
