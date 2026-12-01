#!/usr/bin/env python3
"""Verify archived file hashes, catalog paths and name aliases using stdlib only."""
import hashlib
import json
from pathlib import Path
from urllib.parse import urljoin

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
actual = {
    path.relative_to(root).as_posix()
    for path in (root / "assets").rglob("*")
    if path.is_file() and path.suffix.lower() != ".md" and path.name != ".DS_Store"
}
if actual != set(expected):
    raise SystemExit(f"Unindexed/missing assets: {sorted(actual ^ set(expected))}")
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

# Release audits cover every current CDN URL, rather than only new filenames.
for release_dir in sorted(snapshot_dir.glob("cn-*")):
    if not release_dir.is_dir():
        continue
    def load(name):
        return json.loads((release_dir / name).read_text(encoding="utf-8"))

    for name, metadata in load("metadata-files.json").items():
        content = (release_dir / name).read_bytes()
        if len(content) != metadata["size"] or hashlib.sha256(content).hexdigest() != metadata["sha256"]:
            raise SystemExit(f"Release metadata mismatch: {release_dir.name} {name}")

    def check_file(item, path_key="path"):
        rel = item[path_key]
        archived = expected.get(rel, {})
        if archived.get("sha256") != item["sha256"] or archived.get("size") != item["size"]:
            raise SystemExit(f"Release coverage mismatch: {release_dir.name} {rel}")

    appearance = load("appearance_asset.json")
    source_urls = set()
    def collect_urls(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key == "url" and isinstance(child, str) and child:
                    source_urls.add(urljoin("https://mc-wuwatappo.kurogames-global.com/", child))
                else:
                    collect_urls(child)
        elif isinstance(value, list):
            for child in value:
                collect_urls(child)
    collect_urls(appearance)
    cdn = load("cdn-files.json")
    checked_urls = {item["url"] for item in cdn["files"]}
    if source_urls != checked_urls or len(checked_urls) != cdn["fileCount"] or len(checked_urls) != len(cdn["files"]):
        raise SystemExit(f"Incomplete CDN scan: {release_dir.name}")
    for item in cdn["files"]:
        check_file(item)
        mapping = remote.get(item["url"], {})
        if mapping.get("sha256") != item["sha256"] or mapping.get("path") != item["path"]:
            raise SystemExit(f"Release source mapping mismatch: {item['url']}")
    atlas = load("atlas.json")["data"]
    for item in atlas:
        kind = item["asset_type"].removesuffix("_atlas")
        atlas_meta = appearance[item["asset_type"]][str(item["asset_id"])]
        key = (kind, int(atlas_meta["height_light_id"]))
        # Historical releases retain their own CDN coverage; only the current
        # release is expected to match the live catalog after later updates.
        if catalog["sourceVersion"] != f"Wuwa Tappo CN {release_dir.name.removeprefix('cn-')}":
            continue
        archived = entries.get(key)
        if not archived or archived["atlasAssetId"] != item["asset_id"]:
            raise SystemExit(f"Missing release catalog entry: {key}")
        metadata = appearance[kind][str(key[1])]
        for field, file in archived["files"].items():
            raw_url = atlas_meta["url"] if field == "atlas" else metadata["url"] if field == "image" else metadata[field]["url"]
            url = urljoin("https://mc-wuwatappo.kurogames-global.com/", raw_url)
            if file["sourceUrl"] != url or remote[url]["sha256"] != file["sha256"]:
                raise SystemExit(f"Catalog release mapping mismatch: {key} {field}")
    package = load("package-audit.json")
    nsis = package["nsis"]
    if not nsis["lzmaEof"] or nsis["unparsedDecompressedBytes"] != 0 or nsis["blockCount"] != len(nsis["extracted"]):
        raise SystemExit(f"Incomplete NSIS extraction: {release_dir.name}")
    if package["missingArchiveHashes"]:
        raise SystemExit(f"Unarchived package artwork: {release_dir.name}")
    for frontend in package["frontends"]:
        if sum(frontend["extensionCounts"].values()) != frontend["resourceCount"]:
            raise SystemExit(f"Frontend resource count mismatch: {frontend['binary']}")
        for item in frontend["independent"] + frontend["inline"]:
            check_file(item, "archivePath")
    for item in package["nsisArtwork"] + load("sdk-images.json")["images"]:
        check_file(item)
    for binary in package["peResources"]:
        for item in binary["entries"]:
            if item["keys"][0] == 3:
                check_file(item, "archivePath")
            elif item["keys"][0] == 14:
                if expected.get(item["archivePath"], {}).get("sha256") != item["icoSha256"]:
                    raise SystemExit(f"PE icon group mismatch: {binary['binary']}")
    print(f"Verified {release_dir.name}: {len(atlas)} atlas entries, {len(checked_urls)} CDN URLs, {len(package['frontends'])} frontend copies")
print(f"Verified {len(expected)} files, {len(catalog['items'])} catalog items and {len(aliases['aliases'])} aliases")
