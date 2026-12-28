"""The Spotify Web API: signing in, and one method for each request the app makes."""

import base64
import hashlib
import http.server
import secrets
import threading
import time
import urllib.parse
import webbrowser

import requests

from core.songs import chunks

API = "https://api.spotify.com/v1"
AUTHORIZE = "https://accounts.spotify.com/authorize"
TOKEN = "https://accounts.spotify.com/api/token"
DASHBOARD = "https://developer.spotify.com/dashboard"
REDIRECT_PORT = 43819
REDIRECT = f"http://127.0.0.1:{REDIRECT_PORT}/callback"
SCOPES = ("playlist-read-private playlist-read-collaborative playlist-modify-private playlist-modify-public "
          "ugc-image-upload user-library-read user-library-modify user-top-read user-read-recently-played "
          "user-read-playback-state user-modify-playback-state")
TIMEOUT = 20
LOGIN_TIMEOUT = 300
PAGE = 100
LIBRARY_PAGE = 50
SEARCH_PAGE = 10
LIBRARY_BATCH = 40
MAX_WAIT = 60
TRIES = 4
ITEM_FIELDS = ("total,items(added_at,added_by(id),item(uri,name,duration_ms,explicit,track_number,disc_number,"
               "external_ids(isrc),artists(name),album(id,name,release_date,images)))")
PLAYLIST_FIELDS = "id,name,description,public,collaborative,snapshot_id,images,owner(id,display_name),items(total)"

OFFLINE = "Can't reach Spotify. Check your internet connection."
EXPIRED = "Your Spotify login has expired. Connect again."
REJECTED = "Spotify didn't accept the login. Check the Client ID and the redirect URI, then try again."
FORBIDDEN = ("Spotify refused the request. In your developer app, open User Management and make sure your "
             "own Spotify account is listed. The owner of the app also needs Spotify Premium.")
REASONS = {
    "QUOTA_EXCEEDED": "Spotify's limit for your developer app is used up for now. Try again later.",
    "NO_ACTIVE_DEVICE": "Open Spotify on any device, then try again.",
    "PREMIUM_REQUIRED": "Playing songs needs Spotify Premium.",
}
CALLBACK_PAGE = (b"<!doctype html><meta charset=utf-8><title>EZ-Playlist-Manager</title>"
                 b"<p style=\"font:16px Segoe UI,sans-serif;margin:40px\">You can close this tab.</p>")


class SpotifyError(Exception):
    """A request that failed. `reason` is a short code, `sure` is False when it may still have gone through."""

    def __init__(self, message, reason="", status=0, sure=True):
        super().__init__(message)
        self.reason, self.status, self.sure = reason, status, sure


class Callback(http.server.BaseHTTPRequestHandler):
    timeout = 5

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path != "/callback":
            self.send_error(404)
            return
        self.server.reply = dict(urllib.parse.parse_qsl(url.query))
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(CALLBACK_PAGE)))
        self.end_headers()
        self.wfile.write(CALLBACK_PAGE)

    def log_message(self, *args):
        pass


class CallbackServer(http.server.HTTPServer):
    allow_reuse_address = False
    timeout = 0.5
    reply = None


class Auth:
    def __init__(self, store):
        self.store = store
        self.lock = threading.Lock()
        self.cancelled = threading.Event()
        self.access, self.expires = None, 0.0

    def connected(self):
        return bool(self.store.get("client_id") and self.store.token())

    def _exchange(self, data, rejected):
        try:
            reply = requests.post(TOKEN, data=data, timeout=TIMEOUT)
        except requests.RequestException as error:
            raise SpotifyError(OFFLINE, "OFFLINE") from error
        if reply.status_code in (400, 401):
            raise SpotifyError(rejected, "AUTH", reply.status_code)
        if not reply.ok:
            raise SpotifyError(f"Spotify login failed ({reply.status_code}). Try again.", "SERVER", reply.status_code)
        body = reply.json()
        self.access = body["access_token"]
        self.expires = time.time() + body.get("expires_in", 3600) - 60
        if body.get("refresh_token"):
            self.store.save_token(body["refresh_token"])

    def token(self):
        with self.lock:
            if not self.access or time.time() >= self.expires:
                refresh, client_id = self.store.token(), self.store.get("client_id")
                if not refresh or not client_id:
                    raise SpotifyError(EXPIRED, "AUTH", 401)
                self._exchange({"grant_type": "refresh_token", "refresh_token": refresh, "client_id": client_id},
                               EXPIRED)
            return self.access

    def invalidate(self, token):
        with self.lock:
            if self.access == token:
                self.access = None

    def login(self, client_id):
        self.cancelled.clear()
        verifier, state = secrets.token_urlsafe(48), secrets.token_urlsafe(16)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        try:
            server = CallbackServer(("127.0.0.1", REDIRECT_PORT), Callback)
        except OSError as error:
            raise SpotifyError(f"Another program is using port {REDIRECT_PORT}. Close it and try again.",
                               "PORT") from error
        deadline = time.monotonic() + LOGIN_TIMEOUT
        with server:
            webbrowser.open(AUTHORIZE + "?" + urllib.parse.urlencode({
                "client_id": client_id, "response_type": "code", "redirect_uri": REDIRECT, "scope": SCOPES,
                "code_challenge_method": "S256", "code_challenge": challenge, "state": state}))
            while server.reply is None:
                if self.cancelled.is_set():
                    raise SpotifyError("Connecting was cancelled.", "CANCELLED")
                if time.monotonic() > deadline:
                    raise SpotifyError("The browser step took too long. Press Connect to try again.", "TIMEOUT")
                server.handle_request()
        reply = server.reply
        if reply.get("state") != state:
            raise SpotifyError("The reply from Spotify didn't match. Press Connect to try again.", "AUTH")
        if reply.get("error") == "access_denied":
            raise SpotifyError("Access was declined in the browser. Press Connect to try again.", "CANCELLED")
        if "code" not in reply:
            raise SpotifyError(f"Spotify returned an error: {reply.get('error', 'no code')}.", "AUTH")
        with self.lock:
            self._exchange({"grant_type": "authorization_code", "code": reply["code"], "redirect_uri": REDIRECT,
                            "client_id": client_id, "code_verifier": verifier}, REJECTED)
        self.store.set(client_id=client_id)

    def check(self, client_id):
        """True or False when Spotify knows if the Client ID exists, None when that can't be found out."""
        try:
            reply = requests.post(TOKEN, timeout=TIMEOUT, data={
                "grant_type": "authorization_code", "code": "check", "redirect_uri": REDIRECT,
                "client_id": client_id, "code_verifier": "c" * 43})
            return {"invalid_client": False, "invalid_grant": True}.get(reply.json().get("error"))
        except (requests.RequestException, ValueError, AttributeError):
            return None

    def sign_out(self):
        with self.lock:
            self.access = None
            self.store.save_token(None)


class Spotify:
    def __init__(self, auth):
        self.auth = auth
        self.local = threading.local()
        self.gate = threading.Lock()
        self.open_at = 0.0
        self.on_wait = lambda seconds: None

    def _session(self):
        if not hasattr(self.local, "session"):
            self.local.session = requests.Session()
        return self.local.session

    def _pause(self, seconds):
        with self.gate:
            self.open_at = max(self.open_at, time.monotonic() + seconds)
        if seconds > 3:
            self.on_wait(seconds)

    def call(self, method, path, params=None, body=None, data=None, headers=None):
        """Send one request. All threads share the same pause when Spotify asks the app to slow down.

        Reads are sent again after a dropped connection or a server error. Changes are not, because they may
        already have been made: the caller has to look before trying again.
        """
        refreshed, tries, waited = False, 0, 0.0
        while True:
            pause = self.open_at - time.monotonic()
            if pause > 0:
                waited += pause
                if waited > MAX_WAIT:
                    raise SpotifyError("Spotify asked the app to slow down. Try again in a minute.", "BUSY", 429)
                time.sleep(pause)
            token = self.auth.token()
            tries += 1
            try:
                reply = self._session().request(method, API + path, params=params, json=body, data=data,
                                                timeout=TIMEOUT,
                                                headers={"Authorization": f"Bearer {token}", **(headers or {})})
            except requests.RequestException as error:
                if method == "GET" and tries < TRIES:
                    time.sleep(0.4 * tries)
                    continue
                raise SpotifyError(OFFLINE, "OFFLINE", sure=isinstance(error, requests.ConnectTimeout)) from error
            if reply.status_code < 400:
                try:
                    return reply.json() if reply.content else {}
                except ValueError:
                    return {}
            if reply.status_code == 401 and not refreshed:
                self.auth.invalidate(token)
                refreshed = True
                continue
            reason, message = self._details(reply)
            if reply.status_code == 429 and reason != "QUOTA_EXCEEDED":
                wait = self._retry_after(reply)
                if wait > MAX_WAIT or tries >= TRIES:
                    raise SpotifyError(f"Spotify asked the app to wait {max(1, round(wait / 60))} min. "
                                       "Try again later.", "BUSY", 429)
                self._pause(wait)
                continue
            if reply.status_code >= 500 and method == "GET" and tries < TRIES:
                time.sleep(0.4 * tries)
                continue
            raise self._error(reply.status_code, reason, message)

    @staticmethod
    def _retry_after(reply):
        try:
            return max(1.0, float(reply.headers.get("Retry-After", 5)))
        except ValueError:
            return 5.0

    @staticmethod
    def _details(reply):
        try:
            error = reply.json().get("error")
        except (ValueError, AttributeError):
            return "", ""
        if isinstance(error, dict):
            return error.get("reason") or "", error.get("message") or ""
        return "", str(error or "")

    @staticmethod
    def _error(status, reason, message):
        if status == 401:
            return SpotifyError(EXPIRED, "AUTH", status)
        if reason in REASONS:
            return SpotifyError(REASONS[reason], reason, status)
        if status == 403 and message.startswith("Player command failed"):
            return SpotifyError("Spotify didn't allow that on the current device right now.", "PLAYER", status)
        if status == 403:
            return SpotifyError(FORBIDDEN, "FORBIDDEN", status)
        if status == 404:
            return SpotifyError("Spotify can't find that any more.", "MISSING", status)
        return SpotifyError(f"Spotify returned an error ({status}). {message}".strip(), "SERVER" if status >= 500 else
                            "REFUSED", status, sure=status < 500)

    def image(self, url):
        try:
            reply = self._session().get(url, timeout=TIMEOUT)
            reply.raise_for_status()
        except requests.RequestException as error:
            raise SpotifyError(OFFLINE, "OFFLINE") from error
        return reply.content

    # Reading

    def me(self):
        return self.call("GET", "/me")

    def playlists(self, offset=0):
        return self.call("GET", "/me/playlists", {"limit": LIBRARY_PAGE, "offset": offset})

    def playlist(self, pid):
        return self.call("GET", f"/playlists/{pid}", {"fields": PLAYLIST_FIELDS})

    def snapshot(self, pid):
        data = self.call("GET", f"/playlists/{pid}", {"fields": "snapshot_id,items(total)"})
        return data.get("snapshot_id") or "", (data.get("items") or {}).get("total") or 0

    def items(self, pid, offset=0):
        return self.call("GET", f"/playlists/{pid}/items", {"limit": PAGE, "offset": offset, "fields": ITEM_FIELDS})

    def liked(self, offset=0):
        return self.call("GET", "/me/tracks", {"limit": LIBRARY_PAGE, "offset": offset})

    def top(self, time_range, offset=0):
        return self.call("GET", "/me/top/tracks",
                         {"limit": LIBRARY_PAGE, "offset": offset, "time_range": time_range})

    def recent(self):
        return self.call("GET", "/me/player/recently-played", {"limit": LIBRARY_PAGE})

    def album(self, album_id):
        return self.call("GET", f"/albums/{album_id}")

    def search(self, query, offset=0, limit=SEARCH_PAGE):
        return self.call("GET", "/search", {"q": query[:250], "type": "track", "limit": limit,
                                            "offset": offset}).get("tracks") or {}

    def are_liked(self, uris):
        result = []
        for batch in chunks(uris, LIBRARY_BATCH):
            result += self.call("GET", "/me/library/contains", {"uris": ",".join(batch)})
        return result

    # Changing. `snapshot` is the version of the playlist the change is meant for.

    def add(self, pid, uris, position):
        return self.call("POST", f"/playlists/{pid}/items", body={"uris": uris, "position": position}).get("snapshot_id") or ""

    def remove(self, pid, uris, snapshot):
        return self.call("DELETE", f"/playlists/{pid}/items", body={
            "items": [{"uri": uri} for uri in uris], "snapshot_id": snapshot}).get("snapshot_id") or ""

    def move(self, pid, start, before, length, snapshot):
        return self.call("PUT", f"/playlists/{pid}/items", body={
            "range_start": start, "insert_before": before, "range_length": length,
            "snapshot_id": snapshot}).get("snapshot_id") or ""

    def create(self, name, description="", public=False):
        return self.call("POST", "/me/playlists", body={"name": name, "description": description, "public": public})

    def edit(self, pid, details):
        self.call("PUT", f"/playlists/{pid}", body=details)

    def upload_cover(self, pid, jpeg):
        self.call("PUT", f"/playlists/{pid}/images", data=base64.b64encode(jpeg), headers={"Content-Type": "image/jpeg"})

    def save(self, uris, saved=True):
        """Save or remove songs in Liked Songs. Playlists are followed and deleted the same way."""
        for batch in chunks(uris, LIBRARY_BATCH):
            self.call("PUT" if saved else "DELETE", "/me/library", {"uris": ",".join(batch)})

    # Playing

    def playback(self):
        return self.call("GET", "/me/player", {"additional_types": "episode"})

    def devices(self):
        return self.call("GET", "/me/player/devices").get("devices") or []

    def play(self, body=None):
        try:
            self.call("PUT", "/me/player/play", body=body)
        except SpotifyError as error:
            ready = [device["id"] for device in self.devices() if device.get("id") and not device.get("is_restricted")
                     ] if error.reason == "NO_ACTIVE_DEVICE" else []
            if not ready:
                raise
            self.call("PUT", "/me/player/play", {"device_id": ready[0]}, body)

    def pause(self):
        self.call("PUT", "/me/player/pause")

    def skip(self, forward=True):
        self.call("POST", f"/me/player/{'next' if forward else 'previous'}")

    def seek(self, position):
        self.call("PUT", "/me/player/seek", {"position_ms": int(position)})

    def shuffle(self, on):
        self.call("PUT", "/me/player/shuffle", {"state": "true" if on else "false"})

    def repeat(self, mode):
        self.call("PUT", "/me/player/repeat", {"state": mode})

    def volume(self, percent):
        self.call("PUT", "/me/player/volume", {"volume_percent": int(percent)})

    def transfer(self, device_id, play):
        self.call("PUT", "/me/player", body={"device_ids": [device_id], "play": play})

    def queue(self):
        return self.call("GET", "/me/player/queue")

    def add_to_queue(self, uri):
        self.call("POST", "/me/player/queue", {"uri": uri})
