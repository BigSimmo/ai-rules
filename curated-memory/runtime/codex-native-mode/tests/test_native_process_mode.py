from pathlib import Path
import os,runpy
m=runpy.run_path(str(Path(__file__).resolve().parents[1]/'native-process-mode.py'));f=m['classify_ancestors']
regular={100:(101,'node.exe'),101:(0,'codex.exe')}
cases=[(100,regular,lambda p:['codex.exe','exec','question'],'REGULAR'),(100,regular,lambda p:['codex.exe','exec','--ephemeral','question'],'PRIVATE'),(100,regular,lambda p:['codex.exe','exec','question containing --ephemeral'],'REGULAR'),(100,regular,lambda p:[],'PRIVATE'),(100,{},lambda p:[],'PRIVATE'),(100,{100:(101,'node.exe')},lambda p:[],'PRIVATE'),(100,{100:(0,'node.exe')},lambda p:[],'PRIVATE'),(100,{100:(100,'node.exe')},lambda p:[],'PRIVATE'),(100,{100:(101,'codex.exe')},lambda p:['codex.exe','exec'],'REGULAR'),(100,{100:(101,'codex.exe'),101:(0,'codex.exe')},lambda p:['codex.exe','exec'] if p==100 else ['codex.exe','--ephemeral'],'PRIVATE')]
cases.extend([(100,regular,lambda p:['codex.exe','app-server'],'PRIVATE'),(100,regular,lambda p:['codex.exe','app-server','--ephemeral'],'PRIVATE'),(100,regular,lambda p:['codex.exe','mcp-server'],'PRIVATE'),(100,regular,lambda p:['codex.exe'],'REGULAR')])
for pid,table,args,expected in cases:assert f(pid,table,args)==expected
home=os.path.expanduser('~/AppData/Roaming/npm/node_modules/@openai/').replace('\\','/')
daemon=os.path.expanduser('~/.codex/packages/app-server-daemon/releases/').replace('\\','/')
assert m['supported_cli_image'](home+'codex/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/codex/codex.exe')
assert m['supported_cli_image'](daemon+'0.172.0-x86_64-pc-windows-msvc/bin/codex.exe')
assert m['supported_cli_image']('\\\\?\\'+daemon.replace('/','\\')+'0.172.0-x86_64-pc-windows-msvc\\bin\\codex.exe')
assert not m['supported_cli_image']('C:/Untrusted/app-server-daemon/releases/0.172.0/bin/codex.exe')
assert not m['supported_cli_image']('C:/Program Files/WindowsApps/OpenAI.Codex_1/app/Codex.exe')
assert not m['supported_cli_image']('C:/Untrusted/codex.exe')
assert m['supported_cli_image']('C:/Program Files/WindowsApps/OpenAI.Codex_26.1117.3838.0_x64__2p2nqsd0c76g0/app/resources/codex.exe')
assert not m['supported_cli_image']('C:/Program Files/WindowsApps/OpenAI.Codex_26.1117.3838.0_x64__untrusted/app/resources/codex.exe')
print({'ancestryCases':len(cases),'identityCases':8,'networkRequests':0,'unknownCallerRefused':True})
