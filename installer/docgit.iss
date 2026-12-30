; DocGit Windows Installer Script (Inno Setup 6)
; Compiled automatically via build_windows.py or directly with:
;   ISCC.exe /DAppVersion=0.1.0 installer\docgit.iss

#ifndef AppName
  #define AppName "DocGit"
#endif
#ifndef AppVersion
  #define AppVersion "0.2.0"
#endif
#ifndef AppPublisher
  #define AppPublisher "DocGit"
#endif
#ifndef AppExeName
  #define AppExeName "DocGit.exe"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\DocGit"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif
#ifndef IconFile
  #define IconFile "..\assets\docgit.ico"
#endif
#ifndef LicenseFile
  #define LicenseFile "..\LICENSE"
#endif
#ifndef WizardImageFile
  #define WizardImageFile "wizard_large.bmp"
#endif
#ifndef WizardSmallImageFile
  #define WizardSmallImageFile "wizard_small.bmp"
#endif

[Setup]
; Fixed AppId so future upgrades replace previous versions cleanly
AppId={{7D9B4C2A-3E1F-4B89-9A61-6C5E2D4F8A10}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
LicenseFile={#LicenseFile}
; Per-user install by default (no UAC needed), with option for all users
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=DocGit-Setup-{#AppVersion}
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName}
WizardStyle=modern
#if FileExists(WizardImageFile)
WizardImageFile={#WizardImageFile}
#endif
#if FileExists(WizardSmallImageFile)
WizardSmallImageFile={#WizardSmallImageFile}
#endif
Compression=lzma2/max
SolidCompression=yes
AppMutex=Local\DocGitDesktopAppMutex_v1
CloseApplications=yes
RestartApplications=no
VersionInfoVersion={#AppVersion}.0
VersionInfoDescription=DocGit Windows Setup
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersion}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "contextmenu"; Description: "Add ""Open with DocGit"" to Windows Explorer folder menu"; GroupDescription: "Windows Integration:"

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal\docgit\static\assets"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Comment: "Git-backed document version control"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon; Comment: "Git-backed document version control"

[Registry]
; Register App Paths so "DocGit" can be launched from Win+R / ShellExecute
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\App Paths\{#AppExeName}"; ValueType: string; ValueName: ""; ValueData: "{app}\{#AppExeName}"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\App Paths\{#AppExeName}"; ValueType: string; ValueName: "Path"; ValueData: "{app}"

; Optional Windows Explorer folder context menu ("Open with DocGit")
Root: HKA; Subkey: "Software\Classes\Directory\shell\DocGit"; ValueType: string; ValueName: ""; ValueData: "Open with DocGit"; Tasks: contextmenu; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\Directory\shell\DocGit"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExeName},0"; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\Directory\shell\DocGit\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExeName}"" ""%1"""; Tasks: contextmenu

Root: HKA; Subkey: "Software\Classes\Directory\Background\shell\DocGit"; ValueType: string; ValueName: ""; ValueData: "Open with DocGit"; Tasks: contextmenu; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\Directory\Background\shell\DocGit"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExeName},0"; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\Directory\Background\shell\DocGit\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExeName}"" ""%V"""; Tasks: contextmenu

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
