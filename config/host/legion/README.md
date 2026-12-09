# NVIDIA idle power on Legion

`nvidia-ac-power.py` sets NVIDIA display-class PCI devices' `power/control`
to `on` while any mains adapter reports online, and to `auto` on battery.
The AMD iGPU and NVIDIA audio function retain their existing policies.
GPU clocks may still scale down normally; this prevents PCI runtime
suspension, not manual whole-machine suspend.

The Legion hardware setup installs the helper, a boot oneshot service,
and a udev rule for power-supply and NVIDIA driver-bind events. Battery
policy changes allow the GPU to suspend; an attached HDMI display or an
active application can still keep it awake.

This is a reversible mitigation experiment following the November 6 PMU
halt, not a confirmed firmware fix. Expect higher idle power use on AC.
Check `/sys/bus/pci/devices/0000:01:00.0/power/control` (`on` on AC,
`auto` on battery) and `runtime_status` without using `nvidia-smi`, which
can itself wake the GPU.

To remove this policy, disable `legion-nvidia-ac-power.service`, remove
its unit, `/etc/udev/rules.d/99-nvidia-ac-power.rules` and
`/usr/local/libexec/legion-nvidia-ac-power`, reload systemd/udev, and write
`auto` to the GPU's `power/control`. Future repository hardware setup
will reinstall it unless that setup step is removed too.
