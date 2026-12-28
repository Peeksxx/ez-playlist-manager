"""Turning AI control on and off, and adding the app to AI apps."""

from PySide6.QtWidgets import QCheckBox, QGridLayout

from ai.connect import ConnectError, apps
from ui.dialogs import Dialog
from ui.widgets import Callout, button, label, set_kind

WARNING = ("Spotify's developer rules don't allow apps to be used by AI assistants or to give them Spotify data, and "
           "there is no exception for your own playlists. Spotify could block your developer app if you turn this on.")


class ConnectAiDialog(Dialog):
    def __init__(self, window, server):
        super().__init__(window, "Connect AI", "Done", 540)
        self.window_, self.server = window, server
        self.buttons.itemAt(2).widget().hide()
        self.text("ChatGPT, Codex and Claude can read and change your playlists when you ask them to. Every change shows "
                  "up in the bar at the bottom, where you can undo it.")
        warning = Callout()
        warning.say(WARNING, "callout", closable=False)
        self.body.addWidget(warning)
        self.switch = QCheckBox("Let AI apps on this PC control EZ-Playlist-Manager")
        self.switch.setChecked(server.running())
        self.switch.toggled.connect(self._toggle)
        self.body.addWidget(self.switch)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(10)
        self.grid.setColumnStretch(1, 1)
        self.rows = []
        for number, app in enumerate(apps()):
            state, act = label("", "muted"), button("")
            act.clicked.connect(lambda _=False, app=app: self._act(app))
            self.grid.addWidget(label(app.name), number, 0)
            self.grid.addWidget(state, number, 1)
            self.grid.addWidget(act, number, 2)
            self.rows.append((app, state, act))
        self.body.addLayout(self.grid)
        self.note = self.text("", "small")
        self._show()

    def _show(self):
        for app, state, act in self.rows:
            connected, found = app.connected(), app.found()
            state.setText("Added" if connected else "" if found else "Not found on this PC")
            set_kind(state, "good" if connected else "muted")
            act.setText("Remove" if connected else "Add")
            act.setAccessibleName(f"{act.text()} {app.name}")
            act.setVisible(connected or found)
            act.setEnabled(connected or self.switch.isChecked())

    def _toggle(self, on):
        self.window_.set_ai(on)
        self.switch.setChecked(self.server.running())
        self._show()

    def _say(self, text, kind="small"):
        set_kind(self.note, kind)
        self.note.setText(text)

    def _act(self, app):
        connected = app.connected()

        def done(_):
            self._say(f"Removed from {app.name}." if connected else f"Added to {app.name}. {app.restart}")
            self._show()

        def failed(error):
            self._say(str(error) if isinstance(error, ConnectError) else f"Something went wrong: {error}", "danger")
            self._show()

        self._say("One moment...")
        self.window_.jobs.read(app.disconnect if connected else app.connect, done, failed)
