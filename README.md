# chrome-cdp

Drive Chrome on an Android device from a shell: list the open tabs, evaluate
JavaScript, navigate, type, screenshot the page, and tap by screen coordinates -
over `adb` and the Chrome DevTools Protocol, with no MCP server, no app and no
root.

```sh
pip install -e .
chrome-cdp tabs
```

```
  1  1003  Speedtest by Ookla - The Global Broadband Speed Test
     https://www.speedtest.net/result/20025350354
  2  281A7617  Google
     https://www.google.com/
```

## Why adb is in the middle

Chrome publishes DevTools on the abstract Unix socket
`@chrome_devtools_remote`. That socket is reachable only by adbd: an app
process that tries `connect('\0chrome_devtools_remote')` gets `EACCES` from
SELinux, verified from Termux on the phone itself. So the tool forwards the
socket to a local TCP port and speaks the ordinary protocol there:

```
adb forward tcp:<free> localabstract:chrome_devtools_remote
  -> http://127.0.0.1:<free>/json/list
  -> ws://127.0.0.1:<free>/devtools/page/<target>
```

The port is allocated with `tcp:0` so a phone and an emulator can be driven at
the same time, and it is remembered per serial in
`~/.cache/chrome-cdp/forwards.json`. `adb forward` does not survive an adb
server restart, so every command re-checks the mapping instead of trusting the
cache.

There is no dependency: the WebSocket client in `chrome_cdp/ws.py` is written
against RFC 6455 with the standard library, so this runs in Termux on the phone
with only Python and `adb`.

## Commands

| command | what it does |
|---|---|
| `chrome-cdp forward` | map the DevTools socket to a local port and print it |
| `chrome-cdp tabs` | every page target: index, id, title, URL |
| `chrome-cdp eval '<js>'` | evaluate an expression, print its value |
| `chrome-cdp go <url>` | navigate and wait for `document.readyState == "complete"` |
| `chrome-cdp shot <path>` | screenshot the page only, no browser UI |
| `chrome-cdp type <text>` | insert text (`--selector` focuses first) |
| `chrome-cdp key <name>` | press Enter, Tab, Escape, ArrowDown, ... |
| `chrome-cdp tap <x> <y>` | tap device pixels, as seen in a screencap |
| `chrome-cdp screencap <path>` | screenshot the whole screen |

`--tab` picks the page: an index from `tabs`, an id prefix, a URL or title
substring, or `new`. `-s/--serial` picks the device. `go`, `type` and `key`
print whether the tab they used is `visible` or `hidden`, because the first
target in Chrome's list is not necessarily the tab on the screen.

## Examples

```sh
# search on Google
chrome-cdp go 'https://www.google.com/'
chrome-cdp type 'speedtest' --selector 'textarea[name=q], input[name=q]'
chrome-cdp key Enter
sleep 5
chrome-cdp eval 'document.title'

# the page as the page sees it, and the page as the screen shows it
chrome-cdp shot "$TMPDIR/page.png"
chrome-cdp screencap "$TMPDIR/screen.png"
```

`shot` returns the CSS viewport (`1440x3056` on a 1440x3200 phone), which is
what an agent wants to look at. `screencap` returns everything including the
status bar and tab strip, which is where `tap` coordinates come from.

## Things worth knowing

- **`visible` is the selected tab, not quite the screen.** A hidden tab still
  evaluates JavaScript and takes input, but pages that submit on Enter -
  Google's search box - do nothing. `Page.bringToFront` raises the window
  without changing tabs, and a tab switcher or the soft keyboard can cover a
  tab that stays selected, so `screencap` is the ground truth. Probing every
  target for its state is slow (about 90 s for 20 tabs), so check one tab
  rather than enumerating them. While the tab switcher is open, no tab is
  visible at all - `adb shell input keyevent 4` leaves it.
- **`PUT /json/new` is gone in Chrome 159** (HTTP 500), so a new tab comes from
  navigating an existing target; `--tab new` picks a spare new-tab page.
- **No extensions.** Chrome for Android does not support them, which is why
  this is a shell tool rather than a browser extension.
- **`shot` needs a painted window.** Chrome in the background or the screen off
  makes `Page.captureScreenshot` time out; the command says so and suggests the
  `monkey` line that brings Chrome up.

## As an agent skill

The same instructions, written for an agent that has the command on `PATH`, are
in `.agents/skills/chrome-cdp/SKILL.md`. Point the agent at the copy in this
checkout so edits take effect immediately:

```sh
mkdir -p ~/.agents/skills
ln -sfn ../../projects/chrome-cdp/.agents/skills/chrome-cdp ~/.agents/skills/chrome-cdp
```

Once this repository is published, `npx skills add <owner>/chrome-cdp --skill
chrome-cdp --yes` installs the same file.
