"""Stage, validate, promote and roll back a local tournament bundle. No network."""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from cedh_brain.tournaments.audit import audit_bundle

MANIFEST = "manifest.json"
LAST_GOOD = "last-good"
STAGING = "staging"


class BundleImportError(ValueError):
    """The staged bundle cannot replace the current one."""


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def bundle_files(root: Path) -> list[Path]:
    files = []
    main = root / "tournaments.duckdb"
    if main.is_file():
        files.append(main)
    days = root / "tournament-days"
    if days.is_dir():
        files.extend(sorted(path for path in days.glob("*.duckdb") if path.is_file()))
    cuts = root / "tournament-cuts.duckdb"
    if cuts.is_file():
        files.append(cuts)
    return files


def write_manifest(root: Path) -> dict:
    files = bundle_files(root)
    if not files:
        raise BundleImportError("the bundle has no tournament database")
    manifest = {
        "schema": 1,
        "files": [{"name": str(path.relative_to(root)), "sha256": file_digest(path), "bytes": path.stat().st_size} for path in files],
    }
    (root / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def read_manifest(root: Path) -> dict:
    path = root / MANIFEST
    if not path.is_file():
        raise BundleImportError("the staged bundle has no manifest")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise BundleImportError("the manifest is not JSON") from error
    if not isinstance(manifest, dict) or manifest.get("schema") != 1 or not isinstance(manifest.get("files"), list):
        raise BundleImportError("the manifest is not a schema 1 file list")
    return manifest


def validate_staged(root: Path) -> dict:
    manifest = read_manifest(root)
    expected = {item["name"]: item for item in manifest["files"] if isinstance(item, dict) and "name" in item}
    actual = {str(path.relative_to(root)): path for path in bundle_files(root)}
    if set(expected) != set(actual):
        raise BundleImportError("the staged files do not match the manifest")
    for name, path in actual.items():
        item = expected[name]
        if item.get("sha256") != file_digest(path) or item.get("bytes") != path.stat().st_size:
            raise BundleImportError(f"{name} does not match the manifest")
    main = root / "tournaments.duckdb"
    if not main.is_file():
        raise BundleImportError("the staged bundle has no tournaments.duckdb")
    audit_bundle(main)
    return manifest


def _copy_bundle(source: Path, dest: Path) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for path in bundle_files(source):
        target = dest / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    if (source / MANIFEST).is_file():
        shutil.copy2(source / MANIFEST, dest / MANIFEST)


def stage_bundle(source: Path, work: Path) -> dict:
    """Copy ``source`` into ``work/staging`` and write a manifest. The current bundle is untouched."""
    staging = work / STAGING
    _copy_bundle(source, staging)
    write_manifest(staging)
    return validate_staged(staging)


def current_digest(root: Path) -> str | None:
    files = bundle_files(root)
    if not files:
        return None
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.name.encode())
        digest.update(file_digest(path).encode())
    return digest.hexdigest()


def promote(work: Path, live: Path) -> dict:
    """Validate staging, keep the last good live bundle, then replace live atomically enough to roll back."""
    staging = work / STAGING
    validate_staged(staging)
    incoming = current_digest(staging)
    if live.exists() and current_digest(live) == incoming:
        return {"changed": False, "audit": audit_bundle(live / "tournaments.duckdb").to_dict()}
    last_good = work / LAST_GOOD
    if live.exists() and bundle_files(live):
        _copy_bundle(live, last_good)
        write_manifest(last_good)
    live.mkdir(parents=True, exist_ok=True)
    for path in bundle_files(live):
        path.unlink()
    days = live / "tournament-days"
    if days.is_dir():
        shutil.rmtree(days)
    _copy_bundle(staging, live)
    write_manifest(live)
    return {"changed": True, "audit": audit_bundle(live / "tournaments.duckdb").to_dict()}


def rollback(work: Path, live: Path) -> dict:
    last_good = work / LAST_GOOD
    if not (last_good / "tournaments.duckdb").is_file():
        raise BundleImportError("there is no last good revision to restore")
    validate_staged(last_good)
    _copy_bundle(last_good, live)
    write_manifest(live)
    return {"changed": True, "audit": audit_bundle(live / "tournaments.duckdb").to_dict()}
