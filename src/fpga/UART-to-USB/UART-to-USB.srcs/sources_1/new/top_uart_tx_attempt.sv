module top (
    input  logic        clk,      // 100 MHz clock from onboard oscillator (W5)
    input  logic        btnU,     // Pushbutton: Up    (T18)
    input  logic        btnC,     // Pushbutton: Center (U18)
    input  logic        btnD,     // Pushbutton: Down  (W19)
    input  logic        btnL,     // Pushbutton: Left  (W18)
    input  logic        btnR,     // Pushbutton: Right (T17)
    input  logic [15:0] sw,       // 16 Slide switches (V17, V16, W16, W15, etc.)
    output logic [15:0] led,      // 16 LEDs           (U16, E19, U19, V19, etc.)
    output logic [ 3:0] an,       // 4-digit 7-seg anode control   (J17, J18, T9, J14)
    output logic        dp,       // Decimal point on 7-segment    (V7)
    output logic [ 6:0] seg       // 7-segment cathodes [A-G]      (W7, R8, V4, U4, V5, W4, V3)
);

logic busy;
uart_txattempt ut (
    .clk(clk),
    .rst(btnC),
    .start(btnU),
    .data(sw[7:0]),
    .tx(led[0]),
    .busy(busy)
);

// assumes seg is the only active-low output, can adjust if needed
assign seg = '1;
logic charnum;

always_ff @(posedge clk or posedge rst) begin
    if (rst) begin
        charnum <= '0;
    end else if (!busy) begin
        if (charnum == 0)
            data <= "H";
        else if (charnum == 1)
            data <= "E";
        else if (charnum == 2)
            data <= "L";
        else if (charnum == 3)
            data <= "L";
        else if (charnum == 4)
            data <= "O";
        else if (charnum == 5)
            data <= "\r";
        else if (charnum == 6)
            data <= "\n";

        charnum <= charnum + 1'b1;
    end else begin
        charnum <= '0;
    end

end

endmodule