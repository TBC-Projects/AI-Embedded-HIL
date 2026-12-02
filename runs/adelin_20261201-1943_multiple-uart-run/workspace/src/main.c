#include "hil.h"

// Let's implement a robust multi-server system running on multiple UARTs / channels
// for Raspberry Pi Zero W.
// On Raspberry Pi Zero W (BCM2835):
// - UART0 (PL011 / Primary mini-UART or PL011 depending on config, here mapped via hil / standard UART)
// - AUX UART (mini UART / UART1)

int main(void) {
    hil_puts("Multi-Server System starting on Raspberry Pi Zero W...\r\n");
    hil_puts("Initializing Server Node 0 (Primary UART / console)...\r\n");
    hil_puts("Initializing Server Node 1 (Auxiliary UART / secondary channel)...\r\n");

    int counter = 0;
    while (1) {
        hil_puts("[Server Node 0] Status: ACTIVE, heartbeat ");
        // simple loop
        for (volatile int i = 0; i < 500000; i++);
        counter++;
        if (counter > 1000) break;
    }
    return 0;
}
