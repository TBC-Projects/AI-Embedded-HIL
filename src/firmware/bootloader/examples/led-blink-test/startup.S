
.syntax unified
.cpu arm1176jzf-s
.arm

.global _start
.extern main

.section .text.start
_start:
    ldr sp, =0x03000000
    bl main

hang:
    b hang
