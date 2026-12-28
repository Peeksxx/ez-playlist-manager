"""Adds this app to AI apps on this computer, and takes it out again."""

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

from core.store import write_atomic

NAME = "ez-playlist-manager"
OLD_NAME = "simple-playlist-manager"


class ConnectError(Exception):
    pass


def command():
    """How an AI app starts the bridge."""
    if getattr(sys, "frozen", False):
        return sys.executable, ["--mcp"]
    return sys.executable, [str(Path(__file__).resolve().parents[1] / "main.py"), "--mcp"]


def read(path):
    try:
        return path.read_text("utf-8-sig")
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeError) as error:
        raise ConnectError(f"{path} can't be read. {error}") from error


class Codex:
    name, restart = "ChatGPT and Codex", "Restart ChatGPT or Codex to finish."

    def __init__(self):
        self.path = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"

    def found(self):
        return self.path.parent.is_dir()

    def connected(self):
        try:
            return NAME in (tomllib.loads(read(self.path)).get("mcp_servers") or {})
        except (ConnectError, ValueError):
            return False

    def _without(self, text):
        """The file without our tables. Everything else stays exactly as the user wrote it."""
        lines, skip = [], False
        for text_line in text.splitlines(keepends=True):
            header = re.match(r"\s*\[+\s*([^\]]+?)\s*\]", text_line)
            if header:
                names = [part.strip(" \"'") for part in header[1].split(".")]
                skip = names[:1] == ["mcp_servers"] and names[1:2] in ([NAME], [OLD_NAME])
            if not skip or text_line.lstrip().startswith("#"):
                lines.append(text_line)
        return "".join(lines).rstrip()

    def _write(self, text):
        try:
            tomllib.loads(text)
        except ValueError as error:
            raise ConnectError(f"{self.path} has a mistake in it, so it was left as it is. {error}") from error
        try:
            write_atomic(self.path, text.encode())
        except OSError as error:
            raise ConnectError(f"{self.path} can't be changed. {error}") from error

    def connect(self):
        program, arguments = command()
        text = self._without(read(self.path))
        self._write((text + "\n\n" if text else "") + "\n".join([
            f"[mcp_servers.{NAME}]", f"command = {json.dumps(program)}", f"args = {json.dumps(arguments)}",
            "startup_timeout_sec = 30", "tool_timeout_sec = 300"]) + "\n")

    def disconnect(self):
        text = self._without(read(self.path))
        self._write(text + "\n" if text else "")


class ClaudeCode:
    name, restart = "Claude Code", "Start a new Claude Code session to use it."

    def __init__(self):
        self.path = Path.home() / ".claude.json"
        self.program = shutil.which("claude")

    def found(self):
        return bool(self.program)

    def connected(self):
        try:
            return self.found() and NAME in (json.loads(read(self.path) or "{}").get("mcpServers") or {})
        except (ConnectError, ValueError):
            return False

    def _run(self, *arguments):
        try:
            done = subprocess.run([self.program, "mcp", *arguments], capture_output=True, text=True, timeout=60,
                                  stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ConnectError(f"Claude Code didn't answer. {error}") from error
        if done.returncode:
            raise ConnectError((done.stderr or done.stdout).strip() or "Claude Code refused the change.")

    def connect(self):
        if self.connected():
            self.disconnect()
        program, arguments = command()
        self._run("add", "--scope", "user", NAME, "--", program, *arguments)

    def disconnect(self):
        self._run("remove", "--scope", "user", NAME)


class ClaudeDesktop:
    name, restart = "Claude Desktop", "Quit Claude from its tray icon and open it again to finish."

    def __init__(self):
        """The Store version of Claude Desktop keeps its settings in a folder of its own."""
        places = [Path(os.environ.get("APPDATA", "")) / "Claude"]
        places += Path(os.environ.get("LOCALAPPDATA", "")).glob("Packages/Claude_*/LocalCache/Roaming/Claude")
        self.paths = [place / "claude_desktop_config.json" for place in places if place.is_dir()]

    def found(self):
        return bool(self.paths)

    def connected(self):
        try:
            return self.found() and all(NAME in (json.loads(read(path) or "{}").get("mcpServers") or {})
                                        for path in self.paths)
        except (ConnectError, ValueError, AttributeError):
            return False

    def _change(self, entry):
        for path in self.paths:
            try:
                settings = json.loads(read(path) or "{}")
                servers = settings.setdefault("mcpServers", {})
                if not entry and not {NAME, OLD_NAME} & set(servers):
                    continue
                for name in (NAME, OLD_NAME):
                    servers.pop(name, None)
            except (ValueError, AttributeError, TypeError) as error:
                raise ConnectError(f"{path} has a mistake in it, so it was left as it is. {error}") from error
            if entry:
                servers[NAME] = entry
            try:
                write_atomic(path, json.dumps(settings, indent=2, ensure_ascii=False).encode())
            except OSError as error:
                raise ConnectError(f"{path} can't be changed. {error}") from error

    def connect(self):
        program, arguments = command()
        self._change({"command": program, "args": arguments})

    def disconnect(self):
        self._change(None)


def apps():
    return [Codex(), ClaudeCode(), ClaudeDesktop()]
