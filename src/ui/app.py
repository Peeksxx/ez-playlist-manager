"""Starts the window once, and brings it to the front when the app is started again."""

import ctypes
import os
import sys
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from ai.server import Server
from core.library import Library
from core.spotify import Auth, Spotify
from core.store import APP_NAME, Store
from ui.theme import theme
from ui.window import Window

BUILD = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2])) / "build"


def show_running(name):
    """True when the app was already open. It is asked to come to the front."""
    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(500):
        return False
    ctypes.windll.user32.AllowSetForegroundWindow(-1)
    socket.write(b"show")
    socket.waitForBytesWritten(500)
    socket.disconnectFromServer()
    return True


def main():
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("peeksxx.EZ-Playlist-Manager")
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(QIcon(str(BUILD / "icon.ico")))
    app.setQuitOnLastWindowClosed(False)
    name = f"{APP_NAME}-{os.environ.get('USERNAME', '')}"
    if show_running(name):
        return
    server = QLocalServer(app)
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    server.listen(name)
    theme.start(app)
    store = Store()
    store.adopt_old_login()
    auth = Auth(store)
    library = Library(Spotify(auth), store)
    window = Window(library, auth, Server(library), BUILD)

    def started_again():
        server.nextPendingConnection().deleteLater()
        window.bring_to_front()

    server.newConnection.connect(started_again)
    window.show()
    window.start()
    code = app.exec()
    # Requests that only read may still be waiting for Spotify, and there is no reason to wait for them.
    os._exit(code)
