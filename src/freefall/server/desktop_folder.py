"""A single, explicit macOS Desktop mkdir. Never accept a path or model command."""

import os
import re
import stat
from pathlib import Path

from ..instant import InstantError

_REQUEST = re.compile(
    r"(?:(?:can|could|would) you )?(?:please )?(?:create|make) (?:a |one )?(?:new )?folder"
    r"(?: (?:called|named) (?P<before>.+?))? on (?:the |my )?desktop"
    r"(?: (?:called|named) (?P<after>.+?))?(?: please)?[.?!]?",
    re.I,
)


def match(text):
    m = _REQUEST.fullmatch(text.strip())
    if not m:
        return None
    if m["before"] and m["after"]:
        return ""
    name = m["before"] or m["after"]
    if name is None:
        return True  # Finder-style automatic numbering
    if (name[0], name[-1]) in [('"', '"'), ("“", "”"), ("'", "'")]:
        name = name[1:-1]
    if not valid(name) or re.search(
        r"\b(?:and then|then|instead|unless|if|but|and (?:open|delete|move|copy|create|make|send))\b", name, re.I
    ):
        return ""
    return name


def valid(name):
    return (
        isinstance(name, str)
        and 0 < len(name) <= 80
        and len(name.encode()) <= 240
        and name == name.strip()
        and name[0].isalnum()
        and not name.endswith(".")
        and all(c.isalnum() or c in " ._()-" for c in name)
    )


def create(name, desktop=None):
    if name is not True and not valid(name):
        raise InstantError("Please give one simple folder name without a path or extra instructions.")
    created = False
    try:
        fd = os.open(desktop or Path.home() / "Desktop", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for n in range(1, 1001):
                leaf = ("untitled folder" if n == 1 else f"untitled folder {n}") if name is True else name
                try:
                    os.mkdir(leaf, mode=0o755, dir_fd=fd)
                except FileExistsError:
                    if name is not True:
                        raise InstantError(
                            "That name is already in use on the Desktop. Nothing was replaced."
                        ) from None
                    continue
                created = True
                if stat.S_ISDIR(os.stat(leaf, dir_fd=fd, follow_symlinks=False).st_mode):
                    return leaf
                break
        finally:
            os.close(fd)
    except OSError as exc:
        if not created:
            if isinstance(exc, PermissionError):
                raise InstantError(
                    "Desktop access was denied. Check Freefall in Privacy & Security under Files and Folders."
                ) from None
            raise InstantError(
                "I could not create the folder. Check the Desktop location and available space."
            ) from None
    if created:
        raise InstantError("I could not verify the new folder. Check the Desktop before retrying.")
    raise InstantError("Please choose a specific folder name. The automatic names are already in use.")
