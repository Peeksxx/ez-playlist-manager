"""Takes tool calls from AI apps over a private named pipe while AI control is on.

AI apps don't connect here themselves. They start this app with --mcp, and that small process (bridge.py) speaks MCP
with them and passes the calls on. The pipe has a new random name and key every time, in a file only the user can read.
"""

import json
import secrets
import threading
import traceback
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Listener, answer_challenge, deliver_challenge

from ai.actions import Actions, ToolError
from ai.tools import check
from core.spotify import SpotifyError

NAMES = {"codex-mcp-client": "Codex", "claude-code": "Claude Code", "claude-ai": "Claude"}
MISTAKES = (AuthenticationError, EOFError, OSError, ValueError)


class Server:
    def __init__(self, library):
        self.library, self.actions = library, Actions(library)
        self.file = library.store.root / "ai.json"
        self.listener, self.connected, self.changed = None, {}, lambda: None
        self.lock = threading.Lock()

    def running(self):
        return self.listener is not None

    def clients(self):
        with self.lock:
            return sorted(set(self.connected.values()))

    def start(self):
        if self.listener:
            return
        address, key = rf"\\.\pipe\ez-playlist-manager-{secrets.token_hex(12)}", secrets.token_bytes(32)
        self.listener = Listener(address, "AF_PIPE")
        self.file.write_text(json.dumps({"pipe": address, "key": key.hex()}), "utf-8")
        threading.Thread(target=self._accept, args=(self.listener, key), daemon=True).start()
        self.changed()

    def stop(self):
        listener, self.listener = self.listener, None
        if not listener:
            return
        self.file.unlink(missing_ok=True)
        try:
            Client(listener.address, "AF_PIPE").close()
        except OSError:
            pass
        listener.close()
        with self.lock:
            self.connected = {}
        self.changed()

    def _accept(self, listener, key):
        while self.listener is listener:
            try:
                connection = listener.accept()
            except OSError:
                continue
            if self.listener is not listener:
                connection.close()
                return
            threading.Thread(target=self._serve, args=(connection, key, listener), daemon=True).start()

    def _serve(self, connection, key, listener):
        try:
            deliver_challenge(connection, key)
            answer_challenge(connection, key)
            name = json.loads(connection.recv_bytes(10_000))["client"]
            name = NAMES.get(name, str(name)[:40]) or "AI"
            with self.lock:
                self.connected[connection] = name
            self.changed()
            while self.listener is listener:
                if connection.poll(1):
                    request = json.loads(connection.recv_bytes(5_000_000))
                    answer = self._answer(request, name) if self.listener is listener else {"closed": True}
                    connection.send_bytes(json.dumps(answer).encode())
        except Exception as error:
            if not isinstance(error, MISTAKES):
                traceback.print_exc()
        finally:
            with self.lock:
                known = self.connected.pop(connection, None)
            connection.close()
            if known:
                self.changed()

    def _answer(self, request, name):
        problem = check(request["tool"], request["arguments"])
        if problem:
            return {"error": problem}
        try:
            answer, done = self.actions.run(request["tool"], request["arguments"], name)
        except (ToolError, SpotifyError) as error:
            return {"error": str(error)}
        except Exception as error:
            traceback.print_exc()
            return {"error": f"The app ran into a problem: {error}. Check the playlist before you try again."}
        if done:
            self.library.notify("ai", done)
        return {"answer": answer}
