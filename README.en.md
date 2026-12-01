# Shengqiao · Two-way voice translation for Windows calls

[简体中文](README.md) · [Windows installer](https://github.com/appleliujh-wq/shengqiao/releases/latest) · [User guide in Chinese](work/call-interpreter/使用说明.md)

Speak Mandarin through an ordinary headset and let your caller hear a spoken translation. Their reply plays back in Mandarin in your headphones. Shengqiao routes both directions on your Windows PC while the other person answers their usual call.

The desktop interface is in Chinese. Supported partner languages are Spanish, English, Vietnamese, Russian and French. The app works with WhatsApp on the computer, Alibaba.com Messenger and SIP calls via MicroSIP.

![Shengqiao's desktop call screen with separate outgoing and incoming translation panels](docs/call-screen.png)

## Try a call

1. Download the x64 Windows installer from Releases. Connect a headset with a microphone, allow driver installation, and restart if prompted. Supported systems are Windows 10 and 11 on x64.
2. Choose the partner language at the top right of **实时通话** (call screen). Under **连接设置 → 服务与音色** (connection settings), enter your translation provider's API key and select **测试连接** to test both translation sessions.
3. Under **通话方式** (calling method), select your service and click **测试本机线路** to check the local audio routes. Sign in to your calling app on the PC. Calling a phone number also requires a SIP account with a provider.
4. Click **开始翻译** (start translation) and make the call on the PC. Try it with a colleague first and have each person confirm what they hear.

Translation streams both sides' speech to your selected provider and uses your own service allowance. Optional speaker verification runs locally. Keys can be stored in Windows Credential Manager for the current user. Calls answered on an iPhone use the phone's audio path.

## Run from source

With Git and Python 3.12 installed on Windows x64, run the following in PowerShell. Install Voicemeeter Banana for call routing.

```powershell
git clone https://github.com/appleliujh-wq/shengqiao.git
cd shengqiao
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r work/call-interpreter/requirements.txt
.\.venv\Scripts\python.exe tools/fetch_assets.py
.\.venv\Scripts\python.exe work/call-interpreter/interpreter.py
```

Add `--protocol-only` to the asset command to skip the optional speaker model. The script verifies downloaded assets against pinned hashes. See the [Windows packaging guide](work/installer/BUILD.md) to build the installer.

For [bug reports](https://github.com/appleliujh-wq/shengqiao/issues), include your Windows version, the calling app, the affected audio direction and the local route test result. Remove credentials, phone numbers and private messages before sharing logs or screenshots.

The original application code is available under the [MIT License](LICENSE). See [third-party notices](THIRD_PARTY.md) for the components and services used by Shengqiao.
