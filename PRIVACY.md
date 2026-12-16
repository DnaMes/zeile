# Privacy Policy — zeile

Last updated: 2026-10-27

## Summary

zeile collects nothing, transmits nothing, and contains no advertising,
analytics, or tracking of any kind.

## What it is

zeile is a desktop GTK4 application for Linux. It is not distributed through
an app store. It runs locally, renders the markdown file you open, and exits.

## Data collection

zeile does not collect, store, or transmit personal data.

There is no account, no registration, and no identifier of any kind. No
usage statistics, crash reports, or diagnostic data are produced or sent.

**Verified, not merely asserted.** None of zeile's modules contains an outbound network
call of any kind — checked 2026-12-16 (the one subprocess is `mmdc`, covered below):

```sh
grep -nE 'urlopen|urllib\.request\.(Request|build_opener)|http\.client|socket\.|requests\.|httpx|aiohttp|ftplib|smtplib' code_lang.py documents.py i18n.py launch.py markdown_ext.py mermaid_render.py preferences.py view.py webkitgtk_view.py zeile.py
# no matches
```

Without `--enable-mermaid` (see below for that opt-in), the one place network
activity is even possible is an `http`, `https` or `mailto` link a document contains and you
deliberately click: it opens in your system's default browser or mail client
(`Gio.AppInfo.launch_default_for_uri`), a separate process zeile does not
control or observe. Links with any other scheme are ignored, and a link to a local
file that is not markdown or an image opens only after you confirm it in a
dialog. The document view itself never makes a network
request — it runs on an ephemeral `WebKit.NetworkSession` and a
navigation-policy handler that refuses to load anything but a local file
under the open document's own directory. See `README.md`'s Security section
for the full detail on how this is enforced, not just intended.

## Data storage

zeile keeps no history and no cookies. Its document WebView has HTML5 local
storage and the HTML5 database both disabled, so a `.md` file cannot plant
an identifier that survives across opens.

**One small configuration file, by request of the theme/font picker:**
`~/.config/zeile/settings.json` stores UI preferences only — the selected
theme id, body/code font ids, reading width, zoom level and window geometry
(e.g. `"tokyo-night"`, `"ia-writer"`, `"narrow"`, `"1.5"`, `"1200"`). No
file paths, no document content, no timestamps, no identifiers. Delete the
file and zeile falls back to its defaults on the next start.

**One honest exception in `~/.cache`, checked rather than assumed:** the
GPU driver (Mesa) writes compiled shader bytecode to
`~/.cache/mesa_shader_cache/` while the document window renders — confirmed
by touching a marker file, running zeile, and diffing `~/.cache` before and
after. This is shared, content-free GPU driver cache written by any
OpenGL/GTK application on the system, not something zeile writes
deliberately or that contains anything from the document you opened. No
`~/.cache/webkitgtk` or similar app-specific cache directory was created in
the same check.

If you use `--enable-mermaid`, it invokes `mmdc` (mermaid-cli) as a local
subprocess to render a diagram to a temporary SVG file, deleted immediately after
being read. The subprocess starts in a fresh directory under `$XDG_RUNTIME_DIR/zeile-mmdc`
(or `$XDG_CACHE_HOME/zeile/mmdc`), readable only by you, with a minimal environment
(`PATH`, `HOME`, locale, `XDG_*`, `PUPPETEER_*` and a few font and library variables), and
that directory holds an empty `.puppeteerrc.json` so Puppeteer does not search upward for
a configuration file planted by someone else in a shared directory such as `/tmp`. No diagram source or output is written anywhere
persistent. zeile does not sandbox or network-isolate `mmdc` (it runs a headless
Chromium): enable the flag only for documents you trust.

## Third parties

zeile contains no third-party SDKs, advertising networks, or analytics
services, and no vendored third-party code (an earlier version vendored
Mermaid's JavaScript renderer; it was removed when Mermaid rendering moved
to the opt-in `mmdc` subprocess path).

`mmdc`, if you install and enable it, is Mermaid's own official CLI and runs
entirely on your machine.

## Permissions

The native build requests no special permissions (the Flatpak build: see below). It reads the markdown file you open
(and watches it for changes), and — only with `--enable-mermaid` — runs the
`mmdc` subprocess you installed yourself. It writes nothing except a PDF you
explicitly choose to export, to the location you choose, and the
theme/font/width settings file described above.

### Flatpak build

The Flatpak build runs in a sandbox with read-only access to your home folder
(`--filesystem=home:ro`), so that a document opened from anywhere under it can show
the images next to it and follow links to its sibling files. It has no network
access and no write access to your home folder: a PDF export goes only where you
pick in the save dialog, and settings stay in the app's own sandbox directory.

## Children

zeile does not collect data from anyone, including children under 13.

## Source code

zeile is free software, licensed under the GNU General Public License
version 3 or later. The complete source is at
<https://github.com/DnaMes/zeile>. Every claim on this page can be checked
by reading it.

## Changes

If this policy changes, the updated version appears at this address with a
new date. Since the app collects nothing, no change can retroactively
affect data already gathered — there is none.

## Contact

erdlabs
<https://erdlabs.com>
