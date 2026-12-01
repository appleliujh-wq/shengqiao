[CmdletBinding()]
param(
    [string]$BuildRoot = (Join-Path $PSScriptRoot '../../.build'),
    [string]$Setup
)

$ErrorActionPreference = 'Stop'
$version = '1.9.3'
if (-not $Setup) { $Setup = Join-Path $BuildRoot "releases\CallInterpreter-Setup-$version-x64.exe" }
$workDir = Split-Path -Parent $PSScriptRoot
$name = '中西双向通话翻译'
$testId = 'CallInterpreter-QA-' + [guid]::NewGuid().ToString('N')
$testDir = Join-Path ([IO.Path]::GetTempPath()) $testId
$target = Join-Path $testDir 'Program Files'
$programGroup = Join-Path ([Environment]::GetFolderPath('Programs')) $name
$desktopLink = Join-Path ([Environment]::GetFolderPath('DesktopDirectory')) "$name.lnk"
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{32FAF041-83AA-4D16-A131-BFC83DBCCAC1}_is1'
$versionDir = Join-Path $target "versions\$version"
$app = Join-Path $versionDir 'Shengqiao.exe'
$helpFile = Join-Path $versionDir '使用说明.html'
$uninstaller = Join-Path $target 'unins000.exe'

if ((Test-Path -LiteralPath $key) -or (Test-Path -LiteralPath $desktopLink) -or
    (Test-Path -LiteralPath $testDir) -or (Test-Path -LiteralPath $programGroup)) {
    throw 'The test needs an unused install, shortcut and temporary location for this user.'
}
[void][IO.Directory]::CreateDirectory($testDir)
$setupExe = (Resolve-Path -LiteralPath $Setup).Path
$quiet = @('/SP-', '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART')
$options = $quiet + @('/CURRENTUSER', '/NODRIVER', "/DIR=`"$target`"")
$shell = New-Object -ComObject WScript.Shell

try {
    foreach ($phase in 'Install', 'Reinstall') {
        $log = Join-Path $testDir "$phase.log"
        $p = Start-Process -FilePath $setupExe -ArgumentList ($options + "/LOG=`"$log`"") -WindowStyle Hidden -Wait -PassThru
        if ($p.ExitCode -ne 0) { throw "$phase returned $($p.ExitCode). Log: $log" }
        $logText = Get-Content -LiteralPath $log -Raw
        if ($logText -notmatch 'verifying embedded package only' -or $logText -notmatch 'Audio prerequisite exit code 0') {
            throw "$phase did not verify the embedded vendor payload: $log"
        }
        $files = @(
            @($app, (Join-Path $BuildRoot 'dist\CallInterpreter.exe')),
            @($helpFile, (Join-Path $workDir 'call-interpreter\使用说明.html'))
        )
        foreach ($pair in $files) {
            if ((Get-FileHash -LiteralPath $pair[0]).Hash -ne (Get-FileHash -LiteralPath $pair[1]).Hash) {
                throw "Wrong installed content: $($pair[0])"
            }
        }
        foreach ($notice in 'LICENSE','THIRD_PARTY.md','licenses/runtime/Python/LICENSE.txt') {
            if (-not (Test-Path -LiteralPath (Join-Path $versionDir $notice) -PathType Leaf)) {
                throw "Missing installed notice: $notice"
            }
        }
        if ((Get-Item -LiteralPath $app).VersionInfo.ProductVersion -ne $version) {
            throw "The installed application version does not match $version."
        }
        $links = @(
            @($desktopLink, $app),
            @((Join-Path $programGroup "$name.lnk"), $app),
            @((Join-Path $programGroup '使用说明.lnk'), $helpFile)
        )
        foreach ($pair in $links) {
            if (-not (Test-Path -LiteralPath $pair[0])) { throw "Missing shortcut: $($pair[0])" }
            $shortcut = $shell.CreateShortcut($pair[0])
            if ($shortcut.TargetPath -ne $pair[1] -or $shortcut.WorkingDirectory -ne $versionDir) {
                throw "Wrong shortcut target or working directory: $($pair[0])"
            }
        }
        $uninstallEntry = Get-ItemProperty -LiteralPath $key
        if ($uninstallEntry.DisplayVersion -ne $version -or $uninstallEntry.UninstallString.Trim('"') -ne $uninstaller) {
            throw 'Installed-app entry does not point to the expected uninstaller.'
        }
        Write-Output "$phase passed: app and help hashes, shortcuts, uninstall registration, embedded audio package."
    }

    $null = Start-Process -FilePath $desktopLink -WindowStyle Hidden -PassThru
    $deadline = [DateTime]::UtcNow.AddSeconds(35)
    do {
        Start-Sleep -Milliseconds 250
        $window = Get-Process -Name Shengqiao -ErrorAction SilentlyContinue |
            Where-Object { $_.Path -eq $app -and $_.MainWindowTitle -eq "声桥 · 双向通话翻译" } |
            Select-Object -First 1
    } until ($window -or [DateTime]::UtcNow -ge $deadline)
    if (-not $window) { throw 'The desktop shortcut did not open the expected application window.' }
    if (-not $window.CloseMainWindow() -or -not $window.WaitForExit(10000)) {
        throw 'The application did not close normally.'
    }
    Write-Output 'Desktop shortcut launched the installed application and the expected window closed normally.'
} finally {
    Get-Process -Name Shengqiao -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -eq $app } | ForEach-Object {
            if (-not $_.WaitForExit(3000)) { $_.Kill(); $_.WaitForExit() }
        }
    if (Test-Path -LiteralPath $uninstaller) {
        $uninstallLog = Join-Path $testDir 'Uninstall.log'
        $p = Start-Process -FilePath $uninstaller -ArgumentList ($quiet + "/LOG=`"$uninstallLog`"") -WindowStyle Hidden -Wait -PassThru
        if ($p.ExitCode -ne 0) { throw "Uninstall failed: $uninstallLog" }
    }
}
foreach ($removed in $target, $desktopLink, $programGroup, $key) {
    if (Test-Path -LiteralPath $removed) { throw "Uninstall left $removed" }
}
Write-Output "Uninstall passed. Test logs: $testDir"
