from gpiozero import DigitalOutputDevice, DigitalInputDevice
from time import sleep, monotonic

x0 = DigitalOutputDevice(17)
x1 = DigitalOutputDevice(27)
start = DigitalOutputDevice(22)

y0 = DigitalInputDevice(23, pull_up=False)
y1 = DigitalInputDevice(24, pull_up=False)
done = DigitalInputDevice(25, pull_up=False)

def send_data(value):
    x0.value = value & 1
    x1.value = (value >> 1) & 1

def receive_data():
    return (y1.value << 1) | y0.value

def wait_for_done(expected, timeout=1):
    start_time = monotonic()

    while done.value != expected:
        if monotonic() - start_time >= timeout:
            raise TimeoutError("FPGA did not respond")
        sleep(0.001)

def calculate(value):
    wait_for_done(0)

    send_data(value)
    sleep(0.001)

    start.value = 1

    try:
        wait_for_done(1)
        result = receive_data()
    finally:
        start.value=0

    wait_for_done(0)

    return result

for i in range(4):
    result = calculate(i)
    print(f"Sent: {i}, Received: {result}")

    if result != (i+1) % 4:
        print("Test Failed")
        break
else: print("All tests passed")