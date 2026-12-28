"""The main window: it shows what the library knows and turns clicks into changes."""

import base64
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, QObject, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QSplitter, QStackedWidget, QWidget

from core.songs import (LIBRARY_NAMES, LIKED, RECENT, SORTS, TOP, addable, artists, chunks, duplicate_groups, label as
                        song_label, link, plural, quoted, safe_filename, song_from_item, uris, write_csv)
from core.spotify import SpotifyError
from ui import dialogs
from ui.connect import ConnectPage
from ui.connect_ai import ConnectAiDialog
from ui.cover import CoverDialog
from ui.lists import SidebarView
from ui.page import Page
from ui.panel import RANGES, SEARCH, Panel
from ui.player import Player
from ui.theme import theme
from ui.widgets import Art, Callout, Elided, Jobs, LogoView, Menu, SearchField, box, button, label, line, open_link

APP_NAME = "EZ-Playlist-Manager"
OFFLINE = "You're offline. Your saved playlists are still here, and changes are off until the connection is back."
LOADING = "Wait a moment until all songs have loaded."
UNDOING = "Wait a moment until the last change is undone."
EMPTY = "This playlist is empty. Find songs on the right and add them."
REFRESH_EVERY = 5 * 60 * 1000


class Events(QObject):
    """Carries what happens on other threads over to the window's thread."""
    library = Signal(str, object)
    page = Signal(object, int, int, list)


class Window(QMainWindow):
    def __init__(self, library, auth, ai, build):
        super().__init__()
        self.library, self.auth, self.ai, self.store = library, auth, ai, library.store
        self.spotify = library.spotify
        self.jobs = Jobs(self.failed)
        self.art = Art(self.spotify, self.store)
        self.events = Events()
        self.events.library.connect(self._library_event)
        self.events.page.connect(self._page_arrived)
        library.notify = lambda event, value=None: self.events.library.emit(event, value)
        self.spotify.on_wait = lambda seconds: self.events.library.emit("wait", seconds)
        self.key, self.turn, self.offline, self.indexing, self.leaving = None, 0, "", False, False
        self.undoing = False
        self.stale, self.pending = set(), {}  # Lists to show again, and songs that are shown but not saved yet.
        self.last_undo, self.refreshed = None, 0.0
        self._build(build)
        self._wire()
        self._restore()

    # Building the window

    def _build(self, build):
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(980, 620)
        self.connect_page = ConnectPage(self.auth, self.jobs)
        self.page, self.panel = Page(self.art), Panel(self.library, self.jobs, self.art)
        self.player = Player(self.spotify, self.jobs, self.art)
        self.callout = Callout()

        self.context = Elided(13, color="muted")
        self.new_button, self.import_button = button("New playlist", self.new_playlist, "text"), button("Import",
                                                                                                          self.import_songs,
                                                                                                          "text")
        self.undo_button = button("Undo", self.undo, "text")
        self.ai_button = button("Connect AI", self.connect_ai, "text")
        self.account_button = button("Account", self.account_menu, "text")
        self.header = QWidget()
        self.header.setFixedHeight(38)
        row = box(False, (16, 0, 10, 0), 2, self.header)
        row.addWidget(LogoView(build / "logo.svg", 22))
        row.addSpacing(16)
        row.addWidget(self.context, 1)
        for widget in (self.new_button, self.import_button, self.undo_button):
            row.addWidget(widget)
        row.addSpacing(8)
        self.divider = line(vertical=True)
        self.divider.setFixedHeight(16)
        row.addWidget(self.divider)
        row.addSpacing(8)
        row.addWidget(self.ai_button)
        row.addWidget(self.account_button)

        self.tools = [self.new_button, self.import_button, self.undo_button, self.divider, self.ai_button,
                      self.account_button]

        self.filter = SearchField("Filter playlists")
        self.sidebar = SidebarView(self.art, self.library.can_edit)
        side = QWidget()
        side.setMinimumWidth(190)
        column = box(parent=side)
        top = box(margins=(16, 12, 16, 0))
        top.addWidget(self.filter)
        column.addLayout(top)
        column.addWidget(self.sidebar, 1)
        self.splitter = QSplitter()
        self.splitter.setHandleWidth(1)
        self.splitter.setChildrenCollapsible(False)
        for number, (widget, size) in enumerate(((side, 248), (self.page, 856), (self.panel, 336))):
            self.splitter.addWidget(widget)
            self.splitter.setStretchFactor(number, number == 1)
        self.splitter.setSizes([248, 856, 336])

        self.status, self.status_undo = Elided(12, color="muted"), button("Undo", self.undo_status, "link")
        self.status_undo.setStyleSheet("font-size: 12px")
        self.status_undo.hide()
        self.dot, self.ai_status = label("\u25cf", "good"), label("", "small")
        self.dot.setStyleSheet("font-size: 9px")
        footer = QWidget()
        footer.setFixedHeight(24)
        row = box(False, (16, 0, 16, 0), 8, footer)
        row.addWidget(self.status)
        row.addWidget(self.status_undo)
        row.addStretch(1)
        row.addWidget(self.dot)
        row.addWidget(self.ai_status)

        self.main = QWidget()
        column = box(parent=self.main)
        column.addWidget(self.splitter, 1)
        column.addWidget(line())
        column.addWidget(self.player)
        column.addWidget(line())
        column.addWidget(footer)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.connect_page)
        self.stack.addWidget(self.main)
        whole = QWidget()
        column = box(parent=whole)
        for widget in (self.header, line(), self.callout, self.stack):
            column.addWidget(widget)
        column.setStretch(3, 1)
        self.setCentralWidget(whole)

    def _wire(self):
        page, table, player = self.page, self.page.table, self.player
        self.connect_page.connect_requested.connect(self.login)
        self.connect_page.cancel_requested.connect(self.auth.cancelled.set)
        self.filter.textChanged.connect(lambda text: (self.sidebar.refresh(query=text), self.sidebar.chosen() or
                                                      self.sidebar.choose([self.key])))
        self.sidebar.opened.connect(self.open)
        self.sidebar.dropped.connect(self.dropped_on_playlist)
        self.sidebar.customContextMenuRequested.connect(self.sidebar_menu)
        self.sidebar.doubleClicked.connect(lambda _: self.play_all())
        page.play.clicked.connect(lambda _=False: self.play_all())
        page.edit.clicked.connect(lambda _=False: self.edit_details())
        page.sort.clicked.connect(lambda _=False: self.sort_menu())
        page.duplicates.clicked.connect(lambda _=False: self.find_duplicates())
        page.save_as.clicked.connect(lambda _=False: self.save_library())
        page.span.clicked.connect(lambda _=False: self.span_menu())
        page.more.clicked.connect(lambda _=False: self.more_menu())
        page.open_button.clicked.connect(lambda _=False: self.open_in_spotify())
        page.filter.textChanged.connect(self.filter_songs)
        page.sorted.connect(self.preview_sort)
        page.save_order.clicked.connect(lambda _=False: self.save_order())
        page.cancel_sort.clicked.connect(lambda _=False: self.preview_sort(None))
        page.add_to.clicked.connect(lambda _=False: self.targets_menu(page.add_to, table, table.chosen()))
        page.move_to.clicked.connect(lambda _=False: self.targets_menu(page.move_to, table, table.chosen(), True))
        page.remove.clicked.connect(lambda _=False: self.remove_selected())
        table.dropped.connect(self.dropped_on_songs)
        table.played.connect(lambda row: self.play_from(table, row))
        table.customContextMenuRequested.connect(lambda place: self.song_menu(table, place))
        for view in (self.panel.add.view, self.panel.queue.view):
            view.customContextMenuRequested.connect(lambda place, view=view: self.song_menu(view, place))
        self.panel.add.view.played.connect(lambda row: self.play_from(self.panel.add.view, row))
        self.panel.add.added.connect(self.add_to_open)
        self.panel.details.opened.connect(self.show_playlist)
        self.panel.tabs.currentChanged.connect(lambda _: self.show_details())
        self.details_timer = QTimer(self)
        self.details_timer.setSingleShot(True)
        self.details_timer.setInterval(40)
        self.details_timer.timeout.connect(self._show_details)
        self.details_view = table
        for view in (table, self.panel.add.view):
            view.changed.connect(lambda view=view: self.show_details(view))
        player.like.connect(lambda song, liked: self.like([song], liked))
        player.add.connect(lambda song, near: self.target_menu(near, [song], above=True))
        player.queue.connect(self.toggle_queue)
        player.song_changed.connect(self._playing)
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(REFRESH_EVERY)
        self.refresh_timer.timeout.connect(self.refresh)
        self.retry_timer = QTimer(self)
        self.retry_timer.timeout.connect(self.refresh)
        self.ai.changed = lambda: self.events.library.emit("connections", None)
        self.show_ai()
        for keys, run, widget in (
                ("Ctrl+N", self.new_playlist, self), ("F2", self.edit_details, self), ("Ctrl+Z", self.undo, self),
                ("Ctrl+F", self.page.filter.setFocus, self), ("Ctrl+Shift+F", self.focus_search, self),
                ("Ctrl+I", lambda: self.panel.turn("Add songs" if self.panel.showing("Details") else "Details"), self),
                ("Ctrl+Shift+M", self.connect_ai, self), ("F5", self.refresh, self),
                ("Delete", self.remove_selected, table), ("Alt+Up", lambda: self.nudge(-1), table),
                ("Alt+Down", lambda: self.nudge(1), table), ("Delete", self.delete_chosen, self.sidebar)):
            shortcut = QShortcut(QKeySequence(keys), widget)
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut if widget is self
                                else Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(lambda run=run: self.stack.currentWidget() is self.main and run())

    def _restore(self):
        place = self.store.get("window")
        if not (place and self.restoreGeometry(QByteArray(base64.b64decode(place)))):
            self.resize(1440, 900)
        if self.store.get("columns"):
            self.splitter.setSizes(self.store.get("columns"))

    def showEvent(self, event):
        super().showEvent(event)
        theme.frame(self)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == event.Type.ActivationChange and self.isActiveWindow():
            if self.stack.currentWidget() is self.connect_page:
                self.connect_page.paste()
            else:
                self.player.soon(300)
                if not self.jobs.writing and time.monotonic() - self.refreshed > 60:
                    self.refresh()

    def bring_to_front(self):
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def busy(self):
        """True while this window or an AI app changes something."""
        free = self.library.lock.acquire(blocking=False)
        if free:
            self.library.lock.release()
        return bool(self.jobs.writing) or not free

    def closeEvent(self, event):
        """Closing waits for changes that are still being saved. The rest of a longer one is finished next time."""
        self.store.set(window=base64.b64encode(bytes(self.saveGeometry())).decode())
        if self.stack.currentWidget() is self.main:
            self.store.set(columns=self.splitter.sizes())
        if self.busy() and not self.leaving:
            event.ignore()
            self.leaving = True
            self.callout.say("Saving your last changes before closing.", "callout", "Close anyway", QApplication.quit,
                             False)
            self._leave()
            return
        self.auth.cancelled.set()
        self.ai.stop()
        event.accept()
        QApplication.quit()

    def _leave(self):
        if self.leaving:
            QTimer.singleShot(300, self, self._leave) if self.busy() else self.close()

    # Messages

    def say(self, text, entry=None):
        self.status.set(text)
        self.status.updateGeometry()
        self.last_undo = entry
        self.status_undo.setVisible(bool(entry))

    def mention(self, text, seconds):
        """Show a message that goes away by itself."""
        self.say(text)
        QTimer.singleShot(round(seconds * 1000), self, lambda: self.status.text() == text and self.say(""))

    def undo_status(self):
        if self.last_undo:
            self.undo(self.last_undo.id)

    def failed(self, error):
        reason = getattr(error, "reason", "")
        signed_out = reason == "AUTH" and self.stack.currentWidget() is self.connect_page
        if reason in ("LEFT", "CANCELLED") or signed_out:
            return
        self.say("")
        if reason == "AUTH":
            self.show_connect(str(error))
        elif reason == "OFFLINE":
            self.go_offline()
        elif reason in ("UNFINISHED", "RESTORING"):
            cause = getattr(error.__cause__, "reason", "")
            self.go_offline(str(error), 120 if cause in ("BUSY", "QUOTA_EXCEEDED") else 15)
        else:
            text = str(error) if isinstance(error, SpotifyError) else f"Something went wrong: {error}"
            self.callout.say(text)

    def go_offline(self, text=OFFLINE, seconds=15):
        """Stop changes until a refresh works again, which also finishes a change that is half made."""
        if not self.offline or text != OFFLINE:
            self.offline = text
            self.callout.say(text, "callout", "Try again", self.refresh, False)
            self.retry_timer.start(seconds * 1000)

    def show_ai(self):
        on, names = self.ai.running(), self.ai.clients()
        self.dot.setVisible(on)
        self.ai_status.setText(f"AI connected: {', '.join(names)}" if names else "AI control is on" if on else "")

    def _library_event(self, event, value):
        if event == "playlists":
            self.sidebar.refresh(playlists=self.library.playlists)
            if self.key and self.key not in LIBRARY_NAMES and not self.library.get(self.key):
                self.show_list(None)
            else:
                self.show_header()
        elif event == "songs":
            self.songs_changed(value)
        elif event == "liked":
            self.player.know_liked(*value)
            self.stale.add(LIKED)
            self.settle()
        elif event == "history":
            self.undo_button.setEnabled(bool(self.library.history))
        elif event == "progress":
            self.mention(f"Saving, {value[0]:,} of {value[1]:,} steps done.", 10)
        elif event == "notice":
            self.callout.say(value, "callout")
        elif event == "ai":
            self.say(*value)
        elif event == "connections":
            self.show_ai()
        elif event == "wait":
            self.mention(f"Spotify asked the app to wait {round(value)} seconds.", value)

    # Connecting

    def start(self):
        if self.auth.connected():
            self.show_main()
        else:
            self.show_connect()

    def show_connect(self, message=""):
        self.stack.setCurrentWidget(self.connect_page)
        for widget in self.tools:
            widget.hide()
        self.context.set("")
        self.setWindowTitle(APP_NAME)
        self.player.stop()
        self.refresh_timer.stop()
        self.retry_timer.stop()
        self.connect_page.set_waiting(False)
        self.connect_page.client_id.setText(self.store.get("client_id") or "")
        self.connect_page.paste()
        self.callout.say(message) if message else self.callout.hide()

    def login(self, client_id):
        self.callout.hide()
        self.connect_page.set_waiting(True)

        def failed(error):
            self.connect_page.set_waiting(False)
            if error.reason != "CANCELLED":
                self.callout.say(str(error))

        self.jobs.read(lambda: self.auth.login(client_id), lambda _: (self.show_main(), self.bring_to_front()), failed)

    def show_main(self):
        self.stack.setCurrentWidget(self.main)
        for widget in self.tools:
            widget.show()
        self.undo_button.setEnabled(bool(self.library.history))
        self.callout.hide()
        self.offline = ""
        self.sidebar.refresh(playlists=self.library.playlists)
        source = self.store.get("source") or SEARCH
        self.panel.add.open(tuple(source) if isinstance(source, list) else source)
        last = self.store.get("open")
        if last and (last in LIBRARY_NAMES or self.library.get(last)):
            self.show_playlist(last)
        else:
            self.show_list(None)
        self.refresh()
        self.refresh_timer.start()
        self.player.start()
        if self.store.get("ai"):
            self.set_ai(True)

    def sign_out(self, forget=False):
        """Forget the login and all saved lists. The library is locked while the window or an AI app changes something."""
        if self.jobs.writing or not self.library.lock.acquire(blocking=False):
            self.callout.say("Wait until the last change is saved, then sign out.", "callout")
            return
        try:
            self.auth.sign_out()
            self.ai.stop()
            self.store.clear()
            self.store.set(open=None, source=None, **({"client_id": ""} if forget else {}))
            self.library.reset()
        finally:
            self.library.lock.release()
        self.key = None
        self.turn += 1
        self.say("")
        self.show_connect()

    def account_menu(self):
        menu = Menu(self)
        menu.add(self.library.me.get("name") or "Signed in", enabled=False)
        menu.addSeparator()
        menu.add("Refresh", self.refresh)
        menu.add("Open Spotify", lambda: open_link("spotify:"))
        menu.addSeparator()
        menu.add("Use another Client ID", lambda: self.sign_out(True))
        menu.add("Sign out", self.sign_out)
        menu.show_at(self.account_button)

    # The library

    def refresh(self):
        """Ask Spotify for the playlists again and finish a change that was cut off earlier."""
        self.refreshed = time.monotonic()

        def work():
            self.library.recover(wait=False)
            self.library.refresh()

        def outdated(key):
            playlist = self.library.get(key)
            return bool(playlist) and (self.library.cached(key) or ("",))[0] != playlist["snapshot"]

        def done(_):
            if self.offline:
                if self.callout.text.text() == self.offline:
                    self.callout.hide()
                self.offline = ""
                self.retry_timer.stop()
                self.player.soon(200)
            if self.key is None and self.library.playlists:
                self.show_playlist(self.library.playlists[0]["id"])
            elif not self.library.get(self.key) or outdated(self.key):
                self.load()
            if outdated(self.panel.add.source):
                self.panel.add.load()
            self.index()

        self.jobs.read(work, done)

    def index(self):
        """Read playlists that changed, one at a time, so Details can tell where else a song is."""
        waiting = [] if self.indexing or self.offline else self.library.unindexed()
        if not waiting:
            return
        self.indexing = True

        def finish(_):
            self.indexing = False
            self.show_details()

        def work():
            for pid in waiting:
                try:
                    if self.library.get(pid):
                        self.library.songs(pid, check=False)
                except SpotifyError as error:
                    if error.reason not in ("SERVER", "FORBIDDEN", "MISSING", "REFUSED"):
                        raise
            self.library.save_index()

        self.jobs.read(work, finish, finish)

    def open(self, key):
        if key != self.key:
            self.show_list(key)

    def show_playlist(self, key):
        self.filter.clear()
        self.sidebar.choose([key], scroll=True)
        self.show_list(key)

    def show_list(self, key):
        self.key = key
        self.turn += 1
        page, songs = self.page, self.page.table.songs
        page.filter.blockSignals(True)
        page.filter.clear()
        page.filter.blockSignals(False)
        page.sort_strip.hide()
        songs.key, songs.query, songs.sort = key, "", None
        page.table.header().setSortIndicatorShown(False)
        self.store.set(open=key)
        playlist = self.library.get(key)
        if key in self.pending:
            known = self.pending[key]
        elif playlist:
            known = (self.library.cached(key) or (None, None))[1]
        else:
            known = (self.store.load("liked") or {}).get("songs") if key == LIKED else None
        songs.show_songs(known or [])
        page.table.fit()
        page.table.scrollToTop()
        self.show_header()
        if key is None:
            page.say("Pick a playlist on the left." if self.library.playlists else
                     "Your playlists show up here. Press New playlist to make the first one.")
        else:
            page.say("" if known else "Loading the songs...")
            self.load()
        self.show_details(page.table)

    def show_header(self):
        playlist = self.library.get(self.key)
        name = playlist["name"] if playlist else LIBRARY_NAMES.get(self.key, "")
        self.page.show_list(self.key, playlist, bool(playlist and self.library.owns(playlist)),
                            bool(playlist and self.library.can_edit(playlist)), self._span_name())
        self.setWindowTitle(f"{name} - {APP_NAME}" if name else APP_NAME)
        self.show_context()

    def show_note(self):
        """Say why the list is empty when no song is shown."""
        songs = self.page.table.songs
        self.page.say("" if songs.rows else "No song matches." if songs.songs else
                      EMPTY if self.page.editable else "There are no songs here.")

    def show_context(self):
        songs, found = self.page.table.songs, self.panel.add.view
        found.songs.present = set(uris(filter(None, songs.songs))) if self.page.editable else set()
        found.viewport().update()
        if not self.key or not songs.songs:
            self.context.set("")
            return
        state = "saving" if self.jobs.writing else "loading" if not songs.complete() else "saved" if \
            self.page.editable else ""
        self.context.set(plural(len(songs.songs), "song") + (f", {state}" if state else ""))

    def load(self):
        """Bring the open list up to date with Spotify."""
        key, turn, span = self.key, self.turn, self.store.get("span", "short_term")
        if not key:
            return
        fresh = not self.page.table.songs.songs

        def arrived(total, offset, songs):
            if turn != self.turn:
                return False
            if fresh:
                self.events.page.emit(turn, total, offset, songs)
            return True

        def done(songs):
            if turn == self.turn:
                self.stale.add(key)
                self.settle(songs)

        def failed(error):
            if turn != self.turn:
                return
            if getattr(error, "reason", "") == "VIEW_ONLY":
                self.page.table.songs.show_songs([])
                self.page.say(str(error), True)
                return
            if not self.page.table.songs.complete() or not self.page.table.songs.songs:
                self.page.table.songs.show_songs([])
                self.page.say(f"The songs couldn't be loaded. {error} Press F5 to try again.")
            self.failed(error)

        self.jobs.read(lambda: self.library.source(key, span, arrived), done, failed)

    def _page_arrived(self, turn, total, offset, songs):
        if turn != self.turn:
            return
        table = self.page.table.songs
        if len(table.songs) != total:
            table.show_songs([None] * total)
            self.page.say()
        table.fill(offset, songs)
        self.page.show_count()
        self.show_context()

    def songs_changed(self, key):
        self.stale.add(key)
        self.settle()

    def settle(self, songs=None):
        """Show what the library now holds, once no change is on its way that would alter it again."""
        self.show_context()
        if self.jobs.writing:
            return
        self.pending.clear()
        self.undoing = False
        said = self.callout.text.text()
        if said == UNDOING or said == LOADING and self.page.table.songs.complete():
            self.callout.hide()
        if self.panel.add.source in self.stale:
            self.panel.add.load()
        if self.key in self.stale:
            known = self.library.cached(self.key) if self.library.get(self.key) else None
            songs = known[1] if known else songs
            if songs is None:
                self.load()
            elif songs != self.page.table.songs.songs:
                self.page.table.refresh(lambda: self.page.table.songs.show_songs(songs))
            if songs is not None:
                self.show_note()
        self.stale.clear()
        self.sidebar.refresh(playlists=self.library.playlists)
        self.show_header()
        self.show_details()

    # Making changes

    def change(self, text, work, done=None):
        """Send a change to Spotify in the background. `text` is shown when it has been made."""
        if self.blocked():
            return
        if not self.leaving:
            self.callout.hide()

        def finished(entry):
            self.say(text(entry) if callable(text) else text, entry if hasattr(entry, "id") else None)
            if done:
                done(entry)
            self.settle()

        def failed(error):
            self.stale.add(self.key)
            self.leaving = False
            self.failed(error)
            self.settle()

        self.jobs.write(work, finished, failed)
        self.show_context()

    def blocked(self):
        if self.offline:
            self.callout.say(self.offline, "callout", "Try again", self.refresh, False)
        return bool(self.offline)

    def ready(self):
        """True when the open playlist can be edited by row."""
        if not self.page.editable:
            return False
        if self.undoing:
            self.callout.say(UNDOING, "callout")
            return False
        songs = self.page.table.songs
        missing = not songs.songs and self.page.playlist["total"] and self.key not in self.pending
        if missing or not songs.complete():
            self.callout.say(LOADING, "callout")
            return False
        return True

    def rewrite(self, text, parts, select=None):
        """Change songs. The open playlist shows the new songs at once, before Spotify has confirmed them."""
        if self.blocked():
            return
        table = self.page.table
        ready = []
        for key, after in parts:
            if key == self.key and table.songs.complete() and (table.songs.songs or not self.library.get(key)["total"]):
                before = list(table.songs.songs)
                try:
                    after = after(before) if callable(after) else after
                except SpotifyError as error:
                    self.failed(error)
                    return
                self.pending[key] = after
                table.refresh(lambda: table.songs.show_songs(after))
                self.show_note()
                self.page.show_count()
                if select is not None:
                    table.select(select)
                ready.append((key, uris(before), after))
            else:
                ready.append((key, None, after))
        self.change(lambda entry: text if entry else "Nothing had to be changed.",
                    lambda: self.library.rewrite(text, ready))

    def undo(self, only=None):
        if (self.library.history or self.jobs.writing) and not self.blocked():
            self.undoing = True
            self.change(lambda name: f"Undone: {name}", lambda: self.library.undo(only))

    def add(self, key, songs, at=None, source=None, rows=()):
        """Add songs to a playlist, and take them out of the playlist they come from when `source` is given."""
        songs = [song for song in songs if addable(song["uri"])]
        if not songs:
            self.callout.say("Local files can only be added in the Spotify app.", "callout")
            return
        name = self.library.get(key)["name"]
        if at is None:
            here = set(uris(self.page.table.songs.songs)) if key == self.key and self.page.table.songs.complete() else \
                {song["uri"] for song in songs if any(place["id"] == key for place in self.library.places(song["uri"]))}
            again = [song for song in songs if song["uri"] in here]
            if again and not source:
                what = f"\"{again[0]['name']}\" is" if len(again) == 1 else f"{plural(len(again), 'song')} are"
                rest = len(again) < len(songs)
                choice = dialogs.ask(self, "Already in the playlist", f"{what} already in \"{name}\".",
                                     *(["Add the others", "Add all"] if rest else ["Add again"]))
                if choice is None:
                    return
                if rest and choice == 0:
                    songs = [song for song in songs if song["uri"] not in here]

        def placed(now):
            return now + songs if at is None else now[:at] + songs + now[at:]

        what = song_label(songs[0]) if len(songs) == 1 else plural(len(songs), "song")
        parts = [(key, placed)]
        if source:
            taken = {row for row in rows}
            wanted = uris(songs)

            def left(now):
                if any(row >= len(now) or now[row]["uri"] not in wanted for row in taken):
                    raise SpotifyError("That playlist was changed in the meantime. Try again.", "CHANGED")
                return [song for row, song in enumerate(now) if row not in taken]

            parts.append((source, left))
        self.rewrite(f"{'Moved' if source else 'Added'} {what} to {name}", parts)

    def add_to_open(self, songs):
        if self.ready():
            self.add(self.key, songs)
        elif not self.page.editable:
            self.callout.say("Open one of your own playlists first, then add songs to it.", "callout")

    def dropped_on_songs(self, drag, gap):
        if not self.ready():
            return
        if drag.key == self.key and drag.key is not None:
            songs = self.page.table.songs.songs
            if [songs[row]["uri"] for row in drag.rows if row < len(songs)] == uris(drag.songs):
                self.reorder(drag.rows, gap)
        else:
            self.add(self.key, drag.songs, gap)

    def dropped_on_playlist(self, drag, key, move):
        source = self.library.get(drag.key) if isinstance(drag.key, str) else None
        move = move and source and self.library.can_edit(source)
        self.add(key, drag.songs, None, drag.key if move else None,
                 [row for row, song in zip(drag.rows, drag.songs) if addable(song["uri"])])

    def reorder(self, rows, gap):
        songs, taken = self.page.table.songs.songs, set(rows)
        above = [row for row in range(gap) if row not in taken]
        order = above + sorted(taken) + [row for row in range(gap, len(songs)) if row not in taken]
        if order != list(range(len(songs))):
            self.rewrite(f"Moved {plural(len(rows), 'song')} in {self.page.playlist['name']}",
                         [(self.key, [songs[row] for row in order])], range(len(above), len(above) + len(taken)))

    def nudge(self, by):
        rows = self.page.table.chosen()
        if rows and self.ready() and self.page.table.songs.in_order():
            count = len(self.page.table.songs.songs)
            self.reorder(rows, max(0, rows[0] - 1) if by < 0 else min(count, rows[-1] + 2))

    def remove_selected(self):
        table = self.page.table
        rows = set(table.chosen())
        if not rows:
            return
        if self.key == LIKED:
            self.like([table.songs.songs[row] for row in rows], False)
        elif self.ready():
            songs = table.songs.songs
            what = song_label(songs[min(rows)]) if len(rows) == 1 else plural(len(rows), "song")
            self.rewrite(f"Removed {what} from {self.page.playlist['name']}",
                         [(self.key, [song for row, song in enumerate(songs) if row not in rows])])

    def filter_songs(self, text):
        self.page.table.refresh(lambda: self.page.table.songs.arrange(query=text))
        if self.page.table.songs.songs:
            self.show_note()

    def preview_sort(self, name, descending=False):
        table = self.page.table
        if name and not table.songs.complete():
            self.callout.say(LOADING, "callout")
            return
        table.refresh(lambda: table.songs.arrange(sort=name, descending=descending))
        way = ", descending" if descending else ""
        self.page.sort_text.setText(f"Sorted by {(name or '').lower()}{way}. The playlist itself hasn't changed.")
        self.page.save_order.setVisible(self.page.editable)
        self.page.sort_strip.setVisible(bool(name))
        sections = {"Title": "title", "Album": "album", "Date added": "added", "Length": "length"}
        table.header().setSortIndicatorShown(name in sections)
        if name in sections:
            table.header().setSortIndicator(table.songs.columns.index(sections[name]), Qt.SortOrder.DescendingOrder
                                            if descending else Qt.SortOrder.AscendingOrder)

    def sort_menu(self):
        menu, now = Menu(self), self.page.table.songs
        menu.add("Playlist order", lambda: self.preview_sort(None), now.sort is None)
        menu.addSeparator()
        for name in SORTS:
            menu.add(name, lambda name=name: self.preview_sort(name, now.descending), now.sort == name)
        menu.addSeparator()
        menu.add("Descending", lambda: self.preview_sort(now.sort, not now.descending), now.descending, bool(now.sort))
        menu.show_at(self.page.sort)

    def save_order(self):
        songs = self.page.table.songs
        if self.blocked() or not self.ready():
            return
        order = sorted(range(len(songs.songs)), key=lambda row: SORTS[songs.sort](songs.songs[row]),
                       reverse=songs.descending)
        after, name = [songs.songs[row] for row in order], songs.sort
        songs.sort = None
        self.page.sort_strip.hide()
        self.page.table.header().setSortIndicatorShown(False)
        self.rewrite(f"Sorted {self.page.playlist['name']} by {name.lower()}", [(self.key, after)])

    def find_duplicates(self):
        if not self.ready():
            return
        songs = list(self.page.table.songs.songs)
        groups = duplicate_groups(songs)
        if not groups:
            self.say(f"There are no duplicates in {self.page.playlist['name']}.")
            return
        key, name = self.key, self.page.playlist["name"]
        dialog = dialogs.DuplicatesDialog(self, songs, groups)
        if dialog.exec():
            rows = dialog.rows()
            text = f"Removed {plural(len(rows), 'duplicate')} from {name}"
            after = [song for row, song in enumerate(songs) if row not in rows]
            if self.key == key and uris(self.page.table.songs.songs) == uris(songs):
                self.rewrite(text, [(key, after)])
            else:
                self.change(text, lambda: self.library.rewrite(text, [(key, uris(songs), after)]))

    def like(self, songs, liked):
        what = song_label(songs[0]) if len(songs) == 1 else plural(len(songs), "song")
        text = f"Added {what} to Liked Songs" if liked else f"Removed {what} from Liked Songs"
        self.change(lambda entry: text if entry else "Nothing changed in Liked Songs",
                    lambda: self.library.like(songs, liked), lambda _: self.player.know_liked(uris(songs), liked))

    # Playlists

    def chosen(self):
        return [playlist for playlist in map(self.library.get, self.sidebar.chosen()) if playlist]

    def create(self, text, specs, also=(), show=True):
        def done(made):
            self.say(text, self.library.history[-1] if self.library.history else None)
            if show and made:
                self.show_playlist(made[0]["id"])

        self.change(text, lambda: self.library.create(specs, text, also), done)

    def new_playlist(self, songs=(), also=()):
        dialog = dialogs.DetailsDialog(self, "New playlist", "Create")
        if dialog.exec():
            values, songs = dialog.values(), [song for song in songs if addable(song["uri"])]
            specs = [(values["name"], values["description"], values["public"], songs)]
            if values["collaborative"]:
                def work():
                    made = self.library.create(specs, f"Created {values['name']}", also)
                    self.library.details({made[0]["id"]: {"collaborative": True}})
                    return made
                self.change(f"Created {values['name']}", work, lambda made: self.show_playlist(made[0]["id"]))
            else:
                self.create(f"Created {values['name']}", specs, also)

    def edit_details(self, playlist=None):
        playlist = playlist or self.page.playlist
        if not playlist or not self.library.owns(playlist):
            return
        dialog = dialogs.DetailsDialog(self, "Edit details", playlist=playlist)
        if dialog.exec():
            values = {key: value for key, value in dialog.values().items() if value != playlist[key]}
            if values:
                self.change(f"Changed the details of {values.get('name', playlist['name'])}",
                            lambda: self.library.details({playlist["id"]: values}))

    def set_public(self, playlists, public):
        text = f"Made {quoted([playlist['name'] for playlist in playlists])} {'public' if public else 'private'}"
        self.change(text, lambda: self.library.details({playlist["id"]: {"public": public} for playlist in playlists},
                                                       text))

    def make_cover(self, playlist):
        dialog = CoverDialog(self, playlist["name"])
        if dialog.exec():
            self.change(f"Changed the cover of {playlist['name']}",
                        lambda: self.library.cover(playlist["id"], dialog.result_jpeg))

    def delete_chosen(self):
        self.delete(self.chosen())

    def delete(self, playlists):
        if not playlists:
            return
        mine = [playlist for playlist in playlists if self.library.owns(playlist)]
        names = quoted([playlist["name"] for playlist in playlists])
        text = "You can undo this until you close the app."
        verb = "Delete" if mine else "Remove"
        if mine and len(mine) < len(playlists):
            text = f"Playlists by other people are only removed from your library. {text}"
        elif not mine:
            text = f"This removes {names} from your library. {text}"
        if dialogs.ask(self, f"{verb} {names}?", text, verb) == 0:
            ids = [playlist["id"] for playlist in playlists]
            self.change(f"{verb}d {names}", lambda: self.library.delete(ids))

    def split(self, playlist):
        if playlist["total"] < 2:
            self.callout.say("A playlist needs at least 2 songs to be split.", "callout")
            return
        dialog = dialogs.SplitDialog(self, playlist)
        if dialog.exec():
            size, text = dialog.size.value(), f"Split {playlist['name']}"

            def work():
                songs = [song for song in self.library.songs(playlist["id"]) if addable(song["uri"])]
                specs = [(f"{playlist['name']} ({number})", "", playlist["public"], part)
                         for number, part in enumerate(chunks(songs, size), 1)]
                return self.library.create(specs[::-1], text)

            self.change(text, work, lambda _: self.say(text, self.library.history[-1]))

    def merge(self, chosen=()):
        playlists = [playlist for playlist in self.library.playlists if self.library.can_edit(playlist)]
        dialog = dialogs.MergeDialog(self, playlists, {playlist["id"] for playlist in chosen})
        if dialog.exec():
            picked, name, once = dialog.pick.chosen(), dialog.name.text().strip(), dialog.skip.isChecked()
            text = f"Merged {plural(len(picked), 'playlist')} into {name}"

            def work():
                songs = [song for playlist in picked for song in self.library.songs(playlist["id"])
                         if addable(song["uri"])]
                if once:
                    songs = list({song["uri"]: song for song in songs}.values())
                return self.library.create([(name, "", False, songs)], text)

            self.change(text, work, lambda made: (self.show_playlist(made[0]["id"]),
                                                  self.say(text, self.library.history[-1])))

    def save_library(self, key=None):
        key, span = key or self.key, self.store.get("span", "short_term")
        name = {LIKED: "My Liked Songs", TOP: f"My top songs, {RANGES[span]}", RECENT: "Recently played"}[key]
        dialog = dialogs.LibraryDialog(self, key, name)
        if dialog.exec():
            name, limit = dialog.name.text().strip(), dialog.limit()

            def work():
                songs = {song["uri"]: song for song in self.library.source(key, span) if addable(song["uri"])}
                return self.library.create([(name, "", False, list(songs.values())[:limit])], f"Created {name}")

            self.change(f"Created {name}", work, lambda made: self.show_playlist(made[0]["id"]))

    def import_songs(self):
        dialog = dialogs.ImportDialog(self)
        if not dialog.exec():
            return
        name, entries = dialog.name.text().strip(), dialog.entries()

        def find():
            found = []
            for number, entry in enumerate(entries, 1):
                if isinstance(entry, str):
                    found.append((song_from_item({"uri": entry}), True, []))
                    continue
                if number % 5 == 0:
                    self.events.library.emit("ai", (f"Looking for songs, {number:,} of {len(entries):,}.",))
                try:
                    found.append(self.library.match(*entry))
                except SpotifyError as error:
                    if error.reason not in ("REFUSED", "SERVER"):
                        raise
                    found.append((None, False, []))
            return found

        def done(found):
            self.say("")
            unsure = [row for row, (_, certain, _) in enumerate(found) if not certain]
            songs = [song if certain else None for song, certain, _ in found]
            if unsure:
                review = dialogs.ReviewDialog(self, [(" - ".join(filter(None, entries[row])), found[row][2])
                                                     for row in unsure])
                if not review.exec():
                    return
                for row, song in zip(unsure, review.picked()):
                    songs[row] = song
            songs = [song for song in songs if song]
            if songs:
                self.create(f"Created {name} with {plural(len(songs), 'song')}", [(name, "", False, songs)])
            else:
                self.callout.say("None of the songs were found, so no playlist was made.", "callout")

        self.say("Looking for the songs on Spotify.")
        self.jobs.read(find, done)

    def export(self, playlists):
        documents = Path.home() / "Documents"
        if len(playlists) == 1:
            path, _ = QFileDialog.getSaveFileName(self, "Export CSV", str(documents / f"{safe_filename(playlists[0]['name'])}.csv"),
                                                  "CSV files (*.csv)")
            targets = [Path(path)] if path else []
        else:
            folder = QFileDialog.getExistingDirectory(self, "Choose a folder for the CSV files", str(documents))
            targets = []
            for playlist in playlists if folder else []:
                base, number = safe_filename(playlist["name"]), 2
                path = Path(folder) / f"{base}.csv"
                while path.exists() or path in targets:
                    path, number = Path(folder) / f"{base} ({number}).csv", number + 1
                targets.append(path)
        if not targets:
            return

        def work():
            for playlist, path in zip(playlists, targets):
                write_csv(path, self.library.songs(playlist["id"]))

        def failed(error):
            self.callout.say(f"The file couldn't be saved. {error}")

        self.jobs.read(work, lambda _: self.say(f"Exported {quoted([playlist['name'] for playlist in playlists])} to "
                                                f"{targets[0].parent}"), failed)

    def add_to_many(self, songs, exclude=None):
        songs = [song for song in songs if addable(song["uri"])]
        targets = [playlist for playlist in self.library.playlists if self.library.can_edit(playlist)
                   and playlist["id"] != exclude]
        dialog = dialogs.TargetsDialog(self, targets, len(songs))
        if dialog.exec():
            chosen, skip = dialog.pick.chosen(), dialog.skip.isChecked()

            def add(now):
                here = set(uris(now)) if skip else ()
                return now + [song for song in songs if song["uri"] not in here]

            self.rewrite(f"Added {plural(len(songs), 'song')} to {plural(len(chosen), 'playlist')}",
                         [(playlist["id"], add) for playlist in chosen])

    # Playing

    def play_from(self, view, row):
        songs = view.songs.songs
        if not songs[row] or not addable(songs[row]["uri"]):
            return
        if self.library.get(view.songs.key):
            # While a new order is being saved, Spotify has the song in another row than the one shown.
            offset = {"uri": songs[row]["uri"]} if view.songs.key in self.pending else {"position": row}
            self.player.play_songs({"context_uri": f"spotify:playlist:{view.songs.key}", "offset": offset})
        else:
            self.player.play_songs({"uris": [song["uri"] for song in songs[row:row + 100]
                                             if song and addable(song["uri"])]})

    def play_all(self):
        table = self.page.table
        rows = [row for row in table.chosen() or table.songs.rows if table.songs.songs[row]
                and addable(table.songs.songs[row]["uri"])]
        if rows:
            self.play_from(table, rows[0])
        elif self.page.playlist:
            self.player.play_songs({"context_uri": f"spotify:playlist:{self.key}"})

    def queue(self, songs):
        def work():
            for song in songs:
                self.spotify.add_to_queue(song["uri"])

        def done(_):
            self.say(f"Added {plural(len(songs), 'song')} to the queue")
            if self.panel.showing("Queue"):
                self.panel.queue.load()

        self.jobs.read(work, done)

    def toggle_queue(self):
        self.panel.turn("Add songs" if self.panel.showing("Queue") else "Queue")

    def _playing(self, uri):
        for view in (self.page.table, self.panel.add.view, self.panel.queue.view):
            if view.songs.playing != uri:
                view.songs.playing = uri
                view.viewport().update()
                if view is self.panel.queue.view and self.panel.showing("Queue"):
                    self.panel.queue.load()

    # Details

    def show_details(self, view=None):
        self.details_view = view or self.details_view
        self.details_timer.start()

    def _show_details(self):
        if not self.panel.showing("Details"):
            return
        view, details = self.details_view, self.panel.details
        songs = [view.songs.songs[row] for row in view.chosen()]
        if songs:
            details.show_songs(view.songs.key, songs)
        elif self.key:
            table = self.page.table.songs
            details.show_list(self.key, table.songs if table.complete() else [])
        else:
            details.show_nothing()

    def focus_search(self):
        self.panel.turn("Add songs")
        if self.panel.add.source != SEARCH:
            self.panel.add.open(SEARCH)
        self.panel.add.field.setFocus()
        self.panel.add.field.selectAll()

    def show_in_panel(self, key):
        self.panel.turn("Add songs")
        self.panel.add.open(key)

    # Menus

    def _span_name(self):
        text = RANGES[self.store.get("span", "short_term")].removeprefix("the ")
        return text[0].upper() + text[1:]

    def span_menu(self):
        def pick(span):
            self.store.set(span=span)
            self.show_list(TOP)

        menu = Menu(self)
        for span, text in RANGES.items():
            text = text.removeprefix("the ")
            menu.add(text[0].upper() + text[1:], lambda span=span: pick(span), span == self.store.get("span", "short_term"))
        menu.show_at(self.page.span)

    def fill_targets(self, menu, songs, source=None, rows=(), exclude=None):
        """Entries for every playlist songs can go to. With `source` they are moved out of it."""
        also = []
        if source:
            taken, wanted = set(rows), [self.page.table.songs.songs[row]["uri"] for row in rows]

            def left(now):
                if [now[row]["uri"] if row < len(now) else "" for row in rows] != wanted:
                    raise SpotifyError("That playlist was changed in the meantime. Try again.", "CHANGED")
                return [song for row, song in enumerate(now) if row not in taken]

            also = [(source, None, left)]
        menu.add("New playlist...", lambda: self.new_playlist(songs, also))
        if not source:
            menu.add("Several playlists...", lambda: self.add_to_many(songs, exclude))
        menu.addSeparator()
        for playlist in self.library.playlists:
            if self.library.can_edit(playlist) and playlist["id"] != exclude:
                menu.add(playlist["name"], lambda pid=playlist["id"]: self.add(pid, songs, None, source, rows))

    def targets_menu(self, near, view, rows, move=False):
        rows = [row for row in rows if addable(view.songs.songs[row]["uri"])]
        if rows and (not move or self.ready()):
            menu = Menu(self)
            self.fill_targets(menu, [view.songs.songs[row] for row in rows], self.key if move else None, rows,
                              view.songs.key)
            menu.show_at(near, above=True)

    def target_menu(self, near, songs, above=False):
        menu = Menu(self)
        self.fill_targets(menu, songs)
        menu.show_at(near, above)

    def song_menu(self, view, place):
        rows = view.chosen()
        songs = [view.songs.songs[row] for row in rows]
        usable = [song for song in songs if addable(song["uri"])]
        if not songs:
            return
        menu, main = Menu(self), view is self.page.table
        if usable:
            menu.add("Play", lambda: self.play_from(view, rows[0]))
            menu.add("Add to queue", lambda: self.queue(usable))
            menu.addSeparator()
            if not main and self.page.editable:
                menu.add(f"Add to {self.page.playlist['name']}", lambda: self.add_to_open(usable))
            self.fill_targets(menu.sub("Add to playlist"), usable, exclude=view.songs.key)
            if main and self.page.editable:
                good = [row for row in rows if addable(view.songs.songs[row]["uri"])]
                self.fill_targets(menu.sub("Move to playlist"), usable, self.key, good, self.key)
        if main and self.page.editable:
            menu.add("Remove from playlist", self.remove_selected)
        if usable:
            menu.addSeparator()
            menu.add("Save to Liked Songs", lambda: self.like(usable, True))
            menu.add("Remove from Liked Songs", lambda: self.like(usable, False))
            menu.addSeparator()
            links = "\n".join(link(song["uri"]) for song in usable)
            menu.add("Copy link" if len(usable) == 1 else "Copy links",
                     lambda: QGuiApplication.clipboard().setText(links))
            if len(usable) == 1:
                menu.add("Open in Spotify", lambda: open_link(links))
        menu.exec(view.viewport().mapToGlobal(place))
        menu.deleteLater()

    def open_in_spotify(self, key=None):
        key = key or self.key
        open_link("https://open.spotify.com/collection/tracks" if key == LIKED else link(f"spotify:playlist:{key}"))

    def playlist_entries(self, menu, playlist):
        mine, editable = self.library.owns(playlist), self.library.can_edit(playlist)
        if mine:
            menu.add("Edit details", lambda: self.edit_details(playlist))
            menu.add("Make a cover...", lambda: self.make_cover(playlist))
        if editable:
            if playlist["id"] == self.key:
                menu.add("Find duplicates", self.find_duplicates)
            menu.add("Split...", lambda: self.split(playlist))
            menu.add("Merge with...", lambda: self.merge([playlist]))
            menu.add("Export CSV...", lambda: self.export([playlist]))
            menu.addSeparator()
            menu.add("Show in Add songs", lambda: self.show_in_panel(playlist["id"]))
        menu.add("Open in Spotify", lambda: self.open_in_spotify(playlist["id"]))
        menu.addSeparator()
        menu.add("Delete" if mine else "Remove from library", lambda: self.delete([playlist]))

    def library_entries(self, menu, key):
        menu.add("Save as playlist...", lambda: self.save_library(key))
        menu.add("Show in Add songs", lambda: self.show_in_panel((TOP, self.store.get("span", "short_term"))
                                                                 if key == TOP else key))
        if key == LIKED:
            menu.add("Open in Spotify", lambda: self.open_in_spotify(key))

    def more_menu(self):
        menu = Menu(self)
        if self.page.playlist:
            self.playlist_entries(menu, self.page.playlist)
        else:
            self.library_entries(menu, self.key)
        menu.show_at(self.page.more)

    def sidebar_menu(self, place):
        index = self.sidebar.indexAt(place)
        key = self.sidebar.entries.key(index.row()) if index.isValid() else None
        if not key:
            return
        menu, chosen = Menu(self), self.chosen()
        if len(chosen) > 1 and key in [playlist["id"] for playlist in chosen]:
            mine = [playlist for playlist in chosen if self.library.owns(playlist)]
            editable = [playlist for playlist in chosen if self.library.can_edit(playlist)]
            public = [playlist for playlist in mine if playlist["public"]]
            private = [playlist for playlist in mine if not playlist["public"] and not playlist["collaborative"]]
            menu.add(f"{plural(len(chosen), 'playlist')} selected", enabled=False)
            menu.addSeparator()
            menu.add("Merge...", lambda: self.merge(editable), enabled=len(editable) > 1)
            menu.add("Export CSV files...", lambda: self.export(editable), enabled=bool(editable))
            menu.add("Make private", lambda: self.set_public(public, False), enabled=bool(public))
            menu.add("Make public", lambda: self.set_public(private, True), enabled=bool(private))
            menu.addSeparator()
            menu.add("Delete" if mine else "Remove from library", lambda: self.delete(chosen))
        elif self.library.get(key):
            self.playlist_entries(menu, self.library.get(key))
        else:
            self.library_entries(menu, key)
        menu.exec(self.sidebar.viewport().mapToGlobal(place))
        menu.deleteLater()

    def set_ai(self, on):
        self.store.set(ai=on)
        try:
            self.ai.start() if on else self.ai.stop()
        except OSError as error:
            self.callout.say(f"AI control can't be turned on. {error}")

    def connect_ai(self):
        ConnectAiDialog(self, self.ai).exec()
