; Windows installer for Family Photo Archive (Inno Setup 7).
; Built by scripts/build.ps1, which passes AppVersion and checks the inputs:
;   dist\FamilyPhotoArchive\                      the PyInstaller app folder
;   packaging\redist\MicrosoftEdgeWebView2RuntimeInstallerX64.exe
;       Microsoft's offline WebView2 installer, so a PC that has never been
;       online can still install (Windows 11 and most Windows 10 PCs already
;       have WebView2; it is only run when missing).
;
; The installer and uninstaller only ever touch the program folder and
; shortcuts. The photo archive and the per-user settings (%APPDATA%) are
; never removed.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "Family Photo Archive"
#define AppExe "FamilyPhotoArchive.exe"
#define Root ".."

[Setup]
AppId={{6C1E3A9B-2F4D-4E8A-9B7C-5D2F1A3E8C41}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppName}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; Installs for the current user without asking for an administrator password;
; someone with admin rights can choose "install for all users" instead.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
SetupIconFile={#Root}\packaging\assets\app.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
OutputDir={#Root}\dist\installer
OutputBaseFilename=FamilyPhotoArchive-Setup-{#AppVersion}
Compression=lzma2/normal
SolidCompression=yes
LZMAUseSeparateProcess=yes
; Close the app (it holds this mutex) before replacing its files.
AppMutex=Local\FamilyPhotoArchive-SingleInstance
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
WelcomeLabel2=This will install [name/ver] on your computer.%n%nEverything runs on this computer. Nothing is sent over the internet.
UninstalledAll=%1 was removed from your computer.%n%nYour photo archive and your photos were not touched.

[Tasks]
Name: "desktopicon"; Description: "Put a shortcut on the desktop"; GroupDescription: "Shortcuts:"

[Files]
Source: "{#Root}\dist\FamilyPhotoArchive\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#Root}\packaging\redist\MicrosoftEdgeWebView2RuntimeInstallerX64.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall; Check: NeedsWebView2

[InstallDelete]
; Files from an older version that this version no longer ships.
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{tmp}\MicrosoftEdgeWebView2RuntimeInstallerX64.exe"; Parameters: "/silent /install"; \
  StatusMsg: "Installing Microsoft Edge WebView2 (needed to show the app's window)…"; Check: NeedsWebView2; Flags: waituntilterminated
Filename: "{app}\{#AppExe}"; Description: "Open {#AppName} now"; Flags: nowait postinstall skipifsilent

[Code]
const
  WebView2Key = 'Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

function HasVersion(Root: Integer; Key: String): Boolean;
var
  Version: String;
begin
  Result := RegQueryStringValue(Root, Key, 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0');
end;

function NeedsWebView2: Boolean;
begin
  Result := not (HasVersion(HKLM, 'SOFTWARE\WOW6432Node\' + WebView2Key) or
                 HasVersion(HKLM, 'SOFTWARE\' + WebView2Key) or
                 HasVersion(HKCU, 'Software\' + WebView2Key));
end;
