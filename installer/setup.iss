; Inno Setup script for ScreenGrab-OCR
#define MyAppName "ScreenGrab-OCR"
#define MyAppVersion "1.0"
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

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\app.ico"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\app.ico"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "ScreenGrabOCR"; ValueData: """{app}\{#MyAppExeName}"""; Flags: uninsdeletevalue; Tasks: autorun

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
begin
  if CurStep = ssPostInstall then
  begin
    // Тихая установка Tesseract OCR через winget (если ещё не установлен).
    // Ошибка установки не прерывает установку программы — ошибка только пишется в лог.
    Log('Проверка/установка Tesseract OCR через winget...');
    Exec('winget.exe',
         'install --id UB-Mannheim.TesseractOCR --exact --accept-package-agreements ' +
         '--accept-source-agreements --silent --disable-interactivity',
         '', 0, ewWaitUntilTerminated, ResultCode);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  // Ничего не удаляем из Tesseract: он общий системный компонент.
end;
