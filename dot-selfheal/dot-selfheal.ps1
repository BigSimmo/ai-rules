# dot-selfheal.ps1 - watch Dot's Paperclip connection and tell Josh only when it needs him.
# Josh, 14 Dec 2026 (rec #3): "Make Dot self-healing. Add a check that spots 'error' and runs the
# reconnect steps already drafted (PR 401), and alert you only if that fails."
#
# Runs every 15 minutes from scheduled task Estate_Dot_Selfheal, hidden. Read-only on Paperclip:
# one IAP SSH call runs read-only SQL and a grep on the VM. Prints no secrets; logs state words only.
# It never makes a pairing code (a code lasts 15 minutes and a new one cancels the old).
#
# What it can and cannot heal from the PC:
#   Paperclip's Dot routes (event-test, pairing, revoke) need Josh's signed-in board session, which a
#   scheduled task does not and must not hold. So every branch that needs one of those is an alert to
#   Josh with the exact steps, sent at most once per 12 hours per problem. Runbook:
#   docs/dot-paperclip-reconnect.md.
#
# Branches (state read from the dot_agent_bindings and agents tables):
#   ok        binding connected, ready_at set, agent not in error              -> nothing
#   (a) error binding connected and ready, agent status error                   -> alert: refresh the connection
#   (b) unsub binding connected, no live event subscription                     -> alert: Dot message + binding id
#   expiring  live subscription ends within 2 h (Paperclip caps it at 24 h)    -> alert: re-subscribe message, before it lapses
#   (c) gone  no live binding, or still pairing, or the grant has no refresh    -> alert: 3-step reconnect
#   patch     PAPERCLIP_DOT_AGENT_REFRESH_PATCH_V1 missing from oauth.js        -> alert (any branch)
param(
  [switch]$DryRun,          # decide and log, send nothing
  [string]$StateJson,       # test hook: use this JSON instead of asking the VM
  [string]$DoorCodes        # test hook: 'local,tunnel' HTTP codes instead of probing the door
)
$ErrorActionPreference = 'Stop'
$Agent    = '9237e699-fa45-4fe1-97db-5ca0d5aec812'
$Root     = Join-Path $env:LOCALAPPDATA 'hermes\pc-control'
$Log      = Join-Path $Root 'alerts\dot-selfheal.log'
$State    = Join-Path $Root 'alerts\dot-selfheal-state.json'
$Notify   = Join-Path $Root 'notify-josh.ps1'
$Gcloud   = Join-Path $env:LOCALAPPDATA 'Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd'
$PluginLink = 'https://chatgpt.com/settings/plugins-settings/plugin_asdk_app_6b192f6dbfc4819194328f2afaec50f3'
$RepeatHours = 12
$WarnHours = 2   # warn this long before the 24 h event subscription runs out

function Write-Log([string]$m) { Add-Content -LiteralPath $Log -Value ("{0} {1}" -f (Get-Date -Format s), $m) -Encoding UTF8 }

function Get-DotState {
  # One read-only round trip. Output is a single JSON line; nothing secret is selected.
  $sql = @"
select json_build_object(
 'agentStatus', (select status from agents where id='$Agent'),
 'binding', (select json_build_object('id',b.id,'status',b.status,'generation',b.generation,'ready',b.ready_at is not null,
             'refresh', exists(select 1 from mcp_oauth_tokens t where t.grant_id=b.grant_id and t.kind='refresh'),
             'offerStatus', offer.status,
             'offerAccepted', offer.accepted_at is not null,
             'missedPickup', case when offer.id is not null then
                  offer.status='fenced' and offer.accepted_at is null and offer.accept_by <= now()
                  and delivery.finished_at is not null end,
             'subHoursLeft', (select round(extract(epoch from (max(e.expires_at) - now()))/3600.0, 2) from mcp_event_subscriptions e
                              where e.binding_id=b.id and e.stopped_at is null and e.expires_at > now()),
             'subExpires', (select to_char(max(e.expires_at) at time zone 'Australia/Perth','DD Mon HH24:MI') from mcp_event_subscriptions e
                              where e.binding_id=b.id and e.stopped_at is null and e.expires_at > now()))
             from dot_agent_bindings b
             left join lateral (
                 select a.id,a.status,a.created_at,a.accept_by,a.accepted_at
                 from dot_runner_assignments a where a.binding_id=b.id and a.binding_generation=b.generation
                 order by a.created_at desc, a.id desc limit 1
             ) offer on true
             left join lateral (
                 select min(d.finished_at) as finished_at
                 from dot_mailbox_items m join mcp_event_deliveries d on d.mailbox_item_id=m.id
                 where m.assignment_id=offer.id and m.kind='assignment' and d.outcome='delivered'
                       and d.finished_at <= offer.accept_by
             ) delivery on true
             where b.agent_id='$Agent' and b.revoked_at is null order by b.created_at desc limit 1))
"@
  $sh = @"
cd /tmp
J=`$(sudo -u postgres psql -d paperclip -tAc "$($sql -replace "`r?`n",' ')")
M=`$(sudo grep -c PAPERCLIP_DOT_AGENT_REFRESH_PATCH_V1 /home/paperclip/.paperclip/runtime/node_modules/@paperclipai/server/dist/services/public-mcp/oauth.js || true)
echo "DOTSTATE `$J"
echo "DOTPATCH `$M"
"@
  $b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes(($sh -replace "`r", '')))
  # gcloud writes progress to stderr; under 'Stop' Windows PowerShell would turn that into an exception.
  $ErrorActionPreference = 'Continue'
  $out = & $Gcloud compute ssh paperclip-cloud --project gen-lang-client-0689052844 --zone australia-southeast1-a `
    --tunnel-through-iap --quiet --command "echo $b64 | base64 -d | bash" 2>&1 | ForEach-Object { "$_" }
  $ErrorActionPreference = 'Stop'
  $j = ($out | Where-Object { $_ -like 'DOTSTATE *' } | Select-Object -First 1)
  $p = ($out | Where-Object { $_ -like 'DOTPATCH *' } | Select-Object -First 1)
  if (-not $j) { throw 'no state from the Paperclip VM (IAP SSH failed or returned nothing)' }
  $s = ($j.Substring(9) | ConvertFrom-Json)
  $s | Add-Member -NotePropertyName patch -NotePropertyValue ([int]("0" + ($p -replace '\D', ''))) -Force
  return $s
}

function Get-Branch($s) {
  $b = $s.binding
  if (-not $b -or $b.status -notin @('connected','ready') -or -not $b.refresh) { return 'gone' }
  if (-not $b.ready -or $null -eq $b.subHoursLeft) { return 'unsub' }   # no live event subscription
  if ($s.agentStatus -eq 'error' -or (Get-PickupState $s) -eq 'missed') { return 'error' }
  if ([double]$b.subHoursLeft -lt $WarnHours) { return 'expiring' }      # Paperclip caps it at 24 h
  return 'ok'
}

function Get-PickupState($s) {
  if ($null -eq $s) { return 'unverified' }
  $binding = $s.PSObject.Properties['binding']
  if ($null -eq $binding -or $null -eq $binding.Value) { return 'unverified' }
  $pickup = $binding.Value.PSObject.Properties['missedPickup']
  if ($null -eq $pickup -or $pickup.Value -isnot [bool]) { return 'unverified' }
  if ($pickup.Value) { return 'missed' }
  return 'not-observed'
}

# A healthy transport cannot establish that an accepted job finished successfully.
function Get-AssignmentState($s) {
  if ((Get-PickupState $s) -eq 'missed') { return 'missed-pickup' }
  $b = $s.binding
  if ($b.offerAccepted -isnot [bool]) { return 'unverified' }
  if ($b.offerAccepted) {
    switch ($b.offerStatus) {
      'accepted' { return 'accepted-unfinished' }
      'settled'  { return 'settled' }
      'fenced'   { return 'fenced-after-acceptance' }
    }
  } elseif ($b.offerStatus -eq 'offered') { return 'awaiting-acceptance' }
  return 'unverified'
}

function Get-Message([string]$branch, $s) {
  switch ($branch) {
    'error' {
      if ((Get-PickupState $s) -eq 'missed') {
        return "Dot's latest offer reached the webhook but expired without acceptance. Check the hosted Dot watcher and its inbox permissions before retrying in Paperclip."
      }
      return "Dot is connected but Paperclip reports an error. Check the latest run in Paperclip before changing the connection."
    }
    'unsub' { return "Dot is signed in to Paperclip but has not subscribed to events, so it cannot get work. Send Dot exactly: `"Josh here. The current Paperclip binding ID is $($s.binding.id) (generation $($s.binding.generation), resource https://paperclip-mcp.joshsimpson.me/mcp/runner). Please subscribe that binding to paperclip.dot.mailbox_updated and confirm the event test passes.`"" }
    'expiring' { return "Dot's Paperclip event subscription runs out at $($s.binding.subExpires) (Paperclip caps it at 24 hours). Before then, send Dot exactly: `"Josh here. Please subscribe again to paperclip.dot.mailbox_updated for binding $($s.binding.id) with the same settings and confirm.`"" }
    'gone'  { return "Dot is signed out of Paperclip and needs one reconnect (only you can approve it): 1) open $PluginLink 2) tap the ... next to the account, Reconnect, Continue 3) reply 'code' to Claude for a pairing code, paste it and tap Allow agent connection." }
  }
}

# ---- PC door probe (Dot's PC tools) ----
# Without a key the door answers 401 locally and Cloudflare Access answers 401/403 on the tunnel path.
# Anything else (timeout, 404, 502) means the door or the tunnel route is down.
function Get-DoorCode([string]$url) {
  try { $r = Invoke-WebRequest -Uri $url -Method Post -UseBasicParsing -TimeoutSec 15 -MaximumRedirection 0; return [int]$r.StatusCode }
  catch { if ($_.Exception.Response) { return [int]$_.Exception.Response.StatusCode } else { return 0 } }
}
$DoorFails = Join-Path $Root 'alerts\dot-selfheal-door-fails.txt'
$codes = if ($DoorCodes) { $DoorCodes -split ',' | ForEach-Object { [int]$_ } } else {
  @((Get-DoorCode 'http://127.0.0.1:8750/pc-door/mcp'), (Get-DoorCode 'https://mail-mcp.joshsimpson.me/pc-door/mcp')) }
$doorOk = ($codes[0] -eq 401) -and ($codes[1] -in 401, 403)
$fails = if ($doorOk) { 0 } else { 1 + [int]("0" + ((Get-Content $DoorFails -ErrorAction SilentlyContinue) -join '')) }
if (-not $DryRun) { Set-Content -LiteralPath $DoorFails -Value $fails -Encoding ASCII }
Write-Log ("door local={0} tunnel={1} fails={2}" -f $codes[0], $codes[1], $fails)
$doorDown = $fails -ge 2
if ($doorDown -and -not $DryRun) {
  # One restart attempt; the task belongs to dot-agent, so this may be refused without admin.
  try { Start-ScheduledTask -TaskName 'Dot PC Door' -ErrorAction Stop; Write-Log 'door restart requested' }
  catch { Write-Log ("door restart not possible: {0}" -f $_.Exception.Message) }
}

# ---- main ----
try {
  $s = if ($StateJson) { $StateJson | ConvertFrom-Json } else { Get-DotState }
} catch {
  Write-Log ("check-failed: {0}" -f $_.Exception.Message)
  if (-not $doorDown) { exit 0 }   # an unreachable VM is Paperclip_Cloud_Watch's job; do not double-alert
  $s = [pscustomobject]@{ agentStatus = 'unknown'; patch = 1; binding = [pscustomobject]@{ status = 'ready'; ready = $true; refresh = $true; subHoursLeft = 24 } }
}
$branch = Get-Branch $s
$problems = @()
if ($branch -ne 'ok') { $problems += $branch }
if ($branch -eq 'error' -and ([double]$s.binding.subHoursLeft -lt $WarnHours)) { $problems += 'expiring' }
if ($doorDown) { $problems += 'door' }
if ($s.patch -lt 1) { $problems += 'patch' }
Write-Log ("branch={0} agent={1} binding={2} ready={3} refresh={4} subHoursLeft={5} patch={6} assignment={7}" -f $branch, $s.agentStatus, $s.binding.status, $s.binding.ready, $s.binding.refresh, $s.binding.subHoursLeft, $s.patch, (Get-AssignmentState $s))

$prev = @{}
if (Test-Path $State) { (Get-Content $State -Raw | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $prev[$_.Name] = $_.Value } }
$now = Get-Date
$next = @{}
foreach ($p in $problems) {
  $last = if ($prev[$p]) { [datetime]$prev[$p] } else { $null }
  if ($last -and ($now - $last).TotalHours -lt $RepeatHours) { $next[$p] = $prev[$p]; continue }
  $msg = if ($p -eq 'door') { "AMBER Dot's PC door is not answering (local code $($codes[0]), tunnel code $($codes[1]), $fails checks in a row), so Dot has no PC tools. Restart the 'Dot PC Door' task or reboot the PC; if it stays down, reply 'dot door' to Claude." } elseif ($p -eq 'patch') { "AMBER Paperclip lost the Dot renewal fix (PAPERCLIP_DOT_AGENT_REFRESH_PATCH_V1 missing from oauth.js), probably after an upgrade. Dot will sign out every 4 hours until it is re-applied: ask Claude to re-run /opt/paperclip/patches/ensure-dot-agent-refresh-patch.mjs --apply." } else { "AMBER " + (Get-Message $p $s) }
  if ($DryRun) { Write-Log ("would-alert {0}: {1}" -f $p, $msg); Write-Output ("[{0}] {1}" -f $p, $msg) }
  else { & $Notify $msg | Out-Null; Write-Log ("alerted {0}" -f $p) }
  $next[$p] = $now.ToString('o')
}
if (-not $DryRun) { ($next | ConvertTo-Json) | Set-Content -LiteralPath $State -Encoding UTF8 }
Write-Output ("branch={0} problems={1} pickup={2} assignment={3}" -f $branch, ($problems -join ','), (Get-PickupState $s), (Get-AssignmentState $s))
