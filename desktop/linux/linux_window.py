"""GTK host using the distribution's WebKitGTK and PyGObject."""

import argparse
import json
import queue
import subprocess
import sys
import threading
from pathlib import Path

try:
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gio, GLib, Gtk
except (ImportError, ValueError) as error:
    sys.exit(f"Treex requires python3-gi and GTK 3: {error}")


def alert(message):
    dialog = Gtk.MessageDialog(message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.CLOSE, text="Treex")
    dialog.format_secondary_text(message)
    dialog.run()
    dialog.destroy()


try:
    gi.require_version("WebKit2", "4.1")
    gi.require_version("Soup", "3.0")
    from gi.repository import Soup, WebKit2
except (ImportError, ValueError) as error:
    alert(f"Install WebKitGTK 4.1 (gir1.2-webkit2-4.1).\n{error}")
    sys.exit(1)

HOME = "treex-linux://app/"
WEB = Path(__file__).resolve().parent / "web"
ASSETS = json.loads((WEB / "manifest.json").read_text(encoding="utf-8"))


def resource(request, *_):
    uri = request.get_uri()
    entry = ASSETS.get(uri[len(HOME) - 1:]) if uri.startswith(HOME) else None
    try:
        if not entry or request.get_http_method() != "GET":
            raise ValueError()
        path = (WEB / entry["file"]).resolve()
        path.relative_to(WEB)
        body = path.read_bytes()
    except (OSError, ValueError):
        request.finish_error(GLib.Error.new_literal(Gio.io_error_quark(), "Unavailable", Gio.IOErrorEnum.NOT_FOUND))
        return
    stream = Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(body))
    response = WebKit2.URISchemeResponse.new(stream, len(body))
    headers = Soup.MessageHeaders.new(Soup.MessageHeadersType.RESPONSE)
    headers.append("Access-Control-Allow-Origin", "*")
    headers.append("Content-Security-Policy", "default-src 'self' treex-linux:; connect-src 'none'; frame-src 'none'; object-src 'none'")
    response.set_http_headers(headers)
    response.set_content_type(entry["mime"] + "; charset=utf-8")
    request.finish_with_response(response)


def policy(view, decision, kind):
    if kind == WebKit2.PolicyDecisionType.NAVIGATION_ACTION and decision.get_request().get_uri() == HOME:
        return False
    if kind == WebKit2.PolicyDecisionType.RESPONSE:
        return False
    decision.ignore()
    return True


def trim_menu(view, menu, *_):
    """Leave only text actions. Reloading and page history make no sense in a single-page window."""
    actions = WebKit2.ContextMenuAction
    for item in menu.get_items():
        if item.get_stock_action() in (actions.GO_BACK, actions.GO_FORWARD, actions.STOP, actions.RELOAD):
            menu.remove(item)
    return not menu.get_n_items()


def run(command, data):
    window = Gtk.Window(title="Treex")
    try:
        window.set_icon_from_file(str(WEB / "assets/app-icon.png"))
    except GLib.Error as error:
        print(error, file=sys.stderr)
    state = data / "window.json"
    try:
        size = json.loads(state.read_text(encoding="utf-8"))
        width, height = int(size["width"]), int(size["height"])
        if not (800 <= width <= 16384 and 540 <= height <= 16384):
            raise ValueError()
    except (OSError, KeyError, ValueError, TypeError, OverflowError):
        width, height = 1240, 800
    window.set_default_size(width, height)
    window.set_size_request(800, 540)
    context = WebKit2.WebContext.new_ephemeral()
    context.register_uri_scheme("treex-linux", resource)
    security = context.get_security_manager()
    security.register_uri_scheme_as_cors_enabled("treex-linux")
    security.register_uri_scheme_as_secure("treex-linux")
    view = WebKit2.WebView.new_with_context(context)
    view.connect("decide-policy", policy)
    view.connect("context-menu", trim_menu)
    view.connect("web-process-terminated", lambda *_: None if closing else view.load_uri(HOME))
    manager = view.get_user_content_manager()
    pending = queue.SimpleQueue()
    closing = False

    def reply(identifier, result):
        if not closing and view.get_uri() == HOME:
            script = f"window.treexReply?.({identifier},{json.dumps(result)})"
            view.evaluate_javascript(script, -1, None, None, None, None, None)

    def receive(manager, message):
        if closing or view.get_uri() != HOME:
            return
        packet = json.loads(message.get_js_value().to_string())
        identifier, request = packet["id"], packet["request"]
        if type(identifier) is not int or not isinstance(request, dict):
            return
        if request.get("target") == "/clipboard" and request.get("method") == "PUT":
            clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
            clipboard.set_text(request["text"], -1)
            clipboard.store()
            reply(identifier, {"status": 200})
        else:
            pending.put({**request, "id": identifier})

    def fail():
        nonlocal closing
        if not closing:
            closing = True
            alert("Treex backend stopped. Check write access and close other instances using this data folder.")
            window.destroy()

    def receive_replies():
        try:
            for line in backend.stdout:
                result = json.loads(line)
                GLib.idle_add(reply, result["id"], result)
        except (OSError, ValueError, KeyError):
            GLib.idle_add(fail)

    def send_requests():
        try:
            while (request := pending.get()) is not None:
                backend.stdin.write(json.dumps(request, ensure_ascii=False).encode() + b"\n")
                backend.stdin.flush()
        except (OSError, ValueError):
            GLib.idle_add(fail)
        finally:
            backend.stdin.close()

    def watch():
        backend.wait()
        GLib.idle_add(fail)

    def close(*args):
        nonlocal closing
        closing = True
        pending.put(None)
        Gtk.main_quit()

    def save_size(window, event):
        width, height = window.get_size()
        try:
            # Write a fresh file so a broken portable folder cannot redirect writes.
            import tempfile
            with tempfile.NamedTemporaryFile(dir=data, mode="w", delete=False) as output:
                json.dump({"width": width, "height": height}, output)
            Path(output.name).replace(state)
        except OSError as error:
            print(error, file=sys.stderr)
        return False

    manager.connect("script-message-received::linux", receive)
    manager.register_script_message_handler("linux")
    window.connect("delete-event", save_size)
    window.connect("destroy", close)
    window.add(view)
    backend = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    threading.Thread(target=send_requests, daemon=True).start()
    threading.Thread(target=receive_replies, daemon=True).start()
    threading.Thread(target=watch, daemon=True).start()
    view.load_uri(HOME)
    window.show_all()
    Gtk.main()
    backend.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("executable", type=Path)
    parser.add_argument("--root")
    args = parser.parse_args()
    data = args.executable.parent / "Treex Data"
    run([str(args.executable), "--backend", "--data-dir", str(data)] +
        (["--root", args.root] if args.root else []), data)
