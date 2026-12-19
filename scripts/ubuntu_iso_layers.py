#!/usr/bin/env python3
"""Resolve and rewrite Ubuntu Desktop layered ISO source metadata."""

from __future__ import annotations

import argparse
import ast
import re
from pathlib import Path, PurePosixPath
from typing import Iterable

import yaml


class IsoSourceError(ValueError):
    pass


class _CatalogLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        if not isinstance(node, yaml.MappingNode):
            return super().construct_mapping(node, deep=deep)
        self.flatten_mapping(node)
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in seen:
                raise IsoSourceError("Installer source metadata has a duplicate or non-string key")
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def _read_yaml(path: str | Path) -> dict:
    try:
        value = yaml.load(Path(path).read_text(encoding="utf-8"), Loader=_CatalogLoader)
    except (OSError, yaml.YAMLError) as exc:
        raise IsoSourceError(f"Cannot read installer source metadata: {exc}") from exc
    if isinstance(value, list):
        raise IsoSourceError("Legacy source-list catalogs have no explicit kernel metadata")
    if not isinstance(value, dict) or not isinstance(value.get("sources"), list):
        raise IsoSourceError("Installer source metadata must contain a sources list")
    return value


def _source_path(source: dict) -> str:
    value = source.get("path")
    if not isinstance(value, str):
        raise IsoSourceError("Default installer source has no path")
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or len(path.parts) != 1
        or path.name != value
        or value in {"", ".", ".."}
        or not re.fullmatch(r"[A-Za-z0-9._-]+\.squashfs", value)
    ):
        raise IsoSourceError(f"Unsafe installer source path: {value!r}")
    return value


def _default_install_source(document: dict) -> dict:
    defaults = [entry for entry in document["sources"] if isinstance(entry, dict) and entry.get("default") is True]
    if len(defaults) != 1:
        raise IsoSourceError(f"Expected exactly one default install source, found {len(defaults)}")
    source = defaults[0]
    if source.get("type") != "fsimage-layered":
        raise IsoSourceError(f"Unsupported default install source type: {source.get('type')!r}")
    source = dict(source)
    source["path"] = _source_path(source)
    return source


def load_install_source(path: str | Path) -> dict:
    return _default_install_source(_read_yaml(path))


def _available(paths: Iterable[str]) -> set[str]:
    result = set()
    for path in paths:
        normalized = str(path).strip().strip("'").lstrip("/")
        if normalized and "/" not in normalized:
            result.add(normalized)
        elif normalized.startswith("casper/") and normalized.count("/") == 1:
            result.add(normalized.removeprefix("casper/"))
    return result


def layer_paths(source: dict, available_paths: Iterable[str], locale: str = "ru") -> list[str]:
    path = _source_path(source)
    stem = path.removesuffix(".squashfs")
    parts = stem.split(".")
    if any(not part or part in {".", ".."} for part in parts):
        raise IsoSourceError(f"Invalid layered source name: {path!r}")
    layers = [".".join(parts[:index]) + ".squashfs" for index in range(1, len(parts) + 1)]
    available = _available(available_paths)
    missing = [layer for layer in layers if layer not in available]
    if missing:
        raise IsoSourceError(f"Install source layers missing from ISO: {', '.join(missing)}")
    if locale:
        if not re.fullmatch(r"[a-z0-9-]+", locale):
            raise IsoSourceError(f"Invalid locale layer: {locale!r}")
        locale_layer = f"{stem}.{locale}.squashfs"
        if locale_layer in available and locale_layer not in layers:
            layers.append(locale_layer)
    return layers


def live_layer_path(source: dict, available_paths: Iterable[str]) -> str:
    path = _source_path(source)
    candidate = path.removesuffix(".squashfs") + ".live.squashfs"
    available = _available(available_paths)
    if candidate in available:
        return candidate
    if path in available:
        return path
    raise IsoSourceError(f"Casper root layer missing from ISO: expected {candidate} or {path}")


def upstream_boot_layer(config: str | Path, initrd_default: str | Path | None = None) -> str:
    """Resolve the actual static Casper boot leaf from verified upstream GRUB.

    Never infer a live leaf from the default Subiquity source: Ubuntu can
    boot a different, deeper layer than the install-source catalog names.
    """
    text = Path(config).read_text(encoding="utf-8")
    text = re.sub(r"\\[ \t]*\r?\n", " ", text)
    default = None
    if initrd_default is not None:
        assignments = [line.strip() for line in Path(initrd_default).read_text(encoding="utf-8").splitlines()
                       if line.strip() and not line.lstrip().startswith("#")]
        if len(assignments) != 1 or not assignments[0].startswith("LAYERFS_PATH="):
            raise IsoSourceError("Expected one static initramfs LAYERFS_PATH assignment")
        default = _source_path({"path": assignments[0].split("=", 1)[1]})
    leaves = set()
    for line in text.splitlines():
        if not (re.match(r"^\s*linux(?:efi)?\s", line)
                and (re.match(r"^\s*linux(?:efi)?\s+/casper/vmlinuz(?:\s|$)", line)
                     or re.search(r"(?<!\S)boot=casper(?:\s|$)", line))):
            continue
        tokens = re.findall(r"(?<!\S)layerfs-path=([^\s]+)", line)
        if len(tokens) > 1 or (not tokens and default is None):
            raise IsoSourceError("Upstream Casper boot entry needs a unique static layerfs-path or verified initramfs default")
        leaves.add(_source_path({"path": tokens[0] if tokens else default}))
    if len(leaves) != 1:
        raise IsoSourceError(f"Expected exactly one upstream Casper boot leaf, found {sorted(leaves)}")
    return leaves.pop()


def rootfs_layer_paths(source: dict, available_paths: Iterable[str], locale: str = "ru",
                       *, boot_layer: str | None = None) -> list[str]:
    """Resolve install source and every prefix of the actual Live boot leaf."""
    available = tuple(available_paths)
    if boot_layer is None:
        # Legacy inspection callers can still ask about the catalog. Production
        # rootfs builds must supply the independently parsed upstream GRUB leaf.
        boot_layer = live_layer_path(source, available)
    install_chain = layer_paths(source, available, "")
    boot_chain = layer_paths({"path": boot_layer}, available, "")
    if boot_chain[:len(install_chain)] != install_chain:
        raise IsoSourceError("Default install source is not an ancestor of the upstream Casper boot leaf")
    # Keep locale of the chosen install source immediately above that source;
    # all remaining verified upstream boot layers retain their prefix order.
    return layer_paths(source, available, locale) + boot_chain[len(install_chain):]


def enable_desktop_bootstrap_autoinstall(module_path: str | Path) -> None:
    """Install the locally seeded Desktop Bootstrap before cloud-init checks for it."""
    path = Path(module_path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise IsoSourceError(f"Cannot read live cloud-init autoinstall module: {exc}") from exc

    assignment = re.compile(r"^([ \t]*LIVE_INSTALLER_SNAPS[ \t]*=[ \t]*)(\([^\n]*\))[ \t]*$", re.MULTILINE)
    matches = list(assignment.finditer(text))
    if len(matches) != 1:
        raise IsoSourceError("Expected exactly one LIVE_INSTALLER_SNAPS assignment in live cloud-init")
    match = matches[0]
    try:
        snap_names = ast.literal_eval(match.group(2))
    except (SyntaxError, ValueError) as exc:
        raise IsoSourceError("Unsupported LIVE_INSTALLER_SNAPS assignment in live cloud-init") from exc
    if not isinstance(snap_names, tuple) or not snap_names or any(not isinstance(name, str) for name in snap_names):
        raise IsoSourceError("Unsupported LIVE_INSTALLER_SNAPS value in live cloud-init")
    if "ubuntu-desktop-bootstrap" not in snap_names and not {
        "subiquity", "ubuntu-desktop-installer"
    }.issubset(snap_names):
        raise IsoSourceError("Unrecognized installer snap list in live cloud-init")

    wait_line = "    util.wait_for_snap_seeded(cloud)\n"
    list_line = '    snap_list, _ = subp.subp(["snap", "list"])\n'
    bootstrap_line = '    subp.subp(["/usr/lib/localzet/install-desktop-bootstrap.sh"])\n'
    if text.count(wait_line) != 1 or text.count(list_line) != 1:
        raise IsoSourceError("Unsupported Ubuntu autoinstall handler ordering")
    wait_index = text.index(wait_line)
    list_index = text.index(list_line)
    if wait_index >= list_index:
        raise IsoSourceError("Ubuntu autoinstall handler checks snaps before seed completion")
    if text.count(bootstrap_line) > 1:
        raise IsoSourceError("Ubuntu autoinstall handler contains duplicate bootstrap calls")

    changes: list[tuple[int, int, str]] = []
    if "ubuntu-desktop-bootstrap" not in snap_names:
        updated = (*snap_names, "ubuntu-desktop-bootstrap")
        changes.append((match.start(), match.end(), match.group(1) + repr(updated)))
    if bootstrap_line not in text:
        changes.append((list_index, list_index, bootstrap_line))
    if changes:
        for start, end, replacement in sorted(changes, reverse=True):
            text = text[:start] + replacement + text[end:]
        path.write_text(text, encoding="utf-8")


KERNEL_PACKAGE = re.compile(r"linux-[a-z0-9][a-z0-9+.-]{0,119}")
BRIDGE_KERNEL_REASONS = {"drivers", "zfs"}


def _version_two_kernel(document: dict) -> dict:
    # Pinned Bootstrap 665 Subiquity e3ba1544 supports v2 SourceCatalog +
    # KernelInfo. Its legacy list reader would silently select linux-generic.
    # This caller has already authenticated the base ISO containing the catalog.
    if type(document.get("version")) is not int or document["version"] != 2:
        raise IsoSourceError("Installer repack requires a version 2 source catalog")
    if set(document) != {"version", "kernel", "sources"}:
        raise IsoSourceError("Unexpected version 2 source catalog fields")
    kernel = document["kernel"]
    if not isinstance(kernel, dict) or set(kernel) - {"default", "bridge", "bridge_reasons"}:
        raise IsoSourceError("Unsupported kernel metadata in installer source catalog")
    default, bridge = kernel.get("default"), kernel.get("bridge")
    reasons = kernel.get("bridge_reasons", [])
    if not isinstance(default, str) or not KERNEL_PACKAGE.fullmatch(default):
        raise IsoSourceError("Installer source catalog has no valid default kernel package")
    if bridge is not None and (not isinstance(bridge, str) or not KERNEL_PACKAGE.fullmatch(bridge)):
        raise IsoSourceError("Installer source catalog has an invalid bridge kernel package")
    if (not isinstance(reasons, list)
            or not all(isinstance(reason, str) and reason in BRIDGE_KERNEL_REASONS for reason in reasons)
            or len(reasons) != len(set(reasons))
            or bool(reasons) != (bridge is not None)):
        raise IsoSourceError("Inconsistent bridge kernel metadata in installer source catalog")
    return kernel


def rewrite_install_sources(source_yaml: str | Path, output_yaml: str | Path, image_size: int) -> None:
    if type(image_size) is not int or image_size <= 0:
        raise IsoSourceError("Localzet image size must be positive")
    document = _read_yaml(source_yaml)
    kernel = _version_two_kernel(document)
    source = _default_install_source(document)
    variant = source.get("variant")
    if variant != "desktop":
        raise IsoSourceError("Default installer source is not the supported desktop variant")
    entry = {
        "default": True,
        "description": {
            "en": "The complete Localzet OS desktop.",
            "ru": "Полная настольная система Localzet OS.",
        },
        "id": "localzet-desktop",
        "name": {"en": "Localzet OS", "ru": "Localzet OS"},
        "path": "localzet.squashfs",
        "size": image_size,
        "type": "fsimage",
        "variant": variant,
    }
    # Keep kernel selection from the verified source catalog. The stock
    # source's locale-suffixed paths, layered variations and enhanced Secure
    # Boot labels describe assets not shipped by our single flattened image.
    rewritten = {"version": document["version"], "kernel": kernel, "sources": [entry]}
    Path(output_yaml).write_text(
        yaml.safe_dump(rewritten, allow_unicode=True, sort_keys=False), encoding="utf-8",
    )


def patch_grub_config(
    source: str | Path, destination: str | Path,
    layer_path: str = "localzet.live.squashfs",
) -> None:
    if not re.fullmatch(r"[A-Za-z0-9._-]+\.squashfs", layer_path):
        raise IsoSourceError(f"Unsafe Casper layer path: {layer_path!r}")
    try:
        text = Path(source).read_text(encoding="utf-8")
    except OSError as exc:
        raise IsoSourceError(f"Cannot read GRUB configuration: {exc}") from exc
    changed = 0
    output = []
    for line in text.splitlines(keepends=True):
        if re.match(r"^\s*linux(?:efi)?\s", line) and re.search(r"(?<!\S)boot=casper(?:\s|$)", line):
            layer_params = re.findall(r"(?<!\S)layerfs-path=[^\s]+", line)
            if len(layer_params) > 1:
                raise IsoSourceError("GRUB Linux entry contains duplicate layerfs-path parameters")
            if layer_params:
                replacement = f"layerfs-path={layer_path}"
                if layer_params[0] != replacement:
                    line = line.replace(layer_params[0], replacement, 1)
            else:
                line = re.sub(
                    r"(?<!\S)boot=casper",
                    f"boot=casper layerfs-path={layer_path}", line, count=1,
                )
            changed += 1
        output.append(line)
    if changed == 0:
        raise IsoSourceError("GRUB config has no Linux boot=casper entry to patch")
    Path(destination).write_text("".join(output), encoding="utf-8")


def append_kernel_parameter(source: str | Path, destination: str | Path, parameter: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9._-]+(?:=[A-Za-z0-9._-]+)?", parameter):
        raise IsoSourceError(f"Invalid GRUB kernel parameter: {parameter!r}")
    try:
        text = Path(source).read_text(encoding="utf-8")
    except OSError as exc:
        raise IsoSourceError(f"Cannot read GRUB configuration: {exc}") from exc
    changed = 0
    output = []
    for line in text.splitlines(keepends=True):
        if (re.match(r"^\s*linux(?:efi)?\s", line)
                and re.search(r"(?<!\S)boot=casper(?:\s|$)", line)):
            tokens = line.split()
            if parameter not in tokens:
                line = re.sub(
                    r"(?<!\S)boot=casper",
                    f"boot=casper {parameter}", line, count=1,
                )
            changed += 1
        output.append(line)
    if changed == 0:
        raise IsoSourceError("GRUB config has no Linux boot=casper entry to patch")
    Path(destination).write_text("".join(output), encoding="utf-8")


def boot_catalog_signature(path: str | Path) -> tuple[str, tuple[tuple, ...]]:
    """Return boot choices while ignoring addresses regenerated by xorriso."""
    catalog_path = None
    entries: dict[int, dict[str, str]] = {}
    for raw_line in Path(path).read_text(encoding="utf-8").splitlines():
        label, separator, value = raw_line.partition(":")
        if not separator:
            continue
        label = label.strip()
        fields = value.strip().split()
        if label == "El Torito cat path":
            if catalog_path is not None:
                raise IsoSourceError("El Torito report contains duplicate catalog paths")
            catalog_path = value.strip()
        elif label == "El Torito boot img":
            if len(fields) != 8:
                raise IsoSourceError(f"Malformed El Torito boot image row: {raw_line}")
            number, platform, bootable, emulation, segment, hard_disk, load_size, _lba = fields
            if not number.isdigit() or platform not in {"BIOS", "UEFI"} or bootable not in {"y", "n"}:
                raise IsoSourceError(f"Unsupported El Torito boot image row: {raw_line}")
            key = int(number)
            if key in entries:
                raise IsoSourceError(f"Duplicate El Torito boot image index: {number}")
            entries[key] = {
                "platform": platform,
                "bootable": bootable,
                "emulation": emulation,
                "segment": segment,
                "hard_disk": hard_disk,
                "load_size": load_size,
            }
        elif label in {"El Torito img path", "El Torito img opts"}:
            if len(fields) < 2 or not fields[0].isdigit():
                raise IsoSourceError(f"Malformed El Torito {label.removeprefix('El Torito ')} row: {raw_line}")
            key = int(fields[0])
            attribute = "path" if label.endswith("path") else "options"
            if attribute in entries.setdefault(key, {}):
                raise IsoSourceError(f"Duplicate El Torito image {attribute}: {key}")
            entries[key][attribute] = " ".join(fields[1:])

    if not catalog_path or not entries:
        raise IsoSourceError("El Torito report has no catalog path or boot images")
    platforms = [entry.get("platform") for entry in entries.values()]
    if platforms.count("BIOS") != 1 or platforms.count("UEFI") != 1:
        raise IsoSourceError("El Torito report must contain exactly one BIOS and one UEFI image")
    if any("platform" not in entry for entry in entries.values()):
        raise IsoSourceError("El Torito report contains an image path with no boot image")
    signature = tuple(
        (
            number, entry["platform"], entry["bootable"], entry["emulation"],
            entry["segment"], entry["hard_disk"], entry["load_size"],
            entry.get("path", ""), entry.get("options", ""),
        )
        for number, entry in sorted(entries.items())
    )
    return catalog_path, signature


def compare_boot_catalogs(original: str | Path, repacked: str | Path) -> None:
    before = boot_catalog_signature(original)
    after = boot_catalog_signature(repacked)
    if before == after:
        return

    same_except_uefi_alignment = (
        before[0] == after[0]
        and len(before[1]) == len(after[1])
        and all(
            old[:6] + old[7:] == new[:6] + new[7:]
            and _uefi_load_size_after_alignment(old, new)
            for old, new in zip(before[1], after[1])
        )
    )
    if not same_except_uefi_alignment:
        raise IsoSourceError(
            "Repacked ISO changed BIOS/UEFI boot choices. "
            f"Original={before!r}; repacked={after!r}"
        )


def _uefi_load_size_after_alignment(before: tuple, after: tuple) -> bool:
    if before[6] == after[6]:
        return True
    if before[1] != "UEFI":
        return False
    try:
        original_size = int(before[6])
        repacked_size = int(after[6])
    except (TypeError, ValueError):
        return False
    if original_size <= 1:
        return False
    # xorriso partition_cyl_align=all pads an appended EFI partition to this boundary.
    expected_size = ((original_size + 2047) // 2048) * 2048
    return repacked_size == expected_size


def _main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    layers_parser = subparsers.add_parser("layers")
    layers_parser.add_argument("metadata")
    layers_parser.add_argument("file_list")
    layers_parser.add_argument("--locale", default="ru")
    rootfs_layers_parser = subparsers.add_parser("rootfs-layers")
    rootfs_layers_parser.add_argument("metadata")
    rootfs_layers_parser.add_argument("file_list")
    rootfs_layers_parser.add_argument("--locale", default="ru")
    rootfs_layers_parser.add_argument("--boot-config", required=True, help="GRUB config extracted from the verified upstream ISO")
    rootfs_layers_parser.add_argument("--initrd-default", help="Extracted verified Casper conf/conf.d/default-layer.conf")
    live_parser = subparsers.add_parser("live-layer")
    live_parser.add_argument("metadata")
    live_parser.add_argument("file_list")
    source_parser = subparsers.add_parser("source-path")
    source_parser.add_argument("metadata")
    rewrite_parser = subparsers.add_parser("rewrite")
    rewrite_parser.add_argument("metadata")
    rewrite_parser.add_argument("output")
    rewrite_parser.add_argument("image_size", type=int)
    grub_parser = subparsers.add_parser("patch-grub")
    grub_parser.add_argument("source")
    grub_parser.add_argument("output")
    grub_parser.add_argument("--layer", default="localzet.live.squashfs")
    parameter_parser = subparsers.add_parser("append-kernel-parameter")
    parameter_parser.add_argument("source")
    parameter_parser.add_argument("output")
    parameter_parser.add_argument("parameter")
    bootstrap_parser = subparsers.add_parser("enable-desktop-bootstrap-autoinstall")
    bootstrap_parser.add_argument("module")
    boot_parser = subparsers.add_parser("compare-boot-catalogs")
    boot_parser.add_argument("original")
    boot_parser.add_argument("repacked")
    args = parser.parse_args()
    try:
        if args.command == "layers":
            source = load_install_source(args.metadata)
            paths = Path(args.file_list).read_text(encoding="utf-8").splitlines()
            print("\n".join(layer_paths(source, paths, args.locale)))
        elif args.command == "rootfs-layers":
            source = load_install_source(args.metadata)
            paths = Path(args.file_list).read_text(encoding="utf-8").splitlines()
            print("\n".join(rootfs_layer_paths(source, paths, args.locale,
                                            boot_layer=upstream_boot_layer(args.boot_config, args.initrd_default))))
        elif args.command == "live-layer":
            source = load_install_source(args.metadata)
            paths = Path(args.file_list).read_text(encoding="utf-8").splitlines()
            print(live_layer_path(source, paths))
        elif args.command == "rewrite":
            rewrite_install_sources(args.metadata, args.output, args.image_size)
        elif args.command == "source-path":
            print(load_install_source(args.metadata)["path"])
        elif args.command == "patch-grub":
            patch_grub_config(args.source, args.output, args.layer)
        elif args.command == "append-kernel-parameter":
            append_kernel_parameter(args.source, args.output, args.parameter)
        elif args.command == "enable-desktop-bootstrap-autoinstall":
            enable_desktop_bootstrap_autoinstall(args.module)
        else:
            compare_boot_catalogs(args.original, args.repacked)
    except (IsoSourceError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    _main()
