# Windows packages

Two files per release, both built on a `windows-latest` GitHub-hosted runner (nothing is
cross-compiled) by `.github/workflows/build-desktop.yml`:

| File | What |
| ---- | ---- |
| `zeile-VERSION-windows-x64-portable.zip` | PyInstaller one-dir build. Unzip anywhere, run `zeile.exe`. Settings go to `%APPDATA%\zeile\settings.json`, never into the folder. |
| `zeile-VERSION-windows-x64-setup.exe` | Inno Setup installer built from `zeile.iss`: per user (no administrator rights, installs under `%LOCALAPPDATA%\Programs\zeile`), a Start menu entry, an optional "Open with" entry for `.md`/`.markdown`, an uninstaller that removes what the installer wrote. English and German wizard. |

Both ship the same `zeile.exe`, which is `zeile_desktop.py` frozen by `packaging/desktop/zeile.spec`.

## Requirements on the machine

Windows 10 or 11, x64, with the **Microsoft Edge WebView2 Runtime** (preinstalled on Windows 11 and
on current Windows 10). Without it `zeile.exe` shows a message in English and in your language and
exits; it does not fall back to Internet Explorer's engine. The runtime is not bundled: it is a
Microsoft component that Microsoft updates.

## Unsigned: SmartScreen

The files carry no code-signing certificate. Windows SmartScreen therefore says "Windows protected
your PC" the first time: choose "More info", then "Run anyway". Reputation builds with downloads; a
certificate would remove the prompt and is optional, not required to ship. Compare the download
with `SHA256SUMS` from the release page:

```powershell
(Get-FileHash .\zeile-VERSION-windows-x64-setup.exe -Algorithm SHA256).Hash
```

## Build it yourself

On Windows with Python 3.12, from a checkout:

```powershell
python -m pip install -r packaging\desktop\requirements.txt
pwsh packaging\windows\build-windows.ps1 -Version 0.5.0
```

The script needs Inno Setup 6 (`iscc`); it is on the GitHub runner image and the script installs it
with Chocolatey when missing. Output lands in `dist\`.

## What CI checks

Before building, on the runner: the shell's unit tests and `python zeile_desktop.py --self-test`
(a real WebView2 window, a document with a `<script>` and a remote `<img>`, a loopback server
counting requests). After building: the unzipped portable build and the installed build each run
`zeile.exe --self-test`; the installer is run silently, the Start menu entry and the "Open with"
registry keys are checked, and the uninstaller must leave none of them behind.

## Silent install

```powershell
zeile-VERSION-windows-x64-setup.exe /VERYSILENT /NORESTART /TASKS=assoc   # assoc = "Open with" entry
"%LOCALAPPDATA%\Programs\zeile\unins000.exe" /VERYSILENT
```
