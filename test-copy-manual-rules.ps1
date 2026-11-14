param([string]$ScratchBase = [IO.Path]::GetTempPath())
$ErrorActionPreference = 'Stop'
$caseRoot = Join-Path ([IO.Path]::GetFullPath($ScratchBase)) ('manual-rule-test-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $caseRoot | Out-Null
$runner = Join-Path $caseRoot 'copy-manual-rules.ps1'
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'copy-manual-rules.ps1') -Destination $runner
$clipboardCapture = [Collections.Generic.List[object]]::new()
function Set-Clipboard { param($Value) $clipboardCapture.Add($Value) }
$passed = 0
$failed = @()
function Check-Chat([string]$Name, [string]$InputText, [string]$Expected, [bool]$MustRefuse = $false) {
    [IO.File]::WriteAllText((Join-Path $caseRoot 'chat-preferences.md'), $InputText, [Text.UTF8Encoding]::new($false))
    $clipboardCapture.Clear()
    $refused = $false
    try { & $runner -Target chat | Out-Null } catch { $refused = $true }
    $okay = if ($MustRefuse) { $refused -and $clipboardCapture.Count -eq 0 } else { -not $refused -and $clipboardCapture.Count -eq 1 -and $clipboardCapture[0] -ceq $Expected }
    if ($okay) { $script:passed++ } else { $script:failed += $Name }
}
try {
    $fence = '```'
    Check-Chat 'extracts only intended fenced text' "Intro`n$fence`nSynthetic preference`n$fence`nExplanation" 'Synthetic preference'
    Check-Chat 'preserves Unicode and internal newlines' "Intro`r`n${fence}text`r`nCaf$([char]0x00e9)`r`nLine two`r`n$fence`r`nFooter" "Caf$([char]0x00e9)`r`nLine two"
    Check-Chat 'refuses absent fence' 'Whole document is not paste-ready' '' $true
    Check-Chat 'refuses multiple boxes' "$fence`nOne`n$fence`n$fence`nTwo`n$fence" '' $true
    Check-Chat 'refuses empty box' "$fence`n  `n$fence" '' $true
    Check-Chat 'refuses unterminated box' "$fence`nUnfinished" '' $true
    [IO.File]::WriteAllText((Join-Path $caseRoot 'cursor-user-rules.txt'), "  Synthetic Cursor rule`n", [Text.UTF8Encoding]::new($false))
    $clipboardCapture.Clear()
    & $runner -Target cursor | Out-Null
    if ($clipboardCapture.Count -eq 1 -and $clipboardCapture[0] -ceq 'Synthetic Cursor rule') { $passed++ } else { $failed += 'preserves Cursor target behaviour' }
    [pscustomobject]@{Passed=$passed;Failed=$failed.Count;FailedCases=$failed;RealClipboardChanged=$false}|ConvertTo-Json
    if ($failed.Count) { throw 'Manual-rule helper regression checks failed.' }
} finally {
    $resolved = [IO.Path]::GetFullPath($caseRoot)
    $basePrefix = [IO.Path]::GetFullPath($ScratchBase).TrimEnd('\') + '\'
    if (-not $resolved.StartsWith($basePrefix,[StringComparison]::OrdinalIgnoreCase) -or
        (Get-Item -LiteralPath $resolved).Attributes.HasFlag([IO.FileAttributes]::ReparsePoint)) { throw 'Unexpected fixture cleanup target.' }
    Remove-Item -LiteralPath $resolved -Recurse -Force
}
