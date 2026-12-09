# 本地 SAPI 桥接：请求经标准输入 JSON 传入，文本不拼接到命令中。
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$speaker = $null
try {
    $request = [Console]::In.ReadToEnd() | ConvertFrom-Json
    $speaker = New-Object -ComObject SAPI.SpVoice
    $outputs = $speaker.GetAudioOutputs()
    $voices = $speaker.GetVoices()
    if ($request.action -eq 'list') {
        $items = @()
        for ($i = 0; $i -lt $outputs.Count; $i++) {
            $token = $outputs.Item($i)
            $items += @{ id = $token.Id; name = $token.GetDescription() }
        }
        $voiceItems = @()
        for ($i = 0; $i -lt $voices.Count; $i++) {
            $token = $voices.Item($i)
            $voiceItems += @{ id = $token.Id; name = $token.GetDescription(); language = $token.GetAttribute('Language') }
        }
        @{ devices = $items; voices = $voiceItems } | ConvertTo-Json -Depth 5 -Compress
    } elseif ($request.action -eq 'speak') {
        $selected = $null
        for ($i = 0; $i -lt $outputs.Count; $i++) {
            $token = $outputs.Item($i)
            if ($token.Id -ceq $request.device_id) { $selected = $token; break }
        }
        # 设备拔出时明确失败，绝不回落到其他区域的默认喇叭。
        if ($null -eq $selected) { throw '所选扬声器已离线或设备标识已改变，请刷新设备后重新选择。' }
        $speaker.AudioOutput = $selected
        $chinese = $null
        for ($i = 0; $i -lt $voices.Count; $i++) {
            $token = $voices.Item($i)
            if ($token.GetAttribute('Language') -match '(?i)(^|;)(804|404|c04|1004|1404)(;|$)') { $chinese = $token; break }
        }
        if ($null -eq $chinese) { throw '服务器未安装可供 SAPI 使用的中文语音。' }
        $speaker.Voice = $chinese
        $speaker.Volume = [int]$request.volume
        $speaker.Rate = 0
        [void]$speaker.Speak([string]$request.text, 16)
        @{ ok = $true } | ConvertTo-Json -Compress
    } else { throw '未知的音频操作。' }
} catch {
    @{ error = $_.Exception.Message } | ConvertTo-Json -Compress
    exit 1
} finally {
    if ($null -ne $speaker) { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($speaker) }
}
