# 声桥 iPhone 视频通话测试版

在 iPhone 上用单独的 WhatsApp 测试号拨视频。对方在普通 WhatsApp 接听。测试范围为后置摄像头、普通话与西班牙语双向翻译、耳机播放和双方译文。首次验证请与知情的同事通话。

1. 下载构建产物里的 `Shengqiao-iPhone-test.ipa`，在 Windows 安装 AltServer，在 iPhone 的 AltStore Classic → My Apps → ＋ 选择 IPA。免费 Apple 账号签名通常需每七天刷新。需要 iOS 18.2 或更新版本。
2. 打开声桥并关联自己的 WhatsApp 测试号。用国家区号和手机号申请配对码，在该号的官方 WhatsApp 按关联通知输入。以后可以在 WhatsApp「已关联设备」解除授权。
3. 戴耳机，在声桥输入自己的火山实时同传 API Key 和对方的 WhatsApp 号码，点「发起视频测试」，允许摄像头和麦克风权限。保持声桥在前台。
4. 拍一件物品，让对方描述看到的画面。你说「这台设备每天运行八小时」，请对方复述听到的西语。对方说「La máquina pesa dos toneladas」，你应在耳机听到「机器重两吨」。分别核对声音、字幕及画面后挂断。

通话使用非官方 [meowcaller](https://github.com/purpshell/meowcaller) 和其设备关联依赖，兼容性及账号状态取决于 WhatsApp。请使用测试号。账号会话保存在 App 私有目录并排除系统备份。翻译 Key 仅用于本次运行；两路音频各自发送给火山引擎。没有通话录音功能。卸载前可先解除设备关联。

GitHub Actions 使用 macOS 为 iPhone ARM64 生成未签名测试包。下载构建产物后由安装工具签名。构建和离线测试均不需要 WhatsApp 账号或翻译密钥。

