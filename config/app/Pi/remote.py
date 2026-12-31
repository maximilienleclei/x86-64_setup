#!/usr/bin/env python3
"""Pi Remote's hub: Pi sessions on this desktop, started and used from the phone.

The phone side is the Pi Remote app (AArch64_setup, `Pi Remote/`). Nothing is
typed on the desktop: the phone picks a folder (any folder of the desktop:
it browses them with GET /browse, recent ones offered first) and a local preset,
this hub starts `pi --mode rpc` there (the same `pi` launcher and gateway as
in a terminal: a local preset in the sandbox, Claude on the host) and relays
the conversation.

- The local presets, then Claude (CLAUDE): a session started on a Claude model
  goes to Anthropic through the gateway with no desktop approval (only a local
  session switching to Claude is asked).
- The gateway's approval questions (a web search, a page fetch, a local
  session switching to Claude) come here instead of the desktop's dialog: Pi
  runs with PI_APPROVER=remote:<id>, the gateway asks over APPROVALS (a socket
  the sandbox can't see), the phone answers (POST /sessions/<id>/approval);
  no answer in APPROVAL_S is Block.
- The preset loads with the first message, as in a terminal (the gateway
  loads whatever preset a request names); the status says so meanwhile.
- The phone long-polls a session (GET /sessions/<id>?have=N&version=V): it gets
  the finished blocks from N on and the blocks of the answer still streaming,
  then the messages Pi holds back until the current step ends ("Queued":
  Pi's queue_update; they become ordinary user blocks once Pi takes them in).
  A block is what the app shows: a user message, an answer, thinking, a tool
  call or result, an error, a note.
- A saved conversation (GET /saved: Pi's own sessions, the terminal's too) is
  resumed with POST /sessions {"resume": id}: Pi reopens it (--session) and
  its earlier messages come first (get_messages).
- Pi sessions started in a terminal show up too (origin "desktop"): their
  remote.ts reports through the gateway, which relays to MIRROR; the phone
  watches them, prompts and stops them, but closes them only in the terminal.
- A session nobody used for IDLE_S is closed: its model stops when no other
  Pi session uses it (pi.py), and its history stays saved like any Pi session.
- Nothing wakes on a timer: Hub.tidy_forever sleeps until the soonest of the
  sessions' deadlines (Session.due()), told of a sooner one by Hub.reschedule.

Listens on the tailnet address only (port 1766), as KRDP does: nothing is
open to the internet or the home network, and the phone reaches it from its
profile on the tailnet. Behind Clipboard Sync's certificates: HTTPS with the hub's certificate, which the app
pins, and a client certificate from Clipboard Sync's authority
(config/app/Clipboard Sync/clipboard_sync_device_cert.sh), accepted only while its
name is listed in ~/app/Pi/remote-devices. A device there can run anything Pi
can, so that list is separate from Clipboard Sync's and empty by default.
"""

import json
import math
import os
import re
import secrets
import socketserver
import signal
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TLS_CERT = "/etc/x86-64-setup/clipboard_sync_tls.crt"
TLS_KEY = "/etc/x86-64-setup/clipboard_sync_tls.key"
CA_CERT = "/etc/x86-64-setup/clipboard_sync_ca.crt"
DEVICES = Path("/home/max/app/Pi/remote-devices")
PORT = 1766
PI = os.environ.get("PI_REMOTE_PI", "/usr/local/bin/pi")
LLM = os.environ.get("PI_LLM", "/usr/local/lib/x86-64-setup-llm/llm.py")
SESSIONS_DIR = Path("/home/max/app/Pi/home/.pi-sessions")
PROJECTS = Path("/home/max/produce")
# Where browsing starts.
HOME = Path("/home/max")
# Folders a Pi session ran in that aren't projects to offer.
NOT_PROJECTS = ("/workspace", "/tmp")
WAIT_S = 50.0
IDLE_S = 15 * 60
# An ended session stays listed this long (its last error is readable).
ENDED_S = 60 * 60
MAX_TEXT = 20_000
MAX_FOLDERS = 30
APPROVALS = Path(os.environ.get("PI_REMOTE_APPROVALS", "/home/max/app/Pi/run/provider-sessions/remote-approvals.sock"))
APPROVAL_S = 170.0
MIRROR = Path(os.environ.get("PI_REMOTE_MIRROR", "/home/max/app/Pi/run/provider-sessions/remote-mirror.sock"))
# A desktop session's add-on long-polls for this long; silent for MIRROR_LOST_S, it's gone.
MIRROR_WAIT_S = 50.0
MIRROR_LOST_S = 180.0
# Claude models offered after the local presets (Pi's own model IDs).
CLAUDE = (("claude-fable-5-2", "Claude Fable 5.2"), ("claude-opus-5-5", "Claude Opus 5.5"),
          ("claude-sonnet-5-5", "Claude Sonnet 5.5"))


def device_allowed(name: str | None, path: Path = DEVICES) -> bool:
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return False
    return name is not None and name in {line.strip() for line in lines if not line.startswith("#")}


def certificate_name(certificate: dict | None) -> str | None:
    for rdn in (certificate or {}).get("subject", ()):
        for key, value in rdn:
            if key == "commonName":
                return value
    return None


def clip(text: str) -> str:
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + f"\n… ({len(text) - MAX_TEXT} more characters)"


def block(kind: str, text: str, title: str | None = None, error: bool = False) -> dict:
    return {"kind": kind, "text": clip(text), "title": title, "error": error}


def content_text(content: object) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for part in content if isinstance(content, list) else []:
        if part.get("type") == "text":
            parts.append(part.get("text", ""))
        elif part.get("type") == "image":
            parts.append("[image]")
    return "\n".join(parts)


def arguments_text(arguments: object) -> str:
    """A tool call's arguments as the phone shows them: a lone command or
    path as itself, anything else as indented JSON."""
    if isinstance(arguments, dict) and len(arguments) == 1:
        (value,) = arguments.values()
        if isinstance(value, str):
            return value
    if isinstance(arguments, str):
        return arguments
    return json.dumps(arguments, indent=1, ensure_ascii=False)


def content_blocks(content: list) -> list[dict]:
    """An assistant message's content (finished or streaming) as blocks."""
    blocks = []
    for part in content:
        if part is None:
            continue
        kind = part.get("type")
        if kind == "text" and part.get("text", "").strip():
            blocks.append(block("assistant", part["text"].strip()))
        elif kind == "thinking" and part.get("thinking", "").strip():
            blocks.append(block("thinking", part["thinking"].strip()))
        elif kind == "toolCall":
            blocks.append(block("tool_call", arguments_text(part.get("arguments", "")), part.get("name")))
    return blocks


def message_blocks(message: dict) -> list[dict]:
    """A finished Pi message as blocks; messages the phone needn't see give none."""
    role = message.get("role")
    if role == "user":
        return [block("user", content_text(message.get("content")))]
    if role == "assistant":
        blocks = content_blocks(message.get("content") or [])
        if message.get("stopReason") == "aborted":
            blocks.append(block("info", "Stopped."))
        elif message.get("stopReason") == "error":
            blocks.append(block("error", message.get("errorMessage") or "The model failed.", error=True))
        return blocks
    if role == "toolResult":
        error = bool(message.get("isError"))
        return [block("tool_result", content_text(message.get("content")), message.get("toolName"), error)]
    if role == "bashExecution":
        return [block("tool_result", message.get("output", ""), message.get("command"))]
    if role == "custom" and message.get("display"):
        return [block("info", content_text(message.get("content")))]
    if role == "compactionSummary":
        return [block("info", "Earlier conversation summarised.")]
    return []


class Session:
    """One `pi --mode rpc` process and what the phone sees of it."""

    origin = "phone"
    # Told the session's next deadline (due()) after any change to it: the hub's
    # Hub.reschedule once it holds the session.
    reschedule = staticmethod(lambda deadline: None)

    def __init__(self, folder: str, preset: str, resume: str | None = None, title: str = "") -> None:
        self._setup(secrets.token_hex(4), folder, preset, title)
        self.resumed = resume
        self.stderr: list[str] = []
        self.process = subprocess.Popen(
            [PI, "--workspace", folder, "--model", preset, "--mode", "rpc", *(["--session", resume] if resume else [])],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=folder, start_new_session=True, env={**os.environ, "PI_APPROVER": f"remote:{self.id}"},
        )
        self.write_lock = threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._read_errors, daemon=True).start()
        if resume:
            self.send({"type": "get_messages"})

    def _setup(self, session_id: str, folder: str, preset: str, title: str) -> None:
        """What the phone sees of a session, whoever runs it."""
        self.id = session_id
        self.folder = folder
        self.preset = preset
        self.started = time.time()
        self.used = time.monotonic()
        self.title = title
        self.resumed: str | None = None
        self.lock = threading.Condition()
        self.version = 1
        self.blocks: list[dict] = []
        self.partial: list[dict | None] = []
        # Sent while Pi was busy and not taken in yet (Pi's queue_update).
        self.queued: list[str] = []
        # Approval questions waiting for the phone: id -> question and answer.
        self.approvals: dict[str, dict] = {}
        self.busy = False
        self.ended = False
        self.ended_at = 0.0
        # Asked to end (stdin closed): no longer closed for being idle.
        self.closing = False
        self.statuses: dict[str, str] = {}
        self.tool: str | None = None

    # --- to Pi -----------------------------------------------------------

    def send(self, command: dict) -> bool:
        try:
            with self.write_lock:
                self.process.stdin.write(json.dumps(command).encode() + b"\n")
                self.process.stdin.flush()
            return True
        except (OSError, ValueError):
            return False

    def prompt(self, text: str) -> bool:
        with self.lock:
            self.used = time.monotonic()
            if not self.title:
                self.title = " ".join(text.split())[:80]
            self.reschedule(self.due()[0])
        # Steered in if Pi is busy: delivered after the tool calls under way.
        return self.send({"type": "prompt", "message": text, "streamingBehavior": "steer"})

    def abort(self) -> None:
        self.send({"type": "abort"})

    def ask(self, title: str, text: str, note: str, ok: str, timeout: float = APPROVAL_S,
            question_id: str = "") -> bool:
        """An approval question for the phone; True only if it answers Allow."""
        question = {"id": question_id or secrets.token_hex(4), "title": title, "text": text, "note": note, "ok": ok,
                    "event": threading.Event(), "allow": False, "where": ""}
        with self.lock:
            if self.ended:
                return False
            self.approvals[question["id"]] = question
            self.changed()
        question["event"].wait(timeout)
        with self.lock:
            self.approvals.pop(question["id"], None)
            outcome = "allowed" if question["allow"] else "blocked"
            self.blocks.append(block("info", f"{title} {text} — {outcome}{question['where']}"))
            self.changed()
        return question["allow"]

    def answer(self, approval_id: str, allow: bool) -> bool:
        with self.lock:
            question = self.approvals.get(approval_id)
            if question is None:
                return False
            question["allow"] = bool(allow)
            question["event"].set()
            return True

    def withdraw(self, approval_id: str, allow: bool) -> None:
        """The question was answered on the desktop first."""
        with self.lock:
            question = self.approvals.get(approval_id)
            if question is not None:
                question["allow"], question["where"] = bool(allow), " on the desktop"
                question["event"].set()

    def close(self) -> None:
        """Closing stdin asks Pi to end; pi.py then stops the model if no
        other session uses it."""
        with self.lock:
            self.closing = True
            for question in self.approvals.values():
                question["event"].set()
            self.reschedule(self.due()[0])
        try:
            self.process.stdin.close()
        except OSError:
            pass

    # --- from Pi ---------------------------------------------------------

    def _read(self) -> None:
        for line in self.process.stdout:
            try:
                record = json.loads(line)
            except ValueError:
                continue  # pi.py's own messages ("Stopping the local model...")
            if isinstance(record, dict):
                with self.lock:
                    self.handle(record)
        code = self.process.wait()
        with self.lock:
            if code:
                detail = "\n".join(self.stderr[-15:]).strip()
                self.blocks.append(block("error", f"Pi ended (exit code {code}).\n{detail}".strip(), error=True))
            else:
                self.blocks.append(block("info", "Session ended."))
            self.ended, self.busy, self.partial, self.queued = True, False, [], []
            self.ended_at = time.monotonic()
            self.changed()

    def _read_errors(self) -> None:
        for line in self.process.stderr:
            with self.lock:
                self.stderr = [*self.stderr[-49:], line.decode(errors="replace").rstrip()]

    def changed(self) -> None:
        """Called with the lock held after any change the phone should see
        (and after any change to what due() reads)."""
        self.version += 1
        self.lock.notify_all()
        self.reschedule(self.due()[0])

    def handle(self, record: dict) -> None:
        """One RPC record; called with the lock held."""
        kind = record.get("type")
        if kind == "agent_start":
            self.busy = True
        elif kind == "agent_settled":
            self.busy, self.tool = False, None
            self.used = time.monotonic()
        elif kind == "message_start" and (record.get("message") or {}).get("role") == "assistant":
            self.partial = []
        elif kind == "message_update":
            self.update_partial(record.get("assistantMessageEvent") or {})
        elif kind == "message_end":
            self.partial = []
            self.blocks.extend(message_blocks(record.get("message") or {}))
        elif kind == "queue_update":
            self.queued = [
                text for text in [*(record.get("steering") or []), *(record.get("followUp") or [])]
                if isinstance(text, str)
            ]
        elif kind == "tool_execution_start":
            self.tool = record.get("toolName")
        elif kind == "tool_execution_end":
            self.tool = None
        elif kind == "auto_retry_start":
            self.statuses["retry"] = f"retrying ({record.get('errorMessage', '')})"
        elif kind == "auto_retry_end":
            self.statuses.pop("retry", None)
        elif kind == "compaction_start":
            self.statuses["compaction"] = "summarising the conversation…"
        elif kind == "compaction_end":
            self.statuses.pop("compaction", None)
        elif kind == "extension_ui_request":
            self.extension_ui(record)
        elif kind == "response" and record.get("command") == "get_messages" and record.get("success"):
            earlier = [b for m in (record.get("data") or {}).get("messages") or [] for b in message_blocks(m)]
            self.blocks = earlier + self.blocks
        elif kind == "response" and record.get("success") is False:
            self.blocks.append(block("error", str(record.get("error") or "Pi refused the request."), error=True))
        else:
            return
        self.changed()

    def update_partial(self, event: dict) -> None:
        kind = event.get("type", "")
        index = event.get("contentIndex")
        if not isinstance(index, int):
            return
        while len(self.partial) <= index:
            self.partial.append(None)
        part = self.partial[index]
        if kind == "text_start":
            self.partial[index] = {"type": "text", "text": ""}
        elif kind == "thinking_start":
            self.partial[index] = {"type": "thinking", "thinking": ""}
        elif kind == "toolcall_start":
            self.partial[index] = {"type": "toolCall", "name": event.get("toolName"), "arguments": ""}
        elif kind == "text_delta" and part:
            part["text"] += event.get("delta", "")
        elif kind == "thinking_delta" and part:
            part["thinking"] += event.get("delta", "")
        elif kind == "toolcall_delta" and part:
            part["arguments"] += event.get("delta", "")
        elif kind == "text_end":
            self.partial[index] = {"type": "text", "text": event.get("content", "")}
        elif kind == "thinking_end":
            self.partial[index] = {"type": "thinking", "thinking": event.get("content", "")}
        elif kind == "toolcall_end":
            call = event.get("toolCall") or {}
            self.partial[index] = {"type": "toolCall", "name": call.get("name"), "arguments": call.get("arguments")}

    def extension_ui(self, record: dict) -> None:
        method = record.get("method")
        if method == "setStatus":
            key = str(record.get("statusKey"))
            if record.get("statusText"):
                self.statuses[key] = str(record["statusText"])
            else:
                self.statuses.pop(key, None)
        elif method == "notify":
            error = record.get("notifyType") == "error"
            self.blocks.append(block("error" if error else "info", str(record.get("message", "")), error=error))
        elif method in ("select", "confirm", "input", "editor"):
            # No one at the desktop to answer: decline, so Pi doesn't hang.
            self.send({"type": "extension_ui_response", "id": record.get("id"), "cancelled": True})

    # --- to the phone ----------------------------------------------------

    def status(self) -> str | None:
        if self.approvals:
            return "waiting for your approval…"
        if self.statuses:
            return "; ".join(self.statuses.values())
        if self.busy and self.tool:
            return f"running {self.tool}…"
        if self.busy and not self.partial and self.blocks and self.blocks[-1]["kind"] == "user":
            if self.preset.startswith("claude-"):
                return f"waiting for {self.preset}…"
            return f"waiting for {self.preset} (loading it takes a few minutes if it isn't running)…"
        return None

    def summary(self) -> dict:
        with self.lock:
            return {
                "id": self.id, "folder": self.folder, "name": Path(self.folder).name,
                "preset": self.preset, "busy": self.busy, "ended": self.ended,
                "started": int(self.started), "title": self.title, "origin": self.origin,
            }

    def wait(self, have: int, version: int, timeout: float) -> dict | None:
        """The session's state once its version differs from `version`, or
        None after `timeout`."""
        deadline = time.monotonic() + timeout
        with self.lock:
            while self.version == version:
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self.lock.wait(left)
            return {
                "version": self.version, "busy": self.busy, "ended": self.ended,
                "status": self.status(), "total": len(self.blocks),
                "blocks": self.blocks[have:] if 0 <= have <= len(self.blocks) else [],
                "approvals": [{k: q[k] for k in ("id", "title", "text", "note", "ok")} for q in self.approvals.values()],
                "partial": content_blocks(self.partial) + [
                    block("queued", text, "Queued") for text in self.queued
                ],
            }

    def due(self) -> tuple[float, str]:
        """When the hub next acts on this session (monotonic time, math.inf
        for never) and how: "close" (unused for IDLE_S), "end" (a desktop
        session gone silent) or "forget" (ended ENDED_S ago)."""
        with self.lock:
            if self.ended:
                return self.ended_at + ENDED_S, "forget"
            if self.busy or self.closing:
                return math.inf, ""
            return self.used + IDLE_S, "close"


class DesktopSession(Session):
    """A Pi session running in a terminal, shown here through its remote.ts
    (relayed by the gateway): its events come in, the phone's messages and
    Stop go out through an inbox the add-on polls. The phone can't close it."""

    origin = "desktop"

    def __init__(self, key: str, folder: str, model: str, messages: list) -> None:
        self._setup(key, folder, model, "")
        self.inbox: list[dict] = []
        self.polled = time.monotonic()
        for message in messages:
            if isinstance(message, dict):
                self.blocks.extend(message_blocks(message))
                if not self.title and message.get("role") == "user":
                    self.title = " ".join(content_text(message.get("content")).split())[:80]

    def send(self, command: dict) -> bool:
        with self.lock:
            if self.ended:
                return False
            if command.get("type") == "prompt":
                self.inbox.append({"type": "prompt", "text": command.get("message", "")})
            elif command.get("type") == "abort":
                self.inbox.append({"type": "abort"})
            self.lock.notify_all()
        return True

    def receive(self, events: list) -> None:
        with self.lock:
            self.polled = time.monotonic()
            for event in events:
                if isinstance(event, dict):
                    self.handle(event)
            self.changed()

    def take_inbox(self, timeout: float) -> list[dict]:
        """The phone's commands, waiting up to TIMEOUT for one."""
        deadline = time.monotonic() + timeout
        with self.lock:
            self.polled = time.monotonic()
            self.reschedule(self.due()[0])
            while not self.inbox and not self.ended:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self.lock.wait(left)
            commands, self.inbox = self.inbox, []
            self.polled = time.monotonic()
            self.reschedule(self.due()[0])
            return commands

    def end(self) -> None:
        with self.lock:
            if self.ended:
                return
            self.ended, self.busy, self.partial = True, False, []
            self.ended_at = time.monotonic()
            self.blocks.append(block("info", "Session ended on the desktop."))
            self.changed()

    def due(self) -> tuple[float, str]:
        """Never idle; ended once the add-on stops polling (its Pi died
        without saying so)."""
        with self.lock:
            if self.ended:
                return self.ended_at + ENDED_S, "forget"
            return self.polled + MIRROR_LOST_S, "end"

    def close(self) -> None:
        with self.lock:
            for question in self.approvals.values():
                question["event"].set()


class Hub:
    def __init__(self) -> None:
        self.sessions: dict[str, Session] = {}
        self.lock = threading.Lock()
        # tidy_forever sleeps on `wake` until `planned` (the earliest deadline it
        # saw, math.inf while it looks or when there's none) or until `woken`.
        # Taken after a session's lock, never before one.
        self.wake = threading.Condition()
        self.planned = math.inf
        self.woken = False

    def add(self, session: Session) -> None:
        with self.lock:
            self.sessions[session.id] = session
        with session.lock:
            session.reschedule = self.reschedule
            self.reschedule(session.due()[0])

    def reschedule(self, deadline: float) -> None:
        """A session's deadline may have moved: wake tidy_forever if it is
        sooner than planned (a later one just makes for a wake with nothing due)."""
        with self.wake:
            if deadline < self.planned:
                self.woken = True
                self.wake.notify_all()

    def start(self, folder: str, preset: str, resume: str | None = None, title: str = "") -> Session:
        session = Session(folder, preset, resume, title)
        self.add(session)
        return session

    def open_conversation(self, saved_id: str) -> bool:
        """Whether a running session already resumed this saved conversation."""
        with self.lock:
            return any(s.resumed == saved_id and not s.ended for s in self.sessions.values())

    def get(self, session_id: str) -> Session | None:
        with self.lock:
            return self.sessions.get(session_id)

    def remove(self, session_id: str) -> None:
        with self.lock:
            session = self.sessions.pop(session_id, None)
        if session is not None:
            session.close()

    def listing(self) -> list[dict]:
        with self.lock:
            sessions = list(self.sessions.values())
        return sorted((s.summary() for s in sessions), key=lambda s: -s["started"])

    def tidy(self) -> float:
        """Close idle sessions, end silent desktop ones, forget long-ended
        ones; returns the next deadline (math.inf: none)."""
        now = time.monotonic()
        with self.lock:
            sessions = list(self.sessions.values())
        soonest = math.inf
        for session in sessions:
            when, action = session.due()
            if when > now:
                soonest = min(soonest, when)
                continue
            if action == "close":
                session.close()
            elif action == "end":
                session.end()
            elif action == "forget":
                with self.lock:
                    if self.sessions.get(session.id) is session:
                        del self.sessions[session.id]
                continue
            soonest = min(soonest, session.due()[0])
        return soonest

    def close_all(self, timeout: float) -> None:
        """Ends every session the way closing it does, and waits for them:
        the last one's pi.py then stops the model. Killed instead, they
        would leave it running."""
        with self.lock:
            sessions = list(self.sessions.values())
        sessions = [s for s in sessions if s.origin == "phone"]
        for session in sessions:
            session.close()
        deadline = time.monotonic() + timeout
        for session in sessions:
            try:
                session.process.wait(max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                session.process.kill()

    def mirror(self, question: dict) -> dict:
        """One request from a desktop session's remote.ts, as the gateway relays
        it: {op, key} plus the op's fields. Answers {status[, body]}."""
        key, op = question.get("key"), question.get("op")
        if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{8}", key):
            return {"status": 400}
        with self.lock:
            session = self.sessions.get(key)
        if op == "start":
            folder, model, messages = question.get("cwd"), question.get("model"), question.get("messages")
            if not isinstance(folder, str) or not isinstance(model, str) or not isinstance(messages, list):
                return {"status": 400}
            self.add(DesktopSession(key, folder, model or "?", messages))
            return {"status": 200}
        if not isinstance(session, DesktopSession) or session.ended:
            return {"status": 404}
        if op == "events" and isinstance(question.get("events"), list):
            session.receive(question["events"])
            return {"status": 200}
        if op == "inbox":
            commands = session.take_inbox(MIRROR_WAIT_S)
            return {"status": 200, "body": {"commands": commands}} if commands else {"status": 204}
        if op == "end":
            session.end()
            return {"status": 200}
        return {"status": 400}

    def tidy_forever(self) -> None:
        """tidy() at each session's next deadline: asleep while none is due,
        for good with no session."""
        while True:
            with self.wake:
                self.planned, self.woken = math.inf, False
            soonest = self.tidy()
            with self.wake:
                if not self.woken:
                    self.planned = soonest
                while not self.woken:
                    left = self.planned - time.monotonic()
                    if left <= 0:
                        break
                    self.wake.wait(None if left == math.inf else left)


class Approvals(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    """The gateway's approval questions for the sessions shown here: one JSON
    line in ({session, title, text, note, ok}), one out ({approved}, or
    {absent} for a session not shown here). For a terminal session the desktop
    asks too: when it answers first, the gateway sends {answered} and the
    phone's question goes away."""
    daemon_threads = True

    def __init__(self, hub: "Hub", path: Path = APPROVALS) -> None:
        self.hub = hub
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.unlink(missing_ok=True)
        super().__init__(str(path), ApprovalHandler)
        path.chmod(0o600)


class ApprovalHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        try:
            question = json.loads(self.rfile.readline(65536) or b"{}")
            session = self.server.hub.get(str(question.get("session")))
            if session is None or session.ended:
                answer = {"approved": False, "absent": True}
            else:
                question_id = secrets.token_hex(4)
                threading.Thread(target=self.desktop_answer, args=(session, question_id), daemon=True).start()
                answer = {"approved": session.ask(*(str(question.get(k, "")) for k in ("title", "text", "note", "ok")),
                                                  question_id=question_id)}
        except (ValueError, OSError, AttributeError):
            answer = {"approved": False}
        self.wfile.write((json.dumps(answer) + "\n").encode())

    def desktop_answer(self, session: "Session", question_id: str) -> None:
        try:
            answered = json.loads(self.rfile.readline(4096) or b"{}").get("answered")
        except (ValueError, OSError, AttributeError):
            return
        if isinstance(answered, bool):
            session.withdraw(question_id, answered)


class Mirror(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    """The gateway's relay for desktop sessions (remote.ts): one JSON line in,
    one out (Hub.mirror)."""
    daemon_threads = True

    def __init__(self, hub: "Hub", path: Path = MIRROR) -> None:
        self.hub = hub
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.unlink(missing_ok=True)
        super().__init__(str(path), MirrorHandler)
        path.chmod(0o600)


class MirrorHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        try:
            answer = self.server.hub.mirror(json.loads(self.rfile.readline(16 * 2**20) or b"{}"))
        except (ValueError, OSError):
            answer = {"status": 400}
        self.wfile.write((json.dumps(answer) + "\n").encode())


def presets() -> list[dict]:
    """The local presets this desktop offers now (the list changes with the
    cable to Legion), then the Claude models."""
    result = subprocess.run([sys.executable, LLM, "profiles", "--json"],
                            capture_output=True, text=True, timeout=60, check=False)
    if result.returncode:
        raise RuntimeError("cannot list the local presets: " + (result.stderr or result.stdout)[-300:])
    claude = [{"name": name, "label": f"{label} | Anthropic"} for name, label in CLAUDE]
    offered = []
    for preset in json.loads(result.stdout):
        speed = f" | ~{preset['tps']:.0f} tok/s" if preset.get("tps") else ""
        label = f"{preset['name']} | {preset['context'] // 1024}K{speed}"
        offered.append({"name": preset["name"], "label": label})
    return offered + claude


def folders(projects: Path = PROJECTS, sessions: Path = SESSIONS_DIR) -> list[dict]:
    """Where a session may start: the folders of recent Pi sessions first,
    then the projects."""
    recent = []
    try:
        files = sorted(sessions.glob("*.jsonl"), key=lambda f: -f.stat().st_mtime)
    except OSError:
        files = []
    for file in files[:200]:
        try:
            with open(file) as stream:
                cwd = json.loads(stream.readline()).get("cwd")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(cwd, str) and cwd not in recent and cwd not in NOT_PROJECTS and Path(cwd).is_dir():
            recent.append(cwd)
    try:
        project_dirs = sorted(
            (str(p) for p in projects.iterdir() if p.is_dir() and not p.name.startswith((".", "["))),
            key=str.lower,
        )
    except OSError:
        project_dirs = []
    paths = recent + [p for p in project_dirs if p not in recent]
    return [{"path": p, "name": Path(p).name} for p in paths[:MAX_FOLDERS]]


def workspace(folder: object) -> str | None:
    """FOLDER as an existing directory's absolute path, or None."""
    if not isinstance(folder, str) or not folder.startswith("/"):
        return None
    path = Path(folder).resolve()
    return str(path) if path.is_dir() else None


def browse(folder: object) -> dict:
    """The folders in FOLDER (hidden ones left out), for the phone's folder
    picker. Raises OSError when it can't be listed."""
    path = workspace(folder)
    if path is None:
        raise NotADirectoryError(f"Not a folder on the desktop: {folder}")
    entries = sorted(
        (entry for entry in os.scandir(path) if not entry.name.startswith(".") and entry.is_dir()),
        key=lambda entry: entry.name.lower(),
    )
    parent = str(Path(path).parent)
    return {
        "path": path,
        "parent": None if parent == path else parent,
        "folders": [{"name": entry.name, "path": str(Path(path) / entry.name)} for entry in entries],
    }


def saved_sessions(sessions: Path = SESSIONS_DIR, limit: int = MAX_FOLDERS) -> list[dict]:
    """Pi's saved conversations, the newest first: what the phone may resume."""
    try:
        files = sorted(sessions.glob("*.jsonl"), key=lambda f: -f.stat().st_mtime)
    except OSError:
        return []
    found = []
    for file in files:
        if len(found) >= limit:
            break
        try:
            lines = file.read_text().splitlines()
            header = json.loads(lines[0])
        except (OSError, ValueError, IndexError):
            continue
        cwd = header.get("cwd")
        if not isinstance(cwd, str) or cwd in NOT_PROJECTS or not Path(cwd).is_dir() or not header.get("id"):
            continue
        title, model, messages = "", None, 0
        for line in lines[1:]:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if entry.get("type") == "model_change":
                model = entry.get("modelId")
            message = entry.get("message") or {}
            if entry.get("type") == "message" and message.get("role") in ("user", "assistant"):
                messages += 1
                if not title and message.get("role") == "user":
                    title = " ".join(content_text(message.get("content")).split())[:80]
        if messages:
            found.append({"id": header["id"], "folder": cwd, "name": Path(cwd).name, "title": title,
                          "model": model, "messages": messages, "updated": int(file.stat().st_mtime)})
    return found


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request: object, client_address: tuple) -> None:
        error = sys.exc_info()[1]
        print(f"{client_address[0]}: {type(error).__name__}: {error}", flush=True)


class Handler(BaseHTTPRequestHandler):
    hub: Hub

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 (http.server's name)
        pass  # one line per long poll would flood the journal

    def allowed(self) -> bool:
        name = certificate_name(self.connection.getpeercert())
        if device_allowed(name):
            return True
        print(f"refused: {name}", flush=True)
        self.reply(403, "This device is not in ~/app/Pi/remote-devices.")
        return False

    def reply(self, code: int, body: object = None) -> None:
        data = b"" if body is None else (body if isinstance(body, str) else json.dumps(body)).encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8" if isinstance(body, str) else "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        try:
            data = json.loads(self.rfile.read(min(length, 1 << 20)) or b"{}")
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def session(self, session_id: str) -> Session | None:
        session = self.hub.get(session_id)
        if session is None:
            self.reply(404, "No such session (the desktop's hub may have restarted).")
        return session

    def do_GET(self) -> None:  # noqa: N802 (http.server's naming)
        if not self.allowed():
            return
        url = urllib.parse.urlparse(self.path)
        if url.path == "/setup":
            try:
                self.reply(200, {"folders": folders(), "home": str(HOME), "presets": presets()})
            except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as error:
                self.reply(503, str(error))
        elif url.path == "/browse":
            folder = urllib.parse.parse_qs(url.query).get("path", [str(HOME)])[0]
            try:
                self.reply(200, browse(folder))
            except OSError as error:
                self.reply(400, error.strerror and f"{folder}: {error.strerror}" or str(error))
        elif url.path == "/saved":
            self.reply(200, {"saved": saved_sessions()})
        elif url.path == "/sessions":
            self.reply(200, {"sessions": self.hub.listing()})
        elif match := re.fullmatch(r"/sessions/(\w+)", url.path):
            session = self.session(match.group(1))
            if session is None:
                return
            query = urllib.parse.parse_qs(url.query)
            try:
                have = int(query.get("have", ["0"])[0])
                version = int(query.get("version", ["0"])[0])
            except ValueError:
                self.reply(400, "have and version are numbers")
                return
            state = session.wait(have, version, WAIT_S)
            self.reply(204) if state is None else self.reply(200, state)
        else:
            self.reply(404, "Not found.")

    def do_POST(self) -> None:  # noqa: N802 (http.server's naming)
        if not self.allowed():
            return
        path = urllib.parse.urlparse(self.path).path
        if path == "/sessions":
            data = self.body()
            try:
                offered_presets = {p["name"] for p in presets()}
            except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as error:
                self.reply(503, str(error))
                return
            resumed = None
            if data.get("resume") is not None:
                resumed = next((s for s in saved_sessions() if s["id"] == data.get("resume")), None)
                if resumed is None:
                    self.reply(400, "That conversation is no longer saved here.")
                    return
                if self.hub.open_conversation(resumed["id"]):
                    self.reply(400, "That conversation is already open: pick it under Running sessions.")
                    return
                data["folder"] = resumed["folder"]
            folder = workspace(data.get("folder"))
            if folder is None:
                self.reply(400, f"Not a folder on the desktop: {data.get('folder')}")
            elif data.get("preset") not in offered_presets:
                self.reply(400, "Pick one of the offered presets (the list changes with the cable to Legion).")
            else:
                try:
                    session = self.hub.start(folder, data["preset"], resumed and resumed["id"],
                                             resumed["title"] if resumed else "")
                except OSError as error:
                    self.reply(503, f"Pi did not start: {error}")
                    return
                self.reply(200, {"id": session.id})
        elif match := re.fullmatch(r"/sessions/(\w+)/approval", path):
            session = self.session(match.group(1))
            if session is None:
                return
            data = self.body()
            if session.answer(str(data.get("id")), data.get("allow") is True):
                self.reply(204)
            else:
                self.reply(404, "That question was already answered or has expired.")
        elif match := re.fullmatch(r"/sessions/(\w+)/(prompt|abort)", path):
            session = self.session(match.group(1))
            if session is None:
                return
            if match.group(2) == "abort":
                session.abort()
                self.reply(204)
                return
            text = self.body().get("text")
            if not isinstance(text, str) or not text.strip():
                self.reply(400, "Write something first.")
            elif session.ended or not session.prompt(text):
                self.reply(400, "This session has ended.")
            else:
                self.reply(204)
        else:
            self.reply(404, "Not found.")

    def do_DELETE(self) -> None:  # noqa: N802 (http.server's naming)
        if not self.allowed():
            return
        match = re.fullmatch(r"/sessions/(\w+)", urllib.parse.urlparse(self.path).path)
        if match is None:
            self.reply(404, "Not found.")
            return
        session = self.hub.get(match.group(1))
        if session is not None and session.origin == "desktop" and not session.ended:
            self.reply(400, "This session runs in a terminal on the desktop: close it there.")
            return
        self.hub.remove(match.group(1))
        self.reply(204)


def tailnet_address() -> str:
    """This machine's tailnet IPv4; Tailscale may come up after the session,
    so wait a minute for it, then fail (the unit tries again)."""
    for _ in range(60):
        out = subprocess.run(
            ["ip", "-o", "-4", "addr", "show", "dev", "tailscale0"], capture_output=True, text=True
        ).stdout.split()
        if "inet" in out:
            return out[out.index("inet") + 1].split("/")[0]
        time.sleep(1)
    sys.exit("No tailnet address (tailscale0): Pi Remote's hub not started")


def main() -> None:
    hub = Hub()
    Handler.hub = hub
    server = Server((tailnet_address(), PORT), Handler)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_3
    tls.load_cert_chain(TLS_CERT, TLS_KEY)
    tls.load_verify_locations(CA_CERT)
    tls.verify_mode = ssl.CERT_REQUIRED
    # Handshakes in each request's thread, not in the accepting one.
    server.socket = tls.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    threading.Thread(target=hub.tidy_forever, daemon=True).start()
    threading.Thread(target=Approvals(hub).serve_forever, daemon=True).start()
    threading.Thread(target=Mirror(hub).serve_forever, daemon=True).start()
    # Stopping the service: end the sessions first (remote.service's
    # KillMode=mixed leaves them to this process).
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown).start())
    server.serve_forever()
    hub.close_all(timeout=50)


if __name__ == "__main__":
    main()
