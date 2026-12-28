"""Starts the window, the bridge for AI apps (--mcp), or the clean-up that the uninstaller asks for."""

import shutil
import sys


def disconnect_ai():
    from ai.connect import ClaudeDesktop, ConnectError, apps
    for app in apps():
        try:
            # Claude Desktop can have two settings files, and only one of them may still list the app.
            if app.connected() or isinstance(app, ClaudeDesktop):
                app.disconnect()
        except ConnectError:
            pass


def delete_data():
    from core.store import Store
    store = Store()
    store.save_token(None)
    shutil.rmtree(store.root, ignore_errors=True)


def main():
    options = sys.argv[1:]
    if "--mcp" in options:
        from ai.bridge import main as run
    elif "--disconnect-ai" in options:
        run = disconnect_ai
    elif "--delete-data" in options:
        run = delete_data
    else:
        from ui.app import main as run
    run()


if __name__ == "__main__":
    main()
