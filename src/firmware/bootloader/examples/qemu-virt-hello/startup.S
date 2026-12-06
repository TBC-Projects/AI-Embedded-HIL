
.syntax unified
.cpu cortex-a15
.arm

.global _start
.extern main

.section .text.start
_start:
    ldr sp, =0x43000000
    bl main

hang:
    b hang
