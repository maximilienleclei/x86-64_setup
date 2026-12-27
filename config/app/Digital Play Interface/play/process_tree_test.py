import os
import subprocess

from play import process_tree


def _process(proc, pid, parent, nspid=None):
    folder = proc / str(pid)
    folder.mkdir()
    lines = ["Name:\tx", f"PPid:\t{parent}"]
    lines.append("NSpid:\t" + "\t".join(str(value) for value in (nspid or [pid])))
    (folder / "status").write_text("\n".join(lines) + "\n")


def test_a_game_is_its_process_and_all_under_it_with_their_sandboxes_pids(tmp_path):
    _process(tmp_path, 1, 0)
    _process(tmp_path, 100, 1)            # The interface's start of the game
    _process(tmp_path, 101, 100)          # bwrap
    _process(tmp_path, 102, 101, [102, 1])   # The sandbox's first process
    _process(tmp_path, 103, 102, [103, 7])   # The game, pid 7 in its sandbox
    _process(tmp_path, 200, 1)            # Something else
    _process(tmp_path, 201, 200, [201, 7])  # Another sandbox's pid 7: not the game's
    (tmp_path / "self").mkdir()           # Not a process
    assert process_tree.pids(100, tmp_path) == {100, 101, 102, 1, 103, 7}


def test_a_root_gone_is_still_itself(tmp_path):
    assert process_tree.pids(42, tmp_path) == {42}


def test_the_real_proc_finds_a_child():
    child = subprocess.Popen(["sleep", "5"])
    try:
        assert {os.getpid(), child.pid} <= process_tree.pids(os.getpid())
    finally:
        child.kill()
        child.wait()
