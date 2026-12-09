import importlib.util
from pathlib import Path
import tempfile
import unittest


source = Path(__file__).parents[1] / 'config/Host/legion/nvidia-ac-power.py'
spec = importlib.util.spec_from_file_location('legion_gpu_power', source)
power = importlib.util.module_from_spec(spec)
spec.loader.exec_module(power)


class LegionGpuPowerTests(unittest.TestCase):
    def test_ac_unplug_replug_preserves_other_devices(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            def put(path, value):
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(value)
                return target
            online = put('class/power_supply/ADP0/online', '1')
            put('class/power_supply/ADP0/type', 'Mains')
            # An online USB supply is not the laptop's mains adapter.
            put('class/power_supply/USB/type', 'USB')
            put('class/power_supply/USB/online', '1')
            for device, vendor, cls in [('gpu', '0x10de', '0x030000'),
                                       ('audio', '0x10de', '0x040300'),
                                       ('amd', '0x1002', '0x030000')]:
                put(f'bus/pci/devices/{device}/vendor', vendor)
                put(f'bus/pci/devices/{device}/class', cls)
                put(f'bus/pci/devices/{device}/power/control', 'auto')
            control = root / 'bus/pci/devices/gpu/power/control'
            for adapter, expected in [('1', 'on'), ('0', 'auto'), ('1', 'on')]:
                online.write_text(adapter)
                power.apply_policy(root)
                self.assertEqual(control.read_text().strip(), expected)
                for other in ('audio', 'amd'):
                    self.assertEqual((root / f'bus/pci/devices/{other}/power/control').read_text(), 'auto')


if __name__ == '__main__':
    unittest.main()
