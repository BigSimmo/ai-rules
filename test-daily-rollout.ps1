# Regression guard: daily-rules-check.ps1 must never rewrite tracked ledger/RULES-LEDGER.md
# in-place (j521-daily.py requires a clean ai-rules-sync checkout and exits 71 otherwise).
$ErrorActionPreference = 'Stop'
$source = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'daily-rules-check.ps1')
if ($source -match 'rule_ledger\.py') {
  throw 'daily-rules-check.ps1 must not invoke rule_ledger.py in-place inside ai-rules-sync'
}
'PASS daily-rules-check leaves tracked RULES-LEDGER.md untouched'
