# Changelog

All notable changes to this project.

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Versioning: [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.8.1] — 2026-12-29

### Fixed

- Print and PDF export were switched off on GTK 4.24, whose print backends are compiled in. zeile now asks
  GTK for them instead of only looking for module files (#71).
- The PDF export always writes the file. It did not name a printer, and GTK then takes the default one (#71).
- Prints and PDFs use the light palette with every theme. A dark theme printed a dark page with a heading that
  could hardly be read (#71).

## [0.8.0] — 2026-12-28

### Added

- A symbolic icon (`zeile-symbolic`) for desktops that draw app icons in one colour (#69).
- A zeile logo with wordmark for light and dark backgrounds (`docs/logo/`), shown in the README (#69).

### Changed

- New app icon: a Z whose last line is still being written, with a block cursor at its end. It is the
  same mark at every size, drawn on whole pixels up to 32 px; the old one was the erdlabs mark above
  three bars and turned into an unrelated caret below 48 px (#69).
- The Windows program and its installer carry a proper `.ico` with every size; the installer showed
  the Inno Setup default before (#69).

### Fixed

- The software-centre metadata lists 0.7.0, which was missing from its release history (#69).

## [0.7.0] — 2026-12-28

### Added

- Zero-JS scroll-driven reading progress bar (`.zeile-progress`) using CSS
  `animation-timeline: scroll(root block)` with `@supports` fallback, hidden in print and
  when `prefers-reduced-motion: reduce` is active.
- Respect `prefers-reduced-motion` across all animations, transitions, and smooth scrolling
  (`scroll-behavior: smooth` only under `prefers-reduced-motion: no-preference`).
- Obsidian-style collapsible GFM callouts: `> [!NOTE]+` (expanded) and `> [!TIP]-` (collapsed)
  render as `<details>`/`<summary>` elements with zero document JavaScript.
- Extended inline Markdown syntax via `pymdownx.mark` (`==highlight==`), `pymdownx.caret`
  (`^sup^`), and `pymdownx.tilde` (`~sub~`, `~~del~~`), styled to match the active theme.
- Safe, opt-in YAML frontmatter metadata card (`show_frontmatter` in `settings.json`,
  default `"false"`), rendered with bounded stdlib parsing and full HTML escaping.
- Automatic language badges (`.code-lang-badge`) on fenced code blocks (both explicitly
  tagged and auto-detected), matched by content cursor so indented blocks stay aligned.
- Dedicated styling for `<details>`/`<summary>` blocks and `linenums` code gutters;
  `enhance_code_blocks()` skips `<td class="linenos">` so line numbers never receive a copy button.

### Fixed

- Use `behavior: 'instant'` for programmatic reflow scroll anchoring and reload scroll
  restoration so `scroll-behavior: smooth` never delays position recovery.
- Expose `show_frontmatter` directly on `Viewer` instead of reading `self._persisted` in `reload()`.

## [0.6.2] — 2026-12-25

### Security

- With an nh3 older than 0.3.7 a crafted `title` or `alt` text could smuggle unsanitized HTML into
  the page. Document script stayed off and the Content-Security-Policy still applied, so nothing
  could run or reach the network, but the page could be made to look like anything. Affected: the
  AppImage, and every install that uses the distribution's nh3 (Debian 13 ships 0.2.18). The
  Flatpak and the Windows and macOS packages bundle a newer one (#68).
- A mermaid fence written inside an HTML attribute no longer breaks out of that attribute (#68).
- An image that points at a device, a named pipe or a `/proc` file is no longer loaded: one line of
  markdown could make the Linux window read `/dev/zero` until the memory was full (#68).
- The `{...}` options of a code fence no longer reach the syntax highlighter, except `hl_lines` and
  `linenums`: a document could pick the highlighter's output format, and `style=...` made the whole
  document fail to render (#68).

### Changed

- Large documents render up to 6 times faster (plain prose about 1.4 times), with identical output; many mermaid blocks in one
  file no longer take quadratic time (#68).
- A render is stopped after 5 minutes and says so, and one that is no longer wanted (you saved
  again, went to another document or closed the window) is stopped at once (#68).

### Fixed

- A named pipe or device opened as a document shows an error instead of waiting forever (#68).
- On macOS the images of one page are embedded up to 100 MB in total (#68).

- Closing the window no longer lets a render or word count that is still running reach it (#60).
- A scroll made while a slow reload is rendering is kept when the new page lands (#60).
- The "Rendering…" hint goes away if a render fails (#60).
- A long run of unmatched `[` in a large file no longer stalls the window for seconds in the word
  count (#60).
- With `--enable-mermaid`, the working directory is checked and changed through one descriptor, so
  a symlink swapped in between cannot redirect the permission change (#58).

## [0.6.1] — 2026-12-16

### Changed

- The Flatpak builds on GNOME runtime 51 (#51).
- The AppImage build is reproducible (#50): it runs in a `debian:13` image pinned by digest and apt
  reads a dated snapshot.debian.org mirror, so two builds of one commit bundle the same package
  versions. The AppImage now carries the copyright file of every Debian package it was built from
  (`share/doc/<package>/copyright`) and the list of their versions.

### Fixed

- With `--enable-mermaid`, a symlink planted where zeile keeps its working directory is no longer
  followed, and `mmdc` is found even when `PATH` holds a relative entry (#43).
- A link to a symlink of the open document now re-renders instead of showing the raw markdown, and
  so does a page-started refresh (#43).
- On macOS, ranking English above German in the system languages now keeps zeile in English (#46).
- Exporting a PDF closes the search bar first, and asks before replacing a file that appeared
  while the PDF was being made (#46).
- A huge or oddly shaped markdown file no longer freezes the window (#40). The file is read once and
  rendered on a background thread; the window stays usable and shows "Rendering…" when it takes a
  moment. Saves during a render collapse into one follow-up render, and only the newest result is
  shown. Word counts in the outline are computed when you open it, off the main thread. A file
  larger than 20 MB is not rendered; zeile says so instead. The cross-platform shell
  (`zeile_desktop.py`) gets the size limit but still renders under its own lock, not in a worker.

## [0.6.0] — 2026-12-16

### Security

Findings from a security audit; every markdown file is untrusted because zeile is the default
handler for `.md` files (#41).

- A link zeile cannot parse (for example one containing a NUL byte) is now refused. Before, a
  failing link check could let the window load the address itself.
- A clicked link opens outside zeile only if it is `http`, `https` or `mailto`. Links with any
  other scheme (`ssh:`, `smb:`, `steam:` and so on) do nothing. A link to a local file that is not
  markdown or an image (a script, a desktop entry, an HTML or office file) asks first, in a dialog
  that shows the file name, and never opens silently. If nothing can open a link, zeile says so.
- With `--enable-mermaid`, `mmdc` now runs in a directory only you can enter (under
  `$XDG_RUNTIME_DIR` or `~/.cache/zeile`) with a minimal environment, instead of the folder you
  started zeile from, and Puppeteer no longer searches parent directories such as `/tmp` for a
  configuration file. On a timeout `mmdc` is stopped together with the browser it started, even
  though the browser runs detached (Linux). A
  document renders at most 20 diagrams; failed diagrams are remembered instead of retried on every
  save; the diagram cache has a size limit.
- The installer quotes paths correctly in the desktop entry and the launcher, so a space or
  special character in your home or checkout directory cannot break or hijack them.
- A `file:` link whose decoded path is a Windows network path (`file:////host/share/x.md`,
  `%5C%5Chost%5Cshare`, a doubly encoded one, or one with a NUL) is now ignored before zeile
  touches the file system. On Windows that lookup could contact the host and leak the user's
  NTLM credentials. The Windows and macOS shell applies the same rule, on the decoded text, to
  local image paths in a document.

### Added

- The Windows and macOS builds now match the Linux window (#44): find in page (Ctrl/Cmd+F, next and
  previous, Esc), an Outline menu from the headings, Export PDF… (Ctrl/Cmd+Shift+E) and Print
  through the system dialogs, and a confirmation before a link opens a local file in another
  program. The confirmation shows the full path with unprintable characters replaced and makes
  Cancel the default button, in English and German. `--self-test` exercises find, outline, PDF
  export and the confirmation path on both platforms.
- Windows and macOS builds (#21): `zeile_desktop.py` shows the same rendering in the system web
  view (WebView2, WKWebView). Document script is switched off through the native handle and
  verified with a canary page before any document is shown; if that fails the window shows an error
  in English and German and renders nothing (fail closed). Menu with shortcuts, zoom, theme and
  font choice, history, code-block copy, file watching by polling, local images inlined.
- Packages built on native GitHub-hosted runners: `zeile-VERSION-windows-x64-portable.zip`,
  `zeile-VERSION-windows-x64-setup.exe` (Inno Setup, per user, optional "Open with" entry, clean
  uninstall), `zeile-VERSION-macos-arm64.dmg` and `.zip`, and the same for Intel Macs. They are
  unsigned; the README explains the SmartScreen and Gatekeeper prompts. Release tags attach them and
  list them in `SHA256SUMS`.
- Images of any normal size work in the Windows and macOS builds (a 5 MB image is part of the
  self-test), and relative links to other markdown files (`other.md`, `sub/x.md#heading`) open that
  document in the same window.
- A portable Linux AppImage (#47), `zeile-VERSION-x86_64.AppImage`, for distributions without a
  package: it bundles Python, GTK4, WebKitGTK 6.0 and the Python dependencies (taken from Debian 13)
  and runs on distributions that have none of them. WebKit's bubblewrap sandbox stays on, with its
  seccomp filter. The AppImage only ever starts zeile; its arguments are files. Release
  tags attach it and list it in `SHA256SUMS`; CI builds it in a Debian 13 container and starts it,
  headless, on Fedora 43 and Ubuntu 24.04 containers without GTK or WebKit.
- `--self-test`: opens the window, checks that a document `<script>`, an `onerror` handler and a
  remote image produce no script and no network request, and exits. CI runs it on Windows and macOS
  from source and against every built package.

### Fixed

- A link to the open document itself (or `?query` variants of it), or a WebKit reload, no longer
  replaces the rendered page with the raw markdown source. `#heading` links still scroll in place.
- Opening another document by link starts at its top instead of at the previous scroll position;
  re-rendering the same document after an edit still keeps your place.
- The copy button on a code block copies exactly the text you see. Hidden `<details>` content
  inside a code block is now shown, and `<br>` copies as a line break.
- A ` ```mermaid ` fence shown as an example inside a longer fence stays code. A document with
  thousands of unclosed fences no longer stalls the Mermaid scan.
- A line of inline code that starts with three backticks no longer hides a following Mermaid
  diagram.
- The "open this file?" dialog shows the full path, with unprintable characters replaced and the
  file extension never cut off.
- Table-of-contents entries show `&` and `<` instead of `&amp;` and `&lt;`.
- An empty or relative `XDG_CONFIG_HOME` no longer writes `settings.json` into the current
  directory. Settings are written atomically, and starting zeile without a theme or font option
  no longer rewrites the file.
- The README screenshots no longer print the "No advertising, no tracking" slogan.
- The deb, rpm, Arch and Flatpak packages did not install `documents.py`, `preferences.py`,
  `launch.py` or `i18n.py`, so the installed app could not start. A test now checks that every
  top-level module is in the staging lists.
- A document that opens with a horizontal rule (`---`) and has another one further down no longer
  loses everything between the two: a block counts as frontmatter only when it starts with a
  `key:` line and holds nothing but YAML-shaped lines.
- Raw HTML in a document can no longer put a text, password or file field into the viewer; every
  input becomes a read-only checkbox, as task lists need. The page's content security policy now
  also blocks `<base>` and form targets.

### Changed

- Settings live in the platform's own per-user config directory (`%APPDATA%\zeile`,
  `~/Library/Application Support/zeile`; Linux is unchanged), and the German translation now loads
  on Windows and macOS, where no `LANG` is set.
- `scripts/check_version.py` also checks `zeile_desktop.py`.
- License policy (2026-11-30): apps are GPL-3.0-or-later; the copyright holder is unified to "André Semek (erdlabs)" in the LICENSE notice, README and file headers. The license is unchanged; the LICENSE file is the official GPL-3.0 text. Released versions keep the license they shipped under.
- The window now reaches the web view only through `DocumentView` (`view.py`), with WebKitGTK as
  the Linux backend (`webkitgtk_view.py`), and the rule for what a clicked link may do lives in
  one tested function, `view.decide()`. Behaviour on Linux is unchanged; this is the groundwork
  for a Windows and macOS web view (#21).
- The markdown pipeline, the settings store and the launch plan now live in `documents.py`,
  `preferences.py` and `launch.py`, none of which import a GUI toolkit: the same document a Linux
  WebKitGTK window renders can be driven by a Windows or macOS shell. The Linux shell (`zeile.py`)
  behaves exactly as before.
- CI runs those core tests on Linux, Windows and macOS, so a platform-specific assumption fails in
  the pull request instead of during a port.

### Removed

- Internal working documents — agent instructions, session handoffs, dead Forgejo templates and a
  stale secret-scan ignore file — are no longer published. Their still-relevant content moved into
  `README.md`, `PRIVACY.md` and this changelog.

## [0.5.0] — 2026-10-27

### Added

- Three new popular dark themes: `vscode-dark` (VS Code Dark+), `one-dark` (Atom One Dark), and `monokai` (Monokai Pro/Classic). Zeile now ships 20 curated themes.
- Dedicated heading color hierarchy: explicit CSS variables (`--h1-color` through `--h6-color`, `--h1-border`, `--h2-border`) across all 20 themes, giving distinctive and readable hierarchy colors to Cyberpunk, Tokyo Night, Solarized Dark, Dracula, Nord, Gruvbox, and others.
- Enhanced blockquote styling: introduced `--quote-fg` alongside theme-tuned quote borders and backgrounds for clear, readable callouts.
- Shell completions (bash, fish, zsh) updated with the new theme choices.

## [0.4.1] — 2026-10-27

### Fixed

- The Fedora `.rpm` now requires `gobject-introspection`: on a minimal system the viewer failed to
  start with "Typelib file for namespace 'cairo' not found" (found by installing the published
  0.4.0 package in a clean container).
- The Flatpak check reports network isolation only when the probe really attempted the connection.
- Documentation: `PRIVACY.md` states the `--enable-mermaid` exception where it describes network
  activity.

## [0.4.0] — 2026-10-27

### Added

- `F1` opens a small list of the keyboard shortcuts (Escape or `F1` closes it).
- Reading width: narrow, standard or wide document column, chosen in the theme and fonts popover and remembered (`reading_width` in `settings.json`; unknown values fall back to standard).
- Man pages in English and German and completions for bash, zsh and fish (`man zeile`); the user
  installer writes the man pages and the bash and fish completions and removes only files it wrote.
- `zeile --help` is translated (German with `LANGUAGE=de`).
- German desktop entries and AppStream metadata for the packages.

### Fixed

- A document with invalid UTF-8 opens (the bad bytes show as U+FFFD); a damaged `settings.json`
  or out-of-range window and zoom values fall back to defaults instead of failing.
- When Mermaid fails (timeout, helper missing, non-zero exit, empty or oversized output) the
  document shows a translated, escaped error block instead of breaking.
- Task list items (`- [x]`) show only the checkbox, without a bullet next to it.

### Changed

- Releases are published only after the `.deb` and `.rpm` are attached (draft first).
- Screenshot generation fails loudly when a PNG cannot be written.

## [0.3.1] — 2026-10-27

### Added

- Flatpak manifest (`packaging/flatpak/`, GNOME 50 runtime, read-only access to the home
  directory, no network), AppStream metainfo and a desktop entry under the id `com.erdlabs.zeile`.
- Debian/Ubuntu `.deb` and Fedora `.rpm` build scripts (`packaging/debian/`, `packaging/rpm/`);
  all system packages share one layout (`packaging/stage.sh`).
- `scripts/package-check.sh` builds a package in a clean container, installs it and starts the viewer.

### Fixed

- The first-start logo was missing in installed packages (it was only found in a source
  checkout); packages now ship it, and a missing image skips the start sequence instead of
  raising an error.

## [0.3.0] — 2026-10-26

### Added

- Start sequence: the first time zeile starts after install, the erdlabs mark fades in and out (about 3 seconds), then the zeile logo fades in and out (about 1.4 seconds) as a skippable overlay while the viewer opens behind it; later starts show no title card. Press any key or click to skip all of it; with GTK animations turned off the frames show without fades. Screen readers get “Start sequence” and “Press any key or click to skip”. The version number is shown only in the About dialog.
- Cyberpunk theme: vivid neon-accented dark theme featuring cyan, magenta, and electric
  green accents against a deep dark navy background.
- Enhanced heading color hierarchy & section separation: headings `h1`–`h6` now use
  theme syntax tokens (`--syn-function`, `--syn-type`, `--syn-keyword`, `--syn-builtin`)
  with clean `h1`/`h2` bottom borders and generous vertical spacing for effortless section scanning.
- Styled code blocks and table headers: `<pre>` code blocks feature an accent-colored
  left border (`3.5px solid var(--accent)`), inline code snippets are distinctively badged
  with subtle borders, table headers feature an accent bottom line, and `hr` dividers use
  an accent gradient.
- Document reading statistics: Table of Contents (`Ctrl+T`) popover displays total
  word count, section count, and estimated reading time (`~X min read`) at the top
  of the outline.
- Filterable Table of Contents: an instant search filter in the TOC popover allows
  quickly filtering through headings in long outlines, with `Enter` jumping directly
  to the first match. Friendly empty state placeholder when no headings exist.
- Heading anchor permalinks: headings (`h1`–`h6`) display a subtle `#` anchor link on hover,
  matching the GitHub/GitLab reading experience.
- Clean intra-document link previews: hovering over heading anchors or internal hash links
  displays a clean `#section-name` in the bottom link preview pill rather than full file URIs.
- GitHub-Flavored Markdown (GFM) Alerts: blockquotes formatted with `> [!NOTE]`,
  `> [!TIP]`, `> [!IMPORTANT]`, `> [!WARNING]`, and `> [!CAUTION]` render as
  styled admonition containers with theme-matching SVG icons, distinct left
  accent borders, and optional custom titles.
- Link hover URL preview: hovering over any link reveals a floating status
  pill at the bottom-left showing the destination URI before clicking, providing
  clear visual feedback for external vs. local document links.
- Fullscreen mode: toggle fullscreen view with `F11` for focused, distraction-free
  reading.
- Freedesktop app icon set: PNG icons from 16×16 up to 512×512 and a scalable
  SVG under `icons/hicolor/`, installed by `install.sh` and packaged in
  `packaging/PKGBUILD`.

### Security

- A link to a local file other than a markdown file or an image (for example `.html`
  or `.svg`) is now handed to the system opener instead of being loaded inside the
  viewer, where it would have rendered without the document's Content-Security-Policy.

### Changed

- `install.sh` prints the fix line for apt and dnf as well as pacman, and no longer
  fails when `xdg-mime` is missing.
- The Arch `PKGBUILD` now installs under `$pkgdir` (it wrote to the build host before).
- Release checksums (`SHA256SUMS`) list bare file names, so `sha256sum -c` works
  next to the downloaded archive.
- CI runs on GitHub-hosted runners and tests Arch, Debian 13, Ubuntu 24.04 and Fedora 43.
- About dialog now shows the app icon, the current version, and the erdlabs
  logo, replacing the stock About dialog.

## [0.2.0] — 2026-09-16

### Added

- Copy button on every code block: hover the block (or focus the button
  with the keyboard; always visible on touch) and a small copy affordance
  appears top-right — click copies the block's plain text to the system
  clipboard and flashes a check mark. Implemented entirely without document
  JavaScript: the button is an `<a href="zeile-copy://N">` whose click is
  intercepted in the WebKit policy handler (verified end-to-end in the
  headless GUI matrix: click → clipboard round trip).
- Automatic language detection for code blocks without a language tag.
  Pygments' `guess_lexer` was measured to misfire badly on realistic
  snippet sizes (Python → "Tera Term macro", JSON/SQL → plain text,
  PythonLexer scoring 1.0 _on JavaScript_), so detection is a new
  rule-based module (`code_lang.py`): shebang fast paths, JSON/YAML/TOML/
  INI/Dockerfile/diff structure checks, weighted per-language indicators
  with threshold + runner-up margin. Untagged fences now highlight;
  ambiguous or prose blocks deliberately stay plain.
- Find-in-page shows a live match count next to the search entry, with a
  clear "No matches" state.
- Launching without a file (app menu / launcher) now opens a markdown file
  chooser instead of exiting with a usage error.
- Window size, maximized state and zoom level persist across sessions
  (`settings.json`); theme/font changes merge into the saved state instead
  of resetting it.
- "Auto" theme follows mid-session system light/dark switches immediately,
  including the Mermaid palette.
- Print and PDF-export buttons degrade visibly when GTK4 print backends
  are missing (insensitive + explanatory tooltip) instead of silently
  no-oping.
- About dialog now shows the erdlabs brand mark.

### Changed

- Local `.md` link navigation defers the document switch out of the WebKit
  policy callback (`GLib.idle_add`), closing the re-entrancy risk.

## [0.1.0] — 2026-09-11

First tagged release. Ported in from a personal-laptop project
(`e14/apps/mdview`) and renamed to `zeile` the same day `mdview` collided
with an existing AUR package and a 144-star GitHub project.

### Added

- 16 curated document themes plus system-following "Auto": GitHub Light/Dark,
  Catppuccin (Latte, Frappé, Macchiato, Mocha), Solarized Light/Dark,
  Gruvbox Light/Dark, Nord, Dracula, Rosé Pine/Dawn, Tokyo Night/Day — each
  with its own full Pygments syntax palette, selectable live from a new
  header-bar popover (`--theme` also works from the CLI).
- Body- and code-font pickers (Inter, Atkinson Hyperlegible, iA Writer,
  Noto Serif, IBM Plex Sans; JetBrains Mono, iA Writer Mono, Fira Code,
  Cascadia Code) with system-fallback stacks (`--body-font`/`--code-font`).
- Theme and font selections persist to `~/.config/zeile/settings.json`
  (defensively parsed; invalid values fall back to defaults).
- Readability polish: tinted blockquotes, zebra + hover table rows, themed
  text selection, `accent-color` task checkboxes, `kbd` keycap styling,
  link focus outlines, print/PDF output forced to a light palette.
- Render a `.md` file in a GTK4 + WebKitGTK window, live-reloading on save
  (debounced 120 ms).
- GitHub-style CSS, light and dark following the system theme, with a
  VSCode-inspired colour accent on headings.
- Tables, footnotes, definition lists, admonitions, task lists
  (`- [ ]`/`- [x]` as real disabled checkboxes), TOC anchors, full Pygments
  syntax-highlighting token coverage.
- YAML frontmatter is stripped before rendering instead of leaking into the
  document as raw text.
- Mermaid diagrams: fenced ` ```mermaid ` blocks, opt-in via
  `--enable-mermaid`, pre-rendered to static SVG by the `mmdc` CLI and
  cached by content hash — the document view itself never runs a live JS
  diagram renderer.
- Find in page (`Ctrl+F`), a table-of-contents overlay (`Ctrl+T`), and
  local `.md`/`.markdown` link navigation with back/forward history
  (`Alt+Left`/`Alt+Right`).
- Print (`Ctrl+P`) and a header button to export straight to PDF.
- An About dialog showing the current version.
- German and English UI strings via `gettext` (`po/de.po`).
- `install.sh`: launcher, desktop entry, mime association, a dependency
  check that names the exact missing `pacman` package, and `--uninstall`.

### Changed

- All colours in `assets/style.css` (including the previously hardcoded
  Pygments token blocks) now flow through CSS variables; themes are pure
  variable blocks in `assets/themes.css`, switched via `data-theme` /
  `data-font-*` attributes on `<html>` — instant, no re-render, scroll and
  zoom preserved. Only a Mermaid light↔dark flip triggers a real reload.
- Choosing a dark theme also prefers the dark GTK style, so the header bar
  matches the document.

### Fixed

- Theme/font switching was a silent no-op after the first switch on a page:
  the injected JS used `const root = …`, whose top-level binding persists
  across `evaluate_javascript()` calls, so every later call died with a
  SyntaxError nothing surfaced. Now uses direct `documentElement` calls.
- Scroll position is actually restored after a reload now — and the original
  approach was doubly broken: `__zeileScroll` was stashed on the page being
  replaced (gone with the fresh document's fresh JS global) and the save
  raced the immediately-following `load_html`. The offset is now read into
  Python first, and restored after WebKit's `load-changed` FINISHED, clamped
  to the new document height.
- Mermaid output is defensively stripped of `<script>` elements and `on*=`
  handler attributes in `mermaid_render` before it reaches the page:
  empirically, mmdc 11.17.0 / mermaid 11.17.2 ignores the
  `flowchart.htmlLabels:false` config (labels arrive as `<foreignObject>`
  HTML), so the previously assumed suppression does not hold and the SVG
  — which is injected after the nh3 pass — now gets its own pass. Covered
  by `tests/test_mermaid_render.py`.
- Known platform limitation documented: on GTK 4.22 (Arch `gtk4 1:4.22.4`)
  the print dialog and PDF export no-op because GTK4 no longer ships print
  backends and no follow-up package provides them.
- `codehilite` line-number/token styles: `.gu` (Generic.Subheading) keeps a
  theme-relative colour instead of a hardcoded one; `.mi`/`.mf` numbers
  share the numeric token colour consistently.

### Security

A `.md` file is untrusted content by the time it reaches this app (it is
the default handler for `text/markdown`). The document WebView runs with:

- Document JavaScript structurally disabled
  (`enable-javascript-markup=False`) — a `<script>` or `onerror=` in the
  source cannot run.
- The converted HTML run through an explicit `nh3` sanitizer allowlist —
  `<script>`, event handlers, `javascript:`/`data:` URLs, `<iframe>`/
  `<object>`/`<embed>`, and `<style>` blocks are stripped.
- A Content-Security-Policy (`default-src 'none'`).
- An ephemeral `WebKit.NetworkSession` and a navigation-policy handler that
  only allows `file://` links under the open document's own directory —
  everything else is handed to the system's default opener instead of
  being loaded in this window.
- No persistent storage (HTML5 local storage and database both off).
- Developer tools off by default, behind `--debug`/`ZEILE_DEBUG`.
