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

            DATA: begin
                if (counter == CYCLE_COUNT - 1) begin
                    counter <= '0;
                    data <= {rx_sync2, data[7:1]};    
                    if (bit_index == 7) begin
                        if (rx_sync2 == 1'b1) begin
                            state <= STOP;
                        end else begin
                            frame_err <= 1'b1;
                        end     

                    bit_index <= bit_index + 1'b1;
        // we see a start bit, let's wait to see if it's valid
        // if (counter == (CYCLE_COUNT / 2) - 1) begin
        //     if (rx_sync2 == 1'b0) begin
        //         // start receiving data since it's still a start bit
        //         counter <= '0;

        //     end else begin
        //         // we are going to sample in the middle, so wait a full bit period before sampling
        //         if (c)
        //     end
        end

    end


    counter <= counter + 1'b1;
end

endmodule