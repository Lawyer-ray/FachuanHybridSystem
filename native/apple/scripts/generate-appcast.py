#!/usr/bin/env python3
"""生成 Apple AppUpdateChecker JSON 与 Sparkle 2 appcast.xml 更新清单。"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape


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
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args()

    if args.require_ed_signature and not args.ed_signature:
        raise SystemExit("缺少 --ed-signature：Sparkle 2 要求 EdDSA 签名，拒绝生成未签名 appcast")

    notes = args.notes
    if args.notes_file:
        notes_path = Path(args.notes_file)
        if not notes_path.is_file():
            raise SystemExit(f"发布说明文件不存在：{notes_path}")
        notes = notes_path.read_text(encoding="utf-8").strip()

    dmg_path = Path(args.dmg)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    size = dmg_path.stat().st_size if dmg_path.exists() else 0
    sha256 = hashlib.sha256(dmg_path.read_bytes()).hexdigest() if dmg_path.exists() else ""
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    now_rfc2822 = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S +0000")

    json_payload = {
        "version": args.version,
        "build": args.build,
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

    sig_attr = f' sparkle:edSignature="{escape(args.ed_signature)}"' if args.ed_signature else ""
    link_el = f"\n      <link>{escape(args.link)}</link>" if args.link else ""
    bundle_id_el = (
        f"\n      <sparkle:bundleIdentifier>{escape(args.bundle_id)}</sparkle:bundleIdentifier>"
        if args.bundle_id
        else ""
    )
    full_notes_el = (
        f"\n      <sparkle:fullReleaseNotesLink>{escape(args.release_notes_link)}</sparkle:fullReleaseNotesLink>"
        if args.release_notes_link
        else ""
    )
    xml_payload = f"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle">
  <channel>
    <title>法穿SI Copilot macOS 更新</title>
    <item>
      <title>版本 {escape(args.version)}</title>{link_el}
      <pubDate>{now_rfc2822}</pubDate>
      <sparkle:version>{escape(args.build)}</sparkle:version>
      <sparkle:shortVersionString>{escape(args.version)}</sparkle:shortVersionString>
      <sparkle:minimumSystemVersion>14.0</sparkle:minimumSystemVersion>{bundle_id_el}{full_notes_el}
      <description>{escape(notes)}</description>
      <enclosure url="{escape(args.download_url)}" length="{size}" type="application/octet-stream"{sig_attr}/>
    </item>
  </channel>
</rss>
"""
    (out_dir / "appcast.xml").write_text(xml_payload, encoding="utf-8")


if __name__ == "__main__":
    main()
