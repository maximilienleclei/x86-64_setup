"""The launch options the interface takes from other players' reports (play/player_suggestions.py): only these, each
with what it does. A launch option can run any command, so nothing else of a report is ever used. Checked again
when a game starts (parse()): what was chosen is in a file."""

import re

# Left out, as they'd change nothing here: PROTON_FORCE_LARGE_ADDRESS_AWARE (Proton's default), PROTON_NO_NTSYNC (the
# sandbox has no ntsync), PROTON_NO_ESYNC (fsync comes first; parse() turns both off), what Proton no longer reads
# (PROTON_NO_D3D12, PROTON_MEDIA_USE_GST).
# Environment variables: the values allowed (all of it must match), what it does
VARIABLES = {
    "PROTON_USE_WINED3D": ("1", "older graphics translation (OpenGL)"),
    "PROTON_ENABLE_WAYLAND": ("1", "draws through Wayland, not XWayland"),
    "PROTON_NO_FSYNC": ("1", "without fast thread waiting (fsync)"),
    "PROTON_USE_WOW64": ("1", "32-bit games in 64-bit mode"),
    "PROTON_NO_D3D10": ("1", "without DirectX 10"),
    "PROTON_NO_D3D11": ("1", "without DirectX 11"),
    "PROTON_HIDE_NVIDIA_GPU": ("[01]", "whether the game sees an NVIDIA card"),
    "PROTON_PREFER_SDL": ("1", "controllers through SDL"),
    "PULSE_LATENCY_MSEC": (r"\d{1,3}", "a longer sound buffer"),
    "VKD3D_DISABLE_EXTENSIONS": (r"VK_\w+(,VK_\w+)*", "without some graphics extensions"),
    "SteamDeck": ("1", "the game takes this for a Steam Deck"),
    "WINE_CPU_TOPOLOGY": (r"\d{1,2}:\d{1,2}(,\d{1,2})*", "fewer processor cores"),
    "VKD3D_CONFIG": (r"[a-z0-9_]+(,[a-z0-9_]+)*", "DirectX 12 translation settings"),
    # (Only what play/vram.py puts in: DXVK reads several settings from it)
    "DXVK_CONFIG": (r"dxgi\.maxDeviceMemory=\d{3,6}", "the game is told of less graphics memory"),
}
# One value of VKD3D_CONFIG alone, said better than "DirectX 12 translation settings"
_VKD3D = {"nodxr": "without ray tracing", "no_upload_hvv": "DirectX 12's uploads kept out of graphics memory"}
# Suggested for many games that run well without it: rather a taste than a repair
TASTE = "PROTON_ENABLE_WAYLAND=1"
# The game's own arguments (any letter case)
ARGUMENTS = {
    **dict.fromkeys(("-dx9", "-d3d9"), "DirectX 9"),
    **dict.fromkeys(("-dx11", "-d3d11", "-force-d3d11", "--use-d3d11"), "DirectX 11"),
    **dict.fromkeys(("-dx12", "-d3d12", "-force-d3d12"), "DirectX 12"),
    **dict.fromkeys(("-vulkan", "-force-vulkan"), "Vulkan graphics"),
    **dict.fromkeys(("-nolauncher", "-skiplauncher", "-skip_launcher", "--launcher-skip", "--no-launcher"), "skips the launcher"),
    **dict.fromkeys(("-windowed", "-window"), "in a window"),
}


def known(option: str) -> str | None:
    """What the option does; None: not one of these."""
    name, equals, value = option.partition("=")
    if equals:
        if name == "VKD3D_CONFIG" and value in _VKD3D:
            return _VKD3D[value]
        allowed, what = VARIABLES.get(name, (None, None))
        return what if allowed and re.fullmatch(allowed, value, re.ASCII) else None
    return ARGUMENTS.get(option.lower())


def clash(one: str, other: str) -> bool:
    """They can't both be on: a variable has one value, a game draws with one graphics interface."""
    if "=" in one and "=" in other:
        return one != other and one.partition("=")[0] == other.partition("=")[0]
    if "=" in one or "=" in other:
        variable, argument = (one, other) if "=" in one else (other, one)
        without, graphics = known(variable), known(argument)
        return without is not None and without == f"without {graphics}"
    return one != other and all((known(o) or "").startswith(("DirectX", "Vulkan")) for o in (one, other))


def found_in(launch_options: str) -> set[str]:
    """The known ones in what a player wrote ("PROTON_NO_FSYNC=1 mangohud %command% -dx11")."""
    before, command, after = launch_options.partition("%command%")
    words = [w for w in before.split() if "=" in w] + (after.split() if command else [])
    options = set()
    for word in words:
        name, equals, value = word.partition("=")
        value = value.strip("\"'")
        if name.startswith("VKD3D_"):  # One list, whatever order a player wrote it in
            value = ",".join(sorted(value.split(",")))
        option = f"{name}={value}" if equals else word.lower()
        if known(option):
            options.add(option)
    return options


def parse(options: list[str]) -> tuple[dict[str, str], list[str]]:
    """(environment variables, arguments) of the known ones."""
    good = [o for o in options if isinstance(o, str) and known(o)]
    variables = dict(o.split("=", 1) for o in good if "=" in o)
    if "PROTON_NO_FSYNC" in variables:
        variables["PROTON_NO_ESYNC"] = "1"  # (Proton would use that instead)
    return variables, [o for o in good if "=" not in o]
