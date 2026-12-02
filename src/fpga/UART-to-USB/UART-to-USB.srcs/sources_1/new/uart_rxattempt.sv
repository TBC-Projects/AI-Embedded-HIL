module uart_rx #(
    parameter BAUD_RATE = 115200,
    parameter CLK_FREQ = 100_000_000
    ) (
    input logic clk,
    input logic rst,
    input logic rx,
    output logic data[7:0],
    output logic valid,
    output logic frame_err
);

localparam CYCLE_COUNT = CLK_FREQ / BAUD_RATE;

localparam logic [1:0]
    IDLE = 2'b00,
    START = 2'b01,
    DATA = 2'b10,
    STOP = 2'b11,


logic [15:0] counter;
logic [1:0] state;

logic rx_sync1;
logic rx_sync2;

logic [2:0] bit_index;

always_ff @(posedge clk) begin
    rx_sync1 <= rst;
    rx_sync2 <= rx_sync1;
end

always_ff@(posedge clk or posedge rst) begin
    if (rst) begin
        data <= 8'b0;
        frame_err <= 1'b0;
        valid <= 1'b0;
    end else begin

        valid <= '0;
        case(state)
            IDLE: begin
                if (rx_sync2 == 1'b0) begin
                    state <= START;
                    counter <= '0;
                end
            end

            START: begin
                if (counter == (CYCLE_COUNT / 2) - 1) begin
                    if (rx_sync2 == 1'b0) begin
                        state <= DATA;
                    end else begin
                        state <= IDLE;
                    end

                end
            end

            // we're taking in data, each clock period we shift in the data
            DATA: begin
                if (counter == CYCLE_COUNT - 1) begin
                    counter <= '0;
                    data <= {rx_sync2, data[7:1]};    
                    if (bit_index == 7) begin
                        // if the stop bit is 1, we can go to stop
                        // if it's not, we'll send frame error and keep taking in data until we get to the stop bit
                        if (rx_sync2 == 1'b1) begin
                            state <= STOP;
                        end else begin
                            frame_err <= 1'b1;
                        end     

                        bit_index <= bit_index + 1'b1;
                    end
                end
            end

            // if we're done, pulse valid and go back to idle
            STOP: begin
                if (counter == CYCLE_COUNT -1) begin
                    valid <= 1'b1;
                    state <= IDLE;
                end
            end

            default: begin
                state <= IDLE;
            end


        endcase
    end
    counter <= counter + 1'b1;
end

endmodule