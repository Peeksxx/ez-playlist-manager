"""Small widgets, background jobs and cover art that the rest of the window is built from."""

import hashlib
import html
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, QPointF, QRect, QRectF, QSize, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QImage, QPainter, QPainterPath, QPen, QPixmap, QPixmapCache, QPolygonF
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QAbstractButton, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QSizePolicy,
                               QSlider, QVBoxLayout, QWidget)

from core.songs import pick_image
from core.spotify import SpotifyError
from core.store import patiently, write_atomic
from ui.theme import font, glyphs, theme

HEART, HEART_FULL, PLUS, SEARCH, CHEVRON, CLOSE = "\ueb51", "\ueb52", "\ue710", "\ue721", "\ue70d", "\ue711"
SHUFFLE, REPEAT, REPEAT_ONE, QUEUE, SPEAKER, MUTED = "\ue8b1", "\ue8ee", "\ue8ed", "\ue8fd", "\ue767", "\ue74f"
DEVICE, CHART, CLOCK, NOTE = "\ue7f5", "\ue9d9", "\ue81c", "\ue8d6"
RETRY_ART = 60


class Background(QObject):
    """Runs work on another thread and hands the result back to the window's own thread."""
    finished = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.finished.connect(self._deliver)

    def run(self, pool, work, done, failed):
        def task():
            try:
                callback, value = done, work()
            except Exception as error:
                if not isinstance(error, SpotifyError):
                    traceback.print_exc()
                callback, value = failed, error
            if callback:
                self.finished.emit(callback, value)

        pool.submit(task)

    @Slot(object, object)
    def _deliver(self, callback, value):
        callback(value)


class Jobs(Background):
    """Reads run side by side. Changes run one after another, in the order they were made."""

    def __init__(self, failed):
        super().__init__()
        self.failed, self.writing = failed, 0
        self.reader, self.writer = ThreadPoolExecutor(5, "ui"), ThreadPoolExecutor(1, "write")

    def read(self, work, done=None, failed=None):
        self.run(self.reader, work, done, failed or self.failed)

    def write(self, work, done=None, failed=None):
        self.writing += 1

        def settle(callback):
            def finish(value):
                self.writing -= 1
                callback(value)
            return finish

        self.run(self.writer, work, settle(done or (lambda _: None)), settle(failed or self.failed))


class Art(Background):
    """Cover art, kept on disk and in memory. A cover that isn't there yet is loaded and announced with `ready`."""
    ready = Signal()

    def __init__(self, spotify, store):
        super().__init__()
        self.spotify, self.folder = spotify, store.art
        self.pool = ThreadPoolExecutor(3, "art")
        self.waiting, self.broken = set(), {}
        QPixmapCache.setCacheLimit(64 * 1024)
        self.pool.submit(self._prune)

    def _prune(self, keep=3000):
        files = sorted(self.folder.glob("*.img"), key=lambda file: file.stat().st_mtime, reverse=True)
        for file in files[keep:]:
            file.unlink(missing_ok=True)

    def get(self, images, size, ratio):
        pixels = round(size * ratio)
        url = pick_image(images, pixels)
        if not url:
            return None
        key = f"{url}|{pixels}"
        found = QPixmapCache.find(key)
        if found and not found.isNull():
            return found
        if key not in self.waiting and self.broken.get(key, 0) < time.monotonic():
            self.waiting.add(key)
            self.run(self.pool, lambda: self._load(url, pixels), lambda image: self._loaded(key, image, ratio),
                     lambda error: self._failed(key))
        return None

    def _load(self, url, pixels):
        path = self.folder / f"{hashlib.sha1(url.encode()).hexdigest()}.img"
        try:
            data = patiently(path.read_bytes)
        except OSError:
            data = self.spotify.image(url)
            write_atomic(path, data)
        image = QImage.fromData(data)
        if image.isNull():
            path.unlink(missing_ok=True)
            raise SpotifyError("That cover can't be read.")
        side = min(image.width(), image.height())
        image = image.copy((image.width() - side) // 2, (image.height() - side) // 2, side, side)
        return image.scaled(pixels, pixels, mode=Qt.TransformationMode.SmoothTransformation)

    def _loaded(self, key, image, ratio):
        self.waiting.discard(key)
        pixmap = QPixmap.fromImage(image)
        pixmap.setDevicePixelRatio(ratio)
        QPixmapCache.insert(key, pixmap)
        self.ready.emit()

    def _failed(self, key):
        self.waiting.discard(key)
        self.broken[key] = time.monotonic() + RETRY_ART


def draw_art(painter, rect, pixmap, glyph=NOTE):
    """A cover with slightly rounded corners, or a plain tile with a glyph while there is none."""
    painter.save()
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    path = QPainterPath()
    path.addRoundedRect(QRectF(rect), 2, 2)
    painter.setClipPath(path)
    if pixmap:
        painter.drawPixmap(rect, pixmap)
    else:
        painter.fillRect(rect, theme.border if theme.dark else theme.panel)
        painter.setFont(glyphs(max(12, rect.height() * 2 // 5)))
        painter.setPen(theme.faint)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, glyph)
    painter.restore()


def tip(widget, text, name=True):
    """A tooltip that never treats a song title as HTML, and the same text for screen readers."""
    widget.setToolTip(html.escape(text, False) if "<" in text or "&" in text else text)
    if name:
        widget.setAccessibleName(text)
    return widget


def open_link(address):
    if address:
        QDesktopServices.openUrl(QUrl(address))


def label(text="", kind="", wrap=False):
    made = QLabel(text)
    made.setTextFormat(Qt.TextFormat.PlainText)
    made.setProperty("kind", kind)
    made.setWordWrap(wrap)
    return made


def set_kind(widget, kind):
    if widget.property("kind") != kind:
        widget.setProperty("kind", kind)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def button(text, run=None, kind=""):
    made = QPushButton(text)
    made.setProperty("kind", kind)
    made.setCursor(Qt.CursorShape.PointingHandCursor)
    made.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    made.setAutoDefault(False)
    made.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    if run:
        made.clicked.connect(lambda _=False: run())
    return made


def line(vertical=False):
    made = QFrame()
    made.setProperty("kind", "line")
    made.setFixedWidth(1) if vertical else made.setFixedHeight(1)
    return made


def box(vertical=True, margins=(0, 0, 0, 0), spacing=0, parent=None):
    made = (QVBoxLayout if vertical else QHBoxLayout)(*([parent] if parent else []))
    made.setContentsMargins(*margins)
    made.setSpacing(spacing)
    return made


class Menu(QMenu):
    """A menu whose entries are shown as they are, so an & in a playlist name stays an &."""

    def add(self, text, run=None, checked=None, enabled=True):
        action = self.addAction(text.replace("&", "&&"))
        if run:
            action.triggered.connect(lambda _=False: run())
        if checked is not None:
            action.setCheckable(True)
            action.setChecked(checked)
        action.setEnabled(enabled)
        return action

    def sub(self, text):
        menu = Menu(text.replace("&", "&&"), self)
        self.addMenu(menu)
        return menu

    def show_at(self, widget, above=False):
        corner = widget.rect().topLeft() if above else widget.rect().bottomLeft()
        place = widget.mapToGlobal(corner)
        if above:
            place.setY(place.y() - self.sizeHint().height() - 4)
        else:
            place.setY(place.y() + 3)
        self.exec(place)
        self.deleteLater()


class SearchField(QLineEdit):
    def __init__(self, hint):
        super().__init__()
        self.setPlaceholderText(hint)
        self.setAccessibleName(hint)
        self.setClearButtonEnabled(True)
        self.setTextMargins(20, 0, 0, 0)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setFont(glyphs(13))
        painter.setPen(theme.muted)
        painter.drawText(QRect(10, 0, 16, self.height()), Qt.AlignmentFlag.AlignVCenter, SEARCH)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.text():
            self.clear()
            return
        super().keyPressEvent(event)


class Choice(QComboBox):
    """A drop-down list with the arrow drawn like the other icons."""

    def __init__(self, name="", items=()):
        super().__init__()
        self.setAccessibleName(name)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(16)
        self.addItems(items)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setFont(glyphs(10))
        painter.setPen(theme.muted if self.isEnabled() else theme.faint)
        painter.drawText(self.rect().adjusted(0, 0, -10, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                         CHEVRON)

    def wheelEvent(self, event):
        """Scrolling a list of choices must not change the ones it passes."""
        event.ignore()


class Elided(QLabel):
    """One line of text that is cut with dots when there is no room. With a link it can be clicked."""

    def __init__(self, pixels=13, strong=False, color="text"):
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setFont(font(pixels, strong))
        self.setMinimumWidth(20)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.color, self.link, self.hovered = color, "", False

    def set(self, text, link=""):
        self.setText(text)
        self.link = link
        self.setCursor(Qt.CursorShape.PointingHandCursor if link else Qt.CursorShape.ArrowCursor)
        self._name_cut()

    def enterEvent(self, event):
        self.hovered = True
        self.update()

    def leaveEvent(self, event):
        self.hovered = False
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            open_link(self.link)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._name_cut()

    def _name_cut(self):
        """The whole text is the tooltip when it doesn't fit."""
        cut = self.fontMetrics().horizontalAdvance(self.text()) > self.width()
        tip(self, self.text() if cut else "", name=False)

    def paintEvent(self, event):
        painter = QPainter(self)
        used = self.font()
        used.setUnderline(bool(self.link) and self.hovered)
        painter.setFont(used)
        painter.setPen(getattr(theme, self.color))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                         self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width()))


class Picture(QWidget):
    """A square cover that loads itself."""

    def __init__(self, art, size):
        super().__init__()
        self.art, self.images, self.glyph = art, [], NOTE
        self.setFixedSize(size, size)
        art.ready.connect(self.update)

    def show_images(self, images, glyph=NOTE):
        self.images, self.glyph = images, glyph
        self.update()

    def paintEvent(self, event):
        draw_art(QPainter(self), self.rect(), self.art.get(self.images, self.width(), self.devicePixelRatioF()),
                 self.glyph)


class IconButton(QAbstractButton):
    """A flat glyph. `on` colors it, and `dot` adds the small dot Spotify puts under active player buttons."""

    def __init__(self, glyph, text, run=None, size=32, pixels=16, dot=False):
        super().__init__()
        self.glyph, self.pixels, self.dot, self.on = glyph, pixels, dot, False
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        tip(self, text)
        if run:
            self.clicked.connect(lambda _=False: run())

    def set(self, on=None, glyph=None, text=None):
        self.on = self.on if on is None else on
        self.glyph = glyph or self.glyph
        if text:
            tip(self, text)
        self.update()

    def ink(self):
        if not self.isEnabled():
            return theme.faint
        return theme.accent if self.on else theme.text if self.underMouse() else theme.muted

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.ink())
        self.draw(painter)
        if self.on and self.dot:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self.ink())
            painter.drawEllipse(QPointF(self.width() / 2, self.height() - 3), 2, 2)
        if self.hasFocus():
            painter.setPen(QPen(theme.accent, 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 3, 3)

    def draw(self, painter):
        painter.setPen(self.ink())
        painter.setFont(glyphs(self.pixels))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.glyph)


class SkipButton(IconButton):
    def __init__(self, forward, text, run):
        super().__init__("", text, run)
        self.forward = forward

    def draw(self, painter):
        painter.translate(self.width() / 2, self.height() / 2)
        painter.scale(1 if self.forward else -1, 1)
        painter.drawRoundedRect(QRectF(4.6, -6.5, 2.2, 13), .6, .6)
        painter.setPen(QPen(self.ink(), 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPolygon(QPolygonF([QPointF(-6, -6), QPointF(3.4, 0), QPointF(-6, 6)]))


class PlayButton(IconButton):
    def __init__(self, run):
        super().__init__("", "Play", run, 36)
        self.playing = False

    def show_playing(self, playing):
        self.playing = playing
        self.set(text="Pause" if playing else "Play")

    def draw(self, painter):
        painter.setBrush(theme.text if self.isEnabled() else theme.strong)
        painter.drawEllipse(QRectF(self.rect()).adjusted(1, 1, -1, -1))
        painter.translate(self.width() / 2, self.height() / 2)
        painter.setBrush(theme.ground)
        if self.playing:
            painter.drawRect(QRectF(-5.4, -6.5, 3.8, 13))
            painter.drawRect(QRectF(1.6, -6.5, 3.8, 13))
        else:
            painter.setPen(QPen(theme.ground, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawPolygon(QPolygonF([QPointF(-4, -6), QPointF(6, 0), QPointF(-4, 6)]))


class Slider(QSlider):
    """A thin line with a knob that shows up when it can be grabbed. `chosen` fires when a new value is settled."""
    chosen = Signal(int)

    def __init__(self, name, step=5):
        super().__init__(Qt.Orientation.Horizontal)
        self.setAccessibleName(name)
        self.setFixedHeight(20)
        self.setSingleStep(step)
        self.setPageStep(step * 2)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.turned = 0

    def _at(self, event):
        spread = max(1, self.width() - 12)
        share = min(1.0, max(0.0, (event.position().x() - 6) / spread))
        self.setValue(round(self.minimum() + share * (self.maximum() - self.minimum())))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setSliderDown(True)
            self._at(event)

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self._at(event)

    def mouseReleaseEvent(self, event):
        if self.isSliderDown():
            self.setSliderDown(False)
            self.chosen.emit(self.value())

    def keyPressEvent(self, event):
        before = self.value()
        super().keyPressEvent(event)
        if self.value() != before:
            self.chosen.emit(self.value())

    def wheelEvent(self, event):
        self.turned += event.angleDelta().y()  # A touchpad sends many small parts of a step.
        steps = int(self.turned / 120)
        self.turned -= steps * 120
        if steps and self.isEnabled():
            self.setValue(self.value() + steps * self.singleStep())
            self.chosen.emit(self.value())
        event.accept()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        busy = self.isEnabled() and (self.underMouse() or self.isSliderDown() or self.hasFocus())
        middle, spread = self.height() / 2, self.width() - 12
        share = (self.value() - self.minimum()) / max(1, self.maximum() - self.minimum())
        painter.setBrush(theme.strong)
        painter.drawRoundedRect(QRectF(6, middle - 2, spread, 4), 2, 2)
        painter.setBrush(theme.accent if busy else theme.text if self.isEnabled() else theme.strong)
        painter.drawRoundedRect(QRectF(6, middle - 2, spread * share, 4), 2, 2)
        if busy:
            painter.setBrush(theme.text)
            painter.drawEllipse(QPointF(6 + spread * share, middle), 6, 6)


class Callout(QWidget):
    """A strip with a message at the top of the window that stays until it is closed or solved."""

    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.text = label(wrap=True)
        self.action = button("", lambda: self.run())
        self.close_button = IconButton(CLOSE, "Close this message", self.hide, 26, 10)
        self.run = lambda: None
        row = box(False, (16, 7, 10, 7), 10, self)
        row.addWidget(self.text, 1)
        row.addWidget(self.action)
        row.addWidget(self.close_button)
        self.hide()

    def say(self, text, kind="error", action="", run=None, closable=True):
        set_kind(self, kind)
        self.text.setText(text)
        self.setAccessibleName(text)
        self.run = run or (lambda: None)
        self.action.setText(action)
        self.action.setVisible(bool(action))
        self.close_button.setVisible(closable)
        self.show()


class LogoView(QWidget):
    """The app's logo, recolored for the dark theme."""

    def __init__(self, path, height):
        super().__init__()
        self.source = path.read_text("utf-8")
        self.renderer = QSvgRenderer(self)
        theme.changed.connect(self.recolor)
        self.recolor()
        size = self.renderer.defaultSize()
        self.setFixedSize(QSize(round(size.width() * height / size.height()), height))
        self.setAccessibleName("EZ-Playlist-Manager")

    def recolor(self):
        self.renderer.load(self.source.replace("#1d72e8", theme.accent.name()).encode())
        self.update()

    def paintEvent(self, event):
        self.renderer.render(QPainter(self), QRectF(self.rect()))
