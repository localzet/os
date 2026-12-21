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


def build_user_data(password_hash: str) -> str:
    return "#cloud-config\n" + yaml.safe_dump(
        build_autoinstall_config(password_hash), sort_keys=False,
    )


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
                r"boot=casper console=tty0 console=ttyS0,115200n8 ds=nocloud autoinstall",
                line,
                count=1,
            )
            count += 1
        result.append(line)
    if count == 0:
        raise ValueError("Ubuntu GRUB config has no boot=casper Linux entry")
    destination.write_text("".join(result), encoding="utf-8")


def build_cidata_seed_iso(seed_dir: Path, seed_iso: Path) -> None:
    subprocess.run(
        ["xorriso", "-as", "mkisofs", "-output", str(seed_iso),
         "-volid", "CIDATA", "-joliet", "-rock", str(seed_dir)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def prepare_autoinstall_iso(source_iso: Path, output_iso: Path, seed_iso: Path,
                            scratch: Path, *, retain_test_password: bool = False) -> str | None:
    """Build isolated media; optionally return the synthetic token in memory.

    This is only for the detached scratch TTY check. Both on-media configs
    contain the crypt hash, never the clear token; OpenSSL reads it on stdin.
    """
    seed_dir = scratch / "nocloud"
    seed_dir.mkdir()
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
    if re.search(r"(?:^|\s)/nocloud/", listing, re.MULTILINE):
        raise ValueError("Source ISO already contains /nocloud files")
    password = secrets.token_urlsafe(32)
    hashed = subprocess.run(
        ["openssl", "passwd", "-6", "-stdin"], input=password + "\n",
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    retained = password if retain_test_password else None
    password = ""
    autoinstall.write_text(
        yaml.safe_dump(build_autoinstall_config(hashed)["autoinstall"], sort_keys=False),
        encoding="utf-8",
    )
    (seed_dir / "user-data").write_text(build_user_data(hashed), encoding="utf-8")
    (seed_dir / "meta-data").write_text(
        "instance-id: localzet-subiquity-test\n", encoding="utf-8",
    )
    hashed = ""
    checksums = [line for line in md5.read_text(encoding="utf-8").splitlines()
                 if not re.search(r"\s+\./boot/grub/grub\.cfg", line)]
    import hashlib
    checksums.append(f"{hashlib.md5(grub.read_bytes()).hexdigest()}  ./boot/grub/grub.cfg")
    md5.write_text("\n".join(checksums) + "\n", encoding="utf-8")
    build_cidata_seed_iso(seed_dir, seed_iso)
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
    return retained
