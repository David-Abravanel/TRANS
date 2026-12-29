#define AppVersion "1.0.0-rc.2"
#define Payload "..\build\windows\payload"
#define ReadyNotice "Setup includes a private Python runtime and adds trans to your user PATH. TRANS requires Google Chrome and sends each document you translate to Google."
#define FinishNotice "TRANS is installed. Open a new Command Prompt or Windows Terminal and type trans --help to get started."

[Setup]
AppId=David-Abravanel.TRANS
AppName=TRANS
AppVersion={#AppVersion}
AppPublisher=David-Abravanel
AppPublisherURL=https://github.com/David-Abravanel/TRANS
DefaultDirName={localappdata}\Programs\TRANS
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableWelcomePage=yes
DisableReadyPage=no
WizardStyle=modern
ChangesEnvironment=yes
OutputDir=..\dist
OutputBaseFilename=TRANS-Setup
Compression=lzma2/fast
SolidCompression=yes
UninstallDisplayIcon={app}\bin\trans.exe

[Messages]
ReadyLabel1=Install TRANS for your Windows account
ReadyLabel2a={#ReadyNotice}
ReadyLabel2b={#ReadyNotice}
FinishedLabel={#FinishNotice}
FinishedLabelNoIcons={#FinishNotice}

[Files]
Source: "{#Payload}\runtime\*"; DestDir: "{app}\runtime"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#Payload}\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "user_path.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "check_runtime.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Payload}\bin\trans.exe"; DestDir: "{app}\bin"; Flags: ignoreversion; AfterInstall: VerifyInstallation

[UninstallDelete]
Type: files; Name: "{app}\path-added"

[Code]
function InitializeSetup: Boolean;
var
  ErrorCode: Integer;
begin
  Result := FileExists(ExpandConstant('{localappdata}\Google\Chrome\Application\chrome.exe')) or
            FileExists(ExpandConstant('{commonpf64}\Google\Chrome\Application\chrome.exe')) or
            FileExists(ExpandConstant('{commonpf32}\Google\Chrome\Application\chrome.exe'));
  if Result then Exit;
  Log('Google Chrome not found. Setup cannot continue.');
  if WizardSilent then Exit;
  if MsgBox('TRANS needs Google Chrome in its standard Windows location.' + #13#10 +
            'Install Chrome, then run TRANS Setup again.' + #13#10#13#10 +
            'Open the official Chrome download page now?', mbConfirmation, MB_YESNO) = IDYES then
    if not ShellExec('open', 'https://www.google.com/chrome/', '', '', SW_SHOWNORMAL,
                     ewNoWait, ErrorCode) then
      MsgBox('Visit https://www.google.com/chrome/ to install Chrome.', mbInformation, MB_OK);
end;

function RunPrivate(const ProgramName, Args: String): Boolean;
var
  ExitCode: Integer;
begin
  Result := Exec(ExpandConstant('{app}\') + ProgramName, Args, ExpandConstant('{app}'),
                 SW_HIDE, ewWaitUntilTerminated, ExitCode) and (ExitCode = 0);
  if not Result then Log(Format('%s failed (%d)', [ProgramName, ExitCode]));
end;

procedure VerifyInstallation;
var
  ExitCode: Integer;
  Output: TExecOutput;
begin
  if not RunPrivate('runtime\python.exe', '-I -B check_runtime.py') then
    RaiseException('The private TRANS runtime did not start. Installation stopped.');
  if not ExecAndCaptureOutput(ExpandConstant('{app}\bin\trans.exe'), '--version',
          ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ExitCode, Output) or
     (ExitCode <> 0) or (GetArrayLength(Output.StdOut) <> 1) then
    RaiseException('TRANS failed its startup check. Installation stopped.');
  if Trim(Output.StdOut[0]) <> 'TRANS {#AppVersion}' then
    RaiseException('Unexpected TRANS version. Installation stopped.');
  Log('Verified: ' + Output.StdOut[0]);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    if not RunPrivate('runtime\python.exe', '-I -B user_path.py add') then
      RaiseException('Could not update your user PATH. Reinstall TRANS or use the full path to trans.exe.');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    if FileExists(ExpandConstant('{app}\path-added')) then
      if not RunPrivate('runtime\python.exe', '-I -B user_path.py remove') then
        SuppressibleMsgBox('Could not remove this entry from your user PATH: ' +
          ExpandConstant('{app}\bin'), mbError, MB_OK, IDOK);
end;
