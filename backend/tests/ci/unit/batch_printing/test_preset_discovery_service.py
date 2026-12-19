"""PresetDiscoveryService 单元测试。"""

from __future__ import annotations

import plistlib
import sys
from pathlib import Path
from typing import Any

import pytest
from django.utils import timezone

from apps.batch_printing.models import PrintKeywordRule, PrintPresetSnapshot
from apps.batch_printing.services.preset import preset_discovery_service as preset_discovery_module
from apps.batch_printing.services.preset.preset_discovery_service import (
    PresetDiscoveryService,
    _CUPS_DEFAULT_PRESET_NAME,
    _PRESET_FILENAME_PREFIX,
    _PRESET_FILENAME_SUFFIX,
)

_LPSTAT_TWO_PRINTERS = (
    "printer HP_LaserJet is idle.  enabled since Tue 01 Oct 2025 10:00:00 AM UTC\n"
    "printer Canon_MF disabled since Tue 01 Oct 2025 10:00:00 AM UTC -\n"
    "\tPaused\n"
)
_HP_CURRENT_OPTIONS = "copies=2 number-up=2 sides=two-sided-long-edge media=A4\n"
_HP_SUPPORTED_OPTIONS = "PageSize/Media Size: A4 *Letter\nnumber-up/Number of Copies per Sheet: *1 2 4\n"
_CANON_CURRENT_OPTIONS = "copies=1\n"
_CANON_SUPPORTED_OPTIONS = "copies/Number of Copies: *1 2\n"


class _FakeCompleted:
    def __init__(self, stdout: str, returncode: int = 0) -> None:
        self.stdout = stdout
        self.stderr = ""
        self.returncode = returncode


class _LpCommandRecorder:
    """替身 subprocess.run：按完整命令行返回预置输出，未登记的命令视为命令缺失。"""

    def __init__(self, responses: dict[tuple[str, ...], _FakeCompleted]) -> None:
        self._responses = responses
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, command: list[str], **_kwargs: Any) -> _FakeCompleted:
        key = tuple(command)
        self.calls.append(key)
        response = self._responses.get(key)
        if response is None:
            raise FileNotFoundError(command[0])
        return response


def _cups_responses() -> dict[tuple[str, ...], _FakeCompleted]:
    return {
        ("lpstat", "-p"): _FakeCompleted(_LPSTAT_TWO_PRINTERS),
        ("lpoptions", "-p", "HP_LaserJet"): _FakeCompleted(_HP_CURRENT_OPTIONS),
        ("lpoptions", "-p", "Canon_MF"): _FakeCompleted(_CANON_CURRENT_OPTIONS),
        ("lpoptions", "-p", "HP_LaserJet", "-l"): _FakeCompleted(_HP_SUPPORTED_OPTIONS),
        ("lpoptions", "-p", "Canon_MF", "-l"): _FakeCompleted(_CANON_SUPPORTED_OPTIONS),
    }


class TestPresetDiscoveryService:
    """验证 macOS 打印预置解析兼容不同 plist 结构。"""

    def test_collect_preset_records_supports_modern_mac_structure(self) -> None:
        service = PresetDiscoveryService()
        payload = {
            "黑白双面": {
                "com.apple.print.preset.id": "黑白双面",
                "com.apple.print.preset.settings": {
                    "number-up": "1",
                    "CNDuplex": "DuplexFront",
                },
            },
            "彩色双面": {
                "com.apple.print.preset.behavior": 0,
                "com.apple.print.preset.settings": {
                    "ColorModel": "RGB",
                },
            },
            "com.apple.print.v2.lastUsedSettingsPref": {
                "number-up": "1",
            },
        }

        records = service._collect_preset_records(payload, "canonprinter")
        record_map = {item.preset_name: item for item in records}

        assert set(record_map) == {"黑白双面", "彩色双面"}
        assert record_map["黑白双面"].printer_name == "canonprinter"
        assert record_map["黑白双面"].raw_settings["CNDuplex"] == "DuplexFront"
        assert record_map["彩色双面"].raw_settings["ColorModel"] == "RGB"

    def test_collect_preset_records_keeps_legacy_structure_compatible(self) -> None:
        service = PresetDiscoveryService()
        payload = {
            "presets": [
                {
                    "PMPresetName": "归档",
                    "PMPrintSettings": {
                        "number-up": 2,
                    },
                }
            ]
        }

        records = service._collect_preset_records(payload, "legacy_printer")

        assert len(records) == 1
        assert records[0].printer_name == "legacy_printer"
        assert records[0].preset_name == "归档"
        assert records[0].raw_settings == {"number-up": 2}


class TestLinuxCupsDiscovery:
    """Linux 分支：lpstat 列打印机 + lpoptions 读当前默认选项。"""

    def test_discover_presets_reads_lpstat_and_current_lpoptions(self, monkeypatch: pytest.MonkeyPatch) -> None:
        recorder = _LpCommandRecorder(_cups_responses())
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr(preset_discovery_module.subprocess, "run", recorder)

        records = PresetDiscoveryService().discover_presets()
        record_map = {item.printer_name: item for item in records}

        assert set(record_map) == {"HP_LaserJet", "Canon_MF"}
        assert record_map["HP_LaserJet"].preset_name == _CUPS_DEFAULT_PRESET_NAME
        assert record_map["HP_LaserJet"].raw_settings == {
            "copies": "2",
            "number-up": "2",
            "sides": "two-sided-long-edge",
            "media": "A4",
        }
        assert record_map["Canon_MF"].preset_name == _CUPS_DEFAULT_PRESET_NAME
        assert record_map["Canon_MF"].raw_settings == {"copies": "1"}
        # 发现阶段只读当前默认选项，不带 -l
        assert ("lpstat", "-p") in recorder.calls
        assert ("lpoptions", "-p", "HP_LaserJet") in recorder.calls
        assert not any("-l" in call for call in recorder.calls)

    def test_discover_presets_returns_empty_when_lpstat_missing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _missing(*_args: Any, **_kwargs: Any) -> _FakeCompleted:
            raise FileNotFoundError("lpstat")

        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr(preset_discovery_module.subprocess, "run", _missing)

        assert PresetDiscoveryService().discover_presets() == []

    def test_discover_presets_returns_empty_when_lpstat_nonzero(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr(
            preset_discovery_module.subprocess,
            "run",
            lambda *_args, **_kwargs: _FakeCompleted("", returncode=1),
        )

        assert PresetDiscoveryService().discover_presets() == []

    def test_parse_lpoptions_pairs_merges_lines_and_ignores_unparsable(self) -> None:
        service = PresetDiscoveryService()

        merged = service._parse_lpoptions_pairs(
            "copies=2 sides=two-sided\n\nnumber-up=2\n junk\nmedia='A4 Long Edge'\n"
        )
        assert merged == {
            "copies": "2",
            "sides": "two-sided",
            "number-up": "2",
            "media": "A4 Long Edge",
        }
        # 引号不闭合的整行丢弃，其他行仍生效
        assert service._parse_lpoptions_pairs("copies=2\nbroken='oops\n") == {"copies": "2"}

    def test_discover_presets_unsupported_platform_returns_empty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        recorder = _LpCommandRecorder({})
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(preset_discovery_module.subprocess, "run", recorder)

        assert PresetDiscoveryService().discover_presets() == []
        assert recorder.calls == []


@pytest.mark.django_db
class TestSyncPresetsBySource:
    """sync_presets 按平台写 preset_source，且只清理同来源的陈旧快照。"""

    def _create_snapshot(self, *, printer_name: str, preset_name: str, preset_source: str) -> PrintPresetSnapshot:
        return PrintPresetSnapshot.objects.create(
            printer_name=printer_name,
            preset_name=preset_name,
            printer_display_name=printer_name,
            preset_source=preset_source,
            raw_settings_payload={},
            executable_options_payload={},
            supported_option_names=[],
            last_synced_at=timezone.now(),
        )

    def test_linux_sync_marks_cups_source_and_deletes_only_cups_rows(self, monkeypatch: pytest.MonkeyPatch) -> None:
        stale_cups = self._create_snapshot(
            printer_name="Old_Printer", preset_name="系统默认", preset_source="cups_lpoptions"
        )
        referenced_cups = self._create_snapshot(
            printer_name="Kept_Printer", preset_name="系统默认", preset_source="cups_lpoptions"
        )
        PrintKeywordRule.objects.create(
            keyword="起诉状", printer_name="Kept_Printer", preset_snapshot=referenced_cups, priority=1
        )
        stale_mac = self._create_snapshot(
            printer_name="Old_Mac_Printer", preset_name="黑白双面", preset_source="mac_plist"
        )

        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr(preset_discovery_module.subprocess, "run", _LpCommandRecorder(_cups_responses()))

        result = PresetDiscoveryService().sync_presets()

        assert result == {"discovered": 2, "upserted": 2}
        assert not PrintPresetSnapshot.objects.filter(id=stale_cups.id).exists()
        assert PrintPresetSnapshot.objects.filter(id=referenced_cups.id).exists()
        assert PrintPresetSnapshot.objects.filter(id=stale_mac.id).exists()

        snapshot = PrintPresetSnapshot.objects.get(printer_name="HP_LaserJet", preset_name=_CUPS_DEFAULT_PRESET_NAME)
        assert snapshot.preset_source == "cups_lpoptions"
        # `lpoptions -l` 的选项名带描述（`名字/描述: 取值`），沿用现有切分规则
        assert snapshot.supported_option_names == [
            "PageSize/Media Size",
            "number-up/Number of Copies per Sheet",
        ]
        assert snapshot.executable_options_payload == {"number-up": "2", "sides": "two-sided-long-edge"}

    def test_darwin_sync_keeps_mac_source_and_deletes_only_mac_rows(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        preferences_dir = tmp_path / "Preferences"
        preferences_dir.mkdir()
        plist_path = preferences_dir / f"{_PRESET_FILENAME_PREFIX}HP_LaserJet{_PRESET_FILENAME_SUFFIX}"
        with plist_path.open("wb") as fp:
            plistlib.dump({"PMPresetName": "黑白双面", "PMPrintSettings": {"number-up": 2, "sides": "two-sided"}}, fp)
        stale_mac = self._create_snapshot(printer_name="Gone_Printer", preset_name="旧预置", preset_source="mac_plist")
        cups_row = self._create_snapshot(
            printer_name="Gone_Printer", preset_name="系统默认", preset_source="cups_lpoptions"
        )

        monkeypatch.setattr(sys, "platform", "darwin")
        recorder = _LpCommandRecorder({("lpoptions", "-p", "HP_LaserJet", "-l"): _FakeCompleted(_HP_SUPPORTED_OPTIONS)})
        monkeypatch.setattr(preset_discovery_module.subprocess, "run", recorder)
        service = PresetDiscoveryService()
        service.preferences_dir = preferences_dir

        result = service.sync_presets()

        assert result == {"discovered": 1, "upserted": 1}
        snapshot = PrintPresetSnapshot.objects.get(printer_name="HP_LaserJet", preset_name="黑白双面")
        assert snapshot.preset_source == "mac_plist"
        assert snapshot.executable_options_payload == {"number-up": "2", "sides": "two-sided"}
        assert not PrintPresetSnapshot.objects.filter(id=stale_mac.id).exists()
        assert PrintPresetSnapshot.objects.filter(id=cups_row.id).exists()
