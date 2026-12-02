"""Read-only Windows ancestor inspection. Emits REGULAR or PRIVATE, never process text.
NtQueryInformationProcess info class 60 follows the phnt ProcessCommandLineInformation
layout; unsupported/denied/malformed results remain PRIVATE. No credential or network use.
"""
import ctypes
from ctypes import wintypes as w
import os
import re
import sys


_VALUE_FLAGS = frozenset({
    '-c', '--config', '--enable', '--disable', '--remote',
    '--remote-auth-token-env', '-i', '--image', '-m', '--model',
    '--local-provider', '-p', '--profile', '-s', '--sandbox',
    '-C', '--cd', '--add-dir', '-a', '--ask-for-approval',
})
_BOOL_FLAGS = frozenset({
    '--oss', '--strict-config', '--approve-for-me',
    '--dangerously-bypass-approvals-and-sandbox',
    '--dangerously-bypass-hook-trust', '--worktree',
    '--search', '--no-alt-screen', '--no-daemon', '--full-auto',
})
_SUPPORTED_SUBCOMMANDS = frozenset({'exec', 'resume', 'fork', 'app-server'})


def _has_supported_codex_mode(args):
    """Parse leading Codex CLI flags to resolve subcommand or interactive mode.

    Returns False (PRIVATE) on missing flag values, unknown leading flags, or
    unsupported subcommands. Callers check --ephemeral across all args first.
    """
    i = 1
    while i < len(args):
        tok = args[i]
        if tok == '--':
            i += 1
            break
        if not tok.startswith('-') or tok == '-':
            break
        if tok.startswith('--ephemeral='):
            # Truthy --ephemeral= values are rejected before calling this helper.
            i += 1
            continue
        if '=' in tok:
            flag_name = tok.split('=', 1)[0]
            if flag_name in _VALUE_FLAGS or flag_name in _BOOL_FLAGS:
                i += 1
                continue
            return False
        if tok in _VALUE_FLAGS:
            if i + 1 >= len(args):
                return False
            i += 2
            continue
        if tok in _BOOL_FLAGS:
            i += 1
            continue
        return False
    if i >= len(args):
        return True
    return args[i] in _SUPPORTED_SUBCOMMANDS


def classify_ancestors(parent_pid, processes, arguments):
    seen = set()
    regular_codex = False
    pid = parent_pid
    for _ in range(64):
        if pid == 0:
            return 'REGULAR' if regular_codex else 'PRIVATE'
        if pid not in processes:
            return 'REGULAR' if regular_codex else 'PRIVATE'
        if pid <= 0 or pid in seen:
            return 'PRIVATE'
        seen.add(pid)
        parent, name = processes[pid]
        if name.lower() == 'codex.exe':
            args = arguments(pid)
            if not args or '--ephemeral' in args or any(a.startswith('--ephemeral=') and a.split('=', 1)[1].lower() not in ('false', '0') for a in args):
                return 'PRIVATE'
            # Allow Codex Desktop app-server sessions and flagged interactive/supported CLI launches (keep --ephemeral PRIVATE).
            if not _has_supported_codex_mode(args):
                return 'PRIVATE'
            regular_codex = True
        pid = parent
    return 'PRIVATE'


def windows_snapshot():
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    class Entry(ctypes.Structure):
        _fields_ = [('dwSize',w.DWORD),('cntUsage',w.DWORD),('th32ProcessID',w.DWORD),
            ('th32DefaultHeapID',ctypes.c_size_t),('th32ModuleID',w.DWORD),('cntThreads',w.DWORD),
            ('th32ParentProcessID',w.DWORD),('pcPriClassBase',w.LONG),('dwFlags',w.DWORD),('szExeFile',w.WCHAR*260)]
    kernel.CreateToolhelp32Snapshot.argtypes=[w.DWORD,w.DWORD]
    kernel.CreateToolhelp32Snapshot.restype=w.HANDLE
    kernel.Process32FirstW.argtypes=[w.HANDLE,ctypes.POINTER(Entry)]
    kernel.Process32FirstW.restype=w.BOOL
    kernel.Process32NextW.argtypes=[w.HANDLE,ctypes.POINTER(Entry)]
    kernel.Process32NextW.restype=w.BOOL
    kernel.CloseHandle.argtypes=[w.HANDLE]
    kernel.CloseHandle.restype=w.BOOL
    handle=kernel.CreateToolhelp32Snapshot(2,0)
    if handle==ctypes.c_void_p(-1).value:
        raise OSError('snapshot unavailable')
    try:
        item=Entry()
        item.dwSize=ctypes.sizeof(item)
        if not kernel.Process32FirstW(handle,ctypes.byref(item)):
            raise OSError('snapshot unavailable')
        result={}
        while True:
            result[item.th32ProcessID]=(item.th32ParentProcessID,item.szExeFile)
            if not kernel.Process32NextW(handle,ctypes.byref(item)):
                if ctypes.get_last_error()!=18:
                    raise OSError('snapshot incomplete')
                break
        return result
    finally:
        kernel.CloseHandle(handle)


def windows_arguments(pid):
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    native=ctypes.WinDLL('ntdll')
    shell=ctypes.WinDLL('shell32',use_last_error=True)
    kernel.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD]
    kernel.OpenProcess.restype=w.HANDLE
    kernel.CloseHandle.argtypes=[w.HANDLE]
    kernel.CloseHandle.restype=w.BOOL
    kernel.QueryFullProcessImageNameW.argtypes=[w.HANDLE,w.DWORD,w.LPWSTR,ctypes.POINTER(w.DWORD)]
    kernel.QueryFullProcessImageNameW.restype=w.BOOL
    kernel.LocalFree.argtypes=[w.HLOCAL]
    kernel.LocalFree.restype=w.HLOCAL
    native.NtQueryInformationProcess.argtypes=[w.HANDLE,ctypes.c_int,w.LPVOID,w.ULONG,ctypes.POINTER(w.ULONG)]
    native.NtQueryInformationProcess.restype=w.LONG
    shell.CommandLineToArgvW.argtypes=[w.LPCWSTR,ctypes.POINTER(ctypes.c_int)]
    shell.CommandLineToArgvW.restype=ctypes.POINTER(w.LPWSTR)
    handle=kernel.OpenProcess(0x1000,False,pid)
    if not handle:
        raise OSError('ancestor unavailable')
    try:
        image=ctypes.create_unicode_buffer(32768)
        image_size=w.DWORD(len(image))
        if not kernel.QueryFullProcessImageNameW(handle,0,image,ctypes.byref(image_size)):
            raise OSError('ancestor image unavailable')
        if not supported_cli_image(image.value):
            raise OSError('regular CLI identity unavailable')
        needed=w.ULONG()
        native.NtQueryInformationProcess(handle,60,None,0,ctypes.byref(needed))
        if not 16<=needed.value<=1048576:
            raise OSError('argument length unavailable')
        buffer=ctypes.create_string_buffer(needed.value)
        if native.NtQueryInformationProcess(handle,60,buffer,len(buffer),ctypes.byref(needed))<0:
            raise OSError('arguments unavailable')
        class UnicodeString(ctypes.Structure):
            _fields_=[('Length',w.USHORT),('MaximumLength',w.USHORT),('Buffer',ctypes.c_void_p)]
        text=UnicodeString.from_buffer(buffer)
        base=ctypes.addressof(buffer)
        if not text.Length or text.Length%2 or not text.Buffer or text.Buffer<base or text.Buffer+text.Length>base+len(buffer):
            raise OSError('argument layout unavailable')
        command=ctypes.wstring_at(text.Buffer,text.Length//2)
        count=ctypes.c_int()
        argv=shell.CommandLineToArgvW(command,ctypes.byref(count))
        if not argv or not 1<=count.value<=32768:
            raise OSError('argument parsing unavailable')
        try:
            return [argv[i] for i in range(count.value)]
        finally:
            kernel.LocalFree(ctypes.cast(argv,w.HLOCAL))
    finally:
        kernel.CloseHandle(handle)


def supported_cli_image(image):
    normalized=image.replace('\\','/').lower()
    if normalized.startswith('//?/'):
        normalized=normalized[4:]
    npm_root=os.path.expanduser('~/AppData/Roaming/npm/node_modules/@openai/').replace('\\','/').lower()
    npm_cli=normalized.startswith(npm_root) and bool(re.fullmatch(r'codex(?:/node_modules/@openai/codex-win32-(?:x64|arm64))?/vendor/[^/]+/(?:codex|bin)/codex\.exe',normalized[len(npm_root):]))
    packaged_cli=bool(re.fullmatch(r'c:/program files/windowsapps/openai\.codex_\d+\.\d+\.\d+\.\d+_(?:x64|arm64)__2p2nqsd0c76g0/app/resources/codex\.exe',normalized))
    daemon_root=os.path.expanduser('~/.codex/packages/app-server-daemon/releases/').replace('\\','/').lower()
    managed_daemon_cli=normalized.startswith(daemon_root) and bool(re.fullmatch(r'[^/]+/bin/codex\.exe',normalized[len(daemon_root):]))
    return npm_cli or packaged_cli or managed_daemon_cli


def main():
    try:
        if os.name!='nt' or len(sys.argv)!=2:
            raise ValueError('unsupported invocation')
        parent=int(sys.argv[1])
        if parent<=0:
            raise ValueError('invalid parent')
        return classify_ancestors(parent,windows_snapshot(),windows_arguments)
    except Exception:
        return 'PRIVATE'


if __name__=='__main__':
    print(main())
