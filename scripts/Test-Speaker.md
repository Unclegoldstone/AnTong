# USB 喇叭播报测试

适用于 Windows，使用系统自带 SAPI 本地文字转语音，无需启动前后端或安装额外依赖。
USB 喇叭必须在 Windows 中显示为音频播放设备；仅以 USB 供电的喇叭仍需连接音频线。

在项目根目录执行：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\Test-Speaker.ps1
```

输入中文并回车即可朗读，可反复输入，输入 `q` 或 `exit` 退出。
该命令只为此次 PowerShell 进程绕过脚本执行限制，不修改系统执行策略。

一次性指定内容：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\Test-Speaker.ps1 -Text "请佩戴安全帽，注意施工安全。" -Volume 60
```

查看设备和语音（仅列出，不播放）：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\Test-Speaker.ps1 -ListDevices -ListVoices
```

指定 USB 输出，名称支持唯一的部分匹配，多个匹配时请使用列表中的完整名称：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\Test-Speaker.ps1 -DeviceName "USB" -Text "请正确穿戴安全帽和反光衣。" -Volume 60 -Rate 0 -Repeat 2
```

- `-DeviceName`：可选，默认使用 Windows 默认音频输出。设备列表未显示 USB 喇叭时，请先检查连接与驱动。
- `-VoiceName`：可选，指定已安装 SAPI 语音；默认优先选择中文语音。
- `-Volume`：0～100，默认 60；不会修改系统主音量，也无法绕过系统静音。
- `-Rate`：-10～10，默认 0，负数较慢，正数较快。
- `-Repeat`：1～10，默认 1，连续重复次数。

若没有声音，请检查 Windows“设置 → 系统 → 声音”的输出设备、音量混合器和喇叭自身音量。
若缺少中文语音，请安装 Windows 中文语音功能，并用 `-ListVoices` 确认 SAPI 可以读取；仅安装显示语言不一定包含语音。
每次播报同步执行，同一脚本内不会重叠播放。此脚本用于人工测试，尚未接入算法报警接口。
