"""Native Windows file validation, locking, and verified replacement."""

import ctypes
import hashlib
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import time
from contextlib import contextmanager

_WINDOWS_LOCKS: dict[str, threading.RLock] = {}
_WINDOWS_LOCKS_GUARD = threading.Lock()
_WINDOWS_THREAD_STATE = threading.local()


def _windows_error(operation: str) -> OSError:
    code = ctypes.get_last_error()
    return OSError(code, f"{operation} failed: {ctypes.FormatError(code).strip()}")


def _windows_kernel32():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = ctypes.c_void_p
    dword = ctypes.c_uint32
    kernel32.CloseHandle.argtypes = [handle]
    kernel32.CloseHandle.restype = ctypes.c_int
    kernel32.GetFileInformationByHandle.argtypes = [
        handle, ctypes.POINTER(_BY_HANDLE_FILE_INFORMATION)
    ]
    kernel32.GetFileInformationByHandle.restype = ctypes.c_int
    kernel32.GetFinalPathNameByHandleW.argtypes = [
        handle, ctypes.POINTER(ctypes.c_wchar), dword, dword
    ]
    kernel32.GetFinalPathNameByHandleW.restype = dword
    kernel32.GetDriveTypeW.argtypes = [ctypes.c_wchar_p]
    kernel32.GetDriveTypeW.restype = dword
    kernel32.GetVolumeInformationW.argtypes = [
        ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_wchar), dword,
        ctypes.POINTER(dword), ctypes.POINTER(dword), ctypes.POINTER(dword),
        ctypes.POINTER(ctypes.c_wchar), dword,
    ]
    kernel32.GetVolumeInformationW.restype = ctypes.c_int
    kernel32.LockFileEx.argtypes = [handle, dword, dword, dword, dword, ctypes.POINTER(_OVERLAPPED)]
    kernel32.LockFileEx.restype = ctypes.c_int
    kernel32.UnlockFileEx.argtypes = [handle, dword, dword, dword, ctypes.POINTER(_OVERLAPPED)]
    kernel32.UnlockFileEx.restype = ctypes.c_int
    kernel32.FlushFileBuffers.argtypes = [handle]
    kernel32.FlushFileBuffers.restype = ctypes.c_int
    kernel32.ReplaceFileW.argtypes = [
        ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, dword,
        ctypes.c_void_p, ctypes.c_void_p,
    ]
    kernel32.ReplaceFileW.restype = ctypes.c_int
    kernel32.MoveFileExW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, dword]
    kernel32.MoveFileExW.restype = ctypes.c_int
    return kernel32


class _BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("dwFileAttributes", ctypes.c_uint32),
        ("ftCreationTimeLow", ctypes.c_uint32),
        ("ftCreationTimeHigh", ctypes.c_uint32),
        ("ftLastAccessTimeLow", ctypes.c_uint32),
        ("ftLastAccessTimeHigh", ctypes.c_uint32),
        ("ftLastWriteTimeLow", ctypes.c_uint32),
        ("ftLastWriteTimeHigh", ctypes.c_uint32),
        ("dwVolumeSerialNumber", ctypes.c_uint32),
        ("nFileSizeHigh", ctypes.c_uint32),
        ("nFileSizeLow", ctypes.c_uint32),
        ("nNumberOfLinks", ctypes.c_uint32),
        ("nFileIndexHigh", ctypes.c_uint32),
        ("nFileIndexLow", ctypes.c_uint32),
    ]


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_void_p),
        ("InternalHigh", ctypes.c_void_p),
        ("Offset", ctypes.c_uint32),
        ("OffsetHigh", ctypes.c_uint32),
        ("hEvent", ctypes.c_void_p),
    ]


def _windows_handle_identity(
    handle: int, *, reject_multiple_links: bool = False
) -> tuple[str, tuple[int, int, int]]:
    """Return a handle's volume-relative final path and file identity."""
    kernel32 = _windows_kernel32()
    info = _BY_HANDLE_FILE_INFORMATION()
    if not kernel32.GetFileInformationByHandle(handle, ctypes.byref(info)):
        raise _windows_error("GetFileInformationByHandle")
    if reject_multiple_links and info.nNumberOfLinks > 1:
        raise ValueError("hard-linked file aliases are unsupported")
    buffer = ctypes.create_unicode_buffer(32768)
    # VOLUME_NAME_DOS can be denied in restricted Windows environments; use
    # the final path relative to the volume and pair it with volume/file ID.
    length = kernel32.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 4)
    if not length or length >= len(buffer):
        raise _windows_error("GetFinalPathNameByHandleW")
    identity = (
        info.dwVolumeSerialNumber,
        info.nFileIndexHigh,
        info.nFileIndexLow,
    )
    return buffer.value, identity


def _windows_open_identity(
    path: Path, *, reject_multiple_links: bool = False
) -> tuple[str, tuple[int, int, int]]:
    """Return final path and volume/file identity from a Win32 handle."""
    kernel32 = _windows_kernel32()
    create_file = kernel32.CreateFileW
    create_file.argtypes = [
        ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
        ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
    ]
    create_file.restype = ctypes.c_void_p
    handle = create_file(
        str(path), 0x80, 0x1 | 0x2 | 0x4, None, 3, 0x02000000, None
    )
    if handle in (None, ctypes.c_void_p(-1).value):
        raise _windows_error(f"CreateFileW({path})")
    try:
        return _windows_handle_identity(handle, reject_multiple_links=reject_multiple_links)
    finally:
        kernel32.CloseHandle(handle)


def _windows_path_identities(path: Path) -> tuple[tuple[str, tuple[int, int, int]], ...]:
    """Snapshot existing component identities from the drive root to path."""
    drive, _tail = os.path.splitdrive(os.path.abspath(os.fspath(path)))
    current = Path(drive + "\\")
    identities = []
    for component in Path(os.path.abspath(os.fspath(path))).parts[1:]:
        current = current / component
        identities.append((str(current), _windows_open_identity(current)[1]))
    return tuple(identities)


def _windows_validate_path(path: Path, *, directory: bool | None = None) -> Path:
    """Check the supported local fixed-NTFS drive-letter path envelope."""
    raw = os.fspath(path)
    if (
        raw.startswith(("\\\\", "\\\\?", "\\\\."))
        or not Path(raw).is_absolute()
        or ".." in Path(raw).parts
    ):
        raise ValueError("unsupported Windows path form")
    absolute = Path(os.path.abspath(raw))
    drive, _ = os.path.splitdrive(str(absolute))
    if not re.fullmatch(r"[A-Za-z]:", drive) or str(absolute) == drive + "\\":
        raise ValueError("an explicit non-root drive-letter home is required")

    kernel32 = _windows_kernel32()
    root = drive + "\\"
    if kernel32.GetDriveTypeW(root) != 3:
        raise ValueError("path is not on a local fixed drive")
    fs_name = ctypes.create_unicode_buffer(64)
    if not kernel32.GetVolumeInformationW(
        root, None, 0, None, None, None, fs_name, len(fs_name)
    ):
        raise _windows_error(f"GetVolumeInformationW({root})")
    if fs_name.value.upper() != "NTFS":
        raise ValueError("path is not on NTFS")

    current = Path(drive + "\\")
    components = list(absolute.parts[1:])
    for index, component in enumerate(components):
        current = current / component
        if not os.path.lexists(current):
            break
        metadata = os.lstat(current)
        attributes = getattr(metadata, "st_file_attributes", 0)
        if stat.S_ISLNK(metadata.st_mode) or attributes & 0x400:
            raise ValueError(f"reparse point is unsupported: {current}")
        is_last = index == len(components) - 1
        if is_last and directory is True and not stat.S_ISDIR(metadata.st_mode):
            raise ValueError(f"expected directory: {current}")
        if is_last and directory is False and not stat.S_ISREG(metadata.st_mode):
            raise ValueError(f"expected regular file: {current}")
        final_path, _identity = _windows_open_identity(
            current,
            reject_multiple_links=(is_last and stat.S_ISREG(metadata.st_mode)),
        )
        normalized_final = final_path
        expected_final = str(current)[2:]
        if os.path.normcase(os.path.normpath(normalized_final)) != os.path.normcase(
            os.path.normpath(expected_final)
        ):
            raise ValueError(f"path alias is unsupported: {current}")
    return absolute


@contextmanager
def _windows_transaction_lock(home: Path, *, timeout: float = 30.0):
    """Serialize native Windows helper processes with one stable sidecar lock."""
    import msvcrt

    home = Path(home)
    key = os.path.normcase(os.path.abspath(os.fspath(home)))
    with _WINDOWS_LOCKS_GUARD:
        process_lock = _WINDOWS_LOCKS.setdefault(key, threading.RLock())
    with process_lock:
        lock_path = home / ".ra.lock"
        if os.path.lexists(lock_path):
            lock_metadata = os.lstat(lock_path)
            if (
                not stat.S_ISREG(lock_metadata.st_mode)
                or getattr(lock_metadata, "st_file_attributes", 0) & 0x400
            ):
                raise ValueError("lock sidecar must be a regular non-reparse file")
        descriptor = os.open(
            lock_path,
            os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0),
            0o666,
        )
        overlapped = _OVERLAPPED()
        handle = msvcrt.get_osfhandle(descriptor)
        kernel32 = _windows_kernel32()
        flags = 0x00000002 | 0x00000001  # EXCLUSIVE | FAIL_IMMEDIATELY
        deadline = time.monotonic() + timeout
        acquired = False
        try:
            _windows_validate_path(lock_path, directory=False)
            opened_identity = _windows_handle_identity(handle)[1]
            if _windows_open_identity(lock_path)[1] != opened_identity:
                raise OSError("lock sidecar path identity changed while opening")
            metadata = os.lstat(lock_path)
            if not stat.S_ISREG(metadata.st_mode) or getattr(metadata, "st_file_attributes", 0) & 0x400:
                raise ValueError("lock sidecar must be a regular non-reparse file")
            while True:
                if kernel32.LockFileEx(handle, flags, 0, 1, 0, ctypes.byref(overlapped)):
                    acquired = True
                    break
                error = ctypes.get_last_error()
                if error != 33:  # ERROR_LOCK_VIOLATION
                    raise OSError(error, f"LockFileEx failed: {ctypes.FormatError(error).strip()}")
                if time.monotonic() >= deadline:
                    raise TimeoutError("timed out waiting for RA transaction lock")
                time.sleep(0.025)
            _windows_validate_path(lock_path, directory=False)
            if _windows_open_identity(lock_path)[1] != opened_identity:
                raise OSError("lock sidecar path identity changed while acquiring")
            _WINDOWS_THREAD_STATE.home_key = key
            yield
        finally:
            if acquired:
                kernel32.UnlockFileEx(handle, 0, 1, 0, ctypes.byref(overlapped))
            _WINDOWS_THREAD_STATE.home_key = None
            os.close(descriptor)


def _windows_flush_handle(handle: int) -> None:
    if not _windows_kernel32().FlushFileBuffers(handle):
        raise _windows_error("FlushFileBuffers")


def _windows_prepare_temp(
    target: Path, block: bytes, *, initial: bytes = b"", replace: bool = False
) -> dict[str, object]:
    target_exists = os.path.lexists(target)
    if target_exists:
        _windows_validate_path(target, directory=False)
        original = target.read_bytes()
        target_identity = _windows_open_identity(target)[1]
    else:
        original = initial
        target_identity = _windows_open_identity(target.parent)[1]
    separator = b"\n" if original and not original.endswith(b"\n") else b""
    appended = block if replace else separator + block
    expected = block if replace else original + appended
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{target.name}.", dir=target.parent
    )
    temporary_path = Path(temporary)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(expected)
            handle.flush()
            os.fsync(handle.fileno())
            import msvcrt
            _windows_flush_handle(msvcrt.get_osfhandle(handle.fileno()))
        _windows_validate_path(temporary_path, directory=False)
    except Exception:
        try:
            temporary_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return {
        "target": target,
        "temporary": temporary_path,
        "original": original,
        "appended": appended,
        "expected": expected,
        "prefix_sha256": hashlib.sha256(original).hexdigest(),
        "preserve_prefix": not replace,
        "target_existed": target_exists,
        "target_identity": target_identity,
        "parent_identity": _windows_open_identity(target.parent)[1],
        "ancestor_identities": _windows_path_identities(target.parent),
        "temporary_identity": _windows_open_identity(temporary_path)[1],
    }


def _windows_replace_prepared(prepared: dict[str, object]) -> None:
    import msvcrt

    target = Path(prepared["target"])
    temporary = Path(prepared["temporary"])
    kernel32 = _windows_kernel32()
    _windows_validate_path(target.parent, directory=True)
    if _windows_path_identities(target.parent) != prepared["ancestor_identities"]:
        raise OSError(f"target ancestor identity changed before replacement: {target.parent}")
    if _windows_open_identity(target.parent)[1] != prepared["parent_identity"]:
        raise OSError(f"target parent identity changed before replacement: {target.parent}")
    _windows_validate_path(temporary, directory=False)
    if _windows_open_identity(temporary)[1] != prepared["temporary_identity"]:
        raise OSError(f"temporary identity changed before replacement: {temporary}")
    if os.path.lexists(target):
        _windows_validate_path(target, directory=False)
        if not prepared["target_existed"] or _windows_open_identity(target)[1] != prepared["target_identity"]:
            raise OSError(f"target identity changed before replacement: {target}")
        if target.read_bytes() != prepared["original"]:
            raise OSError(f"target bytes changed before replacement: {target}")
        if not kernel32.ReplaceFileW(str(target), str(temporary), None, 0, None, None):
            raise _windows_error(f"ReplaceFileW({target})")
    else:
        if prepared["target_existed"]:
            raise OSError(f"prepared target disappeared before replacement: {target}")
        if not kernel32.MoveFileExW(str(temporary), str(target), 0x00000008):
            raise _windows_error(f"MoveFileExW({target})")
    _windows_validate_path(target, directory=False)
    if _windows_open_identity(target)[1] != prepared["temporary_identity"]:
        raise OSError(f"replaced target identity does not match prepared file: {target}")
    descriptor = os.open(target, os.O_RDWR | getattr(os, "O_BINARY", 0))
    try:
        _windows_flush_handle(msvcrt.get_osfhandle(descriptor))
    finally:
        os.close(descriptor)
    actual = target.read_bytes()
    if actual != prepared["expected"]:
        raise OSError(f"exact readback failed after replacing {target}")
    original = prepared["original"]
    if prepared.get("preserve_prefix", True):
        if hashlib.sha256(actual[:len(original)]).hexdigest() != prepared["prefix_sha256"]:
            raise OSError(f"prior-prefix verification failed for {target}")
    if _windows_path_identities(target.parent) != prepared["ancestor_identities"]:
        raise OSError(f"target ancestor identity changed during replacement: {target.parent}")
    if _windows_open_identity(target.parent)[1] != prepared["parent_identity"]:
        raise OSError(f"target parent identity changed during replacement: {target.parent}")
    _windows_validate_path(target, directory=False)
    if _windows_open_identity(target)[1] != prepared["temporary_identity"]:
        raise OSError(f"target identity changed during readback: {target}")


def read_file(path: Path) -> bytes | None:
    _windows_validate_path(path.parent, directory=True)
    if not os.path.lexists(path):
        return None
    _windows_validate_path(path, directory=False)
    return path.read_bytes()


def replace_file(path: Path, content: bytes, original: bytes | None) -> None:
    prepared = _windows_prepare_temp(path, content, replace=True)
    temporary = Path(prepared["temporary"])
    try:
        if (prepared["target_existed"] != (original is not None)
                or prepared["original"] != (original or b"")):
            raise OSError("target changed before replacement")
        _windows_replace_prepared(prepared)
    finally:
        try:
            if os.path.lexists(temporary):
                _windows_validate_path(temporary, directory=False)
                if _windows_open_identity(temporary)[1] == prepared["temporary_identity"]:
                    temporary.unlink()
        except (OSError, ValueError):
            pass  # Preserve the original write or readback error.
