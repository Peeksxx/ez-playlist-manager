"""The bar at the bottom that shows and controls what Spotify is playing."""

import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QSizePolicy, QWidget

from core.songs import addable, artists, format_length, link, song_from_item
from ui.widgets import (DEVICE, HEART, HEART_FULL, MUTED, PLUS, QUEUE, REPEAT, REPEAT_ONE, SHUFFLE, SPEAKER, Elided,
                        IconButton, Menu, Picture, PlayButton, SkipButton, Slider, box, button, label, open_link, tip)

PLAYING, IDLE, AWAY, LIMITED = 15_000, 30_000, 120_000, 600_000
REPEATS = {"off": ("context", "Repeat"), "context": ("track", "Repeat is on"), "track": ("off", "Repeating this song")}


class Player(QWidget):
    like = Signal(object, bool)
    add = Signal(object, object)
    queue = Signal()
    song_changed = Signal(str)

    def __init__(self, spotify, jobs, art):
        super().__init__()
        self.spotify, self.jobs = spotify, jobs
        self.state, self.song, self.liked, self.checked = None, None, {}, ""
        self.clock = self.asked = 0.0
        self.busy = self.active = False
        self.turn = 0
        self.last_volume = 50
        self.poll_timer, self.tick_timer, self.volume_timer, self.seek_timer = (QTimer(self) for _ in range(4))
        self.poll_timer.setSingleShot(True)
        self.poll_timer.timeout.connect(self.poll)
        self.tick_timer.setInterval(500)
        self.tick_timer.timeout.connect(self.tick)
        self.volume_timer.setSingleShot(True)
        self.volume_timer.setInterval(200)
        self.volume_timer.timeout.connect(self._send_volume)
        self.seek_timer.setSingleShot(True)
        self.seek_timer.setInterval(200)
        self.seek_timer.timeout.connect(self._send_seek)
        self._build(art)
        self.show_state()

    def _build(self, art):
        self.setFixedHeight(88)
        self.cover = Picture(art, 56)
        self.title, self.artist = Elided(14, True), Elided(12, color="muted")
        self.heart = IconButton(HEART, "Save to Liked Songs", self._like, 30, 18)
        self.plus = IconButton(PLUS, "Add to a playlist", lambda: self.add.emit(self.song, self.plus), 30)
        names = QWidget()
        names.setMaximumWidth(320)
        column = box(parent=names, spacing=1)
        column.addStretch(1)
        column.addWidget(self.title)
        column.addWidget(self.artist)
        column.addStretch(1)
        left = QWidget()
        row = box(False, parent=left, spacing=8)
        row.addWidget(self.cover)
        row.addSpacing(6)
        row.addWidget(names, 1)
        row.addWidget(self.heart)
        row.addWidget(self.plus)
        row.addStretch(1)

        self.shuffle = IconButton(SHUFFLE, "Shuffle", self._shuffle, dot=True)
        self.previous = SkipButton(False, "Previous", lambda: self._do(lambda: self.spotify.skip(False)))
        self.play = PlayButton(self._toggle)
        self.next = SkipButton(True, "Next", lambda: self._do(self.spotify.skip))
        self.repeat = IconButton(REPEAT, "Repeat", self._repeat, dot=True)
        controls = box(False, spacing=14)
        controls.addStretch(1)
        for widget in (self.shuffle, self.previous, self.play, self.next, self.repeat):
            controls.addWidget(widget)
        controls.addStretch(1)
        self.elapsed, self.length = label("0:00", "small"), label("0:00", "small")
        for text, side in ((self.elapsed, Qt.AlignmentFlag.AlignRight), (self.length, Qt.AlignmentFlag.AlignLeft)):
            text.setFixedWidth(46)
            text.setAlignment(side | Qt.AlignmentFlag.AlignVCenter)
        self.seek = Slider("Position in the song", 5000)
        self.seek.valueChanged.connect(lambda value: self.elapsed.setText(format_length(value)))
        self.seek.chosen.connect(self._seek)
        track = box(False, spacing=4)
        track.addWidget(self.elapsed)
        track.addWidget(self.seek, 1)
        track.addWidget(self.length)
        center = QWidget()
        center.setMaximumWidth(660)
        column = box(parent=center, margins=(0, 10, 0, 8), spacing=2)
        column.addLayout(controls)
        column.addLayout(track)

        self.queue_button = IconButton(QUEUE, "Show the queue", self.queue.emit)
        self.device_icon = IconButton(DEVICE, "Choose where Spotify plays", self._devices)
        self.device = button("", self._devices, "link")
        self.device.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.mute = IconButton(SPEAKER, "Mute", self._mute)
        self.volume = Slider("Volume")
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(112)
        self.volume.valueChanged.connect(self._volume)
        right = QWidget()
        row = box(False, parent=right, spacing=4)
        row.addStretch(1)
        for widget in (self.queue_button, self.device_icon, self.device):
            row.addWidget(widget)
        row.addSpacing(8)
        row.addWidget(self.mute)
        row.addWidget(self.volume)
        for side in (left, right):
            side.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row = box(False, parent=self, margins=(16, 0, 16, 0), spacing=20)
        row.addWidget(left, 3)
        row.addWidget(center, 4)
        row.addWidget(right, 3)

    # Asking Spotify what is playing

    def start(self):
        self.active = True
        self.soon(300)

    def stop(self):
        self.active, self.state, self.liked, self.checked = False, None, {}, ""
        self.poll_timer.stop()
        self.show_state()

    def soon(self, delay=800):
        if self.active:
            self.poll_timer.start(max(100, int(delay)))

    def poll(self):
        if not self.active or self.busy or self.window().isMinimized():
            return
        self.busy, self.asked, turn = True, time.monotonic(), self.turn

        def done(state):
            self.busy = False
            if turn != self.turn:
                self.soon(300)
                return
            self.state, self.clock = state if state and state.get("device") else None, time.monotonic()
            self.show_state()
            self.soon(self._pause())

        def failed(error):
            self.busy = False
            pause = LIMITED if getattr(error, "reason", "") in ("QUOTA_EXCEEDED", "BUSY") else IDLE
            self.asked = time.monotonic() + pause / 1000  # The end of a song doesn't ask again before that either.
            self.soon(pause)

        self.jobs.read(self.spotify.playback, done, failed)

    def _pause(self):
        if not self.window().isActiveWindow():
            return AWAY
        if not self.state or not self.state.get("is_playing"):
            return IDLE
        left = self._length() - self._progress()
        return min(PLAYING, left + 800) if left > 0 else PLAYING

    def _length(self):
        return ((self.state or {}).get("item") or {}).get("duration_ms") or 0

    def _progress(self):
        progress = self.state.get("progress_ms") or 0
        if self.state.get("is_playing"):
            progress += int((time.monotonic() - self.clock) * 1000)
        return min(progress, self._length() or progress)

    def tick(self):
        if not self.state or not self.state.get("is_playing"):
            self.tick_timer.stop()
            return
        self._show_progress()
        if self._progress() >= self._length() and not self.busy and time.monotonic() - self.asked > 3:
            self.poll()

    # Showing it

    def _show_progress(self):
        if not self.seek.isSliderDown() and not self.seek_timer.isActive():
            self.seek.setRange(0, max(1, self._length() if self.state else 0))
            self.seek.setValue(self._progress() if self.state else 0)
            self.elapsed.setText(format_length(self.seek.value()))

    def show_state(self):
        item = (self.state or {}).get("item")
        blocked = ((self.state or {}).get("actions") or {}).get("disallows") or {}
        device = (self.state or {}).get("device") or {}
        volume = device.get("volume_percent") if device.get("supports_volume", True) else None
        playing = bool(item and self.state.get("is_playing"))
        episode = bool(item) and item.get("type") == "episode"
        song = song_from_item(item) if item else None
        if episode:
            song.update(artists=[(item.get("show") or {}).get("name") or ""], images=sorted(
                [image.get("width") or 0, image["url"]] for image in item.get("images") or [] if image.get("url")))
        self.song = song if song and addable(song["uri"]) else None
        self.title.set(song["name"] if song else "Nothing playing", link(song["uri"]) if song else "")
        self.artist.set(artists(song) if song else "Double-click a song to play it")
        self.cover.show_images(song["images"] if song else [])
        self.length.setText(format_length(self._length()))
        self.play.show_playing(playing)
        self.play.setEnabled(bool(item) and not blocked.get("pausing" if playing else "resuming"))
        self.previous.setEnabled(bool(item) and not blocked.get("skipping_prev"))
        self.next.setEnabled(bool(item) and not blocked.get("skipping_next"))
        shuffle, repeat = bool(item and self.state.get("shuffle_state")), (self.state or {}).get("repeat_state") or "off"
        self.shuffle.setEnabled(bool(item) and not blocked.get("toggling_shuffle"))
        self.shuffle.set(shuffle, text="Shuffle is on" if shuffle else "Shuffle")
        self.repeat.setEnabled(bool(item) and not blocked.get("toggling_repeat_context"))
        self.repeat.set(repeat != "off", REPEAT_ONE if repeat == "track" else REPEAT, REPEATS[repeat][1])
        self.seek.setEnabled(self._length() > 0 and not blocked.get("seeking"))
        self._show_progress()
        name = device.get("name") or ""
        self._name_device()
        self.device_icon.set(bool(name), text=f"Playing on {name}. Choose where Spotify plays" if name else
                             "Choose where Spotify plays")
        self.mute.setEnabled(volume is not None)
        self.volume.setEnabled(volume is not None)
        if not self.volume.isSliderDown() and not self.volume_timer.isActive():
            self.volume.blockSignals(True)
            self.volume.setValue(volume or 0)
            self.volume.blockSignals(False)
            self._show_mute()
        self.heart.setEnabled(bool(self.song) and not episode)
        self.plus.setEnabled(bool(self.song))
        self._show_heart()
        self.tick_timer.start() if playing else self.tick_timer.stop()
        self.song_changed.emit(song["uri"] if song else "")

    def _name_device(self):
        name = ((self.state or {}).get("device") or {}).get("name") or ""
        room = 160 if self.width() > 1200 else 80
        self.device.setText(self.device.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, room)
                            .replace("&", "&&"))
        self.device.setVisible(bool(name) and self.width() >= 1120)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._name_device()

    def _show_heart(self):
        uri = self.song["uri"] if self.song else ""
        liked = bool(self.liked.get(uri))
        self.heart.set(liked, HEART_FULL if liked else HEART,
                       "Remove from Liked Songs" if liked else "Save to Liked Songs")
        if uri != self.checked:  # Asked again for every song that starts, because it can be liked on the phone too.
            self.checked = uri
            if uri:
                self.jobs.read(lambda: self.spotify.are_liked([uri]),
                               lambda found: self.know_liked([uri], bool(found and found[0])),
                               lambda error: setattr(self, "checked", ""))

    def know_liked(self, uris, liked):
        self.liked.update(dict.fromkeys(uris, liked))
        self._show_heart()

    # Controls. The bar changes at once and Spotify is asked again shortly after.

    def _do(self, work):
        self.turn += 1
        self.show_state()

        def failed(error):
            self.jobs.failed(error)
            self.soon(400)

        self.jobs.read(work, lambda _: self.soon(), failed)

    def play_songs(self, body):
        self._do(lambda: self.spotify.play(body))

    def _toggle(self):
        playing = self.state.get("is_playing")
        self.state.update(progress_ms=self._progress(), is_playing=not playing)
        self.clock = time.monotonic()
        self._do(self.spotify.pause if playing else self.spotify.play)

    def _seek(self, position):
        if self.state:
            self.seek_timer.start()

    def _send_seek(self):
        if self.state:
            position = self.state["progress_ms"] = self.seek.value()
            self.clock = time.monotonic()
            self._do(lambda: self.spotify.seek(position))

    def _shuffle(self):
        on = self.state["shuffle_state"] = not self.state.get("shuffle_state")
        self._do(lambda: self.spotify.shuffle(on))

    def _repeat(self):
        mode = self.state["repeat_state"] = REPEATS[self.state.get("repeat_state") or "off"][0]
        self._do(lambda: self.spotify.repeat(mode))

    def _show_mute(self):
        silent = self.volume.value() == 0
        self.mute.set(glyph=MUTED if silent else SPEAKER, text="Unmute" if silent else "Mute")

    def _volume(self, volume):
        self._show_mute()
        if self.state:
            self.state["device"]["volume_percent"] = volume
            self.volume_timer.start()

    def _send_volume(self):
        volume = self.volume.value()
        self._do(lambda: self.spotify.volume(volume))

    def _mute(self):
        volume = self.volume.value()
        self.last_volume = volume or self.last_volume
        self.volume.setValue(0 if volume else self.last_volume)

    def _like(self):
        self.like.emit(self.song, not self.liked.get(self.song["uri"]))

    def _devices(self):
        playing = bool((self.state or {}).get("is_playing"))

        def show(devices):
            menu = Menu(self)
            for device in devices:
                menu.add(device.get("name") or "Unknown device",
                         lambda pick=device["id"]: self._do(lambda: self.spotify.transfer(pick, playing)),
                         bool(device.get("is_active")), bool(device.get("id")) and not device.get("is_restricted"))
            if not devices:
                menu.add("No devices found. Open Spotify on a phone, computer or speaker.", enabled=False)
            menu.addSeparator()
            menu.add("Open Spotify", lambda: open_link("spotify:"))
            menu.show_at(self.device_icon, above=True)

        self.jobs.read(self.spotify.devices, show)
