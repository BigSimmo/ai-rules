<#
.SYNOPSIS
  Josh's one-click PC checklist window. Any agent writes a small JSON checklist; this shows it as
  numbered rows with Copy / Open / Copy + open / Run buttons and a Done tickbox.

.DESCRIPTION
  With -Path, opens that checklist. Without it, looks in Josh's checklist folders (this PC's
  %USERPROFILE%\pc-checklists, or PC_CHECKLIST_DIR, plus G:\My Drive\AI-Agent-Storage\pc-checklists
  when Google Drive is there) and opens the newest, or lets him pick.

  Safety, whoever wrote the file:
  - The file is checked first (PcChecklist.psm1); a bad file is refused with the reasons.
  - Keys are never in the file. A step names a Windows Credential Manager entry (HermesSecrets/...),
    read only when Josh clicks, kept out of clipboard history and cleared from the clipboard after
    60 seconds. Key steps only work for checklists saved on this PC, not ones synced from Drive.
  - Run steps only start scripts already inside the ai-rules checkout or %LOCALAPPDATA%\hermes\pc-control,
    after Josh confirms the exact command. Admin steps show Windows' own prompt.
  - Each row shows what its button will do before it is clicked.

  Ticks are saved beside the file as <name>.state.json, so agents can see progress.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -STA -File Show-PcChecklist.ps1 -Path C:\Users\joshs\pc-checklists\x.json
.EXAMPLE
  pwsh -NoProfile -File Show-PcChecklist.ps1 -ValidateOnly -Path x.json   # check only, no window (any OS)
#>
[CmdletBinding()]
param(
  [string]$Path,
  [switch]$ValidateOnly
)
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'PcChecklist.psm1') -Force -DisableNameChecking

if ($ValidateOnly) {
  if (-not $Path) { Write-Output 'Give -Path with -ValidateOnly.'; exit 2 }
  $result = Read-PcChecklist $Path
  if ($result.Problems.Count) {
    Write-Output "INVALID $Path"
    $result.Problems | ForEach-Object { Write-Output "  - $_" }
    exit 1
  }
  Write-Output "OK $Path"
  exit 0
}

Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()

$LocalDir = if ($env:PC_CHECKLIST_DIR) { $env:PC_CHECKLIST_DIR } else { Join-Path $env:USERPROFILE 'pc-checklists' }
$DriveDir = 'G:\My Drive\AI-Agent-Storage\pc-checklists'
$AiRulesRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$ClearAfterSeconds = 60
$AutoOpenMax = 8   # most links auto_open opens at once

function Show-Message([string]$Text, [string]$Icon = 'Information') {
  [void][Windows.Forms.MessageBox]::Show($Text, 'PC checklist', 'OK', $Icon)
}

function Test-UnderFolder([string]$File, [string]$Folder) {
  if (-not $Folder) { return $false }
  $f = [IO.Path]::GetFullPath($File)
  $d = [IO.Path]::GetFullPath($Folder).TrimEnd('\') + '\'
  return $f.StartsWith($d, [StringComparison]::OrdinalIgnoreCase)
}

# Keys are read only for a file that really sits on this PC: no network or removable drive,
# and no junction, symlink or cloud-sync placeholder anywhere on its path.
function Test-LocalFile([string]$File) {
  try {
    $full = [IO.Path]::GetFullPath($File)
    if ($full.StartsWith('\\')) { return $false }
    $drive = New-Object IO.DriveInfo ([IO.Path]::GetPathRoot($full))
    if ($drive.DriveType -ne [IO.DriveType]::Fixed) { return $false }
    $item = Get-Item -LiteralPath $full -Force
    while ($item) {
      if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
      $item = if ($item -is [IO.FileInfo]) { $item.Directory } else { $item.Parent }
    }
    return $true
  } catch { return $false }
}

# ---------- Credential Manager (read only) ----------
Add-Type -Namespace PcChecklist -Name Cred -MemberDefinition @"
[StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
public struct CREDENTIAL { public int Flags; public int Type; public string TargetName; public string Comment;
  public System.Runtime.InteropServices.ComTypes.FILETIME LastWritten; public int CredentialBlobSize; public IntPtr CredentialBlob;
  public int Persist; public int AttributeCount; public IntPtr Attributes; public string TargetAlias; public string UserName; }
[DllImport("advapi32.dll", SetLastError=true, CharSet=CharSet.Unicode)] public static extern bool CredRead(string target, int type, int flags, out IntPtr cred);
[DllImport("advapi32.dll")] public static extern void CredFree(IntPtr cred);
"@

function Read-StoredKey([string]$Name) {
  $ptr = [IntPtr]::Zero
  if (-not [PcChecklist.Cred]::CredRead($Name, 1, 0, [ref]$ptr)) { return $null }
  try {
    $c = [Runtime.InteropServices.Marshal]::PtrToStructure($ptr, [type][PcChecklist.Cred+CREDENTIAL])
    if ($c.CredentialBlobSize -le 0) { return $null }
    $bytes = New-Object byte[] $c.CredentialBlobSize
    [Runtime.InteropServices.Marshal]::Copy($c.CredentialBlob, $bytes, 0, $c.CredentialBlobSize)
    # Keys saved by set-*-key.ps1 are UTF-8; Windows' own UI saves UTF-16.
    $text = [Text.Encoding]::UTF8.GetString($bytes)
    if ($bytes.Length -ge 2 -and $bytes.Length % 2 -eq 0 -and $bytes[1] -eq 0) { $text = [Text.Encoding]::Unicode.GetString($bytes) }
    [Array]::Clear($bytes, 0, $bytes.Length)
    return $text.Trim()
  } finally { [PcChecklist.Cred]::CredFree($ptr) }
}

# ---------- Clipboard ----------
$script:ClearTimer = New-Object Windows.Forms.Timer
$script:ClearTimer.Interval = $ClearAfterSeconds * 1000
$script:PendingClear = $null
$script:ClearTimer.Add_Tick({
  $script:ClearTimer.Stop()
  try {
    if ($script:PendingClear -and [Windows.Forms.Clipboard]::ContainsText() -and [Windows.Forms.Clipboard]::GetText() -eq $script:PendingClear) {
      [Windows.Forms.Clipboard]::Clear()
    }
  } catch { }
  $script:PendingClear = $null
  if ($script:StatusLabel) { $script:StatusLabel.Text = 'Key cleared from the clipboard.' }
})

function Set-ClipboardText([string]$Text, [bool]$Sensitive) {
  if (-not $Sensitive) { [Windows.Forms.Clipboard]::SetText($Text); return }
  $obj = New-Object Windows.Forms.DataObject
  $obj.SetData([Windows.Forms.DataFormats]::UnicodeText, $Text)
  $zero = New-Object IO.MemoryStream (, [byte[]](0, 0, 0, 0))
  $obj.SetData('CanIncludeInClipboardHistory', $zero)        # keep it out of Win+V history
  $obj.SetData('CanUploadToCloudClipboard', (New-Object IO.MemoryStream (, [byte[]](0, 0, 0, 0))))
  $obj.SetData('ExcludeClipboardContentFromMonitorProcessing', (New-Object IO.MemoryStream (, [byte[]](0, 0, 0, 0))))
  [Windows.Forms.Clipboard]::SetDataObject($obj, $true)
  $script:PendingClear = $Text
  $script:ClearTimer.Stop(); $script:ClearTimer.Start()
}

# ---------- Picking a checklist ----------
function Get-OpenChecklists {
  $dirs = @($LocalDir)
  if (Test-Path -LiteralPath $DriveDir) { $dirs += $DriveDir }
  $files = foreach ($d in $dirs) {
    if (Test-Path -LiteralPath $d) {
      Get-ChildItem -LiteralPath $d -Filter '*.json' -File | Where-Object { $_.Name -notlike '*.state.json' }
    }
  }
  return @($files | Sort-Object LastWriteTime -Descending)
}

function Select-Checklist {
  if (-not (Test-Path -LiteralPath $LocalDir)) { New-Item -ItemType Directory -Path $LocalDir -Force | Out-Null }
  $files = Get-OpenChecklists
  if ($files.Count -eq 0) {
    Show-Message "No checklists waiting for you.`n`nAgents leave them in $LocalDir."
    return $null
  }
  if ($files.Count -eq 1) { return $files[0].FullName }
  $form = New-Object Windows.Forms.Form
  $form.Text = 'PC checklists'; $form.StartPosition = 'CenterScreen'; $form.TopMost = $true
  $form.Size = New-Object Drawing.Size(560, 360); $form.Font = New-Object Drawing.Font('Segoe UI', 10)
  $list = New-Object Windows.Forms.ListBox
  $list.Dock = 'Fill'; $list.IntegralHeight = $false
  $map = @{}
  foreach ($f in $files) {
    $r = Read-PcChecklist $f.FullName
    $title = if ($r.Data -and -not $r.Problems.Count) { "$($r.Data.title)  ($($r.Data.from))" } else { "$($f.Name)  (cannot open: has problems)" }
    $label = '{0:ddd d MMM, h:mm tt}   {1}' -f $f.LastWriteTime, $title
    $i = $list.Items.Add($label); $map[$i] = $f.FullName
  }
  $list.SelectedIndex = 0
  $open = New-Object Windows.Forms.Button; $open.Text = 'Open'; $open.Dock = 'Bottom'; $open.Height = 36; $open.DialogResult = 'OK'
  $form.Controls.AddRange(@($list, $open)); $form.AcceptButton = $open
  $list.Add_DoubleClick({ $form.DialogResult = 'OK'; $form.Close() })
  if ($form.ShowDialog() -ne 'OK' -or $list.SelectedIndex -lt 0) { return $null }
  return $map[$list.SelectedIndex]
}

# ---------- State ----------
function Get-StatePath([string]$File) { return [IO.Path]::ChangeExtension($File, '.state.json') }

function Read-State([string]$File) {
  $p = Get-StatePath $File
  if (Test-Path -LiteralPath $p) {
    try { return @((Get-Content -LiteralPath $p -Raw -Encoding UTF8 | ConvertFrom-Json).done | ForEach-Object { [int]$_ }) } catch { }
  }
  return @()
}

function Save-State([string]$File, [int[]]$Done, [int]$Total) {
  $state = [ordered]@{ done = @($Done | Sort-Object); total = $Total; updated = (Get-Date).ToString('o') }
  # UTF-8 without a byte-order mark, so agents can read it with plain utf-8 on any PowerShell.
  try { [IO.File]::WriteAllText((Get-StatePath $File), ($state | ConvertTo-Json), (New-Object Text.UTF8Encoding($false))); return $true }
  catch { Show-Message "Couldn't save your ticks, so the agent won't see them:`n$($_.Exception.Message)" 'Warning'; return $false }
}

# ---------- What a button does ----------
function Get-StepPreview($Step, [bool]$KeysAllowed) {
  $parts = @()
  $text = Get-PcField $Step 'text'; $secret = Get-PcField $Step 'secret'
  if ($Step.action -in 'copy', 'copy_open') {
    if ($secret) {
      if ($KeysAllowed) { $parts += "Copies the key $secret (cleared after $ClearAfterSeconds s)" }
      else { $parts += 'Key steps only work for checklists saved on this PC' }
    } elseif ($text) {
      $first = ($text -split "`r?`n")[0]
      if ($first.Length -gt 70) { $first = $first.Substring(0, 70) + '...' }
      $parts += "Copies: $first"
    }
  }
  if ($Step.action -in 'open', 'copy_open') {
    $url = Get-PcField $Step 'url'; $path = Get-PcField $Step 'path'
    if ($url) { $parts += "Opens $url" } else { $parts += "Opens $path" }
  }
  if ($Step.action -eq 'run') {
    $admin = if ((Get-PcField $Step 'admin') -eq $true) { ' as administrator' } else { '' }
    $parts += "Runs $($Step.script) $((@(Get-PcField $Step 'args')) -join ' ')$admin".TrimEnd()
  }
  return ($parts -join ' - ')  # ASCII: Windows PowerShell 5.1 reads this BOM-less file as ANSI
}

function Invoke-Copy($Step, [bool]$KeysAllowed) {
  $text = Get-PcField $Step 'text'; $secret = Get-PcField $Step 'secret'
  if ($secret) {
    if (-not $KeysAllowed) { Show-Message 'Key steps only work for checklists saved on this PC, not ones synced from Google Drive.' 'Warning'; return $false }
    $key = Read-StoredKey $secret
    if (-not $key) { Show-Message "No key is saved under $secret on this PC yet.`nAsk the agent which step saves it." 'Warning'; return $false }
    $out = if ($text) { $text.Replace('{{secret}}', $key) } else { $key }
    Set-ClipboardText $out $true
    $key = $null; $out = $null
    $script:StatusLabel.Text = "Copied. Paste it only where step says; it clears in $ClearAfterSeconds s."
  } else {
    Set-ClipboardText $text $false
    $script:StatusLabel.Text = 'Copied.'
  }
  return $true
}

function Invoke-Open($Step) {
  $url = Get-PcField $Step 'url'
  if ($url) { Start-Process $url; $script:StatusLabel.Text = 'Opened.'; return $true }
  # Re-check after expanding: the result must be a local drive path that passes the same folder/document allowlist.
  $path = [Environment]::ExpandEnvironmentVariables((Get-PcField $Step 'path'))
  if ($path -cnotmatch '^[A-Za-z]:\\' -or (Get-PcPathProblem $path)) {
    Show-Message "This step's path can't be opened safely:`n$path" 'Warning'; return $false
  }
  if (Test-Path -LiteralPath $path -PathType Container) { Start-Process explorer.exe -ArgumentList "`"$path`"" }
  elseif (Test-Path -LiteralPath $path -PathType Leaf) { Invoke-Item -LiteralPath $path }
  else { Show-Message "Not found on this PC:`n$path" 'Warning'; return $false }
  $script:StatusLabel.Text = 'Opened.'
  return $true
}

function Invoke-Run($Step) {
  $full = Resolve-PcScript $Step.script $AiRulesRoot
  if (-not $full -or -not (Test-Path -LiteralPath $full -PathType Leaf)) {
    Show-Message "That script isn't on this PC:`n$($Step.script)`n`nYour ai-rules copy may need updating." 'Warning'; return $false
  }
  $argList = @(@(Get-PcField $Step 'args') | Where-Object { $_ })
  $admin = (Get-PcField $Step 'admin') -eq $true
  $shown = "$full $($argList -join ' ')".TrimEnd()
  $how = if ($admin) { 'as administrator (Windows will ask you too)' } else { 'as you' }
  $answer = [Windows.Forms.MessageBox]::Show("Run this $how?`n`n$shown", 'PC checklist', 'YesNo', 'Question')
  if ($answer -ne 'Yes') { return $false }
  $psArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-NoExit', '-File', "`"$full`"") + $argList
  if ($admin) { Start-Process powershell.exe -ArgumentList $psArgs -Verb RunAs }
  else { Start-Process powershell.exe -ArgumentList $psArgs }
  $script:StatusLabel.Text = 'Started in its own window.'
  return $true
}

# ---------- The window ----------
# Button and tickbox handlers read $File, $data, $steps, $done and $form from Show-Checklist's scope while
# ShowDialog runs; each row's own step travels in the control's Tag, so no handler depends on a loop variable.
function Show-Checklist([string]$File) {
  $r = Read-PcChecklist $File
  if ($r.Problems.Count) {
    $lines = @($r.Problems | Select-Object -First 12) -join "`n"
    Show-Message "This checklist can't be opened because it breaks the safety rules:`n`n$lines`n`nTell the agent that wrote it.`n$File" 'Warning'
    return
  }
  $data = $r.Data
  $steps = @($data.steps)
  $keysAllowed = (Test-LocalFile $File) -and ((Test-UnderFolder $File $LocalDir) -or (Test-UnderFolder $File (Join-Path $AiRulesRoot 'tools')))
  $done = New-Object System.Collections.Generic.HashSet[int]
  foreach ($d in (Read-State $File)) { [void]$done.Add($d) }

  $form = New-Object Windows.Forms.Form
  $form.Text = $data.title
  $form.StartPosition = 'CenterScreen'; $form.TopMost = $true
  # Large, plain layout: one sentence and one big button per step (Josh asked for clearer and simpler, 13 Dec 2026).
  $form.Font = New-Object Drawing.Font('Segoe UI', 12)
  $form.Size = New-Object Drawing.Size(900, [Math]::Min(230 + 110 * $steps.Count, 980))
  $form.MinimumSize = New-Object Drawing.Size(640, 340)

  $table = New-Object Windows.Forms.TableLayoutPanel
  $table.Dock = 'Fill'; $table.AutoScroll = $true; $table.ColumnCount = 3; $table.Padding = '10,8,10,8'
  [void]$table.ColumnStyles.Add((New-Object Windows.Forms.ColumnStyle('Percent', 100)))
  [void]$table.ColumnStyles.Add((New-Object Windows.Forms.ColumnStyle('AutoSize')))
  [void]$table.ColumnStyles.Add((New-Object Windows.Forms.ColumnStyle('AutoSize')))

  $heading = New-Object Windows.Forms.Label
  $heading.AutoSize = $true; $heading.MaximumSize = New-Object Drawing.Size(840, 0); $heading.Margin = '3,0,3,2'
  $heading.Font = New-Object Drawing.Font('Segoe UI', 16, [Drawing.FontStyle]::Bold); $heading.Text = $data.title
  $table.Controls.Add($heading, 0, 0); $table.SetColumnSpan($heading, 3)
  $header = New-Object Windows.Forms.Label
  $header.AutoSize = $true; $header.ForeColor = 'DimGray'; $header.Margin = '3,0,3,14'
  $header.Text = "From $($data.from). Do each step, then tick Done." + $(if (-not $keysAllowed) { '  (Not saved on this PC, so key steps are off.)' } else { '' })
  $table.Controls.Add($header, 0, 1); $table.SetColumnSpan($header, 3)

  $row = 2
  for ($i = 0; $i -lt $steps.Count; $i++) {
    $step = $steps[$i]; $n = $i + 1
    $text = New-Object Windows.Forms.Label
    $text.AutoSize = $true; $text.MaximumSize = New-Object Drawing.Size(560, 0); $text.Margin = '3,10,12,14'
    $detail = Get-PcField $step 'detail'
    $text.Text = "$n. $($step.title)" + $(if ($detail) { "`n$detail" } else { '' })
    $preview = Get-StepPreview $step $keysAllowed
    if ($preview) {
      $tip = New-Object Windows.Forms.ToolTip
      $tip.SetToolTip($text, $preview)
      $small = New-Object Windows.Forms.Label
      $small.AutoSize = $true; $small.MaximumSize = New-Object Drawing.Size(560, 0)
      $small.ForeColor = 'Gray'; $small.Font = New-Object Drawing.Font('Segoe UI', 9.5); $small.Text = $preview
      $cell = New-Object Windows.Forms.FlowLayoutPanel
      $cell.FlowDirection = 'TopDown'; $cell.AutoSize = $true; $cell.WrapContents = $false
      $text.Margin = '0,10,0,0'; $small.Margin = '0,2,0,14'
      $cell.Controls.AddRange(@($text, $small))
      $table.Controls.Add($cell, 0, $row)
    } else {
      $table.Controls.Add($text, 0, $row)
    }

    $check = New-Object Windows.Forms.CheckBox
    $check.Text = 'Done'; $check.AutoSize = $true; $check.Margin = '10,18,3,3'; $check.Tag = $n
    $check.Checked = $done.Contains($n)
    $check.Add_CheckedChanged({
      param($s, $e)
      if ($s.Checked) { [void]$done.Add([int]$s.Tag) } else { [void]$done.Remove([int]$s.Tag) }
      [void](Save-State $File ([int[]]@($done)) $steps.Count)
      $script:Progress.Text = "$($done.Count) of $($steps.Count) done"
    })

    if ($step.action -ne 'none') {
      $button = New-Object Windows.Forms.Button
      $button.AutoSize = $true; $button.MinimumSize = New-Object Drawing.Size(190, 52); $button.Margin = '3,8,3,3'
      $button.Font = New-Object Drawing.Font('Segoe UI', 12, [Drawing.FontStyle]::Bold)
      $button.Text = switch ($step.action) { 'copy' { 'Copy' } 'open' { 'Open' } 'copy_open' { 'Copy and open' } 'run' { 'Run' } }
      if ($step.action -eq 'run' -and (Get-PcField $step 'admin') -eq $true) { $button.Text = 'Run as admin' }
      $hasKey = [bool](Get-PcField $step 'secret')
      if ($hasKey -and -not $keysAllowed) { $button.Enabled = $false }
      $button.Tag = $step
      $button.Add_Click({
        param($s, $e)
        $st = $s.Tag
        try {
          $ok = $true
          if ($st.action -in 'copy', 'copy_open') { $ok = Invoke-Copy $st $keysAllowed }
          if ($ok -and $st.action -in 'open', 'copy_open') { $ok = Invoke-Open $st }
          if ($st.action -eq 'run') { [void](Invoke-Run $st) }
        } catch {
          Show-Message "That didn't work:`n$($_.Exception.Message)" 'Error'
        }
      })
      $table.Controls.Add($button, 1, $row)
    }
    $table.Controls.Add($check, 2, $row)
    $row++
  }

  $closing = Get-PcField $data 'closing'
  if (-not $closing) { $closing = "When done, tell $($data.from) `"done`" and it will re-test." }
  $end = New-Object Windows.Forms.Label
  $end.AutoSize = $true; $end.MaximumSize = New-Object Drawing.Size(840, 0); $end.Margin = '3,18,3,8'; $end.Text = $closing
  $end.Font = New-Object Drawing.Font('Segoe UI', 12, [Drawing.FontStyle]::Bold)
  $table.Controls.Add($end, 0, $row); $table.SetColumnSpan($end, 3)

  $bar = New-Object Windows.Forms.FlowLayoutPanel
  $bar.Dock = 'Bottom'; $bar.Height = 58; $bar.Padding = '10,8,10,4'; $bar.FlowDirection = 'LeftToRight'
  $copyDone = New-Object Windows.Forms.Button; $copyDone.Text = 'Copy "done" message'; $copyDone.AutoSize = $true
  $copyDone.Add_Click({
    $msg = Get-PcField $data 'done_message'
    if (-not $msg) { $msg = "done: $($data.title)" }
    Set-ClipboardText "$msg ($($done.Count) of $($steps.Count) ticked)" $false
    $script:StatusLabel.Text = 'Copied. Paste it to the agent.'
  })
  $finish = New-Object Windows.Forms.Button; $finish.Text = 'All finished: file it away'; $finish.AutoSize = $true
  $finish.Add_Click({
    $builtIn = Test-UnderFolder $File (Join-Path (Join-Path $AiRulesRoot 'tools') 'pc-checklist')
    $question = if ($builtIn) { 'Close this built-in checklist? It stays where it is, ready for next time.' } else { 'Move this checklist to the done folder?' }
    $answer = [Windows.Forms.MessageBox]::Show($question, 'PC checklist', 'YesNo', 'Question')
    if ($answer -ne 'Yes') { return }
    if ($builtIn) {
      # Built-in checklists live inside ai-rules: never move them, or the PC copy can't update cleanly.
      # Ticks stay saved (git-ignored) so agents can still read them.
      if (-not (Save-State $File ([int[]]@($done)) $steps.Count)) { return }
      $form.Close()
      return
    }
    try {
      $doneDir = Join-Path (Split-Path $File -Parent) 'done'
      New-Item -ItemType Directory -Path $doneDir -Force | Out-Null
      $stamp = (Get-Date).ToString('yyyyMMdd-HHmm')
      $base = [IO.Path]::GetFileNameWithoutExtension($File)
      if (-not (Save-State $File ([int[]]@($done)) $steps.Count)) { return }
      Move-Item -LiteralPath $File -Destination (Join-Path $doneDir "$base-$stamp.json")
      $sp = Get-StatePath $File
      if (Test-Path -LiteralPath $sp) { Move-Item -LiteralPath $sp -Destination (Join-Path $doneDir "$base-$stamp.state.json") }
      $form.Close()
    } catch { Show-Message "Couldn't move it:`n$($_.Exception.Message)" 'Error' }
  })
  $script:Progress = New-Object Windows.Forms.Label
  $script:Progress.AutoSize = $true; $script:Progress.Margin = '12,8,3,3'; $script:Progress.Text = "$($done.Count) of $($steps.Count) done"
  $script:StatusLabel = New-Object Windows.Forms.Label
  $script:StatusLabel.AutoSize = $true; $script:StatusLabel.Margin = '12,8,3,3'; $script:StatusLabel.ForeColor = 'DarkGreen'
  $bar.Controls.AddRange(@($copyDone, $finish, $script:Progress, $script:StatusLabel))

  $form.Controls.Add($table)
  $form.Controls.Add($bar)
  $form.Add_FormClosing({
    if ($script:PendingClear) {
      try { if ([Windows.Forms.Clipboard]::GetText() -eq $script:PendingClear) { [Windows.Forms.Clipboard]::Clear() } } catch { }
      $script:PendingClear = $null
    }
  })
  # auto_open (default true): open each not-yet-done plain open step's https link once when the window appears.
  # Only https web links. Copy-and-open steps wait for their click so the text is copied first;
  # folders, apps, keys and scripts always wait for a click.
  if ((Get-PcField $data 'auto_open') -ne $false) {
    $form.Add_Shown({
      $opened = 0
      for ($k = 0; $k -lt $steps.Count -and $opened -lt $AutoOpenMax; $k++) {
        $st = $steps[$k]
        if ($done.Contains($k + 1) -or $st.action -ne 'open') { continue }
        $u = Get-PcField $st 'url'
        if ($u -is [string] -and $u -clike 'https://*') {
          try { Start-Process $u; $opened++; Start-Sleep -Milliseconds 300 } catch { }
        }
      }
      if ($opened) { $script:StatusLabel.Text = "Opened $opened link$(if ($opened -ne 1) { 's' }) in your browser." }
      $form.Activate()
    })
  }
  [void]$form.ShowDialog()
}

if (-not $Path) { $Path = Select-Checklist }
if ($Path) {
  if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { Show-Message "Checklist not found:`n$Path" 'Warning'; exit 1 }
  Show-Checklist ([IO.Path]::GetFullPath($Path))
}
