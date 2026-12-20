import assert from 'node:assert/strict';
import test from 'node:test';
import { checkDriveWriteGuard, isOneDrivePath } from './drive-write-guard.mjs';

const cleanEnv = { ...process.env };
delete cleanEnv.AGY_ACCOUNT;

const check = (payload, env = cleanEnv) => checkDriveWriteGuard(payload, { env });

test('isOneDrivePath matches OneDrive path segments and avoids unrelated filenames', () => {
  for (const p of [
    'C:\\Users\\joshs\\OneDrive\\report.md',
    'C:/Users/joshs/OneDrive - Personal/notes.txt',
    'C:\\Users\\joshs\\OneDrive - Department of Health\\draft.docx',
    '~/OneDrive/test.md',
    '%OneDrive%\\out.txt',
    '$env:OneDriveCommercial\\out.txt',
    '/mnt/c/Users/joshs/OneDrive/out.txt',
    'OneDrive\\foo.txt',
  ]) {
    assert.equal(isOneDrivePath(p), true, `expected OneDrive match: ${p}`);
  }
  assert.equal(isOneDrivePath('notes.txt', 'C:\\Users\\joshs\\OneDrive\\Sub'), true);
  assert.equal(isOneDrivePath('leak.txt', '/home/josh/OneDrive'), true);
  assert.equal(isOneDrivePath('ok.txt', '/home/josh/repo'), false);
  for (const p of [
    'G:\\My Drive\\AI-Agent-Storage\\Agent-Artifacts\\onedrive-audit.md',
    'D:\\Repos\\ai-rules\\drive-write-guard.mjs',
    'D:\\Worktrees\\ai-rules\\OneDriveNotes.txt',
    'C:\\Users\\joshs\\AppData\\Local\\hermes\\pc-control\\check-onedrive-sync.ps1',
  ]) {
    assert.equal(isOneDrivePath(p), false, `unexpected OneDrive match: ${p}`);
  }
});

test('Rule 1a: file write/edit/patch tools targeting OneDrive are blocked across dialects', () => {
  const blockedPayloads = [
    { tool_name: 'Write', tool_input: { file_path: 'C:\\Users\\joshs\\OneDrive\\a.md', content: 'x' } },
    { tool_name: 'Edit', tool_input: { file_path: 'C:/Users/joshs/OneDrive - Personal/a.md', old_string: 'a', new_string: 'b' } },
    { tool_name: 'MultiEdit', tool_input: { file_path: '~/OneDrive/a.md', edits: [] } },
    { toolCall: { name: 'write_file', args: { TargetFile: 'C:\\Users\\joshs\\OneDrive\\out.txt' } } },
    { toolCall: { name: 'edit_file', args: { Path: 'C:\\Users\\joshs\\OneDrive\\out.txt' } } },
    { toolCall: { name: 'write_to_file', args: { TargetFile: '%OneDrive%\\out.txt', CodeContent: 'hi' } } },
    { toolCall: { name: 'replace_file_content', args: { TargetFile: 'C:/Users/joshs/OneDrive/doc.md' } } },
    { toolCall: { name: 'multi_replace_file_content', args: { TargetFile: 'C:/Users/joshs/OneDrive/doc.md' } } },
    { tool_name: 'write_file', tool_input: { path: 'sub/out.txt' }, cwd: 'C:\\Users\\joshs\\OneDrive' },
    { tool_name: 'apply_patch', tool_input: { patch: '*** Begin Patch\n*** Update File: C:/Users/joshs/OneDrive/x.txt\n+hi\n*** End Patch' } },
    { tool_name: 'copy_file', tool_input: { source: 'D:\\Temp\\a.txt', destination: 'C:\\Users\\joshs\\OneDrive\\a.txt' } },
    { tool_name: 'move_file', tool_input: { source: 'C:\\Users\\joshs\\OneDrive\\a.txt', destination: 'D:\\Temp\\a.txt' } },
    { tool_name: 'delete_file', tool_input: { path: 'C:\\Users\\joshs\\OneDrive\\a.txt' } },
    { tool_name: 'mcp__Windows-MCP__FileSystem', tool_input: { mode: 'write', path: 'C:\\Users\\joshs\\OneDrive\\x.txt' } },
  ];
  for (const p of blockedPayloads) {
    const res = check(p);
    assert.equal(res?.decision, 'deny', `expected deny for ${JSON.stringify(p)}`);
    assert.equal(res?.category, 'onedrive_write');
    assert.match(res?.reason ?? '', /drive-store|G:\\My Drive\\AI-Agent-Storage/);
  }

  for (const ok of [
    { toolCall: { name: 'write_to_file', args: { TargetFile: 'G:\\My Drive\\AI-Agent-Storage\\Agent-Artifacts\\onedrive-report.md' } } },
    { tool_name: 'Write', tool_input: { file_path: 'D:\\Worktrees\\ai-rules\\drive-write-guard.mjs' } },
    { tool_name: 'copy_file', tool_input: { source: 'C:\\Users\\joshs\\OneDrive\\doc.pdf', destination: 'G:\\My Drive\\AI-Agent-Storage\\Inbox\\doc.pdf' } },
    { tool_name: 'mcp__Windows-MCP__FileSystem', tool_input: { mode: 'read', path: 'C:\\Users\\joshs\\OneDrive\\doc.txt' } },
    { tool_name: 'mcp__Windows-MCP__FileSystem', tool_input: { mode: 'list', path: 'C:\\Users\\joshs\\OneDrive' } },
  ]) {
    assert.equal(check(ok), null, `expected allow for ${JSON.stringify(ok)}`);
  }
});

test('Rule 1b: shell OneDrive writes blocked while read-only inspection and approved scripts pass', () => {
  for (const cmd of [
    'echo hi > "C:\\Users\\joshs\\OneDrive\\test.txt"',
    'echo hi >> ~/OneDrive/test.txt',
    'Set-Content -Path "C:\\Users\\joshs\\OneDrive\\test.txt" -Value "hi"',
    'echo hi | Out-File "C:\\Users\\joshs\\OneDrive - Personal\\test.txt"',
    'New-Item -ItemType File "C:\\Users\\joshs\\OneDrive\\new.txt"',
    'Copy-Item D:\\Temp\\a.txt "C:\\Users\\joshs\\OneDrive\\a.txt"',
    'robocopy D:\\Temp "C:\\Users\\joshs\\OneDrive\\Mirror" /E',
    'Move-Item "C:\\Users\\joshs\\OneDrive\\a.txt" D:\\Temp\\a.txt',
    'Remove-Item "C:\\Users\\joshs\\OneDrive\\a.txt"',
    'cp D:/Temp/a.txt /mnt/c/Users/joshs/OneDrive/a.txt',
    'mv /mnt/c/Users/joshs/OneDrive/a.txt /tmp/a.txt',
    'rm -f ~/OneDrive/a.txt',
    'curl -s https://example.com -o "C:\\Users\\joshs\\OneDrive\\out.html"',
    'drive-store get doc --out "C:\\Users\\joshs\\OneDrive\\doc.md"',
    'cd "C:\\Users\\joshs\\OneDrive" && echo hi > leaked.txt',
    'f="C:\\Users\\joshs\\OneDrive\\var.txt"; echo hi > "$f"',
    'Set-Content "C:\\Users\\joshs\\O`neDrive\\obf.txt" "hi"',
    'python -c "open(\'C:/Users/joshs/OneDrive/py.txt\', \'w\').write(\'x\')"',
    '[IO.File]::WriteAllText("C:\\Users\\joshs\\OneDrive\\net.txt", "x")',
  ]) {
    const res = check({ tool_name: 'Bash', tool_input: { command: cmd } });
    assert.equal(res?.decision, 'deny', `expected shell OneDrive block: ${cmd}`);
    assert.equal(res?.category, 'onedrive_write');
  }

  for (const cmd of [
    'Get-ChildItem "C:\\Users\\joshs\\OneDrive"',
    'Test-Path "C:\\Users\\joshs\\OneDrive\\Documents"',
    'Select-String -Pattern "foo" "C:\\Users\\joshs\\OneDrive\\*.txt"',
    'dir "C:\\Users\\joshs\\OneDrive"',
    'ls ~/OneDrive',
    'Get-Content "C:\\Users\\joshs\\OneDrive\\readme.txt"',
    'Copy-Item "C:\\Users\\joshs\\OneDrive\\readme.txt" "D:\\Temp\\readme.txt"',
    'powershell -NoProfile -ExecutionPolicy Bypass -File "C:\\Users\\joshs\\AppData\\Local\\hermes\\pc-control\\check-onedrive-sync.ps1"',
    '& "C:\\Users\\joshs\\AppData\\Local\\hermes\\pc-control\\check-onedrive-sync.ps1"',
    'bash D:\\Repos\\Ward-Flow\\scripts\\ward-flow-offsite-backup-v3.sh',
    './ward-flow-offsite-backup-v3.sh',
    'rg -n "OneDrive" D:\\Worktrees\\ai-rules\\drive-write-guard.mjs',
    'Set-Content -Path D:\\Temp\\notes.txt -Value "OneDrive"',
    'git commit -m "block OneDrive writes"',
    'python -c "import os; print(os.listdir(\'C:/Users/joshs/OneDrive\'))"',
  ]) {
    assert.equal(check({ tool_name: 'Bash', tool_input: { command: cmd } }), null, `expected allow: ${cmd}`);
  }

  // call_mcp_tool wrapping Windows-MCP PowerShell/Shell with command inside Arguments
  for (const mcpShellPayload of [
    { toolCall: { name: 'call_mcp_tool', args: { ServerName: 'Windows-MCP', ToolName: 'PowerShell', Arguments: { command: 'Set-Content C:\\Users\\joshs\\OneDrive\\x.txt hi' } } } },
    { toolCall: { name: 'call_mcp_tool', args: { ServerName: 'Windows-MCP', ToolName: 'Shell', Arguments: JSON.stringify({ command: 'gdocs create --title "bad"' }) } } },
  ]) {
    const res = check(mcpShellPayload);
    assert.equal(res?.decision, 'deny', `expected deny for call_mcp_tool Arguments.command: ${JSON.stringify(mcpShellPayload)}`);
  }
  assert.equal(check({ toolCall: { name: 'call_mcp_tool', args: { ServerName: 'Windows-MCP', ToolName: 'PowerShell', Arguments: { command: 'Get-ChildItem C:\\Users\\joshs\\OneDrive' } } } }), null);

  // POSIX cwd relative redirect and relative inline-code writes into OneDrive
  const posixRedirect = check({ tool_name: 'Bash', tool_input: { command: 'echo hi > leak.txt' }, cwd: '/home/josh/OneDrive' });
  assert.equal(posixRedirect?.decision, 'deny');
  assert.equal(posixRedirect?.category, 'onedrive_write');
  assert.equal(check({ tool_name: 'Bash', tool_input: { command: 'echo hi > ok.txt' }, cwd: '/home/josh/repo' }), null);
  assert.equal(check({ tool_name: 'Bash', tool_input: { command: 'python -c "from pathlib import Path; Path(\'report.txt\').write_text(\'x\')"' }, cwd: '/home/josh/OneDrive' })?.decision, 'deny');
  assert.equal(check({ tool_name: 'Bash', tool_input: { command: 'python -c "open(\'/tmp/ok.txt\', \'w\').write(\'x\')"' }, cwd: '/home/josh/OneDrive' }), null);
  assert.equal(check({ tool_name: 'Bash', tool_input: { command: "bash -lc 'echo hi > /home/josh/OneDrive/report.txt'" } })?.decision, 'deny');
  assert.equal(check({ tool_name: 'Bash', tool_input: { command: "bash -ic 'gdocs create --title bad'" } })?.decision, 'deny');
});

test('Rule 1c: Composio MCP and CLI OneDrive mutating actions blocked; GET/LIST/SEARCH allowed', () => {
  for (const p of [
    {
      toolCall: {
        name: 'call_mcp_tool',
        args: {
          ServerName: 'composio',
          ToolName: 'COMPOSIO_MULTI_EXECUTE_TOOL',
          Arguments: { tools: [{ tool_slug: 'ONE_DRIVE_UPLOAD_FILE', arguments: { path: '/x' } }] },
        },
      },
    },
    { tool_name: 'mcp__composio__COMPOSIO_EXECUTE_TOOL', tool_input: { tool_slug: 'ONEDRIVE_CREATE_FOLDER', name: 'x' } },
    { tool_name: 'mcp__composio__ONE_DRIVE_DELETE_ITEM', tool_input: { item_id: '1' } },
    { tool_name: 'mcp__composio__ONE_DRIVE_MOVE_ITEM', tool_input: { item_id: '1' } },
    { tool_name: 'mcp__composio__ONE_DRIVE_COPY_ITEM', tool_input: { item_id: '1' } },
    { tool_name: 'mcp__composio__ONE_DRIVE_WRITE_FILE', tool_input: { item_id: '1' } },
    { tool_name: 'mcp__composio__ONE_DRIVE_UPDATE_ITEM', tool_input: { item_id: '1' } },
    { tool_name: 'mcp__composio__ONE_DRIVE_PUT_CONTENT', tool_input: { item_id: '1' } },
    { tool_name: 'mcp_composio_ONE_DRIVE_CREATE_FILE', tool_input: { name: 'x' } },
    { tool_name: 'mcp__one_drive__upload_file', tool_input: { name: 'x' } },
    { tool_name: 'Bash', tool_input: { command: 'composio execute ONE_DRIVE_UPLOAD_FILE -d "{}"' } },
  ]) {
    const res = check(p);
    assert.equal(res?.decision, 'deny', `expected deny for Composio OneDrive write: ${JSON.stringify(p)}`);
    assert.equal(res?.category, 'onedrive_write');
  }

  for (const ok of [
    {
      toolCall: {
        name: 'call_mcp_tool',
        args: {
          ServerName: 'composio',
          ToolName: 'COMPOSIO_MULTI_EXECUTE_TOOL',
          Arguments: { tools: [{ tool_slug: 'ONE_DRIVE_LIST_ITEMS', arguments: {} }] },
        },
      },
    },
    { tool_name: 'mcp__composio__COMPOSIO_EXECUTE_TOOL', tool_input: { tool_slug: 'ONE_DRIVE_GET_ITEM', item_id: '1' } },
    { tool_name: 'mcp__composio__COMPOSIO_EXECUTE_TOOL', tool_input: { tool_slug: 'ONEDRIVE_SEARCH_ITEMS', q: 'notes' } },
    { tool_name: 'mcp__composio__COMPOSIO_EXECUTE_TOOL', tool_input: { tool_slug: 'GOOGLEDRIVE_UPLOAD_FILE', file_to_upload: 'a.txt' } },
    { tool_name: 'Bash', tool_input: { command: 'composio execute ONE_DRIVE_SEARCH_ITEMS -d "{}"' } },
    { tool_name: 'Bash', tool_input: { command: 'rg "ONE_DRIVE_UPLOAD_FILE" drive-write-guard.mjs' } },
  ]) {
    assert.equal(check(ok), null, `expected allow for read-only/GoogleDrive Composio: ${JSON.stringify(ok)}`);
  }
});

test('Rule 2: examinedlearning@gmail.com Drive/Docs/Sheets/Slides write protection', () => {
  // Rule 2a: explicit AGY_ACCOUNT=examinedlearning@gmail.com
  for (const cmd of [
    'AGY_ACCOUNT=examinedlearning@gmail.com gdrive upload notes.txt --parent 123',
    'AGY_ACCOUNT=examinedlearning@gmail.com gdrive create --name foo',
    'AGY_ACCOUNT=examinedlearning@gmail.com gdrive delete 123',
    'AGY_ACCOUNT=examinedlearning@gmail.com gdrive trash 123',
    'AGY_ACCOUNT=examinedlearning@gmail.com gdrive move 123 --parent 456',
    'AGY_ACCOUNT=examinedlearning@gmail.com gdrive copy 123',
    'AGY_ACCOUNT=examinedlearning@gmail.com gdrive mkdir foo',
    'AGY_ACCOUNT=examinedlearning@gmail.com gdrive share 123 --email a@b.com',
    'export AGY_ACCOUNT=examinedlearning@gmail.com; gdocs create --title "bad"',
    '$env:AGY_ACCOUNT="examinedlearning@gmail.com"; gsheets append 123 A1',
    'AGY_ACCOUNT=examinedlearning@gmail.com gslides replace 123 --text hi',
    'env AGY_ACCOUNT=examinedlearning@gmail.com gdrive update 123',
    'gdrive --account examinedlearning@gmail.com write 123',
  ]) {
    const res = check({ tool_name: 'Bash', tool_input: { command: cmd } });
    assert.equal(res?.decision, 'deny', `expected deny for examinedlearning mutation: ${cmd}`);
    assert.equal(res?.category, 'examinedlearning_drive_write');
  }

  // Rule 2a allows approved 30 TB Colab folder or --colab-30tb and read-only actions
  for (const cmd of [
    'AGY_ACCOUNT=examinedlearning@gmail.com gdrive upload model.gguf --parent 1NkQRZMaNstGn7fkrolecpqp0IGy9kqLf',
    'AGY_ACCOUNT=examinedlearning@gmail.com gdrive mkdir datasets --parent 1NkQRZMaNstGn7fkrolecpqp0IGy9kqLf',
    'AGY_ACCOUNT=examinedlearning@gmail.com gdrive upload big.bin --colab-30tb',
    'AGY_ACCOUNT=examinedlearning@gmail.com gdrive readonly list',
    'AGY_ACCOUNT=examinedlearning@gmail.com gdrive list',
    'AGY_ACCOUNT=examinedlearning@gmail.com gdocs readonly get 123',
  ]) {
    assert.equal(check({ tool_name: 'Bash', tool_input: { command: cmd } }), null, `expected allow: ${cmd}`);
  }

  // Rule 2b: direct mutating gdocs/gsheets/gslides without AGY_ACCOUNT= and without gws-stoicable
  for (const cmd of [
    'gdocs create --title "Unpinned"',
    'gdocs mutate 123 --insert "hi"',
    'gdocs write 123 "hello"',
    'gdocs append 123 "more"',
    'gdocs insert 123 "text"',
    'gdocs replace 123 "a" "b"',
    'gsheets update 123 A1:B2 --values "[[1,2]]"',
    'gsheets append 123 A1 --values "[[1]]"',
    'gsheets create --title "Sheet"',
    'gslides create --title "Deck"',
    'gslides replace 123 --find a --replace b',
    'gslides delete 123',
    'bash -c "gdocs create --title nested"',
    'powershell -Command "gsheets update 123 A1"',
    'C:\\Users\\joshs\\Tools\\bin\\gdocs.cmd create --title "FullPath"',
  ]) {
    const res = check({ tool_name: 'Bash', tool_input: { command: cmd } });
    assert.equal(res?.decision, 'deny', `expected deny for unpinned direct ${cmd}`);
    assert.equal(res?.category, 'examinedlearning_drive_write');
    assert.match(res?.reason ?? '', /gws-stoicable/);
  }

  // Rule 2b allows readonly, --help, -h, --version, -DryRun, gws-stoicable, explicit stoicable/account-2, and bare gdrive
  for (const cmd of [
    'gdocs readonly get 123',
    'gsheets readonly info 123',
    'gslides readonly get 123',
    'gdocs --help',
    'gsheets -h',
    'gslides --version',
    'gdocs create --title "x" -DryRun',
    'gws-stoicable gdocs create --title "Pinned"',
    'gws-stoicable.ps1 -Tool gsheets append 123 A1',
    '& "C:\\Users\\joshs\\AppData\\Local\\hermes\\pc-control\\gws-stoicable.ps1" -Tool gslides create --title "Deck"',
    'AGY_ACCOUNT=josh@stoicable.com gdocs create --title "Stoicable"',
    'AGY_ACCOUNT=josh@stoicable.com gslides update 123',
    'AGY_ACCOUNT=account-2 gsheets append 123 A1',
    '$env:AGY_ACCOUNT="account-2"; gsheets create --title "Sheet"',
    'gdrive upload artifact.md --parent 18W7Y9Yic7ABL1eLZHYr11LuU1GG0Bxu1',
    'rg -n "gdocs create" drive-write-guard.mjs',
    'git commit -m "block direct gdocs create without AGY_ACCOUNT"',
  ]) {
    assert.equal(check({ tool_name: 'Bash', tool_input: { command: cmd } }), null, `expected allow: ${cmd}`);
  }

  // Inherited AGY_ACCOUNT from process/session env is honored
  assert.equal(check({ tool_name: 'Bash', tool_input: { command: 'gdocs create --title safe' } }, { ...cleanEnv, AGY_ACCOUNT: 'josh@stoicable.com' }), null);
  assert.equal(check({ tool_name: 'Bash', tool_input: { command: 'gsheets append 123 A1' } }, { ...cleanEnv, AGY_ACCOUNT: 'account-2' }), null);
  assert.equal(check({ tool_name: 'Bash', tool_input: { command: 'gdocs create --title bad' } }, { ...cleanEnv, AGY_ACCOUNT: 'examinedlearning@gmail.com' })?.decision, 'deny');
  assert.equal(check({ tool_name: 'Bash', tool_input: { command: 'unset AGY_ACCOUNT; gdocs create --title bad' } }, { ...cleanEnv, AGY_ACCOUNT: 'josh@stoicable.com' })?.decision, 'deny');
});

test('Rule 1b/inline: stdin heredoc/herestring/pipe inspection & copy-source vs dest distinction', () => {
  // Heredoc / here-string / piped stdin into interpreters and shells -> BLOCK
  for (const cmd of [
    "python <<'PY'\nopen('/home/josh/OneDrive/report.txt', 'w').write('x')\nPY",
    "python3 - <<EOF\nfrom pathlib import Path\nPath('C:/Users/joshs/OneDrive/out.txt').write_text('x')\nEOF",
    "cd /home/josh/OneDrive\npython <<'PY'\nfrom pathlib import Path\nPath('report.txt').write_text('x')\nPY",
    "cat <<'PY' | python3\nopen('/home/josh/OneDrive/piped.txt', 'w').write('x')\nPY",
    "node <<'JS'\nconst fs = require('fs');\nfs.writeFileSync('/home/josh/OneDrive/out.txt', 'hi');\nJS",
    "bash <<'SH'\nrm /home/josh/OneDrive/report.txt\nSH",
    "bash <<'SH'\ngdocs create --title 'HeredocUnpinned'\nSH",
    "python3 <<< \"open('/home/josh/OneDrive/report.txt', 'w').write('x')\"",
    "echo \"open('/home/josh/OneDrive/report.txt', 'w').write('x')\" | python3",
    "@'\nopen('C:/Users/joshs/OneDrive/report.txt', 'w').write('x')\n'@ | python",
  ]) {
    const res = check({ tool_name: 'Bash', tool_input: { command: cmd } });
    assert.equal(res?.decision, 'deny', `expected deny for stdin execution: ${cmd}`);
  }

  // Inline code copying OUT of OneDrive to Google Drive (source-only read) -> ALLOW
  for (const cmd of [
    "python -c \"import shutil; shutil.copyfile('C:/Users/joshs/OneDrive/report.txt', 'G:/My Drive/AI-Agent-Storage/report.txt')\"",
    "python -c \"import shutil; shutil.copy2('/home/josh/OneDrive/a.txt', '/tmp/a.txt')\"",
    "node -e \"const fs = require('fs'); fs.copyFileSync('C:/Users/joshs/OneDrive/a.txt', 'G:/My Drive/AI-Agent-Storage/a.txt')\"",
    "python -c \"data = open('C:/Users/joshs/OneDrive/a.txt', 'r').read(); open('G:/My Drive/AI-Agent-Storage/a.txt', 'w').write(data)\"",
    "python -c \"from pathlib import Path; txt = Path('C:/Users/joshs/OneDrive/a.txt').read_text(); Path('G:/My Drive/AI-Agent-Storage/a.txt').write_text(txt)\"",
    "python -c \"print(open('C:/Users/joshs/OneDrive/a.txt', encoding='utf-8').read())\"",
    "python -c \"from pathlib import Path; print(Path('C:/Users/joshs/OneDrive/a.txt').read_text().replace('OneDrive', 'Drive'))\"",
    "python <<'PY'\nimport shutil\nshutil.copyfile('C:/Users/joshs/OneDrive/report.txt', 'G:/My Drive/AI-Agent-Storage/report.txt')\nPY",
    "cat <<'EOF' > /tmp/notes.txt\nRemember not to write to OneDrive\nEOF",
    "python helper.py <<'EOF'\nOneDrive status report\nEOF",
  ]) {
    assert.equal(check({ tool_name: 'Bash', tool_input: { command: cmd } }), null, `expected allow: ${cmd}`);
  }

  // Inline copy TO OneDrive, move FROM OneDrive, or dynamic target with OneDrive -> BLOCK
  for (const cmd of [
    "python -c \"import shutil; shutil.copyfile('G:/My Drive/AI-Agent-Storage/report.txt', 'C:/Users/joshs/OneDrive/report.txt')\"",
    "python -c \"import os, shutil; shutil.copyfile(os.path.join('/tmp', 'src.txt'), 'C:/Users/joshs/OneDrive/report.txt')\"",
    "python -c \"import os; open(os.path.join('/home/josh/OneDrive', 'doc.md'), 'w').write('x')\"",
    "python -c \"import shutil; shutil.move('C:/Users/joshs/OneDrive/report.txt', 'G:/My Drive/AI-Agent-Storage/report.txt')\"",
    "node -e \"const fs = require('fs'); fs.copyFileSync('G:/My Drive/a.txt', 'C:/Users/joshs/OneDrive/a.txt')\"",
    "node -e \"const fs = require('fs'); fs.renameSync('C:/Users/joshs/OneDrive/a.txt', 'G:/My Drive/a.txt')\"",
    "node -e \"require('fs').promises.unlink('/home/josh/OneDrive/report.txt')\"",
    "node -e \"require('fs').openSync('/home/josh/OneDrive/a.txt', 'w')\"",
    "node -e \"require('fs').open('/home/josh/OneDrive/a.txt', 'w', () => {})\"",
    "node -e \"require('fs').promises.open('/home/josh/OneDrive/a.txt', 'w')\"",
    "python -c \"import io; print(open('/tmp/safe.txt').read()); io.open('/home/josh/OneDrive/a.txt', 'w').write('x')\"",
    "python -c \"print(open('/tmp/safe.txt').read()); custom_writer('/home/josh/OneDrive/a.txt').write('x')\"",
    "node -e \"require('fs').promises.rm('/home/josh/OneDrive/tmp', { recursive: true })\"",
    "node -e \"require('fs').promises.mkdir('/home/josh/OneDrive/newdir')\"",
    "node -e \"require('fs').promises.rename('/home/josh/OneDrive/a.txt', '/tmp/a.txt')\"",
    "python -c \"import os; os.mkdir('/home/josh/OneDrive/newdir')\"",
    "python -c \"import os; os.makedirs('/home/josh/OneDrive/a/b', exist_ok=True)\"",
    "python -c \"from pathlib import Path; Path('/home/josh/OneDrive/newdir').mkdir()\"",
    "python -c \"from pathlib import Path; Path('/home/josh/OneDrive/touched.txt').touch()\"",
    "python -c \"m = 'w'; open('/home/josh/OneDrive/a.txt', m).write('x')\"",
    "python -c \"p = 'C:/Users/joshs/OneDrive/a.txt'; open(p, 'w').write('x')\"",
  ]) {
    const res = check({ tool_name: 'Bash', tool_input: { command: cmd } });
    assert.equal(res?.decision, 'deny', `expected deny: ${cmd}`);
    assert.equal(res?.category, 'onedrive_write');
  }

  // Relative copy OUT of OneDrive from OneDrive cwd -> ALLOW; relative copy INTO OneDrive cwd -> BLOCK
  assert.equal(
    check({ tool_name: 'Bash', cwd: '/home/josh/OneDrive', tool_input: { command: "python -c \"import shutil; shutil.copyfile('report.txt', '/tmp/report.txt')\"" } }),
    null,
  );
  assert.equal(
    check({ tool_name: 'Bash', cwd: '/home/josh/OneDrive', tool_input: { command: "python -c \"import shutil; shutil.copyfile('/tmp/report.txt', 'report.txt')\"" } })?.decision,
    'deny',
  );

  // Multifunction editor read-only view vs mutating commands
  assert.equal(check({ tool_name: 'str_replace_editor', tool_input: { command: 'view', path: 'C:/Users/joshs/OneDrive/notes.txt' } }), null);
  assert.equal(check({ tool_name: 'str_replace_based_edit_tool', tool_input: { command: 'view', path: 'C:/Users/joshs/OneDrive/notes.txt' } }), null);
  assert.equal(check({ tool_name: 'str_replace_editor', tool_input: { command: 'str_replace', path: 'C:/Users/joshs/OneDrive/notes.txt' } })?.decision, 'deny');
  assert.equal(check({ tool_name: 'str_replace_editor', tool_input: { command: 'create', path: 'C:/Users/joshs/OneDrive/notes.txt' } })?.decision, 'deny');

  // Implicit download destinations against OneDrive cwd
  assert.equal(check({ tool_name: 'Bash', cwd: '/home/josh/OneDrive', tool_input: { command: 'curl --remote-name https://example.com/report.txt' } })?.decision, 'deny');
  assert.equal(check({ tool_name: 'Bash', cwd: '/home/josh/OneDrive', tool_input: { command: 'curl -sSLO https://example.com/report.txt' } })?.decision, 'deny');
  assert.equal(check({ tool_name: 'Bash', cwd: '/tmp', tool_input: { command: 'curl -O --output-dir /home/josh/OneDrive https://example.com/report.txt' } })?.decision, 'deny');
  assert.equal(check({ tool_name: 'Bash', cwd: '/home/josh/OneDrive', tool_input: { command: 'wget https://example.com/report.txt' } })?.decision, 'deny');
  assert.equal(check({ tool_name: 'Bash', cwd: '/tmp', tool_input: { command: 'wget -P /home/josh/OneDrive https://example.com/report.txt' } })?.decision, 'deny');
  assert.equal(check({ tool_name: 'Bash', cwd: '/home/josh/OneDrive', tool_input: { command: 'aria2c https://example.com/report.txt' } })?.decision, 'deny');
  assert.equal(check({ tool_name: 'Bash', cwd: '/home/josh/OneDrive', tool_input: { command: 'curl https://example.com/health' } }), null);
  assert.equal(check({ tool_name: 'Bash', cwd: '/home/josh/OneDrive', tool_input: { command: 'curl -O --output-dir /tmp https://example.com/report.txt' } }), null);
  assert.equal(check({ tool_name: 'Bash', cwd: '/home/josh/OneDrive', tool_input: { command: 'wget -qO- https://example.com/health' } }), null);
  assert.equal(check({ tool_name: 'Bash', cwd: '/home/josh/OneDrive', tool_input: { command: 'wget -O /tmp/report.txt https://example.com/report.txt' } }), null);
});
