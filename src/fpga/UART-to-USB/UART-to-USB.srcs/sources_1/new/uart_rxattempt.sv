module uart_rx #(
    parameter BAUD_RATE = 115200,
    parameter CLK_FREQ = 50_000_000
    ) (
    input logic clk,
    input logic rst,
    input logic rx,
    output logic data[7:0],
    output logic valid,
    output logic frame_err
);

logic [13:0] counter;
logic receiving;

always_ff @(posedge clk or posedge rst) begin
    if (rst) begin
        data <= 8'b0;
        frame_err <= 1'b0;
        valid <= 1'b0;
        receiving <= 1'b0;
    end else if (rx == 1'b0) begin
        // we see a start bit, so let's start receiving
        // we first want to wait half a bit period
        if (counter == (CLK_FREQ / BAUD_RATE) / 2 - 1) begin
            if (rx == 1'b0) begin
                // start receiving data since it's still a start bit
                receiving <= 1'b1;
                counter <= '0;
                // we are going to sample in the middle, so wait a full bit period before sampling
                if (c)
            end
        end

    end


    counter <= counter + 1'b1;
end

endmodule