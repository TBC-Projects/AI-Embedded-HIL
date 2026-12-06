
#define UART_BASE 0x09000000u
#define UART_DR (*(volatile unsigned int *)(UART_BASE + 0x00))
#define UART_FR (*(volatile unsigned int *)(UART_BASE + 0x18))

void uart_putc(char c) {
    // Wait until the UART transmit FIFO has space
    while (UART_FR & (1u << 5)) {
    }

    // Send one character
    UART_DR = (unsigned int)c;
}

void uart_puts(const char *s) {
    while (*s) {
        uart_putc(*s++);
    }
}

void main(void) {
    for (int i = 0; i < 5; i++) {
        uart_puts("HELLO\r\n");

        for (volatile unsigned int j = 0; j < 10000000; j++) {
        }
    }

    // Stay here without printing anything else
    while (1) {
    }
}
