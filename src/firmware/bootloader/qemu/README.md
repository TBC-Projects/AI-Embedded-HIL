# QEMU Bootloader Deployment Testing

## Background and Motivation

The AI Hardware-in-the-Loop project requires a way to validate generated firmware before deploying it to physical hardware. Two complementary QEMU testing approaches can help verify different parts of this process.

### 1. Firmware Execution Testing — QEMU `raspi0`

QEMU's `raspi0` machine emulates a Raspberry Pi Zero environment, allowing ARM1176-targeted firmware to execute without requiring the physical board.

The project already contains implementations in `src/orchestration/qemu.py` and `src/build/qemu_gate.py` that launch firmware in QEMU, capture UART output, and perform basic execution checks.

Rather than duplicating this functionality, we can build on the existing implementations.

### 2. Bootloader Deployment Testing — QEMU `virt`

A separate challenge is verifying how firmware is delivered to and executed by the bootloader.

During initial experiments, the Raspberry Pi-specific U-Boot build did not produce a usable console when launched directly with QEMU `raspi0`. We therefore built U-Boot using `qemu_arm_defconfig` and ran it on QEMU's generic ARM `virt` machine.

This allowed us to test the deployment workflow:

1. Boot U-Boot in QEMU.
2. Establish a virtual UART connection.
3. Upload a compiled ELF using YMODEM.
4. Execute the uploaded ELF using U-Boot's `bootelf` command.
5. Verify the expected UART output.

These steps were successfully demonstrated manually.

Although the two approaches use different emulated hardware environments, they provide complementary coverage: `raspi0` checks Pi-targeted firmware execution, while `virt` checks the U-Boot deployment mechanism.

## Testing Architecture

![AI HIL Testing Architecture](ai_hil_testing_architecture.svg)

The existing `raspi0` testing infrastructure focuses on executing firmware in an emulated Raspberry Pi Zero environment.

The new `virt` test focuses on the deployment process, particularly the YMODEM transfer and execution of an ELF through U-Boot.

These are separate tests rather than two stages that every generated program must necessarily pass through. The `virt` test can eventually serve as an automated regression test for the deployment system, while `raspi0` can continue to test generated Pi-specific firmware.

## Reproducing the Test

The QEMU `virt` deployment test was performed manually using U-Boot, a virtual serial connection, and YMODEM.

For prerequisites, build commands, setup instructions, and expected output, see the [QEMU Setup Guide](SETUP.md).

The test program is available in [`../examples/qemu-virt-hello/`](../examples/qemu-virt-hello/).

## Limitations

**Different emulated hardware:** QEMU `virt` is a generic ARM machine, not a Raspberry Pi Zero. The test verifies the U-Boot deployment mechanism but does not guarantee that the same executable will run on the physical Pi.

**Manual execution:** The current test requires commands to be entered manually. Automated test execution and structured result reporting have not yet been implemented for this workflow.

**Limited firmware coverage:** The HELLO example verifies basic ELF loading, execution, and UART output. It does not validate complex firmware behavior or physical GPIO timing.

**Hardware verification:** Neither QEMU approach replaces final testing on the physical Raspberry Pi, where the FPGA can capture and measure actual GPIO behavior.

## Scope and Future Work

This contribution adds a reproducible U-Boot deployment test without replacing the project's existing `raspi0` testing infrastructure.

The next step is to automate the YMODEM upload and execution process in Python, including timeouts, error reporting, UART capture, and process cleanup.

Ideally, the same uploader would support both QEMU's virtual serial connection and the physical Raspberry Pi's USB-to-UART connection.

This would allow the team's Runner to deploy compiled firmware to U-Boot automatically, while the FPGA provides independent measurements of the firmware's real-world behavior.

## QEMU Deployment Testing

The U-Boot deployment workflow was also tested in QEMU using
the generic ARM `virt` machine. This test verifies YMODEM file
transfers and ELF execution without requiring physical hardware.

For the background, testing architecture, and limitations, see
the [QEMU Testing Overview](qemu/README.md).

For step-by-step reproduction instructions, see the
[QEMU Setup Guide](qemu/SETUP.md).