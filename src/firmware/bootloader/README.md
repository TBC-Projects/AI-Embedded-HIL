# Raspberry Pi Zero W — U-Boot Setup & Testing

This directory contains the files and instructions needed to set up U-Boot on a Raspberry Pi Zero W, upload ARM bare-metal ELF programs over UART using YMODEM, and execute them without repeatedly modifying the SD card.

The initial proof of concept successfully uploaded and executed an LED-blinking program.

## 1. Requirements

**Hardware**
- Raspberry Pi Zero W (original model, not Zero 2 W)
- MicroSD card
- USB-to-UART adapter supporting 3.3 V TTL signals
- Jumper wires
- Micro-USB power cable
- Windows PC

**Software**
- [Raspberry Pi Imager](https://www.raspberrypi.com/software/)
- [Ubuntu WSL](https://learn.microsoft.com/en-us/windows/wsl/install)
- [Tera Term](https://teratermproject.github.io/index-en.html)
- ARM cross-compiler and U-Boot build dependencies

Repository files:

```text
bootloader/
├── README.md
├── patches/
│   └── ymodem-eot-ack.patch
└── examples/
    └── led-blink/
        ├── blink.c
        ├── startup.S
        └── linker.ld
```

## 2. Build U-Boot

Open Ubuntu WSL and install the required packages:

```bash
sudo apt update
sudo apt install -y git build-essential gcc-arm-linux-gnueabihf \
  bc bison flex libssl-dev libgnutls28-dev libncurses-dev \
  device-tree-compiler python3-dev python3-setuptools \
  python3-pyelftools swig
```

Clone U-Boot:

```bash
cd ~
git clone https://github.com/u-boot/u-boot.git
cd u-boot
git checkout 2f83ef8a7dd4
```

Configure U-Boot for the Raspberry Pi Zero W:

```bash
make CROSS_COMPILE=arm-linux-gnueabihf- rpi_0_w_defconfig
```

Apply our YMODEM patch. Replace `<repo-path>` with the location of your local AI-Embedded-HIL repository:

```bash
git apply <repo-path>/src/firmware/bootloader/patches/ymodem-eot-ack.patch
```

The patch removes a duplicate end-of-file acknowledgment in `common/xyzModem.c` that caused YMODEM transfers to time out in our tested setup.

Build U-Boot:

```bash
make CROSS_COMPILE=arm-linux-gnueabihf- -j$(nproc)
```

The resulting executable is:

```text
~/u-boot/u-boot.bin
```

## 3. Prepare the MicroSD Card

1. Use Raspberry Pi Imager to install **Raspberry Pi OS Lite (32-bit)** for the original Raspberry Pi Zero.
2. Reinsert the microSD card into your computer.
3. Open its FAT32 boot partition (`bootfs`).
4. Copy the generated `u-boot.bin` into the root of this partition.
5. Edit `config.txt`, ensuring these settings are active:

```ini
[all]
enable_uart=1
kernel=u-boot.bin
```

Keep the other existing configuration settings.

Safely eject the card and insert it into the Pi.

## 4. Connect UART

Connect the Raspberry Pi and USB-to-UART adapter as follows:

| Pi physical pin | Signal | USB-to-UART adapter |
|---|---|---|
| 8 | GPIO14 / TX | RX |
| 10 | GPIO15 / RX | TX |
| 6 | GND | GND |

**Important:** The adapter must use 3.3 V-compatible UART signals. Do not connect the adapter's 5 V or 3.3 V power output to the Pi.

Power the Pi separately through its micro-USB **PWR IN** port.

Connect the UART adapter to the Windows computer.

## 5. Configure Tera Term

Find the adapter's COM port under:

**Windows Device Manager → Ports (COM & LPT)**

Open Tera Term and select **Serial**, using:

| Setting | Value |
|---|---|
| Port | Adapter's COM port |
| Speed | 115200 |
| Data bits | 8 |
| Parity | None |
| Stop bits | 1 |
| Flow control | None |

Power on the Pi after connecting Tera Term.

Wait for the U-Boot command prompt:

```text
U-Boot>
```

An automatic `Boot failed (err=-2)` message may appear. This is expected in the current setup because U-Boot has not been configured to automatically launch an operating system.

## 6. Compile the LED Test

Open Ubuntu WSL and navigate to the repository's LED example:

```bash
cd <repo-path>/src/firmware/bootloader/examples/led-blink
```

Compile:

```bash
arm-linux-gnueabihf-gcc \
  -mcpu=arm1176jzf-s -marm -mfloat-abi=soft \
  -O1 -ffreestanding \
  -fno-pic -fno-pie -fno-stack-protector \
  -static -no-pie -nostdlib -nostartfiles \
  -Wl,-T,linker.ld -Wl,--build-id=none \
  startup.S blink.c -o test.elf
```

This generates `test.elf`.

To open the folder from Windows for file selection:

```bash
explorer.exe .
```

Copy `test.elf` to an easily accessible Windows folder, or select it directly from the WSL location.

## 7. Upload and Execute

At the U-Boot prompt, enter:

```text
loady 0x1000000 115200
```

When U-Boot reports that it is ready to receive a YMODEM transfer:

1. In Tera Term, select **File → Transfer → YMODEM → Send**.
2. Select `test.elf`.
3. Start the transfer.

A successful transfer should report a total size and return to the U-Boot prompt. Our test reported:

```text
## Total Size = 0x00001360 = 4960 Bytes
## Start Addr = 0x01000000
```

To execute the ELF:

```text
setenv autostart yes
bootelf -p 0x1000000
```

**Expected result:** The Raspberry Pi Zero W's green ACT LED blinks rapidly.

The example program runs indefinitely. To return to U-Boot for another test, disconnect and reconnect the Pi's PWR IN cable.

After restarting, upload the next ELF and repeat the commands above.

## 8. Troubleshooting

| Problem | Suggested check |
|---|---|
| No serial output | Check COM port, power, TX/RX wiring, and shared ground |
| Garbled terminal characters | Verify 115200 baud and 8N1 |
| YMODEM timeout | Confirm the YMODEM patch was applied before building U-Boot |
| `bootelf` returns immediately | Ensure `setenv autostart yes` was entered |
| Pi repeatedly restarts | Check power source, cable, and physical connections |
| LED doesn't blink | Verify ELF transfer succeeded and the executable was built for Pi Zero W |

## 9. Status

**Working:** U-Boot startup, UART communication, YMODEM ELF upload, and bare-metal LED-blinking program execution.

**Future work:** Automated deployment, reliable automated reset, and FPGA GPIO trace integration.

### References

- [U-Boot Documentation](https://docs.u-boot.org/)
- [U-Boot `loady`](https://docs.u-boot.org/en/latest/usage/cmd/loady.html)
- [U-Boot `bootelf`](https://docs.u-boot.org/en/latest/usage/cmd/bootelf.html)
- [Raspberry Pi Documentation](https://www.raspberrypi.com/documentation/)
