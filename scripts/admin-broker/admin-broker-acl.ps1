# Admin helper: the extra rights Josh's account gets on the broker's state folders (install-admin-broker.ps1 step 3).
# Kept in its own file so test-admin-broker-acl.ps1 can check them on a real NTFS folder. Dot-source it; it changes
# nothing by itself.
function Add-RequesterRules {
  param([Security.AccessControl.DirectorySecurity]$Acl, $Identity, [string]$Name)
  $rule = { param($rights, $inherit, $propagate) New-Object Security.AccessControl.FileSystemAccessRule($Identity, $rights, $inherit, $propagate, 'Allow') }
  switch ($Name) {
    'requests' {
      # Create-only (#313 post-merge review; Josh, 14 Dec 2026: "Yes to all recommendations"). The folder lets Josh's
      # account add a new file; files inheriting these rights may only be read or appended to (the user-events log), not
      # rewritten, renamed or deleted. NTFS gives a handle that creates a new file the access it asked for, so
      # createRequest's one write (flag 'wx') still works. This raises the bar but does not stop a swap: a file made
      # elsewhere as Josh and moved, renamed or hard-linked in keeps its own ACL (Josh's full control), and a creator
      # can keep writing through its open handle (#381 review). What guarantees the approved request is the one that
      # runs is the hash binding in admin-core.mjs: each approval records the request file's sha256 as shown and the
      # broker re-hashes the file before running.
      $Acl.AddAccessRule((& $rule 'CreateFiles, ReadAndExecute' 'None' 'None'))
      $Acl.AddAccessRule((& $rule 'AppendData, WriteAttributes, WriteExtendedAttributes, ReadAndExecute' 'ObjectInherit' 'InheritOnly'))
    }
    'approvals' {
      # Unchanged: approve-in-chat writes (and on a later yes rewrites) the approval file; the broker re-checks the
      # command hash and the request file's sha256 recorded in the approval against the request as it is then.
      $Acl.AddAccessRule((& $rule 'Modify' 'ContainerInherit,ObjectInherit' 'InheritOnly'))
      $Acl.AddAccessRule((& $rule 'CreateFiles, AppendData, ReadAndExecute' 'None' 'None'))
    }
    'denials' {
      # Add-only: create a refusal marker, never delete or rewrite one.
      $Acl.AddAccessRule((& $rule 'CreateFiles, ReadAndExecute' 'None' 'None'))
    }
  }
}
