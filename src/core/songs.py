"""Songs and playlists as plain dictionaries, and the logic that needs nothing but them."""

import csv
import functools
import html
import re
import unicodedata
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import datetime, timezone

LIKED, TOP, RECENT = "liked", "top", "recent"
LIBRARY_NAMES = {LIKED: "Liked Songs", TOP: "Top songs", RECENT: "Recently played"}
SORTS = {
    "Title": lambda s: s["name"].casefold(),
    "Artist": lambda s: (", ".join(s["artists"]).casefold(), s["album"].casefold()),
    "Album": lambda s: (s["album"].casefold(), s["disc_number"], s["track_number"]),
    "Date added": lambda s: s["added_at"],
    "Length": lambda s: s["duration_ms"],
    "Release date": lambda s: s["release_date"],
}
CSV_COLUMNS = ["position", "title", "artists", "album", "release_date", "duration_ms", "added_at", "uri", "isrc"]
NOISE = r"feat\b|ft\b|featuring|remaster|(?:album|single|original) version"
VERSION = "live|remix|acoustic|demo"
DASH = r"\s[-–—]\s"
TRACK_URI = re.compile(r"spotify:(?:track|episode):[0-9A-Za-z]{22}")
TRACK_LINK = re.compile(r"https?://open\.spotify\.com/(?:intl-\w+/)?(track|episode|playlist)/([0-9A-Za-z]{22})")


def chunks(items, size):
    items = list(items)
    return [items[i:i + size] for i in range(0, len(items), size)]


def plural(count, word):
    return f"{count:,} {word}{'' if count == 1 else 's'}"


def quoted(names):
    names = [f'"{name}"' for name in names]
    if len(names) > 3:
        return plural(len(names), "playlist")
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def now_stamp():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(stamp):
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


def format_length(ms):
    minutes, seconds = divmod(round((ms or 0) / 1000), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def format_total(ms):
    hours, minutes = divmod(round(ms / 60000), 60)
    return f"{hours:,} hr {minutes} min" if hours else f"{minutes} min"


def _images(data):
    return sorted([image.get("width") or 0, image["url"]] for image in data.get("images") or []
                  if image and image.get("url"))


def pick_image(images, pixels):
    if not images:
        return None
    fitting = [image for image in images if image[0] >= pixels]
    return (min(fitting) if fitting else max(images))[1]


def song_from_item(entry):
    wrapped = "added_at" in entry or "played_at" in entry or "item" in entry
    track = entry.get("item", entry.get("track")) if wrapped else entry
    if not isinstance(track, dict):
        track = {}
    album = track.get("album") or {}
    return {
        "uri": track.get("uri") or "",
        "name": track.get("name") or "Unavailable song",
        "artists": [artist["name"] for artist in track.get("artists") or [] if artist and artist.get("name")],
        "album": album.get("name") or "",
        "album_id": album.get("id") or "",
        "release_date": album.get("release_date") or "",
        "duration_ms": track.get("duration_ms") or 0,
        "isrc": (track.get("external_ids") or {}).get("isrc") or "",
        "images": _images(album),
        "added_at": entry.get("added_at") or entry.get("played_at") or "",
        "added_by": ((entry.get("added_by") or {}).get("id") or "") if wrapped else "",
        "explicit": bool(track.get("explicit")),
        "track_number": track.get("track_number") or 0,
        "disc_number": track.get("disc_number") or 0,
    }


def playlist_from_api(data):
    owner = data.get("owner") or {}
    return {
        "id": data["id"],
        "name": data.get("name") or "",
        "description": html.unescape(data.get("description") or "").strip(),
        "public": bool(data.get("public")),
        "collaborative": bool(data.get("collaborative")),
        "snapshot": data.get("snapshot_id") or "",
        "owner_id": owner.get("id") or "",
        "owner_name": owner.get("display_name") or owner.get("id") or "",
        "total": (data.get("items") or data.get("tracks") or {}).get("total") or 0,
        "images": _images(data),
    }


def artists(song):
    return ", ".join(song["artists"])


def label(song):
    return f"{song['name']} - {artists(song)}" if song["artists"] else song["name"]


def link(uri):
    parts = (uri or "").split(":")
    return f"https://open.spotify.com/{parts[1]}/{parts[2]}" if len(parts) == 3 and parts[0] == "spotify" else ""


def addable(uri):
    """Spotify only lets apps add and remove its own tracks and episodes, not local files."""
    return bool(TRACK_URI.fullmatch(uri or ""))


def uris(songs):
    return [song["uri"] for song in songs]


# Matching


def plain(text):
    """Text in lower case and without accents."""
    text = unicodedata.normalize("NFKD", re.sub("[‘’ʼ´`]", "'", text or "").casefold())
    return unicodedata.normalize("NFC", re.sub("[\u0300-\u036f]", "", text))


@functools.lru_cache(100_000)
def normalize(text):
    """A title or name without additions like "(2011 Remaster)". Other versions, like live ones, keep theirs."""
    text = plain(text)
    text = re.sub(rf"\s*[\(\[](?![^\)\]]*\b(?:{VERSION})\b)[^\)\]]*\b(?:{NOISE})[^\)\]]*[\)\]]", "", text)
    text = re.sub(rf"\s+-\s+(?![^-]*\b(?:{VERSION})\b)[^-]*\b(?:{NOISE})[^-]*$", "", text)
    text = re.sub(r"\s+(?:feat\.?|ft\.?|featuring)\s.*$", "", text)
    text = text.replace("'", "")
    return " ".join(re.sub(r"[^\w\s]", " ", text).split())


def primary_artist(song):
    return normalize(song["artists"][0]) if song["artists"] else ""


def matches(song, query):
    """True when every word of the query appears in the title, artists or album."""
    text = plain(f"{song['name']} {artists(song)} {song['album']}")
    return all(word in text for word in plain(query).split())


def parse_line(line):
    """Split a line of a pasted list into (artist, title)."""
    line = re.sub(r"^\s*\d+[.)]\s+", "", line or "").strip()
    if not line:
        return None
    parts = re.split(DASH, line, maxsplit=1)
    if len(parts) == 2 and all(part.strip() for part in parts):
        return parts[0].strip(), parts[1].strip()
    return "", line


def readings(text):
    """Every (artist, title) that a line like "Artist - Title", "Title - Artist" or "Title by Artist" can mean."""
    pairs = [(text[:cut.start()].strip(), text[cut.end():].strip()) for cut in re.finditer(DASH, text)]
    pairs += [(title, artist) for artist, title in pairs]
    return pairs + [(text[cut.end():].strip(), text[:cut.start()].strip())
                    for cut in re.finditer(r"\sby\s", text, re.IGNORECASE)]


def is_match(artist, title, song):
    """True when a search result is certainly the song that was asked for."""
    return bool(artist) and normalize(song["name"]) == normalize(title) and (
        normalize(artist) in {normalize(name) for name in song["artists"]} | {normalize(artists(song))})


def duplicate_groups(songs):
    """Groups of rows that hold the same song, oldest first, as (rows, certain).

    Rows with the same track or recording are certain. Rows that only share a title and artist can be
    different recordings, so they are reported as not certain.
    """
    first, parent = {}, list(range(len(songs)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    rows = [i for i, song in enumerate(songs) if addable(song["uri"])]
    for i in rows:
        for key in filter(all, [("uri", songs[i]["uri"]), ("isrc", songs[i]["isrc"].upper())]):
            parent[root(i)] = root(first.setdefault(key, i))
    exact, similar = defaultdict(list), defaultdict(list)
    for i in rows:
        exact[root(i)].append(i)
    for i, group in exact.items():
        title = normalize(songs[i]["name"])
        if title:
            similar[title, primary_artist(songs[i])].append(group)

    def oldest(group):
        return sorted(group, key=lambda i: (songs[i]["added_at"] or "9", i))

    found = [(oldest(group), True) for group in exact.values() if len(group) > 1]
    found += [(oldest(sum(groups, [])), False) for groups in similar.values() if len(groups) > 1]
    return sorted(found, key=lambda group: min(group[0]))


# Turning one list of songs into another


def longest_increasing(values):
    tails, tail_index, previous = [], [], [-1] * len(values)
    for i, value in enumerate(values):
        k = bisect_left(tails, value)
        if k == len(tails):
            tails.append(value)
            tail_index.append(i)
        else:
            tails[k], tail_index[k] = value, i
        previous[i] = tail_index[k - 1] if k else -1
    result, i = [], tail_index[-1] if tail_index else -1
    while i >= 0:
        result.append(i)
        i = previous[i]
    return result[::-1]


def move_block(items, start, before, length):
    block = items[start:start + length]
    del items[start:start + length]
    at = before if before <= start else before - length
    items[at:at] = block


def plan_moves(order):
    """The fewest block moves that put rows into `order`, as (start, insert_before, length)."""
    n = len(order)
    position = [0] * n
    for target, index in enumerate(order):
        position[index] = target
    keep = set(longest_increasing(position))
    current, moves, t = list(range(n)), [], 0
    while t < n:
        if order[t] in keep:
            t += 1
            continue
        start, length = current.index(order[t]), 1
        while (t + length < n and order[t + length] not in keep and start + length < n
               and current[start + length] == order[t + length]):
            length += 1
        before = current.index(order[t - 1]) + 1 if t else 0
        if before != start:
            moves.append((start, before, length))
            move_block(current, start, before, length)
        t += length
    return moves


def plan_edit(now, target, batch=100):
    """The requests that turn the list of URIs `now` into `target`.

    Returns steps ("remove", uris), ("move", start, before, length) and ("add", position, uris), in order.
    Spotify removes every copy of a URI at once, so copies that must stay are added back by the add steps.
    """
    have, want = Counter(now), Counter(target)
    gone = [uri for uri in have if have[uri] > want[uri]]
    steps = [("remove", part) for part in chunks(gone, batch)]
    dropped = set(gone)
    kept = [uri for uri in now if uri not in dropped]
    rows = defaultdict(list)
    for row, uri in enumerate(kept):
        rows[uri].append(row)
    for uri in rows:
        rows[uri].reverse()
    order, added = [], []
    for position, uri in enumerate(target):
        if rows[uri]:
            order.append(rows[uri].pop())
        elif added and added[-1][0] + len(added[-1][1]) == position and len(added[-1][1]) < batch:
            added[-1][1].append(uri)
        else:
            added.append((position, [uri]))
    steps += [("move", *move) for move in plan_moves(order)]
    return steps + [("add", position, part) for position, part in added]


def apply_step(items, step):
    """What a list of URIs looks like after one step from plan_edit."""
    items = list(items)
    if step[0] == "remove":
        gone = set(step[1])
        return [uri for uri in items if uri not in gone]
    if step[0] == "move":
        move_block(items, *step[1:])
    else:
        items[step[1]:step[1]] = step[2]
    return items


def arrange(songs, target_uris, extra=()):
    """The song dictionaries for a list of URIs, reusing those in `songs` first and then those in `extra`."""
    pool = defaultdict(list)
    for song in [*songs, *extra]:
        pool[song["uri"]].append(song)
    result = []
    for uri in target_uris:
        found = pool[uri]
        result.append(found.pop(0) if len(found) > 1 else found[0] if found else song_from_item({"uri": uri}))
    return result


# CSV files


def safe_filename(name):
    safe = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip().rstrip(". ") or "playlist"
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", safe):
        safe = "_" + safe
    return safe[:120]


def write_csv(path, songs):
    with open(path, "w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(CSV_COLUMNS)
        for position, song in enumerate(songs, 1):
            writer.writerow([position, song["name"], artists(song), song["album"], song["release_date"],
                             song["duration_ms"], song["added_at"], song["uri"], song["isrc"]])


def read_csv(path):
    """The entries of a CSV file: a URI, or an (artist, title) pair to search for."""
    with open(path, newline="", encoding="utf-8-sig") as file:
        rows = list(csv.DictReader(file))
    entries = []
    for row in rows:
        row = {(key or "").strip().casefold(): value for key, value in row.items() if isinstance(value, str)}
        uri = (row.get("uri") or row.get("track uri") or "").strip()
        title = (row.get("title") or row.get("track name") or "").strip()
        artist = (row.get("artists") or row.get("artist") or row.get("artist name(s)") or "").strip()
        if addable(uri):
            entries.append(uri)
        elif title:
            entries.append((artist.split(",")[0].strip(), title))
    return entries


def parse_list(text):
    """The entries of a pasted list: links, URIs or 'Artist - Title' lines."""
    entries = []
    for line in text.splitlines():
        found = TRACK_LINK.search(line)
        uri = TRACK_URI.search(line)
        if found and found[1] != "playlist":
            entries.append(f"spotify:{found[1]}:{found[2]}")
        elif uri:
            entries.append(uri[0])
        elif parse_line(line):
            entries.append(parse_line(line))
    return entries
