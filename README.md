# 声桥 Shengqiao

[English](README.en.md) · [下载 Windows 安装包](https://github.com/appleliujh-wq/shengqiao/releases/latest) · [使用手册](work/call-interpreter/使用说明.md)

戴上普通耳麦，在电脑上照常打电话。你说中文，客户听到外语；客户用外语回答，你在耳机里听到中文。双方的译文也会显示在屏幕上。客户只需接听原来的电话。

![声桥实时通话界面。左栏显示客户听到的译文，右栏显示你听到的中文。](docs/call-screen.png)

## 开始第一通电话

你需要一台 Windows 10 或 11 的 x64 电脑、一副带麦克风的耳机，以及已开通实时语音翻译的服务密钥。可选的客户语言有西班牙语、英语、越南语、俄语和法语。

1. 在发布页的 **Assets** 下载 `CallInterpreter-Setup-1.9.3-x64.exe`，双击并允许安装音频驱动。如果提示重启，先保存工作，再重启电脑。
2. 在 **实时通话** 右上角选客户语言。打开 **连接设置 → 服务与音色**，填写翻译 API Key，点 **测试连接**。翻译需要联网，用量按你选择的服务商计费。
3. 打开 **通话方式**，选择 WhatsApp、阿里巴巴国际站或普通电话，点 **测试本机线路**。WhatsApp 或国际站需要在电脑端登录；普通电话需要自己的 SIP 网络电话账户。
4. 回到 **实时通话**，点 **开始翻译**，然后在所选平台拨号。第一次先找同事试通，双方各说一句，确认都能听见译音。

WhatsApp 请在电脑上发起或接听。用 iPhone 的 WhatsApp 接听时，通话声音不会经过 Windows 上的声桥。

## 工具里还有什么

- **嘈杂办公室**：在安静处录一段自己的声音，导入 **我的声音** 并开启声纹筛选。识别在本机完成。两个人同时说话时仍可能混入其他声音。
- **音色与用量**：可用自己的火山音色 ID。通话页显示服务商返回的用量；资源包余量和账户余额需要另配有查询权限的凭据。
- **密钥与音频**：可选择仅在本次运行使用 API Key，或保存到当前 Windows 用户的凭据管理器。启用翻译后，双方的通话音频会发送给所选云服务商。测试本机线路可以在填写密钥之前进行。

## 从源码运行

在 Windows x64 安装 Python 3.12 和 Git，打开 PowerShell。双向通话的音频线路需要 Voicemeeter Banana；Windows 安装包会按需安装它。

```powershell
git clone https://github.com/appleliujh-wq/shengqiao.git
cd shengqiao
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r work/call-interpreter/requirements.txt
.\.venv\Scripts\python.exe tools/fetch_assets.py
.\.venv\Scripts\python.exe work/call-interpreter/interpreter.py
```

只想测试基础通话时，可以给 `fetch_assets.py` 加上 `--protocol-only`，跳过可选声纹模型。下载的第三方文件由脚本校验哈希。

构建 Windows 安装包可参阅[打包说明](work/installer/BUILD.md)。

## 反馈与许可

遇到问题，欢迎在 [Issues](https://github.com/appleliujh-wq/shengqiao/issues) 留下 Windows 版本、通话平台、出问题的方向（自己听不到或客户听不到），以及线路测试结果。请移除截图中的密钥、电话号码与聊天内容。改进或翻译文档也欢迎提交 Pull Request。

声桥原创代码采用 [MIT 许可](LICENSE)。随附组件、模型、驱动及云服务各有自己的使用条件，详见 [第三方说明](THIRD_PARTY.md)。
