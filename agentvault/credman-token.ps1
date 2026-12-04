# Windows Credential Manager helper for agentvault's service-account token. The value is never printed:
#   -Action Status  : prints "present"/"absent" and the length only.
#   -Action Store   : stores the token (from -FromUserEnv, which reads the OP_SERVICE_ACCOUNT_TOKEN user environment
#                     variable, or from a hidden prompt). It never echoes the value.
#   -Action Remove  : deletes the credential.
#   -Action Read    : writes the raw value to stdout. Only launch-agentvault.mjs calls this, with stdout piped into
#                     its own memory. Never run it on a console or into a file.
# The credential is a Generic credential, target "agentvault/OP_SERVICE_ACCOUNT_TOKEN", stored for this Windows user
# on this PC only (CRED_PERSIST_LOCAL_MACHINE, protected by DPAPI). Exit code 3 from Read means "not found".
param(
  [Parameter(Mandatory = $true)][ValidateSet('Read', 'Status', 'Store', 'Remove')][string]$Action,
  [switch]$FromUserEnv
)
$ErrorActionPreference = 'Stop'
$Target = 'agentvault/OP_SERVICE_ACCOUNT_TOKEN'

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class AgentvaultCred {
  [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
  struct CREDENTIAL {
    public uint Flags; public uint Type; public string TargetName; public string Comment;
    public System.Runtime.InteropServices.ComTypes.FILETIME LastWritten;
    public uint CredentialBlobSize; public IntPtr CredentialBlob; public uint Persist;
    public uint AttributeCount; public IntPtr Attributes; public string TargetAlias; public string UserName;
  }
  [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool CredReadW(string target, uint type, uint flags, out IntPtr cred);
  [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool CredWriteW(ref CREDENTIAL cred, uint flags);
  [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool CredDeleteW(string target, uint type, uint flags);
  [DllImport("advapi32.dll")] static extern void CredFree(IntPtr cred);
  public static byte[] Read(string target) {
    IntPtr p;
    if (!CredReadW(target, 1, 0, out p)) {
      int e = Marshal.GetLastWin32Error();
      if (e == 1168) return null; // ERROR_NOT_FOUND
      throw new System.ComponentModel.Win32Exception(e);
    }
    try {
      CREDENTIAL c = (CREDENTIAL)Marshal.PtrToStructure(p, typeof(CREDENTIAL));
      byte[] b = new byte[c.CredentialBlobSize];
      if (b.Length > 0) Marshal.Copy(c.CredentialBlob, b, 0, b.Length);
      return b;
    } finally { CredFree(p); }
  }
  public static void Write(string target, string user, byte[] blob) {
    CREDENTIAL c = new CREDENTIAL();
    c.Type = 1; c.TargetName = target; c.UserName = user; c.Persist = 2; // CRED_TYPE_GENERIC, CRED_PERSIST_LOCAL_MACHINE
    c.Comment = "agentvault service-account token (read only by agentvault/launch-agentvault.mjs)";
    c.CredentialBlobSize = (uint)blob.Length;
    IntPtr mem = Marshal.AllocHGlobal(blob.Length);
    try {
      Marshal.Copy(blob, 0, mem, blob.Length);
      c.CredentialBlob = mem;
      if (!CredWriteW(ref c, 0)) throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
    } finally { Marshal.FreeHGlobal(mem); }
  }
  public static bool Delete(string target) {
    if (CredDeleteW(target, 1, 0)) return true;
    int e = Marshal.GetLastWin32Error();
    if (e == 1168) return false;
    throw new System.ComponentModel.Win32Exception(e);
  }
}
'@

function Get-Token {
  $b = [AgentvaultCred]::Read($Target)
  if ($null -eq $b -or $b.Length -eq 0) { return $null }
  return [Text.Encoding]::Unicode.GetString($b)
}

switch ($Action) {
  'Read' {
    $t = Get-Token
    if ($null -eq $t) { exit 3 }
    [Console]::Out.Write($t)
  }
  'Status' {
    $t = Get-Token
    if ($null -eq $t) { 'absent' } else { "present length=$($t.Length)" }
  }
  'Store' {
    if ($FromUserEnv) { $plain = [Environment]::GetEnvironmentVariable('OP_SERVICE_ACCOUNT_TOKEN', 'User') }
    else {
      $sec = Read-Host -AsSecureString 'Service account token'
      $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
      try { $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
    }
    if ([string]::IsNullOrWhiteSpace($plain)) { Write-Error 'No token to store.'; exit 2 }
    $plain = $plain.Trim()
    if ($plain -notmatch '^ops_[A-Za-z0-9+/=_.-]{20,}$') { Write-Error 'The value is not a service account token; nothing stored.'; exit 2 }
    [AgentvaultCred]::Write($Target, 'agentvault', [Text.Encoding]::Unicode.GetBytes($plain))
    "stored length=$($plain.Length)"
  }
  'Remove' { if ([AgentvaultCred]::Delete($Target)) { 'removed' } else { 'absent' } }
}
