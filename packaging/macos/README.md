# macOS packages

Built on native GitHub-hosted macOS runners (nothing is cross-compiled or emulated) by
`.github/workflows/build-desktop.yml`, with `packaging/macos/build-macos.sh`:

| File | Runner | What |
| ---- | ------ | ---- |
| `zeile-VERSION-macos-arm64.dmg` / `.zip` | `macos-latest` (Apple silicon) | `zeile.app` in a disk image with an Applications link; the same app as a zip made with `ditto`. |
| `zeile-VERSION-macos-x86_64.dmg` / `.zip` | `macos-15-intel` | The same build for Intel Macs. |

The app is `zeile_desktop.py` frozen by PyInstaller (`packaging/desktop/zeile.spec`) around
WKWebView, which is part of macOS (11 or later). It is **ad-hoc signed only**: Apple silicon
refuses to run unsigned code, so the build signs with the "-" identity, which is not a developer
identity and carries no trust.

## Unsigned and not notarised: Gatekeeper

Notarisation needs the Apple Developer Program (99 USD a year). Without it, a browser-downloaded
`zeile.app` is quarantined and macOS says it "cannot be opened". Pick one:

- Control-click `zeile.app`, choose Open, confirm. On macOS 15 and later: try to open it once, then
  System Settings, Privacy & Security, scroll down, "Open Anyway".
- Or remove the download flag once, from Terminal:
  `xattr -dr com.apple.quarantine /Applications/zeile.app`

Compare the download with `SHA256SUMS` from the release page: `shasum -a 256 zeile-VERSION-macos-arm64.dmg`.

## Not done

- A universal2 build: the Intel and Apple silicon builds are two native builds instead, because a
  universal2 app needs every dependency wheel in universal2 form.
- Developer ID signing and notarisation (needs the owner's Apple account).
- Opening a file by double-clicking it in Finder: the bundle declares the markdown document type and
  starts with `argv_emulation`, but only a person at a Mac can confirm it.

## Build it yourself

```sh
python3 -m pip install -r packaging/desktop/requirements.txt
packaging/macos/build-macos.sh 0.5.0 "$(uname -m)"     # arm64 or x86_64
```

## What CI checks

Before building, on the runner: the shell's unit tests and `python zeile_desktop.py --self-test`
(a real WKWebView window, a document with a `<script>` and a remote `<img>`, a loopback server
counting requests; a 5 MB image; a click on a relative document link). After building, three
smokes run `zeile --self-test` and must exit 0: the built `.app`, the `.app` unpacked from the
zip and the `.app` inside the mounted dmg. The unpacked and the mounted copy also pass
`codesign --verify`.
