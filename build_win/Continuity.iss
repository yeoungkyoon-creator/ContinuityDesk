#define AppVer GetEnv("APPVER")
#if AppVer == ""
  #define AppVer "2.3"
#endif

[Setup]
AppId={{6C1F4E2A-5B7D-4E8C-9A31-0C47E1D2B8F5}
AppName=Continuity
AppVersion={#AppVer}
AppPublisher=한마음
DefaultDirName={localappdata}\Programs\Continuity
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=arm64 x64compatible
ArchitecturesInstallIn64BitMode=arm64 x64compatible
OutputDir=..\out
OutputBaseFilename=Continuity-Setup
SetupIconFile=..\icon.ico
UninstallDisplayIcon={app}\Continuity.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=force

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Files]
Source: "..\dist\Continuity\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "cleanup.ps1"; Flags: dontcopy

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{userdesktop}\Continuity"; Filename: "{app}\Continuity.exe"
Name: "{userprograms}\Continuity"; Filename: "{app}\Continuity.exe"

[Run]
Filename: "{app}\Continuity.exe"; Description: "Continuity 실행"; Flags: nowait postinstall

[UninstallRun]
Filename: "taskkill.exe"; Parameters: "/F /IM Continuity.exe"; Flags: runhidden; RunOnceId: "KillApp"
Filename: "reg.exe"; Parameters: "delete HKCU\Software\Microsoft\Windows\CurrentVersion\Run /v Continuity /f"; Flags: runhidden; RunOnceId: "DelRun"

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Result := '';
  ExtractTemporaryFile('cleanup.ps1');
  Exec('powershell.exe', '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{tmp}\cleanup.ps1') + '"',
       '', SW_HIDE, ewWaitUntilTerminated, Code);
end;
