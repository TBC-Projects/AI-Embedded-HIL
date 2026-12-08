module pinreader #(
    parameter CLK_RATE = 100_000_000,
    parameter BAUD_RATE = 115_200
) (
    input logic clk,
    input logic pi_in,
    output logic led
);


    logic switch_sync1;
    logic switch_sync2;

    always_ff @(posedge clk) begin
        switch_sync1 <= pi_in;
        switch_sync2 <= switch_sync1;
    end


    always_ff @(posedge clk) begin
        led <= switch_sync2;
    end


endmodule