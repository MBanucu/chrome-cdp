"""Talking to one Chrome tab: discovery over HTTP, everything else over CDP.

Discovery is `GET /json/list` on the forwarded port; it returns every target
Chrome is hosting (26 of them on a phone that has been used for a while), and
only the ones with `"type": "page"` can be driven. Chrome 159 no longer
creates tabs over HTTP (`PUT /json/new` answers 500), so the way to a new page
is an existing target, not this module.
"""

import base64
import json
import urllib.error
import urllib.request

from .ws import WebSocket, WebSocketError

__all__ = ["CdpError", "Session", "list_targets", "pick_target", "screenshot_size"]


class CdpError(RuntimeError):
    """Chrome refused the command, or the page never got there."""


def _http(port, path, timeout=10):
    url = f"http://127.0.0.1:{port}{path}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise CdpError(f"{path}: HTTP {error.code}")
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise CdpError(
            f"cannot reach Chrome on 127.0.0.1:{port} ({error}). "
            "Is Chrome running and is the adb forward up? Start Chrome with:\n"
            "  adb shell monkey -p com.android.chrome -c android.intent.category.LAUNCHER 1")


def list_targets(port):
    """Every driveable page target, in Chrome's own order."""
    targets = _http(port, "/json/list")
    return [t for t in targets if t.get("type") == "page"]


def pick_target(targets, which=None):
    """Choose a target by index, id prefix, URL/title substring, or `new`."""
    if not targets:
        raise CdpError("Chrome has no page targets; open a tab first")
    if not which:
        return targets[0]
    if which == "new":
        for target in targets:
            url = target.get("url", "")
            if url.startswith(("chrome-native://newtab", "chrome://newtab",
                               "about:blank", "chrome-native://phone")):
                return target
        raise CdpError(
            "no spare new-tab target; pass --tab with an index from `chrome-cdp tabs` "
            "and navigate that one instead")
    if which.isdigit():
        index = int(which)
        if not 1 <= index <= len(targets):
            raise CdpError(f"index {index} out of range: {len(targets)} page targets")
        return targets[index - 1]
    for target in targets:
        identifier = target.get("id", "")
        if identifier == which or identifier.startswith(which):
            return target
    for target in targets:
        haystack = f"{target.get('url', '')} {target.get('title', '')}".lower()
        if which.lower() in haystack:
            return target
    raise CdpError(f"no page target matches {which!r}")


class Session:
    """A CDP conversation with one target."""

    def __init__(self, port, target, timeout=25.0):
        self.target = target
        self._next = 0
        url = f"ws://127.0.0.1:{port}/devtools/page/{target['id']}"
        try:
            self.ws = WebSocket(url, timeout=timeout)
        except (OSError, WebSocketError) as error:
            raise CdpError(f"cannot open {url}: {error}")

    def call(self, method, **params):
        self._next += 1
        call_id = self._next
        self.ws.send(json.dumps({"id": call_id, "method": method, "params": params}))
        while True:
            message = json.loads(self.ws.recv())
            if message.get("id") != call_id:
                continue  # an event; a one-shot client does not need them
            if "error" in message:
                raise CdpError(f"{method}: {message['error'].get('message')}")
            return message.get("result", {})

    def evaluate(self, expression):
        result = self.call(
            "Runtime.evaluate",
            expression=expression,
            returnByValue=True,
            awaitPromise=True,
            userGesture=True,
        )
        details = result.get("exceptionDetails")
        if details:
            text = (details.get("exception") or {}).get("description") or details.get("text")
            raise CdpError(f"page threw: {text}")
        return result.get("result", {}).get("value")

    # Deliberately no `Page.bringToFront`: on Android it does not change which
    # tab is selected, and on a hidden tab Chrome does not answer the command at
    # all - the call hangs until the socket times out. Raising the window is
    # `adb shell monkey -p com.android.chrome ...` when it is needed.

    def navigate(self, url):
        self.call("Page.navigate", url=url)

    def insert_text(self, text):
        self.call("Input.insertText", text=text)

    def press(self, key, code, virtual_key, text=""):
        # A key that produces a character goes out as one `keyDown` carrying the
        # text (what Puppeteer does); a bare `rawKeyDown` plus a `char` event
        # reaches the DOM but does not make Google submit its search box.
        base = {"key": key, "code": code,
                "windowsVirtualKeyCode": virtual_key,
                "nativeVirtualKeyCode": virtual_key}
        if text:
            self.call("Input.dispatchKeyEvent", type="keyDown",
                      text=text, unmodifiedText=text, **base)
        else:
            self.call("Input.dispatchKeyEvent", type="rawKeyDown", **base)
        self.call("Input.dispatchKeyEvent", type="keyUp", **base)

    def screenshot(self, beyond_viewport=False):
        result = self.call(
            "Page.captureScreenshot",
            format="png",
            captureBeyondViewport=beyond_viewport,
        )
        return base64.b64decode(result["data"])

    def close(self):
        self.ws.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def screenshot_size(png):
    """(width, height) from a PNG's IHDR, so a capture can be sanity-checked."""
    if len(png) < 24 or png[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    width = int.from_bytes(png[16:20], "big")
    height = int.from_bytes(png[20:24], "big")
    return width, height
