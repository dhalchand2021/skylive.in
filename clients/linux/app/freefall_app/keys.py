"""API keys in the desktop keyring (Secret Service: GNOME Keyring, KWallet,
KeePassXC), as the Mac app keeps them in the Keychain. Never in a file.
"""

from __future__ import annotations

from collections.abc import Callable

import gi

try:
    gi.require_version("Secret", "1")
    from gi.repository import Secret
except (ValueError, ImportError):
    Secret = None

from gi.repository import GLib

UNAVAILABLE = (
    "No keyring on this desktop (libsecret). Export the key in the shell you start Freefall from, "
    "for example OPENAI_API_KEY."
)


class Keyring:
    def __init__(self):
        self._schema = Secret and Secret.Schema.new(
            "ai.freefall.app", Secret.SchemaFlags.NONE, {"account": Secret.SchemaAttributeType.STRING}
        )

    @property
    def available(self) -> bool:
        return self._schema is not None

    def lookup(self, accounts: list[str], done: Callable[[dict[str, str]], None]) -> None:
        """The saved keys among `accounts`. A locked keyring asks the user first."""
        found: dict[str, str] = {}
        if not self.available or not accounts:
            done(found)
            return
        left = list(accounts)

        def got(_source, result, account):
            try:
                if value := Secret.password_lookup_finish(result):
                    found[account] = value
            except GLib.Error:
                pass  # no service, or the user left it locked: the brain names the missing key
            left.remove(account)
            if not left:
                done(found)

        for account in accounts:
            Secret.password_lookup(self._schema, {"account": account}, None, got, account)

    def save(self, account: str, key: str, done: Callable[[str], None]) -> None:
        """`done` gets "" or why it was not saved."""
        if not self.available:
            done(UNAVAILABLE)
            return

        def stored(_source, result):
            try:
                Secret.password_store_finish(result)
                done("")
            except GLib.Error as e:
                done(f"The keyring did not save it: {e.message}")

        label = f"Freefall: {account}"
        Secret.password_store(self._schema, {"account": account}, Secret.COLLECTION_DEFAULT, label, key, None, stored)
