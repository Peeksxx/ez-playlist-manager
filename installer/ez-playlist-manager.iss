#define AppName "EZ-Playlist-Manager"
#define AppFile AppName + ".exe"
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{B3E0C5D7-52A4-4C1B-9F0E-6D8A17C24E95}
AppName={#AppName}
AppVersion={#AppVersion}
VersionInfoVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Peeksxx
AppPublisherURL=https://github.com/Peeksxx/ez-playlist-manager
DefaultDirName={autopf}\{#AppName}
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=..\out
OutputBaseFilename={#AppName}-Setup-{#AppVersion}
SetupIconFile=..\build\icon.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#AppFile}
UninstallDisplayName={#AppName}
CloseApplications=no

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\out\{#AppName}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppFile}"; AppUserModelID: "peeksxx.EZ-Playlist-Manager"

[Run]
Filename: "{app}\{#AppFile}"; Description: "Open {#AppName}"; Flags: postinstall nowait skipifsilent

[Code]
function RunHidden(Name, Options: String): Boolean;
var
  Code: Integer;
begin
  Result := Exec(Name, Options, '', SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0);
end;

procedure StopApp;
var
  Waited: Integer;
begin
  { Closing it normally lets it finish saving. The processes AI apps started have no window and are ended after that. }
  RunHidden(ExpandConstant('{sys}\taskkill.exe'), '/im {#AppFile}');
  Waited := 0;
  while (Waited < 10) and RunHidden(ExpandConstant('{cmd}'),
    '/c tasklist /v /fi "imagename eq {#AppFile}" | find "{#AppName}" | find /v "N/A"') do
  begin
    Sleep(500);
    Waited := Waited + 1;
  end;
  RunHidden(ExpandConstant('{sys}\taskkill.exe'), '/f /im {#AppFile}');
  Sleep(300);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopApp;
  Result := '';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  App: String;
begin
  if CurUninstallStep <> usUninstall then
    exit;
  StopApp;
  App := ExpandConstant('{app}\{#AppFile}');
  RunHidden(App, '--disconnect-ai');
  if not UninstallSilent and
    (MsgBox('Also delete your Spotify login and the saved copy of your library?' + #13#10 + 'Choose No if you plan to reinstall.',
      mbConfirmation, MB_YESNO) = IDYES) then
    RunHidden(App, '--delete-data');
end;
