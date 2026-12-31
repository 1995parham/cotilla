"""The macOS Keychain items of cotilla: msal-extensions reads and adds them, and this module replaces them.

macOS replaces an item by deleting its record and adding a new one. msal-extensions 1.3.1 never
releases the reference it takes to the item it replaces, and that reference keeps the deleted record
in the cache of the process: once another process saves the item, every read here fails with -67701
until the process ends. Several MCP servers share one login, so this happens at the next refresh.
https://github.com/AzureAD/microsoft-authentication-extensions-for-python/issues/152

Importing this module loads the Security framework, so only macOS can import it.
"""

import ctypes
import fcntl
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from msal_extensions import KeychainPersistence
from msal_extensions.osx import KeychainError

_SECURITY = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
_CORE = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")

_REF = ctypes.c_void_p
_OUT = ctypes.POINTER(ctypes.c_void_p)
_LEN = ctypes.c_uint32
_STR = ctypes.c_char_p

_CORE.CFRelease.argtypes = (_REF,)
_CORE.CFRelease.restype = None
_SECURITY.SecKeychainOpen.argtypes = (_STR, _OUT)
_SECURITY.SecKeychainCopyDefault.argtypes = (_OUT,)
_SECURITY.SecKeychainFindGenericPassword.argtypes = (_REF, _LEN, _STR, _LEN, _STR, _REF, _REF, _OUT)
_SECURITY.SecKeychainItemModifyAttributesAndData.argtypes = (_REF, _REF, _LEN, _STR)
_SECURITY.SecKeychainAddGenericPassword.argtypes = (_REF, _LEN, _STR, _LEN, _STR, _LEN, _STR, _REF)


def _check(status: int) -> None:
    if status:
        raise KeychainError(exit_status=status)


@contextmanager
def _released(ref: ctypes.c_void_p) -> Generator[ctypes.c_void_p]:
    """Release `ref` at the end, also when the block fails."""
    try:
        yield ref
    finally:
        if ref:
            _CORE.CFRelease(ref)


def replace(service: str, account: str, text: str, keychain: Path | None = None) -> None:
    """Save `text` as the generic password `service`/`account`, in the default keychain unless one is given."""
    name = (len(service.encode()), service.encode(), len(account.encode()), account.encode())
    data = text.encode()
    with _released(ctypes.c_void_p()) as store, _released(ctypes.c_void_p()) as item:
        if keychain:
            _check(_SECURITY.SecKeychainOpen(str(keychain).encode(), ctypes.byref(store)))
        else:
            _check(_SECURITY.SecKeychainCopyDefault(ctypes.byref(store)))
        found = _SECURITY.SecKeychainFindGenericPassword(store, *name, None, None, ctypes.byref(item))
        if found == KeychainError.ITEM_NOT_FOUND:
            _check(_SECURITY.SecKeychainAddGenericPassword(store, *name, len(data), data, None))
            return
        _check(found)
        _check(_SECURITY.SecKeychainItemModifyAttributesAndData(item, None, len(data), data))


@contextmanager
def _one_writer(path: Path) -> Generator[None]:
    """Hold the lock file `path`: when two processes replace an item at once, macOS refuses one of them."""
    with path.open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)  # closing the file releases it, also when the process dies
        yield


class Item:
    """One Keychain item, with the `load` and `save` of msal-extensions' persistence."""

    def __init__(self, signal: Path, service: str, account: str) -> None:
        self._persistence = KeychainPersistence(str(signal), service_name=service, account_name=account)
        self._lock = signal.with_suffix(".lock")
        self._service_name = service
        self._account_name = account

    def load(self) -> str:
        return self._persistence.load()

    def save(self, text: str) -> None:
        with _one_writer(self._lock):
            replace(self._service_name, self._account_name, text)
