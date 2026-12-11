; Inno Setup script for ScreenGrab-OCR
#define MyAppName "ScreenGrab-OCR"
#define MyAppVersion "1.1"
#define MyAppPublisher "ScreenGrab-OCR"
#define MyAppExeName "ScreenGrabOCR.exe"
#define MyAppId "{{7C8B6E4A-3D21-4F9A-B6C2-9E1D5A7F3C80}"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\ScreenGrabOCR
DefaultGroupName={#MyAppName}
OutputDir=..\installer_output
OutputBaseFilename=ScreenGrabOCR_Setup
SetupIconFile=..\dist\app.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
UsedUserAreasWarning=no
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "autorun"; Description: "Добавить в автозапуск при входе в Windows"; GroupDescription: "Дополнительно:"

[Files]
Source: "..\dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\app.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\shutter.wav"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\tessdata\*"; DestDir: "{app}\tessdata"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\dist\tesseract\tesseract.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\tesseract\*.dll"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\app.ico"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\app.ico"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "ScreenGrabOCR"; ValueData: """{app}\{#MyAppExeName}"""; Flags: uninsdeletevalue; Tasks: autorun

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

