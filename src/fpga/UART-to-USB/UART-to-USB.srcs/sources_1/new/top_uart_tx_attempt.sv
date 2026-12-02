`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Company: 
// Engineer: 
// 
// Create Date: 11/10/2026 11:40:53 PM
// Design Name: 
// Module Name: top_level_uart_to_usb
// Project Name: 
// Target Devices: 
// Tool Versions: 
// Description: 
// 
// Dependencies: 
// 
// Revision:
// Revision 0.01 - File Created
// Additional Comments:
// 
//////////////////////////////////////////////////////////////////////////////////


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
    output logic [6:0] seg,      // 7-segment cathodes [A-G]      (W7, R8, V4, U4, V5, W4, V3)
    output logic tx
);


logic rst = btnC;
logic [7:0] data;

logic busy;
uart_tx HELLO (
    .clk(clk),
    .rst(rst),
    .start(btnU),
    .data(data),
    .tx(tx),
    .busy(busy)
);

// assumes seg is the only active-low output, can adjust if needed
assign seg = '1;
logic [2:0] charnum;



typedef enum logic [1:0] {
    IDLE,
    PRESSED,
    WAIT_RELEASE
} button_state_t;

button_state_t button_state;

logic button_start;

always_ff @(posedge clk or posedge rst) begin
    if (rst) begin
        button_state <= IDLE;
        button_start <= 1'b0;
    end else begin
        // Default: start is a one-clock pulse
        button_start <= 1'b0;

        case (button_state)

            IDLE: begin
                if (btnU)
                    button_state <= PRESSED;
            end

            PRESSED: begin
                button_start <= 1'b1;
                button_state <= WAIT_RELEASE;
            end

            WAIT_RELEASE: begin
                if (!btnU)
                    button_state <= IDLE;
            end

            default: begin
                button_state <= IDLE;
            end

        endcase
    end
end


always_ff @(posedge clk or posedge rst) begin
    if (rst) begin
        charnum <= 3'b0;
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
        charnum <= charnum;
    end

end

endmodule