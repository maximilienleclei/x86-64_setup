"""StatusPoller: Proton Drive's status as the daemon's stream sends it; nothing asked on a timer."""

import json
import threading

from save import proton_drive
from save.proton_drive import StatusPoller, SyncStatus


def _status(**over):
    base = {"state": "idle", "loggedIn": True, "activeTransfers": [], "syncingFolders": []}
    base.update(over)
    return json.dumps(base) + "\n"


def test_each_status_sent_is_reported_and_a_lost_stream_is_unknown(monkeypatch):
    done = threading.Event()
    connections = [[_status(), _status(state="syncing", syncingFolders=["consume/play/digital/content"])],
                   OSError("connection refused")]

    def connect(poller):
        if not connections:
            done.set()
            poller._stop.set()
            raise OSError("no more")
        answer = connections.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return iter(answer)

    monkeypatch.setattr(proton_drive, "_status_stream", connect)
    monkeypatch.setattr(proton_drive, "STREAM_RETRY_SECONDS", (0,))
    statuses, busy = [], []
    poller = StatusPoller(statuses.append, busy.append)
    poller.start()
    assert done.wait(5)
    poller.stop()
    assert statuses[:2] == [SyncStatus.OK, SyncStatus.SYNC]
    assert statuses[2] == SyncStatus.OFFLINE  # The stream lost: offline until it is back, as an unanswered poll was
    assert busy[0].paths == frozenset({"consume/play/digital/content"})
    assert busy[-1].paths == frozenset()


def test_nothing_is_asked_on_a_timer():
    assert not hasattr(StatusPoller, "set_poll_interval")
