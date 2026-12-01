
#define GPIO_BASE 0x20200000u

#define GPFSEL4 (*(volatile unsigned int *)(GPIO_BASE + 0x10))
#define GPSET1  (*(volatile unsigned int *)(GPIO_BASE + 0x20))
#define GPCLR1  (*(volatile unsigned int *)(GPIO_BASE + 0x2C))

static void delay(void) {
    for (volatile unsigned int i = 0; i < 1000000; i++) {
    }
}

void main(void) {
    // Configure GPIO47 (ACT LED) as an output
    GPFSEL4 = (GPFSEL4 & ~(7u << 21)) | (1u << 21);

    while (1) {
        GPCLR1 = (1u << 15);  // LED on
        delay();

        GPSET1 = (1u << 15);  // LED off
        delay();
    }
}
