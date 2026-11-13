"""Hull hides go through ONE per-frame rule (engine/hull_visibility.py).

`hull_visibility.flush` pushes a ship hull's visibility only on a change
against its own cache, so a stray direct `set_visible(hull_iid, ...)` elsewhere
would be neither combined with the other hide reasons nor undone: it would
stick. This guard parses the engine and fails on any `.set_visible(` call
outside hull_visibility.py that is not exempted in place by a
`# hull-visibility-guard: <reason>` comment on the call's line or the line
above (characters, planets, debris and chunks are not hulls).

Spec: docs/superpowers/specs/2026-11-12-native-app-stage2-render-feed-design.md
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / "engine"
RULE = ENGINE / "hull_visibility.py"
MARK = "# hull-visibility-guard:"


def unexempted(src):
    """Line numbers of `<x>.set_visible(...)` calls in `src` with no
    exemption comment on the call's line or the one above."""
    lines = src.splitlines()
    out = []
    for node in ast.walk(ast.parse(src)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "set_visible"):
            here = lines[node.lineno - 1]
            above = lines[node.lineno - 2] if node.lineno > 1 else ""
            if MARK not in here and MARK not in above:
                out.append(node.lineno)
    return out


def test_no_direct_hull_set_visible_outside_the_rule():
    bad = []
    for path in sorted(ENGINE.rglob("*.py")):
        if path == RULE:
            continue
        for ln in unexempted(path.read_text(encoding="utf-8")):
            bad.append("%s:%d" % (path.relative_to(ROOT), ln))
    assert not bad, (
        "set_visible outside engine/hull_visibility.py (a ship hull hide "
        "must go through hull_visibility; a non-hull call needs a "
        "'%s <reason>' comment): %s" % (MARK, bad))


def test_the_guard_sees_a_bare_call_and_honours_the_exemption():
    assert unexempted("r.set_visible(iid, False)\n") == [1]
    assert unexempted("# hull-visibility-guard: planet\nr.set_visible(i, 1)\n") == []
    assert unexempted("r.set_visible(i, 1)  # hull-visibility-guard: x\n") == []
