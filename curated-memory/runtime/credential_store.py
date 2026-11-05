"""Dedicated per-user Windows credential, never a credential enumeration or file export."""
import ctypes
import contextlib
from ctypes import wintypes
import hashlib
import os
import sys

TARGET = 'Josh.Supermemory.CuratedSaveOnly.v1'


def validate_key(value):
    if (not isinstance(value, str) or not 20 <= len(value) <= 512
            or any(ord(char) < 33 or ord(char) > 126 for char in value)):
        raise ValueError('Enter a valid dedicated API key; no whitespace or control characters')
    return value


class Credential(ctypes.Structure):
    _fields_ = [('Flags', wintypes.DWORD), ('Type', wintypes.DWORD),
                ('TargetName', wintypes.LPWSTR), ('Comment', wintypes.LPWSTR),
                ('LastWritten', wintypes.FILETIME), ('CredentialBlobSize', wintypes.DWORD),
                ('CredentialBlob', ctypes.POINTER(ctypes.c_ubyte)), ('Persist', wintypes.DWORD),
                ('AttributeCount', wintypes.DWORD), ('Attributes', ctypes.c_void_p),
                ('TargetAlias', wintypes.LPWSTR), ('UserName', wintypes.LPWSTR)]


class WindowsCredentialStore:
    def __init__(self, target=TARGET):
        if sys.platform != 'win32':
            raise OSError('This credential store requires Windows')
        self.target = target
        self.api = ctypes.WinDLL('Advapi32.dll', use_last_error=True)
        self.api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                      ctypes.POINTER(ctypes.POINTER(Credential))]
        self.api.CredReadW.restype = wintypes.BOOL
        self.api.CredWriteW.argtypes = [ctypes.POINTER(Credential), wintypes.DWORD]
        self.api.CredWriteW.restype = wintypes.BOOL
        self.api.CredFree.argtypes = [ctypes.c_void_p]
        self.api.CredFree.restype = None
        self.api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        self.api.CredDeleteW.restype = wintypes.BOOL

    def _read(self):
        pointer = ctypes.POINTER(Credential)()
        if not self.api.CredReadW(self.target, 1, 0, ctypes.byref(pointer)):
            if ctypes.get_last_error() == 1168:  # ERROR_NOT_FOUND
                return None
            raise OSError('The dedicated Windows credential could not be accessed')
        return pointer

    def present(self):
        pointer = self._read()
        if pointer is None:
            return False
        self.api.CredFree(pointer)
        return True

    def version(self):
        """Read only the dedicated slot's write timestamp, never its secret value."""
        pointer = self._read()
        if pointer is None:
            return None
        try:
            stamp = pointer.contents.LastWritten
            return stamp.dwHighDateTime, stamp.dwLowDateTime
        finally:
            self.api.CredFree(pointer)

    def snapshot(self):
        """Return secret and slot version from the same CredRead allocation."""
        pointer = self._read()
        if pointer is None:
            return None
        try:
            size = pointer.contents.CredentialBlobSize
            if not 20 <= size <= 1026:
                raise ValueError('Dedicated credential has an invalid size')
            raw = ctypes.string_at(pointer.contents.CredentialBlob, size)
            try:
                value = validate_key(raw.decode('ascii'))
            except (UnicodeError, ValueError):
                # Windows' generic credential editor can store a UTF-16LE password.
                # Accept its encoding, without rewriting/exporting the credential.
                if size % 2:
                    raise ValueError('Dedicated credential has an unsupported encoding') from None
                try:
                    value = raw.decode('utf-16-le')
                    if value.endswith('\0'):
                        value = value[:-1]
                    value = validate_key(value)
                except (UnicodeError, ValueError):
                    raise ValueError('Dedicated credential has an unsupported encoding') from None
            stamp = pointer.contents.LastWritten
            return value, (stamp.dwHighDateTime, stamp.dwLowDateTime)
        finally:
            self.api.CredFree(pointer)

    def load(self):
        snapshot = self.snapshot()
        return snapshot[0] if snapshot else None

    def create(self, value):
        value = validate_key(value)
        with self._locked():
            if self.present():
                raise FileExistsError('Dedicated credential already exists; replacement requires separate action')
            self._write(value)

    def replace(self, value, expected_version, *, confirmed=False):
        value = validate_key(value)
        if confirmed is not True or not isinstance(expected_version, tuple) or len(expected_version) != 2:
            raise PermissionError('Explicit replacement confirmation and expected slot version required')
        with self._locked():
            current = self.version()
            if current is None:
                raise FileNotFoundError('Dedicated credential is missing; reopen setup')
            if current != expected_version:
                raise PermissionError('Dedicated credential changed; reopen setup before replacing it')
            # CredWriteW replaces the slot in one operation. Never delete the old key first.
            self._write(value)

    def _write(self, value):
        blob = (ctypes.c_ubyte * len(value)).from_buffer_copy(value.encode('ascii'))
        credential = Credential(Type=1, TargetName=self.target, Comment='Approved curated Supermemory save-only route',
                                CredentialBlobSize=len(value), CredentialBlob=blob, Persist=2,
                                UserName='curated-save-only')
        try:
            if not self.api.CredWriteW(ctypes.byref(credential), 0):
                raise OSError('Dedicated credential could not be stored securely')
        finally:
            ctypes.memset(blob, 0, len(blob))

    @contextlib.contextmanager
    def _locked(self):
        # Serializes our helpers in this Windows session, not unrelated external writers.
        kernel = ctypes.WinDLL('Kernel32.dll', use_last_error=True)
        kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel.CreateMutexW.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        name = 'Local\\JoshSupermemorySetup-' + hashlib.sha256(self.target.encode()).hexdigest()
        handle = kernel.CreateMutexW(None, False, name)
        if not handle:
            raise OSError('Secure setup lock unavailable')
        acquired = False
        try:
            acquired = kernel.WaitForSingleObject(handle, 5000) in (0, 0x80)
            if not acquired:
                raise OSError('Another credential setup is active')
            yield
        finally:
            if acquired:
                kernel.ReleaseMutex(handle)
            kernel.CloseHandle(handle)


def load_api_key():
    # Windows never silently inherits a key for another account from the parent environment.
    if sys.platform == 'win32':
        return WindowsCredentialStore().load()
    value = os.environ.get('SUPERMEMORY_API_KEY')
    return validate_key(value) if value else None
