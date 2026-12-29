<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo/zeile-logo-dark.svg">
    <img src="docs/logo/zeile-logo-light.svg" alt="zeile" height="140">
  </picture>
</h1>

A small GTK4 markdown viewer for Linux, with Mermaid diagram support.

[![CI](https://github.com/DnaMes/zeile/actions/workflows/ci.yml/badge.svg)](https://github.com/DnaMes/zeile/actions/workflows/ci.yml)
![Licence: GPL-3.0-or-later](https://img.shields.io/badge/licence-GPL--3.0--or--later-blue)

<p align="center">
  <img src="docs/screenshots/github-light.png" alt="zeile with the GitHub Light theme" width="49%">
  <img src="docs/screenshots/github-dark.png" alt="zeile with the GitHub Dark theme" width="49%">
</p>
<p align="center">
  <img src="docs/screenshots/catppuccin-mocha.png" alt="zeile with the Catppuccin Mocha theme" width="49%">
  <img src="docs/screenshots/cyberpunk.png" alt="zeile with the Cyberpunk theme" width="49%">
</p>

## Why

Markdown viewers are either terminal-only (no diagrams), full editors, or
full note-taking apps with far more surface than "look at this file". This
one does one thing: render a `.md` file, live-reload it on save, and get out
of the way. Built on the GTK4 and WebKitGTK already on the system, so it
starts fast and stays readable, no bundled browser engine.

A `.md` file is untrusted content by the time it reaches this app (it's the
double-click default handler for `text/markdown`), so the rendered document
runs with document JavaScript structurally disabled, an explicit HTML
sanitizer allowlist, no persistent storage, and no network access beyond
handing a clicked link to your actual browser. See Security below.

## Install

Zeile needs GTK4, WebKitGTK 6.0 and a few Python libraries (see
[Requirements](#requirements)). Then, from a checkout or a release archive:

```bash
./install.sh
```

`install.sh` checks the dependencies first and prints the exact package line for
your package manager if one is missing. It writes:

| Path                                                   | What                               |
| ------------------------------------------------------ | ---------------------------------- |
| `~/.local/bin/zeile`                                   | launcher (pins `/usr/bin/python3`) |
| `~/.local/share/applications/zeile.desktop`            | desktop entry + mime association   |
| `~/.local/share/icons/hicolor/scalable/apps/zeile.svg` | icon                               |
| `~/.local/share/icons/hicolor/*/apps/zeile.png`        | PNG icon sizes 16×16 to 512×512    |
| `~/.local/share/icons/hicolor/symbolic/apps/zeile-symbolic.svg` | one-colour icon |

Then it sets itself as the default handler for `text/markdown`, so double-clicking
a `.md` file in the file manager opens it. `./install.sh --uninstall` removes it again.

### Windows and macOS

Each release carries native builds for Windows and macOS. They use the system's own web view
(WebView2 on Windows, WKWebView on macOS), so no browser engine is bundled. They are **unsigned**
(no code-signing certificate, no Apple notarisation), so your system will warn you once.

| Platform | File | Notes |
| -------- | ---- | ----- |
| Windows 10/11, x64 | `zeile-VERSION-windows-x64-setup.exe` | Per-user installer: no administrator rights, a Start menu entry, an optional "Open with" entry for `.md`/`.markdown`, a clean uninstaller. |
| Windows 10/11, x64 | `zeile-VERSION-windows-x64-portable.zip` | Unzip anywhere and run `zeile.exe`; nothing is installed. Settings go to `%APPDATA%\zeile`, never into the folder. |
| macOS 11+, Apple silicon | `zeile-VERSION-macos-arm64.dmg` / `.zip` | `zeile.app`; the zip is the same app for people who do not want a disk image. |
| macOS 11+, Intel | `zeile-VERSION-macos-x86_64.dmg` / `.zip` | The same build, made natively on an Intel runner. |

Check the download against `SHA256SUMS` on the release page.

- **Windows SmartScreen** says "Windows protected your PC" because the file is new and unsigned:
  choose "More info", then "Run anyway". A code-signing certificate would remove the warning;
  zeile has none.
- **macOS Gatekeeper** refuses an unsigned, un-notarised app from the internet: "zeile.app cannot be
  opened". Either Control-click the app, choose Open, and confirm (macOS 15 and later: System
  Settings, Privacy & Security, "Open Anyway"), or remove the download flag once:
  `xattr -dr com.apple.quarantine /Applications/zeile.app`.
- **Windows needs the Microsoft Edge WebView2 Runtime.** Windows 11 and current Windows 10 have it;
  without it zeile says so (in your language) and exits. Get it from
  <https://developer.microsoft.com/microsoft-edge/webview2/>.
- Permissions, one sentence each: zeile reads the markdown file you open and watches it for
  changes; it writes only its settings file (`%APPDATA%\zeile\settings.json` on Windows,
  `~/Library/Application Support/zeile/settings.json` on macOS); the installer writes to your own
  user registry hive only, and only if you tick the "Open with" box; there is no network access,
  no administrator or root step and no entitlement beyond a normal app.
- Same features as the Linux window: **find in page** (Ctrl/Cmd+F opens a bar in the page and the
  search runs as you type; the arrows, Ctrl/Cmd+G and Ctrl/Cmd+Shift+G step through the matches,
  Esc or the cross closes it; every match is highlighted and counted), an **Outline** menu with the document's
  headings (a click scrolls there), **Export PDF…** (Ctrl/Cmd+Shift+E: a save dialog, then the
  file, with no print dialog in between; Windows paginates, macOS writes one continuous page as
  tall as the document, and Print offers "Save as PDF" with pages), **Print** (Ctrl/Cmd+P: the
  system print dialog), and a **question before a local file opens** (a link to a file that is
  neither markdown nor an image shows its full path and opens it in its own program only after you
  confirm; Cancel is the default). Find matches text inside one element, so a phrase that spans
  bold or a link is not found. Not in the Windows/macOS shell: the intro animation. Links open
  only if they are `http`, `https` or `mailto`, or after that question. Menu entries show no check
  mark for the active theme.

`packaging/windows/README.md` and `packaging/macos/README.md` describe how the packages are built.

### Packages

Each release also carries a `.deb` (Debian 13), a `.rpm` (Fedora) and an AppImage built in CI. System
packages install under `/usr` and never claim the markdown default handler; opt in with
`xdg-mime default zeile.desktop text/markdown text/x-markdown`.

| Target | How |
| ------ | --- |
| Arch | `packaging/PKGBUILD` (`makepkg -si`) |
| Debian 13 | `sudo apt install ./zeile_VERSION_all.deb` (build it yourself with `packaging/debian/build-deb.sh`). Ubuntu 24.04 has no `python3-nh3` package, so install `nh3` with pip first and use `./install.sh` instead of the `.deb`. |
| Fedora | `sudo dnf install ./zeile-VERSION-1.fc43.noarch.rpm` (build it with `packaging/rpm/build-rpm.sh`) |
| Any x86_64 Linux | `chmod +x zeile-VERSION-x86_64.AppImage && ./zeile-VERSION-x86_64.AppImage README.md` (build it with `packaging/appimage/build-appimage.sh` in a Debian 13 container). On Ubuntu 24.04 and later, AppArmor blocks unprivileged user namespaces by default, so WebKit's sandbox cannot start from an AppImage and zeile refuses to run without it; use the Flatpak or the `install.sh` route from the Debian row there. |
| Flatpak | `flatpak-builder --user --install --force-clean build-dir packaging/flatpak/com.erdlabs.zeile.yml`. Flathub is not published yet. |

The Flatpak has read-only access to your home directory (so a document can show the images
next to it) and no network access. `--enable-mermaid` is not available in the Flatpak: the
`mmdc` helper lives outside the sandbox.

The AppImage bundles glibc, Python, GTK4, WebKitGTK and the Python dependencies (about 100 MB), so
it needs none of them on the host; it needs FUSE 2 or 3 to start, or run it with
`--appimage-extract-and-run` (or `APPIMAGE_EXTRACT_AND_RUN=1`) where there is no FUSE. WebKit's
sandbox stays on, seccomp filter included (checked: the web process runs in filter mode), and
needs unprivileged user namespaces (the default on most distributions; on Ubuntu 24.04 the
AppArmor restriction can block them). The AppImage always starts zeile and treats every argument
as a file, even one named `python3` or `sh`. It is tested headless, with the sandbox on, on Fedora 43 and Ubuntu 24.04 containers that have no
GTK or WebKit. It draws in software (no GPU driver is bundled or loaded), which is plenty for a
document viewer. The libraries come from Debian 13 (their sources and licences are Debian's). The
build is reproducible: it runs in a `debian:13` image pinned by digest, with apt reading a dated
snapshot.debian.org mirror (`DEBIAN_SNAPSHOT` in `packaging/appimage/build-appimage.sh`; the script
header says how to bump it). Inside the AppImage, `share/doc/zeile/debian-packages.txt` lists the
package versions and `share/doc/<package>/copyright` carries each package's licence text.

`scripts/package-check.sh deb|rpm|arch` builds a package in a clean container, installs it and
starts the viewer headless; the Flatpak is built and started with the command above.

## Usage

```bash
zeile README.md                    # GUI window
zeile --enable-mermaid README.md   # render mermaid diagrams (needs mmdc, see below)
zeile --debug README.md            # enable WebKit developer tools
zeile --theme rose-pine README.md    # open with a specific theme (also saved)
zeile --body-font inter README.md    # set body font for this run
zeile --code-font jetbrains-mono README.md
```

`ZEILE_DEBUG=1` is equivalent to `--debug`.

`man zeile` (English and German) documents every option; completions for bash, zsh and
fish are installed by the packages and, for bash and fish, by `./install.sh`.

| Shortcut                 | Action                                                    |
| ------------------------ | --------------------------------------------------------- |
| `Ctrl+R`                 | reload                                                    |
| `Ctrl+W` / `Ctrl+Q`      | close                                                     |
| `Ctrl++` / `Ctrl+-`      | zoom                                                      |
| `Ctrl+0`                 | reset zoom                                                |
| `Ctrl+F`                 | find in page                                              |
| `Alt+Left` / `Alt+Right` | back / forward through visited local links                |
| `Ctrl+T`                 | table of contents overlay (filter outline, stats, jump)   |
| `Ctrl+P`                 | print                                                     |
| `F11`                    | toggle fullscreen mode                                    |
| `F1`                     | list of keyboard shortcuts (Esc or `F1` closes it)        |

The header bar also has a PDF export button (save-location picker, then
straight to a PDF file — no print dialog in between).

The file is watched, so edits in another editor re-render automatically
(debounced by 120 ms, because editors write in bursts). Clicking a link to
another local `.md` file navigates to it in the same window, with back/
forward history — the target file is watched instead, and the original stays
one `Alt+Left` away.

## Features

- GitHub-style CSS, light and dark following `prefers-color-scheme`
- 20 curated themes (GitHub Light/Dark, Catppuccin ×4, Solarized ×2,
  Gruvbox ×2, Nord, Dracula, Rosé Pine ×2, Tokyo Night ×2, Cyberpunk,
  VS Code Dark, One Dark, Monokai) plus an "Auto" mode following the system; pick in the header-bar palette button
  or via `--theme`. The selection persists in `~/.config/zeile/settings.json`
  (theme, fonts, zoom, window size and whether the erdlabs intro has played;
  no document content).
- Start sequence: on the first start after install the erdlabs mark fades in
  and out (about 3 s), then the zeile logo fades in and out (about 1.4 s) as a
  skippable overlay while the document window opens underneath. Both play once
  per install (`intro_seen` in `settings.json`); later starts go straight to
  the document. Any key or click skips the whole sequence; with
  GTK animations off the frames show without fades.
  The version number appears only in the About dialog (header-bar help button).
  No sound, no network.
- Body and code font pickers with graceful fallback stacks: Inter, Atkinson
  Hyperlegible, iA Writer Quattro, Noto Serif, IBM Plex Sans; JetBrains Mono,
  iA Writer Mono, Fira Code, Cascadia Code. Fonts are used if installed and
  silently fall back if not.
- Reading width (narrow / standard / wide) for the document column, picked in
  the same palette popover and persisted with the other UI preferences
- Readability polish: color-coded heading hierarchy (`h1`–`h6`), accent-bordered
  code blocks (`3.5px solid var(--accent)`), tinted blockquotes, zebra table rows
  with accent headers, accent `hr` gradients, styled `kbd` keycaps, themed text
  selection, focus outlines, print/PDF always renders on a light palette
- Tables, footnotes, definition lists, admonitions, GFM alerts (`> [!NOTE]`, `> [!TIP]`, etc.), TOC anchors and hover `#` permalinks
- Document statistics (word count, reading time) and real-time heading filter in the TOC popover
- Copy button on every code block (top-right on hover, keyboard-focusable,
  always visible on touch): clicking it copies the block's plain text to
  the system clipboard and flashes a check mark — implemented without any
  document JavaScript (see Security)
- Syntax highlighting via Pygments, plus automatic language detection for
  code blocks with no language tag: a rule-based detector (shebangs, JSON/
  YAML/TOML/INI/Dockerfile/diff structure, weighted per-language indicators)
  picks the language before rendering, so untagged fences still get
  coloured. Conservative by design — ambiguous or plain-text blocks stay
  unhighlighted instead of getting a confidently wrong colour
- Find-in-page shows a live match count next to the search entry
  ("No matches" when the term isn't in the document)
- Link hover preview: hovering over a link displays its target URI in a
  subtle floating status pill at the bottom-left before clicking
- Mermaid diagrams: fenced ` ```mermaid ` blocks render as real
  diagrams, opt-in via `--enable-mermaid`. Pre-rendered to static SVG by the
  `mmdc` CLI (`@mermaid-js/mermaid-cli`) at render time, cached by content
  hash (failures too, in a bounded cache), so the document view itself never
  runs a live JS diagram renderer — off by default so the base install needs
  no Node.js. At most 20 diagrams per document are rendered; further ones
  show their source with a note. `mmdc` runs in a user-private directory with a minimal environment and an empty
  Puppeteer config, and after 30 seconds it is killed together with all its helper
  processes, the browser included.
- Symlinks resolved: the window shows the name you opened, but watches the
  real target — monitoring a symlink itself never reports edits to its target

## Requirements

Python 3.11+, GTK4 and WebKitGTK 6.0 with their GObject bindings, plus
python-markdown, Pygments, nh3 and pymdown-extensions. Every line below is
exercised by the distro matrix in CI (Arch, Debian 13, Ubuntu 24.04, Fedora 43).

```bash
# Arch
sudo pacman -S --needed python-gobject webkitgtk-6.0 python-markdown python-pygments python-nh3 python-pymdown-extensions

# Debian 13
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-webkit-6.0 python3-markdown python3-pygments python3-nh3 python3-pymdownx

# Ubuntu 24.04 (no python3-nh3 package: install it with pip)
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-webkit-6.0 python3-markdown python3-pygments python3-pymdownx python3-pip
python3 -m pip install --user --break-system-packages nh3

# Fedora
sudo dnf install python3-gobject gtk4 webkitgtk6.0 python3-markdown python3-pygments python3-pymdown-extensions python3-nh3
```

The launcher hardcodes `/usr/bin/python3` on purpose: a `brew` or `mise`
python that comes first on `PATH` typically has no `gi` bindings, so
`import gi` fails under it.

`--enable-mermaid` additionally needs `mmdc` on `PATH`:

```bash
npm install -g @mermaid-js/mermaid-cli
```

This pulls a headless Chromium via Puppeteer (roughly 300 MB) — that's why
it's a separate opt-in step and not part of the base install. Without
`--enable-mermaid`, fenced ` ```mermaid ` blocks render as plain text instead
of a diagram; with `--enable-mermaid` but no `mmdc` on `PATH`, they render a
clear error instead of silently failing.

#### Print / PDF export

The print dialog and PDF export need GTK4's print backends. Some GTK 4.22
builds (e.g. Arch's `gtk4 1:4.22.4`) did not ship them, 4.24 has them again; without them zeile
detects that at start-up and shows both buttons disabled with a tooltip instead of
failing silently. Everything else is unaffected.

## Security

A markdown file you open here is not assumed to be something you wrote or
trust — it's whatever a double-click on `.md` handed to this app. That
shapes every decision below, each one verified against the real WebKitGTK
API, not assumed:

- **Document JavaScript is structurally disabled** (`enable-javascript-markup
= False`), so a `<script>` or `onerror=` embedded in the source cannot run,
  independent of the sanitizer below. The app's own `evaluate_javascript()`
  calls (scroll position) still work — they never evaluate anything sourced
  from the document.
- **The converted HTML is sanitized** (`nh3`/ammonia) with an explicit
  attribute allowlist: `<script>`, all `on*` handlers, `javascript:`/`data:`
  URLs, `<iframe>`/`<object>`/`<embed>`, and `<style>` blocks are stripped
  from anything the markdown source embeds directly, while headings keep
  their anchor `id`, code blocks keep their Pygments `class`, and footnotes
  keep their `id`/`href` pairs.
- **A Content-Security-Policy** (`default-src 'none'`) is set on the
  generated document, closing the one vector that needs no script at all —
  an `<img src=http://tracker/pixel>` beacon.
- **Local images must be real files.** On Linux an image whose path is a device, a
  named pipe, a `/proc` file or larger than 100 MB is left out, so a document cannot
  make the viewer read `/dev/zero` until the memory is full.
- **A render is bounded:** files over 20 MB are refused and a render is stopped after
  5 minutes. `tests/hostile/` holds the hostile documents the pipeline is tested and
  fuzzed against.
- **No network access** (with `--enable-mermaid` the opt-in `mmdc` helper, which
  runs a headless Chromium, is the one external process and is not network-isolated
  by zeile). The WebView uses an ephemeral `NetworkSession` (no
  persisted cookies or cache), and a navigation-policy handler only allows
  `file://` links under the open document's own directory. A clicked
  `http`, `https` or `mailto` link is handed to your system's default opener
  instead of being loaded in this window; every other scheme (`ssh:`, `smb:`,
  `steam:`, ...) is ignored. A link to a local file that is neither markdown
  nor an image (a script, a desktop entry, an HTML or office file) opens in
  another application only after you confirm it in a dialog that shows the file
  name. If the policy cannot decide, the navigation is refused.
- **No persistent storage** — HTML5 local storage and the HTML5 database are
  both off, so a `.md` file can't plant an identifier that survives across
  opens.
- **Developer tools are off by default**, behind `--debug`/`ZEILE_DEBUG`.
- **The code-copy button uses no document script.** It is an `<a>` with a
  `zeile-copy://` URI injected after sanitization; the click arrives as a
  plain HTML navigation attempt in the policy handler, which puts the
  block's text on the GTK clipboard. A document forging its own
  `zeile-copy:` link can at worst copy a block of its own content.

### Windows and macOS shell

`zeile_desktop.py` keeps every layer above and adds its own, because there the page script switch
sits behind the operating system's web view:

- **Script is switched off through the native handle** (WebView2 `IsScriptEnabled = False`, host
  objects, web messages, dev tools, default context menu and browser accelerator keys off;
  WKWebView `allowsContentJavaScript = False` for every navigation) **before the first document is
  shown, and read back.** A canary page with a `<script>` and an `onerror` handler must not run.
  If any step fails the window shows an error in English and in your language and renders nothing
  else (fail closed).
- **Every navigation the shell did not start itself is cancelled** and routed through
  `view.decide()`; only `http`, `https` and `mailto` links reach the system browser, a `file:` or
  Windows-path link never does. Local images next to or below the document get no file access in the web view either:
  on macOS Python inlines them as `data:` URIs, on Windows (WebView2 refuses pages over 2 MB)
  the shell answers a private `https://zeile.invalid/img/<token>` address, with tokens minted per
  render for the validated files, and the engine answers every other request with 403.
- **CI checks the invariant on real machines.** `python zeile_desktop.py --self-test` opens the
  window on the Windows and macOS runners, loads a document with a `<script>` and a remote
  `<img>` against a loopback server that counts requests, and fails unless no script ran and the
  server saw nothing; the same flag is the smoke step of every package. It also drives find (four
  matches for a known word, next and previous, close restores the text), the Outline menu (an
  entry changes `scrollY`), PDF export (a non-empty file that starts with `%PDF` and covers the
  whole document) and the open-file question (Cancel opens nothing, OK reaches the opener). The
  real dialog buttons, the print dialog and the keys themselves cannot be clicked in CI.
- **Find, outline and the question use no document script either.** The find bar is built by a
  script the shell runs; since the page's own event handlers are off (and its policy has
  `form-action 'none'`), the shell reads the field back while you type and the bar's buttons
  navigate to `zeile-find:` addresses that the guard cancels and the shell answers. The query
  reaches the page as a JSON string literal, never as code, and headings in the Outline are menu
  text only (unprintable characters replaced).

## Internationalization

The UI is available in English and German, following your system locale
(`LANGUAGE`/`LANG`; on Windows and macOS the system UI language). Translations live in `po/de.po`; `install.sh` compiles
them to `locale/<lang>/LC_MESSAGES/zeile.mo` if `gettext` is available.

## Files

```
zeile.py                the GTK4 shell: window, menus, search, splash
view.py                  the web view boundary (DocumentView protocol) and the link policy
webkitgtk_view.py        the Linux DocumentView backend (WebKitGTK 6.0)
documents.py             platform-neutral markdown pipeline, sanitizer, CSP, table of contents
preferences.py           settings store and option tables
launch.py                start-sequence plan
i18n.py                  gettext lookup shared by the modules above
markdown_ext.py          mermaid fence extraction + unlabeled-fence language hints (markdown preprocessor)
code_lang.py             rule-based language detection for untagged code blocks
mermaid_render.py        mmdc subprocess wrapper, content-hash cache
assets/style.css         rendering stylesheet
assets/themes.css        theme + font variable definitions
assets/zeile.svg         icon
po/de.po                 German translation
install.sh               installer (also: --uninstall)
scripts/screenshots.py   renders the README screenshots headless (docs/screenshots/)
packaging/               PKGBUILD, Flatpak manifest, deb and rpm builds, shared stage.sh
```

## Build

There is nothing to compile for local development — `zeile.py` runs as-is via
the `/usr/bin/python3` interpreter the launcher pins. Release tags trigger
`.github/workflows/release.yml`, which validates the tag/version and publishes
a checksumed Linux source archive to the GitHub Release.

## Packaging & CI

- `packaging/PKGBUILD` — Arch/AUR package template (installs to
  `/usr/share/zeile`, never claims the markdown default handler on its
  own; users opt in via `xdg-mime`).
- `.github/workflows/ci.yml` — ruff, pytest and shellcheck on every push, plus the distro matrix
  (`scripts/distro-check.sh` in Arch, Debian 13, Ubuntu 24.04 and Fedora 43 containers).
- `.github/workflows/release.yml` — validates SemVer/tag consistency, runs the
  full test/lint/package checks, and publishes `zeile-VERSION.tar.gz` plus
  `SHA256SUMS` for every `vX.Y.Z` tag.
- `.github/workflows/build-desktop.yml` — builds the Windows (PyInstaller, portable zip, Inno Setup
  installer) and macOS (PyInstaller `.app`, dmg, zip) packages on native `windows-latest` and
  macOS runners, runs the shell tests and the real-window `--self-test` first and smoke-tests the
  built binaries last; `release.yml` calls it on a tag and lists the artefacts in `SHA256SUMS`.
- `scripts/check_version.py` — checks the version copies in `pyproject.toml`, `zeile.py`
  and `zeile_desktop.py`; the release workflow refuses drift.

## Platform support

- **Linux:** supported. The source release, `install.sh`, the deb/rpm packages, the Flatpak and the
  Arch `PKGBUILD` use the system GTK4/WebKitGTK 6.0 stack (`zeile.py`).
- **Windows 10/11 (x64) and macOS 11+ (Apple silicon, Intel):** native builds on WebView2 and
  WKWebView (`zeile_desktop.py`, [Windows and macOS](#windows-and-macos)). Built and smoke-tested
  on GitHub-hosted runners; unsigned. Not yet checked by hand on a physical Windows 10 or Mac
  (opening a file by double-click in Finder, the keyboard shortcuts and the system print dialog
  are the parts only a person can confirm). A universal2 build, code signing and notarisation are
  not done.
- All three share one core (`documents.py`, `preferences.py`, `view.py`, `i18n.py`), which imports
  no GUI toolkit and is tested on all three operating systems in CI.

## Contributing

Issues and pull requests are welcome. Branches are named `<type>/<issue-nr>-<topic>`,
commits follow Conventional Commits, and a change is ready when `ruff check .`,
`ruff format --check .`, `pytest` and `shellcheck install.sh scripts/*.sh` pass.
User-visible strings go through `po/` (English and German). Report security
problems privately, see [SECURITY.md](SECURITY.md).

Release flow: bump the version in `pyproject.toml`, `zeile.py` and
`zeile_desktop.py` together (`scripts/check_version.py` verifies the three
copies), add the changelog entry, then push an annotated `vX.Y.Z` tag —
`.github/workflows/release.yml` validates the tag and publishes the checksumed
source archive. After that, move the Arch and Flathub recipes to the new tag and
its archive checksum in one commit (`scripts/verify_packaging_pins.py` checks
it); until then they keep pointing at the last release. Nothing is tagged that
did not ship.

Everything in this repository ships under GPL-3.0-or-later, and the icons and
logo are the author's own work.

## Licence

GPL-3.0-or-later. Copyright (C) 2026 André Semek (erdlabs).

See also: [CHANGELOG.md](CHANGELOG.md), [PRIVACY.md](PRIVACY.md),
[SECURITY.md](SECURITY.md).

**Assets and their provenance.** No third-party asset ships in this repository.

| Path | What | Provenance |
|---|---|---|
| `assets/zeile.svg` | Application icon | Own-made for this project (erdlabs, 2026-12-28), drawn as vector shapes by `scripts/build_icons.py`: a Z whose last line ends in a block cursor, colours from the label palette. GPL-3.0-or-later. |
| `icons/hicolor/**`, `packaging/windows/zeile.ico`, `docs/logo/**` | Installed icon set (`scalable`, `symbolic`, one PNG per size from 16 to 512 px), the Windows icon and the logo with wordmark; the 512 px PNG is also the product logo of the launch sequence | Written by `scripts/build_icons.py` from the same shapes, no font involved; re-run it after a brand change. GPL-3.0-or-later. |
| `assets/logo_erdlabs.png` | erdlabs mark in the About dialog and the first-start intro | Copied 2026-09-11 from the label's own generated `brand/logo/icon_xxxhdpi_192.png`; not third-party. GPL-3.0-or-later as a file, subject to the trademark note below. |
| `assets/style.css` | Rendering stylesheet | Original work for this project. |
| `assets/themes.css` | Theme and font variables (20 themes) | Original work; colour values transcribed from each theme's published palette (Catppuccin, Solarized, Gruvbox, Nord, Dracula, Rosé Pine, Tokyo Night, GitHub). |

Commits before `8f2f129` contain a vendored `assets/mermaid.min.js` (Mermaid, MIT, notices inside the bundle);
it was removed when Mermaid moved to the optional external `mmdc` renderer, which is never bundled.

**Trademarks.** The GPL covers the code and the shipped icon files. The names
"erdlabs" and "zeile" and the erdlabs mark are not licensed for use as the name or
logo of a modified version: forks should pick their own name and logo.

Part of [erdlabs](https://erdlabs.com).
