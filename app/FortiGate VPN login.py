#!/usr/bin/env python3
"""Sign in to a FortiGate SSL VPN with SAML and print its session cookie.

Usage: x86-64-setup-fortivpn-login <gateway host[:port]>

Opens the gateway's SAML login page (``/remote/saml/start``) in a window.
Once the identity provider has signed you in, the gateway sets the cookie
``SVPNCOOKIE``; it is printed as ``SVPNCOOKIE=<value>`` on standard output
(for ``openfortivpn --cookie-on-stdin``) and the window closes. Closing the
window first prints nothing and exits with status 1.

Started sandboxed by app/FortiGate VPN.sh. The browser profile is kept in the
home directory, so the identity provider can remember you.
"""

import sys

from PyQt6.QtCore import QUrl
from PyQt6.QtNetwork import QNetworkCookie
from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication

COOKIE = b"SVPNCOOKIE"


def gateway_cookie(cookie: QNetworkCookie, host: str) -> str | None:
    """The VPN session in ``cookie``, when it is the gateway's (and not the empty one it sets first)."""
    if bytes(cookie.name()) != COOKIE:
        return None
    value = bytes(cookie.value()).decode(errors="replace")
    domain = cookie.domain().lstrip(".")
    if not value or (domain and host != domain and not host.endswith("." + domain)):
        return None
    return value


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    gateway = sys.argv[1]
    host = gateway.split(":", 1)[0]

    app = QApplication(sys.argv[:1])
    app.setApplicationName("FortiGate VPN")
    profile = QWebEngineProfile("login", app)
    page = QWebEnginePage(profile, app)
    view = QWebEngineView()
    view.setPage(page)
    view.setWindowTitle(f"VPN login: {gateway}")
    view.resize(900, 760)

    found: list[str] = []

    def on_cookie(cookie: QNetworkCookie) -> None:
        value = gateway_cookie(cookie, host)
        if value and not found:
            found.append(value)
            view.close()

    profile.cookieStore().cookieAdded.connect(on_cookie)
    page.load(QUrl(f"https://{gateway}/remote/saml/start"))
    view.show()
    app.exec()
    # The page and its profile go before the application, or Qt WebEngine warns.
    view.setPage(None)
    del page, profile
    if not found:
        return 1
    print(f"SVPNCOOKIE={found[0]}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
