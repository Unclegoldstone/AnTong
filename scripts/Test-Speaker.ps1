<#
.SYNOPSIS
使用 Windows 本地语音测试喇叭，不启动或修改分析服务。
.EXAMPLE
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\Test-Speaker.ps1
.EXAMPLE
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\Test-Speaker.ps1 -Text "请佩戴安全帽" -DeviceName "USB" -Volume 60
#>
[CmdletBinding()]
param(
    [string]$Text,
    [string]$DeviceName,
    [string]$VoiceName,
    [ValidateRange(0, 100)][int]$Volume = 60,
    [ValidateRange(-10, 10)][int]$Rate = 0,
    [ValidateRange(1, 10)][int]$Repeat = 1,
    [switch]$ListDevices,
    [switch]$ListVoices
)

$ErrorActionPreference = 'Stop'
$speaker = $null

function Get-SpeechTokens($Collection) {
    for ($i = 0; $i -lt $Collection.Count; $i++) {
        $token = $Collection.Item($i)
        [pscustomobject]@{ Name = $token.GetDescription(); Token = $token }
    }
}

function Select-SpeechToken($Items, [string]$Name, [string]$Kind) {
    $matches = @($Items | Where-Object { $_.Name -eq $Name })
    if ($matches.Count -eq 0) {
        $matches = @($Items | Where-Object { $_.Name.IndexOf($Name, [StringComparison]::OrdinalIgnoreCase) -ge 0 })
    }
    if ($matches.Count -ne 1) {
        throw "$Kind '$Name' 未匹配到唯一结果。可选项：$($Items.Name -join '；')"
    }
    return $matches[0].Token
}

function Invoke-SpeakerText([string]$Content) {
    # 明确按普通文本朗读，避免用户输入被解释成语音 XML 标记。
    for ($i = 0; $i -lt $Repeat; $i++) {
        [void]$speaker.Speak($Content, 16)
    }
}

try {
    $speaker = New-Object -ComObject SAPI.SpVoice
    $devices = @(Get-SpeechTokens ($speaker.GetAudioOutputs()))
    $voices = @(Get-SpeechTokens ($speaker.GetVoices()))

    if ($ListDevices) {
        Write-Host '可用音频输出设备：'
        if ($devices.Count -eq 0) { Write-Host '  未枚举到设备，请检查 Windows 声音设置。' }
        foreach ($item in $devices) { Write-Host "  $($item.Name)" }
    }
    if ($ListVoices) {
        Write-Host '已安装的本地语音：'
        foreach ($item in $voices) { Write-Host "  $($item.Name)" }
    }
    if ($ListDevices -or $ListVoices) { return }
    if ($voices.Count -eq 0) { throw '没有可用的本地语音。请在 Windows 语言设置中安装中文语音功能。' }

    if (-not [string]::IsNullOrWhiteSpace($DeviceName)) {
        $speaker.AudioOutput = Select-SpeechToken $devices $DeviceName '输出设备'
    }
    # 不指定设备时使用 Windows 默认输出；音量还受到系统音量及喇叭旋钮影响。
    if (-not [string]::IsNullOrWhiteSpace($VoiceName)) {
        $speaker.Voice = Select-SpeechToken $voices $VoiceName '语音'
    } else {
        $chinese = @($voices | Where-Object {
            $_.Token.GetAttribute('Language') -match '(?i)(^|;)(804|404|c04|1004|1404)(;|$)'
        })
        if ($chinese.Count -gt 0) { $speaker.Voice = $chinese[0].Token }
        else { Write-Warning '未发现 SAPI 中文语音，中文可能无法正确朗读。请先安装中文语音包。' }
    }
    $speaker.Volume = $Volume
    $speaker.Rate = $Rate
    $output = if ([string]::IsNullOrWhiteSpace($DeviceName)) { 'Windows 默认音频输出' } else { $speaker.AudioOutput.GetDescription() }
    Write-Host "输出：$output"
    Write-Host "语音：$($speaker.Voice.GetDescription())；音量：$Volume；语速：$Rate；重复：$Repeat"

    if ($PSBoundParameters.ContainsKey('Text')) {
        if ([string]::IsNullOrWhiteSpace($Text)) { throw '播报内容不能为空。' }
        Invoke-SpeakerText $Text
        Write-Host '播报完成。'
    } else {
        Write-Host '输入内容并回车播报；输入 q 或 exit 退出。Ctrl+C 可中断脚本。'
        while ($true) {
            $content = Read-Host '播报内容'
            if ($null -eq $content -or $content.Trim() -in @('q', 'exit')) { break }
            if ([string]::IsNullOrWhiteSpace($content)) { continue }
            Invoke-SpeakerText $content
        }
    }
} catch {
    Write-Error "喇叭测试失败：$($_.Exception.Message)" -ErrorAction Continue
    exit 1
} finally {
    if ($null -ne $speaker -and [Runtime.InteropServices.Marshal]::IsComObject($speaker)) {
        [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($speaker)
    }
}
