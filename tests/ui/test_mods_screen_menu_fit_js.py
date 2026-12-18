"""Mods details screen: dropdown menus must stay inside the window (#45).

Repro (0.3.3, 4K, many species): open the Species picker on a row in the
middle of the "needs details" list. The menu is taller than the space
below the row, so msShowMenu flipped it ABOVE the row with top = r.top - h
and no clamp: top went negative, the first options were off-screen and a
mis-click on the visible part picked the wrong species.

Test from aktrftm's report on the issue.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "native/assets/ui-cef/js/mods_screen.js"

_HARNESS = r"""
const fs = require('fs'); const vm = require('vm');
const menu = {style: {}, innerHTML: '', scrollHeight: 0, offsetWidth: 220};
const ctx = {Math, window: {innerWidth: 1920, innerHeight: 0},
             document: {getElementById: () => menu, addEventListener: () => {}}};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[process.argv.length - 1], 'utf8'), ctx);
const cases = JSON.parse(process.argv[process.argv.length - 2]);
const out = cases.map(([vh, rowTop, menuH]) => {
  ctx.window.innerHeight = vh; menu.scrollHeight = menuH;
  const anchor = {getBoundingClientRect: () =>
      ({top: rowTop, bottom: rowTop + 24, left: 300})};
  ctx.msShowMenu(anchor, '<x>');
  const top = parseFloat(menu.style.top);
  const h = Math.min(parseFloat(menu.style.maxHeight || 1e9), menuH);
  return {top, bottom: top + h, vh};
});
process.stdout.write(JSON.stringify(out));
"""

# (viewport height, row top, menu content height)
CASES = [
    (1080, 500, 700),   # mid-screen row, tall menu: fits neither side
    (1080, 900, 400),   # near the bottom: opens above, fully visible
    (1080, 100, 400),   # near the top: opens below
    (720, 300, 1500),   # menu taller than the whole window: must scroll
]


def _run():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed")
    r = subprocess.run([node, "-e", _HARNESS, "--", json.dumps(CASES), str(JS)],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_menu_never_leaves_the_window():
    for c, got in zip(CASES, _run()):
        assert got["top"] >= 0, (c, got)
        assert got["bottom"] <= got["vh"], (c, got)


def test_menu_css_is_not_capped_at_480px():
    css = (ROOT / "native/assets/ui-cef/css/mods_screen.css").read_text(encoding="utf-8")
    assert "max-height: 480px" not in css
