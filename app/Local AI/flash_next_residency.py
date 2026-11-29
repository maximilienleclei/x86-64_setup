#!/usr/bin/env python3
"""Snapshot live trial CPU tensor file-cache residency without reading weights.

Uses Linux mincore and the pinned runtime's GGUF reader. Residency is a point
in time observation, not a guarantee that pages remain resident during decode.
GPU/remote copies cannot be inferred from their source files' cache residency.
"""
import argparse
import ctypes
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path('/home/max/app/Local AI/flash-next')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--label', required=True)
    parser.add_argument('--touch-cpu', action='store_true',
                        help='Read one byte per local CPU weight page before sampling')
    args = parser.parse_args()
    unit=os.environ.get('LLM_SERVER_UNIT','x86-64-setup-flash-next-trial.service')
    pid = subprocess.check_output(['systemctl', '--user', 'show',unit,'-p','MainPID','--value'],text=True).strip()
    if unit=='x86-64-setup-llm-server.service':
        pid=str(json.loads((ROOT.parent/'server-process.json').read_text())['pid'])
    command = (Path('/proc') / pid / 'cmdline').read_bytes().decode().strip('\0').split('\0')
    if command[command.index('--n-gpu-layers') + 1] != '99':
        parser.error('This probe requires the trial hybrid placement with all default layers offloaded.')
    model = Path(command[command.index('--model') + 1])
    overrides = command[command.index('--override-tensor') + 1]
    # Commas in a regex are unsupported here; trial-generated patterns use |.
    rules = [(re.compile(pattern), target) for pattern, target in
             (entry.rsplit('=', 1) for entry in overrides.split(','))]
    sys.path.insert(0, str(ROOT / 'stage-source/gguf-py'))
    from gguf import GGUFReader
    import numpy as np

    page = os.sysconf('SC_PAGE_SIZE')
    libc = ctypes.CDLL(None, use_errno=True)
    libc.mincore.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p]
    libc.mincore.restype = ctypes.c_int
    shards = sorted(model.parent.glob(model.name.split('-00001-of-')[0] + '-*-of-*.gguf'))
    readers = [GGUFReader(path) for path in shards]
    selected = []
    for path, reader in zip(shards, readers):
        for tensor in reader.tensors:
            target = next((target for pattern, target in rules if pattern.search(tensor.name)), None)
            if target == 'CPU' or tensor.name == 'token_embd.weight':
                group = 'local_cpu_weights'
            elif tensor.name == 'per_layer_token_embd.weight':
                group = 'lazy_lookup'
            else:
                continue
            selected.append((path, reader, tensor, group))
    if args.touch_cpu:
        for _, reader, tensor, group in selected:
            if group == 'local_cpu_weights':
                # Deliberately fault CPU weights only; never prefetch the lookup table.
                reader.data[tensor.data_offset:tensor.data_offset + tensor.n_bytes:page].sum(dtype=np.uint64)
    rows = []
    for path, reader, tensor, group in selected:
        address = int(reader.data.ctypes.data) + tensor.data_offset
        start = address // page * page
        size = ((address + tensor.n_bytes + page - 1) // page) * page - start
        vector = (ctypes.c_ubyte * (size // page))()
        if libc.mincore(start, size, vector):
            raise OSError(ctypes.get_errno(), 'mincore failed')
        resident = sum(value & 1 for value in vector) * page
        rows.append({'name': tensor.name, 'file': path.name, 'group': group,
                     'weight_bytes': tensor.n_bytes, 'page_bytes': size, 'resident_page_bytes': resident})
    summary = {}
    for group in ['local_cpu_weights', 'lazy_lookup']:
        subset = [row for row in rows if row['group'] == group]
        summary[group] = {key: sum(row[key] for row in subset)
                          for key in ['weight_bytes', 'page_bytes', 'resident_page_bytes']}
        summary[group]['resident_fraction'] = (summary[group]['resident_page_bytes'] /
                                               summary[group]['page_bytes'])
    report = {'label': args.label, 'pid': int(pid), 'model': str(model),
              'command': command, 'touched_cpu': args.touch_cpu,
              'timestamp_ns': time.time_ns(), 'summary': summary, 'tensors': rows,
              'note': 'File-cache snapshot only; source residency says nothing about GPU/remote copies.'}
    path = ROOT / f'residency-{args.label}-{report["timestamp_ns"]}.json'
    path.write_text(json.dumps(report, indent=2) + '\n')
    print(path)
    print(json.dumps(summary), flush=True)


if __name__ == '__main__':
    main()
