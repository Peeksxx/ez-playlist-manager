"""Settings, cached songs and cover art in the user's AppData folder, and the login in Credential Manager."""

import json
import os
import secrets
import threading
import time
from pathlib import Path

import keyring
from keyring.errors import KeyringError

APP_NAME = "EZ-Playlist-Manager"
OLD_NAME = "Simple Playlist Manager"
CACHE_VERSION = 3


def app_folder(name=APP_NAME):
    return Path(os.environ.get("APPDATA") or Path.home()) / name


def patiently(action, attempts=12):
    """Run a file operation, waiting briefly when antivirus or a backup tool holds the file."""
    for attempt in range(attempts):
        try:
            return action()
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.02 * (attempt + 1))


def write_atomic(path, data):
    temporary = path.with_name(f"{path.name}.{secrets.token_hex(6)}.tmp")
    try:
        temporary.write_bytes(data)
        patiently(lambda: os.replace(temporary, path))
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


class Store:
    def __init__(self, root=None):
        self.root = Path(root or app_folder())
        self.art = self.root / "art"
        self.cache = self.root / "cache"
        for folder in (self.art, self.cache):
            folder.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.settings = self._read(self.root / "settings.json") or {}

    @staticmethod
    def _read(path):
        try:
            data = json.loads(patiently(lambda: path.read_text("utf-8")))
        except FileNotFoundError:
            return None
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    def _write(self, path, data):
        with self.lock:
            write_atomic(path, json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    def get(self, key, default=None):
        with self.lock:
            return self.settings.get(key, default)

    def set(self, **values):
        with self.lock:
            self.settings.update(values)
            self._write(self.root / "settings.json", self.settings)

    def load(self, name):
        data = self._read(self.cache / f"{name}.json")
        return data if data and data.get("version") == CACHE_VERSION else None

    def save(self, name, **data):
        self._write(self.cache / f"{name}.json", {"version": CACHE_VERSION, **data})

    def drop(self, name):
        patiently(lambda: (self.cache / f"{name}.json").unlink(missing_ok=True))

    def clear(self):
        """Delete all saved lists and covers. A change that still has to be finished is kept."""
        with self.lock:
            for folder in (self.cache, self.art):
                for file in folder.iterdir():
                    if file.name == "unfinished.json":
                        continue
                    try:
                        file.unlink()
                    except OSError:
                        pass

    # The login

    def token(self):
        try:
            return keyring.get_password(APP_NAME, "refresh_token")
        except KeyringError:
            return None

    def save_token(self, token):
        try:
            if token:
                keyring.set_password(APP_NAME, "refresh_token", token)
            else:
                keyring.delete_password(APP_NAME, "refresh_token")
        except KeyringError:
            if token:
                raise

    def adopt_old_login(self):
        """Move the login over from Simple Playlist Manager, the earlier name of this app."""
        if self.get("client_id") or self.get("adopted"):
            return
        self.set(adopted=True)
        old = self._read(app_folder(OLD_NAME) / "settings.json") or {}
        try:
            token = keyring.get_password(OLD_NAME, "refresh_token")
            if not token or not old.get("client_id"):
                return
            keyring.set_password(APP_NAME, "refresh_token", token)
            self.set(client_id=old["client_id"])
            for name in ("refresh_token", "mcp_token"):
                if keyring.get_password(OLD_NAME, name):
                    keyring.delete_password(OLD_NAME, name)
        except KeyringError:
            pass
