# 构建 Windows 安装包

使用 Windows x64 和标准 CPython 3.13 x64，安装 Python 时包括 Tcl/Tk。1.9.3 发行包使用 CPython 3.13.17。在仓库根目录打开 PowerShell，依次运行以下命令。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r work/installer/requirements-build.txt
.\work\installer\Build.ps1 -Python (Resolve-Path .\.venv\Scripts\python.exe).Path
```

构建脚本下载并校验火山引擎样例中的协议绑定、声纹模型、Inno Setup 编译器和 VB-Audio 原厂 Banana 安装包。随后编译桌面程序、收集第三方许可，并离线检查 TLS 初始化、声纹推理和 M4A 导入。资源包下载后，同一工作区会复用校验通过的文件。产物位于 `.build/releases/CallInterpreter-Setup-1.9.3-x64.exe`。可以通过 `-BuildRoot` 指定其他临时文件和产物目录。

要验证安装流程，在尚未安装声桥的测试用户下运行以下命令。如果构建时指定了 `-BuildRoot`，测试时传入同一个目录。

```powershell
.\work\installer\Smoke.ps1
```

这项测试在临时目录里安装、再次安装、打开窗口并卸载，检查桌面快捷方式、运行时许可及安装文件。安装参数 `/NODRIVER` 会核对内置驱动包的校验值；测试新设备的驱动部署、重启和真实音频线路时，请用正常安装流程。
