"""
Mission Initialize harness for open_stbc.

Discovers all stock mission scripts and attempts Initialize(pMission) on each,
reporting a ranked summary of failures.

Usage:
    uv run python tools/mission_harness.py
"""
import ast
import importlib
import importlib.abc
import importlib.machinery
import os
import re
import sys
import types
import warnings
from collections import Counter
from pathlib import Path

from engine.core import case_paths as _case_paths
import tools.timeout_guard as timeout_guard

_MISSION_TIMEOUT = 15  # seconds per mission before declaring a hang


def default_render_inline_for_tests(environ) -> None:
    """Twin of tests/conftest.py's draw-mode default (render-thread spec
    2026-12-03 §6.11): under pytest, draw inline unless the test already
    chose (a `render_threaded` test's "0" is kept). Tools and headless game
    runs also use this harness and stay threaded, so the test is conftest's
    own session marker, DAUNTLESS_UNDER_PYTEST, never `pytest in
    sys.modules`: a process a test spawns inherits the marker without
    importing pytest, and a tool that happens to import pytest is not a
    test session."""
    if environ.get("DAUNTLESS_UNDER_PYTEST") == "1":
        environ.setdefault("DAUNTLESS_RENDER_INLINE", "1")


default_render_inline_for_tests(os.environ)

# Ensure project root is on sys.path whether run as script or imported in tests
_PROJECT_ROOT = Path(__file__).parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

def _stock_scripts():
    """The install's stock scripts root, resolved at USE.

    Stock modules are the retail ``.pyc`` in the player's install, lifted
    (spec docs/superpowers/specs/2026-11-11-no-sdk-runtime-design.md); the
    game never reads the SDK. Deliberately not a module-level constant:
    host_loop imports this module at runtime, so a captured path would be
    stale the moment the first-run picker changed it.
    """
    from engine import stock_scripts as _stock
    return _stock.root()

# Python 1.5 source -> Python 3 source: ONE implementation shared by both
# SDK loaders (this file and its twin) and the lifter's stock oracle.
# Spec: docs/superpowers/specs/2026-11-11-legacy-script-parsing-design.md
from engine.py15.source import fix_source as _fix_source  # noqa: E402
from engine.py15.source import read_source as _read_source  # noqa: E402
from engine.py15.source import fix_syntax as _fix_py2_syntax  # noqa: E402,F401


def discover_missions() -> list[str]:
    """Return sorted list of dotted module names for all stock mission scripts.

    A mission script is a listed stock module (or a test fixture) whose
    top-level ``Initialize`` takes ``pMission`` first, read from its code
    object without lifting. Episode-level scripts use
    ``Initialize(pEpisode)`` and are therefore excluded automatically.
    """
    from engine import stock_scripts as _stock
    missions = []
    for sf in _stock.modules():
        if _stock.is_mission_script(sf):
            missions.append(sf.rel.replace("/", "."))
    return sorted(missions)


# ── SDK compatibility machinery ───────────────────────────────────────────────
# Mirrors tests/conftest.py.  Kept separate so the harness has no pytest dep.

class _MoveGlobalsToTop(ast.NodeTransformer):
    @staticmethod
    def _hoist_globals(stmts):
        extracted = []
        remaining = []
        for stmt in stmts:
            if isinstance(stmt, ast.Global):
                extracted.append(stmt)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                remaining.append(stmt)
            else:
                for attr in ('body', 'orelse', 'finalbody'):
                    child = getattr(stmt, attr, None)
                    if child:
                        g, c = _MoveGlobalsToTop._hoist_globals(child)
                        extracted.extend(g)
                        setattr(stmt, attr, c)
                if isinstance(stmt, ast.Try):
                    for handler in stmt.handlers:
                        g, c = _MoveGlobalsToTop._hoist_globals(handler.body)
                        extracted.extend(g)
                        handler.body = c
                remaining.append(stmt)
        return extracted, remaining

    def visit_FunctionDef(self, node):
        self.generic_visit(node)
        globals_stmts, other_stmts = self._hoist_globals(node.body)
        node.body = globals_stmts + other_stmts
        return node

    visit_AsyncFunctionDef = visit_FunctionDef


class _FixPy2Sort(ast.NodeTransformer):
    """Rewrite x.sort(cmp_func) → x.sort(key=functools.cmp_to_key(cmp_func))."""

    def visit_Call(self, node):
        self.generic_visit(node)
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "sort"
            and len(node.args) == 1
            and not node.keywords
        ):
            cmp_arg = node.args[0]
            cmp_to_key = ast.Call(
                func=ast.Attribute(
                    value=ast.Call(
                        func=ast.Name(id="__import__", ctx=ast.Load()),
                        args=[ast.Constant(value="functools")],
                        keywords=[],
                    ),
                    attr="cmp_to_key",
                    ctx=ast.Load(),
                ),
                args=[cmp_arg],
                keywords=[],
            )
            return ast.Call(
                func=node.func,
                args=[],
                keywords=[ast.keyword(arg="key", value=cmp_to_key)],
            )
        return node


class _FixPy2DictView(ast.NodeTransformer):
    """Wrap every no-arg ``someDict.keys()`` / ``.values()`` / ``.items()``
    call in ``list(...)``.

    Python 1.5 and 2.x returned a **list** from these methods; Python 3 returns
    a view object. SDK code relies on the list semantics in two ways:

    * ``del``-ing entries mid-loop worked (Py3 view raises
      ``RuntimeError: dictionary changed size during iteration``). Observed bite
      site: AI/Preprocessors.py:871 (FireScript.ChooseTargetSubsystem prunes
      stale subsystem ratings).
    * calling list methods on the result — ``lAsteroids = d.keys(); lAsteroids.sort()``
      (E1M2.py:3016-3017), ``d.keys()[0]`` indexing, ``.append``, etc. (Py3 view
      has no ``.sort()`` / ``__getitem__``).

    Wrapping the *call itself* (rather than only for-loop iterables) makes both
    patterns compatible without forking SDK files. This subsumes the older
    for-loop-only transform: a loop iterable ``d.keys()`` becomes
    ``list(d.keys())`` here, preserving the mid-loop-``del`` fidelity.
    """

    _DICT_METHODS = ("keys", "values", "items")

    def visit_Call(self, node):
        self.generic_visit(node)
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr in self._DICT_METHODS
            and not node.args
            and not node.keywords
        ):
            # Return a fresh wrapper node (not re-visited) — same
            # infinite-recursion guarantee _FixPy2Sort relies on.
            return ast.Call(
                func=ast.Name(id="list", ctx=ast.Load()),
                args=[node],
                keywords=[],
            )
        return node


class _FixPy2Compare(ast.NodeTransformer):
    """Restore Python 2's cross-type ordering for `<attribute> <op> <number>`.

    Python 2 could order any two objects (numbers before non-numbers, then by
    type name); Python 3 raises TypeError. AI/Compound/DockWithStarbase.py:94
    relies on that by accident -- `if vDiff.SqrLength < 0.5:` compares a bound
    METHOD to a float (the parens are missing), which Python 2 answered False
    and Python 3 refuses. That line sits inside SetupDockPositions' proximity
    walk, so it only became reachable when ProximityManager.GetNextObject
    stopped being a hardcoded `return None`.

    Deliberately narrow: only a bare attribute against a numeric literal, in
    either order, single-operator. 35 SDK sites match that shape and 34 of them
    compare genuine numbers, where engine.core.py2compat.py2_cmp is a
    pass-through -- the Python 2 rule is applied only when the comparison would
    otherwise have raised. The SDK's other ~6,760 comparisons are left alone
    rather than paying a helper call on hot AI and combat paths, so this does
    NOT make every cross-type comparison in the SDK py2-faithful; it covers the
    one shape known to bite.
    """

    _OPS = {
        ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=",
        ast.Eq: "==", ast.NotEq: "!=",
    }

    @staticmethod
    def _is_number(node):
        return (isinstance(node, ast.Constant)
                and isinstance(node.value, (int, float))
                and not isinstance(node.value, bool))

    def visit_Compare(self, node):
        self.generic_visit(node)
        if len(node.ops) != 1:
            return node
        op = self._OPS.get(type(node.ops[0]))
        if op is None:
            return node
        left, right = node.left, node.comparators[0]
        bare_attr = (isinstance(left, ast.Attribute)
                     or isinstance(right, ast.Attribute))
        if not bare_attr or not (self._is_number(left) or self._is_number(right)):
            return node
        return ast.Call(
            func=ast.Attribute(
                value=ast.Call(
                    func=ast.Name(id="__import__", ctx=ast.Load()),
                    args=[ast.Constant(value="engine.core.py2compat"),
                          ast.Constant(value=None),
                          ast.Constant(value=None),
                          ast.Tuple(elts=[ast.Constant(value="py2_cmp")],
                                    ctx=ast.Load())],
                    keywords=[],
                ),
                attr="py2_cmp",
                ctx=ast.Load(),
            ),
            args=[ast.Constant(value=op), left, right],
            keywords=[],
        )


class _FixDottedImport(ast.NodeTransformer):
    def visit_Module(self, node):
        self.generic_visit(node)
        node.body.insert(0, ast.Import(
            names=[ast.alias(name="importlib", asname="_sdk_importlib")]
        ))
        return node

    def visit_Call(self, node):
        self.generic_visit(node)
        if (
            isinstance(node.func, ast.Name)
            and node.func.id == "__import__"
            and len(node.args) == 1
            and not node.keywords
        ):
            _n = '_sdk_import_name'
            return ast.Call(
                func=ast.Lambda(
                    args=ast.arguments(
                        posonlyargs=[], args=[ast.arg(arg=_n)],
                        vararg=None, kwonlyargs=[], kw_defaults=[],
                        kwarg=None, defaults=[]
                    ),
                    body=ast.IfExp(
                        test=ast.Call(
                            func=ast.Name(id='isinstance', ctx=ast.Load()),
                            args=[ast.Name(id=_n, ctx=ast.Load()), ast.Name(id='str', ctx=ast.Load())],
                            keywords=[]
                        ),
                        body=ast.Call(
                            func=ast.Attribute(
                                value=ast.Name(id="_sdk_importlib", ctx=ast.Load()),
                                attr="import_module", ctx=ast.Load(),
                            ),
                            args=[ast.Name(id=_n, ctx=ast.Load())],
                            keywords=[],
                        ),
                        orelse=ast.Name(id=_n, ctx=ast.Load()),
                    )
                ),
                args=node.args,
                keywords=[],
            )
        return node


class _Stub:
    """Recursive stub for unimplemented engine objects."""
    def __getattr__(self, name): return _Stub()
    def __call__(self, *args, **kwargs): return _Stub()
    def __bool__(self): return True
    def __hash__(self): return id(self)
    def __getitem__(self, key): return _Stub()
    def __setitem__(self, key, value): pass
    def __delitem__(self, key): pass
    def __iter__(self): return iter([])
    def __len__(self): return 0
    def __int__(self): return 0
    def __float__(self): return 0.0
    def __index__(self): return 0
    def __add__(self, o): return o if isinstance(o, str) else 0
    def __radd__(self, o): return o if isinstance(o, str) else 0
    def __sub__(self, o): return 0
    def __rsub__(self, o): return 0
    def __mul__(self, o): return 0
    def __rmul__(self, o): return 0
    def __truediv__(self, o): return 0.0
    def __rtruediv__(self, o): return 0.0
    def __floordiv__(self, o): return 0
    def __rfloordiv__(self, o): return 0
    def __mod__(self, o): return "" if isinstance(o, (str, tuple)) else 0
    def __rmod__(self, o): return "" if isinstance(o, (str, tuple)) else 0
    def __neg__(self): return 0
    def __pos__(self): return 0
    def __abs__(self): return 0
    def __or__(self, o): return 0
    def __ror__(self, o): return 0
    def __and__(self, o): return 0
    def __rand__(self, o): return 0
    def __xor__(self, o): return 0
    def __rxor__(self, o): return 0
    def __lshift__(self, o): return 0
    def __rshift__(self, o): return 0
    def __invert__(self): return 0
    def __lt__(self, o): return False
    def __le__(self, o): return False
    def __gt__(self, o): return False
    def __ge__(self, o): return False
    def __eq__(self, o): return isinstance(o, type(self))
    def __ne__(self, o): return not isinstance(o, type(self))


class _StubModule(types.ModuleType):
    def __getattr__(self, name):
        return _Stub()


class _FixImplicitRelativeImport(ast.NodeTransformer):
    """Python 1.5 implicit relative imports: a bare ``import X`` from inside an
    SDK package resolved to a sibling module ``X.py`` in the same package (BC
    added each package dir to sys.path). Python 3 instead resolves it to the
    top-level package — and when a package and a same-named sibling module
    collide (QuickBattle/ vs QuickBattle/QuickBattle.py), ``import QuickBattle``
    binds the *package*, so ``QuickBattle.GetCurrentAILevel()`` (QuickBattleAI)
    raises AttributeError.

    Rewrite ``import X`` -> ``from <pkg> import X`` when X is a sibling module
    of the file being loaded. This binds the local name to the sibling module
    exactly as BC did, without touching sys.modules[<pkg>] (so dotted imports
    like ``import QuickBattle.QuickBattleEpisode`` still see the package).

    A name is a sibling when a MOD directory (`mod_dirs`) holds `X.py` or
    `X.pyc`, or the stock manifest lists the module `<pkg>/X` -- never by a
    disk probe of the install, whose unlisted files are invisible.
    `sibling_dirs` only stamps the compiled-code cache.

    Takes the package and the sibling-lookup directories EXPLICITLY; see
    _implicit_relative_fixer() for why it must not re-derive them from the
    on-disk path."""

    def __init__(self, pkg, sibling_dirs, self_name, mod_dirs=()):
        self._pkg = pkg
        self._sibling_dirs = sibling_dirs
        self._self_name = self_name
        self._mod_dirs = list(mod_dirs)

    def _is_sibling(self, name):
        from engine import stock_scripts as _stock
        if any((d / (name + ext)).exists()
               for d in self._mod_dirs for ext in (".py", ".pyc")):
            return True
        sf = _stock.find(self._pkg.replace(".", "/") + "/" + name)
        return sf is not None and not sf.is_package

    def visit_Import(self, node):
        if not self._pkg or len(node.names) != 1:
            return node
        alias = node.names[0]
        name = alias.name
        if "." in name or alias.asname is not None or name == self._self_name:
            return node
        if not self._is_sibling(name):
            return node
        return ast.ImportFrom(
            module=self._pkg, names=[ast.alias(name=name, asname=None)], level=0,
        )


def _implicit_relative_fixer(file_path, logical_rel):
    """Build _FixImplicitRelativeImport for a file about to be executed.

    `logical_rel` is the path this module occupies RELATIVE TO THE SDK
    SCRIPTS ROOT, which for a mod-provided file is not where it lives on
    disk. This used to be derived from the on-disk path alone, which made
    the whole transform a silent no-op for every mod-loaded script: a mod
    file is never under the SDK scripts root, so relative_to() raised, the
    package came out None, and visit_Import returned every node unchanged.
    That is precisely the case the transform exists for — its own docstring
    cites QuickBattle, which Foundation-style mods replace wholesale, and a
    mod shipping Scripts/QuickBattle/QuickBattleAI.py hits the exact
    AttributeError described above. Every other member of the compatibility
    set applies to mod files; this was the one that did not.

    Siblings are looked up in the mod directory AND the stock manifest's
    package: a mod that replaces one module of a package still relies on the
    stock siblings being there. A stock file (a listed `.pyc`, or a test
    fixture) takes its logical path from the manifest, in the manifest's
    spelling, and its siblings from the manifest alone. Mirrors
    tests/conftest._implicit_relative_fixer.
    """
    from engine import stock_scripts as _stock
    p = Path(file_path)
    is_stock = _stock.owns(p)
    if logical_rel is None:
        logical_rel = _stock.logical_rel(p)
        if logical_rel is None:
            # Unknown provenance: no package, so no rewrite (as before).
            return _FixImplicitRelativeImport(None, [], p.stem)
    logical = Path(logical_rel)
    parts = logical.parts
    pkg = ".".join(parts[:-1]) if len(parts) > 1 else None
    sibling_dirs = [p.parent]
    if pkg:
        stock_pkg = _stock.find("/".join(parts[:-1]))
        if (stock_pkg is not None and stock_pkg.is_package
                and stock_pkg.path.parent != p.parent):
            sibling_dirs.append(stock_pkg.path.parent)
    return _FixImplicitRelativeImport(
        pkg, sibling_dirs, logical.stem, [] if is_stock else [p.parent])


class _AliasLoader(importlib.abc.Loader):
    def __init__(self, existing_module):
        self._module = existing_module
    def create_module(self, spec):
        return self._module
    def exec_module(self, module):
        pass


class _EmptyPackageLoader(importlib.abc.Loader):
    """A package with nothing in it: stock_scripts.SYNTHETIC_PACKAGES."""
    def create_module(self, spec):
        return None
    def exec_module(self, module):
        pass


def _module_tree(path, fullname):
    """The AST an SDK-loader file compiles from. A stock file (under the
    install's scripts root, or a test fixture) comes from
    engine.stock_scripts: the retail `.pyc` hash-checked and lifted. A mod's
    Python 1.5 `.pyc` with no `.py` is lifted by engine.py15 into the tree
    its source would have parsed to; a mod's `.py` is parsed from source.
    Mirrors tests/conftest._module_tree."""
    from engine import stock_scripts as _stock
    if _stock.owns(path):
        return _stock.load_tree(path, fullname)
    if str(path).lower().endswith(".pyc"):
        from engine import py15
        return py15.load_tree(path, fullname)
    source = _fix_source(_read_source(path))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return ast.parse(source, filename=path)


class _SDKLoader(importlib.abc.Loader):
    def __init__(self, path: str, also_register_as: str = None,
                 logical_rel: str = None):
        self.path = path
        self.also_register_as = also_register_as
        # Where this file sits relative to the scripts root LOGICALLY. Only
        # a mod-provided file needs it stated; for a stock file the manifest
        # already answers the question.
        self.logical_rel = logical_rel

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        fixer = _implicit_relative_fixer(self.path, self.logical_rel)

        def build():
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                tree = _module_tree(self.path, module.__name__)
                tree = _MoveGlobalsToTop().visit(tree)
                tree = fixer.visit(tree)
                tree = _FixDottedImport().visit(tree)
                tree = _FixPy2Sort().visit(tree)
                tree = _FixPy2DictView().visit(tree)
                tree = _FixPy2Compare().visit(tree)
                # 1.5 string exceptions (FollowThroughWarp, #43). Keep in
                # sync with the twin in tests/conftest.py.
                from engine.py15.string_exceptions import fix_string_exceptions
                tree = fix_string_exceptions(tree)
                ast.fix_missing_locations(tree)
                return compile(tree, self.path, "exec")
        # Parse + transform + compile once per file content (a reload() --
        # one per ship spawn -- used to pay it every time). Keep in sync with
        # the twin in tests/conftest.py.
        from engine import sdk_code_cache
        code = sdk_code_cache.compiled(
            __name__, self.path, module.__name__, (fixer._pkg, fixer._self_name),
            fixer._sibling_dirs, build)
        module.__dict__.setdefault('apply', lambda f, a=(), kw={}: f(*a, **kw))
        # SDK loadspacehelper.py:91 calls `reload(mod)` after ClearLocalTemplates()
        # to re-register hardpoint templates by re-running the module top-level.
        # A no-op stub silently leaves templates cleared.
        module.__dict__.setdefault('reload', importlib.reload)
        module.__dict__.setdefault('BORG', 0x00000200)  # QuickBattle.py omits this; BORG_CUBE = 0x200
        exec(code, module.__dict__)
        if self.also_register_as and self.also_register_as not in sys.modules:
            sys.modules[self.also_register_as] = module
            parent, _, attr = self.also_register_as.rpartition('.')
            if parent and parent in sys.modules:
                try:
                    setattr(sys.modules[parent], attr, module)
                except (AttributeError, TypeError):
                    pass
        # Second pass: engine-owned overrides -- ship data, the system map
        # on region modules, and the home-station CreateShip wrap on
        # loadspacehelper -- applied after the SDK module registers its own
        # data. Fires on reload too, so loadspacehelper's ClearLocalTemplates()
        # -> reload() window is covered. Keep in sync with the twin in
        # tests/conftest.py.
        _qual = self.also_register_as or module.__name__
        if (_qual.startswith(("ships.", "Systems."))
                or _qual == "loadspacehelper"
                or _qual == "Multiplayer.SpeciesToTorp"):
            try:
                from engine.appc import sdk_overrides
                sdk_overrides.on_sdk_module_exec(module, _qual)
            except Exception as _exc:
                print(f"[sdk-loader] ship-data override skipped for {_qual}: "
                      f"{type(_exc).__name__}: {_exc}", flush=True)


def _mods_may_override(fullname):
    """False for a standard-library or built-in module name.

    _SDKFinder sits at sys.meta_path[0], ahead of BuiltinImporter and
    PathFinder, so without this gate a mod shipping Scripts/copy_reg.py,
    Scripts/types.py, Scripts/pickle.py or Scripts/string.py wins for every
    stdlib import not already in sys.modules. Mods execute arbitrary Python
    either way — their ship scripts run — so this is not a security boundary
    and does not pretend to be one; what it buys is a legible failure
    instead of accidental breakage surfacing as an unrelated crash deep in
    engine code.

    The gate applies to MOD overrides only. The stock SDK ships its own
    string.py and copy_reg.py, setup_sdk() already carries a defensive
    `import string` because of it, and how those resolve is deliberately
    unchanged. Mirrors tests/conftest._mods_may_override."""
    root = fullname.partition(".")[0]
    return (root not in sys.stdlib_module_names
            and root not in sys.builtin_module_names)


def _mod_override_spec(fullname, logical, qualified=None):
    """A ModuleSpec for a mod-provided module at SDK-relative `logical` (no
    extension), or None if no mod provides it.

    `qualified` is the dotted name the stock SDK layout gives this file when
    that differs from `fullname` — the bare-name fallback imports `Fsteamr`
    for what the SDK calls `ships.Fsteamr`, and both must end up bound to ONE
    module object. Mirrors tests/conftest._mod_override_spec."""
    from engine import mods as _mods
    if not _mods_may_override(fullname):
        return None
    qualified = qualified or fullname
    # A mod's .py always beats a .pyc for the same module (Python 1.5's own
    # rule when the two disagree), so the bytecode arms come last. Only mod
    # files ever reach engine.py15 -- see _module_tree.
    for suffix, is_pkg in ((".py", False), ("/__init__.py", True),
                           (".pyc", False), ("/__init__.pyc", True)):
        hit = _mods.sdk_override(logical + suffix)
        if hit is None:
            continue
        if qualified != fullname and qualified in sys.modules:
            loader = _AliasLoader(sys.modules[qualified])
        else:
            loader = _SDKLoader(
                str(hit),
                also_register_as=(qualified if qualified != fullname else None),
                logical_rel=logical + suffix)
        spec = importlib.machinery.ModuleSpec(fullname, loader, origin=str(hit))
        if is_pkg:
            spec.submodule_search_locations = [str(Path(hit).parent)]
        return spec
    return None


def _stock_dotted_name(logical, leaf_name):
    """Dotted name for a folded index key, using the stock manifest's own
    spelling for every parent directory it lists.

    Index keys are case-folded; module names are not. Registering
    "ships.newship" for a file every other import spells "ships.NewShip"
    would give two live module objects for one file — the duplicate-state
    bug the bare-name branch exists to prevent. Mirrors
    tests/conftest._stock_dotted_name."""
    from engine import stock_scripts as _stock
    parts = logical.split("/")
    out = []
    for i, part in enumerate(parts[:-1]):
        listed = _stock.children("/".join(parts[:i + 1]))
        out.append(listed[0].rel.split("/")[i] if listed else part)
    out.append(leaf_name)
    return ".".join(out)


class _SDKFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        from engine import stock_scripts as _stock
        stock_scripts = _stock.root()
        rel = fullname.replace(".", "/")
        if (_PROJECT_ROOT / (rel + ".py")).exists():
            return None
        if (_PROJECT_ROOT / rel).is_dir() and (_PROJECT_ROOT / rel / "__init__.py").exists():
            return None
        # Dotted names Dauntless claims outright (spec 2026-10-16 §8.1):
        # after the project-root shims, BEFORE the mod overlay, so a mod's
        # own copy of a claimed package never loads.
        from engine.compat import claimed as _claimed
        # claimed.py's own imports re-enter this finder while it is still
        # half-initialised; it has no claimed_spec yet, so decline.
        _claimed_spec = getattr(_claimed, "claimed_spec", None)
        _cspec = _claimed_spec(fullname) if _claimed_spec is not None else None
        if _cspec is not None:
            return _cspec
        # An installed mod's script wins over the stock module. Checked
        # after the project-root shims (those are OUR replacements and must
        # not be overridable) and before stock. Never over the standard
        # library -- see _mods_may_override().
        from engine import mods as _mods
        _spec = _mod_override_spec(fullname, rel)
        if _spec is not None:
            return _spec
        # A package the SDK shipped as an empty __init__.py and retail lacks
        # (Custom): with no mod providing it, an empty package, so mods'
        # Custom/* and the claimed Custom.* names import with no SDK.
        if rel.casefold() in {n.casefold() for n in _stock.SYNTHETIC_PACKAGES}:
            spec = importlib.machinery.ModuleSpec(fullname, _EmptyPackageLoader())
            spec.submodule_search_locations = []
            return spec
        # Stock module or package: listed in the manifest, lifted from the
        # install's .pyc (a test fixture in the test suite only).
        _sf = _stock.find(rel)
        if _sf is not None:
            loader = _SDKLoader(str(_sf.path))
            spec = importlib.machinery.ModuleSpec(fullname, loader, origin=str(_sf.path))
            if _sf.is_package:
                spec.submodule_search_locations = [str(_sf.path.parent)]
            return spec
        # Submodule via explicit path: parent package has __path__ pointing into
        # a stock directory (e.g. Characters -> Bridge/Characters).
        if path:
            child = fullname.rpartition(".")[2]
            _in_stock = False
            for _search_dir in path:
                _p = Path(_search_dir)
                if str(stock_scripts) not in str(_p):
                    continue
                try:
                    _dir_rel = _p.relative_to(stock_scripts).as_posix()
                except ValueError:
                    continue
                _in_stock = True
                _logical = child if _dir_rel == "." else f"{_dir_rel}/{child}"
                _sf = _stock.find(_logical)
                _qual = (_sf.rel if _sf is not None else _logical).replace("/", ".")
                # The index again, for the logical path this search directory
                # implies. An import arriving through a parent package's
                # __path__ (Characters -> Bridge/Characters) never matches the
                # plain dotted lookup above, so without this a mod override
                # loses to the stock file for that whole shape.
                _spec = _mod_override_spec(fullname, _logical, _qual)
                if _spec is not None:
                    return _spec
                if _sf is None:
                    continue
                if _qual != fullname and _qual in sys.modules:
                    loader = _AliasLoader(sys.modules[_qual])
                else:
                    loader = _SDKLoader(str(_sf.path), also_register_as=(_qual if _qual != fullname else None))
                spec = importlib.machinery.ModuleSpec(fullname, loader, origin=str(_sf.path))
                if _sf.is_package:
                    spec.submodule_search_locations = [str(_sf.path.parent)]
                return spec
            # Nothing listed and nothing modded under a stock folder: stop
            # here. Returning None would let Python's own PathFinder search
            # that __path__ and load a stray .py as plain Python 3 (decision
            # 6: only manifest-listed stock modules load from the install).
            # name= lets `from Pkg import attr` treat it as "no submodule".
            if _in_stock:
                raise ModuleNotFoundError(
                    f"No module named {fullname!r}", name=fullname)
        # Python 1.5 implicit relative import fallback: BC engine added each
        # package directory to sys.path, so bare `import X` inside Bridge/ found
        # Bridge/X. Search the manifest (never the disk) for the leaf name.
        if "." not in fullname:
            matches = _stock.find_by_leaf(fullname)
            caller_dir = None
            frame = sys._getframe(1)
            while frame is not None:
                co_file = frame.f_code.co_filename
                if str(stock_scripts) in co_file:
                    caller_dir = Path(co_file).parent
                    break
                frame = frame.f_back
            if caller_dir:
                matches.sort(key=lambda sf: (sf.path.parent != caller_dir, sf.rel))
            for candidate in matches:
                qualified = candidate.rel.replace("/", ".")
                # A mod overriding this stock file must win HERE too. This
                # branch used not to consult the index at all: it loaded the
                # stock file and registered it as sys.modules[qualified], so a
                # bare `import Fsteamr` arriving before the first
                # `import ships.Fsteamr` permanently defeated the override and
                # which one won depended on import order.
                _spec = _mod_override_spec(fullname, candidate.rel, qualified)
                if _spec is not None:
                    return _spec
                if qualified in sys.modules:
                    # Reuse the already-initialized module so module-level state
                    # (e.g. MissionShared.g_pDatabase) is shared, not reset.
                    loader = _AliasLoader(sys.modules[qualified])
                else:
                    # Load fresh and also register under the qualified dotted name
                    # so that package.Submodule attribute lookups work.
                    loader = _SDKLoader(str(candidate.path), also_register_as=qualified)
                return importlib.machinery.ModuleSpec(fullname, loader, origin=str(candidate.path))
            # No stock module of that name anywhere, but a mod may still add
            # one in a subdirectory -- this branch is the only route to it.
            # Cannot change stock behaviour: it runs only when the manifest
            # had no match. Any mod's .py beats any mod's .pyc (spec 4.3),
            # across directories.
            for _suffix in (".py", ".pyc"):
                for _key, _mf in sorted(_mods.current().files.items()):
                    if _mf.target != "sdk" or "/" not in _key:  # paths-guard: kind label
                        continue
                    if _key.rpartition("/")[2] != fullname.lower() + _suffix:
                        continue
                    _logical = _key[:-len(_suffix)]
                    _spec = _mod_override_spec(
                        fullname, _logical, _stock_dotted_name(_logical, fullname))
                    if _spec is not None:
                        return _spec
        return None


_BASELINE_MODULES: set[str] = set()


def purge_run_modules():
    """Drop every module imported during a harness run, parent attributes included.

    setup_sdk() keeps the SDK package objects ("Bridge", "Actions", ...) in the
    baseline, so they survive teardown -- but _SDKLoader also sets each freshly
    imported submodule as an attribute of its parent package. Deleting only the
    sys.modules entry left the parent still holding the module object, so the
    next run's `import X` inside that package resolved through the stale
    attribute to a module sys.modules no longer knew about. The SDK's
    reload(X) then raised "module Bridge.X not in sys.modules" and the mission
    failed to initialize -- second and subsequent runs only.
    """
    for key in [k for k in sys.modules if k not in _BASELINE_MODULES]:
        del sys.modules[key]
        parent, _, attr = key.rpartition(".")
        if parent and parent in sys.modules:
            try:
                delattr(sys.modules[parent], attr)
            except AttributeError:
                pass  # never set, or already cleared


def setup_sdk() -> None:
    """Install SDK finder and stub modules. Call once before run_mission().

    Refuses a broken install first (StockInstallError naming the file): the
    game never runs with a stock module silently missing (spec decision 7).
    """
    global _BASELINE_MODULES
    from engine import paths
    from engine import stock_scripts as _stock
    _stock.require_install(paths.game_root())

    # Pre-import stdlib modules that BC's scripts shadow. The SDK finder we're
    # about to install sits at sys.meta_path[0] and the stock scripts include
    # a Python-1.5-era `string` module (uses backtick-repr syntax) that masks
    # stdlib's `string`. Without this, anything that triggers
    # `import logging` -> `from string import Template` after setup_sdk()
    # tries to load the stock `string` and crashes.
    # Under pytest the issue is hidden because pytest itself imports logging
    # (-> string) at startup, so the modules are already cached. The host
    # binary doesn't have that luxury — call this before the finder.
    import string  # noqa: F401

    stock_scripts = _stock_scripts()

    def _stock_dir(rel):
        found = _case_paths.resolve(stock_scripts, rel)
        return str(found if found is not None else stock_scripts / rel)

    if not any(isinstance(f, _SDKFinder) for f in sys.meta_path):
        sys.meta_path.insert(0, _SDKFinder())

    # LoadBridge is a real Phase 1 shim at the project root.
    sys.modules.pop("LoadBridge", None)

    if "Bridge" not in sys.modules:
        _bridge = types.ModuleType("Bridge")
        _bridge.__path__ = [_stock_dir("Bridge")]  # type: ignore[attr-defined]
        sys.modules["Bridge"] = _bridge

    if "Actions" not in sys.modules:
        _actions = types.ModuleType("Actions")
        _actions.__path__ = [_stock_dir("Actions")]  # type: ignore[attr-defined]
        sys.modules["Actions"] = _actions

    _plain_stubs = [
        "imp",  # removed in Python 3.12; loadspacehelper imports but never uses it
        # NOTE: the five Bridge.*CharacterHandlers are REAL modules now — they
        # carry the per-officer menu acknowledgements (AttachMenuTo*, run by
        # engine/bridge_officers.configure_bridge_officers) and the
        # DetachMenuFrom* calls MissionLib.DetachCrewMenus makes inside
        # CreatePlayerShip. Stubbing them silently no-ops AttachMenuToHelm —
        # the live-silence bug of 2026-07-05: integration tests popped the
        # stubs (real modules, speech worked) while the live harness kept them
        # (no registration, no speech). Keep this list and tests/conftest.py's
        # twin in sync.
        "BridgeHandlers",
        # NOTE: BridgeHandlers was briefly unstubbed 2026-07-12 (commit
        # cc218371) on the theory that its own DropMenusTurnBack() should
        # perform the cutscene-start crew-menu drop. That was WRONG:
        # DropMenusTurnBack() -> DropOutOfManualFireMode() ->
        # Bridge.TacticalMenuHandlers.ResetPickFireButton() dereferences
        # TacticalControlWindow.GetTacticalMenu() with NO None-guard and
        # RAISES (AttributeError: 'NoneType' object has no attribute
        # 'GetButtonW') — the exception unwound out of
        # MissionLib.StartCutscene and was silently swallowed by
        # CharacterClass.SendActivationEvent, so E1M1's ExplainWarp
        # cutscene never reached Kiska's scripted AT_MENU_UP at all (live
        # regression). RE-STUBBED here 2026-07-12: DropMenusTurnBack() is
        # now a harmless no-op again. The actual crew-menu drop happens
        # directly in our engine, inside
        # engine/appc/top_window.py:_TopWindow.StartCutscene — the SAME
        # moment MissionLib.StartCutscene calls the (now inert)
        # BridgeHandlers.DropMenusTurnBack() and then pTop.StartCutscene(...),
        # so it still runs BEFORE any later same-tick scripted AT_MENU_UP.
        # Uses the real App.STTopLevelMenu_GetOpenMenu() /
        # STTopLevelMenu.GetOwner()/SetOwner() primitives
        # (engine/appc/characters.py) — those stay. Keep this list and
        # tests/conftest.py's twin in sync.
        # NOTE: Actions.MissionScriptActions must NOT be stubbed. It is a tiny
        # real module (imports only App + MissionLib; one function, ChangeToBridge)
        # that cutscene/briefing TGSequences call. As a _StubModule its
        # ChangeToBridge returns a truthy _Stub, which makes TGScriptAction defer
        # forever — stalling every briefing (E1M2 FirstHaven, etc.) after its
        # ChangeToBridge step, before any dialogue/viewscreen/goal fires. The
        # real module completes cleanly.
    ]
    for _stub_name in _plain_stubs:
        if _stub_name not in sys.modules:
            _stub = _StubModule(_stub_name)
            sys.modules[_stub_name] = _stub
            _parent, _, _child = _stub_name.rpartition(".")
            if _parent and _parent in sys.modules:
                try:
                    setattr(sys.modules[_parent], _child, _stub)
                except (AttributeError, TypeError):
                    pass

    # Multiplayer: pre-create the package so child stubs land as attributes.
    if "Multiplayer" not in sys.modules:
        _mp_pkg = types.ModuleType("Multiplayer")
        _mp_pkg.__path__ = [_stock_dir("Multiplayer")]
        sys.modules["Multiplayer"] = _mp_pkg

    _multiplayer_ui_stubs = [
        "Multiplayer.MultiplayerMenus",
        "Multiplayer.MissionMenusShared",
    ]
    for _mp_name in _multiplayer_ui_stubs:
        _stub = _StubModule(_mp_name)
        sys.modules[_mp_name] = _stub
        _parent, _, _child = _mp_name.rpartition(".")
        if _parent in sys.modules:
            try:
                setattr(sys.modules[_parent], _child, _stub)
            except (AttributeError, TypeError):
                pass

    # Characters: alias package for Bridge.Characters (Python 1.5 implicit relative imports).
    if "Characters" not in sys.modules:
        _chars = types.ModuleType("Characters")
        _chars.__path__ = [_stock_dir("Bridge/Characters")]  # type: ignore[attr-defined]
        sys.modules["Characters"] = _chars

    # Episode-level scripts: pre-load so mission scripts reading carry-over
    # state get FALSE (0) defaults rather than None.
    if "Maelstrom.Episode6.Episode6" not in sys.modules:
        try:
            _ep6 = importlib.import_module("Maelstrom.Episode6.Episode6")
            _ep6.g_bDevoreDestroyed = 0
            _ep6.g_bSFDestroyed = 0
            _ep6.g_bVentureDestroyed = 0
        except Exception:
            pass
    if "Maelstrom.Episode7.Episode7" not in sys.modules:
        try:
            importlib.import_module("Maelstrom.Episode7.Episode7")
        except Exception:
            pass

    # The native combat mirror goes live here, before any caller loads a
    # mission (Stage 7a, our design): the host boot (host_loop._setup_sdk,
    # ahead of Foundation plugins, the prewarm and the boot mission), both
    # harnesses and the bake tools then build every object with its row
    # pushed. Needs App imported whole first (platform: the self-check
    # imports engine.appc.nebula, which imports App); needs no game, set or
    # ship. Idempotent: GameLoop.__init__ calls it again.
    # Before the baseline ON PURPOSE: the ~13 engine modules configure and
    # its self-check import (engine.appc.combat, tractor, sensor_detection,
    # sensor_dials, sensor_occlusion, articulation, part_pose, pose_sink,
    # contact_index, nebula_density, engine.dev_nebula_dials, host_io,
    # input_map) join the harness baseline, so purge_run_modules() keeps
    # them and their module-level state CARRIES between harness missions.
    # That is correct: native_combat (already in the baseline) stays
    # configured across missions and the harness never resets it, as the
    # game's mission swap never does; purging them would leave the live
    # native_combat re-importing second copies of modules it already holds.
    # A harness-only cross-mission leak in one of them starts here.
    import App  # noqa: F401
    from engine.appc import native_combat
    native_combat.configure()

    _BASELINE_MODULES = set(sys.modules.keys())

    # NO LaunchObject emission hook here: setup_sdk() is shared with the live
    # host (engine/host_loop._setup_sdk), where Launch Probe / shuttles /
    # decoys must spawn for real. Harness entry points that want the
    # recorder call install_emission_recorder() themselves.


def install_emission_recorder() -> None:
    """Harness-only: route Actions.ShipScriptActions.LaunchObject to the
    engine wrapper, which records via App._emission_recorder instead of
    spawning real ships. Call after setup_sdk(). Idempotent.

    The hooked module joins the run baseline so purge_run_modules() does
    not drop it (and the hook with it) between missions."""
    from engine.appc.emission import install_launch_object_hook
    install_launch_object_hook()
    _BASELINE_MODULES.update(
        name for name in ("Actions", "Actions.ShipScriptActions")
        if name in sys.modules)


def run_mission(module_name: str) -> tuple[str, Exception | None]:
    """Import module_name and call Initialize(pMission).

    Returns ("pass", None) on success or ("fail", exc) on any exception.
    Cleans up all sys.modules entries added during the run so each mission
    starts from the same baseline state.
    """
    from engine.core.game import Game, Episode, Mission, _set_current_game
    from engine.host_loop import release_previous_game

    # The previous run's Game, Episode and Mission go, as the dev loader's.
    release_previous_game()
    mission = Mission()
    episode = Episode()
    episode.SetCurrentMission(mission)
    game = Game()
    game.SetCurrentEpisode(episode)
    _set_current_game(game)

    # Reset per-mission global state so each run starts clean.
    import App
    from engine.appc.placement import _waypoint_registry
    App.g_kTimerManager._time = 0.0
    App.g_kTimerManager._timers.clear()
    App.g_kRealtimeTimerManager._time = 0.0
    App.g_kRealtimeTimerManager._timers.clear()
    # The func broadcast table only: the harness has never cleared the
    # method broadcast handlers here (behaviour kept as it was).
    App.g_kEventManager.RemoveAllBroadcastHandlers(methods=False)
    # As the game's swap: every set and its objects (releases their ids).
    App.g_kSetManager.DeleteAllSets()
    _waypoint_registry.clear()
    # App._next_event_type_id is never reset, as the game's swap never
    # resets it: an imported SDK module keeps the numbers it took.

    with timeout_guard.raise_after(
            _MISSION_TIMEOUT, f"timed out after {_MISSION_TIMEOUT}s"):
        try:
            mod = importlib.import_module(module_name)
            mod.Initialize(mission)
            return ("pass", None)
        except Exception as exc:
            return ("fail", exc)
        finally:
            _set_current_game(None)
            purge_run_modules()


def _error_key(exc: Exception) -> str:
    """Normalize an exception into a grouping key for the summary counter."""
    msg = (str(exc).splitlines() or [""])[0]
    if isinstance(exc, SyntaxError):
        msg = re.sub(r"name '[^']+' ", "name <X> ", msg)
        msg = re.sub(r" \([^)]+\.py, line \d+\)", "", msg)
    return f"{type(exc).__name__}: {msg[:80]}"


def main() -> None:
    setup_sdk()
    install_emission_recorder()
    missions = discover_missions()

    print("open_stbc mission harness")
    print("=" * 50)
    print(f"Found {len(missions)} missions\n")
    print("Running Initialize()...\n")

    results: dict[str, tuple[str, Exception | None]] = {}
    for name in missions:
        status, exc = run_mission(name)
        results[name] = (status, exc)
        marker = "PASS" if status == "pass" else "FAIL"
        if exc:
            err_line = (str(exc).splitlines() or [""])[0][:90]
            print(f"  {marker}  {name}")
            print(f"         {type(exc).__name__}: {err_line}")
        else:
            print(f"  {marker}  {name}")

    passed = sum(1 for s, _ in results.values() if s == "pass")
    failed = len(results) - passed
    print(f"\n{'=' * 50}")
    print(f"Results: {passed} passed, {failed} failed of {len(results)} total")

    if failed:
        errors: Counter[str] = Counter()
        for status, exc in results.values():
            if exc is not None:
                errors[_error_key(exc)] += 1
        print(f"\nTop errors ({len(errors)} distinct):")
        for msg, count in errors.most_common(15):
            print(f"  [{count:2d}]  {msg}")


if __name__ == "__main__":
    main()
