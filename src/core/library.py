"""The user's playlists and songs, and every change the app makes to them.

The window and the AI tools both go through this module, so a change is always made the same way: work out the
requests, send them, check that the playlist holds what it should, and remember how to undo it. When Spotify
refuses a change halfway, it is put back. When Spotify can't be reached halfway, it is finished later.
"""

import itertools
import threading
import time
from collections import Counter, OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from core.songs import (LIKED, RECENT, TOP, addable, apply_step, arrange, chunks, is_match, now_stamp, plan_edit, plural,
                        playlist_from_api, quoted, song_from_item, uris)
from core.spotify import LIBRARY_BATCH, LIBRARY_PAGE, PAGE, SpotifyError

UNDO_DEPTH = 20
LISTS_IN_MEMORY = 16
SETTLE = 10
UNREACHABLE = {"OFFLINE", "BUSY", "AUTH", "SERVER", "QUOTA_EXCEEDED"}

CHANGED = "This playlist was changed somewhere else, so it was loaded again. Check it and try again."
LOCAL = ("Spotify doesn't let other apps add or remove local files or unavailable songs. Do that in the Spotify "
         "app.")
VIEW_ONLY = "Spotify doesn't share the songs of this playlist with other apps."
FINISH_LATER = "The change is half made. It will be finished when Spotify can be reached again."
RESTORE_LATER = "The change is half made and couldn't be put back yet. The app will try again."
NOT_MADE = "The new playlist couldn't be filled, so the app deletes it again. Try again later."


@dataclass
class Undo:
    label: str
    lists: list = field(default_factory=list)
    songs: list = field(default_factory=list)
    action: object = None
    made: list = field(default_factory=list)
    id: int = 0


def walk(start, end):
    """Every list of URIs a playlist passes through on its way from `start` to `end`."""
    yield start
    for step in plan_edit(start, end):
        start = apply_step(start, step)
        yield start


class Library:
    def __init__(self, spotify, store):
        self.spotify, self.store = spotify, store
        self.lock = threading.RLock()
        self.data = threading.RLock()
        self.pool = ThreadPoolExecutor(4, "read")
        self.notify = lambda event, value=None: None
        self.ids = itertools.count(int(time.time()))
        self.reset()

    def reset(self):
        saved = self.store.load("library") or {}
        with self.data:
            self.me = saved.get("me") or {}
            self.playlists = saved.get("playlists") or []
            self.lists = OrderedDict()
            self.touched = {}
            self.replaced = {}
            self.index = {pid: (entry[0], set(entry[1]))
                          for pid, entry in ((self.store.load("index") or {}).get("lists") or {}).items()}
        self.history = []
        self.job = (self.store.load("unfinished") or {}).get("job")
        self.job_songs = []

    # Reading

    def get(self, pid):
        with self.data:
            return next((playlist for playlist in self.playlists if playlist["id"] == pid), None)

    def can_edit(self, playlist):
        return playlist["collaborative"] or playlist["owner_id"] == self.me.get("id")

    def owns(self, playlist):
        return playlist["owner_id"] == self.me.get("id")

    def _touch(self, pid):
        self.touched[pid] = time.monotonic()

    def _newer(self, pid, start):
        """True when this app changed the playlist after `start`, or so recently that Spotify may not show it yet."""
        return self.touched.get(pid, -SETTLE * 2) > start - SETTLE

    def _pages(self, fetch, size, on_page=None):
        """Read every page of a list, several at a time. `on_page(total, offset, items)` can return False to stop."""
        def items(page):
            return page.get("items") or []

        first = fetch(0)
        total = first.get("total") or len(items(first))
        pages = {0: items(first)}
        if on_page and on_page(total, 0, pages[0]) is False:
            raise SpotifyError("", "LEFT")
        waiting = {self.pool.submit(fetch, offset): offset for offset in range(size, total, size)}
        try:
            for future in as_completed(waiting):
                offset = waiting[future]
                pages[offset] = items(future.result())
                if on_page and on_page(total, offset, pages[offset]) is False:
                    raise SpotifyError("", "LEFT")
        finally:
            for future in waiting:
                future.cancel()
        return [item for offset in sorted(pages) for item in pages[offset]]

    def _songs(self, fetch, size, on_page):
        def convert(total, offset, items):
            return on_page(total, offset, [song_from_item(item) for item in items])

        return [song_from_item(item) for item in self._pages(fetch, size, on_page and convert)]

    def refresh(self):
        """Read the list of playlists. Changes this app has just made win over what Spotify still lists."""
        start, lists = time.monotonic(), self.lists
        me = self.spotify.me()
        listed = [playlist_from_api(item) for item in self._pages(self.spotify.playlists, LIBRARY_PAGE) if item]
        with self.data:
            if self.lists is not lists:
                raise SpotifyError("", "LEFT")
            self.me = {"id": me.get("id") or "", "name": me.get("display_name") or me.get("id") or ""}
            mine = {playlist["id"]: playlist for playlist in self.playlists if self._newer(playlist["id"], start)}
            found = {playlist["id"] for playlist in listed}
            self.playlists = [playlist for pid, playlist in mine.items() if pid not in found]
            self.playlists += [mine.get(playlist["id"], playlist) for playlist in listed
                               if playlist["id"] in mine or not self._newer(playlist["id"], start)]
        self._save()
        self.notify("playlists")

    def _save(self):
        with self.data:
            self.store.save("library", me=self.me, playlists=self.playlists)

    def cached(self, pid):
        """The songs of a playlist as last seen, as (snapshot, songs), without asking Spotify."""
        with self.data:
            if pid in self.lists:
                self.lists.move_to_end(pid)
                return self.lists[pid]
        saved = self.store.load(f"songs-{pid}")
        if not saved:
            return None
        with self.data:
            return self.lists.setdefault(pid, (saved["snapshot"], saved["songs"]))

    def _keep(self, pid, snapshot, songs):
        with self.data:
            self.lists[pid] = (snapshot, songs)
            self.lists.move_to_end(pid)
            while len(self.lists) > LISTS_IN_MEMORY:
                self.lists.popitem(last=False)
            self.index[pid] = (snapshot, set(uris(songs)))
            playlist = self.get(pid)
            if playlist:
                playlist.update(snapshot=snapshot, total=len(songs))
        self.store.save(f"songs-{pid}", snapshot=snapshot, songs=songs)

    def _snapshot(self, pid):
        """The version of a playlist. Waits while Spotify still shows one that this app has already replaced."""
        replaced = self.replaced.get(pid, set())
        for _ in range(SETTLE):
            snapshot = self.spotify.snapshot(pid)[0]
            if snapshot not in replaced:
                return snapshot
            time.sleep(1)
        replaced.discard(snapshot)
        return snapshot

    def songs(self, pid, on_page=None, check=True):
        """The songs of a playlist. They are only read again when the playlist changed since the last time."""
        playlist = self.get(pid)
        for _ in range(3):
            start = time.monotonic()
            snapshot = playlist["snapshot"] if playlist and not check else self._snapshot(pid)
            known = self.cached(pid)
            if known and known[0] == snapshot:
                with self.data:
                    if self.index.get(pid, ("",))[0] != snapshot:
                        self.index[pid] = (snapshot, set(uris(known[1])))
                return known[1]
            try:
                songs = self._songs(lambda offset: self.spotify.items(pid, offset), PAGE, on_page)
            except SpotifyError as error:
                if playlist and not self.can_edit(playlist) and error.reason in ("FORBIDDEN", "MISSING"):
                    raise SpotifyError(VIEW_ONLY, "VIEW_ONLY") from error
                raise
            with self.data:
                if self.touched.get(pid, 0) <= start:
                    self._keep(pid, snapshot, songs)
                    return songs
            check = True
        return songs

    def liked(self, on_page=None):
        """Liked Songs. The saved copy is reused when the count and the newest songs are still the same."""
        first = self.spotify.liked()
        newest, total = [song_from_item(item) for item in first.get("items") or []], first.get("total") or 0
        saved = self.store.load("liked")
        if saved and len(saved["songs"]) == total and uris(saved["songs"][:len(newest)]) == uris(newest):
            return saved["songs"]
        songs = self._songs(lambda offset: self.spotify.liked(offset) if offset else first, LIBRARY_PAGE, on_page)
        self.store.save("liked", songs=songs)
        return songs

    def source(self, key, time_range="short_term", on_page=None):
        """The songs behind a sidebar entry: one of the library lists, or a playlist."""
        if key == LIKED:
            return self.liked(on_page)
        if key == TOP:
            return self._songs(lambda offset: self.spotify.top(time_range, offset), LIBRARY_PAGE, on_page)
        if key == RECENT:
            return [song_from_item(item) for item in self.spotify.recent().get("items") or []]
        return self.songs(key, on_page)

    def places(self, uri):
        """The playlists known to hold a song."""
        with self.data:
            return [playlist for playlist in self.playlists
                    if uri in self.index.get(playlist["id"], ("", ()))[1]]

    def unindexed(self):
        with self.data:
            return [playlist["id"] for playlist in self.playlists if self.can_edit(playlist)
                    and self.index.get(playlist["id"], ("",))[0] != playlist["snapshot"]]

    def save_index(self):
        with self.data:
            known = {playlist["id"] for playlist in self.playlists}
            self.index = {pid: entry for pid, entry in self.index.items() if pid in known}
            lists = {pid: [snapshot, sorted(found)] for pid, (snapshot, found) in self.index.items()}
        self.store.save("index", lists=lists)

    def match(self, artist, title):
        """Search for a song by name. Returns the best result, whether it is certain, and all results."""
        artist, title = artist.replace('"', ""), title.replace('"', "")
        found = []
        for query in ([f'track:"{title}" artist:"{artist}"'] if artist else []) + [f"{artist} {title}".strip()]:
            found = [song_from_item(item) for item in self.spotify.search(query, limit=5).get("items") or [] if item]
            for song in found:
                if is_match(artist, title, song):
                    return song, True, found
        return found[0] if found else None, False, found

    # Changing the songs of playlists

    def rewrite(self, label, parts, action=None):
        """Change the songs of one or more playlists as one step that is undone as one step.

        Each part is (playlist id, expected URIs or None, new songs or a function from the songs to the new songs).
        Parts run in order, so a move puts songs in their new place before taking them out of the old one.
        """
        with self.lock:
            self.recover()
            lists, songs = self._resolve(parts)
            entry = Undo(label, lists, songs, action)
            try:
                self._commit(label, lists, songs)
            except SpotifyError as error:
                if error.reason == "UNFINISHED":
                    self._remember(entry)
                raise
            return self._remember(entry)

    def _resolve(self, parts):
        lists, songs = [], []
        for pid, expected, after in parts:
            now = self.songs(pid)
            if expected is not None and uris(now) != list(expected):
                self.notify("songs", pid)
                raise SpotifyError(CHANGED, "CHANGED")
            after = after(now) if callable(after) else after
            if uris(now) != uris(after):
                lists.append((pid, uris(now), uris(after)))
                songs += now + list(after)
        for _, before, after in lists:
            before, after = Counter(before), Counter(after)
            if not all(addable(uri) for uri in (before - after) + (after - before)):
                raise SpotifyError(LOCAL, "LOCAL")
        return lists, songs

    def _commit(self, label, lists, songs):
        self.job = {"label": label, "lists": [{"pid": pid, "goal": after, "paths": [[before, after]]}
                                              for pid, before, after in lists]}
        self.job_songs = songs
        self._save_job()
        try:
            for item in self.job["lists"]:
                self._put(item, self.lists.get(item["pid"]))
        except SpotifyError as error:
            written = [item for item in self.job["lists"] if item.get("written")]
            if not written:
                self._end_job()
                raise
            if error.reason in UNREACHABLE - {"SERVER"}:
                self._save_job()
                raise SpotifyError(f"{error} {FINISH_LATER}", "UNFINISHED") from error
            self._put_back(written, error)
            raise
        self._end_job()

    def _put_back(self, items, error):
        """Undo the written part of a failed change, last list first, so the songs of a move are never in no list."""
        for item in items:
            item["goal"] = item["paths"][0][0]
        self.job.update(lists=items[::-1], back=True)
        self._save_job()
        for item in list(self.job["lists"]):
            try:
                self._finish(item)
            except SpotifyError as failure:
                raise SpotifyError(f"{error} {RESTORE_LATER}", "RESTORING") from failure
            self.job["lists"].remove(item)
        self._end_job()

    def _save_job(self):
        self.store.save("unfinished", job=self.job)

    def _end_job(self):
        self.job, self.job_songs = None, []
        self.store.drop("unfinished")

    def recover(self, wait=True):
        """Finish a change that was cut off because Spotify couldn't be reached or the app was closed."""
        if not self.lock.acquire(wait):
            return  # A change is being made, and it finished any earlier one before it started.
        try:
            if not self.job:
                return
            label = self.job["label"]
            for item in list(self.job["lists"]):
                try:
                    if item.get("discard"):
                        self._discard(item)
                    elif not self._finish(item) and not self.job.get("back"):
                        raise SpotifyError(CHANGED, "CHANGED")
                except SpotifyError as error:
                    if error.reason in UNREACHABLE:
                        raise
                    self.notify("notice", f"Couldn't finish an earlier change ({label}). {error}")
                    if not item.get("discard"):
                        break
                self.job["lists"].remove(item)
                self._save_job()
            self._end_job()
        finally:
            self.lock.release()

    def _finish(self, item):
        """Finish one list, and return False if somebody else has changed it.

        Then only the songs that belong in it and that this change can have taken out are added back at the end.
        """
        try:
            self._put(item)
            return True
        except SpotifyError as error:
            if error.reason != "CHANGED":
                raise
        now, had = uris(self.songs(item["pid"])), item["paths"][0][0]
        states = [state for start, end in item["paths"] for state in walk(start, end)]
        lost = [uri for uri in dict.fromkeys(item["goal"])
                if uri in had and uri not in now and any(uri not in state for state in states)]
        self._put({"pid": item["pid"], "goal": now + lost, "paths": [[now, now + lost]]})
        return False

    def _on_path(self, item, now):
        return any(now == state for start, end in item["paths"] for state in walk(start, end))

    def _put(self, item, known=None):
        """Make a playlist hold exactly the URIs in item["goal"], starting from wherever it is now.

        The playlist is only touched when it holds a list that this change could have left behind. Anything else
        means that somebody changed it in the meantime.
        """
        pid, goal, sent = item["pid"], item["goal"], None
        replaced = self.replaced.setdefault(pid, set())
        for attempt in itertools.count(1):
            before = known[1] if known and attempt == 1 else self.songs(pid)
            now = uris(before)
            if now == goal:
                self.notify("songs", pid)
                return
            if not self._on_path(item, now):
                self.notify("songs", pid)
                raise SpotifyError(CHANGED, "CHANGED")
            if sent and attempt < SETTLE:
                time.sleep(1)  # Spotify accepted the change but still shows the list from before it.
                continue
            if sent:
                self._keep(pid, *sent)
                self._save()
                self.notify("songs", pid)
                return
            steps = plan_edit(now, goal)
            if [now, goal] not in item["paths"]:
                item["paths"].append([now, goal])
                self._save_job()
            try:
                snapshot = self.cached(pid)[0]
                for number, step in enumerate(steps):
                    if len(steps) > 3:
                        self.notify("progress", (number, len(steps)))
                    old, snapshot = snapshot, self._send(pid, step, snapshot)
                    replaced.add(old)
                    replaced.discard(snapshot)
                    item["written"] = True
                    self._touch(pid)
                sent = snapshot, self._stamped(before, goal, steps)
                if self.spotify.snapshot(pid) == (snapshot, len(goal)):
                    self._keep(pid, *sent)
                    if self._complete(pid):
                        self._save()
                        self.notify("songs", pid)
                        return
            except SpotifyError as error:
                item["written"] = item.get("written", False) or not error.sure
                if not error.sure and not sent:
                    replaced.add(snapshot)
                if attempt == 3 or (error.sure and not sent):
                    raise
            time.sleep(1)

    def _send(self, pid, step, snapshot):
        kind, *values = step
        if kind == "remove":
            return self.spotify.remove(pid, *values, snapshot)
        if kind == "move":
            return self.spotify.move(pid, *values, snapshot)
        position, batch = values
        return self.spotify.add(pid, batch, position)

    def _stamped(self, before, goal, steps):
        """The new songs of a playlist. Songs that were added get the date and user Spotify gives them."""
        songs = arrange(before, goal, self.job_songs)
        for step in steps:
            if step[0] == "add":
                for row in range(step[1], step[1] + len(step[2])):
                    songs[row] = {**songs[row], "added_at": now_stamp(), "added_by": self.me.get("id") or ""}
        return songs

    def _complete(self, pid):
        """Read a playlist again when songs were added by link only, so their names aren't known yet."""
        snapshot, songs = self.lists[pid]
        if any(addable(song["uri"]) and not song["duration_ms"] for song in songs):
            with self.data:
                self.touched.pop(pid, None)
                self.lists[pid] = ("", songs)
            self.songs(pid)
        return True

    # Everything else that can be changed

    def _again(self, request, *args):
        """Send a request that is safe to repeat, again if its answer got lost."""
        for attempt in range(3):
            try:
                return request(*args)
            except SpotifyError as error:
                if error.sure or attempt == 2:
                    raise
                time.sleep(1)

    def create(self, specs, label, also=()):
        """Make playlists from (name, description, public, songs), then change the playlists in `also`."""
        with self.lock:
            self.recover()
            lists, extra = self._resolve(also)
            made = []
            try:
                for name, description, public, songs in specs:
                    playlist = playlist_from_api(self.spotify.create(name, description, public))
                    made.append((playlist, uris(songs)))
                    with self.data:
                        self.playlists.insert(0, playlist)
                    self._touch(playlist["id"])
                    self._keep(playlist["id"], playlist["snapshot"], [])
                    if songs:
                        self._commit(label, [(playlist["id"], [], uris(songs))], songs)
            except SpotifyError as error:
                self.job = None
                self._throw_away(label, made)
                if error.reason == "UNFINISHED":
                    raise SpotifyError(str(error).replace(FINISH_LATER, NOT_MADE), "OFFLINE") from error
                raise
            ids = [playlist["id"] for playlist, _ in made]
            self._save()
            self.notify("playlists")
            entry = Undo(label, lists, extra, lambda: self._delete(ids),
                         [(playlist["id"], after) for playlist, after in made])
            if lists:
                try:
                    self._commit(label, lists, extra)
                except SpotifyError as error:
                    if error.reason == "UNFINISHED":
                        self._remember(entry)
                    else:
                        self._throw_away(label, made)
                    raise
            self._remember(entry)
            return [self.get(pid) for pid in ids]

    def _throw_away(self, label, made):
        """Delete new playlists of a failed change, later when that isn't possible now, after everything is put back."""
        self.job = self.job or {"label": label, "lists": []}
        self.job["lists"] += [{"pid": playlist["id"], "goal": [], "paths": [[[], after]], "discard": True}
                              for playlist, after in made]
        self._save_job()
        try:
            self.recover()
        except SpotifyError:
            pass

    def _discard(self, item):
        """Delete a playlist that couldn't be filled, unless somebody has changed it since."""
        now = uris(self.songs(item["pid"]))
        if self._on_path(item, now):
            self._delete([item["pid"]])

    def _delete(self, ids):
        for pid in list(ids):
            self._again(self.spotify.save, [f"spotify:playlist:{pid}"], False)
            with self.data:
                self.playlists = [playlist for playlist in self.playlists if playlist["id"] != pid]
                self._touch(pid)
        self._save()
        self.notify("playlists")

    def delete(self, ids):
        with self.lock:
            self.recover()
            self._present(ids)
            gone, places = [], {playlist["id"]: (row, playlist) for row, playlist in enumerate(self.playlists)}
            label = f"delete {quoted([places[pid][1]['name'] for pid in ids])}"
            try:
                for pid in ids:
                    self._delete([pid])
                    gone.append(places[pid])
            finally:
                if gone:
                    entry = self._remember(Undo(label, action=lambda: self._restore(gone)))
            return entry

    def _restore(self, gone):
        for row, playlist in sorted(gone, key=lambda entry: entry[0]):
            self._again(self.spotify.save, [f"spotify:playlist:{playlist['id']}"])
            with self.data:
                if not self.get(playlist["id"]):
                    self.playlists.insert(row, playlist)
                self._touch(playlist["id"])
        self._save()
        self.notify("playlists")

    def details(self, changes, label=None):
        """Change the name, description or privacy of playlists, from {playlist id: new values}."""
        with self.lock:
            self.recover()
            self._present(changes)
            old, entry = {}, None

            def restore():
                for pid, before in list(old.items()):
                    self._set_details(pid, before)
                    del old[pid]

            try:
                for pid, new in changes.items():
                    playlist = self.get(pid)
                    before = {key: playlist[key] for key in new if playlist[key] != new[key]}
                    if before:
                        label = label or f"edit \"{playlist['name']}\""
                        self._set_details(pid, {key: new[key] for key in before})
                        old[pid] = before
            finally:
                if old:
                    entry = self._remember(Undo(label, action=restore))
            return entry

    def _present(self, ids):
        if not all(map(self.get, ids)):
            raise SpotifyError("That playlist isn't in your library any more.", "MISSING")

    def _set_details(self, pid, values):
        self._present([pid])
        body = dict(values)
        if "description" in body:
            body["description"] = body["description"].strip() or " "
        if body.get("collaborative"):
            body["public"] = False
        before = self.spotify.snapshot(pid)[0]
        self._again(self.spotify.edit, pid, body)
        after = self.spotify.snapshot(pid)[0]
        with self.data:
            playlist = self.get(pid)
            playlist.update(values, snapshot=after)
            if body.get("collaborative"):
                playlist["public"] = False
            self._touch(pid)
            known = self.cached(pid)
        if known and known[0] == before:
            self._keep(pid, after, known[1])
        self._save()
        self.notify("playlists")

    def cover(self, pid, jpeg):
        """Upload a cover and wait for Spotify to hand out its new address."""
        with self.lock:
            self._present([pid])
            old = self.get(pid)["images"]
            self._again(self.spotify.upload_cover, pid, jpeg)
            for _ in range(5):
                time.sleep(1.5)
                images = playlist_from_api(self.spotify.playlist(pid))["images"]
                if images and images != old:
                    with self.data:
                        self.get(pid)["images"] = images
                        self._touch(pid)
                    break
            self._save()
            self.notify("playlists")

    def like(self, songs, liked=True):
        """Save songs to Liked Songs or take them out. Undo only touches the songs that really changed."""
        with self.lock:
            wanted = [uri for uri in dict.fromkeys(uris(songs)) if addable(uri)]
            change = [uri for uri, now in zip(wanted, self.spotify.are_liked(wanted)) if bool(now) != liked]
            done, entry = [], None
            try:
                for batch in chunks(change, LIBRARY_BATCH):
                    self._like(batch, liked)
                    done += batch
            finally:
                if done:
                    label = f"{'like' if liked else 'unlike'} {plural(len(done), 'song')}"
                    entry = self._remember(Undo(label, action=lambda: self._like(done, not liked)))
            return entry

    def _like(self, songs, liked):
        self._again(self.spotify.save, songs, liked)
        self.notify("liked", (songs, liked))

    # Undo

    def _remember(self, entry):
        if not entry.lists and not entry.action:
            return None
        entry.id = next(self.ids)
        self.history = (self.history + [entry])[-UNDO_DEPTH:]
        self.notify("history")
        return entry

    def undo(self, only=None):
        """Undo the last change. With `only`, nothing happens unless that change is still the last one."""
        with self.lock:
            self.recover()
            if not self.history:
                raise SpotifyError("There is nothing to undo.", "NOTHING")
            entry = self.history[-1]
            if only is not None and entry.id != only:
                raise SpotifyError("Something else was changed after that, so it can't be undone on its own.",
                                   "NOTHING")
            self.history.pop()
            try:
                if any(uris(self.songs(pid)) != after for pid, after in entry.made):
                    raise SpotifyError(CHANGED, "CHANGED")  # Deleting it would lose what was added to it since.
                if entry.lists:
                    for pid, *_ in entry.lists:
                        self.songs(pid)
                    self._commit(f"undo {entry.label}", [(pid, after, before) for pid, before, after
                                                         in reversed(entry.lists)], entry.songs)
                    entry.lists = []
                if entry.action:
                    entry.action()
            except SpotifyError as error:
                if error.reason == "UNFINISHED" and not entry.action:
                    entry.lists = []  # With an action they stay, so it only runs once the songs really are back.
                if error.reason not in ("CHANGED", "MISSING") and (entry.lists or entry.action):
                    self.history.append(entry)
                raise
            finally:
                self.notify("history")
            return entry.label
