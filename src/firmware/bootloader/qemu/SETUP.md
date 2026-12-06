# QEMU U-Boot Deployment Test — Setup Guide

This guide explains how to reproduce the manual U-Boot deployment test using QEMU's generic ARM `virt` machine.

The test verifies that U-Boot can receive an ELF through YMODEM, execute it, and produce the expected UART output.

**This test does not require a physical Raspberry Pi, FPGA, or LLM API access.**

For background and architecture, see the [QEMU Testing Overview](README.md).

## 1. Prerequisites

These instructions were developed on Ubuntu under Windows Subsystem for Linux (WSL).

Install the required software:

```bash
sudo apt update

sudo apt install -y \
  git build-essential \
  gcc-arm-linux-gnueabihf \
  qemu-system-arm \
  socat lrzsz \
  python3-serial \
  bison flex bc \
  libssl-dev libgnutls28-dev \
  device-tree-compiler
```

Verify that QEMU and the ARM cross-compiler are available:

```bash
qemu-system-arm --version
arm-linux-gnueabihf-gcc --version
```

The original experiment used QEMU 8.2.2.

## 2. Build U-Boot for QEMU `virt`

### Obtain the U-Boot source

Clone the upstream U-Boot repository:

```bash
git clone https://github.com/u-boot/u-boot.git ~/u-boot-qemu
cd ~/u-boot-qemu
```

The experiment used U-Boot commit `2f83ef8a7dd4`. Check out that revision:

```bash
git checkout 2f83ef8a7dd4
```


### Apply the YMODEM patch

During earlier Raspberry Pi testing, YMODEM transfers encountered an end-of-transfer acknowledgment issue. A one-line modification to `common/xyzModem.c` resolved the issue with our tested setup.

The patch is included in the repository at:

`src/firmware/bootloader/patches/ymodem-eot-ack.patch`

To apply the patch, navigate to the AI-Embedded-HIL repository root:

```bash
cd /path/to/AI-Embedded-HIL
```

Then run:

```bash
git show HEAD:src/firmware/bootloader/patches/ymodem-eot-ack.patch \
  | git -C ~/u-boot-qemu apply -
```

This retrieves the patch directly from Git to avoid potential Windows CRLF line-ending issues.

**Note:** Only apply this patch to a fresh, unmodified U-Boot checkout. The patch was verified against U-Boot commit `2f83ef8a7dd4` and is specific to the tested YMODEM configuration.

### Configure U-Boot

```bash
cd ~/u-boot-qemu

make CROSS_COMPILE=arm-linux-gnueabihf- qemu_arm_defconfig
```

### Compile U-Boot

```bash
make CROSS_COMPILE=arm-linux-gnueabihf- -j"$(nproc)"
```

After a successful build, the following file should exist:

```text
~/u-boot-qemu/u-boot.bin
```

This is a QEMU-specific U-Boot build. It is separate from the U-Boot image built for the physical Raspberry Pi Zero.

## 3. Compile the HELLO Test Program

The example program is located at:

```text
src/firmware/bootloader/examples/qemu-virt-hello/
```

It contains:

```text
qemu-virt-hello/
├── hello.c
├── startup.S
└── linker.ld
```

- `hello.c` writes text to the emulated UART.
- `startup.S` initializes the stack and calls the C program.
- `linker.ld` defines the executable's memory layout.

Navigate to the example directory within your project checkout:

```bash
# Navigate to the HELLO example in your project checkout
cd /path/to/AI-Embedded-HIL/src/firmware/bootloader/examples/qemu-virt-hello
```
Replace /path/to/AI-Embedded-HIL with the actual location of your cloned project repository.

Compile the ELF:

```bash
arm-linux-gnueabihf-gcc \
  -mcpu=cortex-a15 \
  -marm -mfloat-abi=soft \
  -O1 -ffreestanding \
  -fno-pic -fno-pie -fno-stack-protector \
  -static -no-pie \
  -nostdlib -nostartfiles \
  -Wl,-T,linker.ld \
  -Wl,--build-id=none \
  startup.S hello.c -o hello.elf
```

Verify the entry point:

```bash
arm-linux-gnueabihf-readelf -h hello.elf | grep "Entry point"
```

Expected:

```text
Entry point address:               0x42000000
```

The ELF is now ready to upload through U-Boot.

## 4. Run the QEMU Deployment Test

The test uses three WSL terminals:

| Terminal | Purpose |
|---|---|
| Terminal 1 | Runs QEMU and U-Boot |
| Terminal 2 | Connects QEMU's UART to a pseudo-terminal |
| Terminal 3 | Sends U-Boot commands and uploads the ELF |

### Step 1 — Start QEMU (Terminal 1)

```bash
cd ~/u-boot-qemu

qemu-system-arm -machine virt \
  -bios u-boot.bin \
  -display none \
  -monitor none \
  -serial tcp:127.0.0.1:4444,server=on,wait=off
```

QEMU starts with its serial port accessible through a local TCP connection on port `4444`.

The terminal may appear blank because UART output has been redirected to that connection.

### Step 2 — Create the virtual serial connection (Terminal 2)

Open a second WSL terminal:

```bash
socat -d -d \
  pty,raw,echo=0,link=/tmp/qemu-serial \
  TCP:127.0.0.1:4444
```

This creates:

```text
/tmp/qemu-serial
```

The pseudo-terminal acts like a serial device connected to the emulated machine.

Keep this terminal open.

### Step 3 — Connect to U-Boot (Terminal 3)

Open a third WSL terminal:

```bash
python3 -m serial.tools.miniterm \
  /tmp/qemu-serial 115200 --eol CR
```

Press Enter to display the U-Boot prompt:

```text
=>
```

Verify communication:

```text
version
```

U-Boot should display its version information.

Exit Miniterm using **Ctrl+]**.

Miniterm must be closed before starting the YMODEM sender so they do not compete for the serial connection.

### Step 4 — Upload the ELF through YMODEM

In Terminal 3, navigate to the compiled example directory:

```bash
cd /path/to/AI-Embedded-HIL/src/firmware/bootloader/examples/qemu-virt-hello
```

Replace the placeholder path with the location of your repository.

Configure the pseudo-terminal:

```bash
stty -F /tmp/qemu-serial raw -echo
```

Tell U-Boot to begin receiving a file:

```bash
printf 'loady 0x41000000 115200\r' > /tmp/qemu-serial
```

Immediately start the YMODEM transfer:

```bash
sb -vv hello.elf < /tmp/qemu-serial > /tmp/qemu-serial
```

A successful transfer should report that the file was sent successfully.

The upload address `0x41000000` is in the QEMU machine's RAM.

### Step 5 — Execute the ELF

Reconnect to U-Boot:

```bash
python3 -m serial.tools.miniterm \
  /tmp/qemu-serial 115200 --eol CR
```

You can check the uploaded file size with:

```text
printenv filesize
```

Then enter:

```text
setenv autostart yes
bootelf -p 0x41000000
```

The `bootelf` command loads the executable's ELF segments and starts the program.

The example's linked entry point is `0x42000000`.

## 5. Expected Results

The test should demonstrate the following:

1. U-Boot starts successfully in QEMU `virt`.
2. The virtual UART connection accepts U-Boot commands.
3. YMODEM uploads the ELF successfully.
4. U-Boot executes the ELF using `bootelf`.
5. The program outputs HELLO through UART.

For the updated five-message HELLO program, the expected output is:

```text
HELLO
HELLO
HELLO
HELLO
HELLO
```


**Verification result (December 5, 2026):** The updated five-message HELLO program successfully passed the complete QEMU `virt` deployment test. U-Boot received the ELF through YMODEM (`Transfer complete`, `filesize=13e4`), executed it using `bootelf -p 0x41000000`, and produced exactly five `HELLO` messages over UART.

After printing, the test program enters an idle loop. It will not automatically exit QEMU.

## 6. Stopping the Test

Exit Miniterm using **Ctrl+]**.

Stop QEMU in Terminal 1 with **Ctrl+C**.

Stop `socat` in Terminal 2 with **Ctrl+C**.

## 7. Troubleshooting

### QEMU produces no visible output

When using the TCP serial configuration, a blank QEMU terminal is expected.

Connect through `/tmp/qemu-serial` using Miniterm and press Enter to display the U-Boot prompt.

### `/tmp/qemu-serial` does not exist

Verify that `socat` is still running and successfully connected to QEMU's TCP port.

### YMODEM transfer times out

Check that:

- U-Boot is waiting for a YMODEM transfer using `loady`.
- Miniterm has been closed before starting `sb`.
- The correct pseudo-terminal is being used.
- The intended U-Boot patch was applied and the binary rebuilt.

### ELF loads but does not produce HELLO

Check the ELF entry point, linker script, UART base address, and whether the program was compiled for the intended QEMU machine.

The `virt` example is compiled for the emulated Cortex-A15 configuration and uses its UART hardware addresses. It is not interchangeable with the Raspberry Pi Zero-specific example.

## 8. Future Automation

The current test is performed manually.

Future development should automate the following operations in Python:

1. Launch QEMU and wait for U-Boot.
2. Establish serial communication.
3. Upload an ELF using YMODEM.
4. Execute the uploaded ELF.
5. Capture UART output.
6. Detect errors and timeouts.
7. Stop QEMU and clean up resources.
8. Return structured test results.

The same underlying U-Boot uploader could then be adapted to communicate with the physical Raspberry Pi over USB-to-UART.

The long-term goal is to connect this deployment mechanism to the project's Runner, while retaining the existing QEMU `raspi0` firmware-execution tests.