#!/usr/bin/env python3
"""Audit Wuwa Tappo bundled, PE icon, and online public assets against the archive."""

from __future__ import annotations

import argparse
from update_report import validate_report, version_report
import base64
from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path
import re
import struct
import urllib.parse
import urllib.request


ASSETS_ROOT = Path(__file__).resolve().parents[1]
API_BASE = "https://api-mc-wuwatappo.kurogames-global.com"
HOST_BASE = "https://mc-wuwatappo.kurogames-global.com"
MEDIA_EXTS = {".png", ".jpg", ".jpeg", ".svg", ".webp", ".gif", ".woff2", ".ico"}
TEXT_EXTS = {".js", ".css", ".html", ".svg"}
DATA_URI_RE = re.compile(r"data:image/([^;\s,\"')]+);base64,([A-Za-z0-9+/=]+)")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def png_dimensions(data: bytes) -> list[int] | None:
    if len(data) < 24 or not data.startswith(b"\x89PNG\r\n\x1a\n") or data[12:16] != b"IHDR":
        return None
    w, h = struct.unpack_from(">II", data, 16)
    return [w, h]


def logical_name(rel_path: str) -> str:
    return re.sub(r"-[A-Za-z0-9_-]{8}(\.[a-z0-9]+)$", r"\1", rel_path, flags=re.IGNORECASE)


def css_selectors_near(text: str, offset: int) -> list[str]:
    start = max(0, text.rfind("}", 0, offset))
    brace = text.rfind("{", 0, offset)
    if brace < start:
        return []
    raw = text[(0 if start == 0 else start + 1) : brace].strip()
    if not raw or len(raw) > 200:
        return []
    return [s.strip() for s in raw.split(",") if s.strip()]


def scan_frontend(frontend_dir: Path) -> dict:
    independent: list[dict] = []
    inline: dict[str, dict] = {}
    for path in sorted(frontend_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(frontend_dir).as_posix()
        ext = path.suffix.lower()
        data = path.read_bytes()
        if ext in MEDIA_EXTS:
            independent.append(
                {
                    "path": rel,
                    "logicalName": logical_name(rel),
                    "ext": ext,
                    "size": len(data),
                    "sha256": sha256_bytes(data),
                    "dimensions": png_dimensions(data) if ext == ".png" else None,
                }
            )
        if ext in TEXT_EXTS:
            text = data.decode("utf-8", errors="replace")
            for m in DATA_URI_RE.finditer(text):
                raw = base64.b64decode(m.group(2), validate=True)
                digest = sha256_bytes(raw)
                entry = inline.setdefault(
                    digest,
                    {
                        "sha256": digest,
                        "mime": m.group(1),
                        "size": len(raw),
                        "dimensions": png_dimensions(raw),
                        "occurrences": [],
                    },
                )
                selectors = css_selectors_near(text, m.start()) if ext == ".css" else []
                entry["occurrences"].append(
                    {"file": logical_name(rel), **({"selectors": selectors} if selectors else {})}
                )
    return {"independent": independent, "inline": inline}


def extract_pe_icons(pe_path: Path) -> list[dict]:
    data = pe_path.read_bytes()
    if len(data) < 0x40 or data[:2] != b"MZ":
        raise ValueError(f"Not a valid PE file: {pe_path}")
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    count, opt_size = struct.unpack_from("<HH", data, pe + 6)[0], struct.unpack_from("<H", data, pe + 20)[0]
    table = pe + 24 + opt_size
    sections = []
    for i in range(count):
        off = table + 40 * i
        name = data[off : off + 8].split(b"\0")[0].decode("latin1")
        vsz, va, rsz, roff = struct.unpack_from("<IIII", data, off + 8)
        sections.append((name, va, max(vsz, rsz), roff, rsz))

    def rva_to_off(rva: int) -> int:
        for _, va, span, roff, rsz in sections:
            if va <= rva < va + span:
                pos = roff + (rva - va)
                if pos < roff + rsz:
                    return pos
        raise ValueError(f"Unmapped RVA: {rva:#x}")

    rsrc = next((s for s in sections if s[0] == ".rsrc"), None)
    if not rsrc:
        return []
    base = rsrc[3]
    icons: list[dict] = []

    def walk(offset: int, keys: list[int]) -> None:
        named, ids = struct.unpack_from("<HH", data, offset + 12)
        for i in range(named + ids):
            key, target = struct.unpack_from("<II", data, offset + 16 + 8 * i)
            if key & 0x80000000:
                continue
            if target & 0x80000000:
                if len(keys) == 0 and key != 3:
                    continue
                walk(base + (target & 0x7FFFFFFF), keys + [key])
            elif len(keys) == 2 and keys[0] == 3:
                rva, size, _, _ = struct.unpack_from("<IIII", data, base + target)
                pos = rva_to_off(rva)
                blob = data[pos : pos + size]
                icons.append(
                    {
                        "resourceId": keys[1],
                        "languageId": key,
                        "fileOffset": hex(pos),
                        "size": size,
                        "sha256": sha256_bytes(blob),
                        "dimensions": png_dimensions(blob),
                    }
                )

    walk(base, [])
    icons.sort(key=lambda x: x["resourceId"])
    return icons


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "WuwaTappo-asset-audit/1.0"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def audit_remote() -> dict:
    activity = fetch_json(f"{API_BASE}/api/common/activity-config")
    app_host = fetch_json(f"{HOST_BASE}/app/json-host/appearance_asset_host.json")
    appearance = fetch_json(app_host["url"])
    atlas_resp = fetch_json(f"{API_BASE}/api/common/atlas")
    dict_host = fetch_json(f"{HOST_BASE}/app/json-host/dict_host.json")
    dict_zh = fetch_json(dict_host["url"]["zh"])

    catalog = json.loads((ASSETS_ROOT / "data/catalog.json").read_text(encoding="utf-8"))
    archived_by_key = {(item["type"], item["assetId"]): item for item in catalog["items"]}
    remote_manifest = json.loads((ASSETS_ROOT / "data/来源快照/remote-files.json").read_text(encoding="utf-8"))
    archived_urls = {item["url"]: item for item in remote_manifest["files"]}

    categories = {
        "character_skin_atlas": "character_skin",
        "accessory_atlas": "accessory",
        "emote_atlas": "emote",
    }
    added_items = []
    changed_items = []
    seen_keys = set()

    for entry in atlas_resp.get("data", []):
        kind = categories.get(entry["asset_type"])
        if not kind:
            continue
        atlas_meta = appearance[entry["asset_type"]][str(entry["asset_id"])]
        asset_id = int(atlas_meta["height_light_id"])
        asset_meta = appearance[kind][str(asset_id)]
        key = (kind, asset_id)
        seen_keys.add(key)

        urls = {"atlas": urllib.parse.urljoin(HOST_BASE + "/", atlas_meta["url"]),
                "image": urllib.parse.urljoin(HOST_BASE + "/", asset_meta["url"])}
        if kind == "character_skin":
            for f in ("body1", "body2", "body3", "head1", "head2"):
                urls[f] = urllib.parse.urljoin(HOST_BASE + "/", asset_meta[f]["url"])

        archived = archived_by_key.get(key)
        if not archived:
            added_items.append(
                {
                    "type": kind,
                    "assetId": asset_id,
                    "atlasAssetId": int(entry["asset_id"]),
                    "officialFilename": entry["asset_name"],
                    "urls": urls,
                }
            )
            continue

        field_changes = []
        for field, url in urls.items():
            prev_file = archived["files"].get(field)
            prev_url = prev_file.get("sourceUrl") if prev_file else None
            if prev_url != url and url not in archived_urls:
                field_changes.append({"field": field, "previousUrl": prev_url, "currentUrl": url})
        if field_changes:
            changed_items.append(
                {
                    "type": kind,
                    "assetId": asset_id,
                    "nameZh": archived["nameZh"],
                    "officialFilename": archived["officialFilename"],
                    "fieldChanges": field_changes,
                }
            )

    removed_items = [
        {"type": k[0], "assetId": k[1], "nameZh": v["nameZh"], "officialFilename": v["officialFilename"]}
        for k, v in archived_by_key.items()
        if k not in seen_keys
    ]
    return {
        "capturedAtUtc": datetime.now(timezone.utc).isoformat(),
        "assetsJsonTs": activity.get("data", {}).get("assets_json_ts"),
        "atlasCount": len(atlas_resp.get("data", [])),
        "archivedAtlasCount": len(catalog["items"]),
        "addedItems": added_items,
        "removedItems": removed_items,
        "changedItems": changed_items,
        "dictZhCounts": {k: len(v) for k, v in dict_zh.items() if isinstance(v, dict)},
    }


def render_changelog_md(result: dict) -> str:
    validate_report(result, "asset-audit")
    ver = result["version"]
    today = result["dateBeijing"]
    ind = result["independentDiff"]
    inl = result["inlineDiff"]
    icons = result["peIconsDiff"]
    rem = result.get("remote")

    lines = [f"# 国服 {ver} 素材核对", ""]
    if "schemaVersion" in result:
        lines.extend([f"- 报告格式：v{result['schemaVersion']}",
                      f"- 样本来源：{result['source']['location']}",
                      f"- 核对范围：`{json.dumps(result['coverage'], ensure_ascii=False)}`",
                      "- 公开索引及 URL 比较不代表已下载核验 CDN 文件内容。", ""])
    samples = []
    if result.get("installerSha256"):
        samples.append(f"安装包 `WuwaTappo-cn_{ver}_x64-setup.exe`（SHA-256 `{result['installerSha256']}`）")
    if result.get("mainExeSha256"):
        samples.append(f"桌宠主程序（SHA-256 `{result['mainExeSha256']}`）")
    lines.append(f"{today} 核对国服 {ver} 样本：{'，'.join(samples) if samples else '前端发行文件'}。")
    lines.extend(["", "| 核对范围 | 结果 |", "| --- | --- |"])

    ind_summary = (
        f"共 {ind['totalCurr']} 项独立资源（PNG {ind['counts'].get('.png', 0)}、JPEG {ind['counts'].get('.jpg', 0) + ind['counts'].get('.jpeg', 0)}、"
        f"SVG {ind['counts'].get('.svg', 0)}、WOFF2 {ind['counts'].get('.woff2', 0)}）；"
        f"新增 {len(ind['added'])}、移除 {len(ind['removed'])}、修改 {len(ind['changed'])}。"
    )
    inl_summary = (
        f"共 {inl['totalCurr']} 个唯一内联图像哈希；"
        f"新增 {len(inl['added'])}、移除 {len(inl['removed'])}。"
    )
    if rem:
        rem_summary = (
            f"线上公开图鉴 {rem['atlasCount']} 项（归档 {rem['archivedAtlasCount']} 项）；"
            f"新增条目 {len(rem['addedItems'])}、移除 {len(rem['removedItems'])}、素材 URL 变更 {len(rem['changedItems'])}。"
        )
    else:
        rem_summary = "本次未重新采集公开图鉴；CDN 文件内容未核验。"

    if icons["checked"]:
        icon_diff_count = sum(len(x["added"]) + len(x["removed"]) for x in icons["diffs"])
        icon_summary = "与既有原生图标快照逐字节一致。" if icon_diff_count == 0 else f"发现 {icon_diff_count} 处原生图标变动。"
    else:
        icon_summary = "本次未传入 Windows PE 二进制样本，未核对原生图标。"

    lines.append(f"| 独立图片与字体 | {ind_summary} |")
    lines.append(f"| Base64 内联图片 | {inl_summary} |")
    lines.append(f"| 公开图鉴及 URL | {rem_summary} |")
    lines.append(f"| Windows 原生图标 | {icon_summary} |")
    lines.append("")

    for item in ind["added"]:
        lines.append(f"- 新增独立素材：`{item['logicalName']}`（`{item['sha256']}`）")
    for item in ind["changed"]:
        lines.append(f"- 修改独立素材：`{item['logicalName']}`（`{item['previous']['sha256'][:12]}` → `{item['current']['sha256'][:12]}`）")
    for item in inl["added"]:
        dim = f"{item['dimensions'][0]} × {item['dimensions'][1]}" if item.get("dimensions") else f"{item['size']} B"
        occ = ", ".join(
            f"{o['file']} ({', '.join(o['selectors'])})" if o.get("selectors") else o["file"]
            for o in item["occurrences"]
        )
        lines.append(f"- 新增/变更内联图片：{dim}，SHA-256 `{item['sha256']}`，出现位置：{occ}")
    if rem:
        for item in rem["addedItems"]:
            lines.append(f"- 公开图鉴新增：`{item['officialFilename']}`（assetId={item['assetId']}）")
        for item in rem["changedItems"]:
            fields = "、".join(c["field"] for c in item["fieldChanges"])
            lines.append(f"- 公开图鉴更新：{item['nameZh']}（`{item['officialFilename']}`）变更字段：{fields}")

    lines.extend(["", "[返回更新日志](README.md)", ""])
    if result.get("jsonReport"):
        lines.extend([f"[JSON 核对数据]({result['jsonReport']})", ""])
    return "\n".join(lines)


def update_changelog_readme(version: str, date_str: str, summary_text: str, filename: str) -> None:
    readme_path = ASSETS_ROOT / "changelog/README.md"
    lines = readme_path.read_text(encoding="utf-8").splitlines()
    row = f"| {version} | [{date_str} 素材核对]({filename}) | {summary_text} |"
    prefix = f"]({filename})"
    out = []
    replaced = False
    inserted = False
    for line in lines:
        if prefix in line:
            out.append(row)
            replaced = True
        elif not inserted and not replaced and line.startswith("| 1."):
            out.append(row)
            out.append(line)
            inserted = True
        else:
            out.append(line)
    if not replaced and not inserted:
        out.append(row)
    readme_path.write_text("\n".join(out) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="核对 Wuwa Tappo 新版内置素材、PE 图标与线上公开图鉴")
    parser.add_argument("--render-report", type=Path, help="Render an existing JSON report without auditing")
    parser.add_argument("--markdown-out", type=Path)
    parser.add_argument("--version", help="目标版本号，例如 1.0.6")
    parser.add_argument("--frontend", type=Path, help="新版解包前端目录")
    parser.add_argument("--prev-frontend", type=Path, help="上一版前端目录（可选，未传时对照 data/files.json）")
    parser.add_argument("--installer", type=Path, help="可选安装包 .exe，用于计算 SHA-256 和核对 PE 图标")
    parser.add_argument("--installer-url", help="已知的官方安装包地址，仅作来源记录，不代表重新下载核实")
    parser.add_argument("--sample-source", help="实际样本来源说明；供同步工具保留原来源，避免记录已清理的临时路径")
    parser.add_argument("--main-exe", type=Path, help="可选 WuwaTappo.exe，用于计算 SHA-256 和核对 PE 图标")
    parser.add_argument("--uninstaller", type=Path, help="可选 uninstall.exe，用于核对 PE 图标")
    parser.add_argument("--remote", action="store_true", help="联网核对线上公开图鉴与 CDN")
    parser.add_argument("--json-out", type=Path, help="写入 JSON 结构化审计结果")
    parser.add_argument("--write-changelog", action="store_true", help="写入 changelog/cn-<version>.md 并更新 changelog/README.md")
    args = parser.parse_args()
    if args.render_report:
        text = render_changelog_md(json.loads(args.render_report.read_text(encoding="utf-8")))
        if args.markdown_out:
            args.markdown_out.write_text(text, encoding="utf-8")
        else:
            print(text, end="")
        return
    if not args.version or not args.frontend:
        parser.error("--version and --frontend are required for auditing")

    curr = scan_frontend(args.frontend)
    archive_files = json.loads((ASSETS_ROOT / "data/files.json").read_text(encoding="utf-8"))["files"]
    archive_hashes = {item["sha256"]: item for item in archive_files}

    if args.prev_frontend and args.prev_frontend.exists():
        prev = scan_frontend(args.prev_frontend)
        prev_by_logical = {item["logicalName"]: item for item in prev["independent"]}
        curr_by_logical = {item["logicalName"]: item for item in curr["independent"]}
        prev_hashes = {item["sha256"] for item in prev["independent"]}
        curr_hashes = {item["sha256"] for item in curr["independent"]}
        added = [item for k, item in curr_by_logical.items() if k not in prev_by_logical and item["sha256"] not in prev_hashes]
        removed = [item for k, item in prev_by_logical.items() if k not in curr_by_logical and item["sha256"] not in curr_hashes]
        changed = [
            {"logicalName": k, "previous": prev_by_logical[k], "current": item}
            for k, item in curr_by_logical.items()
            if k in prev_by_logical and prev_by_logical[k]["sha256"] != item["sha256"]
        ]
        prev_inline = prev["inline"]
    else:
        added = [item for item in curr["independent"] if item["sha256"] not in archive_hashes]
        removed = []
        changed = []
        prev_inline = {}
        for p in sorted((ASSETS_ROOT / "data/来源快照").glob("bundled-images*.json")):
            data = json.loads(p.read_text(encoding="utf-8"))
            for f in data.get("files", []):
                prev_inline[f["sha256"]] = f
            for occ in data.get("inlineOccurrences", []):
                prev_inline[occ["sha256"]] = occ

    inline_added = [v for k, v in curr["inline"].items() if k not in prev_inline]
    inline_removed = [v for k, v in prev_inline.items() if k not in curr["inline"]] if args.prev_frontend else []

    counts: dict[str, int] = {}
    for item in curr["independent"]:
        counts[item["ext"]] = counts.get(item["ext"], 0) + 1

    native_baseline = json.loads((ASSETS_ROOT / "data/来源快照/native-icons.json").read_text(encoding="utf-8"))
    native_hashes = {item["sha256"] for item in native_baseline["icons"]}
    icon_diffs = []
    pe_checked = False
    for label, pe_path in [("installer", args.installer), ("WuwaTappo.exe", args.main_exe), ("uninstall.exe", args.uninstaller)]:
        if not pe_path or not pe_path.is_file():
            continue
        pe_checked = True
        icons = extract_pe_icons(pe_path)
        curr_set = {x["sha256"] for x in icons}
        add_ic = [x for x in icons if x["sha256"] not in native_hashes]
        rem_ic = [x for x in native_baseline["icons"] if x["sha256"] not in curr_set]
        if add_ic or rem_ic:
            icon_diffs.append({"binary": label, "added": add_ic, "removed": rem_ic})

    remote_result = audit_remote() if args.remote else None
    beijing_today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")

    result = {
        "version": args.version,
        "dateBeijing": beijing_today,
        "installerSha256": sha256_bytes(args.installer.read_bytes()) if args.installer and args.installer.is_file() else None,
        "mainExeSha256": sha256_bytes(args.main_exe.read_bytes()) if args.main_exe and args.main_exe.is_file() else None,
        "independentDiff": {
            "totalCurr": len(curr["independent"]),
            "counts": counts,
            "added": added,
            "removed": removed,
            "changed": changed,
        },
        "inlineDiff": {
            "totalCurr": len(curr["inline"]),
            "added": inline_added,
            "removed": inline_removed,
        },
        "peIconsDiff": {"checked": pe_checked, "diffs": icon_diffs},
        "remote": remote_result,
    }

    result = version_report(result, "asset-audit", {
        "kind": "installer" if args.installer else ("executable" if args.main_exe else "frontend"),
        "location": args.sample_source or str(args.installer or args.main_exe or args.frontend),
        "installerSha256": result["installerSha256"],
        "mainExeSha256": result["mainExeSha256"],
        "installerUrl": args.installer_url,
    }, {"bundled": "checked", "peIcons": "partial" if pe_checked else "skipped",
        "publicAtlas": "checked" if remote_result else "skipped", "cdnContent": "skipped"})
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    fingerprint = (result["installerSha256"] or result["mainExeSha256"] or "frontend")[:12]
    report_name = f"cn-{args.version}-{stamp}-{fingerprint}"
    archived_json = ASSETS_ROOT / "changelog/reports" / (report_name + ".json") if args.write_changelog else None
    if archived_json:
        result["jsonReport"] = "reports/" + archived_json.name
    serialized = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    for json_out in {path for path in [args.json_out, archived_json] if path is not None}:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(serialized, encoding="utf-8")
    result = json.loads(serialized)

    md = render_changelog_md(result)
    if args.write_changelog:
        out_md = ASSETS_ROOT / "changelog" / (report_name + ".md")
        out_md.write_text(md, encoding="utf-8")
        has_changes = bool(added or removed or changed or inline_added or inline_removed or icon_diffs or (remote_result and (remote_result["addedItems"] or remote_result["removedItems"] or remote_result["changedItems"])))
        summary_cell = (
            f"独立素材 +{len(added)}/~{len(changed)}，内联图 +{len(inline_added)}"
            + (f"，公开图鉴 +{len(remote_result['addedItems'])}/~{len(remote_result['changedItems'])}" if remote_result else "")
            if has_changes
            else "本次已核对范围未发现差异；未核对范围见报告。"
        )
        update_changelog_readme(args.version, beijing_today, summary_cell, out_md.name)
        print(f"Wrote {out_md} and updated changelog/README.md")
    else:
        print(md, end="")


if __name__ == "__main__":
    main()
