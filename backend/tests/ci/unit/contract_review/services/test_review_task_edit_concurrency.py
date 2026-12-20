"""审查任务划词直改的并发串行与前值校验（b-0095-f1）。

`apply_to_task` 做的是「读整篇产物 → 落修订痕迹 → 整份覆写回同一个 output_file」。
读与写之间没有互斥时，两次并发直改各自读到同一份旧字节，后写者整份覆盖先落盘的
修订，而两端都收到 `applied=True`；这条链路不记 DocumentVersion，丢掉的修订无从
回溯（部署是 `uvicorn --workers 4`，`thread_sensitive=True` 只在单进程内串行）。

本文件钉住修复后的两条口径：

1. 两次并发直改必须**串行**落地，产物里两处修订都在；
2. 读-改期间文件被锁外写者改过（编辑器回写 / 手工替换），落盘前 409 而不是静默覆写。
"""

from __future__ import annotations

import threading
import time
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from django.db import connection
from docx import Document

from apps.contract_review.models.review_task import ReviewTask, TaskStatus
from apps.contract_review.services.patch.service import docx_full_text
from apps.contract_review.services.review import review_task_edit_service as task_edit
from apps.core.exceptions import ConflictError
from apps.onlyoffice.models import EditorSession
from apps.testing.factories import LawyerFactory
from tests.ci.unit.contract_review.services.patch.docx_fixtures import make_docx

pytestmark = pytest.mark.django_db(transaction=True)

#: 产物在 MEDIA_ROOT 下的相对路径（与 ReviewTask.output_file 同口径）
REL_OUTPUT = "contract_review/output/task.docx"

CLAUSE_PAYMENT = "甲方应于三十日内支付货款。"
CLAUSE_COURT = "因本合同产生的争议，由合同签订地人民法院管辖。"
PAYMENT_NEW = "甲方应于十五日内支付货款。"
COURT_NEW = "因本合同产生的争议，由甲方所在地人民法院管辖。"


@pytest.fixture
def task_output(tmp_path: Path, settings: Any) -> Any:
    """一个带真实产物的审查任务（`MEDIA_ROOT` 落在 `tmp_path`，不碰工作库 media/）。"""
    settings.MEDIA_ROOT = str(tmp_path)
    lawyer = LawyerFactory()
    path = tmp_path / REL_OUTPUT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(make_docx([CLAUSE_PAYMENT, CLAUSE_COURT]))
    task = ReviewTask.objects.create(
        user=lawyer,
        original_file="contract_review/uploads/src.docx",
        output_file=REL_OUTPUT,
        status=TaskStatus.COMPLETED,
    )
    # 先建会话行：并发时两个线程各自 `get_or_create` 会撞唯一约束，
    # 而这条用例要考的是文件读-改-写，不是会话行的插入竞争
    EditorSession.objects.create(
        task_type="contract_review", task_id=task.id, user=lawyer, source_path=REL_OUTPUT, saved_version=1
    )
    return lawyer, task, path


def test_two_concurrent_applies_keep_both_revisions(task_output: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    lawyer, task, path = task_output
    real_document = task_edit.Document

    def _slow_read(source: str) -> Document:
        # 拉长「读到旧字节」→「写回」的窗口：不拉长的话，快机器上可能一个线程已经
        # 写完另一个才开始读，修复前的丢更新就复现不出来（修复后这段等待在锁内，
        # 两个线程各自持锁睡，仍然只串行一件事）。
        doc = real_document(source)
        time.sleep(0.3)
        return doc

    monkeypatch.setattr(task_edit, "Document", _slow_read)
    barrier = threading.Barrier(2)
    outcomes: dict[str, str] = {}

    def _apply(name: str, selection: str, suggested: str) -> None:
        try:
            barrier.wait(timeout=10)
            result = task_edit.apply_to_task(task_id=task.id, selection=selection, suggested=suggested, user=lawyer)
            outcomes[name] = "applied" if result["applied"] else f"not-applied:{result['reason']}"
        except ConflictError as exc:  # 串行后不该出现冲突：两次写的是不同段落
            outcomes[name] = f"conflict:{exc.to_dict().get('code')}"
        except (OSError, RuntimeError, ValueError) as exc:
            # 不写 `except Exception`（全仓 ratchet 不许增长）；这几类覆盖并发下的
            # 真实失败面（os.replace 撞车 / 定位异常），其它异常直接冒泡显示原始栈
            outcomes[name] = f"error:{type(exc).__name__}:{exc}"
        finally:
            # 线程里开的连接必须自己关，否则 teardown 报「数据库还被会话占用」
            connection.close()

    threads = [
        threading.Thread(target=_apply, args=("payment", CLAUSE_PAYMENT, PAYMENT_NEW)),
        threading.Thread(target=_apply, args=("court", CLAUSE_COURT, COURT_NEW)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert outcomes == {"payment": "applied", "court": "applied"}, outcomes
    text = docx_full_text(Document(BytesIO(path.read_bytes())))
    assert PAYMENT_NEW in text, "第一处修订被后写者整份覆盖了"
    assert COURT_NEW in text, "第二处修订没落盘"


def test_external_write_between_read_and_replace_is_rejected(task_output: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """锁外的写者（别的进程里的编辑器回写、手工替换）不受锁约束，只能靠 mtime 前值发现。"""
    lawyer, task, path = task_output
    real_document = task_edit.Document
    external = make_docx(["锁外写者刚写进来的内容。"])

    def _document_with_external_write(source: str) -> Document:
        doc = real_document(source)
        # 模拟锁外写者：我们读完旧字节之后、落盘之前，文件被别人改写了
        path.write_bytes(external)
        return doc

    monkeypatch.setattr(task_edit, "Document", _document_with_external_write)

    with pytest.raises(ConflictError) as excinfo:
        task_edit.apply_to_task(task_id=task.id, selection=CLAUSE_PAYMENT, suggested=PAYMENT_NEW, user=lawyer)

    assert excinfo.value.to_dict().get("code") == "FILE_MODIFIED"
    # 冲突不是「已应用但没生效」：锁外写者的字节必须原样（不许先覆写再报错）
    assert path.read_bytes() == external
