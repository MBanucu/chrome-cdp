---
name: chrome-cdp
description: Drive Google Chrome on this Android phone without an MCP server - list tabs, evaluate JavaScript, navigate, type and press keys, screenshot one page or the whole screen, and tap by device coordinates, over adb plus the Chrome DevTools Protocol.
---

# Driving Chrome on the phone

There is no MCP server for this and none is needed. Chrome on Android publishes
the DevTools Protocol on the abstract Unix socket `@chrome_devtools_remote`;
SELinux blocks every app uid from connecting to it, so `adb forward` carries it
to a local TCP port and everything after that is plain HTTP and WebSocket.

The command is `chrome-cdp`. It is installed on this phone from
`~/projects/chrome-cdp`, and anywhere else it is
`pip install git+https://github.com/MBanucu/chrome-cdp`. One process per call,
no daemon: `forward` is idempotent and every other command does it first.

```sh
chrome-cdp tabs                      # page targets: index, id, title, url
chrome-cdp go 'https://example.com'  # navigate the first tab, wait for complete
chrome-cdp eval 'location.href'      # value of a JS expression
chrome-cdp shot page.png             # page only, no browser UI
chrome-cdp screencap screen.png      # whole screen, for finding tap targets
chrome-cdp tap 720 900               # device pixels, as seen in screencap
```

If `chrome-cdp: command not found`:

```sh
pip install -e ~/projects/chrome-cdp            # this phone
pip install git+https://github.com/MBanucu/chrome-cdp   # anywhere else
```

## Picking the device

`adb` sees more than one device on this phone (`127.0.0.1:5555` is the phone
itself, `emulator-5554` the emulator), and adb will refuse to guess. Pass
`-s`, before or after the subcommand:

```sh
chrome-cdp -s 127.0.0.1:5555 tabs
```

The long form is `--serial`. Without either it uses `$ANDROID_SERIAL`, or the
only attached device, and otherwise fails with `more than one device: ..., ...`
rather than guessing which one you meant.

## Picking the tab

`tabs` prints an index, an id prefix, the title and the URL for every page.
`--tab` takes the index, the id prefix, a URL/title substring, or `new` (a spare
new-tab page, when one exists). No `--tab` means the first target in Chrome's
list, which is *not* guaranteed to be the tab you can see - always let
`go`/`type`/`key` tell you:

```sh
chrome-cdp go 'https://example.com'   # prints readyState and visibilityState
```

**`visible` and `hidden`.** CDP's `document.visibilityState` reports whether
the tab is the *selected* one in Chrome. A hidden tab still runs JavaScript and
still takes `Input`, but a page that submits on Enter - Google's search box is
the one that matters - does nothing while hidden. `go`, `type` and `key` print
the state (and `type`/`key` warn when it is `hidden`).

Three traps. There is no cheap way to find the selected tab among ~20 targets:
probing each one costs a websocket and a timeout per hidden tab, about 90
seconds for a normal session (and `key` on a tab that never answers costs its
whole timeout) - so pick a tab and check, do not enumerate. `visible` can still
disagree with the screen: a soft keyboard or a new-tab page card can cover a tab
that stays selected underneath. And if `screencap` shows the tab switcher (a
grid of page cards, no address bar) then *no* tab is visible and several report
timeouts until you leave it:

```sh
adb shell input keyevent 4          # Back leaves the switcher
```

`screencap` is the ground truth for what the screen shows.

Chrome 159 removed `PUT /json/new` (it answers HTTP 500), so a new tab is made
by navigating an existing one - `chrome-cdp go URL --tab new`.

## Recipes

Google search:

```sh
chrome-cdp go 'https://www.google.com/'          # note the visibility it prints
chrome-cdp type 'speedtest' --selector 'textarea[name=q], input[name=q]'
chrome-cdp key Enter
sleep 5
chrome-cdp eval 'location.href + " | " + document.title' --tab <same tab>
```

If `go` said `hidden`, the search box will take the text and ignore Enter. Pass
`--tab` for a tab that reports `visible`, or tap the tab card with `tap` after a
`screencap`.

Reading the results page: confirm the search ran before scraping anything,
because the markup differs by variant - classic SERP (`a h3`), mobile web SERP
(`[role=heading]`, with about one `h3` on the whole page) and AI Mode (results
in `a[href^="http"]` under AI blocks, no `h3` at all):

```sh
chrome-cdp eval 'location.href.includes("/search?")'
chrome-cdp eval '[...document.querySelectorAll("a[href^=\"http\"]")].map(a => a.innerText.trim()).filter(Boolean).slice(0,10)'
```

If a selector answers `[]`, the variant is the other one - dump
`document.body.innerText` rather than guessing.

`type` inserts text into the focused element (it focuses `--selector` first);
`key` presses a named key - Enter, Tab, Escape, Backspace, Delete, Space,
ArrowUp/Down/Left/Right, PageUp/Down, Home, End.

Screenshot a page as an agent sees it:

```sh
chrome-cdp shot "$TMPDIR/page.png" --tab 1   # 1440x3056: the page, no tab strip
chrome-cdp shot "$TMPDIR/page.png" --beyond  # the whole scrollable page
```

Anything that is a browser UI action rather than a page action - switching
tabs, dismissing the tab switcher, closing the soft keyboard - goes through the
UI: `screencap` to see it, then `tap` in the same pixel coordinates.
`adb shell input keyevent 4` is Back, and `111` is Escape, which closes the
keyboard without touching the page.

## What breaks, and what to do

| symptom | cause | fix |
|---|---|---|
| `cannot reach Chrome on 127.0.0.1:<port>` | no forward, or Chrome not running | `chrome-cdp forward`; start Chrome with `adb shell monkey -p com.android.chrome -c android.intent.category.LAUNCHER 1` |
| `shot` exits 3 with a paint message | Chrome in the background, screen off, or tab hidden | bring Chrome up with the same `monkey` command, use the on-screen tab, or `screencap` |
| `chrome stopped answering` | the tab never replies (hidden, or Chrome backgrounded) | leave the tab switcher with `input keyevent 4`, raise Chrome, aim at the tab that reports `visible` |
| Enter does nothing | tab is `hidden` | `type`/`key` warn about this; target the tab that reports `visible`, or tap the field and type with `adb shell input text` |
| `chrome-error://chromewebdata` | Chrome's network probe failed once | navigate again; the retry usually loads |
| works, then stops after a while | `adb forward` died with the adb server | just run the command again; the port is re-resolved with `tcp:0` |
| `cannot write /tmp/...` | `/tmp` exists but the Termux app cannot write it (`Permission denied`) | write to `$TMPDIR` or the project directory |

The forwarded local port is allocated by adb (`tcp:0`), remembered per serial in
`~/.cache/chrome-cdp/forwards.json`, and printed by `chrome-cdp forward`. It is
not always 9222, so never hard-code a port.

## What this cannot do

- Install extensions: Chrome for Android has no extension support, so Browser
  MCP, Playwright-in-browser and similar tooling do not apply to the phone.
- Connect to the DevTools socket without adb: `connect('\0chrome_devtools_remote')`
  from inside Termux fails with EACCES. That is SELinux, not a missing flag.
- Read the browser UI through CDP: `shot` is the page's viewport only. For
  anything in the toolbar, the notification shade or a system dialog, use
  `screencap`.
