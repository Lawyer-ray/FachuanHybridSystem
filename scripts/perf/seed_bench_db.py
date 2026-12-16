#!/usr/bin/env python3
"""向隔离基准库 perf_fachuan（127.0.0.1:18084）幂等种入匿名业务数据。

用法（仓库根或 backend 目录均可）::

    backend/.venv/bin/python scripts/perf/seed_bench_db.py            # 幂等种入
    backend/.venv/bin/python scripts/perf/seed_bench_db.py --reset    # 先清本脚本数据再种入

硬约束（CONTRACT.md §2.0）：
- 只允许 ``perf_fachuan @ 127.0.0.1:18084``；初始化后显式校验，否则拒写。
- 全匿名：当事人001 / 测试合同-001 / (2026)测0001号 / 1380000xxxx，绝无真实 PII。
- 固定 ``random.seed(20261216)``，重复执行结果一致（幂等，不产生重复行）。
- ``--reset`` 只删本脚本造的数据（name 前缀 / username / source_type），
  不 TRUNCATE 整库、不 drop。
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import random
import sys
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BACKEND_DIR = _REPO_ROOT / "backend"
_BACKEND_API_DIR = _BACKEND_DIR / "apiSystem"

_SEED = 20261216

FIRM_NAME = "基准测试律所"
ADMIN_USERNAME = "bench_admin"
ADMIN_PASSWORD = "BenchPass123!"  # pragma: allowlist secret
ADMIN_REAL_NAME = "基准管理员"
CONTRACT_PREFIX = "测试合同-"
CASE_PREFIX = "测试案件-"
CASE_NUMBER_PREFIX = "(2026)测"
CLIENT_PREFIX = "当事人"
SOURCE_DISPLAY_NAME = "基准测试消息源"
SOURCE_TYPE = "court_inbox"
INBOX_MESSAGE_ID_PREFIX = "bench-msg-"
INBOX_SUBJECT_PREFIX = "测试邮件-"

CONTRACT_COUNT = 100
CASE_COUNT = 200
CLIENT_COUNT = 200
INBOX_COUNT = 500

_BASE_DATE = date(2026, 1, 1)
_BASE_RECEIVED_AT = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)


def _bootstrap_django() -> None:
    """设置基准库环境并初始化 Django；``sys.argv`` 注入 test 跳过启动期迁移检查。"""
    sys.argv = ["bench", "test"]
    os.environ["DJANGO_SETTINGS_MODULE"] = "apiSystem.settings"
    os.environ.setdefault("DB_NAME", "perf_fachuan")
    os.environ.setdefault("DB_HOST", "127.0.0.1")
    os.environ.setdefault("DB_PORT", "18084")
    os.environ.setdefault("DB_USER", "postgres")
    os.environ.setdefault("DJANGO_DEBUG", "true")
    os.environ.setdefault("SMOKE_ADMIN_PASSWORD", "x")
    # 顺序即优先级：backend/apiSystem/apiSystem 是 apiSystem 包，backend 让 apps 可导入
    sys.path.insert(0, str(_BACKEND_DIR))
    sys.path.insert(0, str(_BACKEND_API_DIR))

    import django

    django.setup()


def _assert_perf_database() -> None:
    """硬闸门：不是 perf_fachuan@18084 就拒绝写入（防误写 fachuan_dev）。"""
    from django.conf import settings

    db = settings.DATABASES["default"]
    name = str(db.get("NAME") or "")
    port = int(str(db.get("PORT") or 0))
    if name != "perf_fachuan" or port != 18084:
        raise SystemExit(f"拒绝写入非基准库：DB_NAME={name} DB_PORT={port}（只允许 perf_fachuan@18084）")


def reset_bench_data() -> None:
    """只删本脚本造的数据（命名前缀 / 固定 username / source_type），不 TRUNCATE 整库。"""
    from apps.cases.models import Case, CaseLog, CaseNumber, CaseParty
    from apps.client.models import Client
    from apps.contracts.models import Contract
    from apps.message_hub.models import InboxMessage, MessageSource
    from apps.organization.models import LawFirm, Lawyer

    source_qs = MessageSource.objects.filter(source_type=SOURCE_TYPE, display_name=SOURCE_DISPLAY_NAME)
    InboxMessage.objects.filter(source__in=source_qs).delete()
    InboxMessage.objects.filter(message_id__startswith=INBOX_MESSAGE_ID_PREFIX).delete()
    source_qs.delete()

    case_ids = list(Case.objects.filter(name__startswith=CASE_PREFIX).values_list("id", flat=True))
    CaseLog.objects.filter(case_id__in=case_ids).delete()
    CaseParty.objects.filter(case_id__in=case_ids).delete()
    CaseNumber.objects.filter(case_id__in=case_ids).delete()
    Case.objects.filter(id__in=case_ids).delete()

    Contract.objects.filter(name__startswith=CONTRACT_PREFIX).delete()
    Client.objects.filter(name__startswith=CLIENT_PREFIX).delete()
    Lawyer.objects.filter(username=ADMIN_USERNAME).delete()
    LawFirm.objects.filter(name=FIRM_NAME).delete()


def _ensure_law_firm() -> Any:
    from apps.organization.models import LawFirm

    firm = LawFirm.objects.filter(name=FIRM_NAME).first()
    if firm is None:
        firm = LawFirm.objects.create(name=FIRM_NAME, address="测试市测试区测试路1号")
    return firm


def _ensure_admin(firm: Any) -> Any:
    from django.contrib.auth import get_user_model

    user_model = get_user_model()
    admin = user_model.objects.filter(username=ADMIN_USERNAME).first()
    if admin is None:
        return user_model.objects.create_superuser(
            username=ADMIN_USERNAME,
            email=None,
            password=ADMIN_PASSWORD,
            is_staff=True,
            is_admin=True,
            real_name=ADMIN_REAL_NAME,
            law_firm=firm,
        )

    changed = False
    if not admin.check_password(ADMIN_PASSWORD):
        admin.set_password(ADMIN_PASSWORD)
        changed = True
    expected = {
        "is_superuser": True,
        "is_staff": True,
        "is_admin": True,
        "is_active": True,
        "law_firm_id": firm.id,
        "real_name": ADMIN_REAL_NAME,
    }
    for field, value in expected.items():
        if getattr(admin, field) != value:
            setattr(admin, field, value)
            changed = True
    if changed:
        admin.save()
    return admin


def _ensure_clients() -> list[Any]:
    from apps.client.models import Client

    names = [f"{CLIENT_PREFIX}{i:03d}" for i in range(1, CLIENT_COUNT + 1)]
    existing = set(Client.objects.filter(name__in=names).values_list("name", flat=True))
    missing = [
        Client(
            name=name,
            phone=f"1380000{idx:04d}",
            client_type="natural",
            is_our_client=idx % 2 == 0,
            address=f"测试市测试区测试路{idx:03d}号",
        )
        for idx, name in enumerate(names, start=1)
        if name not in existing
    ]
    if missing:
        Client.objects.bulk_create(missing, batch_size=200)
    by_name = {c.name: c for c in Client.objects.filter(name__in=names)}
    return [by_name[name] for name in names]


def _ensure_contracts() -> list[Any]:
    from apps.contracts.models import Contract
    from apps.core.models.enums import CaseType

    case_types = [c.value for c in CaseType]
    statuses = ["active", "unsigned", "archived"]
    fee_modes = ["FIXED", "SEMI_RISK", "FULL_RISK", "CUSTOM"]
    names = [f"{CONTRACT_PREFIX}{i:03d}" for i in range(1, CONTRACT_COUNT + 1)]
    existing = set(Contract.objects.filter(name__in=names).values_list("name", flat=True))
    missing = [
        Contract(
            name=name,
            case_type=case_types[idx % len(case_types)],
            status=statuses[idx % len(statuses)],
            fee_mode=fee_modes[idx % len(fee_modes)],
            specified_date=_BASE_DATE + timedelta(days=idx),
            fixed_amount=Decimal("10000.00") + Decimal(idx * 100),
            is_filed=False,
        )
        for idx, name in enumerate(names, start=1)
        if name not in existing
    ]
    if missing:
        Contract.objects.bulk_create(missing, batch_size=100)
    by_name = {c.name: c for c in Contract.objects.filter(name__in=names)}
    return [by_name[name] for name in names]


def _ensure_cases(contracts: list[Any]) -> list[Any]:
    from apps.cases.models import Case
    from apps.core.models.enums import CaseStage, CaseStatus, SimpleCaseType

    case_types = [c.value for c in SimpleCaseType]
    statuses = [
        CaseStatus.ACTIVE.value,
        CaseStatus.ACTIVE.value,
        CaseStatus.ACTIVE.value,
        CaseStatus.ACTIVE.value,
        CaseStatus.CLOSED.value,
    ]
    stages = [CaseStage.FIRST_TRIAL.value, CaseStage.SECOND_TRIAL.value, CaseStage.ENFORCEMENT.value]
    causes = ["合同纠纷", "买卖合同纠纷", "民间借贷纠纷", "劳动合同纠纷"]
    names = [f"{CASE_PREFIX}{i:03d}" for i in range(1, CASE_COUNT + 1)]
    existing = set(Case.objects.filter(name__in=names).values_list("name", flat=True))
    missing = [
        Case(
            contract=contracts[(idx - 1) % len(contracts)],
            name=name,
            status=statuses[idx % len(statuses)],
            case_type=case_types[idx % len(case_types)],
            cause_of_action=causes[idx % len(causes)],
            current_stage=stages[idx % len(stages)],
            start_date=_BASE_DATE + timedelta(days=idx),
            specified_date=_BASE_DATE + timedelta(days=idx),
            target_amount=Decimal("50000.00") + Decimal(idx * 1000),
            is_filed=False,
        )
        for idx, name in enumerate(names, start=1)
        if name not in existing
    ]
    if missing:
        Case.objects.bulk_create(missing, batch_size=200)
    by_name = {c.name: c for c in Case.objects.filter(name__in=names)}
    return [by_name[name] for name in names]


def _ensure_case_numbers(cases: list[Any]) -> int:
    from apps.cases.models import CaseNumber

    case_ids = [c.id for c in cases]
    expected = {case_id: f"{CASE_NUMBER_PREFIX}{idx:04d}号" for idx, case_id in enumerate(case_ids, start=1)}
    existing = set(CaseNumber.objects.filter(case_id__in=case_ids).values_list("case_id", "number"))
    missing = [
        CaseNumber(case_id=case_id, number=number, is_active=True)
        for case_id, number in expected.items()
        if (case_id, number) not in existing
    ]
    if missing:
        CaseNumber.objects.bulk_create(missing, batch_size=200)
    return int(CaseNumber.objects.filter(case_id__in=case_ids).count())


def _ensure_case_logs(cases: list[Any], admin: Any) -> int:
    from apps.cases.models import CaseLog

    case_ids = [c.id for c in cases]
    expected: list[tuple[int, str, date]] = []
    for idx, case_id in enumerate(case_ids, start=1):
        log_count = 2 + (idx % 2)  # 2 或 3 条
        for j in range(1, log_count + 1):
            expected.append(
                (
                    case_id,
                    f"测试日志-{idx:03d}-{j}：匿名基准日志内容，记录测试事项进展。",
                    _BASE_DATE + timedelta(days=idx + j),
                )
            )
    existing = set(CaseLog.objects.filter(case_id__in=case_ids).values_list("case_id", "content"))
    missing = [
        CaseLog(case_id=case_id, content=content, actor=admin, event_date=event_date)
        for case_id, content, event_date in expected
        if (case_id, content) not in existing
    ]
    if missing:
        CaseLog.objects.bulk_create(missing, batch_size=500)
    return int(CaseLog.objects.filter(case_id__in=case_ids).count())


def _ensure_case_parties(cases: list[Any], clients: list[Any]) -> int:
    from apps.cases.models import CaseParty

    case_ids = [c.id for c in cases]
    legal_statuses = ("plaintiff", "defendant", "third")
    expected = [(case.id, clients[idx % len(clients)].id) for idx, case in enumerate(cases)]
    existing = set(CaseParty.objects.filter(case_id__in=case_ids).values_list("case_id", "client_id"))
    missing = [
        CaseParty(case_id=case_id, client_id=client_id, legal_status=legal_statuses[idx % len(legal_statuses)])
        for idx, (case_id, client_id) in enumerate(expected)
        if (case_id, client_id) not in existing
    ]
    if missing:
        CaseParty.objects.bulk_create(missing, batch_size=200)
    return int(CaseParty.objects.filter(case_id__in=case_ids).count())


def _ensure_message_source() -> Any:
    from apps.message_hub.models import MessageSource

    source = MessageSource.objects.filter(source_type=SOURCE_TYPE, display_name=SOURCE_DISPLAY_NAME).first()
    if source is None:
        source = MessageSource.objects.create(
            source_type=SOURCE_TYPE,
            display_name=SOURCE_DISPLAY_NAME,
            is_enabled=False,
            sync_since=datetime(2026, 1, 1, tzinfo=UTC),
        )
    return source


def _ensure_inbox_messages(source: Any) -> int:
    from apps.message_hub.models import InboxMessage

    message_ids = [f"{INBOX_MESSAGE_ID_PREFIX}{i:04d}" for i in range(1, INBOX_COUNT + 1)]
    existing = set(
        InboxMessage.objects.filter(source=source, message_id__in=message_ids).values_list("message_id", flat=True)
    )
    missing = [
        InboxMessage(
            source=source,
            message_id=message_id,
            subject=f"{INBOX_SUBJECT_PREFIX}{i:04d}",
            sender=f"发送方{i % 20:02d}@example.test",
            received_at=_BASE_RECEIVED_AT - timedelta(minutes=i),
            body_text=f"匿名测试邮件正文 {i:04d}：用于基准测试的中文消息内容，不包含真实当事人信息。",
            has_attachments=i % 3 == 0,
            attachments_meta=[],
            draft_state={},
        )
        for i, message_id in enumerate(message_ids, start=1)
        if message_id not in existing
    ]
    if missing:
        InboxMessage.objects.bulk_create(missing, batch_size=500)
    return int(InboxMessage.objects.filter(source=source, message_id__in=message_ids).count())


def seed_bench_data(*, reset: bool) -> dict[str, Any]:
    from django.contrib.auth import get_user_model
    from django.db import transaction

    from apps.cases.models import Case
    from apps.client.models import Client
    from apps.contracts.models import Contract
    from apps.message_hub.models import MessageSource
    from apps.organization.models import LawFirm

    with transaction.atomic():
        if reset:
            reset_bench_data()
        firm = _ensure_law_firm()
        admin = _ensure_admin(firm)
        clients = _ensure_clients()
        contracts = _ensure_contracts()
        cases = _ensure_cases(contracts)
        case_number_count = _ensure_case_numbers(cases)
        case_log_count = _ensure_case_logs(cases, admin)
        case_party_count = _ensure_case_parties(cases, clients)
        source = _ensure_message_source()
        inbox_count = _ensure_inbox_messages(source)

    return {
        "admin_username": ADMIN_USERNAME,
        "law_firms": LawFirm.objects.filter(name=FIRM_NAME).count(),
        "lawyers": get_user_model().objects.filter(username=ADMIN_USERNAME).count(),
        "contracts": Contract.objects.filter(name__startswith=CONTRACT_PREFIX).count(),
        "cases": Case.objects.filter(name__startswith=CASE_PREFIX).count(),
        "case_numbers": case_number_count,
        "case_logs": case_log_count,
        "case_parties": case_party_count,
        "clients": Client.objects.filter(name__startswith=CLIENT_PREFIX).count(),
        "message_sources": MessageSource.objects.filter(
            source_type=SOURCE_TYPE, display_name=SOURCE_DISPLAY_NAME
        ).count(),
        "inbox_messages": inbox_count,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="向 perf_fachuan 幂等种入匿名基准数据")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="先删除本脚本造的数据（name 前缀 / username / source_type），再种入",
    )
    args = parser.parse_args(argv)
    random.seed(_SEED)
    # 启动期日志/横幅统一拐到 stderr，保证 stdout 最后只留 counts JSON
    with contextlib.redirect_stdout(sys.stderr):
        _bootstrap_django()
        _assert_perf_database()
        counts = seed_bench_data(reset=args.reset)
    print(json.dumps(counts, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
