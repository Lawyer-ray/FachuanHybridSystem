#!/usr/bin/env python3
"""Localization catalog gate for native/apple/Apps/Shared/Localizable.xcstrings.

Stdlib only, read-only: reads one .xcstrings JSON file, prints a summary, and
exits 0 (pass) or 1 (gate errors). Never writes to the catalog or the repo.

Usage:
  python3 check-localization-gate.py Apps/Shared/Localizable.xcstrings \
      [--max-debt N] [--debt-scope han|all] [--allowlist FILE] \
      [--json] [--print-debt] [--self-test]

Rules:
  R0 duplicate JSON keys inside `strings` (or any object) are rejected.
  R1 sourceLanguage == "zh-Hans"; `strings` is a non-empty object.
  R2 every key has a non-empty `en` value OR `shouldTranslate: false`.
  R3 `shouldTranslate: false` + non-empty `en` is a warning (contradiction).
  R4 `en` placeholder signature matches the key (position-aware, `%%` escaped).
  R5 `en` value contains no Han, after removing brand allowlist (ALLOWED_CJK).
  R6 `zh-Hans` value, when present, equals the key.
  R7 `%arg` (xcstringstool draft artifact) in a key or any value is rejected.
  R8 `--max-debt N` fails when counted debt grows past N (ratchet). Counted
     debt = keys with `shouldTranslate: false`, restricted to keys containing
     Han by default (`--debt-scope han`), minus `--allowlist` exact keys.
     Default max-debt is 85: current catalog is 130 keys with debt 83 baseline
     (ratchet ceiling 85; originally W44-09 option A 94-key branch baseline).
Exit codes: 0 pass, 1 gate errors, 2 CLI/file errors.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ALLOWED_CJK = ("法穿SI Copilot", "法穿")
SYMBOLS = ("lld", "llu", "ld", "lf", "@", "d", "f", "u", "s")
DEFAULT_MAX_DEBT = 85  # 当前 catalog 130 键 / debt 83 基线，棘轮上限保持 85（原 W44-09 option A：94 键分支基线）


def has_han(text: str) -> bool:
    return any(
        0x3400 <= ord(ch) <= 0x4DBF
        or 0x4E00 <= ord(ch) <= 0x9FFF
        or 0xF900 <= ord(ch) <= 0xFAFF
        for ch in text
    )


def raw_placeholders(text: str):
    out, i, n = [], 0, len(text)
    while i < n:
        if text[i] != "%":
            i += 1
            continue
        if i + 1 < n and text[i + 1] == "%":
            i += 2
            continue
        j = i + 1
        digits = ""
        while j < n and text[j].isdigit():
            digits += text[j]
            j += 1
        position = None
        if digits and j < n and text[j] == "$":
            position = int(digits)
            j += 1
        else:
            j = i + 1
        matched = next((s for s in SYMBOLS if text.startswith(s, j)), None)
        if matched:
            out.append((position, matched))
            i = j + len(matched)
        else:
            i += 1
    return out


def placeholder_signature(text: str):
    raw = raw_placeholders(text)
    has_pos = any(p is not None for p, _ in raw)
    has_seq = any(p is None for p, _ in raw)
    if has_pos and has_seq:
        return [(str(p) if p is not None else "?", t) for p, t in raw] + [("mixed", "")]
    nxt, out = 1, []
    for pos, typ in raw:
        p = pos if pos is not None else nxt
        nxt = max(nxt, p + 1)
        out.append((str(p), typ))
    return sorted(out)


def string_values(localization):
    vals = []
    if not isinstance(localization, dict):
        return vals
    unit = localization.get("stringUnit")
    if isinstance(unit, dict):
        v = unit.get("value")
        if isinstance(v, str) and v:
            vals.append(v)
    variations = localization.get("variations")
    if isinstance(variations, dict):
        plural = variations.get("plural")
        if isinstance(plural, dict):
            for item in plural.values():
                if isinstance(item, dict):
                    u = item.get("stringUnit")
                    if isinstance(u, dict):
                        v = u.get("value")
                        if isinstance(v, str) and v:
                            vals.append(v)
    return vals


def load_catalog(text: str):
    """Parse JSON, returning (catalog, duplicate_key_errors)."""
    duplicates = []

    def hook(pairs):
        seen = set()
        for key, _ in pairs:
            if key in seen:
                duplicates.append(key)
            seen.add(key)
        return dict(pairs)

    return json.loads(text, object_pairs_hook=hook), duplicates


def check(catalog: dict, raw_duplicates=(), max_debt=None, debt_scope="han", allowlist=()):
    errors = [f"duplicate JSON key: {k!r}" for k in raw_duplicates]
    warnings, debt = [], []
    allowed = set(allowlist)
    if catalog.get("sourceLanguage") != "zh-Hans":
        errors.append(f"sourceLanguage must be zh-Hans, got {catalog.get('sourceLanguage')!r}")
    strings = catalog.get("strings")
    if not isinstance(strings, dict) or not strings:
        errors.append("strings must be a non-empty object")
        strings = {}
    translated = 0
    for key, entry in strings.items():
        if not isinstance(entry, dict):
            errors.append(f"{key!r}: entry must be an object")
            continue
        if "%arg" in key:
            errors.append(f"{key!r}: draft artifact %arg in key; use an explicit format first")
        loc = entry.get("localizations") or {}
        en_values = string_values(loc.get("en"))
        zh_values = string_values(loc.get("zh-Hans"))
        has_en = bool(en_values)
        should_translate = entry.get("shouldTranslate")
        if should_translate is False:
            debt.append(key)
            if has_en:
                warnings.append(f"{key!r}: has en translation but shouldTranslate is false")
        elif not has_en:
            errors.append(f"{key!r}: missing en translation and not marked shouldTranslate: false")
        if has_en:
            translated += 1
            expected = placeholder_signature(key)
            for value in en_values:
                if placeholder_signature(value) != expected:
                    errors.append(f"{key!r}: placeholder mismatch in en value {value!r}")
                stripped = value
                for brand in ALLOWED_CJK:
                    stripped = stripped.replace(brand, "")
                if has_han(stripped):
                    errors.append(f"{key!r}: en value still contains Han: {value!r}")
        for value in zh_values:
            if value != key:
                errors.append(f"{key!r}: zh-Hans value {value!r} must equal the key")
        for value in en_values + zh_values:
            if "%arg" in value:
                errors.append(f"{key!r}: draft artifact %arg in value {value!r}")
    counted = [
        k
        for k in debt
        if k not in allowed and (debt_scope == "all" or has_han(k))
    ]
    if max_debt is not None and len(counted) > max_debt:
        errors.append(
            f"localization debt grew to {len(counted)} "
            f"(scope={debt_scope}, baseline max {max_debt})"
        )
    return {
        "key_count": len(strings),
        "translated_en": translated,
        "should_translate_false": len(debt),
        "debt_counted": len(counted),
        "errors": errors,
        "warnings": warnings,
        "debt_keys": counted,
    }


def self_test() -> int:
    assert placeholder_signature("hi %@ %lld") == placeholder_signature("x %@ %lld")
    assert placeholder_signature("100%% %@") == [("1", "@")]
    assert placeholder_signature("%1$@ %2$lld") == [("1", "@"), ("2", "lld")]
    assert placeholder_signature("%@ %lld") != placeholder_signature("%lld %@")
    base = {"sourceLanguage": "zh-Hans", "strings": {"你好 %@": {"localizations": {
        "en": {"stringUnit": {"value": "Hello %@"}}, "zh-Hans": {"stringUnit": {"value": "你好 %@"}}}}}}
    assert not check(base)["errors"]
    draft = {"sourceLanguage": "zh-Hans", "strings": {"你好": {"shouldTranslate": False}}}
    assert not check(draft)["errors"] and check(draft)["debt_counted"] == 1
    assert check(draft, max_debt=0)["errors"]
    bad = {"sourceLanguage": "zh-Hans", "strings": {"%arg 待批": {"shouldTranslate": False}}}
    assert any("%arg" in e for e in check(bad)["errors"])
    mixed = {"sourceLanguage": "zh-Hans", "strings": {"a %@ %lld": {"localizations": {
        "en": {"stringUnit": {"value": "b %lld %@"}}}}}}
    assert any("placeholder mismatch" in e for e in check(mixed)["errors"])
    dup_catalog, dups = load_catalog('{"strings": {"a": {}, "a": {}}}')
    assert dups == ["a"] and any("duplicate JSON key" in e for e in check(dup_catalog, dups)["errors"])
    assert DEFAULT_MAX_DEBT == 85
    sys.stdout.write("self-test: OK (11 assertions)\n")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="String catalog localization gate (read-only).")
    ap.add_argument("catalog", type=Path, nargs="?")
    ap.add_argument("--max-debt", type=int, default=DEFAULT_MAX_DEBT)  # 当前 130 键 / debt 83，上限 85
    ap.add_argument("--debt-scope", choices=("han", "all"), default="han")
    ap.add_argument("--allowlist", type=Path, default=None,
                    help="file with exact non-translatable keys, one per line; # comments")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--print-debt", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if args.catalog is None:
        ap.error("catalog path is required")
    if not args.catalog.is_file():
        sys.stderr.write(f"ERROR catalog not found: {args.catalog}\n")
        return 2
    allowlist = []
    if args.allowlist:
        allowlist = [
            line.strip()
            for line in args.allowlist.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
    catalog, dups = load_catalog(args.catalog.read_text(encoding="utf-8"))
    result = check(catalog, dups, args.max_debt, args.debt_scope, allowlist)
    if args.print_debt:
        for key in result["debt_keys"]:
            sys.stdout.write(f"DEBT {key}\n")
    if args.json:
        sys.stdout.write(json.dumps({k: v for k, v in result.items() if k != "debt_keys"}, ensure_ascii=False) + "\n")
    else:
        sys.stdout.write(
            f"keys={result['key_count']} translated_en={result['translated_en']} "
            f"shouldTranslate_false={result['should_translate_false']} "
            f"debt_counted={result['debt_counted']} "
            f"errors={len(result['errors'])} warnings={len(result['warnings'])}\n"
        )
        for e in result["errors"]:
            sys.stdout.write(f"ERROR {e}\n")
        for w in result["warnings"]:
            sys.stdout.write(f"WARN {w}\n")
    return 1 if result["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
