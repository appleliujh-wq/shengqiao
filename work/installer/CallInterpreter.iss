; Built with Inno Setup 6.7.4. The kernel driver requires native AMD64 Windows.
#define ShortcutName "中西双向通话翻译"
#define ProductName "声桥 · 双向通话翻译"
#define ProductVersion "1.9.3"
#define VersionDir AddBackslash("{app}\versions") + ProductVersion
#define InstalledExe "Shengqiao.exe"

[Setup]
AppId={{32FAF041-83AA-4D16-A131-BFC83DBCCAC1}
AppName={#ProductName}
AppVersion={#ProductVersion}
VersionInfoVersion={#ProductVersion}.0
VersionInfoDescription={#ProductName}安装程序
VersionInfoProductName={#ProductName}
VersionInfoProductVersion={#ProductVersion}.0
DefaultDirName={autopf}\CallInterpreter
DefaultGroupName={#ShortcutName}
UninstallDisplayIcon={#VersionDir}\{#InstalledExe}
UninstallDisplayName={#ProductName}
OutputDir={#ReleaseOutput}
OutputBaseFilename=CallInterpreter-Setup-{#ProductVersion}-x64
SetupIconFile=..\call-interpreter\CallInterpreter.ico
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=commandline
UsePreviousPrivileges=no
DisableWelcomePage=yes
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=no
DisableReadyMemo=no
DisableFinishedPage=no
RestartIfNeededByRun=no
RestartApplications=no
SetupLogging=yes
WizardStyle=modern
Compression=lzma2/fast
SolidCompression=no

[Languages]
Name: "zh"; MessagesFile: "ChineseSimplified.isl"

[Messages]
ReadyLabel1=将安装声桥并创建桌面快捷方式。
ReadyLabel2b=点击“安装”开始。

[Files]
Source: "..\setup-driver\Install-Voicemeeter.ps1"; Flags: dontcopy
Source: "{#DriverPackage}"; Flags: dontcopy nocompression
Source: "{#FrozenApp}"; DestDir: "{#VersionDir}"; DestName: "{#InstalledExe}"; Flags: ignoreversion
Source: "..\call-interpreter\使用说明.html"; DestDir: "{#VersionDir}"; Flags: ignoreversion

Source: "..\..\LICENSE"; DestDir: "{#VersionDir}"; Flags: ignoreversion
Source: "..\..\THIRD_PARTY.md"; DestDir: "{#VersionDir}"; Flags: ignoreversion
Source: "..\..\licenses\*"; DestDir: "{#VersionDir}\licenses"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#RuntimeLicenses}\*"; DestDir: "{#VersionDir}\licenses\runtime"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autodesktop}\{#ShortcutName}"; Filename: "{#VersionDir}\{#InstalledExe}"; WorkingDir: "{#VersionDir}"
Name: "{group}\{#ShortcutName}"; Filename: "{#VersionDir}\{#InstalledExe}"; WorkingDir: "{#VersionDir}"
Name: "{group}\使用说明"; Filename: "{#VersionDir}\使用说明.html"; WorkingDir: "{#VersionDir}"

[Run]
Filename: "{#VersionDir}\{#InstalledExe}"; Parameters: "--channels"; WorkingDir: "{#VersionDir}"; Description: "打开声桥"; Flags: postinstall skipifsilent nowait; Check: CanLaunch

[Code]
var
  DriverReady, RestartForAudio, FirstLaunchScheduled: Boolean;

function DriverSkipped: Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), '/NODRIVER') = 0 then begin
      Result := True;
      Exit;
    end;
end;

function CanLaunch: Boolean;
begin
  Result := not RestartForAudio;
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo,
  MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
begin
  Result := '安装位置' + NewLine + Space + WizardDirValue;
  if not DriverSkipped then
    Result := Result + NewLine + NewLine +
      '虚拟声卡' + NewLine + Space + '安装包包含运行环境和 Voicemeeter Banana，会按需安装驱动。首次安装驱动后请保存工作并重启。' +
      NewLine + NewLine + 'Voicemeeter Banana 是 VB-Audio 的捐助软件（www.voicemeeter.com），欢迎支持。' +
      NewLine + '企业使用请按部署数量购买许可。条款见 vb-audio.com/Services/licensing.htm。';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ScriptDir, ShellPath, Params, LastError: String;
  ExitCode: Integer;
  ProgressPage: TOutputMarqueeProgressWizardPage;
begin
  Result := '';
  if DriverReady then Exit;
  if not DriverSkipped and not IsAdminInstallMode then begin
    Result := '安装虚拟声卡需要管理员权限。请退出后双击本安装程序，并在 Windows 提示时允许安装。';
    Exit;
  end;
  ProgressPage := CreateOutputMarqueeProgressPage('正在检查虚拟声卡', '正在准备通话所需的音频设备。');
  ProgressPage.SetText('正在检查或安装 Voicemeeter Banana，可能需要几分钟。', '');
  ProgressPage.Show;
  ProgressPage.Animate;
  try
    try
      ExtractTemporaryFile('Install-Voicemeeter.ps1');
      ExtractTemporaryFile('VoicemeeterSetup_v2130.zip');
      ScriptDir := ExpandConstant('{tmp}');
      ShellPath := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
      Params := '-NoLogo -NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File "' + ScriptDir + '\Install-Voicemeeter.ps1"';
      if DriverSkipped then begin
        Params := Params + ' -VerifyPackageOnly';
        Log('Audio prerequisite: verifying embedded package only (/NODRIVER).');
      end;
      if not ExecAndLogOutput(ShellPath, Params, ScriptDir, SW_HIDE, ewWaitUntilTerminated, ExitCode, nil) then begin
        Result := '无法启动虚拟声卡安装程序。' + #13#10 + SysErrorMessage(ExitCode);
        Exit;
      end;
      Log(Format('Audio prerequisite exit code %d.', [ExitCode]));
      case ExitCode of
        0: DriverReady := True;
        3010: begin
          DriverReady := True;
          RestartForAudio := True;
        end;
      else begin
        if not RegQueryStringValue(HKLM64, 'SOFTWARE\CallInterpreter\DriverSetup', 'LastError', LastError) then
          LastError := '';
        Result := Format('虚拟声卡安装未完成（错误代码 %d）。', [ExitCode]);
        if LastError <> '' then Result := Result + #13#10 + LastError;
      end;
      end;
    except
      Result := '检查虚拟声卡时出错。' + #13#10 + GetExceptionMessage;
    end;
  finally
    ProgressPage.Hide;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  AppExe, Script, Params: String;
  ExitCode: Integer;
begin
  if (CurStep <> ssPostInstall) or not RestartForAudio or WizardSilent then Exit;
  AppExe := ExpandConstant('{#VersionDir}\{#InstalledExe}');
  { RunOnce supports a maximum command line of 260 characters including quotes. }
  if Length(AppExe) + 2 + Length(' --channels') > 260 then Exit;
  StringChangeEx(AppExe, '''', '''''', True);
  { A launch from Explorer preserves the initiating user's credentials across UAC.
    If setup was already elevated, use the desktop shortcut instead. }
  Script :=
    '$p = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent()); ' +
    'if ($p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { exit 2 }; ' +
    'try { $k = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey(''Software\Microsoft\Windows\CurrentVersion\RunOnce''); ' +
    'try { $k.SetValue(''ShengqiaoFirstLaunch'', [char]34 + ''' + AppExe + ''' + [char]34 + '' --channels'') } finally { $k.Dispose() } } ' +
    'catch { exit 1 }; exit 0';
  Params := '-NoLogo -NoProfile -NonInteractive -Command "' + Script + '"';
  FirstLaunchScheduled := ExecAsOriginalUser(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    Params, ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ExitCode) and (ExitCode = 0);
  Log(Format('Original-user first launch scheduling returned %d.', [ExitCode]));
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpFinished) and RestartForAudio then begin
    WizardForm.FinishedHeadingLabel.Caption := '安装完成，请重启电脑';
    WizardForm.FinishedLabel.Caption := '请保存工作，然后从 Windows 开始菜单重启电脑，以启用虚拟声卡。' + #13#10#13#10;
    if FirstLaunchScheduled then
      WizardForm.FinishedLabel.Caption := WizardForm.FinishedLabel.Caption + '重启并登录后，声桥会自动打开一次。'
    else
      WizardForm.FinishedLabel.Caption := WizardForm.FinishedLabel.Caption + '重启并登录后，双击桌面的“{#ShortcutName}”打开声桥。';
  end;
end;

function GetCustomSetupExitCode: Integer;
begin
  if RestartForAudio then Result := 3010 else Result := 0;
end;
