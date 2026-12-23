; Inno Setup script for KinderSort-Setup.exe.
; Build the app folder first: pyinstaller --noconfirm KinderSort.spec
; Then: iscc /DAppVersion=1.4.1 installer.iss

#ifndef AppVersion
  #error Pass the version, for example /DAppVersion=1.4.1
#endif

[Setup]
; Never change AppId: Windows uses it to recognise and upgrade KinderSort.
AppId={{7C0B6B0E-53C4-4E0B-9C55-2B8E3A6D41F7}
AppName=KinderSort
AppVersion={#AppVersion}
AppVerName=KinderSort {#AppVersion}
VersionInfoVersion={#AppVersion}
; Installs for the current user only, so no administrator password is needed.
PrivilegesRequired=lowest
DefaultDirName={autopf}\KinderSort
DisableDirPage=yes
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
OutputDir=dist
OutputBaseFilename=KinderSort-Setup
UninstallDisplayName=KinderSort
UninstallDisplayIcon={app}\KinderSort.exe

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"

[InstallDelete]
; Remove library files left by an older version before copying the new ones.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\KinderSort\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\KinderSort"; Filename: "{app}\KinderSort.exe"
Name: "{autodesktop}\KinderSort"; Filename: "{app}\KinderSort.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\KinderSort.exe"; Description: "Open KinderSort now"; Flags: nowait postinstall skipifsilent
