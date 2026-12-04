#!/usr/bin/env python3
"""Sign in to a FortiGate SSL VPN with SAML and print its session cookie.

Usage: x86-64-setup-fortivpn-login <gateway host[:port]>

Opens the gateway's SAML login page (``/remote/saml/start``) in a window.
Once the identity provider has signed you in, the gateway sets the cookie
``SVPNCOOKIE``; it is printed as ``SVPNCOOKIE=<value>`` on standard output
(for ``openfortivpn --cookie-on-stdin``) and the window closes. Closing the
window first prints nothing and exits with status 1.

A passkey request (Microsoft's "Face, fingerprint, PIN or security key")
opens a small dialog: it says what the request waits for, asks a security
key's PIN, and its "Use another way" cancels the request, so the identity
provider offers its other ways to sign in. Without it the page waits forever.

Started sandboxed by app/FortiGate VPN.sh. The browser profile is kept in the
home directory, so the identity provider can remember you.
"""

import sys

from PyQt6.QtCore import QUrl
from PyQt6.QtNetwork import QNetworkCookie
from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineWebAuthUxRequest
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QInputDialog, QLabel, QLineEdit,
                             QVBoxLayout, QWidget)

State = QWebEngineWebAuthUxRequest.WebAuthUxState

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


def passkey_message(request: QWebEngineWebAuthUxRequest) -> str:
    """What a passkey request waits for, in words."""
    state = request.state()
    if state == State.RequestFailed:
        reason = request.requestFailureReason().name
        return f"The passkey sign-in failed ({reason}).\nTry again, or use another way to sign in."
    if state == State.FinishTokenCollection:
        return "Touch your security key to finish signing in."
    return ("The sign-in page asks for a passkey or security key.\n"
            "Plug in your security key and touch it, or use another way to sign in.")


class PasskeyDialog(QDialog):
    """Follows one passkey request; "Use another way" cancels it."""

    def __init__(self, request: QWebEngineWebAuthUxRequest, parent: QWidget) -> None:
        super().__init__(parent)
        self.request = request
        self.setWindowTitle("Passkey sign-in")
        self.label = QLabel()
        self.label.setWordWrap(True)
        self.buttons = QDialogButtonBox()
        self.retry_button = self.buttons.addButton("Try again", QDialogButtonBox.ButtonRole.AcceptRole)
        self.other_button = self.buttons.addButton("Use another way", QDialogButtonBox.ButtonRole.RejectRole)
        self.retry_button.clicked.connect(request.retry)
        self.other_button.clicked.connect(request.cancel)
        self.rejected.connect(self.cancel)
        layout = QVBoxLayout(self)
        layout.addWidget(self.label)
        layout.addWidget(self.buttons)
        request.stateChanged.connect(self.update_state)
        self.update_state(request.state())

    def cancel(self) -> None:
        if self.request.state() not in (State.Cancelled, State.Completed):
            self.request.cancel()

    def update_state(self, state) -> None:
        if state in (State.Cancelled, State.Completed):
            self.done(0)
            return
        if state == State.SelectAccount:
            names = self.request.userNames()
            name, ok = QInputDialog.getItem(self, "Passkey sign-in", "Account:", names, 0, False)
            if ok:
                self.request.setSelectedAccount(name)
            else:
                self.request.cancel()
            return
        if state == State.CollectPin:
            pin_request = self.request.pinRequest()
            prompt = "Security key PIN:"
            if pin_request.error.name != "NoError":
                prompt = f"Wrong PIN ({pin_request.remainingAttempts} tries left). Security key PIN:"
            pin, ok = QInputDialog.getText(self, "Passkey sign-in", prompt, QLineEdit.EchoMode.Password)
            if ok and pin:
                self.request.setPin(pin)
            else:
                self.request.cancel()
            return
        self.label.setText(passkey_message(self.request))
        self.retry_button.setVisible(state == State.RequestFailed)
        self.show()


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
    page.webAuthUxRequested.connect(lambda request: PasskeyDialog(request, view))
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
