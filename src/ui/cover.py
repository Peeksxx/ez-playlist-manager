"""The cover editor: a design, a background or photo, text and a shape."""

import base64
import math
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QColor, QFont, QImage, QImageReader, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPolygonF)
from PySide6.QtWidgets import (QAbstractButton, QFileDialog, QGridLayout, QLineEdit, QStackedWidget, QTabBar,
                               QWidget)

from ui.dialogs import Dialog
from ui.theme import theme
from ui.widgets import Choice, Slider, box, button, label, line, set_kind, tip

SIDE = 640
UPLOAD_LIMIT = 256 * 1024
FONTS = [("Bold", "Segoe UI", 900), ("Light", "Segoe UI", 300), ("Serif", "Georgia", 700), ("Poster", "Impact", 400),
         ("Handwritten", "Segoe Print", 700), ("Typewriter", "Consolas", 700)]
COLORS = ["#1c1c1e", "#f4f1ea", "#d1495b", "#edae49", "#00798c", "#30638e", "#003d5b", "#6a994e", "#bc4b51", "#8d6a9f"]
GRADIENTS = [("#ff7e5f", "#feb47b"), ("#2193b0", "#6dd5ed"), ("#134e5e", "#71b280"), ("#355c7d", "#c06c84"),
             ("#f7971e", "#ffd200"), ("#0f2027", "#2c5364"), ("#ee9ca7", "#ffdde1"), ("#cb2d3e", "#ef473a")]
INKS = ["#ffffff", "#1c1c1e", "#f4f1ea", "#edae49", "#d1495b", "#6dd5ed"]
SHAPES = ["None", "Circle", "Ring", "Arch", "Stripes", "Dots", "Waves", "Frame"]
KEYS = ("background", "font", "size", "color", "vertical", "side", "shape")
DESIGNS = [dict(zip(KEYS, values)) for values in (
    (("#d1495b",), 3, 120, "#ffffff", "Bottom", "Left", "None"),
    (GRADIENTS[0], 0, 96, "#ffffff", "Bottom", "Left", "Circle"),
    (("#f4f1ea",), 1, 72, "#1c1c1e", "Middle", "Center", "Frame"),
    (GRADIENTS[5], 2, 84, "#ffffff", "Bottom", "Left", "Dots"),
    (GRADIENTS[1], 0, 88, "#ffffff", "Bottom", "Center", "Waves"),
    (("#edae49",), 4, 80, "#1c1c1e", "Top", "Left", "Stripes"),
    (("#003d5b",), 5, 72, "#edae49", "Top", "Right", "Arch"),
    (("#1c1c1e",), 0, 100, "#ffffff", "Bottom", "Left", "Ring"))]
SIDES = {"Left": Qt.AlignmentFlag.AlignLeft, "Center": Qt.AlignmentFlag.AlignHCenter, "Right": Qt.AlignmentFlag.AlignRight}
VERTICALS = {"Top": Qt.AlignmentFlag.AlignTop, "Middle": Qt.AlignmentFlag.AlignVCenter,
             "Bottom": Qt.AlignmentFlag.AlignBottom}


def to_jpeg(image):
    """The largest JPEG of a cover that Spotify accepts."""
    for quality in range(92, 4, -6):
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "JPEG", quality)
        data = bytes(buffer.data())
        if len(base64.b64encode(data)) < UPLOAD_LIMIT:
            return data
    raise ValueError("That cover is too detailed for Spotify's 256 KB limit.")


def fill(painter, rect, colors):
    if len(colors) == 1:
        painter.fillRect(rect, QColor(colors[0]))
        return
    blend = QLinearGradient(rect.topLeft(), rect.bottomRight())
    blend.setColorAt(0, QColor(colors[0]))
    blend.setColorAt(1, QColor(colors[1]))
    painter.fillRect(rect, blend)


def photo_scale(photo, zoom):
    return SIDE / max(1, min(photo.width(), photo.height())) * zoom / 100


def clamp(photo, zoom, pan):
    """Keep a dragged photo covering the whole square."""
    scale = photo_scale(photo, zoom)
    x, y = (max(0.0, (length * scale - SIDE) / 2) for length in (photo.width(), photo.height()))
    return QPointF(max(-x, min(x, pan.x())), max(-y, min(y, pan.y())))


def draw_shape(painter, shape, color):
    soft, firm = QColor(color), QColor(color)
    soft.setAlpha(42 if shape == "Stripes" else 70)
    firm.setAlpha(130)
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(soft)
    if shape == "Circle":
        painter.drawEllipse(QPointF(SIDE * .72, SIDE * .28), SIDE * .22, SIDE * .22)
    elif shape == "Arch":
        painter.drawEllipse(QPointF(SIDE / 2, SIDE), SIDE * .4, SIDE * .4)
    elif shape == "Stripes":
        for x in range(0, SIDE * 2, 110):
            painter.drawPolygon(QPolygonF([QPointF(x, 0), QPointF(x + 44, 0), QPointF(x + 44 - SIDE, SIDE),
                                           QPointF(x - SIDE, SIDE)]))
    elif shape == "Dots":
        for x in range(SIDE // 2 + 40, SIDE, 56):
            for y in range(40, SIDE // 2, 56):
                painter.drawEllipse(QPointF(x, y), 7, 7)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    if shape == "Ring":
        painter.setPen(QPen(firm, 16))
        painter.drawEllipse(QPointF(SIDE * .66, SIDE * .36), SIDE * .26, SIDE * .26)
    elif shape == "Waves":
        painter.setPen(QPen(firm, 10, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for row in range(3):
            base, wave = SIDE * (.14 + row * .08), QPainterPath()
            wave.moveTo(-20, base)
            for x in range(-20, SIDE + 40, 16):
                wave.lineTo(x, base + math.sin(x / 46) * 14)
            painter.drawPath(wave)
    elif shape == "Frame":
        painter.setPen(QPen(firm, 6))
        painter.drawRect(QRectF(30, 30, SIDE - 60, SIDE - 60))
    painter.restore()


def render(state, pixels=SIDE):
    image = QImage(pixels, pixels, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.black)
    painter = QPainter(image)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
                           | QPainter.RenderHint.TextAntialiasing)
    painter.scale(pixels / SIDE, pixels / SIDE)
    whole = QRectF(0, 0, SIDE, SIDE)
    fill(painter, whole, state["background"])
    photo = state.get("photo")
    if photo:
        scale, pan = photo_scale(photo, state["zoom"]), state["pan"]
        width, height = photo.width() * scale, photo.height() * scale
        painter.drawImage(QRectF((SIDE - width) / 2 + pan.x(), (SIDE - height) / 2 + pan.y(), width, height), photo)
        painter.fillRect(whole, QColor(0, 0, 0, round(state["darken"] * 2.2)))
    draw_shape(painter, state["shape"], state["color"])
    text = state["text"].strip()
    if text:
        flags = SIDES[state["side"]].value | VERTICALS[state["vertical"]].value | Qt.TextFlag.TextWordWrap.value
        room, size = QRectF(48, 48, SIDE - 96, SIDE - 96), state["size"]
        _, family, weight = FONTS[state["font"]]
        while True:
            face = QFont(family)
            face.setWeight(QFont.Weight(weight))
            face.setPixelSize(size)
            painter.setFont(face)
            used = painter.boundingRect(room, flags, text)
            if size <= 24 or used.width() <= room.width() + 1 and used.height() <= room.height() + 1:
                break
            size -= 4
        if photo:
            painter.setPen(QColor(0, 0, 0, 120))
            painter.drawText(room.translated(0, 3), flags, text)
        painter.setPen(QColor(state["color"]))
        painter.drawText(room, flags, text)
    painter.end()
    return image


class Swatch(QAbstractButton):
    def __init__(self, paint, text, size, chosen, run):
        super().__init__()
        self.paint, self.chosen = paint, chosen
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        tip(self, text)
        self.clicked.connect(lambda _=False: run())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        inner = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        self.paint(painter, inner)
        painter.setPen(QPen(theme.strong, 1))
        painter.drawRect(inner.adjusted(.5, .5, -.5, -.5))
        if self.chosen() or self.hasFocus():
            painter.setPen(QPen(theme.accent, 2, Qt.PenStyle.SolidLine if self.chosen() else Qt.PenStyle.DotLine))
            painter.drawRect(QRectF(self.rect()).adjusted(1, 1, -1, -1))


class Preview(QWidget):
    dragged = Signal(QPointF)

    def __init__(self):
        super().__init__()
        self.setFixedSize(300, 300)
        self.setAccessibleName("Cover preview")
        self.image, self.last, self.movable = QImage(), None, False

    def paintEvent(self, event):
        QPainter(self).drawImage(self.rect(), self.image)

    def mousePressEvent(self, event):
        self.last = event.position() if self.movable else None

    def mouseMoveEvent(self, event):
        if self.last is not None:
            self.dragged.emit((event.position() - self.last) * (SIDE / self.width()))
            self.last = event.position()

    def mouseReleaseEvent(self, event):
        self.last = None


class CoverDialog(Dialog):
    def __init__(self, parent, name):
        super().__init__(parent, "Make a cover", "Save cover", 780)
        self.state = dict(DESIGNS[1], text=name, photo=None, zoom=100, pan=QPointF(), darken=30)
        self.preview = Preview()
        self.preview.dragged.connect(self._pan)
        self.hint = label("Drag the photo to move it.", "small")
        left = box(spacing=8)
        left.addWidget(self.preview)
        left.addWidget(self.hint)
        left.addStretch(1)
        self.tabs, self.pages = QTabBar(), QStackedWidget()
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(False)
        for text, page in (("Designs", self._designs()), ("Background", self._background()), ("Text", self._text()),
                           ("Shape", self._shapes())):
            self.tabs.addTab(text)
            self.pages.addWidget(page)
        self.tabs.currentChanged.connect(self.pages.setCurrentIndex)
        right = box(spacing=0)
        right.addWidget(self.tabs)
        right.addWidget(line())
        right.addSpacing(14)
        right.addWidget(self.pages, 1)
        row = box(False, spacing=28)
        row.addLayout(left)
        row.addLayout(right, 1)
        self.body.addLayout(row)
        self.refresh()

    def _page(self):
        page = QWidget()
        column = box(parent=page, spacing=8)
        return page, column

    def _grid(self, column, count, items, size, paint, key, name):
        grid = QGridLayout()
        grid.setSpacing(4)
        grid.setColumnStretch(count, 1)
        for number, item in enumerate(items):
            grid.addWidget(Swatch(lambda painter, rect, item=item: paint(painter, rect, item), name(item, number), size,
                                  lambda item=item: self.state[key] == item, lambda item=item: self.change(key, item)),
                           number // count, number % count)
        column.addLayout(grid)

    def _designs(self):
        page, column = self._page()
        column.addWidget(label("Start from a design, then change what you like.", "muted"))
        grid = QGridLayout()
        grid.setSpacing(6)
        grid.setColumnStretch(4, 1)
        for number, design in enumerate(DESIGNS):
            picture = render(dict(design, text="Aa"), 176)
            grid.addWidget(Swatch(lambda painter, rect, picture=picture: painter.drawImage(rect, picture),
                                  f"Design {number + 1}", 88,
                                  lambda design=design: all(self.state[key] == design[key] for key in design),
                                  lambda design=design: (self.state.update(design), self.refresh())),
                           number // 4, number % 4)
        column.addLayout(grid)
        column.addStretch(1)
        return page

    def _background(self):
        page, column = self._page()
        column.addWidget(label("Color", "small"))
        self._grid(column, 9, [(color,) for color in COLORS] + GRADIENTS, 38, fill, "background",
                   lambda item, number: " to ".join(item))
        column.addSpacing(8)
        column.addWidget(label("Photo", "small"))
        self.drop_photo = button("Remove photo", lambda: self.change("photo", None))
        row = box(False, spacing=8)
        row.addWidget(button("Choose a photo...", self._photo))
        row.addWidget(self.drop_photo)
        row.addStretch(1)
        column.addLayout(row)
        self.problem = label("", "danger", True)
        self.problem.hide()
        column.addWidget(self.problem)
        self.zoom = self._slider(column, "Zoom", 100, 300, "zoom")
        self.darken = self._slider(column, "Darken", 0, 80, "darken")
        column.addStretch(1)
        return page

    def _slider(self, column, name, low, high, key):
        slider = Slider(name)
        slider.setRange(low, high)
        slider.setValue(self.state[key])
        slider.valueChanged.connect(lambda value: self.change(key, value))
        text = label(name)
        text.setFixedWidth(64)
        row = box(False, spacing=8)
        row.addWidget(text)
        row.addWidget(slider, 1)
        column.addLayout(row)
        return slider

    def _choice(self, column, name, items, key, by_number=False):
        choice = Choice(name, items)
        choice.currentIndexChanged.connect(lambda number: self.change(key, number if by_number else items[number]))
        text = label(name)
        text.setFixedWidth(64)
        row = box(False, spacing=8)
        row.addWidget(text)
        row.addWidget(choice, 1)
        column.addLayout(row)
        return choice

    def _text(self):
        page, column = self._page()
        words = QLineEdit(self.state["text"])
        words.setPlaceholderText("No text")
        words.setAccessibleName("Text on the cover")
        words.textChanged.connect(lambda text: self.change("text", text))
        column.addWidget(words)
        self.face = self._choice(column, "Font", [name for name, _, _ in FONTS], "font", True)
        self.size = self._slider(column, "Size", 40, 160, "size")
        self.vertical = self._choice(column, "Position", list(VERTICALS), "vertical")
        self.side = self._choice(column, "Align", list(SIDES), "side")
        column.addSpacing(6)
        self._grid(column, 9, INKS, 38, lambda painter, rect, color: painter.fillRect(rect, QColor(color)), "color",
                   lambda item, number: f"Text color {item}")
        column.addStretch(1)
        return page

    def _shapes(self):
        page, column = self._page()
        column.addWidget(label("Shapes use the color of the text.", "muted"))
        self._grid(column, 4, SHAPES, 88,
                   lambda painter, rect, shape: painter.drawImage(rect, render(dict(self.state, text="", shape=shape), 176)),
                   "shape", lambda item, number: item)
        column.addStretch(1)
        return page

    def _photo(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a photo", str(Path.home() / "Pictures"),
                                              "Images (*.jpg *.jpeg *.png *.webp *.bmp)")
        if not path:
            return
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        photo = reader.read()
        self.problem.setVisible(photo.isNull())
        if photo.isNull():
            self.problem.setText("That file can't be opened as a photo.")
            return
        side = min(photo.width(), photo.height())
        if side > 1600:
            photo = photo.scaled(photo.width() * 1600 // side, photo.height() * 1600 // side,
                                 mode=Qt.TransformationMode.SmoothTransformation)
        self.state.update(photo=photo, zoom=100, pan=QPointF())
        self.refresh()

    def _pan(self, delta):
        self.change("pan", self.state["pan"] + delta)

    def change(self, key, value):
        if self.state[key] == value:
            return
        self.state[key] = value
        if self.state["photo"]:
            self.state["pan"] = clamp(self.state["photo"], self.state["zoom"], self.state["pan"])
        self.refresh()

    def refresh(self):
        state, photo = self.state, bool(self.state["photo"])
        for widget in (self.drop_photo, self.zoom, self.darken):
            widget.setEnabled(photo)
        self.hint.setVisible(photo)
        self.preview.movable = photo
        self.preview.setCursor(Qt.CursorShape.SizeAllCursor if photo else Qt.CursorShape.ArrowCursor)
        for slider, key in ((self.zoom, "zoom"), (self.size, "size")):
            slider.setValue(state[key])
        self.face.setCurrentIndex(state["font"])
        self.vertical.setCurrentText(state["vertical"])
        self.side.setCurrentText(state["side"])
        self.preview.image = render(state, round(300 * self.devicePixelRatioF()))
        self.preview.update()
        for swatch in self.findChildren(Swatch):
            swatch.update()

    def jpeg(self):
        return to_jpeg(render(self.state))

    def accept(self):
        try:
            self.result_jpeg = self.jpeg()
        except ValueError as error:
            set_kind(self.hint, "danger")
            self.hint.setText(str(error))
            self.hint.show()
            return
        super().accept()
