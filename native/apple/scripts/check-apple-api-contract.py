#!/usr/bin/env python3
"""OpenAPI + SSE 契约 ↔ Swift Codable 自动对账门禁（MAC-33，纯 stdlib，只读）。

用法：python3 native/apple/scripts/check-apple-api-contract.py [--repo-root DIR] [--json]
三项对账（任一漂移 → 退出码 1）：SSE 事件 type/字段/类型对齐；REST 调用路径+Method 对齐
openapi.json；核心 Codable 字段按 CodingKeys / convertFromSnakeCase 反转 snake_case 后对齐
响应 schema（含数组元素类型）。两个已知 OpenAPI 缺口打印 SKIP，补齐后自动转真实校验。
退出码：0 通过，1 契约漂移，2 CLI / 文件解析错误。
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

SWIFT_SOURCE_REL = Path("native/apple/FachuanKit/Sources/FachuanKit")
SWIFT_APPS_REL = Path("native/apple/Apps")
OPENAPI_REL = Path("backend/openapi.json")
SSE_PY_REL = Path("backend/apps/agent/sse_types.py")
SSE_TS_REL = Path("frontend/src/features/copilot/sse-events.ts")
REST_FILES = ("LiveCopilotAPI.swift", "MenuBarDomainAPI.swift", "DocWorkspaceAPI.swift")
REST_VERBS = {
    "get": "get", "getRaw": "get", "post": "post", "postWithStatus": "post",
    "postRawJSON": "post", "put": "put", "patch": "patch", "delete": "delete",
    "deleteVoid": "delete", "upload": "post",
}
REST_CALL_RE = re.compile(r"\bclient\.(getRaw|get|postWithStatus|postRawJSON|post|put|patch|deleteVoid|delete|upload|makeRequest)\s*\(")
LITERAL_ANN_RE = re.compile(r'^\s*(?:Literal|typing\.Literal)\[(.*)\]\s*$', re.S)
TOKEN_RE = re.compile(r'"""[\s\S]*?"""|"(?:[^"\\\n]|\\.)*"|//[^\n]*|/\*[\s\S]*?\*/')
KNOWN_NOOP_SSE_TYPES: dict[str, str] = {}
KNOWN_UNCONSUMED_SSE_FIELDS = {
    ("ui_action", "sequence"): "ui_action.sequence 批次序号；原生按单步或 WebView 桥接执行，不重排批次。",
    ("ui_action", "batch_id"): "ui_action.batch_id 批次 id；原生按单步或 WebView 桥接执行，不消费批次。",
    ("ui_action", "batch_index"): "ui_action.batch_index 批次序号；原生按单步或 WebView 桥接执行，不消费批次。",
}
UNRESOLVED_REST_SKIPS: dict[tuple[str, int], str] = {}  # 无法静态解析的 (file, line) → 理由；真实仓当前为空
# (模型名, Swift 文件, 线缆解码结构体, ((method, path), ...))；PendingApproval/PendingQuestion 公开模型非 Codable，实际由离线补拉 DTO 手动映射。
CONTRACT_MODELS = (
    ("AgentSession", "Models.swift", "AgentSession", (("get", "/api/v1/agent/sessions"), ("post", "/api/v1/agent/sessions"))),
    ("PendingApproval", "LiveCopilotAPI.swift", "PendingApprovalDTO", (("get", "/api/v1/agent/approvals/pending"),)),
    ("PendingQuestion", "LiveCopilotAPI.swift", "PendingQuestionDTO", (("get", "/api/v1/agent/questions/pending"),)),
    ("DocApplyResponse", "DocWorkspaceAPI.swift", "DocApplyResponse", (("post", "/api/v1/doc-workspace/apply"), ("post", "/api/v1/doc-workspace/apply-batch"))),
    ("ReminderWire", "CaseDeadlineModel.swift", "ReminderWire", (("get", "/api/v1/reminders/list"),)),
    ("CourtSmsItem", "MenuBarCourtSmsModels.swift", "CourtSmsItem", (("get", "/api/v1/automation/court-sms"),)),
    ("PaymentIntakeItem", "MenuBarFinanceModels.swift", "PaymentIntakeItem", (("get", "/api/v1/contracts/finance/intake/pending"),)),
    ("InvoiceIntakeItem", "MenuBarInvoiceModels.swift", "InvoiceIntakeItem", (("get", "/api/v1/contracts/finance/invoice-intake/pending"),)),
)


class ContractResult:
    def __init__(self) -> None:
        self.errors, self.skips, self.stats = [], [], {}

def _mask(src: str, keep_strings: bool) -> str:
    """等长遮罩：注释→空格；keep_strings=False 时字符串内容也遮成空格（保留引号与偏移）。"""
    def repl(m: re.Match) -> str:
        token = m.group(0)
        if token.startswith('"'):
            return token if keep_strings else '"' + re.sub(r"[^\n]", " ", token[1:-1]) + '"'
        return re.sub(r"[^\n]", " ", token)
    return TOKEN_RE.sub(repl, src)


def match_balanced(masked: str, open_idx: int, opening: str, closing: str) -> int:
    depth = 0
    for i in range(open_idx, len(masked)):
        ch = masked[i]
        depth += (ch == opening) - (ch == closing)
        if ch == closing and depth == 0: return i
    return -1


def camel_to_snake(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", name)).lower()


def parse_swift_struct(source: str, name: str):
    """返回 (stored properties [(名, 类型)], CodingKeys 映射)；结构体不存在返回 None。"""
    structure, comments = _mask(source, False), _mask(source, True)
    match = re.search(r"\bstruct\s+" + re.escape(name) + r"\b[^{]*\{", structure)
    end = match_balanced(structure, match.end() - 1, "{", "}") if match else -1
    if not match or end < 0: return None
    body_s, body_c = structure[match.end():end], comments[match.end():end]
    properties, coding_keys = [], {}
    keys_match = re.search(r"\benum\s+CodingKeys\s*:\s*String\s*,\s*CodingKey\s*\{", body_s)
    if keys_match:
        k_end = match_balanced(body_s, keys_match.end() - 1, "{", "}")
        for chunk in re.split(r"\bcase\s+", body_c[keys_match.end():k_end])[1:] if k_end > 0 else []:
            for token in chunk.replace("\n", ",").split(","):
                item = re.match(r'^\s*([A-Za-z_]\w*)(?:\s*=\s*"([^"]*)")?', token)
                if item: coding_keys[item.group(1)] = item.group(2) if item.group(2) is not None else item.group(1)
    for line in body_c.splitlines():
        stripped = line.strip()
        if not stripped or re.match(r"^(?:\w+\s+)?static\b", stripped): continue
        item = re.match(r"^(?:(?:public|private|internal|fileprivate|package|nonisolated)\s+)*(?:var|let)\s+([A-Za-z_]\w*)\s*:\s*([^{=\n]+?)(?:\s*=\s*.*)?\s*$", stripped)
        if item: properties.append((item.group(1), item.group(2).strip()))
    return properties, coding_keys


def swift_wire_key(prop: str, coding_keys: dict[str, str]) -> str: return camel_to_snake(coding_keys.get(prop, prop))


def parse_sse_types_py(source: str) -> dict[str, dict]:
    """返回 {type 字面量: {"class": 类名, "fields": [(字段名, 是否必填, 注解文本)]}}（含基类字段）。"""
    tree = ast.parse(source)
    fields_by_class, bases_by_class, raw_events = {}, {}, []
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        bases_by_class[node.name] = tuple(b.id for b in node.bases if isinstance(b, ast.Name))
        fields = []
        for stmt in node.body:
            if not isinstance(stmt, ast.AnnAssign) or not isinstance(stmt.target, ast.Name):
                continue
            if stmt.target.id != "type":
                fields.append((stmt.target.id, stmt.value is None, ast.unparse(stmt.annotation)))
                continue
            ann = stmt.annotation
            base = ann.value if isinstance(ann, ast.Subscript) else None
            base_name = base.id if isinstance(base, ast.Name) else (base.attr if isinstance(base, ast.Attribute) else "") if base else ""
            if base_name == "Literal" and isinstance(ann, ast.Subscript):
                elts = ann.slice.elts if isinstance(ann.slice, ast.Tuple) else [ann.slice]
                raw_events += [(e.value, node.name) for e in elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
        fields_by_class[node.name] = fields
    def collect(name: str, seen: tuple[str, ...] = ()):
        if name in seen: return []
        items = list(fields_by_class.get(name, []))
        names = {f[0] for f in items}
        for base in bases_by_class.get(name, ()):
            for item in collect(base, seen + (name,)):
                if item[0] not in names: items.append(item); names.add(item[0])
        return items
    return {type_name: {"class": cls, "fields": collect(cls)} for type_name, cls in raw_events}


def parse_sse_types_ts(source: str) -> list[str]:
    masked = re.sub(r"//[^\n]*", "", re.sub(r"/\*.*?\*/", "", source, flags=re.S))
    return re.findall(r"\btype\s*:\s*['\"]([a-z_]+)['\"]", masked)


def find_agent_stream_event(swift_dir: Path):
    candidates = [swift_dir / "Models.swift", swift_dir / "TranscriptModels.swift"]
    candidates += sorted(p for p in swift_dir.glob("*.swift") if p not in candidates)
    properties, decoded = None, set()
    for path in candidates:
        if not path.is_file(): continue
        text = path.read_text(encoding="utf-8")
        if properties is None:
            parsed = parse_swift_struct(text, "AgentStreamEvent")
            properties = parsed[0] if parsed else None
        if not decoded:
            structure, comments = _mask(text, False), _mask(text, True)
            for ext in re.finditer(r"\bextension\s+AgentStreamEvent\b[^{]*\{", structure):
                end = match_balanced(structure, ext.end() - 1, "{", "}")
                block = comments[ext.end():end] if end > 0 else ""
                if "init(from decoder" not in block: continue
                decoded |= set(re.findall(r'\b(?:str|int|double|bool|strings|object)\(\s*"([^"]+)"\s*\)', block))
                decoded |= set(re.findall(r'\bobj\[\s*"([^"]+)"\s*\]', block))
                break
        if properties is not None and decoded: break
    return properties, decoded


def python_type_category(annotation: str) -> str:
    text = annotation.strip()
    parts = [p.strip() for p in text.split("|") if p.strip() not in ("None", "NoneType")]
    text = parts[0] if len(parts) == 1 else text
    literal = LITERAL_ANN_RE.match(text)
    if literal:
        return "string" if re.search(r"['\"][^'\"]*['\"]", literal.group(1)) else "any"
    base = text.split("[", 1)[0].strip()
    return {"str": "string", "int": "integer", "float": "number", "bool": "boolean", "list": "array", "List": "array", "Sequence": "array", "tuple": "array", "dict": "object", "Dict": "object", "Mapping": "object"}.get(base, "any")


def swift_type_category(swift_type: str):
    text = swift_type.strip().rstrip("?").strip()
    mapping = {"String": "string", "Int": "integer", "Double": "number", "Bool": "boolean", "JSONValue": "any", "Any": "any", "AnyObject": "any"}
    if text in mapping:
        return mapping[text], None
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        return ("object", None) if ":" in inner else ("array", swift_type_category(inner)[0])
    return "object", None


def _swift_literal_lines(swift_dir: Path) -> list[str]:
    lines = []
    for path in sorted(swift_dir.rglob("*.swift")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.lstrip().startswith(("//", "*", "/*")):
                lines.append(line if "://" in line else line.split("//", 1)[0])
    return lines


def check_sse_contract(repo_root: Path, swift_dir: Path, result: ContractResult) -> None:
    err, skip = result.errors.append, result.skips.append
    py_path, ts_path = repo_root / SSE_PY_REL, repo_root / SSE_TS_REL
    if not py_path.is_file():
        err(f"SSE 契约源缺失：{SSE_PY_REL}"); return
    try:
        events = parse_sse_types_py(py_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, SyntaxError) as exc:
        err(f"SSE 契约源无法解析：{SSE_PY_REL}: {exc}"); return
    py_types = set(events)
    if ts_path.is_file():
        ts_types = set(parse_sse_types_ts(ts_path.read_text(encoding="utf-8")))
        if ts_types != py_types:
            err(f"SSE 前端生成物与 sse_types.py 不同源：TS 缺 {sorted(py_types - ts_types)}，TS 多 {sorted(ts_types - py_types)}")
        result.stats["sseTsTypes"] = len(ts_types)
    else:
        skip(f"SSE TS 生成物缺失（{SSE_TS_REL}），仅以 sse_types.py 为源")
    properties, decoded = find_agent_stream_event(swift_dir)
    if properties is None or not decoded:
        err("未找到 Swift struct AgentStreamEvent 或其一 init(from:) 解码键"); return
    prop_types = {camel_to_snake(p): t for p, t in properties if p != "type"}
    for prop, _ in properties:
        if prop != "type" and camel_to_snake(prop) not in decoded:
            err(f"AgentStreamEvent.{prop}: 属性已声明但 init(from:) 未解码键 {camel_to_snake(prop)!r}")
    literal_lines = _swift_literal_lines(swift_dir)
    for type_name in sorted(py_types):
        if type_name in KNOWN_NOOP_SSE_TYPES:
            skip(f"SSE 类型 {type_name}: {KNOWN_NOOP_SSE_TYPES[type_name]}")
        elif not any(f'"{type_name}"' in line for line in literal_lines):
            err(f"SSE 事件类型 {type_name!r} 在 Swift 源码中未见处理引用（需接入或登记 KNOWN_NOOP_SSE_TYPES）")
        for field_name, _required, annotation in events[type_name]["fields"]:
            if field_name not in decoded:
                reason = KNOWN_UNCONSUMED_SSE_FIELDS.get((type_name, field_name))
                if reason: skip(f"SSE 字段 {type_name}.{field_name}: {reason}")
                else: err(f"SSE {type_name}.{field_name}: AgentStreamEvent 未解码该字段（补属性+init 解码或登记 KNOWN_UNCONSUMED_SSE_FIELDS）")
                continue
            if field_name in prop_types:
                py_cat, swift_cat = python_type_category(annotation), swift_type_category(prop_types[field_name])[0]
                if not (py_cat in ("any", swift_cat) or swift_cat == "any" or {py_cat, swift_cat} == {"integer", "number"}):
                    err(f"SSE {type_name}.{field_name}: 类型冲突（Python {annotation} → {py_cat}，Swift {prop_types[field_name]} → {swift_cat}）")
    result.stats["sseEventTypes"] = len(py_types)
    result.stats["sseDecodedKeys"] = len(decoded)


def normalize_swift_api_path(raw_literal: str) -> str:
    s = re.sub(r"\{[^{}/]*\}", "{param}", re.sub(r"\\\([^()]*\)", "{param}", raw_literal).split("?", 1)[0].strip())
    s = s if s.startswith("/") else "/" + s
    if s != "/api/v1" and not s.startswith("/api/v1/"):
        s = "/api/v1" + s
    return re.sub(r"/{2,}", "/", s)


def normalize_openapi_template(path: str) -> str: return re.sub(r"\{[^/{}]+\}", "{param}", path)


def _string_literal(expr: str):
    match = re.fullmatch(r'"((?:[^"\\]|\\.)*)"', expr.strip(), re.S)
    return match.group(1) if match else None


def _arg_spans(masked: str, start: int, end: int) -> list[tuple[int, int]]:
    spans, depth, cur = [], 0, start
    for i in range(start, end):
        ch = masked[i]
        if ch in "([{": depth += 1
        elif ch in ")]}": depth -= 1
        elif ch == "," and depth == 0: spans.append((cur, i)); cur = i + 1
    spans.append((cur, end))
    trimmed = []
    for s, e in spans:
        while s < e and masked[s].isspace(): s += 1
        while e > s and masked[e - 1].isspace(): e -= 1
        if s < e: trimmed.append((s, e))
    return trimmed


def _identifier_literals(comments: str, blocks: list[tuple[int, int]], offset: int, ident: str) -> list[str]:
    containing = [b for b in blocks if b[0] < offset < b[1]]
    if not containing: return []
    start, end = min(containing, key=lambda b: b[1] - b[0])
    pattern = re.compile(r"(?:^|\n)[ \t]*(?:(?:let|var)\s+)?" + re.escape(ident) + r'\s*(?::[^=\n]+)?=\s*"((?:[^"\\]|\\.)*)"')
    return list(dict.fromkeys(m.group(1) for m in pattern.finditer(comments[start:end])))


def extract_rest_calls(source: str, label: str):
    """返回 (calls=[(method, 归一化路径, 原始字面量, file:line)], unresolved=[(file, line, expr)])。"""
    structure, comments = _mask(source, False), _mask(source, True)
    blocks = []
    for fm in re.finditer(r"\bfunc\s+[A-Za-z_]\w*\s*[<(]", structure):
        brace = structure.find("{", fm.end())
        end = match_balanced(structure, brace, "{", "}") if brace >= 0 else -1
        if end > brace >= 0:
            blocks.append((brace, end))
    calls, unresolved = [], []
    for match in REST_CALL_RE.finditer(structure):
        verb, line_no = match.group(1), source.count("\n", 0, match.start()) + 1
        close_idx = match_balanced(structure, match.end() - 1, "(", ")")
        if close_idx < 0:
            unresolved.append((label, line_no, f"client.{verb}(...)")); continue
        args = [comments[s:e] for s, e in _arg_spans(structure, match.end(), close_idx)]
        if verb == "makeRequest":
            named = {m.group(1): m.group(2).strip() for arg in args if (m := re.match(r"^(\w+)\s*:\s*(.*)$", arg, re.S))}
            method_literal, path_expr = _string_literal(named.get("method", "")), named.get("path")
            if method_literal is None or path_expr is None:
                unresolved.append((label, line_no, f"client.makeRequest(args={args})")); continue
            method = method_literal.strip().lower()
        else:
            method, path_expr = REST_VERBS[verb], (args[0] if args else "")
        literal = _string_literal(path_expr)
        candidates = [literal] if literal is not None else (
            _identifier_literals(comments, blocks, match.start(), path_expr) if re.fullmatch(r"[A-Za-z_]\w*", path_expr) else [])
        if not candidates:
            unresolved.append((label, line_no, f"client.{verb}({path_expr})")); continue
        calls += [(method, normalize_swift_api_path(raw), raw, f"{label}:{line_no}") for raw in candidates]
    return calls, unresolved


def check_rest_contract(repo_root: Path, swift_dir: Path, paths: dict, result: ContractResult) -> None:
    index: dict[str, dict[str, dict]] = {}
    for path, methods in paths.items():
        bucket = index.setdefault(normalize_openapi_template(path), {})
        for method, op in methods.items():
            if method in ("get", "post", "put", "patch", "delete"):
                bucket[method] = op if isinstance(op, dict) else {}
    total = 0
    targets: list[tuple[str, Path]] = []
    seen: set[Path] = set()
    for filename in REST_FILES:
        file_path = swift_dir / filename
        if not file_path.is_file():
            result.errors.append(f"REST API 源文件缺失：{SWIFT_SOURCE_REL / filename}"); continue
        targets.append((filename, file_path))
        seen.add(file_path.resolve())
    scan_roots = [swift_dir]
    apps_dir = repo_root / SWIFT_APPS_REL
    if apps_dir.is_dir():
        scan_roots.append(apps_dir)
    for root in scan_roots:
        for file_path in sorted(root.rglob("*.swift")):
            resolved = file_path.resolve()
            if resolved in seen: continue
            seen.add(resolved)
            rel_label = str(file_path.relative_to(repo_root / "native" / "apple")) if (repo_root / "native" / "apple") in file_path.parents else file_path.name
            targets.append((rel_label, file_path))
    for label, file_path in targets:
        calls, unresolved = extract_rest_calls(file_path.read_text(encoding="utf-8"), label)
        for item_label, line_no, expr in unresolved:
            reason = UNRESOLVED_REST_SKIPS.get((item_label, line_no))
            if reason: result.skips.append(f"REST 动态路径 {item_label}:{line_no} ({expr}): {reason}")
            else: result.errors.append(f"REST 调用无法静态解析：{item_label}:{line_no} {expr}（改为字面量/局部变量赋值或登记 UNRESOLVED_REST_SKIPS）")
        for method, path, raw, location in calls:
            total += 1
            ops = index.get(path)
            if not ops or method not in ops:
                result.errors.append(f"REST {location}: {method.upper()} {path} 在 openapi.json 不存在（原始字面量 {raw!r}；该路径已声明方法 {sorted(ops) if ops else []}）")
            elif ops[method].get("deprecated"):
                result.errors.append(f"REST {location}: {method.upper()} {path} 在 openapi.json 已标废弃")
    result.stats["restCalls"] = total


def _deref(schema: dict, components: dict) -> dict:
    while isinstance(schema, dict) and "$ref" in schema:
        schema = components.get(schema["$ref"].split("/")[-1], {})
    return schema


def _branches(schema: dict, components: dict) -> list[dict]:
    node = _deref(schema, components)
    for key in ("anyOf", "oneOf"):
        if isinstance(node.get(key), list):
            out = [b for sub in node[key] if _deref(sub, components).get("type") != "null" for b in _branches(sub, components)]
            return out or [node]
    return [node]


def schema_categories(schema: dict, components: dict) -> set[str]:
    cats: set[str] = set()
    for node in _branches(schema, components):
        type_name = node.get("type")
        if isinstance(type_name, list):
            cats.update(t for t in type_name if t != "null")
        elif type_name:
            cats.add(type_name)
        elif "properties" in node or "additionalProperties" in node:
            cats.add("object")
        elif "items" in node:
            cats.add("array")
        elif "enum" in node:
            cats.add("string")
        else:
            cats.add("any")
    return cats or {"any"}


def endpoint_item_schema(paths: dict, path: str, method: str, components: dict):
    op = paths.get(path, {}).get(method)
    if not isinstance(op, dict): return None, f"openapi.json 缺少端点 {method.upper()} {path}"
    for code, response in (op.get("responses") or {}).items():
        if not str(code).startswith("2"): continue
        schema = ((response or {}).get("content") or {}).get("application/json", {}).get("schema")
        if not schema: continue
        item = _deref(schema, components)
        for _ in range(6):
            props = item.get("properties") or {}
            if item.get("type") == "array": item = _deref(item.get("items", {}), components)
            elif "items" in props: item = _deref(props["items"], components)
            else: return item, None
        return item, None
    return None, f"{method.upper()} {path} 无 2xx application/json 响应 schema"


def type_compatible(swift_type: str, openapi_schemas: list[dict], components: dict):
    """每个声明该字段的端点 schema 都必须与 Swift 类型兼容（不能靠另一端点兜底）。"""
    swift_cat, element_cat = swift_type_category(swift_type)
    if swift_cat == "any": return True, ""
    for schema in openapi_schemas:
        allowed = schema_categories(schema, components)
        if "any" in allowed: continue
        allowed.discard("null")
        if not (swift_cat in allowed or (swift_cat == "number" and "integer" in allowed)):
            return False, f"Swift {swift_type}（{swift_cat}）与 OpenAPI {sorted(allowed) or ['<empty>']} 不兼容"
        if swift_cat != "array" or element_cat in (None, "any", "object"): continue
        item_cats = set().union(*(schema_categories(b.get("items", {}), components)
                                  for b in _branches(schema, components) if b.get("type") == "array"))
        if not ("any" in item_cats or element_cat in item_cats or (element_cat == "number" and "integer" in item_cats)):
            return False, f"数组元素类型不兼容（Swift {swift_type} → {element_cat}，OpenAPI items {sorted(item_cats) or ['<none>']}）"
    return True, ""


def unusable_contract_reason(model_name: str, item_schemas: list[dict], components: dict):
    """两个已知 OpenAPI 侧缺口：schema 补齐后条件失效、自动转入真实校验。"""
    union_props = {}
    for schema in item_schemas:
        union_props.update(_deref(schema, components).get("properties") or {})
    if model_name == "AgentSession" and "session_id" not in union_props:
        names = sorted((_deref(item_schemas[0], components).get("properties") or {}).keys())
        return ("backend/openapi.json 的 SessionOut 被 social_auth 同名模型覆盖（当前 properties="
                f"{names}），agent SessionOut（session_id/title/llm_model/...）未进入 openapi；"
                "见 apps/agent/schemas/session_schemas.py:45 与 apps/social_auth/api/social_auth_schemas.py:19 类名冲突。")
    if model_name == "PendingQuestion" and not union_props:
        return ("GET /api/v1/agent/questions/pending 的 response schema 是 list[dict[str, Any]]"
                "（additionalProperties: true，无 properties，见 apps/agent/api/question_api.py:63）；DTO 字段目前按 CONTRACT.md 契约表人工核对。")
    return None


def check_contract_models(swift_dir: Path, paths: dict, components: dict, result: ContractResult) -> None:
    checked = 0
    for model_name, swift_file, swift_struct, endpoints in CONTRACT_MODELS:
        swift_path = swift_dir / swift_file
        if not swift_path.is_file():
            result.errors.append(f"{model_name}: Swift 文件缺失 {SWIFT_SOURCE_REL / swift_file}"); continue
        parsed = parse_swift_struct(swift_path.read_text(encoding="utf-8"), swift_struct)
        if parsed is None:
            result.errors.append(f"{model_name}: Swift 结构体 {swift_struct} 不存在于 {swift_file}"); continue
        properties, coding_keys = parsed
        item_schemas, failed = [], False
        for method, path in endpoints:
            item, error = endpoint_item_schema(paths, path, method, components)
            if error or item is None:
                result.errors.append(f"{model_name}: {error}"); failed = True
            else:
                item_schemas.append(item)
        if failed: continue
        skip_reason = unusable_contract_reason(model_name, item_schemas, components)
        if skip_reason:
            result.skips.append(f"契约模型 {model_name}: {skip_reason}"); continue
        union_props: dict[str, list[dict]] = {}
        for schema in item_schemas:
            for key, value in (_deref(schema, components).get("properties") or {}).items():
                union_props.setdefault(key, []).append(value)
        for prop, prop_type in properties:
            wire = swift_wire_key(prop, coding_keys)
            if wire not in union_props:
                result.errors.append(f"{model_name}.{prop}: OpenAPI 响应无字段 {wire!r}（破坏性缺失；现有字段 {sorted(union_props)[:12]}...）"); continue
            checked += 1
            ok, detail = type_compatible(prop_type, union_props[wire], components)
            if not ok: result.errors.append(f"{model_name}.{prop}: {detail}")
    result.stats["contractFields"] = checked


def run_checks(repo_root: Path) -> ContractResult:
    result = ContractResult()
    openapi_path = repo_root / OPENAPI_REL
    if not openapi_path.is_file():
        result.errors.append(f"openapi.json 缺失：{OPENAPI_REL}"); return result
    try:
        spec = json.loads(openapi_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        result.errors.append(f"openapi.json 无法解析：{exc}"); return result
    swift_dir = repo_root / SWIFT_SOURCE_REL
    if not swift_dir.is_dir():
        result.errors.append(f"Swift 源码目录缺失：{SWIFT_SOURCE_REL}"); return result
    paths, components = spec.get("paths") or {}, (spec.get("components") or {}).get("schemas") or {}
    check_sse_contract(repo_root, swift_dir, result)
    check_rest_contract(repo_root, swift_dir, paths, result)
    check_contract_models(swift_dir, paths, components, result)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OpenAPI + SSE ↔ Swift Codable 契约对账门禁（只读）。")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[3])
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if not args.repo_root.is_dir():
        sys.stderr.write(f"ERROR repo-root 不存在：{args.repo_root}\n"); return 2
    result = run_checks(args.repo_root)
    ok = not result.errors
    if args.json:
        sys.stdout.write(json.dumps({"ok": ok, "stats": result.stats, "skips": result.skips, "errors": result.errors}, ensure_ascii=False, indent=2) + "\n")
    else:
        if ok:
            sys.stdout.write(f"PASS apple-api-contract (sse events={result.stats.get('sseEventTypes', 0)}, decoded keys={result.stats.get('sseDecodedKeys', 0)}, rest calls={result.stats.get('restCalls', 0)}, contract fields={result.stats.get('contractFields', 0)}, skips={len(result.skips)})\n")
        else:
            sys.stdout.write(f"FAIL apple-api-contract ({len(result.errors)} error(s), {len(result.skips)} skip(s))\n")
        for error in result.errors: sys.stdout.write(f"  ERROR {error}\n")
        for skip in result.skips: sys.stdout.write(f"  SKIP {skip}\n")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
