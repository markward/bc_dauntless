"""tools/render_ab.py reaches into the golden A/B helpers (golden_ab_build as
`gbuild`, golden_ab_side as `gside`) by attribute. A rename there breaks
render_ab only on the code path that uses the name: `_build_type`, renamed
to `_cache_value(path, key)` by the golden A/B build fix, crashed every run
that had to set up a new base tree, after the base was already configured.

This reads render_ab's source and checks that each `gbuild.<name>` and
`gside.<name>` it uses exists, so a rename fails here instead."""
import ast
from pathlib import Path

from tools import golden_ab_build, golden_ab_side

RENDER_AB = Path(__file__).resolve().parents[2] / "tools" / "render_ab.py"
MODULES = {"gbuild": golden_ab_build, "gside": golden_ab_side}


def _used_attributes():
    tree = ast.parse(RENDER_AB.read_text(encoding="utf-8"))
    used = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id in MODULES
                and isinstance(node.ctx, ast.Load)):
            used.add((node.value.id, node.attr))
    return used


def test_render_ab_uses_helpers_by_their_current_names():
    used = _used_attributes()
    assert used, "found no gbuild./gside. use in render_ab.py"
    missing = sorted("%s.%s" % (alias, name) for alias, name in used
                     if not hasattr(MODULES[alias], name))
    assert not missing, ("render_ab.py uses names its helper modules no "
                         "longer define: %s" % ", ".join(missing))
