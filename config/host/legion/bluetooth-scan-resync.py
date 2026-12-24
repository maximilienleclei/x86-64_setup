#!/usr/bin/python3
"""After sleep, make legion's Bluetooth chip listen for connections again if the kernel lost track of it.

Going to sleep, the kernel abandons a command the MT7927 hasn't answered yet, then tells it to stop
page scanning; the chip obeys but the kernel drops its reply ("unexpected event for opcode 0x0c1a"), so
it still believes the chip is page scanning and doesn't tell it again on waking. The chip then hears no
paired device calling it (a controller's reconnection) until the next reboot. Ask the chip itself,
compare with the kernel's belief, and if they differ power the adapter off and on through BlueZ: the
kernel then sets the chip up again from what it wants. Nothing is connected right after waking (the
kernel disconnects everything before sleeping), so this costs nothing.
"""
import ctypes
import fcntl
import socket
import struct
import subprocess
import time

AF_BLUETOOTH, BTPROTO_HCI, SOL_HCI, HCI_FILTER = 31, 1, 0, 2
HCIGETDEVINFO = 0x800448D3
HCI_PSCAN = 1 << 3  # The kernel's "page scan is on" flag (hci_dev_info.flags)
READ_SCAN_ENABLE, SCAN_PAGE = 0x0C19, 0x02
HCI_EVENT_PKT, EVT_CMD_COMPLETE = 0x04, 0x0E
ADAPTER = 0


def kernel_page_scan(dev: int = ADAPTER) -> bool | None:
    """What the kernel believes; None when there is no such adapter or it is down."""
    with socket.socket(AF_BLUETOOTH, socket.SOCK_RAW, BTPROTO_HCI) as sock:
        info = bytearray(struct.pack("<H", dev) + bytes(200))
        try:
            fcntl.ioctl(sock.fileno(), HCIGETDEVINFO, info)
        except OSError:
            return None
    flags, = struct.unpack_from("<I", info, 2 + 8 + 6)  # After dev_id, name[8], bdaddr
    if not flags & 1:  # HCI_UP
        return None
    return bool(flags & HCI_PSCAN)


def chip_page_scan(dev: int = ADAPTER) -> bool:
    """What the chip says, from its own Scan Enable setting."""
    with socket.socket(AF_BLUETOOTH, socket.SOCK_RAW, BTPROTO_HCI) as sock:
        # Python's bind() takes no HCI channel: bind to the device's raw channel through libc
        address = struct.pack("<HHH", AF_BLUETOOTH, dev, 0)
        if ctypes.CDLL(None, use_errno=True).bind(sock.fileno(), address, len(address)):
            raise OSError(ctypes.get_errno(), "bind hci")
        sock.setsockopt(SOL_HCI, HCI_FILTER, struct.pack("<IIIH2x", 1 << HCI_EVENT_PKT, 1 << EVT_CMD_COMPLETE, 0, 0))
        sock.settimeout(3)
        sock.send(struct.pack("<BHB", 1, READ_SCAN_ENABLE, 0))
        while True:
            reply = sock.recv(260)  # type, event, length, ncmd, opcode, status, scan enable
            if reply[1] == EVT_CMD_COMPLETE and struct.unpack_from("<H", reply, 4)[0] == READ_SCAN_ENABLE:
                return bool(reply[7] & SCAN_PAGE)


def power(on: bool) -> None:
    subprocess.run(["busctl", "set-property", "org.bluez", f"/org/bluez/hci{ADAPTER}", "org.bluez.Adapter1",
                    "Powered", "b", "true" if on else "false"], check=True)


def main() -> None:
    for attempt in range(2):
        believed = kernel_page_scan()
        if believed is None:
            print("Bluetooth is off: nothing to check")
            return
        actual = chip_page_scan()
        if believed == actual:
            print(f"The chip and the kernel agree: page scan {'on' if actual else 'off'}")
            return
        if attempt == 0:
            # The kernel finishes its resume before the system thaws: recheck once, briefly, before acting,
            # so a paired device that reconnects on waking (headphones, ~3 s) isn't caught by the restart
            time.sleep(0.5)
    print(f"The kernel believes page scan is {'on' if believed else 'off'}, the chip says"
          f" {'on' if actual else 'off'}: restarting the adapter")
    power(False)
    power(True)
    time.sleep(1)  # Powering on is the kernel's to finish
    print(f"After the restart: kernel {kernel_page_scan()}, chip {chip_page_scan()}")


if __name__ == "__main__":
    main()
