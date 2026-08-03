#!/usr/bin/env python3
"""Safely edit Dave the Diver gold on macOS.

The game save is UTF-8 JSON protected by a repeating XOR stream.  A small
number of fields contain raw bytes that must be preserved verbatim; those
fields are represented as BYPASSED_HEX markers while editing and restored on
write.  The codec follows the format used by the open-source DaveSaveEd
project (see README.md).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable


GAME_ID = "1868140"
XOR_KEY = b"GameData"
BYPASS_PREFIX = "BYPASSED_HEX::"
FARM_ANIMAL_TRIGGER = b'"FarmAnimal":[{"FarmAnimalID":11090001,"Name":"'
FIELD_END_MARKER = b'"}],'
MAX_GOLD = 999_999_999


class SaveFormatError(RuntimeError):
    """Raised when a save cannot be decoded or safely round-tripped."""


@dataclass(frozen=True)
class SaveCandidate:
    path: Path
    slot: str
    source: str
    mtime: float
    size: int


def xor_bytes(data: bytes, key_start_index: int = 0) -> bytes:
    return bytes(
        value ^ XOR_KEY[(key_start_index + index) % len(XOR_KEY)]
        for index, value in enumerate(data)
    )


def find_bypassed_field(ciphertext: bytes, start_pos: int) -> tuple[int, int]:
    """Return (raw_field_length, next_key_index) for the raw field."""

    for offset in range(len(XOR_KEY)):
        key_index = (start_pos + offset) % len(XOR_KEY)
        decoded = xor_bytes(ciphertext[start_pos:], key_index)
        try:
            field_length = decoded.index(FIELD_END_MARKER)
        except ValueError:
            continue

        resync_pos = start_pos + field_length
        for resync_offset in range(len(XOR_KEY)):
            next_key_index = (resync_pos + resync_offset) % len(XOR_KEY)
            preview = xor_bytes(
                ciphertext[resync_pos : resync_pos + 50], next_key_index
            )
            if preview.startswith(FIELD_END_MARKER):
                return field_length, next_key_index

    raise SaveFormatError("could not locate the end of the FarmAnimal field")


def decode_save_bytes(ciphertext: bytes) -> dict:
    """Decode a .sav payload into editable JSON-compatible data."""

    output = bytearray()
    data_index = 0
    key_index = 0

    while data_index < len(ciphertext):
        output.append(ciphertext[data_index] ^ XOR_KEY[key_index % len(XOR_KEY)])

        if output.endswith(FARM_ANIMAL_TRIGGER):
            field_start = data_index + 1
            field_length, next_key_index = find_bypassed_field(
                ciphertext, field_start
            )
            raw_field = ciphertext[field_start : field_start + field_length]
            del output[-len(FARM_ANIMAL_TRIGGER) :]
            output.extend(FARM_ANIMAL_TRIGGER)
            output.extend(
                f"{BYPASS_PREFIX}{raw_field.hex()}:{next_key_index}".encode(
                    "ascii"
                )
            )
            data_index = field_start + field_length
            key_index = next_key_index
            continue

        data_index += 1
        key_index += 1

    try:
        decoded = json.loads(output.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SaveFormatError(f"decoded payload is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(decoded, dict):
        raise SaveFormatError("decoded save root is not a JSON object")
    return decoded


def encode_save_data(data: dict) -> bytes:
    """Encode editable JSON-compatible data back to the game's .sav format."""

    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    output = bytearray()
    last_end = 0
    key_index = 0
    pattern = re.compile(
        rf"{re.escape(BYPASS_PREFIX)}([0-9a-fA-F]+):(\d+)"
    )

    for match in pattern.finditer(text):
        clean_part = text[last_end : match.start()].encode("utf-8")
        output.extend(xor_bytes(clean_part, key_index))
        key_index = (key_index + len(clean_part)) % len(XOR_KEY)
        output.extend(bytes.fromhex(match.group(1)))
        key_index = int(match.group(2))
        last_end = match.end()

    output.extend(xor_bytes(text[last_end:].encode("utf-8"), key_index))
    return bytes(output)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_gold(payload: dict) -> int:
    try:
        value = payload["PlayerInfo"]["m_Gold"]
    except (KeyError, TypeError) as exc:
        raise SaveFormatError("PlayerInfo.m_Gold was not found") from exc
    if not isinstance(value, int) or isinstance(value, bool):
        raise SaveFormatError(f"PlayerInfo.m_Gold is not an integer: {value!r}")
    return value


def mac_save_roots(home: Path | None = None) -> tuple[Path, Path]:
    home = home or Path.home()
    return (
        home / "Library/Application Support/com.nexon.dave/SteamSData",
        home / "Library/Application Support/Steam/userdata",
    )


def discover_saves(home: Path | None = None) -> list[SaveCandidate]:
    """Find local and Steam-remote Dave saves without following symlinks."""

    local_root, steam_root = mac_save_roots(home)
    candidates: list[SaveCandidate] = []

    if local_root.is_dir():
        for path in local_root.glob("*/GameSave_*_GD.sav"):
            if path.is_file() and not path.is_symlink():
                stat = path.stat()
                candidates.append(
                    SaveCandidate(
                        path, path.stem, "mac-local", stat.st_mtime, stat.st_size
                    )
                )

    if steam_root.is_dir():
        for path in steam_root.glob(f"*/{GAME_ID}/remote/GameSave_*_GD.sav"):
            if path.is_file() and not path.is_symlink():
                stat = path.stat()
                candidates.append(
                    SaveCandidate(
                        path, path.stem, "steam-remote", stat.st_mtime, stat.st_size
                    )
                )

    return sorted(candidates, key=lambda item: (item.mtime, item.source), reverse=True)


def choose_latest(candidates: list[SaveCandidate]) -> SaveCandidate:
    if not candidates:
        roots = "\n".join(str(root) for root in mac_save_roots())
        raise FileNotFoundError(
            "No Dave the Diver GameSave_*_GD.sav found. Searched:\n" + roots
        )
    return candidates[0]


def same_slot_mirrors(selected: SaveCandidate, candidates: Iterable[SaveCandidate]) -> list[SaveCandidate]:
    return [candidate for candidate in candidates if candidate.slot == selected.slot]


def print_candidates(candidates: list[SaveCandidate]) -> None:
    if not candidates:
        print("No GameSave_*_GD.sav files found.")
        return
    print("Discovered saves (newest first):")
    for index, candidate in enumerate(candidates):
        stamp = datetime.fromtimestamp(candidate.mtime).astimezone().isoformat(
            timespec="seconds"
        )
        try:
            gold = read_gold(decode_save_bytes(candidate.path.read_bytes()))
        except (OSError, SaveFormatError) as exc:
            gold = f"unreadable: {exc}"
        print(
            f"  [{index}] {candidate.slot} | {candidate.source} | "
            f"{stamp} | {candidate.size} bytes | gold={gold}\n      {candidate.path}"
        )


def default_backup_root() -> Path:
    return Path.home() / "Documents/Dave_the_Diver_Backups"


def backup_files(paths: list[Path], backup_root: Path) -> tuple[Path, list[dict]]:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    destination = backup_root / stamp
    destination.mkdir(parents=True, exist_ok=False)
    manifest: list[dict] = []
    for path in paths:
        original = path.read_bytes()
        backup_path = destination / path.name
        shutil.copy2(path, backup_path)
        manifest.append(
            {
                "source": str(path),
                "backup": str(backup_path),
                "sha256": sha256_bytes(original),
                "size": len(original),
            }
        )
    return destination, manifest


def atomic_write(path: Path, data: bytes) -> None:
    original_mode = path.stat().st_mode
    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=path.parent, prefix=f".{path.name}.", delete=False
        ) as handle:
            temp_name = handle.name
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_name, original_mode & 0o7777)
        os.replace(temp_name, path)
        temp_name = None
    finally:
        if temp_name:
            Path(temp_name).unlink(missing_ok=True)


def prepare_target(candidate: SaveCandidate, amount: int) -> tuple[bytes, bytes, int]:
    original = candidate.path.read_bytes()
    data = decode_save_bytes(original)
    before = read_gold(data)
    roundtrip = encode_save_data(data)
    if roundtrip != original:
        raise SaveFormatError(
            f"round-trip check failed for {candidate.path}; refusing to write"
        )
    data["PlayerInfo"]["m_Gold"] = amount
    modified = encode_save_data(data)
    verified = read_gold(decode_save_bytes(modified))
    if verified != amount:
        raise SaveFormatError(
            f"post-encode verification failed for {candidate.path}: {verified}"
        )
    return original, modified, before


def apply_changes(
    targets: list[SaveCandidate], amount: int, backup_root: Path
) -> None:
    prepared: list[tuple[SaveCandidate, bytes, bytes, int]] = []
    for target in targets:
        original, modified, before = prepare_target(target, amount)
        prepared.append((target, original, modified, before))

    backup_dir, manifest = backup_files([item[0].path for item in prepared], backup_root)
    for target, _original, modified, before in prepared:
        atomic_write(target.path, modified)
        print(f"Updated {target.path}: gold {before} -> {amount}")

    manifest_path = backup_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "created_at_utc": datetime.now(timezone.utc).isoformat(),
                "gold_before": [item[3] for item in prepared],
                "gold_after": amount,
                "files": manifest,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"Backups and manifest: {backup_dir}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Safely set Dave the Diver gold on macOS."
    )
    parser.add_argument(
        "--amount",
        type=int,
        default=50_000,
        help="gold amount to set (default: 50000; max: 999999999)",
    )
    parser.add_argument(
        "--file",
        type=Path,
        help="explicit GameSave_*_GD.sav; otherwise use the newest save",
    )
    parser.add_argument(
        "--show",
        action="store_true",
        help="list detected saves and current gold, without changing anything",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="show the planned change and run safety checks without writing",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="write the change; backups are always created",
    )
    parser.add_argument(
        "--no-sync-mirrors",
        action="store_true",
        help="change only the selected file, not matching local/Steam mirrors",
    )
    parser.add_argument(
        "--force-mirrors",
        action="store_true",
        help="also update mirrors with different bytes (normally refused)",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=None,
        help="backup root (default: ~/Documents/Dave_the_Diver_Backups)",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.amount < 0 or args.amount > MAX_GOLD:
        print(f"error: --amount must be between 0 and {MAX_GOLD}", file=sys.stderr)
        return 2
    if args.show and (args.apply or args.dry_run):
        print("error: --show cannot be combined with --apply or --dry-run", file=sys.stderr)
        return 2
    if args.apply and args.dry_run:
        print("error: choose either --apply or --dry-run", file=sys.stderr)
        return 2
    if args.file and not args.no_sync_mirrors:
        print(
            "error: --file requires --no-sync-mirrors; omit --file to use automatic mirror sync",
            file=sys.stderr,
        )
        return 2

    candidates = discover_saves()
    if args.show:
        print_candidates(candidates)
        return 0

    if args.file:
        if not args.file.is_file():
            print(f"error: save file not found: {args.file}", file=sys.stderr)
            return 2
        selected = SaveCandidate(
            args.file,
            args.file.stem,
            "explicit",
            args.file.stat().st_mtime,
            args.file.stat().st_size,
        )
    else:
        selected = choose_latest(candidates)

    targets = [selected]
    if not args.no_sync_mirrors:
        mirrors = same_slot_mirrors(selected, candidates)
        selected_bytes = selected.path.read_bytes()
        for mirror in mirrors:
            if mirror.path == selected.path:
                continue
            if mirror.path.read_bytes() == selected_bytes or args.force_mirrors:
                targets.append(mirror)
            else:
                raise SaveFormatError(
                    f"mirror differs from selected save; use --force-mirrors to update it: {mirror.path}"
                )

    print(f"Selected slot: {selected.slot}")
    for target in targets:
        current = read_gold(decode_save_bytes(target.path.read_bytes()))
        print(f"  {target.path}: gold {current} -> {args.amount}")

    if not args.apply:
        print("Dry-run only. Use --apply to write changes.")
        return 0

    backup_root = args.backup_dir.expanduser() if args.backup_dir else default_backup_root()
    apply_changes(targets, args.amount, backup_root)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (FileNotFoundError, OSError, SaveFormatError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
