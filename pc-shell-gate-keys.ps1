<#
  pc-shell-gate-keys.ps1: backs up, inspects, gates and restores the Hermes Cloud SSH key line.
  Spec: docs/hermes-cloud-pc-shell-approval-spec.md. Run in an elevated PowerShell (the admin key file is admin-only).

  -Mode Inspect  Back up the admin authorized_keys file and sshd_config with a timestamp, then write a report that
                 lists each key line by number, type, options and comment only. Key material is never printed.
  -Mode Apply    Prefix the one line whose comment is -KeyComment with restrict,command="<launcher>". Needs Josh's
                 exact words in the PC chat first (Lane 2). Backs up again first. Leaves every other line untouched.
  -Mode Restore  Put back the file named by -BackupFile (content only, so the file keeps its admin-only permissions).

  The report goes to %USERPROFILE%\.pc-shell-gate\keys-report.txt so a non-elevated agent can read it.
#>
[CmdletBinding()]
param(
  [ValidateSet('Inspect', 'Apply', 'Restore')][string]$Mode = 'Inspect',
  [string]$KeyComment = 'hermes-cloud-pc-access-20261021',
  [string]$Launcher = '',
  [string]$BackupFile = '',
  [string]$KeysFile = "$env:ProgramData\ssh\administrators_authorized_keys",
  [string]$SshdConfig = "$env:ProgramData\ssh\sshd_config"
)
$ErrorActionPreference = 'Stop'
# Windows PowerShell 5.1 leaves $PSScriptRoot empty inside param() defaults, so the launcher is set here.
if (-not $Launcher) { $Launcher = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) 'pc-shell-gate.cmd' }
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) { throw 'Run this in an elevated PowerShell (Run as administrator).' }

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$backupDir = "$env:ProgramData\ssh\pc-shell-gate-backups"
$reportDir = Join-Path $env:USERPROFILE '.pc-shell-gate'
New-Item -ItemType Directory -Force -Path $backupDir, $reportDir | Out-Null
$report = Join-Path $reportDir 'keys-report.txt'

function Backup-Both {
  $out = @()
  foreach ($f in @($KeysFile, $SshdConfig)) {
    if (Test-Path -LiteralPath $f) {
      $dest = Join-Path $backupDir ((Split-Path $f -Leaf) + ".$stamp.bak")
      Copy-Item -LiteralPath $f -Destination $dest
      $out += $dest
    }
  }
  return $out
}

# Splits a key line into options, type and comment. The base64 key body is dropped and never returned.
function Describe-Line([string]$line) {
  $tokens = [regex]::Matches($line, '("[^"]*"|\S)+') | ForEach-Object { $_.Value }
  $typeIdx = -1
  for ($i = 0; $i -lt $tokens.Count; $i++) { if ($tokens[$i] -match '^(ssh-|ecdsa-|sk-)') { $typeIdx = $i; break } }
  if ($typeIdx -lt 0) { return [pscustomobject]@{ Type = '?'; Options = ''; Comment = '' } }
  $opts = ($tokens[0..([Math]::Max(0, $typeIdx - 1))] -join ' ')
  if ($typeIdx -eq 0) { $opts = '' }
  $comment = if ($tokens.Count -gt $typeIdx + 2) { ($tokens[($typeIdx + 2)..($tokens.Count - 1)] -join ' ') } else { '' }
  [pscustomobject]@{ Type = $tokens[$typeIdx]; Options = $opts; Comment = $comment }
}

function Write-Report([string[]]$backups) {
  $lines = @("pc-shell-gate key report $stamp", "Backups: $($backups -join '; ')", '', "== $KeysFile")
  $n = 0
  foreach ($l in (Get-Content -LiteralPath $KeysFile)) {
    $n++
    if ($l -match '^\s*(#|$)') { continue }
    $d = Describe-Line $l
    $opts = if ($d.Options.Length -gt 200) { $d.Options.Substring(0, 200) + '...' } else { $d.Options }
    $lines += "line ${n}: type=$($d.Type) options=[$opts] comment=[$($d.Comment)]"
  }
  $lines += '', "== other accounts' authorized_keys (comments only)"
  foreach ($p in (Get-ChildItem 'C:\Users' -Directory -ErrorAction SilentlyContinue)) {
    $ak = Join-Path $p.FullName '.ssh\authorized_keys'
    if (Test-Path -LiteralPath $ak) {
      foreach ($l in (Get-Content -LiteralPath $ak)) {
        if ($l -match '^\s*(#|$)') { continue }
        $d = Describe-Line $l
        $lines += "$($p.Name): type=$($d.Type) options=[$($d.Options)] comment=[$($d.Comment)]"
      }
    }
  }
  $lines += '', "== $SshdConfig (Match, ForceCommand, forwarding, keys-file lines)"
  $lines += (Select-String -LiteralPath $SshdConfig -Pattern '^\s*(Match|ForceCommand|AuthorizedKeys|AllowTcpForwarding|PermitOpen|PermitTunnel|AllowStreamLocalForwarding|DisableForwarding|Subsystem|AllowUsers|AllowGroups|DenyUsers)\b' | ForEach-Object { "line $($_.LineNumber): $($_.Line.Trim())" })
  $lines += '', "Admin group members: $((Get-LocalGroupMember -Group Administrators | ForEach-Object Name) -join ', ')"
  Set-Content -LiteralPath $report -Value $lines -Encoding UTF8
  Write-Host "Report written to $report"
}

switch ($Mode) {
  'Inspect' {
    $b = Backup-Both
    Write-Report $b
  }
  'Apply' {
    if (-not (Test-Path -LiteralPath $Launcher)) { throw "Launcher not found: $Launcher" }
    if ($Launcher -match '"') { throw 'Launcher path must not contain a double quote.' }
    $b = Backup-Both
    $content = Get-Content -LiteralPath $KeysFile
    $hits = @()
    for ($i = 0; $i -lt $content.Count; $i++) {
      if ($content[$i] -match '^\s*(#|$)') { continue }
      if ((Describe-Line $content[$i]).Comment -eq $KeyComment) { $hits += $i }
    }
    if ($hits.Count -ne 1) { throw "Expected exactly one line with comment $KeyComment, found $($hits.Count). Nothing changed." }
    $d = Describe-Line $content[$hits[0]]
    # Existing options are kept only when they are just from="..." source limits (such as the Tailscale range); any
    # other option (command, restrict, permit*, environment...) means a person must look first.
    $line = $content[$hits[0]].TrimStart()
    $prefix = ''
    if ($d.Options) {
      if ($d.Options -notmatch '^from="[^"]*"(,from="[^"]*")*$') { throw "That line already has options [$($d.Options)]. Nothing changed; review by hand." }
      if (-not $line.StartsWith($d.Options)) { throw 'Could not separate the existing options. Nothing changed; review by hand.' }
      $prefix = $d.Options + ','
      $line = $line.Substring($d.Options.Length).TrimStart()
    }
    $content[$hits[0]] = $prefix + "restrict,command=`"$Launcher`" " + $line
    # Set-Content rewrites the content in place, so the file keeps its admin-only permissions.
    Set-Content -LiteralPath $KeysFile -Value $content -Encoding ASCII
    Write-Report $b
    Write-Host "Gated line $($hits[0] + 1) ($KeyComment). Backups: $($b -join '; ')"
  }
  'Restore' {
    if (-not $BackupFile -or -not (Test-Path -LiteralPath $BackupFile)) { throw 'Give -BackupFile <path to a .bak from this script>.' }
    $target = if ((Split-Path $BackupFile -Leaf) -like 'sshd_config*') { $SshdConfig } else { $KeysFile }
    Set-Content -LiteralPath $target -Value (Get-Content -LiteralPath $BackupFile) -Encoding ASCII
    Write-Host "Restored $target from $BackupFile"
  }
}
