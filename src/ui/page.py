"""The middle of the window: the open playlist, its songs and what can be done with them."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QStackedWidget, QWidget

from core.songs import LIBRARY_NAMES, TOP, addable, format_total, plural
from ui.lists import LIBRARY_GLYPHS, SongView
from ui.widgets import CLOSE, NOTE, Elided, IconButton, Picture, SearchField, box, button, label, line

ARROW = "  \u25be"


class Page(QWidget):
    sorted = Signal(object, bool)

    def __init__(self, art):
        super().__init__()
        self.setMinimumWidth(420)
        self.cover = Picture(art, 96)
        self.kind, self.name, self.meta = label("", "small"), Elided(23, True), Elided(13, color="muted")
        self.name.setFixedHeight(32)
        names = box(spacing=2)
        names.addStretch(1)
        for widget in (self.kind, self.name, self.meta):
            names.addWidget(widget)
        head = box(False, (24, 24, 24, 18), 20)
        head.addWidget(self.cover)
        head.addLayout(names, 1)

        self.play, self.edit = button("Play", kind="main"), button("Edit details")
        self.sort, self.duplicates = button("Sort" + ARROW), button("Duplicates")
        self.save_as, self.span, self.more = button("Save as playlist"), button(""), button("More" + ARROW)
        self.filter = SearchField("Filter songs")
        self.filter.setMinimumWidth(90)
        self.filter.setMaximumWidth(220)
        tools = box(False, (24, 0, 24, 16), 8)
        for widget in (self.play, self.edit, self.save_as, self.span, self.sort, self.duplicates, self.more):
            tools.addWidget(widget)
        tools.addStretch(1)
        tools.addWidget(self.filter, 2)

        self.sort_text = label()
        self.save_order, self.cancel_sort = button("Save this order", kind="main"), button("Cancel")
        self.sort_strip = self._strip(self.sort_text, self.save_order, self.cancel_sort)

        self.table = SongView(["number", "title", "album", "added", "length"], art, "Songs", ordered=True)
        self.table.header().setSectionsClickable(True)
        self.table.header().sectionClicked.connect(self._header_clicked)
        self.note = label("", "muted", wrap=True)
        self.note.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.note.setContentsMargins(24, 12, 24, 0)
        self.open_button = button("Open in Spotify")
        empty = QWidget()
        empty.setAcceptDrops(True)
        empty.dragEnterEvent, empty.dropEvent = self.table.dragEnterEvent, self.table.dropEvent
        column = box(parent=empty, spacing=12)
        column.addWidget(line())
        column.addWidget(self.note)
        row = box(False, (24, 0, 24, 0))
        row.addWidget(self.open_button)
        row.addStretch(1)
        column.addLayout(row)
        column.addStretch(1)
        self.body = QStackedWidget()
        self.body.addWidget(self.table)
        self.body.addWidget(empty)

        self.picked = label()
        self.add_to, self.move_to = button("Add to" + ARROW), button("Move to" + ARROW)
        self.remove = button("Remove")
        self.unselect = IconButton(CLOSE, "Clear the selection", self.table.clearSelection, 28, 10)
        self.picked_strip = self._strip(self.picked, self.add_to, self.move_to, self.remove, self.unselect)
        self.table.changed.connect(self.show_picked)
        self.owned = self.editable = False

        column = box(parent=self)
        column.addLayout(head)
        column.addLayout(tools)
        column.addWidget(self.sort_strip)
        column.addWidget(self.body, 1)
        column.addWidget(self.picked_strip)

    def _strip(self, text, *widgets):
        strip = QWidget()
        strip.setProperty("kind", "bar")
        strip.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        strip.setFixedHeight(42)
        row = box(False, (24, 0, 16, 0), 8, strip)
        row.addWidget(text)
        row.addStretch(1)
        for widget in widgets:
            row.addWidget(widget)
        strip.hide()
        return strip

    def _header_clicked(self, section):
        name = {"title": "Title", "album": "Album", "added": "Date added", "length": "Length"}.get(
            self.table.songs.columns[section])
        songs = self.table.songs
        if not name or songs.sort == name and songs.descending:
            self.sorted.emit(None, False)
        else:
            self.sorted.emit(name, songs.sort == name)

    def show_list(self, key, playlist, owned, editable, span=""):
        """Show what is open. Everything that depends on the songs is in `show_count`."""
        self.key, self.playlist, self.owned, self.editable, self.span_text = key, playlist, owned, editable, span
        if playlist:
            kind = "Collaborative" if playlist["collaborative"] else "Public" if playlist["public"] else "Private"
            self.kind.setText(f"{kind} playlist" + ("" if owned else f" by {playlist['owner_name']}"))
            self.name.set(playlist["name"])
            self.cover.show_images(playlist["images"])
        else:
            self.kind.setText("Your library" if key else "")
            self.name.set(LIBRARY_NAMES.get(key, ""))
            self.cover.show_images([], LIBRARY_GLYPHS.get(key, NOTE))
        self.span.setText(span + ARROW)
        self.span.setVisible(key == TOP)
        for widget in (self.play, self.more):
            widget.setVisible(bool(key))
        self.filter.setVisible(bool(key) and (editable or not playlist))
        self.table.takes_songs = editable
        self.table.setAcceptDrops(editable)
        self.fit()
        self.show_count()

    def show_count(self):
        songs = self.table.songs.songs
        parts = []
        if songs:
            parts.append(plural(len(songs), "song"))
            if self.table.songs.complete():
                parts.append(format_total(sum(song["duration_ms"] for song in songs)))
        elif self.editable:
            parts.append("No songs yet")
        self.meta.set(", ".join(parts))

    def fit(self):
        wide = self.width() >= 640
        self.sort.setVisible(self.filter.isVisibleTo(self) and (self.key != TOP or self.width() >= 480))
        self.edit.setVisible(self.owned and wide)
        self.duplicates.setVisible(self.editable and wide)
        self.save_as.setVisible(bool(self.key) and not self.playlist and self.width() >= 720)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def show_picked(self):
        rows = self.table.chosen()
        songs = [self.table.songs.songs[row] for row in rows]
        self.picked_strip.setVisible(bool(songs))
        self.picked.setText(f"{plural(len(songs), 'song')} selected, "
                            f"{format_total(sum(song['duration_ms'] for song in songs))}")
        usable = any(addable(song["uri"]) for song in songs)
        self.add_to.setEnabled(usable)
        self.move_to.setVisible(self.editable)
        self.remove.setVisible(self.editable or self.key == "liked")
        self.remove.setText("Remove" if self.editable else "Unlike")
        self.move_to.setEnabled(usable)

    def say(self, text="", link=False):
        """Show a message in place of the songs, or the songs again."""
        self.note.setText(text)
        self.open_button.setVisible(link)
        self.body.setCurrentIndex(1 if text else 0)

    key = playlist = None
    span_text = ""
