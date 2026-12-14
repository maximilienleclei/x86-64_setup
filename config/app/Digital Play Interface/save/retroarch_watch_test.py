import json

from save import retroarch_watch


class FakeSyncthing:
    def __init__(self, modified_by):
        self.modified_by = modified_by
        self.names = {}

    def __call__(self, path, timeout=10):
        assert path.startswith("db/file?folder=consume%23play%23digital%23app%23RetroArch&file=")
        return {"global": {"modifiedBy": self.modified_by}}

    def device(self, short_id):
        return {"AUDBWPP": "s10", "AEPV3AF": "desktop"}.get(short_id)


def test_a_save_an_android_device_made_is_recorded_as_its(tmp_path, monkeypatch):
    monkeypatch.setattr(retroarch_watch, "RETROARCH_SAVES", tmp_path)
    save = tmp_path / "saves/Mesen/Zelda II: The Adventure of Link.srm"
    save.parent.mkdir(parents=True)
    save.write_bytes(b"progress")
    retroarch_watch.arrived(FakeSyncthing("AUDBWPP"), "saves/Mesen/Zelda II∶ The Adventure of Link.srm", "AEPV3AF")
    records = json.loads((tmp_path / ".played/android.json").read_text())
    assert [c["machine"] for c in records["saves/Mesen/Zelda II: The Adventure of Link.srm"]] == ["s10"]


def test_the_desktops_own_version_is_not_an_android_devices(tmp_path, monkeypatch):
    monkeypatch.setattr(retroarch_watch, "RETROARCH_SAVES", tmp_path)
    save = tmp_path / "saves/Mesen/Zelda.srm"
    save.parent.mkdir(parents=True)
    save.write_bytes(b"progress")
    retroarch_watch.arrived(FakeSyncthing("AEPV3AF"), "saves/Mesen/Zelda.srm", "AEPV3AF")
    assert not (tmp_path / ".played").exists()


def test_only_the_saves_are_watched():
    assert retroarch_watch.wanted("saves/Mesen/Zelda.srm")
    assert retroarch_watch.wanted("system/pcsx2/memcards/Mcd001.ps2")
    assert retroarch_watch.wanted("saves/MAME/mame/nvram/centiped/earom")
    assert not retroarch_watch.wanted("saves/MAME/mame/cfg/centiped.cfg")
    assert not retroarch_watch.wanted("saves/Azahar/Azahar/shaders/vulkan/transferable/0004000000030100_fs.vkch")
    assert not retroarch_watch.wanted("config/retroarch.cfg")
