"""Explicit Windows Credential Manager adapter. No fallback to a file backend."""
import getpass
import sys

VENDORS = {"openai", "openrouter", "anthropic", "gemini", "deepseek"}


def vault():
    if sys.platform != "win32":
        raise RuntimeError("Windows Credential Manager requires Windows")
    from keyring.backends.Windows import WinVaultKeyring
    return WinVaultKeyring()


def lookup(vendor):
    if vendor not in VENDORS or sys.platform != "win32":
        return None
    try:
        return vault().get_password("Freefall/" + vendor, vendor)
    except ImportError:
        return None


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("save", "remove") or sys.argv[2] not in VENDORS:
        raise SystemExit("Usage: python -m freefall.windows_vault save|remove openrouter")
    backend = vault()
    name = sys.argv[2]
    if sys.argv[1] == "save":
        if not sys.stdin.isatty():
            raise SystemExit("Use an interactive console")
        secret = getpass.getpass("Provider key: ")
        if not secret.strip():
            raise SystemExit("Empty key refused")
        backend.set_password("Freefall/" + name, name, secret)
    else:
        backend.delete_password("Freefall/" + name, name)
