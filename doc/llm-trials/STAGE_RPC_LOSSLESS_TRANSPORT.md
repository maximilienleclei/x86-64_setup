# Lossless RPC transport and retained upload memory

This experiment extends the pinned host-stage runtime with two independent,
opt-in changes. It preserves model weights, graph operations, ordering and MTP
verification. The private RPC wire protocol is now 78; the stage function API
and original backend ABI are unchanged.

## Packet compression

`--stage-compress` enables `GGML_RPC_STAGE_COMPRESS=1` on desktop. After the
existing stage packet is serialized, LZ4 compresses its bytes. A new RPC command
carries an eight-byte original-size header and the compressed payload. Legion
reconstructs the original packet before passing it to the unchanged stage
validator and executor. Compression does not cache a graph or approximate any
activation, weight or KV value.

Packets smaller than 64 KiB, or those saving less than 5%, use the original raw
stage command. Both received packets and decompressed output are capped at
256 MiB, checked before allocation. Invalid framing or decompression closes the
connection without replaying model work. The protocol bump prevents an older
worker from being used accidentally.

Stage traces record actual `wire_bytes`, `raw_bytes`, `compressed`, `compress_us`
and `decompress_us`, alongside the existing execution times. The model benchmark
rejects a compression result if no measured compressed stage actually ran.

## Upload staging reclamation

`--trim-load-staging` enables `GGML_VK_TRIM_LOAD_STAGING=1`. Vulkan can retain a
large pinned host buffer after synchronous model uploads. At graph entry, the
opt-in path takes the device mutex, waits for submitted work to finish, and
releases that device-wide staging buffer if it exceeds 64 MiB. A later transfer
can recreate a buffer of the size it needs. Per-context asynchronous staging is
kept separate and is not released by this path.

This targets RAM pressure, rather than increasing VRAM capacity. Its value
must be measured separately from compression, especially when CPU weights are
file-backed and near the host's RAM limit.

## Validation

The build produces these checks under `/home/max/app/Local AI/flash-next`:

```sh
"/home/max/app/Local AI/flash-next/stage-codec-smoke"
"/home/max/app/Local AI/flash-next/vulkan-staging-smoke"
GGML_VK_TRIM_LOAD_STAGING=1 "/home/max/app/Local AI/flash-next/vulkan-staging-smoke"
python3 "app/Local AI/stage_rpc/check.py" --local-rpc-copies --compress
python3 "app/Local AI/stage_rpc/check.py" --local-rpc-copies --compress --cuda-graphs
```

The codec check covers eight exact compressed round trips, thirteen raw
fallbacks, and malformed/truncated/oversized framing. The Vulkan check updates
96 MiB inputs across four rounds and two contexts, including asynchronous
uploads and graph execution. All 25,165,824 float values match exactly on each
of eight evaluations, with trimming both off and on. Logs confirm actual
96 MiB staging releases.

The remote integration check alternates twelve additions across real CUDA and
CPU backends, changes 16,384 input values across four rounds, and reuses graphs
and buffers with stage execution off and on. Compressed checks require an
actual compressed stage. These passed with CUDA graphs disabled and enabled.
This does not establish that CUDA graphs work for every model graph.

## Hardware tuning controls

The trial helper also exposes `--threads`, `--threads-batch`, `--rpc-threads`,
`--rpc-cpu-set` and experimental `--cuda-graphs`. CPU affinity is applied with
`taskset` to the Legion worker and its threads. CUDA graph capture is disabled
by default; the explicit flag removes that disabling environment variable.
The probe and benchmark record the actual remote command, selected environment
and allowed CPU list. These controls do not automatically select a configuration.

The benchmark records local process disk reads and page faults per measured
case, and server errors across the entire run, including warm-ups. Comparisons
keep the quant, allocated context and workload fixed unless explicitly comparing
quants. A context allocation alone is not an occupied-context performance test.

## Initial Q4_K_XL measurements

All three runs use the same Q4 6,6 placement with layer 30's down tensor on CPU,
MTP3, 51,200 allocated context and warmed, uncached short workloads. The inputs
occupy 56–482 tokens; these are not occupied-50K results.

| Mode | Inventory tok/s | Code tok/s | Follow-up tok/s | Tool-call tok/s |
|---|---:|---:|---:|---:|
| Protocol 78, options off | 14.78 | 19.50 | 15.14 | 18.22 |
| Staging trim only | 14.19 | 19.30 | 15.02 | 17.14 |
| Compression and trim | 16.66 | 23.66 | 18.67 | 22.04 |

Every request and output matched the Q4 control in all four cases, including
parsed tool arguments. No server errors were reported, including warm-ups.
Stage packet bytes fell 83.8%, 86.7%, 77.0% and 75.1% respectively. Actual
compressed stages executed in every measured case. Code generation increased
21.3% relative to the revised-runtime control.

No model run emitted a staging-trim event. It therefore showed no benefit for
this model/load path and should not be credited for the compression result.
It remains an opt-in diagnostic, with its independent tensor check; it is not
required for compressed inference. File-cache and GPU memory placement varied
between restarts, so these individual short runs should not be treated as
precise estimates for every workload. The consistent gains and measured byte
reduction support further testing on IQ4 and occupied contexts.

Runtime fingerprints, actual remote configurations, per-case disk/page-fault
counters, comparisons and memory snapshots are in
[lossless-results.json](stage-rpc-lossless-results.json).
