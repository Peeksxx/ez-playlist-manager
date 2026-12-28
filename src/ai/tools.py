"""What AI apps are told about this app: the instructions and the list of tools.

This file is loaded by the small process that AI apps start, so it must not import anything heavy.
"""

INSTRUCTIONS = (
    "Manages the user's Spotify playlists. Playlists are named by their exact name or id, and songs by \"Artist - "
    "Title\", title, or Spotify URI. To move a song, call move_songs once; you don't need to look anything up first. "
    "Every change is checked before the tool answers, so there is no need to read the playlist again. If a name fits "
    "several songs or playlists, nothing is changed and the error lists them with their URI or id: pick one and call "
    "again. Each change returns an undo number for the undo tool. Ask the user before you delete a playlist."
)

SONGS = {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 500,
         "description": "Songs as \"Artist - Title\", title, Spotify URI or link."}
POSITION = {"type": "integer", "minimum": 1, "description": "Place in the playlist, starting at 1. Leave out for the end."}


def playlist(text):
    return {"type": "string", "description": text}


def tool(name, title, description, properties, required=(), changes=False, destructive=False):
    return {
        "name": name, "title": title, "description": description,
        "inputSchema": {"type": "object", "properties": properties, "required": list(required),
                        "additionalProperties": False},
        "annotations": {"title": title, "readOnlyHint": not changes, "destructiveHint": destructive,
                        "idempotentHint": not changes, "openWorldHint": False},
    }


TOOLS = [
    tool("list_playlists", "List playlists", "The user's playlists with their id and number of songs.",
         {"query": {"type": "string", "description": "Only playlists whose name contains this."}}),
    tool("get_songs", "Get songs", "The songs of a playlist in order. Also reads \"Liked Songs\", \"Top songs\" and "
                                   "\"Recently played\".",
         {"playlist": playlist("Name or id."),
          "query": {"type": "string", "description": "Only songs whose title, artist or album contains these words."},
          "offset": {"type": "integer", "minimum": 0, "description": "Songs to skip. Default 0."},
          "limit": {"type": "integer", "minimum": 1, "maximum": 500, "description": "Default 100."},
          "details": {"type": "boolean", "description": "Also return album, date added, length and release date."}},
         ["playlist"]),
    tool("find_songs", "Find songs in playlists", "Search all of the user's playlists for a song and tell which ones "
                                                  "have it.",
         {"query": {"type": "string", "description": "Words from the title, artist or album."}}, ["query"]),
    tool("search_spotify", "Search Spotify", "Search the Spotify catalog for songs.",
         {"query": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 50,
                                                 "description": "Default 10."}}, ["query"]),
    tool("move_songs", "Move songs", "Take songs out of one playlist and put them in another, in one step.",
         {"songs": SONGS, "from": playlist("Playlist they are in."), "to": playlist("Playlist they go to."),
          "position": POSITION}, ["songs", "from", "to"], True),
    tool("add_songs", "Add songs", "Add songs to a playlist or to \"Liked Songs\". Songs given by name are looked up on "
                                   "Spotify. Songs the playlist already has are skipped.",
         {"songs": SONGS, "to": playlist("Name or id."), "position": POSITION,
          "allow_duplicates": {"type": "boolean", "description": "Add songs the playlist already has again."}},
         ["songs", "to"], True),
    tool("remove_songs", "Remove songs", "Remove songs from a playlist or from \"Liked Songs\". Every copy of a song is "
                                         "removed.",
         {"songs": SONGS, "from": playlist("Name or id.")}, ["songs", "from"], True),
    tool("reorder_songs", "Reorder songs", "Move songs to another place in the same playlist.",
         {"playlist": playlist("Name or id."), "songs": SONGS, "position": POSITION}, ["playlist", "songs"], True),
    tool("sort_playlist", "Sort playlist", "Put all songs of a playlist in order.",
         {"playlist": playlist("Name or id."),
          "by": {"type": "string", "enum": ["title", "artist", "album", "date added", "length", "release date"]},
          "descending": {"type": "boolean"}}, ["playlist", "by"], True),
    tool("remove_duplicates", "Remove duplicates", "Remove extra copies of the same recording and keep the oldest one. "
                                                   "Similar songs that may be other versions are only reported.",
         {"playlist": playlist("Name or id.")}, ["playlist"], True),
    tool("create_playlist", "Create playlist", "Make a playlist, optionally with songs or with all songs of other "
                                               "playlists (to merge or copy them).",
         {"name": {"type": "string", "minLength": 1, "maxLength": 100},
          "description": {"type": "string", "maxLength": 300},
          "public": {"type": "boolean", "description": "Default false."}, "songs": SONGS,
          "from_playlists": {"type": "array", "items": {"type": "string"}, "maxItems": 50,
                             "description": "Names or ids of playlists whose songs are copied in."}}, ["name"], True),
    tool("edit_playlist", "Edit playlist", "Change the name, description or privacy of a playlist.",
         {"playlist": playlist("Name or id."), "name": {"type": "string", "minLength": 1, "maxLength": 100},
          "description": {"type": "string", "maxLength": 300}, "public": {"type": "boolean"}}, ["playlist"], True),
    tool("delete_playlist", "Delete playlist", "Delete a playlist. Only after the user agreed.",
         {"playlist": playlist("Exact name or id.")}, ["playlist"], True, True),
    tool("playback", "Control playback", "See or control what Spotify is playing.",
         {"action": {"type": "string", "enum": ["status", "play", "pause", "next", "previous", "queue"],
                     "description": "play starts the playlist or song given, or resumes. queue adds the song to the "
                                    "queue."},
          "playlist": playlist("Playlist to play."),
          "song": {"type": "string", "description": "Song to play or queue."}}, ["action"], True),
    tool("undo", "Undo", "Undo a change made with these tools, if nothing else was changed after it.",
         {"undo": {"type": "integer", "description": "The undo number the change returned."}}, ["undo"], True),
]
KINDS = {"string": str, "integer": int, "boolean": bool, "array": list}


def check(name, arguments):
    """Return what is wrong with the arguments of a call, or an empty string."""
    schema = next(entry["inputSchema"] for entry in TOOLS if entry["name"] == name)
    if not isinstance(arguments, dict):
        return "The arguments must be an object."
    for key in schema["required"]:
        if key not in arguments:
            return f"\"{key}\" is missing."
    for key, value in arguments.items():
        rule = schema["properties"].get(key)
        if not rule:
            return f"\"{key}\" is not known. Use: {', '.join(schema['properties'])}."
        problem = _check_value(rule, value)
        if problem:
            return f"\"{key}\" {problem}."
    return ""


def _check_value(rule, value):
    kind = KINDS[rule["type"]]
    if not isinstance(value, kind) or kind is int and isinstance(value, bool):
        return f"must be a {rule['type']}"
    if "enum" in rule and value not in rule["enum"]:
        return f"must be one of: {', '.join(rule['enum'])}"
    if kind is int and not rule.get("minimum", value) <= value <= rule.get("maximum", value):
        return f"must be from {rule.get('minimum', 'any')} to {rule.get('maximum', 'any')}"
    if kind is str and not rule.get("minLength", 0) <= len(value) <= rule.get("maxLength", 10_000):
        return "has the wrong length"
    if kind is list:
        if not rule.get("minItems", 0) <= len(value) <= rule.get("maxItems", 500):
            return f"must have {rule.get('minItems', 0)} to {rule.get('maxItems', 500)} entries"
        return next((f"has an entry that {problem}" for problem in
                     (_check_value(rule["items"], entry) for entry in value) if problem), "")
    return ""
