"""The page that walks through connecting a Spotify account."""

import re

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QGridLayout, QLineEdit, QScrollArea, QWidget

from core.spotify import DASHBOARD, REDIRECT
from ui.widgets import box, button, label, line, open_link, set_kind

CLIENT_ID = re.compile(r"[0-9a-fA-F]{32}")
CHECKS = {
    "checking": ("small", "Checking with Spotify..."),
    "good": ("good", "Spotify knows this app. Press Connect."),
    "bad": ("danger", "Spotify doesn't know this Client ID. Copy it again from your app's Settings page."),
    "format": ("danger", "A Client ID is 32 letters and numbers."),
    "": ("small", ""),
}


class ConnectPage(QScrollArea):
    connect_requested = Signal(str)
    cancel_requested = Signal()

    def __init__(self, auth, jobs):
        super().__init__()
        self.auth, self.jobs, self.waiting = auth, jobs, False
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        column = QWidget()
        column.setMaximumWidth(620)
        self.form = box(parent=column, spacing=12)
        inner = QWidget()
        row = box(False, (32, 40, 32, 32), parent=inner)
        row.addStretch(1)
        row.addWidget(column, 20)
        row.addStretch(1)
        self.setWidget(inner)

        self.form.addWidget(label("Connect your Spotify", "title"))
        self.form.addWidget(label("EZ-Playlist-Manager talks to Spotify through a free developer app that you own. "
                                  "Setting it up takes about two minutes and you only do it once. You need Spotify "
                                  "Premium.", "muted", True))
        self._step(1, "Open the Spotify dashboard", "Log in with your Spotify account and accept the developer terms if "
                                                    "it asks.")
        self.form.addWidget(button("Open the dashboard", lambda: open_link(DASHBOARD)))
        self._step(2, "Create an app", "Press Create app and fill in these values. Press Add next to the redirect URI, "
                                       "tick Web API and press Save.")
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        for number, (name, value) in enumerate((("App name", "EZ-Playlist-Manager"),
                                                ("App description", "Personal playlist manager"),
                                                ("Redirect URI", REDIRECT))):
            shown = label(value, "code")
            shown.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            copy = button("Copy")
            copy.setAccessibleName(f"Copy {name.lower()}")
            copy.clicked.connect(lambda _=False, value=value, copy=copy: self._copy(value, copy))
            grid.addWidget(label(name, "muted"), number, 0)
            grid.addWidget(shown, number, 1)
            grid.addWidget(copy, number, 2)
        self.form.addLayout(grid)
        self._step(3, "Paste the Client ID", "On your new app's page, open Settings and copy the Client ID. It is filled "
                                             "in by itself when you come back here.")
        self.client_id = QLineEdit()
        self.client_id.setPlaceholderText("Client ID")
        self.client_id.setAccessibleName("Client ID")
        self.connect_button = button("Connect", self._submit, "main")
        row = box(False, spacing=8)
        row.addWidget(self.client_id, 1)
        row.addWidget(self.connect_button)
        self.form.addLayout(row)
        self.verdict = label(wrap=True)
        self.form.addWidget(self.verdict)
        self.hint = label("If the browser says \"INVALID_CLIENT: Invalid redirect URI\", the redirect URI from step 2 "
                          "is missing. Add it, press Save, then press Connect again.", "small", True)
        self.form.addWidget(self.hint)
        self.form.addWidget(line())
        self.form.addWidget(label("Your login is stored in Windows Credential Manager. The app only talks to Spotify.",
                                  "small", True))
        self.form.addStretch(1)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self._check)
        self.client_id.textChanged.connect(self._typed)
        self.client_id.returnPressed.connect(self._submit)
        self.set_waiting(False)

    def _step(self, number, title, text):
        self.form.addSpacing(14)
        self.form.addWidget(label(f"{number}. {title}", "heading"))
        self.form.addWidget(label(text, "", True))

    def _copy(self, value, copy):
        QGuiApplication.clipboard().setText(value)
        copy.setText("Copied")
        QTimer.singleShot(1500, copy, lambda: copy.setText("Copy"))

    def _say(self, state):
        kind, text = CHECKS[state]
        set_kind(self.verdict, kind)
        self.verdict.setText(text)
        self.verdict.setVisible(bool(text))
        self.connect_button.setEnabled(self.waiting or bool(CLIENT_ID.fullmatch(self.value())) and state != "bad")

    def value(self):
        return self.client_id.text().strip()

    def _typed(self, _):
        self.timer.stop()
        if CLIENT_ID.fullmatch(self.value()):
            self._say("checking")
            self.timer.start()
        else:
            self._say("format" if len(self.value()) >= 32 else "")

    def _check(self):
        value = self.value()

        def done(known):
            if value == self.value() and not self.waiting:
                self._say({True: "good", False: "bad", None: ""}[known])

        self.jobs.read(lambda: self.auth.check(value), done)

    def _submit(self):
        if self.waiting:
            self.cancel_requested.emit()
        elif CLIENT_ID.fullmatch(self.value()):
            self.connect_requested.emit(self.value())

    def set_waiting(self, waiting):
        self.waiting = waiting
        self.client_id.setEnabled(not waiting)
        self.connect_button.setText("Cancel" if waiting else "Connect")
        self._say("")
        self.hint.setVisible(waiting)
        if waiting:
            set_kind(self.verdict, "")
            self.verdict.setText("Approve the request in your browser.")
            self.verdict.show()

    def paste(self):
        """Fill in a Client ID that was just copied."""
        text = QGuiApplication.clipboard().text().strip()
        if not self.waiting and not self.value() and CLIENT_ID.fullmatch(text):
            self.client_id.setText(text)
