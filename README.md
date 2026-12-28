# EZ-Playlist-Manager

Create, edit and organize your Spotify playlists on Windows.

![EZ-Playlist-Manager](build/logo.svg)

## Features

- Your playlists are on the left, the open playlist is in the middle and new songs come from the right. Drag songs anywhere, or select several and use the buttons.
- Add songs from Spotify search, Liked Songs, your top songs, recently played or any other playlist.
- Sort by title, artist, album, date added, length or release date. You see the result first and then choose if you want to save it.
- Find duplicates, and choose which copy to keep.
- Merge playlists, split a long one, or add songs to several playlists at once.
- Import a pasted "Artist - Title" list or a CSV file, and export playlists to CSV.
- Make a cover from a design, a color or your own photo, with text and shapes.
- Play, skip, seek and like songs, see the queue and pick the device, from the bar at the bottom.
- Undo your last 20 changes with Ctrl+Z, until you close the app. A new cover can't be undone.
- Every change is checked with Spotify. If the connection drops halfway, the app finishes the change later instead of leaving half of it.
- Songs keep their Date added when you sort or reorder them.
- Works with big libraries. Playlists are saved on your PC and only read again when they change.
- ChatGPT, Codex and Claude can manage your playlists if you turn that on. See [AI control](#ai-control).
- Follows the Windows light or dark theme.

## Install

You need Windows 10 or 11 and Spotify Premium.

Download `EZ-Playlist-Manager-Setup-<version>.exe` from [Releases](https://github.com/Peeksxx/ez-playlist-manager/releases) and run it. It installs for your user account only and does not need admin rights.

Windows may show a SmartScreen warning because the installer is not code signed. Click "More info" and then "Run anyway".

Spotify only lets apps like this one connect through a developer app that you own. It is free and takes about two minutes. EZ-Playlist-Manager shows these steps with a copy button for every value:

1. Open the [Spotify dashboard](https://developer.spotify.com/dashboard) and log in.
2. Click "Create app". Add `http://127.0.0.1:43819/callback` as the redirect URI, tick "Web API" and save.
3. Copy the Client ID from the app's settings and go back to EZ-Playlist-Manager. It is filled in for you.
4. Click "Connect" and approve it in your browser.

If you used Simple Playlist Manager, the earlier name of this app, your login is taken over and you can skip this.

Your login is stored in Windows Credential Manager. The app only talks to Spotify, and there is no account and no server.

## AI control

ChatGPT, Codex, Claude Code and Claude Desktop can use EZ-Playlist-Manager through MCP. One request like "move Slow Roads from Gym Mix to Late Night" is one step for the AI, and every change shows up in the app with an Undo button.

This is off until you turn it on. [Spotify's developer rules](https://developer.spotify.com/policy) don't allow apps to be used by AI assistants or to give them Spotify data, and there is no exception for your own playlists. Spotify could block your developer app if you use this.

To turn it on, click "Connect AI", tick the box and click "Add" next to the app you use. Then restart that app.

## Limits

- You can only edit playlists that you own or collaborate on. Spotify doesn't share the songs of the playlists it makes itself.
- Playlist folders can't be shown, because Spotify doesn't share them.
- Local files stay where they are, but only the Spotify app can add them.
- When you undo a removal, or remove one of several copies of the same song, the songs that are added back get today's date as their Date added.

## Uninstall

Open Settings, go to Apps, then Installed apps, find EZ-Playlist-Manager and choose Uninstall. This also removes it from your AI apps, and asks if you want to delete your login and saved library.

## Shortcuts

| Action | Keys |
| --- | --- |
| New playlist | Ctrl+N |
| Edit details | F2 |
| Undo | Ctrl+Z |
| Filter the open playlist | Ctrl+F |
| Search Spotify | Ctrl+Shift+F |
| Show or hide Details | Ctrl+I |
| Play the selected song | Enter |
| Move songs up or down | Alt+Up / Alt+Down |
| Remove songs, or delete the selected playlist | Delete |
| Select all | Ctrl+A |
| Connect AI | Ctrl+Shift+M |
| Refresh | F5 |

## Build from source

You need [Python 3.15](https://www.python.org/downloads/).

```
pip install -r requirements.txt
python src/main.py
```

To build the app, run:

```
pyinstaller build/ez-playlist-manager.spec --distpath out --workpath out/work
```

To build the installer, install [Inno Setup](https://jrsoftware.org/isinfo.php) and run:

```
ISCC.exe installer/ez-playlist-manager.iss
```

The installer is written to `out/`.

## License

EZ-Playlist-Manager is source available, not open source. You can read the code, build it and use the app for anything, including work. You can't copy, modify or redistribute the code. See [LICENSE](LICENSE) for the exact terms.

It uses Qt and PySide6 under the LGPL. See [NOTICE](licenses/NOTICE.txt) for these and the other libraries.

EZ-Playlist-Manager is not affiliated with Spotify.
