#requires -Version 5.1
[CmdletBinding()]
param([switch]$VerifyPackageOnly)

$ErrorActionPreference = 'Stop'
# Setup can be launched from PowerShell 7 with a module path that omits
# Windows PowerShell 5.1's own Utility and CimCmdlets modules.
$env:PSModulePath = [IO.Path]::Combine($PSHOME, 'Modules')
$archiveName = 'VoicemeeterSetup_v2130.zip'
$archiveSha256 = 'EE8B1F6CD4728233C8AE52897128C9AF02367C091B88F55A1996D424E04D3965'
$installerSha256 = '87C6056CB1078FBBE2EEE19FB3FE545CDFC7F2DA2B967BDC77122733ABED9EC8'
$statePath = 'SOFTWARE\CallInterpreter\DriverSetup'
$machineView = [Microsoft.Win32.RegistryView]::Registry64

function Open-MachineRegistry([Microsoft.Win32.RegistryView]$View) {
    [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::LocalMachine, $View)
}

function Get-Installation {
    $uninstallPath = 'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\VB:Voicemeeter {17359A74-1236-5467}'
    $folders = @()
    $registered = $false
    foreach ($view in 'Registry32', 'Registry64') {
        $root = Open-MachineRegistry $view
        $entry = $root.OpenSubKey($uninstallPath)
        try {
            if ($null -eq $entry) { continue }
            $registered = $true
            $command = [string]$entry.GetValue('UninstallString')
            if ($command -match '^\s*"?([^"]+?\.exe)(?:"|\s|$)') {
                $folders += Split-Path -LiteralPath $Matches[1]
            }
        } finally {
            if ($entry) { $entry.Dispose() }
            $root.Dispose()
        }
    }
    $folders += Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'VB\Voicemeeter'
    $folders += Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'VB\Voicemeeter'
    foreach ($folder in ($folders | Select-Object -Unique)) {
        $banana = Test-Path -LiteralPath (Join-Path $folder 'voicemeeterpro.exe') -PathType Leaf
        $remote = Test-Path -LiteralPath (Join-Path $folder 'VoicemeeterRemote64.dll') -PathType Leaf
        if ($banana -and $remote) {
            return [pscustomobject]@{ Compatible = $true; Registered = $registered }
        }
    }
    return [pscustomobject]@{ Compatible = $false; Registered = $registered }
}

function Get-ActivePinNames([string]$Flow) {
    $root = Open-MachineRegistry $machineView
    $endpoints = $root.OpenSubKey("SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\$Flow")
    try {
        if (-not $endpoints) { return }
        foreach ($id in $endpoints.GetSubKeyNames()) {
            $device = $endpoints.OpenSubKey($id)
            $properties = $null
            try {
                if (-not $device -or -not ([int]$device.GetValue('DeviceState') -band 1)) { continue }
                $properties = $device.OpenSubKey('Properties')
                if ($properties) {
                    # PKEY_Device_DeviceDesc is normally the original pin name, even after renaming.
                    foreach ($pidNumber in 2, 14) {
                        $name = [string]$properties.GetValue("{a45c254e-df1c-4efd-8020-67d146a850e0},$pidNumber")
                        if ($name) { $name }
                    }
                }
            } finally {
                if ($properties) { $properties.Dispose() }
                if ($device) { $device.Dispose() }
            }
        }
    } finally {
        if ($endpoints) { $endpoints.Dispose() }
        $root.Dispose()
    }
}

function Test-CallEndpoints {
    $renderNames = @(Get-ActivePinNames 'Render')
    $captureNames = @(Get-ActivePinNames 'Capture')
    return [bool](($renderNames -match '\bVoicemeeter Input\b') -and
        ($renderNames -match '\bVoicemeeter AUX Input\b') -and
        ($captureNames -match '\bVoicemeeter (Out B1|Output)\b') -and
        ($captureNames -match '\bVoicemeeter (Out B2|AUX Output)\b'))
}

function Copy-VerifiedInstaller([string]$Target) {
    # Both pins refer to the untouched 2.1.3.0 release downloaded from the publisher.
    Add-Type -AssemblyName System.IO.Compression
    $stream = [IO.File]::OpenRead((Join-Path $PSScriptRoot $archiveName))
    $digest = [Security.Cryptography.SHA256]::Create()
    $zip = $null
    try {
        $hash = [BitConverter]::ToString($digest.ComputeHash($stream)).Replace('-', '')
        if ($hash -ne $archiveSha256) { throw 'Voicemeeter 驱动包校验失败。请重新获取完整的翻译软件安装包。' }
        $stream.Position = 0
        $zip = [IO.Compression.ZipArchive]::new($stream, [IO.Compression.ZipArchiveMode]::Read, $true)
        $member = $zip.GetEntry('voicemeeterprosetup.exe')
        if ($null -eq $member) { throw '驱动包中缺少官方安装程序。' }
        $inputStream = $member.Open()
        try {
            $output = [IO.File]::Open($Target, [IO.FileMode]::CreateNew)
            try { $inputStream.CopyTo($output) } finally { $output.Dispose() }
        } finally { $inputStream.Dispose() }
        if ((Get-FileHash -LiteralPath $Target -Algorithm SHA256).Hash -ne $installerSha256) {
            throw 'Voicemeeter 官方安装程序校验失败。请重新获取安装包。'
        }
    } finally {
        if ($zip) { $zip.Dispose() }
        $digest.Dispose()
        $stream.Dispose()
    }
}

function Install-OfficialPackage([switch]$CheckOnly) {
    # A protected staging folder also prevents other local users from changing the
    # working directory contents between verification and elevated execution.
    if ($CheckOnly) { $base = [IO.Path]::GetTempPath() }
    else { $base = [Environment]::GetFolderPath('ProgramFiles') }
    $staging = Join-Path $base ('CallInterpreter-Driver-' + [Guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($staging)
    $exe = Join-Path $staging 'voicemeeterprosetup.exe'
    $process = $null
    try {
        Copy-VerifiedInstaller $exe
        if ($CheckOnly) { return }
        $process = Start-Process -FilePath $exe -ArgumentList '-i','-h' -WorkingDirectory $staging -WindowStyle Hidden -PassThru
        if (-not $process.WaitForExit(600000)) {
            throw 'VB-Audio 安装程序仍在运行。请等待它完成，之后再打开本安装包。'
        }
        return $process.ExitCode
    } finally {
        if ($null -eq $process -or $process.HasExited) {
            if ([IO.File]::Exists($exe)) { [IO.File]::Delete($exe) }
            # The vendor may create temporary files of its own. Never recursively delete them.
            if (-not [IO.Directory]::GetFileSystemEntries($staging).Length) { [IO.Directory]::Delete($staging) }
        }
        if ($process) { $process.Dispose() }
    }
}

function Invoke-DriverSetup($State) {
    $installed = Get-Installation
    $boot = (Get-CimInstance Win32_OperatingSystem -Property LastBootUpTime).LastBootUpTime.ToUniversalTime().ToString('yyyyMMddHHmmss')
    $pendingBoot = [string]$State.GetValue('PendingBoot')
    if ($installed.Compatible) {
        if ($pendingBoot -eq $boot) { return 3010 }
        if (Test-CallEndpoints) {
            $State.DeleteValue('PendingBoot', $false)
            return 0
        }
        if (-not $pendingBoot) {
            $State.SetValue('PendingBoot', $boot)
            return 3010
        }
        throw '已安装 Voicemeeter，但通话需要的四个虚拟音频设备未全部启用。请在 Windows 声音设置中启用 Voicemeeter Input、AUX Input、Out B1 和 Out B2，然后重新打开安装包。'
    }
    if ($installed.Registered) {
        throw '检测到已有的 Voicemeeter 安装，缺少 Banana 或 64 位 Remote API。请先备份现有混音设置，用 Windows“已安装的应用”卸载旧版，重启后再打开本安装包。'
    }
    $vendorCode = Install-OfficialPackage
    $vendorError = "VB-Audio 安装程序返回错误码 $vendorCode。请重新启动 Windows 后再运行本安装包。"
    if ($vendorCode -notin 0, 1, 3010) { throw $vendorError }
    $result = Get-Installation
    # The 2.1.3.0 silent installer also returns 1 on some successful installs.
    # Accept that ambiguous result only after Windows exposes every required pin.
    if ($vendorCode -eq 1 -and -not ($result.Registered -and $result.Compatible -and (Test-CallEndpoints))) {
        throw $vendorError
    }
    if (-not ($result.Compatible -and $result.Registered)) {
        throw 'VB-Audio 安装程序已退出，但 Windows 未登记完整的 Voicemeeter Banana。请重新启动 Windows 后再运行本安装包。'
    }
    $State.SetValue('PendingBoot', $boot)
    return 3010
}

$state = $null
$machine = $null
$setupMutex = $null
$ownsMutex = $false
$resultCode = 1
try {
    if ($VerifyPackageOnly) {
        Install-OfficialPackage -CheckOnly
        Write-Output 'Voicemeeter Banana 2.1.3.0 ZIP and setup EXE verified (SHA-256).'
        $resultCode = 0
    } else {
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
        $principal = [Security.Principal.WindowsPrincipal]::new($identity)
        if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
            throw '虚拟音频驱动需要管理员权限。请以管理员身份重新运行翻译软件安装包。'
        }
        $setupMutex = [Threading.Mutex]::new($false, 'Global\CallInterpreter-Voicemeeter-DriverSetup')
        try { $ownsMutex = $setupMutex.WaitOne(1000) }
        catch [Threading.AbandonedMutexException] { $ownsMutex = $true }
        if (-not $ownsMutex) { throw '另一个翻译软件安装程序正在设置虚拟音频驱动，请稍后再试。' }
        $machine = Open-MachineRegistry $machineView
        $state = $machine.CreateSubKey($statePath)
        $state.DeleteValue('LastError', $false)
        $resultCode = Invoke-DriverSetup $state
    }
} catch {
    $details = $_.Exception.Message
    if ($state) { $state.SetValue('LastError', $details) }
    [Console]::Error.WriteLine($details)
    $resultCode = 1
} finally {
    if ($state) { $state.Dispose() }
    if ($machine) { $machine.Dispose() }
    if ($ownsMutex) { $setupMutex.ReleaseMutex() }
    if ($setupMutex) { $setupMutex.Dispose() }
}
exit $resultCode
