# Opens a small box where Josh pastes a Supermemory API key for search_everywhere.
# The key is saved to Windows Credential Manager (Generic credential "HermesSecrets/SEARCH_SUPERMEMORY_KEY", this
# Windows user only). It is never shown, printed, logged or written to a file. The Codex hub reads it when searching.
# Run:  powershell -NoProfile -ExecutionPolicy Bypass -File set-supermemory-key.ps1
# After saving, the hub picks the key up on its next Supermemory search (no restart needed).
$ErrorActionPreference = 'Stop'
$Target = 'HermesSecrets/SEARCH_SUPERMEMORY_KEY'

Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type -Namespace SE -Name Cred -MemberDefinition @"
[StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
public struct CREDENTIAL { public int Flags; public int Type; public string TargetName; public string Comment;
  public System.Runtime.InteropServices.ComTypes.FILETIME LastWritten; public int CredentialBlobSize; public IntPtr CredentialBlob;
  public int Persist; public int AttributeCount; public IntPtr Attributes; public string TargetAlias; public string UserName; }
[DllImport("advapi32.dll", SetLastError=true, CharSet=CharSet.Unicode)] public static extern bool CredWrite(ref CREDENTIAL cred, int flags);
[DllImport("advapi32.dll", SetLastError=true, CharSet=CharSet.Unicode)] public static extern bool CredDelete(string target, int type, int flags);
"@

function Save-Key([string]$value) {
  $bytes = [Text.Encoding]::UTF8.GetBytes($value.Trim())
  $ptr = [Runtime.InteropServices.Marshal]::AllocHGlobal($bytes.Length)
  try {
    [Runtime.InteropServices.Marshal]::Copy($bytes, 0, $ptr, $bytes.Length)
    $c = New-Object SE.Cred+CREDENTIAL
    $c.Type = 1; $c.TargetName = $Target; $c.UserName = 'search-everywhere'; $c.Persist = 2
    $c.Comment = 'Supermemory key for search_everywhere (entered by Josh)'
    $c.CredentialBlobSize = $bytes.Length; $c.CredentialBlob = $ptr
    if (-not [SE.Cred]::CredWrite([ref]$c, 0)) { throw "Could not save (error $([Runtime.InteropServices.Marshal]::GetLastWin32Error()))" }
  } finally {
    [Runtime.InteropServices.Marshal]::FreeHGlobal($ptr)
    [Array]::Clear($bytes, 0, $bytes.Length)
  }
}

$form = New-Object Windows.Forms.Form
$form.Text = 'Supermemory key for search'
$form.Size = New-Object Drawing.Size(460, 200)
$form.StartPosition = 'CenterScreen'; $form.TopMost = $true; $form.FormBorderStyle = 'FixedDialog'; $form.MaximizeBox = $false
$label = New-Object Windows.Forms.Label
$label.Text = "Paste a Supermemory API key (read and write).`nIt is saved to Windows Credential Manager and never shown."
$label.Location = New-Object Drawing.Point(12, 12); $label.Size = New-Object Drawing.Size(420, 36)
$box = New-Object Windows.Forms.TextBox
$box.UseSystemPasswordChar = $true
$box.Location = New-Object Drawing.Point(12, 56); $box.Size = New-Object Drawing.Size(420, 24)
$save = New-Object Windows.Forms.Button; $save.Text = 'Save'; $save.Location = New-Object Drawing.Point(196, 100); $save.DialogResult = 'OK'
$remove = New-Object Windows.Forms.Button; $remove.Text = 'Remove key'; $remove.Location = New-Object Drawing.Point(276, 100); $remove.DialogResult = 'Abort'
$cancel = New-Object Windows.Forms.Button; $cancel.Text = 'Cancel'; $cancel.Location = New-Object Drawing.Point(356, 100); $cancel.DialogResult = 'Cancel'
$form.Controls.AddRange(@($label, $box, $save, $remove, $cancel))
$form.AcceptButton = $save; $form.CancelButton = $cancel

$result = $form.ShowDialog()
$value = $box.Text
$box.Text = ''
switch ($result) {
  'OK' {
    if ([string]::IsNullOrWhiteSpace($value)) { Write-Output 'No key entered; nothing changed.'; break }
    Save-Key $value
    Write-Output 'Saved. search_everywhere will use it on the next Supermemory search.'
  }
  'Abort' {
    if ([SE.Cred]::CredDelete($Target, 1, 0)) {
      Write-Output 'Removed.'
    } else {
      $errorCode = [Runtime.InteropServices.Marshal]::GetLastWin32Error()
      if ($errorCode -eq 1168) { Write-Output 'No saved key to remove.' }
      else { throw "Could not remove the key (error $errorCode); it may still be saved." }
    }
  }
  default { Write-Output 'Cancelled; nothing changed.' }
}
$value = $null
