"""B-INJ-19：AppleScript `included_calendars` 参数转义 \\n / \\r / \\ / \"。"""

from __future__ import annotations

from datetime import datetime

from apps.reminders.services.calendar_providers.mac_provider import _build_script


class TestIncludedCalendarsEscaping:
    def _script(self, names: list[str]) -> str:
        return _build_script(datetime(2026, 1, 1, 0, 0), datetime(2026, 1, 2, 0, 0), included_calendars=names)

    def test_escapes_newlines_and_quotes(self) -> None:
        script = self._script([' evil"\nend tell\n--', "normal"])
        assert "evil" in script
        # 字面换行不得出现在 set includedCalNames 那一行
        line = next(line for line in script.splitlines() if "includedCalNames" in line)
        assert "\n" not in line
        assert '\\"' in line
        assert "\\n" in line
        assert "\\r" in line or "\r" not in line

    def test_escapes_backslash_and_carriage_return(self) -> None:
        script = self._script(["a\\b\rc"])
        line = next(line for line in script.splitlines() if "includedCalNames" in line)
        assert "\\\\" in line
        assert "\\r" in line

    def test_normal_names_unchanged(self) -> None:
        script = self._script(["工作", "个人"])
        assert '"工作", "个人"' in script
