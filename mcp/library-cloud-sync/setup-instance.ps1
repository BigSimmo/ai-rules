# Creates the private AI Search instance for the cloud library copy, once. Safe to re-run: an existing instance is
# left alone and only checked. Uses the `cf` CLI already signed in on the PC. Built-in storage only (no R2 bucket,
# no service token), hybrid keyword + meaning search, reranking, query rewrite, and NO public endpoint.
# Run:  powershell -NoProfile -ExecutionPolicy Bypass -File setup-instance.ps1
param([string]$Instance = 'josh-private-library')
$ErrorActionPreference = 'Stop'

$existing = & cf ai-search get $Instance 2>$null
if ($LASTEXITCODE -ne 0 -or -not $existing) {
  $body = @{
    id = $Instance
    index_method = @{ vector = $true; keyword = $true }
    fusion_method = 'rrf'
    reranking = $true
    reranking_model = '@cf/baai/bge-reranker-base'
    rewrite_query = $true
    max_num_results = 10
    custom_metadata = @(
      @{ field_name = 'title'; data_type = 'text' },
      @{ field_name = 'source'; data_type = 'text' },
      @{ field_name = 'origin'; data_type = 'text' },
      @{ field_name = 'synced_at'; data_type = 'text' }
    )
    public_endpoint_params = @{ enabled = $false }
  } | ConvertTo-Json -Depth 5 -Compress
  $tmp = New-TemporaryFile
  Set-Content -Path $tmp -Value $body -Encoding utf8
  & cf ai-search create $Instance --body (Get-Content $tmp -Raw)
  Remove-Item $tmp -Force
  if ($LASTEXITCODE -ne 0) { throw "cf ai-search create failed" }
  $existing = & cf ai-search get $Instance
}

# Check: no public endpoint, hybrid on.
$cfg = ($existing | Out-String | ConvertFrom-Json)
if ($cfg.result) { $cfg = $cfg.result }
$public = $cfg.public_endpoint_params.enabled
if ($public -eq $true) { throw "STOP: public endpoint is ON for $Instance. Turn it off before uploading anything." }
[pscustomobject]@{
  instance        = $Instance
  public_endpoint = if ($public) { 'on' } else { 'off' }
  index_method    = ($cfg.index_method | ConvertTo-Json -Compress)
  reranking       = $cfg.reranking
} | Format-List
