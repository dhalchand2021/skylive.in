"""Disk formatting and wipe commands missed by the hard-deny rule.

mkfs and diskutil erase... were denied, but other formatters, wipefs -a and
the other diskutil erase verbs were allowed.
"""

from freefall.safety.gate import DENY_TEXT, normalize_for_deny


def test_linux_disk_format_and_wipe_commands_are_denied():
    for text in (
        "mke2fs -F /tmp/proof.bin",
        "/sbin/mke2fs -F /tmp/proof.bin",
        "mkdosfs /tmp/proof.bin",
        "mkntfs -F /tmp/proof.bin",
        "mkswap /tmp/proof.bin",
        "wipefs -a /tmp/proof.bin",
        "wipefs -af /dev/sda",
        "wipefs --all /dev/sda",
        "blkdiscard /dev/sda",
        "mkfs.ext4 -F /tmp/proof.bin",
    ):
        assert DENY_TEXT.search(normalize_for_deny(text)), text


def test_macos_diskutil_wipe_verbs_are_denied():
    for text in (
        "diskutil eraseDisk JHFS+ X /dev/disk2",
        "diskutil eraseVolume APFS X /dev/disk2",
        "diskutil secureErase 0 /dev/disk2",
        "diskutil zeroDisk /dev/disk2",
        "diskutil randomDisk 1 /dev/disk2",
        "diskutil reformat /dev/disk2",
        "diskutil partitionDisk /dev/disk2 1 GPT JHFS+ X 100%",
    ):
        assert DENY_TEXT.search(normalize_for_deny(text)), text


def test_disk_commands_that_only_inspect_stay_allowed():
    for text in (
        "wipefs /dev/sda",
        "wipefs -n /dev/sda",
        "diskutil list",
        "diskutil info /dev/disk2",
        "diskutil verifyVolume /dev/disk2",
    ):
        assert not DENY_TEXT.search(normalize_for_deny(text)), text
