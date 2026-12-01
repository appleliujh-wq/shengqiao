#requires -Version 5.1
[CmdletBinding()]
param(
    [string]$Python = 'python',
    [string]$BuildRoot = (Join-Path $PSScriptRoot '../../.build')
)

$ErrorActionPreference = 'Stop'
$BuildRoot = [IO.Path]::GetFullPath($BuildRoot)
$cache = Join-Path $BuildRoot 'cache'
$outputDir = Join-Path $BuildRoot 'releases'
$workDir = Split-Path -Parent $PSScriptRoot
$repoDir = Split-Path -Parent $workDir
$runtimeLicenses = Join-Path $BuildRoot 'runtime-licenses'
$desktopBuild = Join-Path $BuildRoot 'pyinstaller'
$desktopDir = Join-Path $BuildRoot 'dist'
$null = New-Item -ItemType Directory -Force -Path $cache,$runtimeLicenses,$outputDir
$compilerDir = Join-Path $cache 'inno'
$compiler = Join-Path $compilerDir 'ISCC.exe'


function Get-PinnedFile([string]$Uri, [string]$Path, [string]$Hash) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        $download = "$Path.$([guid]::NewGuid().ToString('N')).download"
        try {
            & curl.exe --fail --location --silent --show-error --retry 2 --max-time 300 --output $download $Uri
            if ($LASTEXITCODE -ne 0) { throw "Download failed: $Uri" }
            if ((Get-FileHash -LiteralPath $download).Hash -ne $Hash) { throw "Invalid SHA-256: $Uri" }
            [IO.File]::Move($download, $Path)
        } finally {
            if (Test-Path -LiteralPath $download) { [IO.File]::Delete($download) }
        }
    }
    if ((Get-FileHash -LiteralPath $Path).Hash -ne $Hash) { throw "Invalid SHA-256: $Path" }
}

if (-not (Test-Path -LiteralPath $compiler)) {
    $bootstrap = Join-Path $cache 'innosetup-6.7.4.exe'
    Get-PinnedFile 'https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe' $bootstrap 'A549929319F9120716677C685535CA4671E4B937B5FDC87E2585F32D8EB30E8C'
    $signature = Get-AuthenticodeSignature -LiteralPath $bootstrap
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch '^CN=Pyrsys B\.V\.,') {
        throw 'The Inno Setup compiler bootstrap did not have the expected publisher signature.'
    }
    $options = @('/PORTABLE=1', '/CURRENTUSER', '/VERYSILENT', '/SUPPRESSMSGBOXES',
                 '/NORESTART', '/SP-', '/NOICONS', '/TASKS=""', "/DIR=`"$compilerDir`"")
    $process = Start-Process $bootstrap -ArgumentList $options -WindowStyle Hidden -Wait -PassThru
    if ($process.ExitCode -ne 0) { throw "Compiler setup failed with code $($process.ExitCode)." }
}
if ((Get-FileHash -LiteralPath $compiler).Hash -ne 'F02FA0E5F237B47D7ED1EDAE9B991866EC94FE02AF61EB6A73E94F92FE8E0604') {
    throw "Unexpected compiler: $compiler"
}
$archive = Join-Path $cache 'VoicemeeterSetup_v2130.zip'
Get-PinnedFile 'https://download.vb-audio.com/Download_CABLE/VoicemeeterSetup_v2130.zip' $archive 'EE8B1F6CD4728233C8AE52897128C9AF02367C091B88F55A1996D424E04D3965'
& $Python -c "import struct,sys,tkinter; assert sys.platform=='win32' and struct.calcsize('P')==8 and sys.version_info[:2]==(3,13), 'Install CPython 3.13 x64 for Windows with Tcl/Tk.'"
if ($LASTEXITCODE -ne 0) { throw 'The public release build needs CPython 3.13 x64 with Tk.' }
& $Python (Join-Path $repoDir 'tools/fetch_assets.py')
if ($LASTEXITCODE -ne 0) { throw 'Could not verify the upstream assets.' }
& $Python (Join-Path $PSScriptRoot 'collect_notices.py') $runtimeLicenses
if ($LASTEXITCODE -ne 0) { throw 'Could not collect third-party license files.' }
& $Python -m PyInstaller --noconfirm --clean --distpath $desktopDir --workpath $desktopBuild (Join-Path $PSScriptRoot 'CallInterpreter.spec')
if ($LASTEXITCODE -ne 0) { throw 'Could not build the Windows executable.' }
$app = Get-Item -LiteralPath (Join-Path $desktopDir 'CallInterpreter.exe')
if ($app.VersionInfo.ProductVersion -ne '1.9.3') {
    throw 'Version information does not match the expected 1.9.3 public release.'
}
$tlsCheck = Start-Process -FilePath $app.FullName -ArgumentList '--check-tls' -WindowStyle Hidden -Wait -PassThru
if ($tlsCheck.ExitCode -ne 0) { throw 'Packaged desktop executable could not initialize TLS.' }
$voiceCheck = Start-Process -FilePath $app.FullName -ArgumentList '--check-voice' -WindowStyle Hidden -Wait -PassThru
if ($voiceCheck.ExitCode -ne 0) { throw 'Packaged desktop executable failed the offline speaker encoder check.' }
$voiceFixture = Join-Path $workDir 'voice-qa\fixtures\import-check.m4a'
$voiceImportCheck = Start-Process -FilePath $app.FullName -ArgumentList @('--check-voice-import', ('"' + $voiceFixture + '"')) -WindowStyle Hidden -Wait -PassThru
if ($voiceImportCheck.ExitCode -ne 0) { throw 'Packaged desktop executable could not import the sample M4A recording.' }
if (-not (Test-Path -LiteralPath (Join-Path $repoDir 'LICENSE'))) { throw 'Project LICENSE is missing.' }
$defines = @("/DReleaseOutput=$outputDir", "/DFrozenApp=$($app.FullName)",
             "/DDriverPackage=$archive", "/DRuntimeLicenses=$runtimeLicenses")
& $compiler /Q @defines (Join-Path $PSScriptRoot 'CallInterpreter.iss')
if ($LASTEXITCODE -ne 0) { throw "ISCC returned $LASTEXITCODE." }
Get-Item -LiteralPath (Join-Path $outputDir 'CallInterpreter-Setup-1.9.3-x64.exe')
