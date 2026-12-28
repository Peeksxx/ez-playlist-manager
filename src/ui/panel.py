"""The panel on the right: finding songs to add, the queue, and details about what is selected."""

from collections import Counter

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QGridLayout, QScrollArea, QStackedWidget, QTabBar, QWidget

from core.songs import (LIBRARY_NAMES, LIKED, RECENT, TOP, addable, artists, duplicate_groups, format_length,
                        format_total, link, plural, song_from_item, uris)
from core.spotify import SEARCH_PAGE
from ui.lists import LIBRARY_GLYPHS, SongView, format_date
from ui.widgets import NOTE, Menu, Picture, SearchField, box, button, label, line, open_link

SEARCH = "search"
SEARCH_LIMIT = 1000
RANGES = {"short_term": "the last 4 weeks", "medium_term": "the last 6 months", "long_term": "the last year"}
HINT = "Search all of Spotify, then add songs or drag them into the open playlist or onto one on the left."


class AddPane(QWidget):
    """Songs from a Spotify search, a library list or another playlist."""
    added = Signal(list)

    def __init__(self, library, jobs, art):
        super().__init__()
        self.library, self.jobs = library, jobs
        self.source, self.turn, self.more_at = SEARCH, 0, None
        self.field = SearchField("Search Spotify")
        self.pick = button("", self._sources, "text")
        self.view = SongView(["title", "add"], art, "Songs to add", 52, 36)
        self.view.added.connect(self._add)
        self.view.verticalScrollBar().valueChanged.connect(lambda _: self._more())
        self.note = label(HINT, "muted", wrap=True)
        self.note.setContentsMargins(16, 4, 16, 0)
        self.note.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.body = QStackedWidget()
        self.body.addWidget(self.note)
        self.body.addWidget(self.view)
        top = box(margins=(16, 12, 16, 4), spacing=6)
        top.addWidget(self.field)
        row = box(False)
        row.addSpacing(-10)
        row.addWidget(self.pick)
        row.addStretch(1)
        top.addLayout(row)
        column = box(parent=self)
        column.addLayout(top)
        column.addWidget(self.body, 1)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self._search)
        self.field.textChanged.connect(self._typed)
        self.field.returnPressed.connect(lambda: self.source == SEARCH and self._search())
        self._name()

    def _name(self):
        if self.source == SEARCH:
            text = "From Spotify search"
        elif isinstance(self.source, tuple):
            text = f"From top songs, {RANGES[self.source[1]]}"
        else:
            playlist = self.library.get(self.source)
            text = f"From {playlist['name'] if playlist else LIBRARY_NAMES.get(self.source, 'a playlist')}"
        count = len(self.view.songs.songs)
        if self.source != SEARCH and count:
            text += f", {plural(count, 'song')}"
        text = self.pick.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, 250)
        self.pick.setText(text.replace("&", "&&") + "  \u25be")
        self.field.setPlaceholderText("Search Spotify" if self.source == SEARCH else "Filter these songs")

    def _sources(self):
        menu = Menu(self)
        menu.add("Spotify search", lambda: self.open(SEARCH), self.source == SEARCH)
        menu.addSeparator()
        menu.add("Liked Songs", lambda: self.open(LIKED), self.source == LIKED)
        for span, text in RANGES.items():
            menu.add(f"Top songs, {text}", lambda span=span: self.open((TOP, span)), self.source == (TOP, span))
        menu.add("Recently played", lambda: self.open(RECENT), self.source == RECENT)
        menu.addSeparator()
        for playlist in self.library.playlists:
            menu.add(playlist["name"], lambda pid=playlist["id"]: self.open(pid), self.source == playlist["id"])
        menu.show_at(self.pick)

    def _say(self, text):
        self.note.setText(text)
        self.body.setCurrentWidget(self.note if text else self.view)

    def _show(self, songs):
        self.view.refresh(lambda: self.view.songs.show_songs(songs))
        self._name()

    def open(self, source):
        self.source, self.more_at = source, None
        self.library.store.set(source=source)
        self.turn += 1
        self.view.songs.key = None if source == SEARCH else source
        self.field.blockSignals(True)
        self.field.clear()
        self.field.blockSignals(False)
        self.view.songs.arrange(query="")
        if source == SEARCH:
            self._show([])
            self._say(HINT)
            return
        known = self.library.cached(source) if isinstance(source, str) else None
        self._show(known[1] if known else [])
        self._say("" if known else "Loading the songs...")
        self.load()

    def load(self):
        """Read the songs of the chosen list again."""
        turn, source = self.turn, self.source
        if source == SEARCH:
            return
        key, span = source if isinstance(source, tuple) else (source, "short_term")

        def done(songs):
            if turn == self.turn:
                self._show(songs)
                self._say("" if self.view.songs.rows else "No song matches." if songs else "There are no songs here.")

        def failed(error):
            if turn == self.turn:
                self._say("" if self.view.songs.songs else str(error))
                if getattr(error, "reason", "") != "VIEW_ONLY":
                    self.jobs.failed(error)

        self.jobs.read(lambda: self.library.source(key, span), done, failed)

    def _typed(self, text):
        if self.source == SEARCH:
            self.timer.start()
            return
        self.view.songs.arrange(query=text)
        self._say("" if self.view.songs.rows else "No song matches.")

    def _search(self):
        self.timer.stop()
        self.turn += 1
        self.view.songs.show_songs([])
        self.view.scrollToTop()
        self.more_at = 0 if self.field.text().strip() else None
        self._say("Searching..." if self.more_at == 0 else HINT)
        self._more()

    def _more(self):
        """Search results come ten at a time, so the next ones are fetched before the end of the list is reached."""
        bar = self.view.verticalScrollBar()
        if self.source != SEARCH or self.more_at is None:
            return
        if self.more_at and (not self.view.isVisible() or bar.maximum() - bar.value() > 600):
            return
        turn, offset, query = self.turn, self.more_at, self.field.text().strip()
        self.more_at = None

        def done(found):
            if turn != self.turn:
                return
            songs = [song_from_item(item) for item in found.get("items") or [] if item]
            place = bar.value()
            self.view.refresh(lambda: self.view.songs.show_songs(self.view.songs.songs + songs))
            bar.setValue(place)
            self._say("" if self.view.songs.songs else "No songs found.")
            if songs and offset + SEARCH_PAGE < min(found.get("total") or 0, SEARCH_LIMIT):
                self.more_at = offset + SEARCH_PAGE
                QTimer.singleShot(0, self._more)

        def failed(error):
            if turn == self.turn:
                self.more_at = offset if self.view.songs.songs else None
                self._say("" if self.view.songs.songs else f"{error} Press Enter to search again.")

        self.jobs.read(lambda: self.library.spotify.search(query, offset), done, failed)

    def _add(self, position):
        songs = self.view.songs.songs
        self.added.emit([songs[row] for row in ([position] if position >= 0 else self.view.chosen())
                         if addable(songs[row]["uri"])])


class QueuePane(QWidget):
    def __init__(self, spotify, jobs, art):
        super().__init__()
        self.spotify, self.jobs = spotify, jobs
        self.note = label("", "muted", wrap=True)
        self.note.setContentsMargins(16, 14, 16, 0)
        self.note.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.view = SongView(["title", "length"], art, "Queue", 52, 36)
        self.body = QStackedWidget()
        self.body.addWidget(self.note)
        self.body.addWidget(self.view)
        box(parent=self).addWidget(self.body)

    def load(self):
        def done(found):
            now = found.get("currently_playing")
            songs = [song_from_item(item) for item in ([now] if now else []) + (found.get("queue") or []) if item]
            self.view.refresh(lambda: self.view.songs.show_songs(songs))
            self.note.setText("Nothing is queued. Right-click a song and choose Add to queue.")
            self.body.setCurrentWidget(self.view if songs else self.note)

        def failed(error):
            self.note.setText(str(error))
            self.body.setCurrentWidget(self.note)

        self.jobs.read(self.spotify.queue, done, failed)


class DetailsPane(QScrollArea):
    opened = Signal(str)

    def __init__(self, library, jobs, art):
        super().__init__()
        self.library, self.jobs = library, jobs
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.picture = Picture(art, 64)
        self.title, self.subtitle, self.caption = label("", "strong", True), label("", "", True), label("", "muted", True)
        for text in (self.title, self.subtitle, self.caption):
            text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        names = box(spacing=2)
        for text in (self.title, self.subtitle, self.caption):
            names.addWidget(text)
        names.addStretch(1)
        head = box(False, spacing=14)
        head.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignTop)
        head.addLayout(names, 1)
        self.address, self.links = "", ""
        self.open_button = button("Open in Spotify", lambda: open_link(self.address))
        self.copy_button = button("Copy link", self._copy)
        actions = box(False, spacing=8)
        actions.addWidget(self.open_button)
        actions.addWidget(self.copy_button)
        actions.addStretch(1)
        self.facts, self.places = QWidget(), QWidget()
        inner = QWidget()
        column = box(parent=inner, margins=(16, 16, 16, 16), spacing=16)
        column.addLayout(head)
        column.addLayout(actions)
        column.addWidget(self.facts)
        column.addWidget(self.places)
        column.addStretch(1)
        self.column = column
        self.setWidget(inner)

    def _copy(self):
        QGuiApplication.clipboard().setText(self.links)

    def _replace(self, name, fresh):
        old = getattr(self, name)
        self.column.replaceWidget(old, fresh)
        old.hide()
        old.deleteLater()
        setattr(self, name, fresh)

    def _present(self, title, subtitle="", caption="", facts=(), images=None, glyph=NOTE, address="", links="",
                 places=None, places_title=""):
        for widget, text in ((self.title, title), (self.subtitle, subtitle), (self.caption, caption)):
            widget.setText(text)
            widget.setVisible(bool(text))
        self.picture.setVisible(images is not None)
        self.picture.show_images(images or [], glyph)
        self.address, self.links = address, links or address
        self.open_button.setVisible(bool(address))
        self.copy_button.setVisible(bool(self.links))
        self.copy_button.setText("Copy links" if "\n" in self.links else "Copy link")
        table = QWidget()
        grid = QGridLayout(table)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(7)
        grid.setColumnStretch(1, 1)
        for row, (name, value) in enumerate(facts):
            value = label(value, "", True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(label(name, "muted"), row, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(value, row, 1)
        self._replace("facts", table)
        found = QWidget()
        column = box(parent=found, spacing=3)
        if places is not None:
            column.addWidget(label(places_title, "small"))
            for playlist in places[:12]:
                name = button(playlist["name"].replace("&", "&&"), lambda pid=playlist["id"]: self.opened.emit(pid),
                              "link")
                name.setMinimumWidth(1)
                column.addWidget(name)
            if not places:
                column.addWidget(label("None", "muted"))
            elif len(places) > 12:
                column.addWidget(label(f"and {len(places) - 12} more", "muted"))
        self._replace("places", found)

    def show_nothing(self):
        self._present("", caption="Open a playlist to see its details.")

    def show_list(self, key, songs):
        """Details of the whole list: what it is and what is in it."""
        playlist = self.library.get(key)
        if not playlist:
            address = "https://open.spotify.com/collection/tracks" if key == LIKED else ""
            self._present(LIBRARY_NAMES.get(key, ""), facts=self._summary(songs), images=[],
                          glyph=LIBRARY_GLYPHS.get(key, NOTE), address=address)
            return
        facts = [("Owner", "You" if self.library.owns(playlist) else playlist["owner_name"])]
        facts += [("Songs", f"{playlist['total']:,}")] if playlist["total"] else []
        facts += self._summary(songs)
        if self.library.can_edit(playlist):
            extra = sum(len(rows) - 1 for rows, _ in duplicate_groups(songs))
            facts.append(("Duplicates", str(extra) if extra else "None"))
        self._present(playlist["name"], playlist["description"], "", facts, playlist["images"],
                      address=link(f"spotify:playlist:{key}"))

    def _summary(self, songs):
        if not songs:
            return []
        facts = [("Length", format_total(sum(song["duration_ms"] for song in songs)))]
        dates = sorted(song["added_at"] for song in songs if format_date(song["added_at"]))
        if dates:
            first, last = format_date(dates[0]), format_date(dates[-1])
            facts.append(("Added", first if first == last else f"{first} to {last}"))
        names = Counter(song["artists"][0] for song in songs if song["artists"]).most_common(3)
        if names and names[0][1] > 1:
            facts.append(("Top artists", ", ".join(f"{name} ({count})" for name, count in names)))
        return facts

    def show_songs(self, key, songs):
        if len(songs) > 1:
            count = len({song["artists"][0] for song in songs if song["artists"]})
            self._present(f"{plural(len(songs), 'song')} selected", plural(count, "artist"), facts=self._summary(songs),
                          links="\n".join(filter(None, map(link, uris(songs)))))
            return
        song = songs[0]
        facts = [("Length", format_length(song["duration_ms"]))]
        for name, value in (("Released", song["release_date"]),
                            ("Track", str(song["track_number"] or "")), ("Explicit", "Yes" if song["explicit"] else ""),
                            ("ISRC", song["isrc"]), ("Played" if key == RECENT else "Added", format_date(song["added_at"]))):
            if value:
                facts.append((name, value))
        playlist = self.library.get(key) if isinstance(key, str) else None
        if playlist and playlist["collaborative"] and song["added_by"]:
            facts.append(("Added by", "You" if song["added_by"] == self.library.me.get("id") else song["added_by"]))
        places = [place for place in self.library.places(song["uri"]) if place["id"] != key]
        self._present(song["name"], artists(song), song["album"], facts, song["images"], address=link(song["uri"]),
                      places=sorted(places, key=lambda place: place["name"].casefold()),
                      places_title="Also in" if playlist else "In your playlists")


class Panel(QWidget):
    NAMES = ["Add songs", "Queue", "Details"]

    def __init__(self, library, jobs, art):
        super().__init__()
        self.setMinimumWidth(280)
        self.add = AddPane(library, jobs, art)
        self.queue = QueuePane(library.spotify, jobs, art)
        self.details = DetailsPane(library, jobs, art)
        self.tabs = QTabBar()
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(False)
        self.tabs.setAccessibleName("Right panel")
        self.body = QStackedWidget()
        for name, pane in zip(self.NAMES, (self.add, self.queue, self.details)):
            self.tabs.addTab(name)
            self.body.addWidget(pane)
        self.tabs.currentChanged.connect(self._turned)
        row = box(False, (16, 0, 16, 0))
        row.addWidget(self.tabs)
        row.addStretch(1)
        strip = QWidget()
        strip.setFixedHeight(40)
        strip.setLayout(row)
        column = box(parent=self)
        column.addWidget(strip)
        column.addWidget(line())
        column.addWidget(self.body, 1)

    def _turned(self, index):
        self.body.setCurrentIndex(index)
        if index == 1:
            self.queue.load()
        elif index == 0:
            self.add._more()

    def turn(self, name):
        self.tabs.setCurrentIndex(self.NAMES.index(name))

    def showing(self, name):
        return self.isVisible() and self.tabs.currentIndex() == self.NAMES.index(name)
