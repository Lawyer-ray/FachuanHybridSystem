#!/usr/bin/env python3
"""生成 Apple AppUpdateChecker JSON 与 Sparkle 2 appcast.xml 更新清单。

MAC-36：
- `--channel stable|beta` 双轨输出：stable 使用默认通道（不写 `<sparkle:channel>`），
  beta 写入 `<sparkle:channel>beta</sparkle:channel>`；额外输出 `appcast-<channel>.xml`。
- `--delta-manifest FILE`：读取发布脚本产出的 old→new 二进制差分清单，向 item 注入
  `<sparkle:deltas>` / `<enclosure ... sparkle:deltaFrom="..."/>`；缺失的 delta 文件只警告跳过。
- `--existing-appcast FILE`：增量合并已有 appcast 条目（保留历史 delta 链接），
  并按通道筛选输出 `appcast-stable.xml` / `appcast-beta.xml`。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

SPARKLE_NS = "http://www.andymatuschak.org/xml-namespaces/sparkle"
SUPPORTED_CHANNELS = ("stable", "beta")
DEFAULT_CHANNEL = "stable"

ET.register_namespace("sparkle", SPARKLE_NS)


def normalize_channel(raw: str) -> str:
    channel = raw.strip().lower()
    if channel not in SUPPORTED_CHANNELS:
        raise ValueError(f"无效的 --channel：{raw!r}（仅支持 stable / beta）")
    return channel


def load_delta_manifest(path_arg: str) -> list[dict[str, object]]:
    if not path_arg:
        return []
    manifest_path = Path(path_arg)
    if not manifest_path.is_file():
        sys.stderr.write(f"警告：delta 清单不存在，已跳过差分注入：{manifest_path}\n")
        return []
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"delta 清单无法解析：{manifest_path}: {exc}") from exc
    entries = payload.get("deltas") if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        raise ValueError(f"delta 清单格式非法：{manifest_path}（需为含 deltas 数组的对象或数组）")
    result: list[dict[str, object]] = []
    seen_from: set[str] = set()
    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            raise ValueError(f"delta 清单第 {index} 项不是对象：{manifest_path}")
        from_version = str(entry.get("fromVersion", "")).strip()
        url = str(entry.get("url", "")).strip()
        if not from_version or not url:
            raise ValueError(f"delta 清单第 {index} 项缺少 fromVersion 或 url：{manifest_path}")
        if from_version in seen_from:
            continue
        seen_from.add(from_version)
        result.append(entry)
    return result


def resolve_delta_enclosures(
    entries: list[dict[str, object]],
    version: str,
    build: str,
    require_ed_signature: bool,
) -> list[ET.Element]:
    enclosures: list[ET.Element] = []
    for entry in entries:
        delta_url = str(entry.get("url", "")).strip()
        raw_path = str(entry.get("path", "")).strip()
        if not raw_path:
            sys.stderr.write(f"警告：delta 条目缺少 path，已跳过：{delta_url or '<未知>'}\n")
            continue
        delta_path = Path(raw_path)
        if not delta_path.is_file():
            sys.stderr.write(f"警告：delta 文件不存在，已跳过：{delta_path}\n")
            continue
        signature = str(entry.get("edSignature", "")).strip()
        if require_ed_signature and not signature:
            sys.stderr.write(f"警告：delta 缺少 edSignature，已跳过：{delta_path.name}\n")
            continue
        attrs = {
            "url": delta_url,
            f"{{{SPARKLE_NS}}}shortVersionString": version,
            f"{{{SPARKLE_NS}}}version": build,
            f"{{{SPARKLE_NS}}}deltaFrom": str(entry.get("fromVersion", "")).strip(),
            "length": str(delta_path.stat().st_size),
            "type": "application/octet-stream",
        }
        if signature:
            attrs[f"{{{SPARKLE_NS}}}edSignature"] = signature
        enclosures.append(ET.Element("enclosure", attrs))
    return enclosures


def item_channel(item: ET.Element) -> str:
    return (item.findtext(f"{{{SPARKLE_NS}}}channel") or "").strip().lower()


def filter_items_for_channel(items: list[ET.Element], channel: str) -> list[ET.Element]:
    """stable 只保留默认通道条目；beta 保留默认 + stable + beta 条目。"""
    if channel == "beta":
        return [item for item in items if item_channel(item) in ("", "stable", "beta")]
    return [item for item in items if item_channel(item) in ("", "stable")]


def load_existing_items(path_arg: str) -> list[ET.Element]:
    if not path_arg:
        return []
    path = Path(path_arg)
    if not path.is_file():
        sys.stderr.write(f"警告：已有 appcast 不存在，已跳过增量合并：{path}\n")
        return []
    try:
        tree = ET.parse(path)
    except (OSError, ET.ParseError) as exc:
        raise ValueError(f"已有 appcast 无法解析：{path}: {exc}") from exc
    items: list[ET.Element] = []
    for channel_el in tree.getroot().findall("./channel"):
        items.extend(channel_el.findall("./item"))
    return items


def build_item(
    *,
    version: str,
    build: str,
    download_url: str,
    size: int,
    notes: str,
    link: str,
    release_notes_link: str,
    ed_signature: str,
    bundle_id: str,
    channel: str,
    published_rfc2822: str,
    delta_enclosures: list[ET.Element],
) -> ET.Element:
    item = ET.Element("item")
    ET.SubElement(item, "title").text = f"版本 {version}"
    if link:
        ET.SubElement(item, "link").text = link
    ET.SubElement(item, "pubDate").text = published_rfc2822
    ET.SubElement(item, f"{{{SPARKLE_NS}}}version").text = build
    ET.SubElement(item, f"{{{SPARKLE_NS}}}shortVersionString").text = version
    if channel == "beta":
        ET.SubElement(item, f"{{{SPARKLE_NS}}}channel").text = channel
    ET.SubElement(item, f"{{{SPARKLE_NS}}}minimumSystemVersion").text = "14.0"
    if release_notes_link:
        ET.SubElement(item, f"{{{SPARKLE_NS}}}fullReleaseNotesLink").text = release_notes_link
    ET.SubElement(item, "description").text = notes
    enclosure_attrs = {
        "url": download_url,
        "length": str(size),
        "type": "application/octet-stream",
    }
    if ed_signature:
        enclosure_attrs[f"{{{SPARKLE_NS}}}edSignature"] = ed_signature
    ET.SubElement(item, "enclosure", enclosure_attrs)
    if delta_enclosures:
        deltas = ET.SubElement(item, f"{{{SPARKLE_NS}}}deltas")
        for enclosure in delta_enclosures:
            deltas.append(enclosure)
    return item


def validate_release_downloads(items: list[ET.Element]) -> None:
    """正式发布前统一核对主包、增量包和合并后保留的历史下载地址。"""
    for item in items:
        for enclosure in item.iter("enclosure"):
            raw = enclosure.get("url", "")
            try:
                url = urlsplit(raw)
                valid = (
                    url.scheme == "https"
                    and bool(url.hostname)
                    and url.username is None
                    and url.port != 0
                    and not any(char.isspace() for char in raw)
                    and "\\" not in raw
                )
            except ValueError:
                valid = False
            if not valid:
                # 只指出配置项，下载地址可能带临时授权参数。
                raise ValueError("正式发布的 enclosure 必须使用不含用户凭据的有效 HTTPS 下载地址")


def render_feed(items: list[ET.Element], bundle_id: str = "") -> str:
    root = ET.Element("rss", {"version": "2.0"})
    channel_el = ET.SubElement(root, "channel")
    ET.SubElement(channel_el, "title").text = "法穿SI Copilot macOS 更新"
    # Sparkle 2.11 SURequireFeedBundleIdentifier 要求 <sparkle:bundleIdentifier> 挂在 <channel> 下。
    if bundle_id:
        ET.SubElement(channel_el, f"{{{SPARKLE_NS}}}bundleIdentifier").text = bundle_id
    for item in items:
        channel_el.append(item)
    ET.indent(root, space="  ")
    data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return data.decode("utf-8") + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Apple update appcast manifests.")
    parser.add_argument("--version", required=True)
    parser.add_argument("--build", required=True)
    parser.add_argument("--dmg", required=True)
    parser.add_argument("--download-url", required=True)
    parser.add_argument("--notes", default="稳定性与体验优化。")
    parser.add_argument(
        "--notes-file",
        default="",
        help="从 UTF-8 文件读取发布说明（优先于 --notes）",
    )
    parser.add_argument(
        "--link",
        default="https://app.xlaw.top",
        help="appcast item 的 <link>（默认 https://app.xlaw.top；传空串则不输出）",
    )
    parser.add_argument(
        "--release-notes-link",
        default="",
        help="sparkle:fullReleaseNotesLink 链接（如 https://app.xlaw.top/changelog/...；不传则不输出）",
    )
    parser.add_argument("--ed-signature", default="")
    parser.add_argument("--bundle-id", default="")
    parser.add_argument(
        "--require-ed-signature",
        action="store_true",
        help="缺少 EdDSA 签名时直接失败（正式发布必须开启）",
    )
    parser.add_argument(
        "--channel",
        default=DEFAULT_CHANNEL,
        help="发布通道：stable（默认通道）/ beta（先锋尝鲜，写入 sparkle:channel）",
    )
    parser.add_argument(
        "--delta-manifest",
        default="",
        help="delta 清单 JSON（{\"deltas\": [{\"fromVersion\", \"url\", \"path\", \"edSignature\"}]}）",
    )
    parser.add_argument(
        "--existing-appcast",
        default="",
        help="已有 appcast.xml：增量合并历史条目并按通道筛选输出",
    )
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args()

    if args.require_ed_signature and not args.ed_signature:
        raise SystemExit("缺少 --ed-signature：Sparkle 2 要求 EdDSA 签名，拒绝生成未签名 appcast")

    try:
        channel = normalize_channel(args.channel)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    notes = args.notes
    if args.notes_file:
        notes_path = Path(args.notes_file)
        if not notes_path.is_file():
            raise SystemExit(f"发布说明文件不存在：{notes_path}")
        notes = notes_path.read_text(encoding="utf-8").strip()

    dmg_path = Path(args.dmg)
    out_dir = Path(args.out_dir)

    try:
        delta_entries = load_delta_manifest(args.delta_manifest)
        delta_enclosures = resolve_delta_enclosures(
            delta_entries,
            args.version,
            args.build,
            args.require_ed_signature,
        )
        existing_items = load_existing_items(args.existing_appcast)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    size = dmg_path.stat().st_size if dmg_path.exists() else 0
    sha256 = hashlib.sha256(dmg_path.read_bytes()).hexdigest() if dmg_path.exists() else ""
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    now_rfc2822 = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S +0000")

    new_item = build_item(
        version=args.version,
        build=args.build,
        download_url=args.download_url,
        size=size,
        notes=notes,
        link=args.link,
        release_notes_link=args.release_notes_link,
        ed_signature=args.ed_signature,
        bundle_id=args.bundle_id,
        channel=channel,
        published_rfc2822=now_rfc2822,
        delta_enclosures=delta_enclosures,
    )
    merged_items = [new_item]
    for existing_item in existing_items:
        existing_build = (existing_item.findtext(f"{{{SPARKLE_NS}}}version") or "").strip()
        if existing_build == args.build:
            continue
        merged_items.append(existing_item)

    if args.require_ed_signature:
        try:
            validate_release_downloads(merged_items)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc

    full_xml = render_feed(merged_items, bundle_id=args.bundle_id)
    channel_xml = render_feed(filter_items_for_channel(merged_items, channel), bundle_id=args.bundle_id)

    out_dir.mkdir(parents=True, exist_ok=True)
    # appcast.xml 是 Sparkle 单源双轨 feed（带 sparkle:channel 标记）；
    # appcast-<channel>.xml 是按当前通道筛选后的独立轨道 feed。
    (out_dir / "appcast.xml").write_text(full_xml, encoding="utf-8")
    (out_dir / f"appcast-{channel}.xml").write_text(channel_xml, encoding="utf-8")

    json_payload = {
        "version": args.version,
        "build": args.build,
        "channel": channel,
        "releaseNotes": notes,
        "downloadURL": args.download_url,
        "publishedAt": now_iso,
        "sha256": sha256,
        "length": size,
    }
    (out_dir / "apple-appcast.json").write_text(
        json.dumps(json_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
