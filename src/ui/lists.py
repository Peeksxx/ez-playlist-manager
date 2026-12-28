"""The song lists and the sidebar: what they hold, how they are drawn, and dragging songs between them."""

from collections import defaultdict

from PySide6.QtCore import (QAbstractListModel, QAbstractTableModel, QDate, QItemSelection, QItemSelectionModel, QLocale,
                            QMimeData, QModelIndex, QPoint, QRect, QSize, Qt, Signal)
from PySide6.QtGui import QDrag, QPainter, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QListView, QStyle, QStyledItemDelegate, QTreeView

from core.songs import LIBRARY_NAMES, LIKED, RECENT, SORTS, TOP, addable, artists, format_length, link, matches, parse_time, plural
from ui.theme import font, glyphs, theme
from ui.widgets import CHART, CLOCK, HEART, SPEAKER, draw_art

SONG = Qt.ItemDataRole.UserRole
MIME = "application/x-ez-playlist-manager-songs"
HEADERS = {"number": "#", "title": "Title", "album": "Album", "added": "Date added", "length": "Length", "add": "Add"}
RIGHT = {"number", "length", "add"}
LIBRARY_GLYPHS = {LIKED: HEART, TOP: CHART, RECENT: CLOCK}
LEFT_MIDDLE = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
RIGHT_MIDDLE = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


def format_date(stamp):
    when = parse_time(stamp)
    if not when or when.year < 2000:
        return ""
    when = when.astimezone()
    return QLocale().toString(QDate(when.year, when.month, when.day), "MMM d, yyyy")


class Drag:
    """The songs being dragged, and where they come from: a list key and the rows they have there."""
    current = None

    def __init__(self, key, rows, songs):
        self.key, self.rows, self.songs = key, rows, songs


class SongModel(QAbstractTableModel):
    """Songs in their real order, shown through an optional filter and sort. A row of None is still loading."""

    def __init__(self, columns):
        super().__init__()
        self.columns = columns
        self.songs, self.rows = [], []
        self.query, self.sort, self.descending = "", None, False
        self.key, self.playing, self.present = None, "", set()

    def in_order(self):
        return not self.query and not self.sort

    def complete(self):
        return None not in self.songs

    def _arrange(self):
        rows = range(len(self.songs))
        if self.query:
            rows = [row for row in rows if self.songs[row] and matches(self.songs[row], self.query)]
        if self.sort and self.complete():
            rows = sorted(rows, key=lambda row: SORTS[self.sort](self.songs[row]), reverse=self.descending)
        self.rows = list(rows)

    def show_songs(self, songs):
        self.beginResetModel()
        self.songs = list(songs)
        self._arrange()
        self.endResetModel()

    def fill(self, offset, songs):
        """Put a page of songs that has just arrived in its place."""
        self.songs[offset:offset + len(songs)] = songs
        if not self.in_order():
            self.show_songs(self.songs)
        elif songs:
            self.dataChanged.emit(self.index(offset, 0), self.index(offset + len(songs) - 1, len(self.columns) - 1))

    def arrange(self, query=None, sort=False, descending=False):
        self.beginResetModel()
        if query is not None:
            self.query = query.strip()
        if sort is not False:
            self.sort, self.descending = sort, descending
        self._arrange()
        self.endResetModel()

    def repaint(self):
        if self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, len(self.columns) - 1),
                                  [Qt.ItemDataRole.DecorationRole])

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal:
            column = self.columns[section]
            if role == Qt.ItemDataRole.DisplayRole:
                return HEADERS[column]
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return RIGHT_MIDDLE if column in RIGHT else LEFT_MIDDLE
        return None

    def text(self, row, column):
        song = self.songs[row]
        if column == "number":
            return str(row + 1)
        if not song:
            return ""
        if column == "add":
            return "" if not addable(song["uri"]) else "Added" if song["uri"] in self.present else "Add"
        return {"title": song["name"], "album": song["album"], "added": format_date(song["added_at"]),
                "length": format_length(song["duration_ms"])}[column]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        if role == SONG:
            return self.songs[row]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            text = self.text(row, self.columns[index.column()])
            song = self.songs[row]
            if role == Qt.ItemDataRole.AccessibleTextRole and song and self.columns[index.column()] == "title":
                return f"{text}, {artists(song)}"
            return text
        return None

    def flags(self, index):
        song = self.songs[self.rows[index.row()]] if index.isValid() else None
        if not song:
            return Qt.ItemFlag.ItemIsEnabled
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDragEnabled


class SongDelegate(QStyledItemDelegate):
    def __init__(self, view, art, height, picture):
        super().__init__(view)
        self.art, self.height, self.picture, self.lined = art, height, picture, height < 50

    def sizeHint(self, option, index):
        return QSize(0, self.height)

    def paint(self, painter, option, index):
        model, rect = index.model(), option.rect
        row = model.rows[index.row()]
        song, column = model.songs[row], model.columns[index.column()]
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        playing = bool(song and song["uri"] and song["uri"] == model.playing)
        painter.save()
        painter.fillRect(rect, theme.selection if selected else theme.hover if hovered else theme.ground)
        if self.lined:
            painter.fillRect(rect.left(), rect.bottom(), rect.width(), 1, theme.border)
        if column == "title":
            self._title(painter, rect, song, playing, theme.text if selected else theme.muted)
        else:
            text = model.text(row, column)
            quiet = theme.text if selected else theme.muted
            painter.setPen(theme.accent if playing and column == "number" else quiet)
            if column == "add":
                painter.setPen(theme.accent if text == "Add" and hovered else theme.faint if text == "Added" else quiet)
            if column == "number" and playing:
                painter.setFont(glyphs(13))
                text = SPEAKER
            else:
                painter.setFont(font(13))
            inner = rect.adjusted(8, 0, -8 if column != "length" and column != "add" else -16, 0)
            painter.drawText(inner, RIGHT_MIDDLE if column in RIGHT else LEFT_MIDDLE,
                             painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, inner.width()))
        painter.restore()

    def _title(self, painter, rect, song, playing, quiet):
        cover = QRect(rect.left() + (8 if self.lined else 16), rect.top() + (self.height - self.picture) // 2,
                      self.picture, self.picture)
        left = cover.right() + 13
        width = rect.right() - left - 8
        if not song:
            for top, share in ((rect.center().y() - 11, .45), (rect.center().y() + 5, .3)):
                painter.fillRect(left, top, int(width * share), 7, theme.border)
            painter.fillRect(cover, theme.border)
            return
        ratio = painter.device().devicePixelRatioF()
        draw_art(painter, cover, self.art.get(song["images"], self.picture, ratio))
        for place, text, face, color in (
                (QRect(left, rect.center().y() - 17, width, 18), song["name"], font(13, playing),
                 theme.accent if playing else theme.text),
                (QRect(left, rect.center().y() + 1, width, 16), artists(song), font(12), quiet)):
            painter.setFont(face)
            painter.setPen(color)
            painter.drawText(place, LEFT_MIDDLE,
                             painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, width))


class SongView(QTreeView):
    """A list of songs. Rows in signals are positions in the real list, not in the filtered or sorted one."""
    dropped = Signal(object, int)
    played = Signal(int)
    added = Signal(int)
    changed = Signal()

    def __init__(self, columns, art, name, height=46, picture=34, ordered=False):
        super().__init__()
        self.songs = SongModel(columns)
        self.ordered, self.takes_songs, self.line = ordered, False, None
        self.setModel(self.songs)
        self.setItemDelegate(SongDelegate(self, art, height, picture))
        self.setAccessibleName(name)
        self.setRootIsDecorated(False)
        self.setIndentation(0)
        self.setUniformRowHeights(True)
        self.setAllColumnsShowFocus(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setDragEnabled(True)
        self.setMouseTracking(True)
        self.verticalScrollBar().setSingleStep(height)
        header = self.header()
        header.setSectionsMovable(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setMinimumSectionSize(20)
        header.setHighlightSections(False)
        header.setFixedHeight(30)
        self.setHeaderHidden(len(columns) < 3)
        self.doubleClicked.connect(self._double_clicked)
        self.selectionModel().selectionChanged.connect(lambda *_: self.changed.emit())
        self.songs.modelReset.connect(self.changed)
        art.ready.connect(self.viewport().update)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def fit(self):
        """Share the width between the columns. Top songs have no date, and a narrow list has no room for it."""
        columns, width = self.songs.columns, self.viewport().width()
        fixed = {"number": 56, "added": 118, "length": 76, "add": 72}
        sizes = {column: fixed[column] for column in columns if column in fixed}
        if "added" in sizes and (width < 720 or self.songs.key == TOP):
            sizes["added"] = 0
        rest = width - sum(sizes.values())
        if "album" in columns:
            sizes["album"] = round(rest * .42) if width >= 520 else 0
        sizes["title"] = rest - sizes.get("album", 0)
        for section, column in enumerate(columns):
            self.setColumnHidden(section, not sizes[column])
            self.setColumnWidth(section, sizes[column])

    # Selecting

    def chosen(self):
        """The positions of the selected songs, in the order they are shown."""
        rows = sorted({index.row() for index in self.selectionModel().selectedIndexes()})
        return [self.songs.rows[row] for row in rows]

    def select(self, positions, scroll=False):
        wanted = set(positions)
        picked, last = QItemSelection(), len(self.songs.columns) - 1
        rows = [row for row, position in enumerate(self.songs.rows) if position in wanted]
        for row in rows:
            picked.select(self.songs.index(row, 0), self.songs.index(row, last))
        self.selectionModel().select(picked, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        if rows:
            self.selectionModel().setCurrentIndex(self.songs.index(rows[0], 0),
                                                  QItemSelectionModel.SelectionFlag.NoUpdate)
            if scroll:
                self.scrollTo(self.songs.index(rows[0], 0))

    def refresh(self, change):
        """Change what is shown while the same songs stay selected and the list stays where it was."""
        def names():
            seen = defaultdict(int)
            for position, song in enumerate(self.songs.songs):
                uri = song["uri"] if song else ""
                seen[uri] += 1
                yield position, (uri, seen[uri])

        chosen, place = set(self.chosen()), self.verticalScrollBar().value()
        kept = {name for position, name in names() if position in chosen}
        top = min((index.row() for index in self.selectedIndexes()), default=0)
        change()
        if kept:
            self.select([position for position, name in names() if name in kept])
        if top and not self.chosen():  # After Delete, the arrow keys go on from the same place.
            above = self.songs.index(min(top, len(self.songs.rows)) - 1, 0)
            self.selectionModel().setCurrentIndex(above, QItemSelectionModel.SelectionFlag.NoUpdate)
        self.verticalScrollBar().setValue(place)

    # Clicking

    def _double_clicked(self, index):
        if self.songs.columns[index.column()] != "add":
            self.played.emit(self.songs.rows[index.row()])

    def mousePressEvent(self, event):
        index = self.indexAt(event.position().toPoint())
        plain = event.button() == Qt.MouseButton.LeftButton and event.modifiers() == Qt.KeyboardModifier.NoModifier
        if plain and index.isValid() and index.data() == "Add" and self.songs.columns[index.column()] == "add":
            self.added.emit(self.songs.rows[index.row()])
            return
        if event.button() == Qt.MouseButton.LeftButton and not index.isValid():
            self.clearSelection()
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentIndex().isValid():
            if "add" in self.songs.columns:
                self.added.emit(-1)
            else:
                self.played.emit(self.songs.rows[self.currentIndex().row()])
            return
        super().keyPressEvent(event)

    # Dragging

    def startDrag(self, actions):
        rows = self.chosen()
        songs = [self.songs.songs[row] for row in rows]
        if not songs:
            return
        data = QMimeData()
        data.setData(MIME, b"1")
        data.setText("\n".join(filter(None, (link(song["uri"]) for song in songs))))
        drag = QDrag(self)
        drag.setMimeData(data)
        drag.setPixmap(self._card(songs))
        drag.setHotSpot(QPoint(-14, -10))
        Drag.current = Drag(self.songs.key, rows, songs)
        drag.exec(Qt.DropAction.CopyAction | Qt.DropAction.MoveAction, Qt.DropAction.CopyAction)
        Drag.current = None

    def _card(self, songs):
        ratio = self.devicePixelRatioF()
        text = songs[0]["name"] if len(songs) == 1 else plural(len(songs), "song")
        pixmap = QPixmap(round(230 * ratio), round(40 * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(theme.ground)
        painter = QPainter(pixmap)
        painter.setPen(theme.strong)
        painter.drawRect(0, 0, 229, 39)
        draw_art(painter, QRect(6, 6, 28, 28), self.itemDelegate().art.get(songs[0]["images"], self.itemDelegate().picture,
                                                                          ratio))
        painter.setFont(font(13))
        painter.setPen(theme.text)
        painter.drawText(QRect(44, 0, 178, 40), LEFT_MIDDLE,
                         painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, 178))
        painter.end()
        return pixmap

    def _accepts(self):
        drag = Drag.current
        if not drag or not self.takes_songs:
            return False
        return self.songs.in_order() if drag.key == self.songs.key else True

    def _gap(self, event):
        """The row in front of which a drop would land."""
        index = self.indexAt(event.position().toPoint())
        if not self.songs.in_order() or not index.isValid():
            return len(self.songs.rows)
        below = event.position().y() > self.visualRect(index).center().y()
        return index.row() + below

    def dragEnterEvent(self, event):
        event.setAccepted(self._accepts())

    def dragMoveEvent(self, event):
        super().dragMoveEvent(event)
        accepted = self._accepts()
        event.setAccepted(accepted)
        self._show_line(self._gap(event) if accepted else None)

    def dragLeaveEvent(self, event):
        super().dragLeaveEvent(event)
        self._show_line(None)

    def dropEvent(self, event):
        if self._accepts():
            gap = self._gap(event)
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            self.dropped.emit(Drag.current, gap if self.songs.in_order() else len(self.songs.songs))
        self._show_line(None)
        self.setState(QAbstractItemView.State.NoState)
        self.stopAutoScroll()

    def _show_line(self, line):
        if line != self.line:
            self.line = line
            self.viewport().update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.line is None:
            return
        last = len(self.songs.rows) - 1
        if last < 0:
            y = 1
        elif self.line > last:
            y = self.visualRect(self.songs.index(last, 0)).bottom()
        else:
            y = max(1, self.visualRect(self.songs.index(self.line, 0)).top())
        QPainter(self.viewport()).fillRect(0, y - 1, self.viewport().width(), 2, theme.accent)


class SidebarModel(QAbstractListModel):
    """Entries are ("group", text), ("library", key) or ("playlist", playlist)."""

    def __init__(self):
        super().__init__()
        self.entries, self.playlists, self.query = [], [], ""

    def show_playlists(self, playlists=None, query=None):
        self.beginResetModel()
        self.playlists = self.playlists if playlists is None else list(playlists)
        self.query = self.query if query is None else query.strip().casefold()
        found = [("playlist", playlist) for playlist in self.playlists if self.query in playlist["name"].casefold()]
        library = [("library", key) for key in (LIKED, TOP, RECENT)]
        self.entries = found if self.query else [("group", "Library"), *library, ("group", "Playlists"), *found]
        self.endResetModel()

    def key(self, row):
        kind, value = self.entries[row]
        return value["id"] if kind == "playlist" else value if kind == "library" else None

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.entries)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        kind, value = self.entries[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return value["name"] if kind == "playlist" else LIBRARY_NAMES[value] if kind == "library" else value
        if role == Qt.ItemDataRole.AccessibleTextRole and kind == "playlist":
            return f"{value['name']}, {plural(value['total'], 'song')}"
        return None

    def flags(self, index):
        if index.isValid() and self.entries[index.row()][0] == "group":
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable


class SidebarDelegate(QStyledItemDelegate):
    HEIGHTS = {"group": 38, "library": 32, "playlist": 40}

    def __init__(self, view, art):
        super().__init__(view)
        self.view, self.art = view, art

    def sizeHint(self, option, index):
        return QSize(0, self.HEIGHTS[index.model().entries[index.row()][0]])

    def paint(self, painter, option, index):
        kind, value = index.model().entries[index.row()]
        rect, selected = option.rect, bool(option.state & QStyle.StateFlag.State_Selected)
        painter.save()
        if kind == "group":
            painter.setFont(font(12))
            painter.setPen(theme.muted)
            painter.drawText(rect.adjusted(16, 14, -16, 0), LEFT_MIDDLE, value)
            painter.restore()
            return
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        painter.fillRect(rect, theme.selection if selected else theme.hover if hovered else theme.ground)
        if self.view.target == index.row():
            painter.setPen(theme.accent)
            painter.drawRect(rect.adjusted(0, 0, -1, -1))
        icon = QRect(rect.left() + 16, rect.center().y() - 13, 28, 28)
        right = rect.right() - 16
        if kind == "library":
            painter.setFont(glyphs(16))
            painter.setPen(theme.text if selected else theme.muted)
            painter.drawText(icon, Qt.AlignmentFlag.AlignCenter, LIBRARY_GLYPHS[value])
        else:
            draw_art(painter, icon, self.art.get(value["images"], 28, painter.device().devicePixelRatioF()))
            painter.setFont(font(12))
            painter.setPen(theme.text if selected else theme.muted)
            count = f"{value['total']:,}"
            painter.drawText(QRect(rect.left(), rect.top(), right - rect.left(), rect.height()), RIGHT_MIDDLE, count)
            right -= painter.fontMetrics().horizontalAdvance(count) + 8
        painter.setFont(font(13))
        painter.setPen(theme.text)
        name = QRect(icon.right() + 13, rect.top(), right - icon.right() - 13, rect.height())
        painter.drawText(name, LEFT_MIDDLE,
                         painter.fontMetrics().elidedText(index.data(), Qt.TextElideMode.ElideRight, name.width()))
        painter.restore()


class SidebarView(QListView):
    dropped = Signal(object, str, bool)
    opened = Signal(str)

    def __init__(self, art, can_edit):
        super().__init__()
        self.entries, self.can_edit, self.target = SidebarModel(), can_edit, None
        self.setModel(self.entries)
        self.setItemDelegate(SidebarDelegate(self, art))
        self.setAccessibleName("Library and playlists")
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.verticalScrollBar().setSingleStep(40)
        self.selectionModel().selectionChanged.connect(self._selected)
        art.ready.connect(self.viewport().update)

    def _selected(self, *_):
        keys = self.chosen()
        if len(keys) == 1:
            self.opened.emit(keys[0])

    def chosen(self):
        return [self.entries.key(row) for row in sorted(index.row() for index in self.selectedIndexes())]

    def refresh(self, **changes):
        chosen, place = self.chosen(), self.verticalScrollBar().value()
        self.selectionModel().blockSignals(True)
        self.entries.show_playlists(**changes)
        self.choose(chosen)
        self.selectionModel().blockSignals(False)
        self.verticalScrollBar().setValue(place)

    def choose(self, keys, scroll=False):
        picked, wanted = QItemSelection(), set(keys)
        rows = [row for row in range(len(self.entries.entries)) if self.entries.key(row) in wanted]
        for row in rows:
            picked.select(self.entries.index(row), self.entries.index(row))
        self.selectionModel().select(picked, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        if rows:
            self.selectionModel().setCurrentIndex(self.entries.index(rows[0]), QItemSelectionModel.SelectionFlag.NoUpdate)
            if scroll:
                self.scrollTo(self.entries.index(rows[0]))

    def _aim(self, event):
        index = self.indexAt(event.position().toPoint())
        kind, value = self.entries.entries[index.row()] if index.isValid() else ("", None)
        good = Drag.current and kind == "playlist" and self.can_edit(value) and value["id"] != Drag.current.key
        target = index.row() if good else None
        if target != self.target:
            self.target = target
            self.viewport().update()
        return target

    def dragEnterEvent(self, event):
        event.setAccepted(Drag.current is not None)

    def dragMoveEvent(self, event):
        super().dragMoveEvent(event)
        event.setAccepted(self._aim(event) is not None)

    def dragLeaveEvent(self, event):
        super().dragLeaveEvent(event)
        self.target = None
        self.viewport().update()

    def dropEvent(self, event):
        row = self._aim(event)
        if row is not None:
            move = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            event.setDropAction(Qt.DropAction.MoveAction if move else Qt.DropAction.CopyAction)
            event.accept()
            self.dropped.emit(Drag.current, self.entries.key(row), move)
        self.target = None
        self.setState(QAbstractItemView.State.NoState)
        self.stopAutoScroll()
        self.viewport().update()
