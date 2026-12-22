"""Windows discovery and browser sign-in for Freefall's ChatGPT plan provider.

Run only a native, signed Codex executable. Never run a shell shim or open
Codex's account files. The desktop receives a status category, never CLI output.
"""

from __future__ import annotations

import ctypes
import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import Iterable

# Fixed script, no interpolated paths. Use only the system PowerShell and its
# system modules. Reject replaceable files and directories, including junctions.
_VERIFY = r"""
$ErrorActionPreference = 'Stop'
$trusted = @(
    [Security.Principal.WindowsIdentity]::GetCurrent().User.Value,
    'S-1-5-18', 'S-1-5-32-544',
    'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464'
)
$node = Get-Item -Force -LiteralPath $env:FREEFALL_VERIFY_EXE
$depth = 0
while ($node) {
    if ($node.Attributes -band [IO.FileAttributes]::ReparsePoint) { exit 1 }
    $acl = Get-Acl -LiteralPath $node.FullName
    $sid = [Security.Principal.SecurityIdentifier]
    if ($acl.GetOwner($sid).Value -notin $trusted) { exit 1 }
    $rules = $acl.GetAccessRules($true, $true, $sid)
    if (!$rules.Count) { exit 1 }
    # DELETE, DELETE_CHILD, WRITE_DAC, WRITE_OWNER, GENERIC_ALL and GENERIC_WRITE.
    $mask = 0x500D0040
    # Also reject writes to the file or creation of siblings in the executable folder.
    if ($depth -le 1) { $mask = $mask -bor 0x116 }
    foreach ($rule in $rules) {
        if ($rule.AccessControlType -ne 'Allow' -or
            ($rule.PropagationFlags -band [Security.AccessControl.PropagationFlags]::InheritOnly)) { continue }
        if ($rule.IdentityReference.Value -notin $trusted -and ($rule.FileSystemRights.value__ -band $mask)) { exit 1 }
    }
    $node = if ($depth -eq 0) { $node.Directory } else { $node.Parent }
    $depth++
}
$sig = Get-AuthenticodeSignature -LiteralPath $env:FREEFALL_VERIFY_EXE
if ($sig.Status -ne 'Valid') { exit 1 }
$name = $sig.SignerCertificate.GetNameInfo([Security.Cryptography.X509Certificates.X509NameType]::SimpleName, $false)
if ($name -notin 'OpenAI OpCo, LLC', 'OpenAI, L.L.C.') { exit 1 }
'verified'
"""


def system_directory() -> Path:
    buf = ctypes.create_unicode_buffer(32768)
    if not 0 < ctypes.windll.kernel32.GetSystemDirectoryW(buf, len(buf)) < len(buf):
        raise OSError("Windows system directory unavailable")
    return Path(buf.value)


def trusted(path: Path) -> bool:
    if not path.is_absolute() or path.name.lower() != "codex.exe" or len(path.drive) != 2 or ".." in path.parts:
        return False
    try:
        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) != 3 or not path.is_file():
            return False  # local fixed disks only
        system = system_directory()
        ps = system / "WindowsPowerShell/v1.0"
        result = subprocess.run(
            [str(ps / "powershell.exe"), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _VERIFY],
            cwd=system,
            env={
                "SYSTEMROOT": str(system.parent),
                "WINDIR": str(system.parent),
                "PATH": str(system),
                "PSModulePath": str(ps / "Modules"),
                "FREEFALL_VERIFY_EXE": str(path),
            },
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return result.returncode == 0 and result.stdout.strip() == b"verified"
    except (OSError, subprocess.SubprocessError):
        return False


def candidates(home: Path, path: str) -> Iterable[Path]:
    for folder in (home / ".local/bin", home / ".cargo/bin", home / "AppData/Local/Programs/Codex"):
        yield folder / "codex.exe"
    npm = home / "AppData/Roaming/npm/node_modules/@openai/codex"
    arm = platform.machine().lower() in ("arm64", "aarch64")
    arch = "aarch64" if arm else "x86_64"
    package = "codex-win32-arm64" if arm else "codex-win32-x64"
    binary = f"vendor/{arch}-pc-windows-msvc/codex/codex.exe"
    yield npm / "node_modules/@openai" / package / binary
    yield npm / binary
    for folder in path.split(os.pathsep):
        if folder and Path(folder).is_absolute() and Path(folder) != Path.cwd():
            yield Path(folder) / "codex.exe"
    for root in (home / ".vscode/extensions", home / ".vscode-insiders/extensions"):
        yield from sorted(root.glob(f"openai.chatgpt-*-win32-*/bin/windows-{arch}/codex.exe"), reverse=True)


def find(explicit: str, home: Path, path: str) -> str | None:
    options = [Path(explicit)] if explicit else candidates(home, path)
    return next((str(p) for p in options if trusted(p)), None)


def account(action: str) -> str:
    from . import chatgpt

    codex = chatgpt.find_codex()
    if not codex:
        return "missing"
    if action == "login":
        try:
            subprocess.run(
                [codex, "login"],
                cwd=Path.home(),
                env=chatgpt.child_env(codex),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=180,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except subprocess.TimeoutExpired:
            return "timeout"
        except OSError:
            return "unknown"
    return chatgpt.login_status(codex)


if __name__ == "__main__":
    if sys.platform != "win32" or sys.argv[1:] not in (["status"], ["login"]):
        raise SystemExit(2)
    print(account(sys.argv[1]))
