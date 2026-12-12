# Read-only Windows Search index lookup for search_everywhere (local door). Inputs come from environment variables so
# the query is never parsed as PowerShell: SE_Q (words), SE_SCOPE (folder), SE_LIMIT (row cap). Prints a JSON array.
$ErrorActionPreference = 'Stop'
$q = ([string]$env:SE_Q -replace "[^\p{L}\p{N}\s._-]", ' ').Trim()
$scope = ([string]$env:SE_SCOPE -replace '\\', '/') -replace "'", "''"
$n = [int]$env:SE_LIMIT
if ($n -lt 1 -or $n -gt 50) { $n = 20 }
$words = @($q -split '\s+' | Where-Object { $_ })
if (-not $words.Count -or -not $scope) { '[]'; exit 0 }
$like = ($words | ForEach-Object { "System.ItemName LIKE '%$_%'" }) -join ' AND '
$contains = '"' + ($words -join ' ') + '"'
$sql = "SELECT TOP $n System.ItemName, System.ItemPathDisplay, System.DateModified, System.Search.AutoSummary FROM SYSTEMINDEX WHERE SCOPE='file:$scope' AND (CONTAINS(*,'$contains') OR ($like))"
$c = New-Object -ComObject ADODB.Connection
$c.Open("Provider=Search.CollatorDSO;Extended Properties='Application=Windows';")
try {
  $r = $c.Execute($sql)
  $out = @()
  while (-not $r.EOF) {
    $d = $r.Fields.Item('System.DateModified').Value
    $out += [pscustomobject]@{
      title   = [string]$r.Fields.Item('System.ItemName').Value
      path    = [string]$r.Fields.Item('System.ItemPathDisplay').Value
      date    = if ($d) { ([datetime]$d).ToString('o') } else { '' }
      snippet = [string]$r.Fields.Item('System.Search.AutoSummary').Value
    }
    $r.MoveNext()
  }
  ConvertTo-Json -InputObject @($out) -Compress
} finally {
  $c.Close()
}
