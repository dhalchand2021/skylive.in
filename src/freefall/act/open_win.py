"""Strict Windows resolver and launcher for the ``open`` command.

Only five target classes are accepted:

* built-in apps from a small whitelist, resolved under Windows' own
  directories (never the current directory or ``PATH``);
* user Known Folders such as Downloads, Desktop and Documents, resolved with
  ``SHGetKnownFolderPath`` so OneDrive and registry redirection are honored;
* existing local folders given as drive-absolute or ``~/...`` paths;
* an exact ``*.exe`` basename mapped under HKCU/HKLM ``App Paths``.
* a validated HTTP or HTTPS URL opened by the registered browser.

Files, scripts, non-web URI schemes, UNC/device paths, shell metacharacters in
local targets and command lines with arguments are rejected. Launching passes one path to
``os.startfile`` and never invokes a shell or builds a command line.
"""
from __future__ import annotations

import ctypes
import ntpath
import os
import re
import sys
import uuid
from dataclasses import dataclass
from typing import Callable, Literal

OpenKind = Literal["app", "folder", "url"]
OpenSource = Literal["whitelist", "known_folder", "path", "app_paths", "url"]
PathLike = str | os.PathLike[str]


class OpenError(ValueError):
    """An ``open`` target is unsafe, unsupported, missing, or failed to launch."""


@dataclass(frozen=True)
class OpenTarget:
    """A validated target ready to be opened."""

    kind: OpenKind
    path: str
    source: OpenSource

    def as_dict(self) -> dict[str, str]:
        """JSON-friendly description recorded by dry-run execution."""
        return {"kind": self.kind, "path": self.path, "source": self.source}


# Spoken/spelled names -> (display name, Windows directory, executable).
# Executables live under GetWindowsDirectoryW or GetSystemDirectoryW; there is
# deliberately no PATH or current-directory fallback.
_APP_ALIASES: dict[str, tuple[str, Literal["windows", "system"], str]] = {
    "notepad": ("Notepad", "system", "notepad.exe"),
    "记事本": ("记事本", "system", "notepad.exe"),
    "notepad.exe": ("Notepad", "system", "notepad.exe"),
    "calculator": ("Calculator", "system", "calc.exe"),
    "计算器": ("计算器", "system", "calc.exe"),
    "calc": ("Calculator", "system", "calc.exe"),
    "calc.exe": ("Calculator", "system", "calc.exe"),
    "explorer": ("Explorer", "windows", "explorer.exe"),
    "文件资源管理器": ("文件资源管理器", "windows", "explorer.exe"),
    "explorer.exe": ("Explorer", "windows", "explorer.exe"),
}

_KNOWN_FOLDER_IDS = {
    "Downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    "Desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "Documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "Pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
    "Music": "{4BD8D571-6D19-48D3-BE97-422220080E43}",
    "Videos": "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}",
    "Home": "{5E6C858F-0E22-4760-9AFE-EA3317B67173}",
}

_KNOWN_FOLDER_ALIASES = {
    "downloads": "Downloads",
    "download": "Downloads",
    "下载": "Downloads",
    "下载文件夹": "Downloads",
    "desktop": "Desktop",
    "桌面": "Desktop",
    "documents": "Documents",
    "document": "Documents",
    "my documents": "Documents",
    "文档": "Documents",
    "我的文档": "Documents",
    "pictures": "Pictures",
    "picture": "Pictures",
    "图片": "Pictures",
    "music": "Music",
    "音乐": "Music",
    "videos": "Videos",
    "video": "Videos",
    "movies": "Videos",
    "movie": "Videos",
    "视频": "Videos",
    "影片": "Videos",
    "home": "Home",
    "home folder": "Home",
    "profile": "Home",
    "主文件夹": "Home",
}

_DRIVE_ABSOLUTE = re.compile(r"^[A-Za-z]:[\\/]")
_URL_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]+:")
_SHELL_META = re.compile(r'[&|;<>^`"]|\$\(|\$\{')
_EXACT_EXE_BASENAME = re.compile(r"""^[^\\/:*?"<>|&;^`]+?\.exe$""", re.IGNORECASE)
_EXEC_WITH_ARGUMENTS = re.compile(
    r"\.(?:exe|com|bat|cmd|msi|ps1|vbs|js|wsf|hta|scr|pif|lnk|url|py|pyw|sh)\s+\S",
    re.IGNORECASE,
)

# A directory with one of these suffixes is rejected too: the user asked for
# folders and apps, never files or script/executable paths.
_BLOCKED_PATH_SUFFIXES = frozenset(
    {
        ".exe", ".com", ".bat", ".cmd", ".msi", ".msp", ".msc", ".scr", ".pif",
        ".ps1", ".psm1", ".psd1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh",
        ".hta", ".lnk", ".url", ".reg", ".cpl", ".appref-ms", ".py", ".pyw",
        ".sh", ".bash", ".zsh", ".pl", ".rb",
    }
)


def _has_control(text: str) -> bool:
    return any(not ch.isprintable() for ch in text)


def _validate_open_text(name: str) -> str:
    if not isinstance(name, str):
        raise OpenError("open target must be a string")
    if any(not ch.isprintable() for ch in name):
        raise OpenError("open target contains control characters")
    text = name.strip()
    if not text:
        raise OpenError("open target is empty")
    if "://" in text or _URL_SCHEME.match(text):
        raise OpenError("open does not allow URLs or URI schemes")
    if text.replace("/", "\\").startswith("\\\\"):
        raise OpenError("open does not allow UNC or device paths")
    if _SHELL_META.search(text):
        raise OpenError("open target contains command-line characters")
    if _EXEC_WITH_ARGUMENTS.search(text):
        raise OpenError("open target may not include command-line arguments")
    return text


def _normalize_absolute_path(value: PathLike) -> str:
    if isinstance(value, os.PathLike):
        value = os.fspath(value)
    if not isinstance(value, str):
        raise OpenError("open path must be a string")
    if not value or _has_control(value):
        raise OpenError("open path is empty or contains control characters")
    if value != value.strip():
        raise OpenError("open path has leading or trailing whitespace")
    if "://" in value or _URL_SCHEME.match(value):
        raise OpenError("open does not allow URLs or URI schemes")
    if _SHELL_META.search(value):
        raise OpenError("open target contains command-line characters")
    if _EXEC_WITH_ARGUMENTS.search(value):
        raise OpenError("open target may not include command-line arguments")

    text = value.replace("/", "\\")
    if text.startswith("\\\\"):
        raise OpenError("open does not allow UNC or device paths")
    if not _DRIVE_ABSOLUTE.match(text):
        raise OpenError(f"open requires an absolute local drive path: {value}")
    if ":" in text[2:]:
        raise OpenError("open path contains an unsupported ':'")
    if any(part == ".." for part in text.split("\\")[1:]):
        raise OpenError("open path may not contain '..'")
    if any(ch in text for ch in "*?"):
        raise OpenError("open path may not contain wildcards")

    normalized = ntpath.normpath(text)
    if not _DRIVE_ABSOLUTE.match(normalized):
        raise OpenError(f"open requires an absolute local drive path: {value}")
    return normalized


def _has_blocked_suffix(path: str) -> bool:
    leaf = ntpath.basename(path.rstrip("\\"))
    return bool(leaf) and ntpath.splitext(leaf)[1].casefold() in _BLOCKED_PATH_SUFFIXES


def _validate_folder_path(
    value: PathLike,
    *,
    is_folder: Callable[[str], bool] | None = None,
    resolve_links: bool = True,
) -> str:
    path = _normalize_absolute_path(value)
    if _has_blocked_suffix(path):
        raise OpenError("open only accepts folders, not executable or script paths")

    checker = is_folder or os.path.isdir
    if not checker(path):
        raise OpenError(f"open folder does not exist or is not a folder: {path}")

    # Follow reparse points/symlinks on the real platform so a local-looking
    # link cannot redirect the launch to a UNC or device path.
    if resolve_links and is_folder is None and sys.platform == "win32":
        resolved = _normalize_absolute_path(os.path.realpath(path))
        if _has_blocked_suffix(resolved):
            raise OpenError("open only accepts folders, not executable or script paths")
        if not os.path.isdir(resolved):
            raise OpenError(f"open folder does not exist or is not a folder: {resolved}")
        path = resolved
    return path


def _validate_app_path(
    value: PathLike,
    *,
    expected_basename: str | None = None,
    is_file: Callable[[str], bool] | None = None,
    resolve_links: bool = True,
) -> str:
    path = _normalize_absolute_path(value)
    if not path.casefold().endswith(".exe"):
        raise OpenError("open only launches mapped .exe applications")
    if expected_basename is not None:
        if ntpath.basename(path).casefold() != expected_basename.casefold():
            raise OpenError(
                f"App Paths entry basename does not match {expected_basename!r}"
            )

    checker = is_file or os.path.isfile
    if not checker(path):
        raise OpenError(f"application executable does not exist: {path}")

    if resolve_links and is_file is None and sys.platform == "win32":
        resolved = _normalize_absolute_path(os.path.realpath(path))
        if not resolved.casefold().endswith(".exe") or not os.path.isfile(resolved):
            raise OpenError(f"application executable does not exist: {path}")
        path = resolved
    return path


def _win32_directory(
    function_name: str,
    *,
    env_names: tuple[str, ...],
    fallback: str,
) -> str:
    if sys.platform == "win32":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_directory = getattr(kernel32, function_name)
        get_directory.argtypes = [ctypes.c_wchar_p, ctypes.c_uint]
        get_directory.restype = ctypes.c_uint
        buffer = ctypes.create_unicode_buffer(32768)
        length = get_directory(buffer, len(buffer))
        if 0 < length < len(buffer):
            return ntpath.normpath(buffer.value)

    for env_name in env_names:
        value = os.environ.get(env_name)
        if value and _DRIVE_ABSOLUTE.match(value.replace("/", "\\")):
            return ntpath.normpath(value.replace("/", "\\"))
    return fallback


def windows_directory() -> str:
    """Return the absolute Windows directory without consulting PATH/CWD."""
    return _win32_directory(
        "GetWindowsDirectoryW",
        env_names=("SystemRoot", "WINDIR"),
        fallback=r"C:\Windows",
    )


def system_directory() -> str:
    """Return the absolute system directory without consulting PATH/CWD."""
    if sys.platform == "win32":
        return _win32_directory(
            "GetSystemDirectoryW",
            env_names=(),
            fallback=ntpath.join(windows_directory(), "System32"),
        )
    return ntpath.join(windows_directory(), "System32")


def _guid_structure(guid_text: str):
    """Build a Win32 GUID ctypes value from a ``{...}`` registry string."""
    value = uuid.UUID(guid_text)

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_uint32),
            ("Data2", ctypes.c_uint16),
            ("Data3", ctypes.c_uint16),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    return GUID(
        value.time_low,
        value.time_mid,
        value.time_hi_version,
        (ctypes.c_ubyte * 8)(*value.bytes[8:]),
    )


def _shget_known_folder_path(guid_text: str, label: str) -> str:
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    ole32 = ctypes.WinDLL("ole32", use_last_error=True)
    guid = _guid_structure(guid_text)
    output = ctypes.c_void_p()

    get_path = shell32.SHGetKnownFolderPath
    get_path.argtypes = [
        ctypes.POINTER(type(guid)),
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    get_path.restype = ctypes.c_long

    result = get_path(ctypes.byref(guid), 0, None, ctypes.byref(output))
    if result != 0:
        state = f"0x{result & 0xFFFFFFFF:08X}"
        raise OpenError(
            f"SHGetKnownFolderPath failed for {label}: HRESULT {state}"
        )
    try:
        if not output.value:
            raise OpenError(f"SHGetKnownFolderPath returned no path for {label}")
        return ctypes.wstring_at(output.value)
    finally:
        if output.value:
            free = ole32.CoTaskMemFree
            free.argtypes = [ctypes.c_void_p]
            free.restype = None
            free(output)


def known_folder_path(folder: str) -> str:
    """Resolve a canonical or aliased Known Folder with its Windows redirect."""
    if not isinstance(folder, str):
        raise OpenError("known folder name must be a string")
    canonical = _KNOWN_FOLDER_ALIASES.get(folder.strip().casefold())
    if canonical is None:
        raise OpenError(f"unknown Known Folder: {folder}")
    if sys.platform != "win32":
        raise OpenError("Known Folders are only available on Windows")
    return _shget_known_folder_path(_KNOWN_FOLDER_IDS[canonical], canonical)


def app_path_for(exe_name: str) -> str | None:
    """Look up an exact ``*.exe`` basename under HKCU, then HKLM App Paths."""
    if not _is_exact_exe_basename(exe_name) or sys.platform != "win32":
        return None

    import winreg

    subkey = (
        r"Software\Microsoft\Windows\CurrentVersion\App Paths" + "\\" + exe_name
    )
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, subkey) as key:
                value, _ = winreg.QueryValueEx(key, "")
        except OSError:
            continue
        if not isinstance(value, str) or not value:
            continue
        # Validate the complete registry value as one executable path. A value
        # carrying switches or extra arguments fails the existence/basename
        # checks and is never split into argv.
        return _validate_app_path(value, expected_basename=exe_name)
    return None


def _is_exact_exe_basename(text: str) -> bool:
    if not isinstance(text, str) or not text or text != text.strip():
        return False
    if _has_control(text) or _SHELL_META.search(text):
        return False
    return bool(_EXACT_EXE_BASENAME.fullmatch(text))


def _resolve_whitelisted_app(
    name: str,
    *,
    windows_dir: PathLike | None,
    system_dir: PathLike | None,
    is_file: Callable[[str], bool] | None,
) -> OpenTarget:
    _display, area, exe_name = _APP_ALIASES[name.casefold()]
    if area == "windows":
        base = windows_dir if windows_dir is not None else windows_directory()
    else:
        base = system_dir if system_dir is not None else system_directory()
    base_path = _normalize_absolute_path(base)
    candidate = ntpath.join(base_path, exe_name)
    path = _validate_app_path(
        candidate,
        expected_basename=exe_name,
        is_file=is_file,
        resolve_links=is_file is None,
    )
    return OpenTarget("app", path, "whitelist")


def _resolve_known_folder(
    canonical: str,
    *,
    lookup: Callable[[str], PathLike | None] | None,
    is_folder: Callable[[str], bool] | None,
) -> OpenTarget:
    resolver = lookup or known_folder_path
    raw = resolver(canonical)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raise OpenError(f"Known Folder is unavailable: {canonical}")
    path = _validate_folder_path(
        raw,
        is_folder=is_folder,
        resolve_links=is_folder is None and lookup is None,
    )
    return OpenTarget("folder", path, "known_folder")


def _expand_tilde_path(name: str, home: PathLike | None) -> str:
    if home is None:
        home_value: PathLike = os.path.expanduser("~")
        if home_value == "~":
            raise OpenError("user home folder is unavailable")
    else:
        home_value = home

    home_path = _normalize_absolute_path(home_value)
    if name == "~":
        return home_path
    if not name.startswith(("~/", "~\\")):
        raise OpenError("only ~/ paths are supported for the home folder")

    rest = name[2:]
    if rest.startswith(("\\", "/")):
        raise OpenError("open does not allow UNC or device paths")
    rest = rest.replace("/", "\\")
    if not rest:
        return home_path
    if ":" in rest:
        raise OpenError("open path contains an unsupported ':'")
    if any(part == ".." for part in rest.split("\\")):
        raise OpenError("open path may not contain '..'")
    if any(ch in rest for ch in "*?"):
        raise OpenError("open path may not contain wildcards")
    return _normalize_absolute_path(ntpath.join(home_path, rest))


def resolve_open_target(
    name: str,
    *,
    windows_dir: PathLike | None = None,
    system_dir: PathLike | None = None,
    home: PathLike | None = None,
    known_folder_lookup: Callable[[str], PathLike | None] | None = None,
    app_path_lookup: Callable[[str], PathLike | None] | None = None,
    is_folder: Callable[[str], bool] | None = None,
    is_file: Callable[[str], bool] | None = None,
) -> OpenTarget:
    """Strictly resolve an ``open`` argument without launching anything.

    The injected callbacks and directories make resolution deterministic in
    tests. Production callers leave them unset so resolution uses the real
    Windows directories, Known Folder API, App Paths registry, and file
    system.
    """
    if not isinstance(name, str):
        raise OpenError("open target must be a string")
    if _has_control(name):
        raise OpenError("open target contains control characters")
    from ..open_links import instant_link, link_error

    text = name.strip()
    # A drive letter is a path, even though the shared URL recognizer treats
    # any leading scheme-like prefix as a candidate link.
    link = None if _DRIVE_ABSOLUTE.match(text) else instant_link(text)
    if link is not None:
        scheme = link.partition(":")[0].casefold()
        if scheme not in {"http", "https"}:
            raise OpenError("open only allows HTTP or HTTPS web addresses")
        error = link_error(link)
        if error:
            raise OpenError(error)
        return OpenTarget("url", link, "url")
    text = _validate_open_text(text)
    key = text.casefold()

    if key in _APP_ALIASES:
        return _resolve_whitelisted_app(
            key,
            windows_dir=windows_dir,
            system_dir=system_dir,
            is_file=is_file,
        )

    canonical_folder = _KNOWN_FOLDER_ALIASES.get(key)
    if canonical_folder is not None:
        return _resolve_known_folder(
            canonical_folder,
            lookup=known_folder_lookup,
            is_folder=is_folder,
        )

    if text == "~" or text.startswith(("~/", "~\\")):
        path = _expand_tilde_path(text, home)
        folder = _validate_folder_path(
            path,
            is_folder=is_folder,
            resolve_links=is_folder is None,
        )
        return OpenTarget("folder", folder, "path")

    if _DRIVE_ABSOLUTE.match(text.replace("/", "\\")):
        folder = _validate_folder_path(
            text,
            is_folder=is_folder,
            resolve_links=is_folder is None,
        )
        return OpenTarget("folder", folder, "path")

    if _is_exact_exe_basename(text):
        lookup = app_path_lookup or app_path_for
        raw = lookup(text)
        if raw is None:
            raise OpenError(f"application is not registered in App Paths: {text}")
        path = _validate_app_path(
            raw,
            expected_basename=text,
            is_file=is_file,
            resolve_links=is_file is None and app_path_lookup is None,
        )
        return OpenTarget("app", path, "app_paths")

    raise OpenError(f"open target not found: {text}")


def _validate_target_lexically(target: OpenTarget) -> str:
    if not isinstance(target, OpenTarget):
        raise OpenError("open launcher requires an OpenTarget")
    if target.kind == "app":
        path = _normalize_absolute_path(target.path)
        if not path.casefold().endswith(".exe"):
            raise OpenError("open only launches .exe applications")
        return path
    if target.kind == "folder":
        path = _normalize_absolute_path(target.path)
        if _has_blocked_suffix(path):
            raise OpenError("open only accepts folders, not files or scripts")
        return path
    if target.kind == "url":
        from ..open_links import link_error

        if not isinstance(target.path, str) or target.path != target.path.strip() or _has_control(target.path):
            raise OpenError("open URL must be a printable address without surrounding whitespace")
        scheme = target.path.partition(":")[0].casefold()
        if scheme not in {"http", "https"}:
            raise OpenError("open only allows HTTP or HTTPS web addresses")
        error = link_error(target.path)
        if error:
            raise OpenError(error)
        return target.path
    raise OpenError(f"unsupported open target kind: {target.kind!r}")


def launch_open_target(
    target: OpenTarget,
    *,
    launcher: Callable[[str], object] | None = None,
    no_activate: bool = False,
) -> None:
    """Launch a resolved target with no shell and no extra arguments.

    The default launcher is ``os.startfile(path)``. URLs use the registered
    HTTP/HTTPS handler. In Background mode,
    ``no_activate`` asks the Windows shell to show the target without taking
    foreground focus. A custom launcher is accepted for tests; it receives
    only the single validated path.
    """
    if launcher is not None:
        launcher(_validate_target_lexically(target))
        return

    if target.kind == "url":
        path = _validate_target_lexically(target)
    elif target.kind == "app":
        path = _validate_app_path(target.path, resolve_links=True)
    elif target.kind == "folder":
        path = _validate_folder_path(target.path, resolve_links=True)
    else:
        raise OpenError(f"unsupported open target kind: {target.kind!r}")

    startfile = getattr(os, "startfile", None)
    if startfile is None:
        raise OpenError("os.startfile is not available on this platform")
    # One path argument only. os.startfile invokes ShellExecute without a
    # command interpreter, so no quoting, expansion, or argument parsing occurs.
    # SW_SHOWNOACTIVATE preserves the foreground app in Background mode.
    if no_activate:
        startfile(path, show_cmd=4)
    else:
        startfile(path)


def open_windows_target(
    name: str,
    *,
    launcher: Callable[[str], object] | None = None,
    windows_dir: PathLike | None = None,
    system_dir: PathLike | None = None,
    home: PathLike | None = None,
    known_folder_lookup: Callable[[str], PathLike | None] | None = None,
    app_path_lookup: Callable[[str], PathLike | None] | None = None,
    is_folder: Callable[[str], bool] | None = None,
    is_file: Callable[[str], bool] | None = None,
) -> OpenTarget:
    """Resolve and launch one safe Windows target, returning what was opened."""
    target = resolve_open_target(
        name,
        windows_dir=windows_dir,
        system_dir=system_dir,
        home=home,
        known_folder_lookup=known_folder_lookup,
        app_path_lookup=app_path_lookup,
        is_folder=is_folder,
        is_file=is_file,
    )
    launch_open_target(target, launcher=launcher)
    return target
