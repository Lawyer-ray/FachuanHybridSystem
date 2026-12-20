"""Guard: a wide ``status_code in (...)`` assertion must not be subsumed by the next narrow one.

``test_organization_api.py`` once paired ``in (200, 500)`` with a following unconditional
``== 200``; the membership assertion could never fail on its own. Sibling integration files
carry the same residue, so the scan is scoped to this file.
"""

from __future__ import annotations

import ast
import itertools
from pathlib import Path

_TARGET = Path(__file__).resolve().parents[1] / "integration" / "test_organization_api.py"


def _subsumed_pairs(source: str) -> list[str]:
    """Adjacent ``assert x.status_code in (...)`` -> ``assert x.status_code == N`` line pairs."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        for field in ("body", "orelse", "finalbody"):
            block = getattr(node, field, None)
            if not isinstance(block, list):
                continue
            for first, second in itertools.pairwise(block):
                if not (isinstance(first, ast.Assert) and isinstance(second, ast.Assert)):
                    continue
                wide, narrow = first.test, second.test
                if not (isinstance(wide, ast.Compare) and isinstance(narrow, ast.Compare)):
                    continue
                if [type(op) for op in wide.ops + narrow.ops] != [ast.In, ast.Eq]:
                    continue
                allowed, expected = wide.comparators[0], narrow.comparators[0]
                target = ast.unparse(wide.left)
                if (
                    target.endswith(".status_code")
                    and target == ast.unparse(narrow.left)
                    and isinstance(allowed, (ast.Tuple, ast.Set, ast.List))
                    and isinstance(expected, ast.Constant)
                    and expected.value in {e.value for e in allowed.elts if isinstance(e, ast.Constant)}
                ):
                    found.append(f":{first.lineno} 'in (...)' subsumed by :{second.lineno} '== {expected.value}'")
    return found


def test_organization_api_has_no_subsumed_status_code_membership_assertion():
    assert _subsumed_pairs(_TARGET.read_text(encoding="utf-8")) == []
