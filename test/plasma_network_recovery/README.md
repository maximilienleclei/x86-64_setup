These native Qt test exercise the patched KDE source rather than checking patch
text. They cover initial download failure, retries through the event loop,
bounded backoff, forecast retention and timestamps, successful recovery, and
turning weather updates off. The weather transport is replaced with a request
counter; no network changes or VPN disconnects are needed.

On the configured Arch system, extract the matching kdeplasma-addons release,
apply `config/system/Plasma/package/kdeplasma-addons/envcan-weather-crash-guard.patch` with `patch -p1`,
then run from the repository root:

```sh
cmake -S test/plasma_network_recovery -B /tmp/plasma-recovery-tests \
  -DPLASMA_SOURCE=/absolute/path/to/patched/kdeplasma-addons
cmake --build /tmp/plasma-recovery-tests -j 4
ctest --test-dir /tmp/plasma-recovery-tests --output-on-failure
```

The test build uses the installed Plasma weather/PoTD libraries and KDE/Qt
development packages. Use source matching those installed libraries.

The package patch keeps its existing filename so the installer, package cache,
and upgrade hook continue to manage it together with the EnvCan crash guard.
The wallpaper already retains its disk cache; the patch adds retries to initial
client downloads, which bypass the engine's retry scheduling. Weather retains
its last successful observation in memory, records timestamps only on success,
and retries failures separately from the normal refresh interval. Retry delays
are 5, 10, 20, 40, then 60 seconds until recovery. Weather avoids adding
duplicate requests to the reconnect queue while Qt reports the network offline.
This also handles VPN changes
that do not generate a Qt reachability transition. It does not enforce VPN-only
network access: Proton's existing kill switch remains responsible for that.
