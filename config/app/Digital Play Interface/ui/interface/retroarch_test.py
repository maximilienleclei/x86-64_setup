from types import SimpleNamespace

from PyQt6.QtWidgets import QApplication

from . import retroarch


def test_worker_matches_rom_filename_without_creating_playlist(tmp_path, monkeypatch):
    _app = QApplication.instance() or QApplication([])  # Kept alive while the test runs
    rom = tmp_path / 'Display Title'
    rom.mkdir()
    (rom / 'Actual ROM (Disc 1).cue').touch()
    (rom / 'Actual ROM (Disc 2).cue').touch()
    captured = []
    monkeypatch.setattr(retroarch, 'find_saves', lambda system, names, games=(): captured.append(names) or [])
    game = SimpleNamespace(system='SwanStation', name='Display Title', title='Library Title')
    worker = retroarch._Scan(1, game, [('PlayStation', str(rom))], None)
    worker.run()
    assert {'Display Title', 'Library Title', 'Actual ROM (Disc 1)', 'Actual ROM (Disc 2)'} <= captured[0]
    assert not list(rom.glob('*.m3u'))


def test_service_drops_results_after_page_change():
    _app = QApplication.instance() or QApplication([])  # Kept alive while the test runs
    service = retroarch.RetroarchSavesService()
    results = []
    service.loaded.connect(results.append)
    service.clear()
    service._loaded(0, ['stale'])
    assert results == []
    service._loaded(1, ['current'])
    assert results == [['current']]
