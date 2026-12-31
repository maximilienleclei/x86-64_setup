import importlib
import importlib.util
import json
import math
import threading
import socket
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from util.shell import PROJECT_ROOT
from util.testing import fake_build

services = importlib.import_module("build.nb_setup_app_services")

spec = importlib.util.spec_from_file_location("pi_remote", PROJECT_ROOT / "config/app/Pi/remote.py")
remote = importlib.util.module_from_spec(spec)
spec.loader.exec_module(remote)

FAKE_PI = PROJECT_ROOT / "test/fixtures/fake_pi_rpc.py"


class InstallTests(unittest.TestCase):
    def test_hub_runs_in_the_desktop_session(self) -> None:
        with fake_build() as build:
            services.setup_pi_remote()
            unit = "x86-64-setup-pi-remote.service"
            text = build.read(f"/etc/systemd/user/{unit}")
            self.assertIn("/usr/local/lib/x86-64-setup-pi/remote.py", text)
            self.assertTrue(build.path(f"/etc/systemd/user/graphical-session.target.wants/{unit}").is_symlink())


class BlockTests(unittest.TestCase):
    def test_an_answer_with_thinking_and_a_tool_call(self) -> None:
        message = {"role": "assistant", "stopReason": "toolUse", "content": [
            {"type": "thinking", "thinking": " Hmm "},
            {"type": "text", "text": "Listing"},
            {"type": "toolCall", "name": "bash", "arguments": {"command": "ls -la"}},
            {"type": "toolCall", "name": "edit", "arguments": {"path": "a", "old": "x", "new": "y"}},
        ]}
        blocks = remote.message_blocks(message)
        self.assertEqual([b["kind"] for b in blocks], ["thinking", "assistant", "tool_call", "tool_call"])
        self.assertEqual(blocks[0]["text"], "Hmm")
        self.assertEqual((blocks[2]["title"], blocks[2]["text"]), ("bash", "ls -la"))
        self.assertEqual(json.loads(blocks[3]["text"]), {"path": "a", "old": "x", "new": "y"})

    def test_failures_show(self) -> None:
        failed = remote.message_blocks({"role": "assistant", "content": [], "stopReason": "error", "errorMessage": "boom"})
        self.assertEqual(failed, [remote.block("error", "boom", error=True)])
        result = remote.message_blocks({"role": "toolResult", "toolName": "bash", "isError": True,
                                        "content": [{"type": "text", "text": "no such file"}]})
        self.assertEqual(result, [remote.block("tool_result", "no such file", "bash", error=True)])

    def test_long_output_is_cut(self) -> None:
        text = remote.block("tool_result", "x" * (remote.MAX_TEXT + 5))["text"]
        self.assertTrue(text.endswith("(5 more characters)"))

    def test_the_system_prompt_is_not_shown(self) -> None:
        self.assertEqual(remote.message_blocks({"role": "system", "content": "You are Pi"}), [])


class AccessTests(unittest.TestCase):
    def test_only_listed_devices(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            devices = Path(directory) / "remote-devices"
            self.assertFalse(remote.device_allowed("phone-19", devices))
            devices.write_text("# Pi Remote\nphone-19\n")
            self.assertTrue(remote.device_allowed("phone-19", devices))
            self.assertFalse(remote.device_allowed("phone-20", devices))
            self.assertFalse(remote.device_allowed(None, devices))


class FolderTests(unittest.TestCase):
    def test_recent_session_folders_first_then_projects(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            projects, sessions = root / "produce", root / "sessions"
            for name in ("b_project", "a_project", "[Archived]", ".hidden"):
                (projects / name).mkdir(parents=True)
            sessions.mkdir()
            for index, cwd in enumerate((str(projects / "b_project"), "/tmp", str(root / "gone"))):
                file = sessions / f"{index}.jsonl"
                file.write_text(json.dumps({"type": "session", "cwd": cwd}) + "\n")
                os.utime(file, (1000 + index, 1000 + index))
            names = [f["name"] for f in remote.folders(projects, sessions)]
            self.assertEqual(names, ["b_project", "a_project"])

    def test_any_folder_can_be_browsed_and_picked(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            for name in ("b", "A", ".hidden"):
                (root / name).mkdir()
            (root / "file").write_text("")
            listing = remote.browse(str(root))
            self.assertEqual(listing["path"], str(root))
            self.assertEqual(listing["parent"], str(root.parent))
            self.assertEqual([f["name"] for f in listing["folders"]], ["A", "b"])
            self.assertIsNone(remote.browse("/")["parent"])
            self.assertEqual(remote.workspace(str(root / "b" / "..")), str(root))
            for bad in (str(root / "file"), str(root / "gone"), "relative", None):
                self.assertIsNone(remote.workspace(bad))
            with self.assertRaises(OSError):
                remote.browse(str(root / "file"))


class PresetTests(unittest.TestCase):
    def test_claude_models_follow_the_local_presets(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / "llm.py"
            fake.write_text("import json; print(json.dumps([{'name': 'small-64k', 'context': 65536, 'tps': 50.4}]))\n")
            with patch.object(remote, "LLM", str(fake)):
                offered = remote.presets()
        self.assertEqual(offered[0], {"name": "small-64k", "label": "small-64k | 64K | ~50 tok/s"})
        self.assertEqual([p["name"] for p in offered[1:]], [name for name, _ in remote.CLAUDE])
        self.assertTrue(all(p["label"].endswith("| Anthropic") for p in offered[1:]))


class SavedTests(unittest.TestCase):
    def test_saved_conversations_newest_first_with_title_and_model(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project, sessions = root / "project", root / "sessions"
            project.mkdir(); sessions.mkdir()
            def save(name, cwd, entries, mtime):
                file = sessions / f"{name}.jsonl"
                lines = [{"type": "session", "id": name, "cwd": cwd}, *entries]
                file.write_text("".join(json.dumps(line) + "\n" for line in lines))
                os.utime(file, (mtime, mtime))
            chat = [{"type": "model_change", "modelId": "small-preset"},
                    {"type": "message", "message": {"role": "system", "content": "rules"}},
                    {"type": "message", "message": {"role": "user", "content": [{"type": "text", "text": "fix  the\nbuild"}]}},
                    {"type": "message", "message": {"role": "assistant", "content": [{"type": "text", "text": "done"}]}}]
            save("old", str(project), chat, 1000)
            save("new", str(project), chat, 2000)
            save("empty", str(project), chat[:2], 3000)
            save("elsewhere", "/tmp", chat, 4000)
            save("gone", str(root / "gone"), chat, 5000)
            found = remote.saved_sessions(sessions)
            self.assertEqual([s["id"] for s in found], ["new", "old"])
            self.assertEqual((found[0]["title"], found[0]["model"], found[0]["messages"], found[0]["name"]),
                             ("fix the build", "small-preset", 2, "project"))


class DesktopSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.hub = remote.Hub()
        history = [{"role": "user", "content": "check the build"},
                   {"role": "assistant", "content": [{"type": "text", "text": "It passes."}]}]
        self.assertEqual(self.hub.mirror({"op": "start", "key": "0a1b2c3d", "cwd": "/repo", "model": "small-64k",
                                          "messages": history}), {"status": 200})
        self.session = self.hub.get("0a1b2c3d")

    def test_a_terminal_session_is_listed_with_its_history(self) -> None:
        summary = self.hub.listing()[0]
        self.assertEqual((summary["origin"], summary["name"], summary["preset"], summary["title"]),
                         ("desktop", "repo", "small-64k", "check the build"))
        state = self.session.wait(0, 0, 1)
        self.assertEqual([b["kind"] for b in state["blocks"]], ["user", "assistant"])

    def test_its_events_show_and_the_phone_prompts_and_stops_it(self) -> None:
        user = {"role": "user", "content": "and the tests?"}
        events = [{"type": "agent_start"}, {"type": "message_end", "message": user},
                  {"type": "message_update", "assistantMessageEvent": {"type": "text_start", "contentIndex": 0}},
                  {"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "contentIndex": 0, "delta": "Run"}}]
        self.assertEqual(self.hub.mirror({"op": "events", "key": "0a1b2c3d", "events": events}), {"status": 200})
        state = self.session.wait(0, 0, 1)
        self.assertTrue(state["busy"])
        self.assertEqual(state["partial"], [remote.block("assistant", "Run")])
        self.assertTrue(self.session.prompt("faster please"))
        self.session.abort()
        self.assertEqual(self.hub.mirror({"op": "inbox", "key": "0a1b2c3d"}),
                         {"status": 200, "body": {"commands": [{"type": "prompt", "text": "faster please"}, {"type": "abort"}]}})
        with patch.object(remote, "MIRROR_WAIT_S", 0.1):
            self.assertEqual(self.hub.mirror({"op": "inbox", "key": "0a1b2c3d"}), {"status": 204})

    def test_it_ends_in_the_terminal_or_when_it_goes_silent(self) -> None:
        self.assertEqual(self.session.due()[1], "end")  # never closed for being idle
        self.hub.tidy()
        self.assertFalse(self.session.ended)
        with patch.object(remote.time, "monotonic", return_value=time.monotonic() + remote.MIRROR_LOST_S + 1):
            self.hub.tidy()
        self.assertTrue(self.session.ended)
        self.assertEqual(self.hub.mirror({"op": "events", "key": "0a1b2c3d", "events": []}), {"status": 404})
        self.hub.mirror({"op": "start", "key": "0a1b2c3d", "cwd": "/repo", "model": "m", "messages": []})
        self.assertEqual(self.hub.mirror({"op": "end", "key": "0a1b2c3d"}), {"status": 200})
        self.assertEqual(self.hub.get("0a1b2c3d").blocks[-1], remote.block("info", "Session ended on the desktop."))

    def test_its_approval_shows_here_until_the_desktop_answers_it(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "approvals.sock"
            server = remote.Approvals(self.hub, path)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                with socket.socket(socket.AF_UNIX) as client:
                    client.connect(str(path))
                    client.sendall((json.dumps({"session": "0a1b2c3d", "title": "Fetch public page:",
                                                "text": "https://example.org", "note": "", "ok": "Allow once"}) + "\n").encode())
                    deadline = time.monotonic() + 5
                    while not self.session.approvals and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertEqual(self.session.wait(0, 0, 1)["status"], "waiting for your approval…")
                    client.sendall(b'{"answered": true}\n')
                    self.assertEqual(json.loads(client.makefile().readline()), {"approved": True})
                self.assertEqual(self.session.approvals, {})
                self.assertEqual(self.session.blocks[-1],
                                 remote.block("info", "Fetch public page: https://example.org — allowed on the desktop"))
            finally:
                server.shutdown(); server.server_close()

    def test_bad_requests_are_refused(self) -> None:
        for question in ({"op": "start", "key": "../x", "cwd": "/r", "model": "m", "messages": []},
                         {"op": "start", "key": "0a1b2c3e", "cwd": 1, "model": "m", "messages": []},
                         {"op": "events", "key": "0a1b2c3d", "events": "x"}):
            with self.subTest(question=question):
                self.assertEqual(self.hub.mirror(question)["status"], 400)
        self.assertEqual(self.hub.mirror({"op": "inbox", "key": "ffffffff"}), {"status": 404})

    def test_the_gateway_reaches_it_over_its_socket(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mirror.sock"
            server = remote.Mirror(self.hub, path)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                with socket.socket(socket.AF_UNIX) as client:
                    client.connect(str(path))
                    client.sendall(b'{"op": "end", "key": "0a1b2c3d"}\n')
                    self.assertEqual(json.loads(client.makefile().readline()), {"status": 200})
            finally:
                server.shutdown(); server.server_close()


class SessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.log = Path(self.directory.name) / "log"
        patcher = patch.dict(os.environ, {"FAKE_PI_LOG": str(self.log)})
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(remote, "PI", str(FAKE_PI))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.session = remote.Session(self.directory.name, "small-preset")
        self.addCleanup(self.directory.cleanup)
        self.addCleanup(self.session.close)
        self.version = 0
        self.have = 0
        self.blocks: list[dict] = []

    def sent(self) -> list[dict]:
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def until(self, done, timeout: float = 5.0) -> dict:
        """Poll like the app until done(state); return that state."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            state = self.session.wait(self.have, self.version, 1.0)
            if state is None:
                continue
            self.version = state["version"]
            self.blocks += state["blocks"]
            self.have = state["total"]
            if done(state):
                return state
        self.fail("timed out")

    def test_starts_pi_on_the_preset_naming_the_hub_as_approver(self) -> None:
        self.session.prompt("hello")
        self.until(lambda s: not s["busy"] and self.have >= 2)
        start = self.sent()[0]
        self.assertEqual(start["argv"], ["--workspace", self.directory.name, "--model", "small-preset", "--mode", "rpc"])
        self.assertEqual(start["approver"], f"remote:{self.session.id}")

    def test_an_approval_question_waits_for_the_phone(self) -> None:
        answers = []
        asking = threading.Thread(target=lambda: answers.append(
            self.session.ask("Fetch public page:", "https://example.org", "", "Allow once")))
        asking.start()
        state = self.until(lambda s: s["approvals"])
        self.assertEqual(state["status"], "waiting for your approval…")
        question = state["approvals"][0]
        self.assertEqual((question["title"], question["text"]), ("Fetch public page:", "https://example.org"))
        self.assertTrue(self.session.answer(question["id"], True))
        asking.join(5)
        self.assertEqual(answers, [True])
        self.until(lambda s: not s["approvals"])
        self.assertFalse(self.session.answer(question["id"], True))
        self.assertFalse(self.session.ask("Search engines will receive:", "q", "", "Allow once", timeout=0.2))

    def test_the_gateway_reaches_the_hub_over_its_socket(self) -> None:
        hub = remote.Hub()
        hub.sessions[self.session.id] = self.session
        path = Path(self.directory.name) / "approvals.sock"
        server = remote.Approvals(hub, path)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        def gateway(session_id):
            with socket.socket(socket.AF_UNIX) as client:
                client.connect(str(path))
                client.sendall((json.dumps({"session": session_id, "title": "Fetch public page:",
                                            "text": "https://example.org", "note": "", "ok": "Allow once"}) + "\n").encode())
                return json.loads(client.makefile().readline())
        answers = []
        asking = threading.Thread(target=lambda: answers.append(gateway(self.session.id)))
        asking.start()
        question = self.until(lambda s: s["approvals"])["approvals"][0]
        self.session.answer(question["id"], False)
        asking.join(5)
        self.assertEqual(answers, [{"approved": False}])
        self.assertEqual(gateway("unknown1"), {"approved": False, "absent": True})

    def test_a_status_while_the_model_loads(self) -> None:
        with self.session.lock:
            self.session.busy = True
            self.session.blocks.append(remote.block("user", "hi"))
            self.assertIn("waiting for small-preset", self.session.status())
            self.session.statuses["llm"] = "loading small-preset: 40%"
            self.assertEqual(self.session.status(), "loading small-preset: 40%")

    def test_a_prompt_and_its_answer(self) -> None:
        self.assertTrue(self.session.prompt("list the files"))
        state = self.until(lambda s: not s["busy"] and self.have >= 6)
        self.assertEqual(
            [(b["kind"], b["title"], b["text"]) for b in self.blocks],
            [("user", None, "list the files"), ("thinking", None, "Hmm"), ("assistant", None, "Listing"),
             ("tool_call", "bash", "ls"), ("tool_result", "bash", "a.txt"), ("assistant", None, "One file.")],
        )
        self.assertEqual(state["partial"], [])
        self.assertIsNone(state["status"])
        prompt = self.sent()[-1]
        self.assertEqual((prompt["message"], prompt["streamingBehavior"]), ("list the files", "steer"))
        self.assertEqual(self.session.summary()["title"], "list the files")

    def test_a_streaming_answer_shows_and_can_be_stopped(self) -> None:
        self.session.prompt("slow")
        state = self.until(lambda s: s["partial"])
        self.assertTrue(state["busy"])
        self.assertEqual([(b["kind"], b["text"]) for b in state["partial"]], [("thinking", "Hmm"), ("assistant", "Listing")])
        self.session.abort()
        state = self.until(lambda s: not s["busy"])
        self.assertEqual(state["partial"], [])
        self.assertEqual(self.blocks[-1], remote.block("info", "Stopped."))

    def test_a_message_sent_while_busy_shows_as_queued_until_taken_in(self) -> None:
        self.session.prompt("slow")
        self.until(lambda s: s["partial"])
        self.session.prompt("also this")
        state = self.until(lambda s: any(b["kind"] == "queued" for b in s["partial"]))
        self.assertEqual(state["partial"][-1]["text"], "also this")
        self.assertNotIn("also this", [b["text"] for b in self.blocks])
        self.session.abort()
        self.until(lambda s: not s["busy"])
        self.assertEqual(self.blocks[-1], remote.block("user", "also this"))
        self.assertEqual(self.session.queued, [])

    def test_a_refused_prompt_shows_why(self) -> None:
        self.session.prompt("fail")
        self.until(lambda s: self.blocks and self.blocks[-1]["kind"] == "error")
        self.assertEqual(self.blocks[-1]["text"], "no model")

    def test_a_dialog_is_declined_not_left_waiting(self) -> None:
        self.session.prompt("ask")
        self.until(lambda s: any(b["text"] == "answered: true" for b in self.blocks))

    def test_closing_ends_the_session(self) -> None:
        self.session.close()
        state = self.until(lambda s: s["ended"])
        self.assertEqual(self.blocks[-1], remote.block("info", "Session ended."))
        self.assertTrue(state["ended"])
        self.assertFalse(self.session.prompt("too late"))

    def test_stopping_the_hub_ends_its_sessions(self) -> None:
        hub = remote.Hub()
        with patch.object(remote, "Session", lambda folder, preset, resume=None, title="": self.session):
            hub.start(self.directory.name, "small-preset")
        hub.close_all(timeout=5)
        self.assertIsNotNone(self.session.process.poll())
        self.until(lambda s: s["ended"])

    def test_a_resumed_conversation_shows_its_earlier_messages_first(self) -> None:
        session = remote.Session(self.directory.name, "small-preset", resume="abc123", title="earlier question")
        self.addCleanup(session.close)
        self.session, self.have, self.version, self.blocks = session, 0, 0, []
        self.until(lambda s: self.blocks)
        self.assertEqual(self.blocks[:2], [remote.block("user", "earlier question"), remote.block("assistant", "earlier answer")])
        starts = [json.loads(line)["argv"] for line in self.log.read_text().splitlines() if '"argv"' in line]
        self.assertIn(["--session", "abc123"], [argv[-2:] for argv in starts])
        self.assertEqual(session.summary()["title"], "earlier question")

    def test_an_unused_session_is_due_to_close(self) -> None:
        when, action = self.session.due()
        self.assertEqual(action, "close")
        self.assertAlmostEqual(when, self.session.used + remote.IDLE_S)
        self.session.close()
        self.assertEqual(self.session.due()[0], math.inf)

    def scheduled(self) -> "remote.Hub":
        """A hub holding the session, its scheduler running."""
        hub = remote.Hub()
        hub.add(self.session)
        threading.Thread(target=hub.tidy_forever, daemon=True).start()
        return hub

    def test_the_scheduler_closes_an_unused_session_on_time(self) -> None:
        with patch.object(remote, "IDLE_S", 0.5):
            started = time.monotonic()
            self.scheduled()
            state = self.until(lambda s: s["ended"])
        self.assertGreaterEqual(time.monotonic() - started, 0.5)
        self.assertTrue(state["ended"])

    def test_a_busy_session_stays_and_settling_wakes_the_scheduler(self) -> None:
        with patch.object(remote, "IDLE_S", 0.5):
            self.scheduled()
            self.session.prompt("slow")
            self.until(lambda s: s["partial"])
            time.sleep(1)
            self.assertFalse(self.session.ended)
            settled = time.monotonic()
            self.session.abort()
            # Sleeping with nothing due, the scheduler only learns of the new deadline from Pi's agent_settled.
            self.until(lambda s: s["ended"])
        self.assertGreaterEqual(time.monotonic() - settled, 0.5)

    def test_a_prompt_puts_the_close_off(self) -> None:
        with patch.object(remote, "IDLE_S", 1.0):
            self.scheduled()
            time.sleep(0.7)
            self.session.prompt("hello")
            prompted = time.monotonic()
            self.until(lambda s: s["ended"], timeout=5)
        self.assertGreaterEqual(time.monotonic() - prompted, 1.0)


class SchedulerTests(unittest.TestCase):
    def test_with_no_session_nothing_is_due(self) -> None:
        self.assertEqual(remote.Hub().tidy(), math.inf)

    def test_only_a_sooner_deadline_wakes_it(self) -> None:
        hub = remote.Hub()
        hub.planned = 100.0
        hub.reschedule(200.0)
        hub.reschedule(math.inf)
        self.assertFalse(hub.woken)
        hub.reschedule(50.0)
        self.assertTrue(hub.woken)

    def test_a_silent_desktop_session_ends_then_is_forgotten(self) -> None:
        hub = remote.Hub()
        with patch.multiple(remote, MIRROR_LOST_S=0.4, ENDED_S=0.4, MIRROR_WAIT_S=0.1):
            threading.Thread(target=hub.tidy_forever, daemon=True).start()
            hub.mirror({"op": "start", "key": "0a1b2c3d", "cwd": "/repo", "model": "m", "messages": []})
            session = hub.get("0a1b2c3d")
            for _ in range(6):  # polling keeps it: 0.6 s past its first deadline
                hub.mirror({"op": "inbox", "key": "0a1b2c3d"})
            self.assertFalse(session.ended)
            silent = time.monotonic()
            deadline = silent + 5
            while not session.ended and time.monotonic() < deadline:
                time.sleep(0.02)
            ended = time.monotonic()
            self.assertGreaterEqual(ended - silent, 0.4)
            self.assertLess(ended - silent, 1.5)
            while hub.get("0a1b2c3d") is not None and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertIsNone(hub.get("0a1b2c3d"))
            self.assertGreaterEqual(time.monotonic() - ended, 0.4)


if __name__ == "__main__":
    unittest.main()
