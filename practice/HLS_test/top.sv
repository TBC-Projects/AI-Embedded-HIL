module top (
    input logic clk,
    input logic rst,

    input logic [1:0] x,
    input logic start,

    output logic [1:0] y,
    output logic done
);
logic hls_start;
logic hls_done;
logic hls_ready;
logic hls_idle;
logic [1:0] hls_result;
logic [1:0] hls_input;

increment hls_module(
    .ap_clk(clk),
    .ap_rst(rst),
    .ap_start(hls_start),
    .ap_done(hls_done),
    .ap_ready(hls_ready),
    .ap_idle(hls_idle),
    .x(hls_input),
    .ap_return(hls_result)
);

(* ASYNC_REG = 'TRUE' *) logic start_meta;
(* ASYNC_REG = 'TRUE' *) logic start_sync;

always_ff @(posedge clk) begin
    if (rst) begin
        start_meta <= 0;
        start_sync <= 0;
    end else begin
        start_meta <= start;
        start_sync <= start_meta;
    end
end

typedef enum logic [1:0] {
    IDLE,
    START,
    WAIT_DONE,
    COMPLETE
} state_t;
state_t state;

always_ff @(posedge clk) begin
    if (rst) begin 
        state <= IDLE;
        hls_start <= 0;
        hls_input <= 0;
        y <= 0;
        done <= 0;
    end else begin
        case (state)
            IDLE: begin
                done <= 0;
                hls_start <= 0;

                if (start_sync) begin
                    hls_input <= x;
                    hls_start <= 1;
                    state <= START;
                end
            end
            START: begin 
                if (hls_ready) begin
                    hls_start <= 0;

                    if (hls_done) begin 
                        y <= hls_result;
                        done <= 1;
                        state <= COMPLETE;
                    end else begin
                        state <= WAIT_DONE;
                    end
                end
            end
            WAIT_DONE: begin
                if (hls_done) begin
                    y <= hls_result;
                    done <= 1;
                    state <= COMPLETE;
                end
            end
            COMPLETE: begin
                if (!start_sync) begin
                    done <= 0;
                    state <= IDLE;
                end
            end
            default: begin
                state <= IDLE;
                hls_start <= 0;
                done <= 0;
            end
        endcase
    end 
end


endmodule