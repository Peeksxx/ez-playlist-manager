"""What each AI tool does. Everything goes through the same library the window uses."""

import difflib
import re
import time

from core.songs import (LIBRARY_NAMES, LIKED, SORTS, addable, artists, duplicate_groups, format_length,
                        is_match, label, matches, normalize, parse_line, plural, readings, song_from_item, uris)
from core.spotify import SEARCH_PAGE

LISTS = {normalize(name): key for key, name in LIBRARY_NAMES.items()}
LINK = re.compile(r"(?:spotify:|https?://open\.spotify\.com/(?:intl-\w+/)?)(track|episode|playlist)[:/]([0-9A-Za-z]{22})")
SEPARATOR = re.compile(r"\s(?:[-–—]|by)\s", re.IGNORECASE)
FRESH = 30


class ToolError(Exception):
    """Something the AI can fix by calling again."""


def short(song):
    return {"title": song["name"], "artists": artists(song), "uri": song["uri"]}


def options(entries):
    return "; ".join(entries[:10]) + (f"; and {len(entries) - 10} more" if len(entries) > 10 else "")


class Actions:
    def __init__(self, library):
        self.library, self.spotify, self.checked = library, library.spotify, 0.0

    def run(self, name, arguments, client):
        """Run a tool. Returns the answer, and the text and undo entry to show in the window if it changed something."""
        arguments = {"from_" if key == "from" else key: value for key, value in arguments.items()}
        answer, done = getattr(self, name)(**arguments), None
        if isinstance(answer, tuple):
            answer, entry = answer
            done = (f"{client}: {answer['done']}", entry)
            if entry:
                answer["undo"] = entry.id
        return answer, done

    # Finding what a name stands for

    def _refresh(self, age=FRESH):
        if time.monotonic() - self.checked > age:
            self.library.refresh()
            self.checked = time.monotonic()
            return True
        return False

    def _playlist(self, name, change=True):
        found = LINK.search(name)
        wanted = found[2] if found and found[1] == "playlist" else name.strip()
        playlist = self.library.get(wanted)
        if not playlist:
            for _ in range(2):
                same = [entry for entry in self.library.playlists if entry["name"].casefold() == wanted.casefold()] or \
                       [entry for entry in self.library.playlists if normalize(entry["name"]) == normalize(wanted) != ""]
                if same or not self._refresh():
                    break
            if len(same) > 1:
                raise ToolError(f"Several playlists are named \"{name}\". Use an id: " + options(
                    [f"{entry['name']}: {entry['id']} ({plural(entry['total'], 'song')})" for entry in same]))
            if not same and normalize(wanted) in LISTS:
                raise ToolError(f"\"{name}\" isn't a playlist. get_songs can read it, and add_songs and remove_songs can "
                                "change Liked Songs.")
            if not same:
                names = [entry["name"] for entry in self.library.playlists]
                near = [entry for entry in names if wanted.casefold() in entry.casefold()] or \
                    difflib.get_close_matches(wanted, names, 5, .5)
                raise ToolError(f"There is no playlist named \"{name}\"."
                                + (f" Did you mean: {options(near)}?" if near else " list_playlists shows all names."))
            playlist = same[0]
        if change and not self.library.can_edit(playlist):
            raise ToolError(f"\"{playlist['name']}\" belongs to {playlist['owner_name']}, so it can't be changed here.")
        return playlist

    def _rows(self, wanted, songs, where):
        """The rows of the songs in a list, in the order they were asked for."""
        rows, missing, unclear = [], [], []
        for text in wanted:
            found = self._find(text, songs)
            kinds = {songs[row]["uri"]: songs[row] for row in found}
            if not found:
                near = difflib.get_close_matches(text, [label(song) for song in songs], 3, .5)
                missing.append(f"\"{text}\"" + (f" (closest: {options(near)})" if near else ""))
            elif len(kinds) > 1:
                unclear.append(f"\"{text}\" fits " + options(
                    [f"{label(song)}, album {song['album']} [{uri}]" for uri, song in kinds.items()]))
            else:
                rows += [row for row in found if row not in rows]
        if missing or unclear:
            raise ToolError("Nothing was changed. " + " ".join(
                ([f"Not in {where}: {'; '.join(missing)}."] if missing else []) + unclear))
        return rows

    @staticmethod
    def _find(text, songs):
        link = LINK.search(text)
        if link:
            return [row for row, song in enumerate(songs) if song["uri"] == f"spotify:{link[1]}:{link[2]}"]
        exact = text.strip().casefold()
        found = [row for row, song in enumerate(songs)
                 if exact in (label(song).casefold(), f"{artists(song)} - {song['name']}".casefold())]
        if found:
            return found
        for artist, title in readings(text):
            found = [row for row, song in enumerate(songs) if is_match(artist, title, song)]
            if found:
                return found
        name = normalize(text)
        found = [row for row, song in enumerate(songs) if song["name"].casefold() == text.strip().casefold()]
        found = found or [row for row, song in enumerate(songs) if name and normalize(song["name"]) == name]
        if found:
            return found

        def fits(song):
            """True for "Here Comes the Sun Beatles": the whole title, and nothing that isn't in the title or artist."""
            title, words = set(normalize(song["name"]).split()), set(name.split())
            return title and title <= words <= title | set(normalize(artists(song)).split())

        return [row for row, song in enumerate(songs) if fits(song)]

    def _catalog(self, wanted):
        """Songs from the Spotify catalog. Names have to match exactly, so nothing unexpected is added."""
        songs, problems = [], []
        for text in wanted:
            link = LINK.search(text)
            if link and link[1] != "playlist":
                songs.append(song_from_item({"uri": f"spotify:{link[1]}:{link[2]}"}))
                continue
            artist, title = parse_line(text) or ("", text)
            spoken = re.fullmatch(r"(.+) by (.+)", text.strip(), re.IGNORECASE)
            if spoken and not artist:
                title, artist = spoken[1], spoken[2]
            song, certain, found = self.library.match(artist, title)
            if not certain:
                song = next((entry for entry in found if any(is_match(*names, entry) for names in readings(text))), None)
            if song:
                songs.append(song)
            else:
                problems.append(f"\"{text}\" " + ("could be " + options([f"{label(entry)} [{entry['uri']}]" for entry
                                                                         in found[:3]]) if found else "wasn't found"))
        if problems:
            raise ToolError(f"Nothing was changed. {'; '.join(problems)}. Call again with the right URIs.")
        return songs

    # Reading

    def list_playlists(self, query=""):
        self._refresh()
        return {"playlists": [
            {"name": entry["name"], "songs": entry["total"], "id": entry["id"],
             **({} if self.library.owns(entry) else {"owner": entry["owner_name"]}),
             **({} if self.library.can_edit(entry) else {"editable": False})}
            for entry in self.library.playlists if query.casefold() in entry["name"].casefold()]}

    def _list(self, name):
        """The key of a library list like Liked Songs, unless the user has a playlist with exactly that name."""
        named = any(entry["name"].casefold() == name.strip().casefold() for entry in self.library.playlists)
        return None if named else LISTS.get(normalize(name))

    def _songs_of(self, name):
        """The key, name and songs of a playlist or library list."""
        key = self._list(name)
        if key:
            return key, LIBRARY_NAMES[key], self.library.source(key)
        playlist = self._playlist(name, change=False)
        return playlist["id"], playlist["name"], self.library.songs(playlist["id"])

    def get_songs(self, playlist, query="", offset=0, limit=100, details=False):
        _, name, songs = self._songs_of(playlist)
        query = SEPARATOR.sub(" ", query)
        rows = [row for row, song in enumerate(songs) if matches(song, query)]
        shown = []
        for row in rows[offset:offset + limit]:
            song = songs[row]
            extra = {"album": song["album"], "added": song["added_at"][:10], "length": format_length(song["duration_ms"]),
                     "released": song["release_date"]} if details else {}
            shown.append({"position": row + 1, **short(song), **extra})
        answer = {"playlist": name, "total": len(songs), "songs": shown}
        if query:
            answer["matching"] = len(rows)
        if offset + limit < len(rows):
            answer["next_offset"] = offset + limit
        return answer

    def find_songs(self, query):
        self._refresh()
        found, query = {}, SEPARATOR.sub(" ", query)
        for playlist in self.library.playlists:
            if self.library.can_edit(playlist):
                for row, song in enumerate(self.library.songs(playlist["id"], check=False), 1):
                    if matches(song, query):
                        entry = found.setdefault(song["uri"], {**short(song), "in": []})
                        entry["in"].append({"playlist": playlist["name"], "id": playlist["id"], "position": row})
        entries = list(found.values())
        return {"found": len(entries), "songs": entries[:50]}

    def search_spotify(self, query, limit=10):
        songs = []
        for offset in range(0, limit, SEARCH_PAGE):
            page = self.spotify.search(query, offset, min(SEARCH_PAGE, limit - offset)).get("items") or []
            songs += [song_from_item(item) for item in page if item]
            if len(page) < SEARCH_PAGE:
                break
        return {"songs": [{**short(song), "album": song["album"], "released": song["release_date"][:4]} for song in songs]}

    # Changing

    @staticmethod
    def _names(songs):
        """The name of one song, or how many there are. A song that was given as a link has no name yet."""
        return label(songs[0]) if len(songs) == 1 and songs[0]["duration_ms"] else plural(len(songs), "song")

    def _change(self, text, parts, songs):
        entry = self.library.rewrite(text, parts)
        return {"done": text, "songs": [short(song) for song in songs[:50]],
                "totals": {self.library.get(pid)["name"]: self.library.get(pid)["total"] for pid, *_ in parts}}, entry

    def move_songs(self, songs, from_, to, position=None):
        source, target = self._playlist(from_), self._playlist(to)
        if source["id"] == target["id"]:
            return self.reorder_songs(from_, songs, position)
        now = self.library.songs(source["id"])
        rows = self._rows(songs, now, source["name"])
        moved = list({now[row]["uri"]: now[row] for row in rows}.values())
        here = set(uris(self.library.songs(target["id"])))
        new = [song for song in moved if song["uri"] not in here]
        taken = set(uris(moved))
        text = f"Moved {self._names(moved)} from {source['name']} to {target['name']}"
        answer, entry = self._change(text, [
            (target["id"], None, lambda now: self._insert(now, self._missing(new, now), position)),
            (source["id"], None, lambda now: [song for song in now if song["uri"] not in taken])], moved)
        if len(new) < len(moved):
            answer["note"] = f"{plural(len(moved) - len(new), 'song')} already in {target['name']}, so not added twice."
        return answer, entry

    @staticmethod
    def _missing(songs, now):
        here = set(uris(now))
        return [song for song in songs if song["uri"] not in here]

    @staticmethod
    def _insert(now, songs, position):
        at = len(now) if position is None else min(position - 1, len(now))
        return now[:at] + songs + now[at:]

    def add_songs(self, songs, to, position=None, allow_duplicates=False):
        liked = self._list(to) == LIKED
        target = None if liked else self._playlist(to)
        found = self._catalog(songs)
        if liked:
            entry = self.library.like(found, True)
            text = f"Added {self._names(found)} to Liked Songs" if entry else "Those songs were already liked"
            return {"done": text, "songs": [short(song) for song in found[:50] if song["duration_ms"]]}, entry
        here = set() if allow_duplicates else set(uris(self.library.songs(target["id"])))
        new = [song for song in found if song["uri"] not in here]
        if not allow_duplicates:
            new = list({song["uri"]: song for song in new}.values())
        if not new:
            return {"done": f"{target['name']} already had these songs, so nothing was changed"}, None
        answer, entry = self._change(f"Added {self._names(new)} to {target['name']}",
                                     [(target["id"], None, lambda now: self._insert(
                                         now, new if allow_duplicates else self._missing(new, now), position))], new)
        if any(not song["duration_ms"] for song in new):
            known = {song["uri"]: song for song in self.library.cached(target["id"])[1]}
            added = [known.get(song["uri"], song) for song in new]
            answer.update(done=f"Added {self._names(added)} to {target['name']}",
                          songs=[short(song) for song in added[:50]])
        if len(new) < len(found):
            answer["note"] = f"Skipped {plural(len(found) - len(new), 'song')} that {target['name']} already had."
        return answer, entry

    def remove_songs(self, songs, from_):
        if self._list(from_) == LIKED:
            now = self.library.liked()
            gone = [now[row] for row in self._rows(songs, now, "Liked Songs")]
            return {"done": f"Removed {self._names(gone)} from Liked Songs",
                    "songs": [short(song) for song in gone[:50]]}, self.library.like(gone, False)
        source = self._playlist(from_)
        now = self.library.songs(source["id"])
        rows = set(self._rows(songs, now, source["name"]))
        gone = [now[row] for row in sorted(rows)]
        taken = set(uris(gone))
        return self._change(f"Removed {self._names(gone)} from {source['name']}", [
            (source["id"], None, lambda now: [song for song in now if song["uri"] not in taken])], gone)

    def reorder_songs(self, playlist, songs, position=None):
        target = self._playlist(playlist)
        now = self.library.songs(target["id"])
        moved = [now[row] for row in self._rows(songs, now, target["name"])]
        wanted = list(dict.fromkeys(uris(moved)))

        def ordered(now):
            rest = [song for song in now if song["uri"] not in wanted]
            return self._insert(rest, [song for uri in wanted for song in now if song["uri"] == uri], position)

        return self._change(f"Moved {self._names(moved)} to position {ordered(now).index(moved[0]) + 1} in "
                            f"{target['name']}", [(target["id"], None, ordered)], moved)

    def sort_playlist(self, playlist, by, descending=False):
        target = self._playlist(playlist)
        text = f"Sorted {target['name']} by {by}" + (", descending" if descending else "")
        return self._change(text, [(target["id"], None, lambda now: sorted(now, key=SORTS[by.capitalize()],
                                                                           reverse=descending))], [])

    def remove_duplicates(self, playlist):
        target = self._playlist(playlist)
        now = self.library.songs(target["id"])

        def spare(songs):
            return {row for rows, certain in duplicate_groups(songs) if certain for row in rows[1:]}

        def cleaned(songs):
            extra = spare(songs)
            return [song for row, song in enumerate(songs) if row not in extra]

        extra = spare(now)
        place = {row: number for number, row in enumerate((row for row in range(len(now)) if row not in extra), 1)}
        similar = [[{"position": place[row], **short(now[row])} for row in rows if row in place]
                   for rows, certain in duplicate_groups(now) if not certain]
        if extra:
            answer, entry = self._change(f"Removed {plural(len(extra), 'duplicate')} from {target['name']}", [
                (target["id"], None, cleaned)], [now[row] for row in sorted(extra)])
        else:
            answer, entry = {"done": f"{target['name']} has no exact duplicates"}, None
        if similar:
            answer["similar_but_kept"] = similar[:20]
        return answer, entry

    def create_playlist(self, name, description="", public=False, songs=(), from_playlists=()):
        found = self._catalog(songs)
        for text in from_playlists:
            found += [song for song in self._songs_of(text)[2] if addable(song["uri"])]
        found = list({song["uri"]: song for song in found}.values())
        made = self.library.create([(name, description, public, found)], f"Created {name}")[0]
        text = f"Created {name}" + (f" with {plural(len(found), 'song')}" if found else "")
        return {"done": text, "id": made["id"], "songs": len(found)}, self.library.history[-1]

    def edit_playlist(self, playlist, **changes):
        target = self._playlist(playlist)
        if not self.library.owns(target):
            raise ToolError(f"Only {target['owner_name']} can change the details of \"{target['name']}\".")
        if not changes:
            raise ToolError("Give a new name, description or public value.")
        old = target["name"]
        entry = self.library.details({target["id"]: changes})
        return {"done": f"Changed the {', '.join(changes)} of {old}" if entry else f"{old} already was like that"}, entry

    def delete_playlist(self, playlist):
        target = self._playlist(playlist, change=False)
        exact = playlist.strip().casefold() in (target["name"].strip().casefold(), target["id"].casefold())
        if not exact and not LINK.search(playlist):
            raise ToolError(f"There is no playlist named \"{playlist}\". Did you mean \"{target['name']}\"?")
        return {"done": f"Deleted {target['name']}"}, self.library.delete([target["id"]])

    # Playing

    def playback(self, action, playlist=None, song=None):
        if action == "status":
            return self._status()
        if action == "queue" and not song:
            raise ToolError("Give the song to add to the queue.")
        text = {"play": "Playing", "pause": "Paused", "next": "Skipped to the next song",
                "previous": "Went back to the previous song"}.get(action, "")
        if action == "queue":
            found = self._catalog([song])[0]
            self.spotify.add_to_queue(found["uri"])
            text = f"Added {label(found) if found['duration_ms'] else 'the song'} to the queue"
        elif action == "play":
            self.spotify.play(self._what_to_play(playlist, song))
        elif action == "pause":
            self.spotify.pause()
        else:
            self.spotify.skip(action == "next")
        return {"done": text}, None

    def _what_to_play(self, playlist, song):
        if playlist:
            target = self._playlist(playlist, change=False)
            body = {"context_uri": f"spotify:playlist:{target['id']}"}
            if song:
                # Not by row: a phone can play the playlist in an order of its own, where the row is another song.
                songs = self.library.songs(target["id"])
                body["offset"] = {"uri": songs[self._rows([song], songs, target["name"])[0]]["uri"]}
            return body
        return {"uris": [self._catalog([song])[0]["uri"]]} if song else None

    def _status(self):
        state = self.spotify.playback()
        item = (state or {}).get("item")
        if not item:
            return {"playing": False}
        return {"playing": bool(state.get("is_playing")), "song": short(song_from_item(item)),
                "device": (state.get("device") or {}).get("name")}

    def undo(self, undo):
        name = self.library.undo(only=undo)
        return {"done": f"Undone: {name}"}, None
