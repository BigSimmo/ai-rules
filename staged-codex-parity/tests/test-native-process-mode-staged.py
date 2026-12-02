from pathlib import Path
import os
import runpy

m = runpy.run_path(str(Path(__file__).resolve().parents[1] / '.codex/supermemory/native-process-mode.py'))
classify = m['classify_ancestors']
regular = {100: (101, 'node.exe'), 101: (0, 'codex.exe')}

cases = [
    # Required B2/G7 parity cases
    (100, regular, lambda p: ['codex.exe'], 'REGULAR'),
    (100, regular, lambda p: ['codex.exe', '--profile', 'deep'], 'REGULAR'),
    (100, regular, lambda p: ['codex.exe', '--profile=deep'], 'REGULAR'),
    (100, regular, lambda p: ['codex.exe', '-m', 'gpt-6.2-sol'], 'REGULAR'),
    (100, regular, lambda p: ['codex.exe', '--ephemeral'], 'PRIVATE'),
    (100, regular, lambda p: ['codex.exe', '--ephemeral=true'], 'PRIVATE'),
    (100, regular, lambda p: ['codex.exe', '--ephemeral=1'], 'PRIVATE'),
    (100, regular, lambda p: ['codex.exe', '--ephemeral=false'], 'REGULAR'),
    (100, regular, lambda p: ['codex.exe', '--ephemeral=0'], 'REGULAR'),
    (100, regular, lambda p: ['codex.exe', 'app-server'], 'REGULAR'),
    # Combined leading flags + subcommands
    (100, regular, lambda p: ['codex.exe', '-c', 'model_reasoning_effort=high', '--search', '-C', 'D:\\Repos\\ai-rules'], 'REGULAR'),
    (100, regular, lambda p: ['codex.exe', '--profile', 'deep', 'exec', 'question'], 'REGULAR'),
    (100, regular, lambda p: ['codex.exe', '--profile', 'deep', 'exec', '--ephemeral', 'question'], 'PRIVATE'),
    (100, regular, lambda p: ['codex.exe', 'exec', 'question containing --ephemeral'], 'REGULAR'),
    (100, regular, lambda p: ['codex.exe', '--ephemeral=false', '--ephemeral'], 'PRIVATE'),
    # Unsupported subcommands, missing flag values, unknown flags, bad ancestry remain PRIVATE
    (100, regular, lambda p: ['codex.exe', 'mcp-server'], 'PRIVATE'),
    (100, regular, lambda p: ['codex.exe', '--profile', 'deep', 'mcp-server'], 'PRIVATE'),
    (100, regular, lambda p: ['codex.exe', '--profile'], 'PRIVATE'),
    (100, regular, lambda p: ['codex.exe', '--unknown-flag'], 'PRIVATE'),
    (100, regular, lambda p: [], 'PRIVATE'),
    (100, {}, lambda p: [], 'PRIVATE'),
    (100, {100: (101, 'node.exe')}, lambda p: [], 'PRIVATE'),
    (100, {100: (0, 'node.exe')}, lambda p: [], 'PRIVATE'),
    (100, {100: (100, 'node.exe')}, lambda p: [], 'PRIVATE'),
    (100, {100: (101, 'codex.exe')}, lambda p: ['codex.exe', 'exec'], 'REGULAR'),
    (100, {100: (101, 'codex.exe'), 101: (0, 'codex.exe')}, lambda p: ['codex.exe', 'exec'] if p == 100 else ['codex.exe', '--ephemeral'], 'PRIVATE'),
]

for pid, table, args, expected in cases:
    got = classify(pid, table, args)
    assert got == expected, f"Expected {expected}, got {got} for {args(101) if 101 in table else args(pid)}"

home = os.path.expanduser('~/AppData/Roaming/npm/node_modules/@openai/').replace('\\', '/')
daemon = os.path.expanduser('~/.codex/packages/app-server-daemon/releases/').replace('\\', '/')
assert m['supported_cli_image'](home + 'codex/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/codex/codex.exe')
assert m['supported_cli_image'](daemon + '0.172.0-x86_64-pc-windows-msvc/bin/codex.exe')
assert m['supported_cli_image']('\\\\?\\' + daemon.replace('/', '\\') + '0.172.0-x86_64-pc-windows-msvc\\bin\\codex.exe')
assert not m['supported_cli_image']('C:/Untrusted/app-server-daemon/releases/0.172.0/bin/codex.exe')
assert not m['supported_cli_image']('C:/Program Files/WindowsApps/OpenAI.Codex_1/app/Codex.exe')
assert not m['supported_cli_image']('C:/Untrusted/codex.exe')
assert m['supported_cli_image']('C:/Program Files/WindowsApps/OpenAI.Codex_26.1117.3838.0_x64__2p2nqsd0c76g0/app/resources/codex.exe')
assert not m['supported_cli_image']('C:/Program Files/WindowsApps/OpenAI.Codex_26.1117.3838.0_x64__untrusted/app/resources/codex.exe')

print({'ancestryCases': len(cases), 'identityCases': 8, 'networkRequests': 0})
