<#
.SYNOPSIS
Copies the paste-ready manual rule text for Chat apps or Cursor User Rules directly to the Windows clipboard.

.PARAMETER Target
Which manual target to copy:
- 'chat'   (default): Copies the clean pasteable body of chat-preferences.md (for Claude.ai, ChatGPT, Gemini web/mobile).
- 'cursor': Copies cursor-user-rules.txt (for Cursor GUI -> Customize -> Rules -> User Rules).

.PARAMETER PasteHash
Returns the SHA-256 of the UTF-8 text that the chat route would pass to Set-Clipboard.
#>
param(
  [ValidateSet('chat', 'cursor')]
  [string]$Target = 'chat',
  [switch]$PasteHash
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot

if ($Target -eq 'cursor') {
  if ($PasteHash) { throw '-PasteHash is supported only for chat preferences.' }
  $path = Join-Path $root 'cursor-user-rules.txt'
  if (-not (Test-Path -LiteralPath $path)) {
    throw "Missing cursor-user-rules.txt at $path"
  }
  $text = [IO.File]::ReadAllText($path, [Text.Encoding]::UTF8).Trim()
  Set-Clipboard -Value $text
  Write-Output "Copied cursor-user-rules.txt ($($text.Length) chars) to clipboard. Paste into Cursor -> Customize -> Rules -> User Rules."
} else {
  $path = Join-Path $root 'chat-preferences.md'
  if (-not (Test-Path -LiteralPath $path)) {
    throw "Missing chat-preferences.md at $path"
  }
  $raw = [IO.File]::ReadAllText($path, [Text.Encoding]::UTF8)
  $fences = [regex]::Matches($raw, '(?m)^```[^\r\n]*\r?$')
  $boxes = [regex]::Matches($raw, '(?ms)^```(?:text)?[ \t]*\r?\n(?<body>.*?)^```[ \t]*(?:\r?\n|$)')
  if ($fences.Count -ne 2 -or $boxes.Count -ne 1) {
    throw 'Expected exactly one fenced paste-ready preference box; clipboard unchanged.'
  }
  $body = $boxes[0].Groups['body'].Value.Trim()
  if ([string]::IsNullOrWhiteSpace($body)) {
    throw 'The paste-ready preference box is empty; clipboard unchanged.'
  }
  if ($PasteHash) {
    $hash = [Security.Cryptography.SHA256]::Create()
    try {
      [BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($body))).Replace('-', '')
    } finally { $hash.Dispose() }
    return
  }
  Set-Clipboard -Value $body
  Write-Output "Copied chat-preferences.md paste body ($($body.Length) chars) to clipboard. Paste into Claude.ai, ChatGPT or Gemini preferences."
}
