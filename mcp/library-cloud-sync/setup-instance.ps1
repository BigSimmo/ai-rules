# Creates the private AI Search instance for the cloud library copy, once. Safe to re-run: an existing instance is
# left alone and only checked. Uses the `cf` CLI already signed in on the PC. Built-in storage only (no R2 bucket,
# no service token), hybrid keyword + meaning search, reranking, query rewrite, and NO public endpoint.
# Works in Windows PowerShell 5.1 and PowerShell 7.
# NOTE: this only declares the 5th field `screening` when the instance is CREATED. An existing instance is left alone;
# adding a field to a live instance may re-index it (cost check for josh first, see README "screening field").
# Run:  powershell -NoProfile -ExecutionPolicy Bypass -File setup-instance.ps1
# First check the CLI spelling on this PC:  cf ai-search create --help
param([string]$Instance = 'josh-private-library', [string]$Namespace = 'default')
$ErrorActionPreference = 'Stop'

function Get-Instance {
  $prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  try { $out = & cf ai-search get $Instance --name $Namespace 2>&1 } finally { $ErrorActionPreference = $prev }
  if ($LASTEXITCODE -ne 0) { return $null }
  try { $cfg = ($out | Out-String | ConvertFrom-Json) } catch { return $null }
  if ($cfg.result) { $cfg = $cfg.result }
  return $cfg
}

$cfg = Get-Instance
if (-not $cfg) {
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
      @{ field_name = 'synced_at'; data_type = 'text' },
      # 5th and LAST allowed custom field (AI Search max is 5). Carries all admission data, see README "screening field".
      @{ field_name = 'screening'; data_type = 'text' }
    )
    public_endpoint_params = @{ enabled = $false }
  } | ConvertTo-Json -Depth 5 -Compress
  # Windows PowerShell 5.1 strips inner double quotes when passing an argument to a native program; escape them.
  if ($PSVersionTable.PSVersion.Major -lt 7 -or $PSNativeCommandArgumentPassing -eq 'Legacy') { $body = $body -replace '"', '\"' }
  # cf CLI (checked on the PC 13 Dec): create takes the namespace and the instance id as two positional arguments.
  & cf ai-search create $Namespace $Instance --body $body
  if ($LASTEXITCODE -ne 0) { throw "cf ai-search create failed" }
  $cfg = Get-Instance
  if (-not $cfg) { throw "Created, but could not read the instance back" }
}

# Fail closed: the public endpoint must be reported as OFF.
$public = $cfg.public_endpoint_params.enabled
if ($public -ne $false -and ($cfg.public_endpoint_params -or $cfg.public_endpoint_id)) {
  throw "STOP: could not confirm the public endpoint is OFF for $Instance. Turn it off in the dashboard before uploading."
}
[pscustomobject]@{
  instance        = $Instance
  public_endpoint = 'off'
  index_method    = ($cfg.index_method | ConvertTo-Json -Compress)
  reranking       = $cfg.reranking
  custom_metadata = (($cfg.custom_metadata | ForEach-Object { $_.field_name }) -join ', ')
} | Format-List
