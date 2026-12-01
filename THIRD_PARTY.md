# 第三方组件

声桥自己的源代码由仓库根目录的 `LICENSE` 授权。依赖库、厂商示例、驱动和在线服务各自适用上游的许可与服务条款。Windows 版附带的组件许可文本可在 [licenses](licenses/) 和 [voice_assets](work/call-interpreter/voice_assets/) 查阅。

## 火山引擎豆包同声传译

服务由火山引擎提供。使用者须开通对应服务、使用获得授权的 API Key，并按账户的计费方式付费。公开源码中的连接和音频处理由本项目实现。为与服务通话，源码准备脚本从火山引擎的 Python 示例包中提取程序需要的四个 Protobuf 模块和对应的包文件。Windows 安装包中集成的厂商协议绑定适用火山引擎的条款。具体参阅服务专用条款第 3.3 节。[同声传译接入文档](https://docs.volcengine.com/docs/doubao-voice/simultaneous-interpretation?lang=zh) · [服务条款](https://docs.volcengine.com/docs/doubao-voice/generative-model-service-specific-terms?lang=zh)

## 本地声纹

CAM++ 声纹模型由 3D-Speaker 项目提供，使用 sherpa-onnx 发布的 ONNX 转换版本。模型和 sherpa-onnx 采用 Apache-2.0，ONNX Runtime 采用 MIT。权重和示例绑定的下载由 `tools/fetch_assets.py` 校验 SHA-256。权重在自己的电脑上运行。[模型卡](https://www.modelscope.cn/models/iic/speech_campplus_sv_zh-cn_16k-common) · [3D-Speaker](https://github.com/modelscope/3D-Speaker) · [ONNX 模型发布页](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models) · [许可与原始声明](work/call-interpreter/voice_assets/)

## 通话音频与软电话

Voicemeeter Banana 及其 Windows 驱动由 VB-Audio 提供。Windows 安装包使用原厂发布包。Voicemeeter 是捐助软件，使用者可在官网捐助或购买许可。在企业内分发时请按官方规则核对实际部署数量和所需的授权。[Voicemeeter 官网](https://www.voicemeeter.com/) · [VB-Audio 分发和许可规则](https://vb-audio.com/Services/licensing.htm)

选择网络电话时，声桥会按需从 MicroSIP 官网下载便携版，并用单独的进程启动它。MicroSIP 的软件许可为 GPL v2。使用者的 SIP 账号、号码与通话费用由其运营商管理。[MicroSIP 官网及源代码](https://www.microsip.org/) · [官方软件下载](https://www.microsip.org/downloads)

## Windows 运行时和构建工具

运行时使用 CPython、Tcl/Tk、NumPy、python-sounddevice、PortAudio、CFFI、Protocol Buffers、websockets、sherpa-onnx 和 ONNX Runtime。安装程序使用 PyInstaller 和 Inno Setup 构建。Inno Setup 简体中文翻译由 Zhenghan Yang（Kira）等贡献者维护，使用 MIT 许可。Windows 的 Microsoft 运行库适用微软的再分发条款。[CPython](https://www.python.org/) · [PortAudio](https://www.portaudio.com/) · [PyInstaller 许可及分发例外](https://pyinstaller.org/en/stable/license.html) · [Inno Setup](https://jrsoftware.org/isinfo.php) · [Inno Setup 中文翻译](https://github.com/kira-96/Inno-Setup-Chinese-Simplified-Translation) · [Microsoft 运行库](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files)

WhatsApp 和阿里巴巴国际站是用户自行登录的外部通话平台。相关产品名称和商标归各自权利人所有。
