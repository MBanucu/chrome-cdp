"""`chrome-cdp` - drive Chrome on an Android device from a shell.

    adb-visible phone  ->  adb forward  ->  127.0.0.1:<port>  ->  CDP

The commands are deliberately one-shot: an agent runs `chrome-cdp eval '...'`,
gets an answer, and the WebSocket is gone before the next process starts, so
there is no daemon to keep alive and nothing to restart when the adb server
does. `forward` is idempotent, and every other command calls it first.

Screenshots are the one thing to get right. `shot` captures the page only, at
its CSS viewport, with no browser chrome - but Chrome will not paint a page
when its window is in the background or the screen is off, and the capture
then times out. `screencap` is the whole-screen fallback (status bar, tab
strip, everything) and is where tap coordinates come from, because `input
tap` works in device pixels.

Tab selection is the other thing: `--tab` addresses a page, but Android shows
one tab at a time and the others stay `hidden`, so type into the tab that
`tabs` lists first unless you deliberately mean another one.
"""

import argparse
import os
import socket
import sys
import time

from . import adb, cdp

VERSION = "0.1.0"

#: Named keys worth having without spelling out a keymap.
KEYS = {
    "Enter": ("Enter", 13, "\r"),
    "Tab": ("Tab", 9, "\t"),
    "Escape": ("Escape", 27, ""),
    "Backspace": ("Backspace", 8, ""),
    "Delete": ("Delete", 46, ""),
    "Space": ("Space", 32, " "),
    "ArrowUp": ("ArrowUp", 38, ""),
    "ArrowDown": ("ArrowDown", 40, ""),
    "ArrowLeft": ("ArrowLeft", 37, ""),
    "ArrowRight": ("ArrowRight", 39, ""),
    "PageDown": ("PageDown", 34, ""),
    "PageUp": ("PageUp", 33, ""),
    "Home": ("Home", 36, ""),
    "End": ("End", 35, ""),
}

FOREGROUND = ("monkey", "-p", "com.android.chrome",
              "-c", "android.intent.category.LAUNCHER", "1")


def _session(args):
    """Resolve the device, make sure the forward is up, choose a tab."""
    serial = adb.resolve_serial(args.serial)
    port = adb.forward(serial, quiet=not args.verbose)
    target = cdp.pick_target(cdp.list_targets(port), args.tab)
    return serial, port, target


def _warn_if_hidden(port, target):
    """Say so on stderr when the page is not the tab Chrome has selected.

    `visibilityState` is a good but not perfect stand-in for "on screen": a
tab switcher, a new-tab page card or the soft keyboard can cover a tab that
is still `visible`. It is a reliable warning though - when it says `hidden`,
Enter really does nothing on pages that submit on Enter.

    Probed on a throwaway connection with a short timeout: Chrome sometimes
never answers a background tab at all, and that must not cost the caller the
whole command.
    """
    try:
        with cdp.Session(port, target, timeout=3.0) as probe:
            state = probe.evaluate("document.visibilityState")
    except (socket.timeout, TimeoutError, OSError, cdp.CdpError):
        return None
    if state == "hidden":
        print("warning: this tab is hidden - input reaches the page, but a page "
              "that submits on Enter (Google's search box) will ignore it. "
              "`chrome-cdp screencap out.png` shows what is really on screen.",
              file=sys.stderr)
    return state


def _print_targets(targets, as_json):
    if as_json:
        import json
        print(json.dumps([
            {"index": i + 1, "id": t.get("id"), "title": t.get("title"),
             "url": t.get("url")} for i, t in enumerate(targets)], indent=2))
        return
    for index, target in enumerate(targets, 1):
        title = (target.get("title") or "").strip() or "(untitled)"
        print(f"{index:>3}  {target.get('id', '')[:8]}  {title}\n     {target.get('url', '')}")


def cmd_forward(args):
    serial = adb.resolve_serial(args.serial)
    port = adb.forward(serial)
    print(port if args.port_only else f"{serial} chrome on 127.0.0.1:{port}")
    return 0


def cmd_tabs(args):
    serial = adb.resolve_serial(args.serial)
    port = adb.forward(serial, quiet=True)
    targets = cdp.list_targets(port)
    if args.json:
        _print_targets(targets, True)
    else:
        print(f"{len(targets)} page targets on {serial}", file=sys.stderr)
        _print_targets(targets, False)
    return 0


def cmd_eval(args):
    _, port, target = _session(args)
    with cdp.Session(port, target) as session:
        value = session.evaluate(args.expression)
    if isinstance(value, str):
        print(value)
    else:
        import json
        print(json.dumps(value))
    return 0


def cmd_go(args):
    _, port, target = _session(args)
    with cdp.Session(port, target) as session:
        session.navigate(args.url)
        deadline = time.time() + args.wait
        state = None
        while time.time() < deadline:
            state = session.evaluate("document.readyState")
            if state == "complete":
                break
            time.sleep(0.25)
        final = session.evaluate("location.href")
        title = session.evaluate("document.title")
        visibility = session.evaluate("document.visibilityState")
    print(f"{target.get('id', '')[:8]}  {title}  ({state}, {visibility})\n{final}")
    if visibility == "hidden":
        print("note: this tab is not the selected one, so its page is hidden; "
              "`chrome-cdp screencap out.png` shows what the screen has.",
              file=sys.stderr)
    return 0


def cmd_shot(args):
    _, port, target = _session(args)
    try:
        with cdp.Session(port, target, timeout=args.timeout) as session:
            png = session.screenshot(beyond_viewport=args.beyond)
    except (socket.timeout, TimeoutError):
        print(
            "the page did not paint: Chrome refuses Page.captureScreenshot while it is\n"
            "backgrounded or the screen is off. Bring it to the front and retry:\n"
            "  adb " + (f"-s {adb.resolve_serial(args.serial)} " if args.serial else "") +
            "shell " + " ".join(FOREGROUND) + "\n"
            "or use `chrome-cdp screencap out.png` for the whole screen.",
            file=sys.stderr)
        return 3
    _write(args.path, png)
    size = cdp.screenshot_size(png)
    dimensions = f"{size[0]}x{size[1]}" if size else "unknown size"
    print(f"{args.path}  {len(png)} bytes  {dimensions}  "
          f"page-only  {target.get('url', '')}")
    return 0


def cmd_type(args):
    _, port, target = _session(args)
    _warn_if_hidden(port, target)
    with cdp.Session(port, target) as session:
        if args.selector:
            import json
            selector = json.dumps(args.selector)
            session.evaluate(
                f"(() => {{ const el = document.querySelector({selector});"
                " if (!el) throw new Error('no element for the selector');"
                " el.focus(); return el.tagName; })()")
        session.insert_text(args.text)
    print(f"typed {len(args.text)} chars")
    return 0


def cmd_key(args):
    if args.name not in KEYS:
        print(f"unknown key {args.name!r}; known: {', '.join(sorted(KEYS))}",
              file=sys.stderr)
        return 2
    key, virtual, text = KEYS[args.name]
    _, port, target = _session(args)
    _warn_if_hidden(port, target)
    with cdp.Session(port, target) as session:
        session.press(key, key, virtual, text)
    print(f"pressed {args.name}")
    return 0


def cmd_tap(args):
    serial = adb.resolve_serial(args.serial)
    adb.shell(serial, ["input", "tap", str(args.x), str(args.y)])
    print(f"tapped {args.x},{args.y} on {serial}")
    return 0


def _write(path, data):
    """Write bytes, or explain why the path is not writable.

    The Termux app cannot write `/tmp` (it exists, owned by another uid), so a
    path there fails with EACCES; $TMPDIR or the cwd is what to use.
    """
    try:
        with open(path, "wb") as handle:
            handle.write(data)
    except OSError as error:
        raise cdp.CdpError(
            f"cannot write {path}: {error.strerror}. Use $TMPDIR/{path.rsplit('/', 1)[-1]}"
            " or a path under the project instead.")


def cmd_screencap(args):
    serial = adb.resolve_serial(args.serial)
    png = adb.exec_out(serial, ["screencap", "-p"])
    _write(args.path, png)
    size = cdp.screenshot_size(png)
    dimensions = f"{size[0]}x{size[1]}" if size else "unknown size"
    print(f"{args.path}  {len(png)} bytes  {dimensions}  whole screen")
    return 0


def build_parser():
    # SUPPRESS keeps a --serial given before the subcommand from being reset by
    # the subparser's own default, so both `chrome-cdp -s X tabs` and
    # `chrome-cdp tabs -s X` work - the first is what people type.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-s", "--serial", default=argparse.SUPPRESS,
                        help="adb serial (default: ANDROID_SERIAL, or the only device)")
    common.add_argument("-v", "--verbose", action="store_true",
                        default=argparse.SUPPRESS,
                        help="show the adb forward line on stderr")

    tabbed = argparse.ArgumentParser(add_help=False, parents=[common])
    tabbed.add_argument("--tab", metavar="WHICH",
                        help="page target: index from `tabs`, id prefix, "
                             "url/title substring, or `new` (default: the first)")

    parser = argparse.ArgumentParser(
        prog="chrome-cdp",
        description="Drive Chrome on an Android device over adb + the DevTools Protocol.")
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("-s", "--serial",
                        help="adb serial (default: ANDROID_SERIAL, or the only device)")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="show the adb forward line on stderr")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("forward", parents=[common],
                       help="map the Chrome DevTools socket onto a local port")
    p.add_argument("--port-only", action="store_true", help="print just the port")
    p.set_defaults(func=cmd_forward)

    p = sub.add_parser("tabs", parents=[common], help="list page targets")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_tabs)

    p = sub.add_parser("eval", parents=[tabbed],
                       help="evaluate JavaScript in the page, print the value")
    p.add_argument("expression")
    p.set_defaults(func=cmd_eval)

    p = sub.add_parser("go", parents=[tabbed], help="navigate and wait for the page")
    p.add_argument("url")
    p.add_argument("--wait", type=float, default=15.0,
                   help="seconds to wait for readyState complete (default 15)")
    p.set_defaults(func=cmd_go)

    p = sub.add_parser("shot", parents=[tabbed],
                       help="screenshot the page only (no browser UI)")
    p.add_argument("path")
    p.add_argument("--beyond", action="store_true",
                   help="capture the scrollable page, not just the viewport")
    p.add_argument("--timeout", type=float, default=25.0,
                   help="seconds to wait for the paint (default 25)")
    p.set_defaults(func=cmd_shot)

    p = sub.add_parser("type", parents=[tabbed], help="type into the focused element")
    p.add_argument("text")
    p.add_argument("--selector", help="CSS selector to focus first")
    p.set_defaults(func=cmd_type)

    p = sub.add_parser("key", parents=[tabbed], help="press a named key")
    p.add_argument("name", help=", ".join(sorted(KEYS)))
    p.set_defaults(func=cmd_key)

    p = sub.add_parser("tap", parents=[common],
                       help="tap device coordinates (from `screencap`)")
    p.add_argument("x", type=int)
    p.add_argument("y", type=int)
    p.set_defaults(func=cmd_tap)

    p = sub.add_parser("screencap", parents=[common],
                       help="screenshot the whole screen, browser UI included")
    p.add_argument("path")
    p.set_defaults(func=cmd_screencap)

    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    args.serial = getattr(args, "serial", None)
    args.verbose = getattr(args, "verbose", False)
    try:
        return args.func(args)
    except adb.AdbError as error:
        print(f"adb: {error}", file=sys.stderr)
        return 2
    except cdp.CdpError as error:
        print(f"chrome: {error}", file=sys.stderr)
        return 1
    except (socket.timeout, TimeoutError):
        print("chrome stopped answering - the window is probably in the background or "
              "the screen is off. Bring it up with:\n  adb shell " +
              " ".join(FOREGROUND) + "\nand retry.", file=sys.stderr)
        return 3
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main())
