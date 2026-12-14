// Fixed in-order fully pipelined port, one tagged slot for each accepted beat.
// The producer must supply a verdict (allow OR deny) for every beat. Compares
// pre-edge handshake samples. The profile promises the exact pipeline delay.
module rv_iotc_fixed_verdict #(parameter int DELAY=2, parameter int ID_W=2)(
  input logic clk,rst_n,accepted,verdict_valid,
  input logic [ID_W-1:0] accepted_id,verdict_id,
  output logic violation
);
  logic [DELAY-1:0] valid_q;
  logic [ID_W-1:0] id_q[DELAY];
  always_ff @(posedge clk or negedge rst_n) begin
    if(!rst_n) begin valid_q<='0;violation<=0;end
    else begin
      valid_q[0]<=accepted;
      id_q[0]<=accepted_id;
      for(int i=1;i<DELAY;i++) begin
        valid_q[i]<=valid_q[i-1];
        id_q[i]<=id_q[i-1];
      end
      if(valid_q[DELAY-1] != verdict_valid ||
         (verdict_valid && id_q[DELAY-1] != verdict_id)) violation<=1;
    end
  end
endmodule
