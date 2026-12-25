; Bộ cài cho Windows (Inno Setup 6). Gọi qua packaging/windows/build.py.
; Cài cho riêng tài khoản đang dùng nên không cần quyền quản trị. Gỡ thì giữ lại cấu hình và bản nháp.
#ifndef Version
  #error Hãy chạy packaging/windows/build.py, nó truyền số phiên bản vào đây
#endif

[Setup]
AppId={{480FFB95-80C6-40B4-83DE-AA345007E709}
AppName=sSQL
AppVersion={#Version}
AppVerName=sSQL {#Version}
AppPublisher=sSQL
DefaultDirName={autopf}\sSQL
DisableDirPage=auto
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=..\..\dist
OutputBaseFilename=sSQL-{#Version}-setup
SetupIconFile=..\..\build\ssql.ico
UninstallDisplayIcon={app}\sSQL.exe
UninstallDisplayName=sSQL
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[InstallDelete]
; Bản cũ có thể có file mà bản mới không còn dùng.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\..\dist\sSQL\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\sSQL"; Filename: "{app}\sSQL.exe"
Name: "{autodesktop}\sSQL"; Filename: "{app}\sSQL.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\sSQL.exe"; Description: "{cm:LaunchProgram,sSQL}"; Flags: nowait postinstall skipifsilent
