[Setup]
AppName=SaboDrive
AppVersion=0.1.0
DefaultDirName={localappdata}\Programs\SaboDrive
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=dist
OutputBaseFilename=SaboDrive-Setup
Compression=lzma2/fast
SolidCompression=yes
UninstallDisplayIcon={app}\SaboDrive.exe
[Files]
Source: "dist\SaboDrive\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
[Tasks]
Name: "desktop"; Description: "Create a desktop shortcut"; Flags: unchecked
Name: "startup"; Description: "Start at sign-in"; Flags: unchecked
[Icons]
Name: "{userprograms}\SaboDrive"; Filename: "{app}\SaboDrive.exe"
Name: "{userdesktop}\SaboDrive"; Filename: "{app}\SaboDrive.exe"; Tasks: desktop
Name: "{userstartup}\SaboDrive"; Filename: "{app}\SaboDrive.exe"; Tasks: startup
[Run]
Filename: "https://winfsp.dev/rel/"; Description: "Get WinFsp to enable the experimental Explorer drive"; Flags: shellexec postinstall skipifsilent; Check: MissingDriver
[Code]
function MissingDriver: Boolean;
begin
  Result := not FileExists(ExpandConstant('{commonpf32}\WinFsp\bin\winfsp-x64.dll'));
end;
