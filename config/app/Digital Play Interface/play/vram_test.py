"""A game that ran out of graphics memory (play/vram.py): what says so, its steps, kept per game (play/proton.py)."""

import subprocess

import paths
from play import proton, proton_options, vram
from play.proton import Choice

V19 = "GE-Proton11-19-x86_64"

# As NVIDIA's driver writes them (kakra/ogkm-experimental's evidence, numbers changed)
VA_SPACE = "NVRM: dmaAllocMapping_GM107: can't update VA space for mapping @vaddr=0x21c3c0000"
NO_MEMORY = ("NVRM: GPU0 nvCheckOkFailedNoLog: Check failed: Out of memory [NV_ERR_NO_MEMORY] (0x00000051) returned "
             "from _memdescAllocInternal(pMemDesc) @ mem_desc.c:1359")
RETRIED = "NVRM: GPU0 sysmemConstruct_IMPL: Sysmem alloc of 0x200000 bytes with page size 0x200000 failed, retrying with page size 0x1000."
LEGION = ("NVRM: GPU0 nvAssertOkFailedNoLog: Assertion failed: Invalid data passed [NV_ERR_INVALID_DATA] (0x00000025) "
          "returned from PlatformRequestHandler failed to get target temp from SBIOS @ platform_request_handler_ctrl.c:2175")


def test_the_kernel_lines_that_say_memory_ran_out():
    text = "\n".join([LEGION, RETRIED, VA_SPACE, NO_MEMORY, VA_SPACE, "usb 1-2: new device"])
    assert vram.kernel_lines(text) == [VA_SPACE, NO_MEMORY]  # Each once; not what the driver recovers from itself
    assert vram.kernel_lines(LEGION) == []


def _journal(monkeypatch, text, seen=None):
    def run(args, **_):
        if seen is not None:
            seen.append(args)
        return subprocess.CompletedProcess(args, 0, text, "")
    monkeypatch.setattr(vram.subprocess, "run", run)


def test_trouble_from_the_kernel_of_the_session(monkeypatch, tmp_path):
    seen = []
    _journal(monkeypatch, f"{VA_SPACE}\n{VA_SPACE.replace('21c3', '31c3')}\n", seen)
    why = vram.trouble(1000.5, 2000.2, tmp_path / "none.log")
    assert why.startswith("The graphics driver ran out of memory (2 times): NVRM: dmaAllocMapping")
    assert "--since=@1000" in seen[0] and "--until=@2001" in seen[0] and "--dmesg" in seen[0]


def test_trouble_from_proton_else_nothing(monkeypatch, tmp_path):
    _journal(monkeypatch, LEGION)
    log = tmp_path / "g.log"
    log.write_text("err:vkd3d: Something.\n")
    assert vram.trouble(0, 1, log) is None
    log.write_text("err:   DxvkMemoryAllocator: Memory allocation failed\n")
    assert vram.trouble(0, 1, log) == "Proton said the graphics card ran out of memory."


def test_no_journal_no_trouble(monkeypatch, tmp_path):
    def fails(*_, **__):
        raise FileNotFoundError("journalctl")
    monkeypatch.setattr(vram.subprocess, "run", fails)
    assert vram.trouble(0, 1, tmp_path / "none.log") is None


def test_the_steps_and_their_options():
    assert vram.options(0, 12227) == ()
    assert vram.options(1, 12227) == ("VKD3D_CONFIG=no_upload_hvv",)
    assert vram.options(2, 12227) == ("VKD3D_CONFIG=no_upload_hvv", "DXVK_CONFIG=dxgi.maxDeviceMemory=10392")
    assert vram.options(3, 12227) == ("VKD3D_CONFIG=no_upload_hvv", "DXVK_CONFIG=dxgi.maxDeviceMemory=8558")
    assert vram.options(9, 12227) == vram.options(3, 12227)
    assert vram.options(3, None) == ("VKD3D_CONFIG=no_upload_hvv",)  # Card unknown: no budget
    for option in vram.options(3, 12227):  # The launch options of the one list, checked at each start
        assert proton_options.known(option)
    assert proton_options.parse(list(vram.options(2, 16368)))[0] == {
        "VKD3D_CONFIG": "no_upload_hvv", "DXVK_CONFIG": "dxgi.maxDeviceMemory=13912"}
    assert vram.describe(1) == "DirectX 12's uploads kept out of graphics memory"
    assert vram.describe(3) == "told the graphics card has 70% of its memory"


def test_one_vkd3d_config_of_both():
    assert vram.merged(("VKD3D_CONFIG=nodxr", "-dx11"), vram.options(2, 1000)) == (
        "-dx11", "DXVK_CONFIG=dxgi.maxDeviceMemory=850", "VKD3D_CONFIG=no_upload_hvv,nodxr")
    assert vram.merged(("-dx11",), ()) == ("-dx11",)


def test_card_memory(monkeypatch, tmp_path):
    monkeypatch.setattr(vram.subprocess, "run", lambda args, **_: subprocess.CompletedProcess(args, 0, "12227\n", ""))
    assert vram.card_mib() == 12227

    def no_nvidia(*_, **__):
        raise FileNotFoundError("nvidia-smi")
    monkeypatch.setattr(vram.subprocess, "run", no_nvidia)
    monkeypatch.setattr(vram, "_DRM", tmp_path)
    for card, size in (("card0", 512 * 2**20), ("card1", 16368 * 2**20)):  # The integrated one, the card
        (tmp_path / card / "device").mkdir(parents=True)
        (tmp_path / card / "device" / "mem_info_vram_total").write_text(f"{size}\n")
    assert vram.card_mib() == 16368


def test_each_time_it_runs_out_one_step_more_until_undone():
    (paths.PROTON_VERSIONS / V19).mkdir(parents=True)
    (paths.PROTON_VERSIONS / V19 / "proton").touch()
    proton.choose("g", None, ("-dx11",))
    assert proton.ran_out_of_memory("g", "Proton said so.", 12227) == 1
    choice = proton.choice("g")
    assert (choice.saving, choice.saving_why, choice.card, choice.changed) == (1, "Proton said so.", 12227, True)
    assert choice.launch_options == ("-dx11", "VKD3D_CONFIG=no_upload_hvv") and choice.options == ("-dx11",)
    proton.record_run("g", V19, proton.PROVEN_SECONDS)  # It works so: it stays so
    assert proton.ran_out_of_memory("g", "Again.", None) == 2  # (The card known from before)
    assert proton.choice("g").launch_options == ("-dx11", "DXVK_CONFIG=dxgi.maxDeviceMemory=10392",
                                                 "VKD3D_CONFIG=no_upload_hvv")
    assert proton.ran_out_of_memory("g", "Again.", 12227) == 3
    assert proton.ran_out_of_memory("g", "Again.", 12227) == 3  # The last step
    proton.choose("g", None, ("-dx11",))  # Something else chosen: it keeps saving
    assert proton.choice("g").saving == 3
    proton.choose("g", None, ("-dx11",), saving=False)  # Undone
    assert proton.choice("g") == Choice(V19, None, V19, options=("-dx11",), proven=True)
