#!/usr/bin/env python3
"""The FortiGate VPN in the system tray: x86-64-setup-fortivpn.

Started by the app's menu entry only (x86-64-setup-fortivpn --connect), on the
hosts with openfortivpn: nothing starts it at login, so the icon is in the tray
from when the app is opened until Quit or logout, which disconnect first. Its
icon, in the panel's text colour like Plasma's own,
shows the connection: faded when disconnected, blinking while signing in or
connecting, bright with a green dot once connected. A click
connects or disconnects; its menu also changes the gateway.

Connecting runs the two other commands of the app:
  1. x86-64-setup-fortivpn-signin <gateway> (config/app/FortiGate VPN/FortiGate VPN sign-in.sh):
     the sandboxed SAML login window, which prints the session cookie;
  2. sudo -n x86-64-setup-fortivpn-connect <gateway> (app/FortiGate VPN
     connect.sh), which reads the cookie on its input and runs openfortivpn
     as root until it gets SIGTERM (sudo relays it). The wheel group's sudo
     asks no password (build/g_setup_user.py).

Starting the command again (the menu entry) asks the running tray to connect.
"""

import re
import signal
import sys
from pathlib import Path

from PyQt6.QtCore import QProcess, Qt, QTimer
from PyQt6.QtGui import QAction, QColor, QIcon, QPainter, QPalette, QPixmap
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QApplication, QInputDialog, QLineEdit, QMenu, QSystemTrayIcon

VPN_HOME = Path("/home/max/app/FortiGate VPN")
GATEWAY_FILE = VPN_HOME / "gateway"
LOG_FILE = VPN_HOME / "connection.log"
SIGNIN = "/usr/local/bin/x86-64-setup-fortivpn-signin"
CONNECT = "/usr/local/bin/x86-64-setup-fortivpn-connect"
SERVER_NAME = "x86-64-setup-fortivpn"
TUNNEL_UP = "Tunnel is up and running"
ICON = "network-vpn-symbolic"
SIZE = 64
FADED = 0.4
CONNECTED_DOT = QColor("#27ae60")  # Breeze's "positive" green
BLINK_MS = 600

DISCONNECTED, SIGNING_IN, CONNECTING, CONNECTED, DISCONNECTING = (
    "Disconnected", "Signing in…", "Connecting…", "Connected", "Disconnecting…")


def valid_gateway(gateway: str) -> bool:
    """A host name, maybe with a port: what the connect helper accepts too (never an option)."""
    return re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*(:[0-9]+)?", gateway) is not None


def read_gateway() -> str:
    try:
        gateway = GATEWAY_FILE.read_text().strip()
    except OSError:
        return ""
    return gateway if valid_gateway(gateway) else ""


def last_error(output: str) -> str:
    """The line of openfortivpn's output that says why it stopped."""
    for line in reversed(output.splitlines()):
        if line.startswith("ERROR:"):
            return line.removeprefix("ERROR:").strip()
    return ""


def tray_pixmap(icon: QIcon, color: QColor, lit: bool, connected: bool) -> QPixmap:
    """The symbolic icon in the panel's text colour: faded unless lit, with a green dot once connected."""
    shape = icon.pixmap(SIZE)
    shape.setDevicePixelRatio(1)  # Drawn pixel for pixel (a scaled screen gives SIZE times its scale)
    pixmap = QPixmap(shape.size())
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setOpacity(1.0 if lit else FADED)
    painter.drawPixmap(0, 0, shape)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(pixmap.rect(), color)
    if connected:
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setOpacity(1.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(CONNECTED_DOT)
        dot = pixmap.width() * 3 // 8
        painter.drawEllipse(pixmap.width() - dot, pixmap.height() - dot, dot, dot)
    painter.end()
    return pixmap


class Tray:
    def __init__(self, app: QApplication) -> None:
        self.app = app
        self.state = DISCONNECTED
        self.signin: QProcess | None = None
        self.connection: QProcess | None = None
        self.output = ""
        self.quitting = False
        self.blink_on = True

        if not QIcon.hasThemeIcon(ICON):
            QIcon.setThemeName("breeze")  # Started outside Plasma's environment: its icons all the same
        self.icon = QIcon.fromTheme(ICON)
        self.tray = QSystemTrayIcon()
        self.menu = QMenu()
        self.status_action = self.menu.addAction("")
        self.status_action.setEnabled(False)
        self.menu.addSeparator()
        self.toggle_action = self.menu.addAction("Connect")
        self.toggle_action.triggered.connect(self.toggle)
        self.gateway_action = QAction("Change gateway…")
        self.gateway_action.triggered.connect(self.ask_gateway)
        self.menu.addAction(self.gateway_action)
        self.menu.addSeparator()
        self.menu.addAction("Quit").triggered.connect(self.quit)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self.on_activated)

        self.blink = QTimer()
        self.blink.setInterval(BLINK_MS)
        self.blink.timeout.connect(self.on_blink)
        self.set_state(DISCONNECTED)
        self.tray.show()

    # The icon and the menu follow the state
    def set_state(self, state: str) -> None:
        self.state = state
        busy = state in (SIGNING_IN, CONNECTING, DISCONNECTING)
        if busy and not self.blink.isActive():
            self.blink.start()
        elif not busy:
            self.blink.stop()
            self.blink_on = True
        self.draw()
        gateway = read_gateway() or "no gateway yet"
        self.status_action.setText(f"{state} ({gateway})")
        self.tray.setToolTip(f"FortiGate VPN: {state}\n{gateway}")
        self.toggle_action.setText("Connect" if state == DISCONNECTED else
                                   "Cancel" if state == SIGNING_IN else "Disconnect")
        self.toggle_action.setEnabled(state != DISCONNECTING)
        self.gateway_action.setEnabled(state == DISCONNECTED)

    def draw(self) -> None:
        lit = self.state == CONNECTED or (self.state != DISCONNECTED and self.blink_on)
        self.tray.setIcon(QIcon(tray_pixmap(self.icon, self.app.palette().color(QPalette.ColorRole.WindowText),
                                            lit, self.state == CONNECTED)))

    def on_blink(self) -> None:
        self.blink_on = not self.blink_on
        self.draw()

    def on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.toggle()

    def toggle(self) -> None:
        if self.state == DISCONNECTED:
            self.connect()
        elif self.state == SIGNING_IN and self.signin is not None:
            self.signin.terminate()
        elif self.state in (CONNECTING, CONNECTED):
            self.disconnect()

    def ask_gateway(self) -> str:
        gateway, ok = QInputDialog.getText(
            None, "FortiGate VPN", "VPN gateway (host or host:port, as in FortiClient):",
            QLineEdit.EchoMode.Normal, read_gateway())
        gateway = gateway.strip()
        if not ok or not valid_gateway(gateway):
            return ""
        VPN_HOME.mkdir(parents=True, exist_ok=True)
        GATEWAY_FILE.write_text(gateway + "\n")
        self.set_state(self.state)
        return gateway

    # 1. The sign-in window
    def connect(self) -> None:
        gateway = read_gateway() or self.ask_gateway()
        if not gateway:
            return
        self.gateway = gateway
        self.signin = QProcess()
        self.signin.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        self.signin.finished.connect(self.on_signed_in)
        self.signin.start(SIGNIN, [gateway])
        self.set_state(SIGNING_IN)

    def on_signed_in(self, code: int, _status: QProcess.ExitStatus) -> None:
        signin, self.signin = self.signin, None
        cookie = bytes(signin.readAllStandardOutput()).decode(errors="replace").strip()
        signin.deleteLater()
        if code != 0 or not cookie.startswith("SVPNCOOKIE=") or self.quitting:
            self.set_state(DISCONNECTED)
            if self.quitting:
                self.app.quit()
            return
        self.start_connection(cookie)

    # 2. The connection
    def start_connection(self, cookie: str) -> None:
        self.output = ""
        LOG_FILE.write_text("")  # openfortivpn's output, of the last connection only
        self.connection = QProcess()
        self.connection.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.connection.readyReadStandardOutput.connect(self.on_output)
        self.connection.finished.connect(self.on_disconnected)
        self.connection.start("sudo", ["-n", CONNECT, self.gateway])
        self.connection.write((cookie + "\n").encode())
        self.connection.closeWriteChannel()
        self.set_state(CONNECTING)

    def on_output(self) -> None:
        text = bytes(self.connection.readAllStandardOutput()).decode(errors="replace")
        self.output += text
        with LOG_FILE.open("a") as log:
            log.write(text)
        if TUNNEL_UP in text and self.state == CONNECTING:
            self.set_state(CONNECTED)
            self.tray.showMessage("FortiGate VPN", f"Connected to {self.gateway}",
                                  QSystemTrayIcon.MessageIcon.Information, 4000)

    def disconnect(self) -> None:
        if self.connection is not None:
            self.set_state(DISCONNECTING)
            self.connection.terminate()  # SIGTERM to sudo, which relays it to the helper

    def on_disconnected(self, code: int, _status: QProcess.ExitStatus) -> None:
        expected = self.state == DISCONNECTING
        self.connection.deleteLater()
        self.connection = None
        self.set_state(DISCONNECTED)
        if self.quitting:
            self.app.quit()
        elif not expected:
            reason = last_error(self.output) or f"openfortivpn stopped (status {code})"
            self.tray.showMessage("FortiGate VPN", f"Disconnected: {reason}",
                                  QSystemTrayIcon.MessageIcon.Warning, 8000)

    def quit(self) -> None:
        self.quitting = True
        if self.connection is not None:
            self.disconnect()
        elif self.signin is not None:
            self.signin.terminate()
        else:
            self.app.quit()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("FortiGate VPN")
    app.setDesktopFileName("fortivpn")
    app.setQuitOnLastWindowClosed(False)

    # One tray: a second start asks the first one to connect
    socket = QLocalSocket()
    socket.connectToServer(SERVER_NAME)
    if socket.waitForConnected(500):
        socket.write(b"connect\n")
        socket.waitForBytesWritten(500)
        return 0
    QLocalServer.removeServer(SERVER_NAME)
    server = QLocalServer()
    server.listen(SERVER_NAME)

    tray = Tray(app)

    def on_client() -> None:
        client = server.nextPendingConnection()
        client.readyRead.connect(lambda: tray.state == DISCONNECTED and tray.connect())
        client.disconnected.connect(client.deleteLater)

    server.newConnection.connect(on_client)

    # Logout: disconnect first
    signal.signal(signal.SIGTERM, lambda *_: QTimer.singleShot(0, tray.quit))
    signal.signal(signal.SIGINT, lambda *_: QTimer.singleShot(0, tray.quit))
    wake = QTimer()
    wake.timeout.connect(lambda: None)  # Python runs the signal handlers between Qt events
    wake.start(500)

    if "--connect" in sys.argv[1:]:
        QTimer.singleShot(0, tray.connect)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
