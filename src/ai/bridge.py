"""The process an AI app starts: it speaks MCP on its standard input and output.

It answers questions about the tools by itself and passes tool calls on to the running app. It must start fast, so it
imports neither Qt nor the rest of the app.
"""

import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client
from pathlib import Path

from ai.tools import INSTRUCTIONS, TOOLS
from version import VERSION

VERSIONS = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
FOLDER = Path(os.environ.get("APPDATA") or Path.home()) / "EZ-Playlist-Manager"
START_TIMEOUT = 25
OFF = "AI control is off. Ask the user to open EZ-Playlist-Manager, choose Connect AI and turn it on."


class Unavailable(Exception):
    pass


def read(name):
    try:
        return json.loads((FOLDER / name).read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def launch():
    """Start the app from Explorer, because a program started by a packaged AI app gets its own copy of AppData."""
    if getattr(sys, "frozen", False):
        subprocess.Popen([Path(os.environ["SystemRoot"]) / "explorer.exe", sys.executable])
    else:
        subprocess.Popen([sys.executable, sys.argv[0]])


class Bridge:
    def __init__(self, source, target):
        self.source, self.target = source, target
        self.lock, self.local = threading.Lock(), threading.local()
        self.pool = ThreadPoolExecutor(4)
        self.starting, self.launched = threading.Lock(), float("-inf")
        self.client = "AI"

    def send(self, message):
        with self.lock:
            self.target.write(json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False).encode() + b"\n")
            self.target.flush()

    def run(self):
        for line in self.source:
            if not line.strip():
                continue
            try:
                message = json.loads(line)
                method, number = message.get("method"), message.get("id")
            except (ValueError, AttributeError):
                self.send({"id": None, "error": {"code": -32700, "message": "That isn't a JSON-RPC message."}})
                continue
            if method and number is not None:
                self.handle(number, method, message.get("params") or {})
        os._exit(0)

    def handle(self, number, method, params):
        if method == "initialize":
            info = params.get("clientInfo") or {}
            self.client = info.get("name") or "AI"
            wanted = params.get("protocolVersion")
            self.send({"id": number, "result": {
                "protocolVersion": wanted if wanted in VERSIONS else VERSIONS[0], "capabilities": {"tools": {}},
                "serverInfo": {"name": "ez-playlist-manager", "title": "EZ-Playlist-Manager", "version": VERSION},
                "instructions": INSTRUCTIONS}})
            self.pool.submit(self.hello)
        elif method == "ping":
            self.send({"id": number, "result": {}})
        elif method == "tools/list":
            self.send({"id": number, "result": {"tools": TOOLS}})
        elif method == "tools/call" and params.get("name") in {tool["name"] for tool in TOOLS}:
            self.pool.submit(self.call, number, params["name"], params.get("arguments") or {})
        elif method == "tools/call":
            self.send({"id": number, "error": {"code": -32602, "message": f"There is no tool {params.get('name')}."}})
        else:
            self.send({"id": number, "error": {"code": -32601, "message": f"{method} is not supported."}})

    def hello(self):
        """Show up in the app's status bar, if the app is open."""
        try:
            self.connect()
        except (Unavailable, OSError):
            pass

    def connect(self):
        """This thread's connection to the app, or None when the app isn't running with AI control on."""
        connection = getattr(self.local, "connection", None)
        if connection:
            return connection
        place = read("ai.json")
        try:
            connection = Client(place["pipe"], "AF_PIPE", bytes.fromhex(place["key"]))
            connection.send_bytes(json.dumps({"client": self.client}).encode())
        except (KeyError, OSError, EOFError, AuthenticationError):
            return None
        self.local.connection = connection
        return connection

    def reach(self):
        connection = self.connect()
        if connection:
            return connection
        if not read("settings.json").get("ai"):
            raise Unavailable(OFF)
        with self.starting:  # Several calls can come in at once, and only the first one may open the app.
            if time.monotonic() - self.launched > START_TIMEOUT:
                launch()
                self.launched = time.monotonic()
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline:
            time.sleep(0.3)
            connection = self.connect()
            if connection:
                self.launched = float("-inf")
                return connection
        raise Unavailable("EZ-Playlist-Manager isn't ready. Ask the user to open it and check that Spotify is connected.")

    def ask(self, tool, arguments):
        request = json.dumps({"tool": tool, "arguments": arguments}).encode()
        for _ in range(3):
            connection = self.reach()
            try:
                connection.send_bytes(request)
            except OSError:
                self.local.connection = None
                continue
            try:
                reply = json.loads(connection.recv_bytes())
                if not reply.get("closed"):
                    return reply
                self.local.connection = None
            except (OSError, EOFError):
                self.local.connection = None
                return {"error": "EZ-Playlist-Manager was closed during the call, so the change may not have been made. "
                                 "Check the playlist before you try again."}
        raise Unavailable("EZ-Playlist-Manager can't be reached. Ask the user to open it.")

    def call(self, number, tool, arguments):
        try:
            reply = self.ask(tool, arguments)
        except Unavailable as error:
            reply = {"error": str(error)}
        except Exception as error:
            reply = {"error": f"Something went wrong: {error}"}
        if "error" in reply:
            result = {"content": [{"type": "text", "text": reply["error"]}], "isError": True}
        else:
            text = json.dumps(reply["answer"], ensure_ascii=False, separators=(",", ":"))
            result = {"content": [{"type": "text", "text": text}], "structuredContent": reply["answer"], "isError": False}
        self.send({"id": number, "result": result})


def main():
    """The installed app has no console, so sys.stdin and sys.stdout can be missing. The pipes are always there."""
    Bridge(open(0, "rb"), open(1, "wb")).run()
