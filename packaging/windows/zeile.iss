; SPDX-License-Identifier: GPL-3.0-or-later
; Copyright (C) 2026 André Semek (erdlabs)
; Per-user installer for the Windows build. Needs no administrator rights.
;   iscc /DAppVersion=0.6.2 /DSourceDir=dist\zeile /DOutputDir=dist packaging\windows\zeile.iss
#ifndef AppVersion
  #error Pass /DAppVersion=x.y.z
#endif
#ifndef SourceDir
  #define SourceDir "..\..\dist\zeile"
#endif
#ifndef OutputDir
  #define OutputDir "..\..\dist"
#endif

[Setup]
AppId={{B3F6D1A2-5C0E-4E7B-9D2A-6A8E1F0C7C41}
AppName=zeile
AppVersion={#AppVersion}
AppVerName=zeile {#AppVersion}
AppPublisher=erdlabs
AppPublisherURL=https://github.com/DnaMes/zeile
AppSupportURL=https://github.com/DnaMes/zeile/issues
; lowest: installs under %LOCALAPPDATA%\Programs, writes only to HKCU, no UAC prompt
PrivilegesRequired=lowest
DefaultDirName={autopf}\zeile
DefaultGroupName=zeile
DisableProgramGroupPage=yes
UninstallDisplayName=zeile
SetupIconFile=zeile.ico
UninstallDisplayIcon={app}\zeile.exe
LicenseFile={#SourceDir}\LICENSE
OutputDir={#OutputDir}
OutputBaseFilename=zeile-{#AppVersion}-windows-x64-setup
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
ChangesAssociations=yes
ShowLanguageDialog=auto

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "german"; MessagesFile: "compiler:Languages\German.isl"

[Tasks]
; off by default: the owner of the machine decides, zeile never grabs .md on its own
Name: "assoc"; Description: "{cm:AssocMd}"; GroupDescription: "{cm:AssocGroup}"; Flags: unchecked

[CustomMessages]
english.AssocMd=Offer zeile in the "Open with" menu for .md and .markdown files
english.AssocGroup=File types:
german.AssocMd=zeile im Menü "Öffnen mit" für .md- und .markdown-Dateien anbieten
german.AssocGroup=Dateitypen:

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\zeile"; Filename: "{app}\zeile.exe"

[Registry]
; "Open with" only: a ProgId plus an OpenWithProgids entry, never the default handler.
; All under HKCU; uninsdeletekey/uninsdeletevalue remove exactly what was written.
Root: HKCU; Subkey: "Software\Classes\zeile.markdown"; ValueType: string; ValueName: ""; ValueData: "Markdown document"; Flags: uninsdeletekey; Tasks: assoc
Root: HKCU; Subkey: "Software\Classes\zeile.markdown\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\zeile.exe,0"; Tasks: assoc
Root: HKCU; Subkey: "Software\Classes\zeile.markdown\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\zeile.exe"" ""%1"""; Tasks: assoc
Root: HKCU; Subkey: "Software\Classes\.md\OpenWithProgids"; ValueType: string; ValueName: "zeile.markdown"; ValueData: ""; Flags: uninsdeletevalue; Tasks: assoc
Root: HKCU; Subkey: "Software\Classes\.markdown\OpenWithProgids"; ValueType: string; ValueName: "zeile.markdown"; ValueData: ""; Flags: uninsdeletevalue; Tasks: assoc

[Run]
Filename: "{app}\zeile.exe"; Description: "{cm:LaunchProgram,zeile}"; Flags: nowait postinstall skipifsilent
