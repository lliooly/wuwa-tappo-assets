#!/usr/bin/env python3
"""Verify archived file hashes, catalog paths and name aliases using stdlib only."""
import hashlib
import json
from pathlib import Path

root = Path(__file__).resolve().parents[1]
manifest = json.loads((root / "data/files.json").read_text(encoding="utf-8"))
expected = {item["path"]: item for item in manifest["files"]}
if len(expected) != len(manifest["files"]) or len(expected) != manifest["fileCount"]:
    raise SystemExit("File inventory count mismatch")
for rel, item in expected.items():
    path = root / rel
    if path.is_symlink() or not path.is_file():
        raise SystemExit(f"Missing or symbolic link: {rel}")
    data = path.read_bytes()
    if len(data) != item["size"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
        raise SystemExit(f"Content mismatch: {rel}")
catalog = json.loads((root / "data/catalog.json").read_text(encoding="utf-8"))
if len(catalog["items"]) != catalog["itemCount"]:
    raise SystemExit("Catalog item count mismatch")
for item in catalog["items"]:
    for part in item["files"].values():
        if part["path"] not in expected or expected[part["path"]]["sha256"] != part["sha256"]:
            raise SystemExit(f"Catalog path/hash mismatch: {part['path']}")
aliases = json.loads((root / "data/aliases.json").read_text(encoding="utf-8"))
if len(aliases["aliases"]) != aliases["aliasCount"]:
    raise SystemExit("Alias count mismatch")
for name, target in aliases["aliases"].items():
    if target not in expected:
        raise SystemExit(f"Alias target missing: {name} -> {target}")
snapshot_dir = root / "data/来源快照"
entries = {(item["type"], item["assetId"]): item for item in catalog["items"]}
remote_manifest = json.loads((snapshot_dir / "remote-files.json").read_text(encoding="utf-8"))
remote = {item["url"]: item for item in remote_manifest["files"]}
if len(remote) != remote_manifest["fileCount"] or len(remote) != len(remote_manifest["files"]):
    raise SystemExit("Public source URL count mismatch")
revisions = {}
for revision_path in sorted(snapshot_dir.glob("delta-cn-*.json")):
    revision = json.loads(revision_path.read_text(encoding="utf-8"))
    key = (revision["type"], revision["assetId"])
    for change in revision["changes"]:
        revisions[(key, change["field"])] = change["current"]
        for version in (change["previous"], change["current"]):
            path = version["path"]
            if expected.get(path, {}).get("sha256") != version["sha256"]:
                raise SystemExit(f"Versioned file hash mismatch: {path}")
            source = remote.get(version["sourceUrl"], {})
            if source.get("path") != path or source.get("sha256") != version["sha256"]:
                raise SystemExit(f"Versioned source mapping mismatch: {path}")
for (key, field), current in revisions.items():
    if entries[key]["files"].get(field) != current:
        raise SystemExit(f"Current catalog path mismatch: {key} {field}")
for index_path in snapshot_dir.glob("bundled-images-cn-*.json"):
    for item in json.loads(index_path.read_text(encoding="utf-8"))["files"]:
        if expected.get(item["path"], {}).get("sha256") != item["sha256"]:
            raise SystemExit(f"Missing bundled version metadata: {item['path']}")
print(f"Verified {len(expected)} files, {len(catalog['items'])} catalog items and {len(aliases['aliases'])} aliases")
