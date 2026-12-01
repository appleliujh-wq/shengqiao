# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from hashlib import sha256


from PyInstaller.utils.hooks import collect_dynamic_libs

binaries = []
binaries += collect_dynamic_libs('_sounddevice_data', search_patterns=['libportaudio64bit.dll'])
binaries += collect_dynamic_libs('sherpa_onnx', search_patterns=['onnxruntime.dll'])

datas = [('../call-interpreter/CallInterpreter.ico', '.'), ('../call-interpreter/whatsapp-audio.html', '.')]
voice_assets = Path(SPECPATH).parent / 'call-interpreter' / 'voice_assets'
model = voice_assets / '3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx'
if sha256(model.read_bytes()).hexdigest() != 'e6af4d4c444f3dab01d991bb9b7d5af98eb979e329f6c8880a19d5553561ed25':
    raise ValueError('Speaker model does not match the upstream release SHA-256')
for name in [model.name, "LICENSE-3D-Speaker.txt", "LICENSE-ONNX-Runtime.txt",
             "LICENSE-sherpa-onnx.txt", "NOTICE.txt", "ONNX-Runtime-ThirdPartyNotices.txt"]:
    datas.append((str(voice_assets / name), "voice_assets"))

a = Analysis(
    ['../call-interpreter/interpreter.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=['google._upb._message'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
# The sounddevice hook collects ASIO builds and other architectures. This app uses
# the x64 WASAPI/WDM implementation distributed with the Windows sounddevice wheel.
def supported_audio_library(entry):
    name = Path(entry[0]).name.lower()
    return not name.startswith("libportaudio") or name == "libportaudio64bit.dll"

a.binaries = [entry for entry in a.binaries if supported_audio_library(entry)]
a.datas = [entry for entry in a.datas if supported_audio_library(entry)]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='CallInterpreter',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    icon='../call-interpreter/CallInterpreter.ico',
    version='../call-interpreter/version-info.txt',
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
