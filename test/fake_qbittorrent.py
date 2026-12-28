"""A local stand-in for qBittorrent's web interface, for the tests of the programs that log into it.

As qBittorrent 5.3: a login is a session cookie (QBT_SID_<port>), refused with "Fails."; it keeps only its
newest LIMIT logins; a request without a live one is refused (403).
"""

import http.server
import itertools
import threading


class FakeQBittorrent:
    LIMIT = 15

    def __init__(self, password: str = "secret"):
        self.password = password
        self.sessions: list[str] = []
        self.logins = 0  # Tried, refused ones too
        self.requests: list[str] = []  # The routes answered, logins aside
        self.answers: dict[str, str] = {}  # Route -> its answer ("" if none)
        ids = itertools.count()
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _answer(self, status: int, body: str = "", cookie: str | None = None) -> None:
                data = body.encode()
                self.send_response(status)
                if cookie:
                    self.send_header("Set-Cookie", f"QBT_SID_8085={cookie}; HttpOnly; path=/")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _handle(self) -> None:
                fields = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                route = self.path.removeprefix("/api/v2/")
                if route == "auth/login":
                    fake.logins += 1
                    if f"password={fake.password}" not in fields.split("&"):
                        return self._answer(200, "Fails.")
                    sid = str(next(ids))
                    fake.sessions = (fake.sessions + [sid])[-fake.LIMIT:]
                    return self._answer(204, cookie=sid)
                cookie = self.headers.get("Cookie") or ""
                if not any(f"QBT_SID_8085={sid}" in cookie.split("; ") for sid in fake.sessions):
                    return self._answer(403, "Forbidden")
                fake.requests.append(route)
                self._answer(200, fake.answers.get(route, ""))

            do_GET = do_POST = _handle

            def log_message(self, *args) -> None:
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def forget_all(self) -> None:
        """What happens to a login unused while others log in."""
        self.sessions = []

    def __enter__(self) -> "FakeQBittorrent":
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_) -> None:
        self.server.shutdown()
        self.server.server_close()
