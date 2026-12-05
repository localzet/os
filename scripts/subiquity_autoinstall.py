"""Build disposable-VM autoinstall media for the Ubuntu Desktop installer."""

from __future__ import annotations

import re
from pathlib import Path
import secrets
import subprocess

import yaml


TARGET_SERIAL = "LZ_INSTALL_TARGET"
KEEP_SERIAL = "LZ_KEEP_DISK"


def build_autoinstall_config(password_hash: str) -> dict[str, dict]:
    if not re.fullmatch(r"\$6\$[A-Za-z0-9./]{1,16}\$[A-Za-z0-9./]{86}", password_hash):
        raise ValueError("Expected an SHA-512 crypt password hash")
    config = {
        "autoinstall": {
            "version": 1,
            "source": {"id": "localzet-desktop"},
            "locale": "en_US.UTF-8",
            "keyboard": {"layout": "us"},
            "identity": {
                "hostname": "localzet-test",
                "username": "localzet-test",
                "password": password_hash,
            },
            "storage": {
                "layout": {
                    "name": "direct",
                    "match": {"serial": TARGET_SERIAL},
                }
            },
            "early-commands": [
                "echo LOCALZET_AUTOINSTALL_EARLY_COMMANDS_STARTED > /dev/ttyS0",
            ],
            "late-commands": [
                "curtin in-target --target=/target -- systemctl enable localzet-installed-test.service",
                "echo LOCALZET_AUTOINSTALL_LATE_COMMANDS_DONE > /dev/ttyS0",
            ],
            "shutdown": "poweroff",
        }
    }
    return config


def patch_grub_for_autoinstall(source: Path, destination: Path) -> None:
    text = source.read_text(encoding="utf-8")
    result: list[str] = []
    count = 0
    for line in text.splitlines(keepends=True):
        if re.match(r"^\s*linux(?:efi)?\s", line) and re.search(r"(?<!\S)boot=casper(?:\s|$)", line):
            if "autoinstall" in line or "subiquity.autoinstallpath=" in line:
                raise ValueError("Ubuntu GRUB entry already has an autoinstall data source")
            line = re.sub(
                r"(?<!\S)boot=casper",
                r"boot=casper console=tty0 console=ttyS0,115200n8 autoinstall",
                line,
                count=1,
            )
            count += 1
        result.append(line)
    if count == 0:
        raise ValueError("Ubuntu GRUB config has no boot=casper Linux entry")
    destination.write_text("".join(result), encoding="utf-8")


def prepare_autoinstall_iso(source_iso: Path, output_iso: Path, scratch: Path) -> None:
    """Build test-only media with Subiquity's supported root autoinstall.yaml."""
    grub = scratch / "grub.cfg"
    md5 = scratch / "md5sum.txt"
    autoinstall = scratch / "autoinstall.yaml"
    subprocess.run(
        ["xorriso", "-osirrox", "on", "-indev", str(source_iso),
         "-extract", "/boot/grub/grub.cfg", str(scratch / "source-grub.cfg"),
         "-extract", "/md5sum.txt", str(md5), "-end"],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    patch_grub_for_autoinstall(scratch / "source-grub.cfg", grub)
    # Refuse to shadow an existing installer configuration in the source ISO.
    listing = subprocess.run(
        ["xorriso", "-indev", str(source_iso), "-find", "/", "-type", "f"],
        check=True, capture_output=True, text=True,
    ).stdout
    if re.search(r"(?:^|\s)/autoinstall\.yaml(?:\s|$)", listing, re.MULTILINE):
        raise ValueError("Source ISO already contains /autoinstall.yaml")
    password = secrets.token_urlsafe(32)
    hashed = subprocess.run(
        ["openssl", "passwd", "-6", "-stdin"], input=password + "\n",
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    password = ""
    autoinstall.write_text(
        yaml.safe_dump(build_autoinstall_config(hashed)["autoinstall"], sort_keys=False),
        encoding="utf-8",
    )
    hashed = ""
    checksums = [line for line in md5.read_text(encoding="utf-8").splitlines()
                 if not re.search(r"\s+\./boot/grub/grub\.cfg", line)]
    import hashlib
    checksums.append(f"{hashlib.md5(grub.read_bytes()).hexdigest()}  ./boot/grub/grub.cfg")
    md5.write_text("\n".join(checksums) + "\n", encoding="utf-8")
    subprocess.run(
        ["xorriso", "-indev", str(source_iso), "-outdev", str(output_iso),
         "-boot_image", "any", "replay", "-boot_image", "any",
         "partition_cyl_align=all", "-overwrite", "on",
         "-map", str(grub), "/boot/grub/grub.cfg",
         "-map", str(md5), "/md5sum.txt",
         "-map", str(autoinstall), "/autoinstall.yaml",
         "-commit", "-end"],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
