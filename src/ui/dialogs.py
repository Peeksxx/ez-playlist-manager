"""The questions the app asks in a window of their own."""

import math
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QLineEdit, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QScrollArea, QSpinBox, QWidget)

from core.songs import LIKED, RECENT, artists, label as song_label, parse_list, plural, read_csv
from ui.lists import format_date
from ui.theme import theme
from ui.widgets import Choice, SearchField, box, button, label, set_kind

PRIVACY = ["Private", "Public", "Collaborative"]


class Dialog(QDialog):
    def __init__(self, parent, title, yes="OK", width=460):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(width)
        self.body = box(spacing=12)
        self.yes = button(yes, self.accept, "main")
        self.yes.setDefault(True)
        self.buttons = box(False, spacing=8)
        self.buttons.addStretch(1)
        self.buttons.addWidget(self.yes)
        self.buttons.addWidget(button("Cancel", self.reject))
        column = box(parent=self, margins=(24, 20, 24, 20), spacing=20)
        column.addWidget(label(title, "heading", True))
        column.addLayout(self.body, 1)
        column.addLayout(self.buttons)

    def showEvent(self, event):
        super().showEvent(event)
        theme.frame(self)
        self.resize(self.width(), max(self.minimumHeight(), self.layout().totalHeightForWidth(self.width())))

    def text(self, text, kind=""):
        made = label(text, kind, wrap=True)
        self.body.addWidget(made)
        return made

    def field(self, hint, text=""):
        made = QLineEdit(text)
        made.setPlaceholderText(hint)
        made.setAccessibleName(hint)
        self.body.addWidget(made)
        return made

    def row(self, name, widget):
        row = box(False, spacing=12)
        row.addWidget(label(name))
        row.addStretch(1)
        row.addWidget(widget)
        widget.setAccessibleName(name)
        self.body.addLayout(row)
        return widget

    def scroll(self):
        area, inner = QScrollArea(), QWidget()
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.Shape.NoFrame)
        area.setMinimumHeight(320)
        area.setWidget(inner)
        self.body.addWidget(area, 1)
        return box(parent=inner, margins=(0, 0, 12, 0), spacing=6)


def ask(parent, title, text, *choices):
    """Ask a question. Returns the number of the choice, or None for Cancel."""
    dialog = Dialog(parent, title, choices[0])
    dialog.text(text)
    dialog.choice = 0
    for number, choice in enumerate(choices[1:], 1):
        def pick(number=number):
            dialog.choice = number
            dialog.accept()
        dialog.buttons.insertWidget(1 + number, button(choice, pick))
    return dialog.choice if dialog.exec() else None


class DetailsDialog(Dialog):
    """The name, description and privacy of a playlist."""

    def __init__(self, parent, title, yes="Save", playlist=None):
        super().__init__(parent, title, yes)
        playlist = playlist or {"name": "", "description": "", "public": False, "collaborative": False}
        self.name = self.field("Name", playlist["name"])
        self.name.setMaxLength(100)
        self.description = QPlainTextEdit(playlist["description"])
        self.description.setPlaceholderText("Description (optional)")
        self.description.setAccessibleName("Description")
        self.description.setFixedHeight(84)
        self.description.setTabChangesFocus(True)
        self.body.addWidget(self.description)
        self.privacy = Choice(items=PRIVACY)
        self.privacy.setCurrentIndex(2 if playlist["collaborative"] else int(playlist["public"]))
        self.row("Who can see it", self.privacy)
        self.note = self.text("", "small")
        self.privacy.currentIndexChanged.connect(self._sync)
        self.name.textChanged.connect(self._sync)
        self.name.selectAll()
        self._sync()

    def _sync(self, *_):
        self.yes.setEnabled(bool(self.name.text().strip()))
        self.note.setText(["Only you can see it, and anyone you send the link to.",
                           "It can show up on your profile and in search.",
                           "People you share it with can add and remove songs."][self.privacy.currentIndex()])

    def values(self):
        choice = self.privacy.currentIndex()
        return {"name": self.name.text().strip(), "public": choice == 1, "collaborative": choice == 2,
                "description": " ".join(self.description.toPlainText().split())[:300]}


class DuplicatesDialog(Dialog):
    def __init__(self, parent, songs, groups):
        super().__init__(parent, "Duplicates", "Remove duplicates", 560)
        self.groups, self.choices = groups, []
        self.text("Choose which copy of each song to keep. The others are removed from the playlist. Spotify can give the "
                  "copy you keep today's date as its Date added.")
        column = self.scroll()
        for rows, certain in groups:
            song = songs[rows[0]]
            column.addWidget(label(song_label(song), "strong", True))
            if not certain:
                column.addWidget(label("These have the same name, but can be different recordings.", "small", True))
            choice = Choice(song_label(song))
            choice.addItem("Keep all")
            for row in rows:
                choice.addItem(f"Keep #{row + 1}, added {format_date(songs[row]['added_at']) or 'on an unknown date'}, "
                               f"{songs[row]['album']}")
            choice.setCurrentIndex(1 if certain else 0)
            choice.currentIndexChanged.connect(self._sync)
            column.addWidget(choice)
            column.addSpacing(10)
            self.choices.append(choice)
        column.addStretch(1)
        self._sync()

    def _sync(self, *_):
        count = len(self.rows())
        self.yes.setText(f"Remove {plural(count, 'song')}")
        self.yes.setEnabled(bool(count))

    def rows(self):
        picked = [(rows, certain, choice.currentIndex()) for (rows, certain), choice in zip(self.groups, self.choices)
                  if choice.currentIndex()]
        # A group of similar songs can hold the rows of a certain group, and then its choice is the one that counts.
        kept = {rows[number - 1] for rows, certain, number in picked if not certain}
        return {row for rows, _, number in picked for row in rows if row != rows[number - 1]} - kept


class PickList(QWidget):
    """Playlists with a checkbox each."""
    changed = Signal()

    def __init__(self, playlists, chosen=()):
        super().__init__()
        self.playlists = playlists
        self.filter, self.list = SearchField("Filter playlists"), QListWidget()
        self.list.setProperty("kind", "box")
        self.list.setMinimumHeight(260)
        self.list.setAccessibleName("Playlists")
        for playlist in playlists:
            item = QListWidgetItem(f"{playlist['name']} ({plural(playlist['total'], 'song')})", self.list)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if playlist["id"] in chosen else Qt.CheckState.Unchecked)
        column = box(parent=self, spacing=8)
        column.addWidget(self.filter)
        column.addWidget(self.list, 1)
        self.filter.textChanged.connect(self._filter)
        self.list.itemChanged.connect(lambda _: self.changed.emit())

    def _filter(self, text):
        for row, playlist in enumerate(self.playlists):
            self.list.item(row).setHidden(text.strip().casefold() not in playlist["name"].casefold())

    def chosen(self):
        return [playlist for row, playlist in enumerate(self.playlists)
                if self.list.item(row).checkState() == Qt.CheckState.Checked]


class MergeDialog(Dialog):
    def __init__(self, parent, playlists, chosen=()):
        super().__init__(parent, "Merge playlists", "Create playlist")
        self.text("The songs of the playlists you pick are copied into a new playlist.")
        self.name = self.field("Name of the new playlist")
        self.pick = PickList(playlists, chosen)
        self.body.addWidget(self.pick, 1)
        self.skip = QCheckBox("Add every song only once")
        self.skip.setChecked(True)
        self.body.addWidget(self.skip)
        self.name.textChanged.connect(self._sync)
        self.pick.changed.connect(self._sync)
        self._sync()

    def _sync(self, *_):
        self.yes.setEnabled(len(self.pick.chosen()) > 1 and bool(self.name.text().strip()))


class TargetsDialog(Dialog):
    def __init__(self, parent, playlists, count):
        super().__init__(parent, f"Add {plural(count, 'song')} to playlists", "Add")
        self.pick = PickList(playlists)
        self.body.addWidget(self.pick, 1)
        self.skip = QCheckBox("Skip songs a playlist already has")
        self.skip.setChecked(True)
        self.body.addWidget(self.skip)
        self.pick.changed.connect(self._sync)
        self._sync()

    def _sync(self):
        count = len(self.pick.chosen())
        self.yes.setText(f"Add to {plural(count, 'playlist')}" if count else "Add")
        self.yes.setEnabled(bool(count))


class SplitDialog(Dialog):
    def __init__(self, parent, playlist):
        super().__init__(parent, "Split playlist", "Split")
        self.playlist, self.size = playlist, QSpinBox()
        self.size.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.size.setRange(max(1, math.ceil(playlist["total"] / 50)), max(1, playlist["total"] - 1))
        self.size.setValue(min(50, max(1, playlist["total"] // 2)))
        self.row("Songs in each playlist", self.size)
        self.note = self.text("", "muted")
        self.size.valueChanged.connect(self._sync)
        self._sync()

    def _sync(self, *_):
        count, name = math.ceil(self.playlist["total"] / self.size.value()), self.playlist["name"]
        self.note.setText(f"This makes {count} new playlists, \"{name} (1)\" to \"{name} ({count})\". "
                          f"\"{name}\" itself stays as it is.")


class ImportDialog(Dialog):
    def __init__(self, parent):
        super().__init__(parent, "Import songs", "Find songs", 520)
        self.text("Paste a list with one song per line, as \"Artist - Title\" or a Spotify link, or open a CSV file.")
        self.name = self.field("Name of the new playlist")
        self.lines = QPlainTextEdit()
        self.lines.setPlaceholderText("Artist - Title")
        self.lines.setAccessibleName("Songs, one per line")
        self.lines.setMinimumHeight(240)
        self.lines.setTabChangesFocus(True)
        self.body.addWidget(self.lines, 1)
        self.status = self.text("", "small")
        self.buttons.insertWidget(0, button("Open CSV file...", self._open))
        self.rows = None
        self.name.textChanged.connect(self._sync)
        self.lines.textChanged.connect(self._typed)
        self._sync()

    def _open(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open CSV file", str(Path.home() / "Documents"),
                                              "CSV files (*.csv)")
        if not path:
            return
        try:
            rows = read_csv(path)
        except (OSError, ValueError, UnicodeError):
            rows = []
        set_kind(self.status, "small" if rows else "danger")
        if not rows:
            self.status.setText("No songs were found in that file. It needs a title or uri column.")
            return
        self.rows = rows
        self.lines.setEnabled(False)
        self.lines.setPlaceholderText(f"{plural(len(rows), 'song')} from {Path(path).name}")
        self.lines.blockSignals(True)
        self.lines.clear()
        self.lines.blockSignals(False)
        if not self.name.text().strip():
            self.name.setText(Path(path).stem)
        self._sync()

    def _typed(self):
        set_kind(self.status, "small")
        self._sync()

    def entries(self):
        return self.rows if self.rows is not None else parse_list(self.lines.toPlainText())

    def _sync(self, *_):
        count = len(self.entries())
        self.status.setText(plural(count, "song") if count else "")
        self.yes.setEnabled(bool(count) and bool(self.name.text().strip()))


class ReviewDialog(Dialog):
    """Import lines without a certain match: `unsure` holds (line, songs found)."""

    def __init__(self, parent, unsure):
        super().__init__(parent, "Check these songs", "Create playlist", 560)
        self.text(f"{plural(len(unsure), 'line')} had no exact match. Pick the right song or skip it.")
        column, self.unsure, self.choices = self.scroll(), unsure, []
        for line, found in unsure:
            column.addWidget(label(line, "strong", True))
            choice = Choice(line)
            choice.addItem("Skip" if found else "Nothing found, skip")
            for song in found:
                choice.addItem(f"{song['name']}, {artists(song)} ({song['album']})")
            choice.setCurrentIndex(1 if found else 0)
            choice.setEnabled(bool(found))
            column.addWidget(choice)
            column.addSpacing(10)
            self.choices.append(choice)
        column.addStretch(1)

    def picked(self):
        return [found[choice.currentIndex() - 1] if choice.currentIndex() else None
                for (_, found), choice in zip(self.unsure, self.choices)]


class LibraryDialog(Dialog):
    def __init__(self, parent, key, name):
        super().__init__(parent, "Save as playlist", "Create playlist")
        self.name = self.field("Name", name)
        self.name.textChanged.connect(lambda text: self.yes.setEnabled(bool(text.strip())))
        self.newest, self.count = QCheckBox("Only the newest songs"), QSpinBox()
        self.count.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.count.setRange(1, 10_000)
        self.count.setValue(100)
        self.count.setEnabled(False)
        self.newest.toggled.connect(self.count.setEnabled)
        if key == LIKED:
            row = box(False)
            row.addWidget(self.newest)
            row.addStretch(1)
            row.addWidget(self.count)
            self.body.addLayout(row)
        elif key == RECENT:
            self.text("Spotify only shares your last 50 plays. Songs you played more than once are added once.", "muted")

    def limit(self):
        return self.count.value() if self.newest.isChecked() else None
