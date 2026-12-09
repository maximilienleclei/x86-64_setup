#!/usr/bin/python3
"""Keep NVIDIA display GPUs awake on mains; allow runtime PM on battery."""
from pathlib import Path


def apply_policy(sysfs=Path('/sys')):
    supplies = sysfs / 'class/power_supply'
    on_ac = any((supply / 'type').read_text().strip() == 'Mains'
                and (supply / 'online').read_text().strip() == '1'
                for supply in supplies.glob('*')
                if (supply / 'type').exists() and (supply / 'online').exists())
    policy = 'on' if on_ac else 'auto'
    for device in (sysfs / 'bus/pci/devices').glob('*'):
        if not (device / 'vendor').exists() or not (device / 'class').exists():
            continue
        if ((device / 'vendor').read_text().strip() != '0x10de'
                or int((device / 'class').read_text().strip(), 16) >> 16 != 3):
            continue
        control = device / 'power/control'
        if control.exists() and control.read_text().strip() != policy:
            control.write_text(policy + '\n')
        print(f'{device.name}: runtime power policy {policy} ({"AC" if on_ac else "battery"})')


if __name__ == '__main__':
    apply_policy()
