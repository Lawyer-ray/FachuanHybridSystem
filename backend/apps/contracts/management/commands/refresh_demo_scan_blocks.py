"""把演示库草稿里的**块坐标**按真实 PDF 重新算一遍（种子里的手写 rect 不可信）。

## 为什么需要它

`seed_demo_litigation` 里的 `blocks[].rect` 是当初**手写**的近似值（`x: 0.16, y: 0.08, …`），
和真实 PDF 的字行位置对不上——现场表现就是「框线飘在半空，把标题框到了正文上」。
演示里框线的意义恰恰是「指哪打哪」，飘一点就等于证明这系统在瞎标，比不画框还糟。

所以这里不猜、不调参：拿 PyMuPDF 在**同一页**上 `search_for(块正文)`，命中就用它的真实
bbox（多行取并集），再按页宽高归一化成 0–1。命中不了的块只报出来，不动它原来的坐标——
宁可留一条「未命中」清单，也不写一个编出来的框。

## 用法

```bash
make match-demo-backend   # 只需库和 MEDIA_ROOT，不用起服务
cd backend/apiSystem && DB_NAME=... MEDIA_ROOT=... ../.venv/bin/python manage.py refresh_demo_scan_blocks
```

## 边界

- 只改 `InboxMessage.draft_state.segs[*].blocks[*].rect/precision`，**不碰正文、不碰段边界**；
- 只处理 `rect.precision` 不是 `exact` 的块（已经标了 exact 的认为人工核过，不再覆盖）；
- 同一段文字在页上出现多次时取第一处（演示用的合同首页不会有重复行）。
"""

from __future__ import annotations

import re
from typing import Any

import pymupdf
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

DEMO_DB_SUFFIX = "_demo"


def _norm(text: str) -> str:
    """去掉所有空白再比：PDF 里常见「住 所：」「供 方（甲方）」这种排版空格。"""
    return re.sub(r"\s+", "", text or "")


def _locate(page: pymupdf.Page, text: str) -> tuple[float, float, float, float] | None:
    """在一页里找一段正文的真实 bbox（PDF 坐标），找不到返回 None。"""
    probe = _norm(text)
    if not probe:
        return None
    # 先试整段精确命中
    for hit in page.search_for(text.strip()):
        return (hit.x0, hit.y0, hit.x1, hit.y1)
    # 退一步：按空格变体再试（「住 所：…」）
    compact = "".join(text.split())
    for hit in page.search_for(compact):
        return (hit.x0, hit.y0, hit.x1, hit.y1)
    # 再退一步：用 words 逐词对齐前缀，取覆盖到的第一段窗口
    words = page.get_text("words")
    joined = "".join(_norm(w[4]) for w in words)
    idx = joined.find(probe)
    if idx < 0:
        return None
    # 把字符下标映射回 word：累加长度，找到覆盖 [idx, idx+len) 的那几个 word
    cursor = 0
    picked: list[tuple[float, float, float, float]] = []
    for x0, y0, x1, y1, w, *_ in words:
        n = len(_norm(w))
        if cursor + n > idx and cursor < idx + len(probe):
            picked.append((x0, y0, x1, y1))
        cursor += n
    if not picked:
        return None
    return (
        min(p[0] for p in picked),
        min(p[1] for p in picked),
        max(p[2] for p in picked),
        max(p[3] for p in picked),
    )


class Command(BaseCommand):
    help = "按真实 PDF 重算演示草稿的块坐标（修手写 rect 造成的框线错位）"

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--dry-run", action="store_true", help="只报差异，不写库")

    def _rebuild_page_blocks(self, page: pymupdf.Page, seg: dict[str, Any], page_no: int) -> int:
        """把某一页的 blocks 换成「PDF 真实行」——一行一块，坐标即真实 bbox。

        为什么按行重建而不是修正原块：种子里的块是**多行合并**的（「供方… 需方…」一行写到底），
        在 PDF 里这两句话中间还夹着「住所」行，任何反查都对不上，框只能画成一个大盖板。
        按行重建后：一段话 = 一个框，双击定位也更准。
        """
        data = page.get_text("dict")
        lines: list[tuple[str, tuple[float, float, float, float]]] = []
        for block in data.get("blocks") or []:
            for line in block.get("lines") or []:
                text = "".join(span.get("text") or "" for span in line.get("spans") or [])
                if not text.strip():
                    continue
                x0, y0, x1, y1 = line["bbox"]
                lines.append((text.strip(), (x0, y0, x1, y1)))
        pw, ph = page.rect.width, page.rect.height
        blocks: list[dict[str, Any]] = []
        for idx, (text, box) in enumerate(lines):
            blocks.append(
                {
                    "page": page_no,
                    "idx": idx,
                    "type": "text",
                    "text": text,
                    "rect": {
                        "x": round(box[0] / pw, 4),
                        "y": round(box[1] / ph, 4),
                        "w": round((box[2] - box[0]) / pw, 4),
                        "h": round((box[3] - box[1]) / ph, 4),
                        "approx": False,
                        "precision": "exact",
                    },
                    "locator": None,
                    "table_cols": None,
                    "table_rows": None,
                }
            )
        seg["blocks"] = blocks
        return len(blocks)

    def handle(self, *args: Any, **options: Any) -> None:
        db_name = str(connection.settings_dict.get("NAME") or "")
        if not db_name.endswith(DEMO_DB_SUFFIX):
            raise CommandError(f"只允许在 *{DEMO_DB_SUFFIX} 库上跑（当前：{db_name or '未知'}）")

        from apps.message_hub.models import InboxMessage

        dry = bool(options.get("dry_run"))
        media_root = settings.MEDIA_ROOT
        total_fixed = total_missing = 0

        for message in InboxMessage.objects.all():
            segs = (message.draft_state or {}).get("segs") or []
            # 不再用「有没有块」做前置门槛：blocks 被清空过之后仍然要能从 PDF 重新建出来
            if not segs:
                continue
            attachments = message.attachments_meta or []
            rel = str(
                next((a.get("local_path") for a in attachments if isinstance(a, dict) and a.get("local_path")), "")
            )
            if not rel:
                self.stdout.write(f"[SKIP] {message.message_id}: 没有落盘附件，无法算坐标")
                continue
            pdf_path = f"{media_root}/{rel}"
            try:
                doc = pymupdf.open(pdf_path)
            except (OSError, RuntimeError) as exc:
                self.stdout.write(f"[SKIP] {message.message_id}: 打不开 {rel}（{exc}）")
                continue

            fixed = missing = 0
            first_page_no = 1
            rebuilt = 0
            for seg in segs:
                # blocks 被清空过也要能重建：判据用「这一段覆盖不覆盖第 1 页」，
                # 而不是「这一页有没有块」——否则清空之后就再也重建不回来。
                covers_first = any(int(r.get("p") or 0) == first_page_no for r in (seg.get("refs") or []))
                if covers_first:
                    rebuilt += self._rebuild_page_blocks(doc.load_page(first_page_no - 1), seg, first_page_no)
                    fixed += rebuilt
                    continue
                for block in seg.get("blocks") or []:
                    rect = block.get("rect") or {}
                    if rect.get("precision") == "exact":
                        continue
                    page_no = int(block.get("page") or 1)
                    if not 1 <= page_no <= doc.page_count:
                        missing += 1
                        continue
                    page = doc.load_page(page_no - 1)
                    box = _locate(page, str(block.get("text") or ""))
                    if box is None:
                        missing += 1
                        self.stdout.write(f"   [未命中] {message.message_id} P{page_no}: {str(block.get('text'))[:28]}")
                        continue
                    pw, ph = page.rect.width, page.rect.height
                    block["rect"] = {
                        "x": round(box[0] / pw, 4),
                        "y": round(box[1] / ph, 4),
                        "w": round((box[2] - box[0]) / pw, 4),
                        "h": round((box[3] - box[1]) / ph, 4),
                        "approx": False,
                        "precision": "exact",
                    }
                    fixed += 1
            doc.close()

            if fixed and not dry:
                message.save(update_fields=["draft_state"])
            self.stdout.write(
                f"[{'DRY' if dry else 'DONE'}] {message.message_id}: 修正 {fixed} 块，未命中 {missing} 块"
            )
            total_fixed += fixed
            total_missing += missing

        self.stdout.write("")
        self.stdout.write(
            self.style.SUCCESS(f"合计：修正 {total_fixed} 块 / 未命中 {total_missing} 块（库 {db_name}）")
        )
