import ast
import gc
import importlib.abc
import importlib.machinery
import os
import sys
import types
import warnings
from pathlib import Path

import pytest

# Default audio to the null backend during tests so no device is opened.
os.environ.setdefault("OPEN_STBC_AUDIO", "0")

# Draw inline under pytest (render-thread spec 2026-12-03 §6.11): every real
# process runs the render thread, but a test that reads back after frame()
# needs the draw finished when frame() returns, which only inline gives.
# Forced, not setdefault: a leftover shell value must not flip the whole
# suite. Child processes inherit it. A test marked `render_threaded` gets
# "0" instead (pytest_runtest_setup below, before its fixtures, so a
# module-scoped fixture's init sees it too). DAUNTLESS_UNDER_PYTEST names
# the session for this file's twin, tools/mission_harness.py, which is also
# used by tools and headless game runs that must stay threaded.
RENDER_INLINE_ENV = "DAUNTLESS_RENDER_INLINE"
UNDER_PYTEST_ENV = "DAUNTLESS_UNDER_PYTEST"
os.environ[UNDER_PYTEST_ENV] = "1"
os.environ[RENDER_INLINE_ENV] = "1"

PROJECT_ROOT = Path(__file__).parent.parent

# Resolved once per pytest session. conftest is exempt from the
# resolve-at-use rule in engine/paths.py: the test suite never runs under the
# first-run picker, so nothing can change the root mid-session.
#
# This FAILS FAST rather than skipping. Skipping would turn a missing install
# into ~800 silent skips, and scripts/check_tests.sh diffs FAILURES against
# tests/known_failures.txt -- a mass-skip would pass the gate green while
# testing nothing.
from engine import paths as _paths
from engine.core import case_paths as _case_paths

_RESOLUTION = _paths.resolve()
_paths.configure(_RESOLUTION)
if not _RESOLUTION.ok:
    raise RuntimeError(
        _paths.describe_failure(_RESOLUTION)
        + "\nThe test suite needs the game root. Set it with:\n"
        '  uv run python -c "from engine.settings_store import SettingsStore; '
        "s=SettingsStore(); s.load(); s.set('paths','game','/path/to/game')\"\n"
    )

# The BC SDK is a development requirement (spec
# docs/superpowers/specs/2026-11-11-no-sdk-runtime-design.md, decisions 4-5,
# 8): the game never reads it, but the suite serves the SDK's sample tutorial
# (Custom/Tutorial) from it as a test fixture. Resolved through the dev chain
# BEFORE the data dir is redirected below (the temp data dir hides the
# developer's settings.json), then pinned in the environment. Fails fast,
# like the content roots above, rather than skipping.
from tools import dev_sdk as _dev_sdk

try:
    _DEV_SDK_ROOT = _dev_sdk.sdk_root()
except _dev_sdk.DevSdkMissing as _exc:
    raise RuntimeError(
        f"{_exc}\nThe test suite needs the BC SDK (a development "
        f"requirement). It is found, in order, through {_dev_sdk.ENV_VAR}, "
        "settings.json [paths].sdk, or the project's in-tree SDK folder."
    ) from _exc
os.environ.setdefault(_dev_sdk.ENV_VAR, str(_DEV_SDK_ROOT))

# Hermetic user data: every write site resolves under a throwaway data dir
# (removed at interpreter exit), and the game root is pinned in the
# environment so a later paths.resolve() finds it without the developer's
# real settings.json (the dev SDK is pinned above). setdefault, so a
# developer's own env still wins.
import atexit
import shutil
import tempfile

from engine import mods as _mods

if _paths.DATA_DIR_ENV not in os.environ:
    _TEST_DATA_DIR = tempfile.mkdtemp(prefix="dauntless-test-data-")
    os.environ[_paths.DATA_DIR_ENV] = _TEST_DATA_DIR
    atexit.register(shutil.rmtree, _TEST_DATA_DIR, ignore_errors=True)
os.environ.setdefault(_paths.ENV_VARS["game"], str(_RESOLUTION.game))  # paths-guard: ENV_VARS kind label
os.environ.setdefault(_mods.ENV_VAR, str(PROJECT_ROOT / "mods"))

# Stock modules are the install's retail .pyc, lifted
# (engine/stock_scripts.py), as in the game. Their root is asked of
# _stock.root() at use, never captured here: a test may inject another.
from engine import stock_scripts as _stock  # noqa: E402

_STOCK_FIXTURE_TGL = _dev_sdk.sdk_data() / "TGL"


def _register_stock_fixtures():
    """TEST-ONLY (decision 8): serve the SDK's Custom/Tutorial sample, and
    its TGL, as stock-script fixtures. Re-run by the per-test reset when a
    test has cleared or changed the fixture trees."""
    _stock.clear_fixture_trees()
    _stock.add_fixture_tree(_dev_sdk.sdk_scripts(), "Custom/Tutorial",
                            tgl_root=_STOCK_FIXTURE_TGL)


_register_stock_fixtures()

# Make the C++-built _dauntless_host extension importable. CMake outputs it
# under build/python/ relative to the project root.
_BUILD_PYTHON = PROJECT_ROOT / "build" / "python"
if _BUILD_PYTHON.is_dir() and str(_BUILD_PYTHON) not in sys.path:
    sys.path.insert(0, str(_BUILD_PYTHON))

# Windows: the extension's dependent DLLs (libcef.dll and the rest of CEF's
# Release/) are copied next to dauntless.exe in build/, NOT beside the .pyd in
# build/python/. Since Python 3.8 the loader no longer searches PATH for an
# extension's dependencies, so without this a CEF-enabled build fails every
# import with "DLL load failed while importing _dauntless_host" -- which
# surfaces as hundreds of COLLECTION errors, not as skips.
#
# engine/__init__.py does the same thing, and is what covers subprocesses that
# never load this file. This copy is for tests that import _dauntless_host
# directly without importing engine.
#
# The handle must be kept alive: add_dll_directory removes the directory again
# when the returned object is closed or garbage collected.
_DLL_DIR_HANDLE = None
if sys.platform == "win32":
    _BUILD_DIR = PROJECT_ROOT / "build"
    if _BUILD_DIR.is_dir():
        _DLL_DIR_HANDLE = os.add_dll_directory(str(_BUILD_DIR))

# Python 1.5 source -> Python 3 source: ONE implementation shared by both
# SDK loaders (this file and its twin) and the lifter's stock oracle.
# Spec: docs/superpowers/specs/2026-11-11-legacy-script-parsing-design.md
from engine.py15.source import fix_source as _fix_source  # noqa: E402
from engine.py15.source import read_source as _read_source  # noqa: E402
from engine.py15.source import fix_syntax as _fix_py2_syntax  # noqa: E402,F401


class _MoveGlobalsToTop(ast.NodeTransformer):
    """Move global declarations to the top of each function body.

    SDK scripts were written for Python 1.5/2.x, which allowed using a name
    before its global declaration anywhere in the function (even inside if/for/try
    blocks). Python 3 treats this as a SyntaxError at compile time.
    """

    @staticmethod
    def _hoist_globals(stmts):
        """Extract Global nodes from stmts and all nested blocks, except nested functions/classes."""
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
    """Rewrite x.sort(cmp_func) → x.sort(key=functools.cmp_to_key(cmp_func)).

    Python 2 list.sort accepted a positional comparison function; Python 3
    removed that parameter.  All SDK occurrences follow the Python 2 pattern.
    """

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


class _FixDictKeysIter(ast.NodeTransformer):
    """Wrap every no-arg dict.keys()/items()/values() call in list().

    Python 2 `dict.keys()` returned a **list**; Python 3 returns a view.
    SDK code relies on the list semantics two ways:

    * iterating while mutating the dict via `del d[key]` (Py3 view raises
      RuntimeError) — FireScript.ChooseTargetSubsystem, OutputEventTypes,
      TimingGraph.
    * calling list methods on the result — `lAsteroids = d.keys();
      lAsteroids.sort()` (E1M2.CreateMovingAsteroids), `d.keys()[0]`,
      `.append`, etc. (Py3 view has no `.sort()` / `__getitem__`).

    Wrapping the *call itself* (rather than only for-loop iterables) covers
    both patterns. This subsumes the older for-loop-only rewrite: a loop
    iterable `d.keys()` becomes `list(d.keys())` here, preserving the
    snapshot-before-mutation fidelity. Keep in sync with
    tools/mission_harness.py:_FixPy2DictView (the runtime-host copy).
    """

    _DICT_VIEW_METHODS = frozenset({"keys", "items", "values"})

    def visit_Call(self, node):
        self.generic_visit(node)
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr in self._DICT_VIEW_METHODS
            and not node.args
            and not node.keywords
        ):
            wrapped = ast.Call(
                func=ast.Name(id="list", ctx=ast.Load()),
                args=[node],
                keywords=[],
            )
            ast.copy_location(wrapped, node)
            ast.fix_missing_locations(wrapped)
            return wrapped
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
    """Rewrite bare __import__(x) → importlib.import_module(x).

    Python 1.5 returned the leaf module for a dotted __import__; Python 3
    returns the root. SDK scripts depend on the 1.5 behaviour for paths like
    "Systems.Biranu.Biranu1" in MissionLib.SetupSpaceSet and Systems.Utils.

    Only the single-argument no-keyword form is rewritten; __import__ calls
    with fromlist/level arguments are left unchanged.
    """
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
            # Generate: (lambda _x: _sdk_importlib.import_module(_x) if isinstance(_x, str) else _x)(arg)
            # Guards against stubs being passed as module names.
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
    """Module where any attribute access returns a chainable stub.

    Used for SDK-side modules whose implementations are pure UI/bridge and
    irrelevant to Phase 1 headless logic.
    """
    def __getattr__(self, name):
        return _Stub()


class _AliasLoader(importlib.abc.Loader):
    """Loader that reuses an already-loaded module (for bare-name → qualified-name aliasing)."""
    def __init__(self, existing_module):
        self._module = existing_module
    def create_module(self, spec):
        return self._module
    def exec_module(self, module):
        pass


class _EmptyPackageLoader(importlib.abc.Loader):
    """A package with nothing in it: stock_scripts.SYNTHETIC_PACKAGES.
    Mirrors tools/mission_harness._EmptyPackageLoader."""
    def create_module(self, spec):
        return None
    def exec_module(self, module):
        pass


class _FixImplicitRelativeImport(ast.NodeTransformer):
    """Rewrite a bare ``import X`` to ``from <pkg> import X`` when X is a sibling
    module of the file being loaded — BC's Python 1.5 implicit relative imports.
    Without this, ``import QuickBattle`` from QuickBattleAI binds the QuickBattle
    *package* instead of the sibling QuickBattle.QuickBattle module, so
    ``QuickBattle.GetCurrentAILevel()`` raises AttributeError. Mirrors
    tools/mission_harness._FixImplicitRelativeImport.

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
    tools/mission_harness._implicit_relative_fixer.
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


def _module_tree(path, fullname):
    """The AST an SDK-loader file compiles from. A stock file (under the
    install's scripts root, or a test fixture) comes from
    engine.stock_scripts: the retail `.pyc` hash-checked and lifted, or the
    fixture's source. A mod's Python 1.5 `.pyc` with no `.py` is lifted by
    engine.py15 into the tree its source would have parsed to; a mod's `.py`
    is parsed from source. Mirrors tools/mission_harness._module_tree."""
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
    """Load an SDK script with Python 2 compatibility fixes applied."""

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
            tree = _module_tree(self.path, module.__name__)
            tree = _MoveGlobalsToTop().visit(tree)
            tree = fixer.visit(tree)
            tree = _FixDottedImport().visit(tree)
            tree = _FixPy2Sort().visit(tree)
            tree = _FixDictKeysIter().visit(tree)
            tree = _FixPy2Compare().visit(tree)
            # 1.5 string exceptions (FollowThroughWarp, #43). Keep in sync
            # with the twin in tools/mission_harness.py.
            from engine.py15.string_exceptions import fix_string_exceptions
            tree = fix_string_exceptions(tree)
            ast.fix_missing_locations(tree)
            return compile(tree, self.path, "exec")
        # Parse + transform + compile once per file content. Keep in sync
        # with the twin in tools/mission_harness.py.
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
        # Python 1.5 compat: also register under the qualified dotted name so that
        # package.Submodule attribute lookups resolve correctly.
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
        # tools/mission_harness.py.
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
    unchanged. Mirrors tools/mission_harness._mods_may_override."""
    root = fullname.partition(".")[0]
    return (root not in sys.stdlib_module_names
            and root not in sys.builtin_module_names)


def _mod_override_spec(fullname, logical, qualified=None):
    """A ModuleSpec for a mod-provided module at SDK-relative `logical` (no
    extension), or None if no mod provides it.

    `qualified` is the dotted name the stock SDK layout gives this file when
    that differs from `fullname` — the bare-name fallback imports `Fsteamr`
    for what the SDK calls `ships.Fsteamr`, and both must end up bound to ONE
    module object. Mirrors tools/mission_harness._mod_override_spec."""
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
    tools/mission_harness._stock_dotted_name."""
    from engine import stock_scripts as _stock
    parts = logical.split("/")
    out = []
    for i, part in enumerate(parts[:-1]):
        listed = _stock.children("/".join(parts[:i + 1]))
        out.append(listed[0].rel.split("/")[i] if listed else part)
    out.append(leaf_name)
    return ".".join(out)


class _SDKFinder(importlib.abc.MetaPathFinder):
    """Find stock modules (lifted from the install) and mod overrides, and
    load them via _SDKLoader. Mirrors tools/mission_harness._SDKFinder."""

    def find_spec(self, fullname, path, target=None):
        from engine import stock_scripts as _stock
        stock_scripts = _stock.root()
        rel = fullname.replace(".", "/")
        if (PROJECT_ROOT / (rel + ".py")).exists():
            return None
        if (PROJECT_ROOT / rel).is_dir() and (PROJECT_ROOT / rel / "__init__.py").exists():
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


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "mutates_engine_classes: the test deliberately leaves an engine class "
        "changed; the engine class guard (_guard_engine_classes) skips it")
    config.addinivalue_line(
        "markers",
        "ordered: (module-level pytestmark) the file's tests read what an "
        "earlier test in it left behind; the gate tiers keep it whole "
        "(tests/helpers/gate_tiers.is_ordered)")
    config.addinivalue_line(
        "markers",
        "expects_sensor_refusal: a sensor query the native kernel does not "
        "answer is this test's subject (tests/helpers/sensor_refusals.py "
        "no_sensor_refusals lets it through, and fails if none happened)")
    config.addinivalue_line(
        "markers",
        "slow: a long-running test (minutes), e.g. the render-thread stress "
        "run; which gate tier it lands in is still decided by measurement "
        "(tests/gate_tiers), never by this marker")
    config.addinivalue_line(
        "markers",
        "deep: runs only in the full gate (scripts/gate_full.sh); set from "
        "the GENERATED tests/gate_tiers/deep_pytest.txt, never by hand. The "
        "merge gate (scripts/gate_merge.sh) runs -m 'not deep'")
    config.addinivalue_line(
        "markers",
        "render_threaded: the test runs the render thread "
        "(DAUNTLESS_RENDER_INLINE=0, it and the processes it spawns); "
        "every other test draws inline (render-thread spec 2026-12-03 "
        "§6.11). Read back after frame() only after wait_for_render()")

    # The twin of tools/mission_harness.setup_sdk(): refuse a broken install
    # first (StockInstallError naming the file, spec decision 7).
    _stock.require_install(_paths.game_root())

    # Our App.py must shadow the stock App module
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))

    stock_scripts = _stock.root()

    def _stock_dir(rel):
        found = _case_paths.resolve(stock_scripts, rel)
        return str(found if found is not None else stock_scripts / rel)

    # Install SDK finder before the default finders so SDK scripts get our
    # compatibility loader instead of the standard one.
    if not any(isinstance(f, _SDKFinder) for f in sys.meta_path):
        sys.meta_path.insert(0, _SDKFinder())

    # LoadBridge is now the real stock module (scripts/LoadBridge.pyc);
    # the project-root shim has been removed.  Remove any stale stub entry so
    # the SDK module is picked up fresh on first import.
    sys.modules.pop("LoadBridge", None)

    # Bridge: real stock package at scripts/Bridge/.  Setting __path__
    # lets Python (and _SDKFinder) find Bridge.* submodules.  All Bridge.*
    # MenuHandlers are loaded as real SDK modules by LoadBridge.CreateCharacterMenus.
    if "Bridge" not in sys.modules:
        _bridge = types.ModuleType("Bridge")
        _bridge.__path__ = [_stock_dir("Bridge")]  # type: ignore[attr-defined]
        sys.modules["Bridge"] = _bridge

    # Actions: real stock package at scripts/Actions/.  Setting __path__
    # lets Python (and _SDKFinder) find Actions.* submodules.
    if "Actions" not in sys.modules:
        _actions = types.ModuleType("Actions")
        _actions.__path__ = [_stock_dir("Actions")]  # type: ignore[attr-defined]
        sys.modules["Actions"] = _actions

    # Plain stubs: modules that are imported but whose attributes are not
    # accessed in Phase 1 code paths, or are pure UI/bridge handlers.
    # Use _StubModule so that any attribute access returns a chainable stub
    # rather than raising AttributeError.
    _plain_stubs = [
        "imp",  # removed in Python 3.12; loadspacehelper imports but never uses it
        # The five Bridge.*CharacterHandlers are REAL modules (officer menu
        # acknowledgements + DetachCrewMenus path) — see the matching note in
        # tools/mission_harness.py. Keep both lists in sync.
        "BridgeHandlers",
        # BridgeHandlers RE-STUBBED 2026-07-12 (reverting the 2026-07-12
        # unstub above it in history) — see the matching note in
        # tools/mission_harness.py. Its real DropMenusTurnBack() body walks
        # into a None-dereferencing SDK path (ResetPickFireButton) and
        # RAISES; the cutscene-start menu drop is now done directly by
        # engine/appc/top_window.py:_TopWindow.StartCutscene instead. Keep
        # both lists in sync.
        # Actions.MissionScriptActions intentionally NOT stubbed — see the
        # matching note in tools/mission_harness.py. Stubbing it makes
        # ChangeToBridge return a truthy _Stub, which defers the TGScriptAction
        # forever and stalls every briefing/cutscene sequence after that step.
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
        _mp_pkg.__path__ = [_stock_dir("Multiplayer")]  # type: ignore[attr-defined]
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

    # Characters: alias package for Bridge.Characters.  SDK scripts in Bridge/
    # use bare `import Characters.X` relying on Python 1.5 implicit relative
    # imports; our finder handles submodule lookups via the __path__ below.
    if "Characters" not in sys.modules:
        _chars = types.ModuleType("Characters")
        _chars.__path__ = [_stock_dir("Bridge/Characters")]  # type: ignore[attr-defined]
        sys.modules["Characters"] = _chars

    # Episode-level scripts: pre-load so their globals are initialized to
    # FALSE (0) for missions that read carry-over state from earlier episodes.
    import importlib as _il
    if "Maelstrom.Episode6.Episode6" not in sys.modules:
        try:
            _ep6 = _il.import_module("Maelstrom.Episode6.Episode6")
            _ep6.g_bDevoreDestroyed = 0
            _ep6.g_bSFDestroyed = 0
            _ep6.g_bVentureDestroyed = 0
        except Exception:
            pass
    if "Maelstrom.Episode7.Episode7" not in sys.modules:
        try:
            _il.import_module("Maelstrom.Episode7.Episode7")
        except Exception:
            pass


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    """Each test's draw mode, set before any of its fixtures (a higher-
    scoped one included) is set up: inline, or threaded for a test marked
    `render_threaded`. Native reads it at init() (thread_role.cc
    configure_render_inline_from_env)."""
    threaded = item.get_closest_marker("render_threaded") is not None
    os.environ[RENDER_INLINE_ENV] = "0" if threaded else "1"


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Stash each phase's report on the item (tests/helpers/
    contract_vectors.py ``PHASE_REPORTS``): a vector stream closes at
    teardown only if its test's setup and call passed, which no terminal
    reporter count can tell under ``-p no:terminal`` or an xfail."""
    outcome = yield
    from tests.helpers import contract_vectors
    item.stash.setdefault(contract_vectors.PHASE_REPORTS, {})[
        call.when] = outcome.get_result()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_teardown(item, nextitem):
    """After a test's teardown (its fixture finalizers included, so a vector
    stream closing there is done): when it was its module's last test, drop
    the parsed vector files (tests/helpers/contract_vectors.py
    ``drop_cases_after``: kept for the process, every full GC walked them)."""
    yield
    from tests.helpers import contract_vectors
    contract_vectors.drop_cases_after(item, nextitem)


def pytest_collection_modifyitems(config, items):
    """Mark the full-gate-only tests `deep` (spec
    docs/superpowers/specs/2026-11-06-two-tier-test-gate-design.md).
    Everything not listed is in the merge tier: a new test is by rule."""
    from tests.helpers import gate_tiers
    is_deep = gate_tiers.deep_matcher(gate_tiers.load_deep_pytest())
    mark = pytest.mark.deep
    for item in items:
        if is_deep(item.nodeid):
            item.add_marker(mark)


# ── Per-test isolation of leak-prone engine globals ──────────────────────────
#
# Several engine modules hold module-level mutable state that a mission/bridge
# load populates: the event-manager handler tables, the projectile / hit-VFX /
# ship-death accumulator lists, the ShipDisplay panel registry, and a handful
# of UI singletons. Historically each test file that touched these reset them
# in its *setup* but not its *teardown*, so a test could pass alone yet leave
# state that broke a later test in the full suite (e.g. a leaked bridge load
# left stale broadcast handlers that swallowed the next test's fire event ->
# "0 torpedoes"; a leaked ShipDisplay registry -> "duplicate panel name").
# These only surfaced once the full suite became runnable (see
# docs/reference/architecture/test-suite-memory.md); focused subsets hid them.
#
# This autouse fixture gives every test a clean slate for exactly that
# forward-leakable state. It deliberately does NOT clear g_kSetManager._sets or
# the model-property templates: module-scoped fixtures (e.g.
# test_galaxy_hardpoint_emitters.galaxy_ship) build a ship once and rely on
# those persisting across the file's tests (the sets a function-scoped test
# made are deleted at its own teardown: THE SETS A TEST MADE, below). Because
# it runs before explicitly-requested fixtures, it cleans the *previous*
# test's leaks without clobbering the current test's own setup.
#
# THE SETS A TEST MADE (T20 slice 20-Xa P2) are told apart by WHEN they
# appeared: every higher-scoped fixture is set up before any function-scoped
# one, so the sets present when _isolate_engine_globals runs are the session /
# module / class fixtures' (and older); one present at the test's teardown
# that was not is the test's own (its body or a function-scoped fixture), and
# _guard_engine_classes's teardown DELETES it through the engine's own set
# delete (SetManager.delete_sets: the objects released and their AI trees
# torn down, as a mission load's DeleteAllSets does; a bare `del` would root
# the SDK's module tables -- ConditionIncomingTorps.g_dInternalInstances --
# for the rest of the process). When any set dict was written
# in the test's window (the proximity epoch moved: every _SetDict write, on
# any manager, is a proximity door; a test's own fixture that made and
# cleared its sets leaves no other trace), or between two tests (a module
# fixture's teardown), its objects may be cyclic garbage: collected there,
# after the reset unpinned them. Otherwise a LATER test's allocations
# collect them inside that test's window (their frees land in its
# pending-free count), and a set left in place keeps its ships past the next
# forget_rows (a later step scan meets row-less ships: `scan_excluded
# no_row`). Pinned by tests/unit/test_conftest_drops_function_scoped_sets.py.
# (No opt-out: the one test that seemed to need one, test_ai_walk_vectors_
# launch's k1 case, replays byte-identical once the drop is the engine's
# delete; T20 slice 20-Xa fix round 1.)
_last_roster_count = [None]


def _reset_leakable_engine_globals():
    """The per-test reset (its body: _reset_leakable_engine_globals_body),
    then a collection of the AI trees it unpinned, only when it unpinned
    one.

    WHY THE COLLECTION. An AI tree is cyclic (each node holds its ship, the
    ship its tree), so once a test's ships leave the registries this reset
    clears (ids._registry, ship_lifecycle._live) only the cyclic GC frees
    it, at whatever later allocation triggers one (platform: CPython's
    cyclic GC). Freed inside a LATER test, an SDK condition's __del__ looks
    its ship up BY NAME across every set (SDK-forced:
    ConditionSingleShieldBelow.RemoveShieldWatcher does
    ShipClass_GetObject(SetClass_GetNull(), name)) and acts on THAT test's
    ship of the same name: with no shields it raises (an unraisable on an
    unrelated test); with shields it silently removes one of that ship's
    shield range checks, because range-check ids are a per-watcher counter
    (engine/appc/float_range_watcher.py) and so collide. Collected here, the
    __del__ runs in the test that built the tree.

    WHEN. Only when the reset unpinned a tree: the AI walk's state held one
    (aitree_release_walk_state returns True; the native roster drops the
    state when it returns, a test calling ai_driver.tick_ai itself never
    does), a registered ship had an AI, or a native roster started since
    the last reset (aitree_roster_count changed: a test that drives
    tick_all_ai directly and then clears its ships leaves the roster
    nothing to release and no registered ship, yet a cyclic tree). A collection on every test
    would cost the suite minutes (5-7 ms each). The walk state is one C
    record (native/src/host/aitree.cc, Stage 5a Task 6b) whose depth the
    walk restores on every exit and Python cannot write, so between tests
    the release never meets a walk in progress.
    """
    import _dauntless_host
    from engine.core import ids as _ids_scan
    from engine.appc.ships import ShipClass as _ShipClass
    # A ship's AI root read from its native record by C (C runtime phase 2
    # Task 13), never through GetAI: a test may leave an instance override
    # behind. A ship whose row a test freed behind it (a stale handle: its
    # record refuses to answer) counts as none.
    def _has_ai(o):
        try:
            return _dauntless_host.ship_members(o, "_ai") is not None
        except (RuntimeError, ValueError):
            return False
    had_ai_ship = any(
        isinstance(o, _ShipClass) and _has_ai(o)
        for o in _ids_scan.registered_objects())
    dropped = _dauntless_host.aitree_release_walk_state()
    rosters = _dauntless_host.aitree_roster_count()
    rostered = rosters != _last_roster_count[0]
    _last_roster_count[0] = rosters
    _reset_leakable_engine_globals_body()
    if dropped or had_ai_ship or rostered:
        gc.collect()


def _reset_leakable_engine_globals_body():
    # GC freeze (engine/core/gc_freeze.py): the suite never runs frozen. A
    # test that arms and fails before its own finally is thawed here, before
    # and after every test. thaw() unfreezes a heap the module froze even
    # once disarmed. Not in reset_mission_state: the game's freeze is
    # requested and thawed by its load and teardown paths themselves.
    from engine.core import gc_freeze as _gc_freeze
    _gc_freeze.disarm()
    _gc_freeze.thaw()
    # The live CEF view (engine/ui/ui_scale.py) is published by run(); a
    # test that boots it must not leave its dsf to a later panel test.
    from engine.ui import ui_scale as _ui_scale
    _ui_scale._cef_view = None
    # Mod index: engine.mods._INDEX is exactly the kind of module global this
    # fixture exists for -- a test that configures a fake mods tree would
    # otherwise leave every later test resolving assets through it. Harmless
    # so far only because each test_mods_* file carries its own _clear_index
    # fixture; tests/unit/test_paths_late_reconfigure.py, which asserts
    # _tgl_roots() is an exact 2-element list, is one leak away from breaking.
    # Cleared FIRST, before the `import App` guard below can return early.
    try:
        from engine import mods as _mods
        _mods.configure(None)
    except Exception:
        pass
    # Stock scripts (engine/stock_scripts.py): a FAILED install check a test
    # memoised must not outlive it (a passing one is kept: no re-hash per
    # test), and the Custom/Tutorial fixture trees a test cleared or
    # changed come back.
    _stock.forget_failed_checks()
    if _stock.fixture_tgl_roots() != (_STOCK_FIXTURE_TGL,):
        _register_stock_fixtures()
    # Audio tab levels / boot mute / 3D switch: session state, so it is NOT in
    # reset_mission_state (a mission swap keeps the player's levels).
    from engine.audio import volume as _volume
    _volume.reset()
    # Frame profiler: a test that switches it on (the Developer Options
    # Diagnostics toggle) and ends enabled would make every later test run
    # under open_scope instrumentation. Python half only (native=False): the
    # C++ timer is never touched here. A no-op when already off.
    from engine.core import frame_profiler as _frame_profiler
    _frame_profiler.set_enabled(False, native=False)
    from engine.wings import service as _wing_service
    _wing_service.reset_all()
    # Mission-scoped module state: the SAME list the game clears on a mission
    # swap (engine.host_loop.reset_mission_state), so the two cannot drift.
    # They had: 15 swap-time resets had no counterpart here, and two of them
    # (ship_lifecycle._live, registry_texture._pending) held a strong
    # reference to every ship any test built, with its whole subsystem/AI
    # graph, to the end of the run -- the root of the 4.3 GB full-suite peak
    # (docs/reference/architecture/test-suite-memory.md). NOT swallowed: a
    # reset that raises must fail loudly, or the leak returns silently.
    import engine.host_loop as _hl_mission
    _hl_mission.reset_mission_state(None)
    # Named waypoints (engine.appc.placement._waypoint_registry): the mission
    # swap clears them in reset_sdk_globals, which no test reset runs. A
    # waypoint holds its containing set (the object record's keep, phase 2
    # Task 8), so a leaked one pinned that set's ships and their AI trees
    # into every later test (Task 17 fix round 1;
    # test_conftest_leak_resets g8/h8). NOT swallowed.
    from engine.appc import placement as _placement
    _placement._waypoint_registry.clear()
    # SDK MissionLib.CallFunctionWhenConditionChanges keeps (trigger, module,
    # function) per mission id until the SDK's MissionDeleted handler sees the
    # mission object deleted -- which a test's mission never is, so the
    # triggers (and the conditions, AIs and ships they reach) outlived it.
    # Test-only: the game deletes its missions.
    _ml = sys.modules.get("MissionLib")
    if _ml is not None and isinstance(getattr(_ml, "g_dConditionEventTriggers", None), dict):
        _ml.g_dConditionEventTriggers.clear()
    # The shuttle service takes every shuttle still out (stop its warp, clear
    # its AI, out of its sets) BEFORE the rows below go, as the game's swap
    # does before its rows are freed (checkpoint A sweep R1, Ruling CPA-20
    # (3)): after forget_rows, each shuttle out logged "taking SB12 Shuttle
    # N out on reset failed ... no native record".
    try:
        from engine.systems import shuttle_service as _shuttle_service
        _shuttle_service.reset()
    except Exception:
        pass
    # Native combat mirror: reset, and every C++ row dropped
    # (process-lifetime state). Objects a previous test left alive would keep
    # a stale handle; forget_rows() drops them all at once (one at a time is
    # a quadratic re-push cascade that hung the gate for over an hour).
    try:
        from engine.appc import native_combat as _native_combat
        _native_combat.reset()
    except Exception:
        pass
    try:
        _native_combat.forget_rows()    # before the clear: owned values
    except Exception:             # are read back from their rows
        pass
    try:
        import _dauntless_host as _host
        _host.combat_clear()
    except Exception:
        pass
    # Then the mirror live again: every kernel is native in every test, as
    # in the game (there is no switch since native App layer Stage 3b; a
    # test comparing a kernel with its Python reference installs the frozen
    # oracle, tests/helpers/oracle_k*.py). NOT swallowed: a stale build or a
    # failed self-check must fail loudly here too (M10).
    from engine.appc import native_combat as _native_combat
    _native_combat.configure()
    # The set manager whose order the native rosters walk: App's own. A
    # test that replaced App.g_kSetManager (monkeypatch) leaves its manager
    # registered until a stage syncs, keeping its sets and ships alive
    # (review M-10); register App's now. NOT swallowed, as configure.
    import App as _App
    from engine.appc import sets as _sets
    _sets.register_current_manager(_App.g_kSetManager)
    # Warp-in: radius seeder hook + live dial values are module globals.
    try:
        from engine.appc import warp_in_dials as _warp_in_dials
        from engine.appc import warp_state as _warp_state_mod
        _warp_in_dials.reset()
        from engine.appc import warp_in_flash as _warp_in_flash
        _warp_in_flash.reset()
        _warp_state_mod.set_radius_seeder(None)
    except Exception:
        pass
    # Proximity pass table (engine/appc/proximity_table.py): holds the last
    # pass's sets, checks and watched objects alive until the next pass.
    try:
        from engine.appc import proximity_table as _proximity_table
        _proximity_table.reset()
    except Exception:
        pass
    # Warp preload: begin/active/end hold one module-global Preload.
    try:
        from engine import warp_preload as _warp_preload
        _warp_preload.end()
    except Exception:
        pass
    # Ship catalog memo (engine/ship_catalog/catalog.py): keyed on the mod
    # index, but a test that mutates a ShipDef in place would otherwise leak
    # a stale snapshot into the next test that happens to share the index.
    # reset_session() also invalidates, and clears "Skip for now" state so
    # it cannot leak between tests either.
    try:
        from engine import ship_catalog as _ship_catalog
        _ship_catalog.reset_session()
    except Exception:
        pass
    # Queued ET_SET_ALERT_LEVEL levels (the native tick queues, Stage 8d): a
    # test that posts without ticking would land its level on a later test's
    # ship. No try: a missing binding must fail, not hide.
    import _dauntless_host as _tickq_host
    _tickq_host.tickq_clear("alerts")
    # Attach queue (engine/appc/attach_templates.py): a test that queues
    # without draining would attach its template to a later test's ship, and
    # the per-leaf attach record decides which SPV lights are renameable.
    try:
        from engine.appc import attach_templates as _attach_templates
        del _attach_templates._queue[:]
        _attach_templates._attached.clear()
    except Exception:
        pass
    # Swapped-module split: fixtures that re-import an SDK module
    # (sys.modules.pop -> import -> restore the saved entry; e.g.
    # Bridge.HelmMenuHandlers in tests/unit/test_dash_set_course.py) put the
    # OLD module back in sys.modules but leave the parent package's attribute
    # on the NEW one. Later code binds the attribute and runs CreateMenus on
    # it, while the event manager resolves the SDK's string handlers through
    # sys.modules -- a module whose globals were never set (NameError
    # g_dCommandableFleet in every later mission test). sys.modules is the
    # authority; re-point any package attribute that holds a DIFFERENT module
    # of the same name.
    try:
        import types as _types
        for _name, _mod in list(sys.modules.items()):
            if _mod is None or "." not in _name:
                continue
            _parent_name, _, _leaf = _name.rpartition(".")
            _parent = sys.modules.get(_parent_name)
            _attr = getattr(_parent, _leaf, None) if _parent is not None else None
            if (isinstance(_attr, _types.ModuleType) and _attr is not _mod
                    and getattr(_attr, "__name__", None) == _name):
                setattr(_parent, _leaf, _mod)
    except Exception:
        pass
    # The in-system-warp dash's module globals: the Helm-menu label cache
    # (engine.appc.dash_helm) holds a previous test's menu, and the dash VFX
    # clock (engine.dash_vfx) holds its dash intensity.
    try:
        from engine.appc import dash_helm as _dash_helm
        _dash_helm._cache = None
        from engine import dash_vfx as _dash_vfx
        _dash_vfx.reset()
    except Exception:
        pass
    # The projectile-module cache memoises import FAILURES, so one test
    # firing a tube with an unimportable script would otherwise decide every
    # later test's torpedoes for that script name.
    # Same for the once-only [weapons] announcements: one test's missing
    # module would otherwise silence the line for every later test.
    try:
        from engine.appc.weapon_subsystems import (
            _announced, _reset_projectile_module_cache)
        _reset_projectile_module_cache()
        _announced.clear()
    except Exception:
        pass
    # Part-articulation dev override: a forced wing deflection set by one test
    # would otherwise outrank the alert-driven target for every later one.
    try:
        from engine.appc import articulation as _articulation
        _articulation.reset()
    except Exception:
        pass
    # The articulation pose sink: a test that installs one must not leave it
    # pushing (through a fake session) for every later test's ticks.
    try:
        from engine.appc import pose_sink as _pose_sink
        _pose_sink.reset()
    except Exception:
        pass
    # Physical-parent preview overlay + one-time missing-part warnings.
    try:
        from engine.appc import physical_parents as _physical_parents
        _physical_parents.reset()
    except Exception:
        pass
    # SPV Model Parts pane: expanded/selection are module-level (mirrors the
    # panel's own session state) so one test's selection would otherwise
    # decide whether the next test's pane starts expanded/selected.
    try:
        from engine.ui import ship_property_viewer as _spv
        _spv.reset_model_parts()
    except Exception:
        pass
    # Quick Battle spawn provider: engine.quickbattle.spawn._provider is a
    # process-global callable a test installs via set_provider(); without
    # this a test that forgets its own teardown (or fails before reaching
    # it) would leave a stale BattlePlan provider wired into GenerateShips
    # for every later test that boots QuickBattle.
    try:
        from engine.quickbattle import spawn as _qb_spawn
        _qb_spawn.set_provider(None)
        _qb_spawn.set_radius_fn(None)
    except Exception:
        pass
    # Quick Battle late arrivals: pending orders, the scheduling module and
    # the injected RNG are module-global; a leaked entry skews the next
    # battle's pending_enemy_count (and a stale key could spawn into it).
    try:
        from engine.quickbattle import late_arrivals as _qb_late
        _qb_late.reset()
    except Exception:
        pass
    # Quick Battle battle end: the armed battle, its timers, Objectives and
    # protect marker are module-global; a leaked end timer or countdown would
    # fire into the next test's battle.
    try:
        from engine.quickbattle import battle_end as _qb_end
        _qb_end.reset()
    except Exception:
        pass
    try:
        from engine.ui import target_markers as _target_markers
        _target_markers.clear()
    except Exception:
        pass
    # Quick Battle's real-object snapshot (sim_restore) holds live objects of
    # the battle that set it; a leaked one would be "restored" into a later
    # test's EndSimulation.
    try:
        from engine.quickbattle import sim_restore as _qb_sim_restore
        _qb_sim_restore.reset()
    except Exception:
        pass
    # Same leak hazard, the home-ship RecreatePlayer resolver: a process
    # global a test wires via bridge_selection.set_player_type_resolver(),
    # which would otherwise make a later pure-unit bridge-hook test see a
    # resolver it never registered itself.
    try:
        from engine import bridge_selection as _bsel
        _bsel.set_player_type_resolver(None)
    except Exception:
        pass
    # (The SPV part-preview lock needs no reset of its own: the live lock is
    # computed on the panel from `articulation.dev_override()`, which the
    # `_articulation.reset()` above already clears. The module-level copy
    # that used to need one here was dead and has been deleted.)
    try:
        from engine.systems import region_hooks as _rh
        _rh.reset()
    except Exception:
        pass
    try:
        from engine.systems import system_loader as _sysload
        _sysload.reset()
    except Exception:
        pass
    try:
        from engine.systems import home_stations as _home_stations
        _home_stations.reset()
    except Exception:
        pass
    try:
        from engine.systems import station_hostility as _station_hostility
        _station_hostility.reset()
    except Exception:
        pass
    try:
        from engine.systems import frames as _frames
        _frames.reset_render_origin()
    except Exception:
        pass
    # host_loop's mapped-body detector warns once per body per mission; only
    # touch it if host_loop is already imported (it is heavy to import).
    _hl = sys.modules.get("engine.host_loop")
    if _hl is not None:
        _hl._mapped_body_warned.clear()
        _hl._ship_decals_warned.clear()
    # Player Helm "Orbit" altitude hook (engine.orbit_altitude): wraps the
    # real SDK AI.Player.OrbitPlanet.CreateAI exactly once, guarded by a
    # `_dauntless_orbit_altitude_orig` attribute on the wrapper -- installed
    # by host_loop._bootstrap_firing_pipeline. A test that runs that
    # bootstrap for real (not monkeypatched) wraps the real module and
    # nothing else ever restores it, so every later test importing the
    # module sees BC's original CreateAI replaced for the rest of the
    # session. Only touch the module if it is already imported -- importing
    # it here just to reset it would itself be a new leak.
    # Felix's Tactical orders (Bridge.TacticalMenuHandlers): module globals
    # that a mission giving Felix an order (E1M2's tactical tutorial, a free
    # roam fight) or a test setting one by hand leaves set for the whole
    # session. The next scene's first player target change then ran
    # UpdateOrders and installed an attack AI on the player (an extra
    # ET_AI_DONE in the k1_ops goldens). Back to the SDK file's own initial
    # values (tests/unit/test_conftest_resets_tactical_orders.py); only when
    # the module is already imported.
    _tmh = sys.modules.get("Bridge.TacticalMenuHandlers")
    if _tmh is not None:
        _tmh.g_bIgnoreNextAIDone = 0
        _tmh.g_fLastWarnTime = 0
        _tmh.g_lPlayerFireAIs = []
        _tmh.g_idCurrentAI = None
        _tmh.g_iAutoTargetChange = 0
        _tmh.g_iOrderState = -1
        _tmh.g_iTacticState = 0
        _tmh.g_iManeuverState = 0
    _orbit_mod = sys.modules.get("AI.Player.OrbitPlanet")
    if _orbit_mod is not None:
        _orbit_orig = getattr(_orbit_mod.CreateAI,
                               "_dauntless_orbit_altitude_orig", None)
        if _orbit_orig is not None:
            _orbit_mod.CreateAI = _orbit_orig
    try:
        import App
    except Exception:
        return
    # Event handlers: clear stale handlers, then re-register the engine's own
    # input-dispatch handler so the input pipeline stays functional (mirrors
    # engine.host_loop.reset_sdk_globals).
    try:
        ev = App.g_kEventManager
        # An instance-level patch of a manager method (monkeypatch.setattr
        # or `mgr.AddEvent = mgr.AddEvent` on the instance) leaves a bound
        # method in the instance dict after its undo, shadowing the class's
        # (C) method. Drop those leftovers.
        for _name in [n for n in vars(ev)
                      if callable(vars(ev)[n]) and hasattr(type(ev), n)]:
            del vars(ev)[_name]
        ev.RemoveAllBroadcastHandlers()
        from engine.appc.input import register_input_handlers
        register_input_handlers(ev)
    except Exception:
        pass
    # App._next_event_type_id is NOT reset (checkpoint A sweep R1, Ruling
    # CPA-20 (2)), as reset_mission_state / reset_sdk_globals never reset it:
    # SDK modules stay imported for the process and keep the numbers they
    # took (AI/PlainAI/Warp.py:22-23 at import), so restarting the counter
    # handed a later test's Quick Battle Warp's ET_AI_EXITED_WARP as its
    # ET_PRELOAD_DONE. The allocator skips BC's fixed ET_* values instead.
    # Undefined-event-type ledger: module-global and reported from an atexit
    # hook, so without this every pytest run ends with a summary block naming
    # the deliberately-undefined ET_* names the hardening tests register.
    try:
        from engine.appc import events as _events
        _events._undefined_event_types.clear()
        _events._warned_event_types.clear()
    except Exception:
        pass
    # Warp-transit static starbox: host_loop remembers the last authored
    # backdrops so a procedural-sky-off transit has something to draw. Module
    # global, so one test's starbox would otherwise leak into another's transit.
    try:
        import engine.host_loop as _hl
        _hl._note_static_backdrops([])
    except Exception:
        pass
    # Hit-feedback emission throttle (native since Stage 9+10 Task D5, keyed
    # by row handle; before that by id(ship)). id() is a RECYCLED address,
    # so a dead ship's entry was inherited by a LATER test's ship that
    # happened to land there. Every decal test pins the
    # clock to the same instant, so an inherited entry makes `now - last == 0`
    # and the decal is throttled away -- the test fails, alone it passes, and
    # the culprit is whichever earlier test allocated. Diagnosed 2026-09-25
    # from test_decal_emission.py::test_dent_weight_reaches_the_decal, which
    # flaked only in full-suite runs.
    try:
        from engine.appc import hit_feedback as _hf
        _hf.reset_decal_throttle()
        # The audio edge's stamps (native since Stage 9+10 Task D5).
        _hf.reset_audio_throttle()
        # HIT_PRESENT's pending wear (native) holds an earlier test's ships.
        from engine.appc import hull_wear as _hw
        _hw.reset()
    except Exception:
        pass
    # HIT_PRESENT's constants live in C, pushed from Python by
    # hit_feedback._install_native at import (Track D+E review Minor 6). A
    # test that re-installs under a monkeypatch and fails before its
    # `finally` re-install would leave C holding its patched values for
    # every later test: re-push the modules' own values (install replaces
    # them all). NOT swallowed: a failed push must fail loudly.
    from engine.appc import hit_feedback as _hf_install
    _hf_install._install_native()
    # Developer Options -> "Hull damage" rows mutate module globals
    # (hull_wear.PHASER_RATE / COLLISION_MIN_HULL_DAMAGE, death_cascade's
    # BLAST_SIZE_TIERS, plating_dials' _defaults / _dials, the tuning
    # module's near mirror), and plating_dials.register() swaps in native
    # defaults. Pure-Python reset: never pushes to the native host.
    try:
        from engine import dev_hull_damage_tuning as _hdt
        _hdt.reset_python_state()
    except Exception:
        pass
    # Camera shake: the Modern VFX row flips a module global, so a test that
    # turns it off would silently kill every later test's shake.
    try:
        from engine.appc import camera_shake as _camera_shake
        _camera_shake.set_enabled(True)
    except Exception:
        pass
    # Subsystem light emitters: the Cinematic Lighting master toggle flips a
    # module global, so a test that turns it off would silently blank every
    # later test's emitter lights.
    try:
        from engine.appc import light_emitters as _light_emitters
        _light_emitters.set_enabled(True)
    except Exception:
        pass
    # Directional-ambient gradient strength: dauntless_ambient_gradient::g_strength
    # is a process-lifetime C++ global (native/src/renderer/frame.cc), and
    # ambient_gradient_set_enabled(False) zeroes it. Same class of bug as
    # camera_shake/light_emitters above -- restore the tuned default so a
    # future test calling ambient_gradient_set_enabled(False) can't make
    # test_default_is_biased_high_for_the_first_live_look order-dependent.
    try:
        import _dauntless_host as _host
        _host.ambient_gradient_set_enabled(True)
    except Exception:
        pass
    # Bridge probe stash (origin + per-state scales) is process-lifetime C++
    # state too: any host_loop.run() of a bridge mission leaves it at the
    # bridge camera eye with scales 0, which broke
    # test_bridge_editor_bindings.py::test_probe_stash_is_at_defaults
    # whenever it ran after one. A pending capture is NOT reset here (no
    # production clear exists; draining it takes a GL init/shutdown), so that
    # tripwire still catches a test that leaks one.
    try:
        import _dauntless_host as _host
        _host.set_bridge_probe_origin((0.0, 0.0, 0.0))
        _host.set_bridge_probe_scales((1.0,) * 5)
        _host.set_bridge_probe_tints(((1.0, 1.0, 1.0),) * 5)
        # The overhead shadow's strength and excluded meshes live on the
        # pass (a no-op while no pass exists).
        _host.set_bridge_shadow(None, 1.0, [])
    except Exception:
        pass
    # Hull-hit smoke beam throttle (native since Stage 9+10 Task D5): keyed
    # by row handle, but a row-less double by its address, which is
    # recycled, so a stale entry can silence a later test's first puff
    # (also reset by reset_mission_state above; pinned by
    # test_conftest_leak_resets.py's g6 / h6 pair).
    try:
        from engine.appc import hull_hit_smoke as _hhs
        _hhs.reset()
    except Exception:
        pass
    # Hull-name decal resolution warns once per (path, reason) -- a test that
    # exercises a fault (malformed decals.json, missing mask, degenerate
    # projector) would otherwise silence the same fault for every later test.
    try:
        from engine.appc import hull_decals as _hull_decals
        _hull_decals.reset()
    except Exception:
        pass
    # Ship-model LOD registry: App.g_kLODModelManager is a process-lifetime
    # singleton (engine/appc/lod_models.py) that every ship script's
    # LoadModel() registers into exactly once -- Contains(name) guards
    # against re-registering on a SECOND call within one real game session,
    # which is correct in production but wrong across tests: a test that
    # loads a region/mission registers "Asteroid" (or any other ship name)
    # under whatever NIF that region's field used, and a LATER, unrelated
    # test's own LoadModel() call for the same name then sees Contains() ==
    # True and silently keeps the stale entry instead of registering its
    # own. Diagnosed from test_rock_create.py::
    # test_damageable_object_create_asteroid_is_a_rock, which only fails
    # after a test that loads the Vesuvi region (registers "Asteroid" as
    # asteroidh1.NIF, not one of the four stock NIFs DamageableObject_Create
    # checks against). Purge() is App's own SWIG method for this.
    try:
        App.g_kLODModelManager.Purge()
    except Exception:
        pass
    # Music: g_kMusicManager is a process-lifetime singleton and host_loop
    # lazily installs a MusicPlayer backend into it on the first audio tick.
    # Both survive across tests, so a mission that loaded tracks leaves them
    # registered and a stale backend keeps ramping — reset both.
    try:
        App.g_kMusicManager.StopMusic()
        App.g_kMusicManager._paths.clear()
        App.g_kMusicManager.set_backend(None)
        App.g_kMusicManager.SetEnabled(1)
    except Exception:
        pass
    try:
        import engine.host_loop as _hl
        _hl._music_player = None
    except Exception:
        pass
    # Camera eye behind the dynamic-light distance gate: host_loop.run() writes
    # it next to r.set_camera every frame, and it survives the run. A leaked eye
    # from a host-loop test then measures a LATER, unrelated test's ships (which
    # sit near the origin) against a camera thousands of GU away, so
    # _build_emitter_light_render_data and the native torpedo feed's lights
    # silently drop out and the test fails on a light count it never touched.
    # Reset to None, which the gate reads as "no camera known" -> never dim.
    try:
        import engine.host_loop as _hl
        _hl._last_camera_eye = None
    except Exception:
        pass
    # TopWindow singleton: _ViewModeController now reads bridge/tactical
    # visibility straight off this singleton (pull model), so a test that
    # calls ForceTacticalVisible/ToggleBridgeAndTactical would otherwise
    # leak that flag into unrelated later tests.
    try:
        import engine.appc.top_window as top_window
        top_window.reset_for_tests()
    except Exception:
        pass
    # Wired CrewMenuPanel: CharacterClass.MenuUp/MenuDown (BC's canonical menu
    # primitive) now reach the view through crew_menu_hotkeys.get_panel(), so a
    # test that wires a panel would otherwise leave a dead panel behind for every
    # later test whose officer raises a menu.
    try:
        from engine.ui import crew_menu_hotkeys
        crew_menu_hotkeys._wired_panel = None
    except Exception:
        pass
    # Current game/player: a mission-load or warp test that calls
    # _set_current_game / Game_SetCurrentPlayer leaks the game (and its player)
    # into later tests. iter_ships/active_set now key world-scene iteration off
    # Game_GetCurrentPlayer()'s containing set, so a leaked player silently
    # filters an unrelated test's sets down to the wrong one. Clear it so each
    # test starts with no active game unless it sets one up.
    try:
        from engine.core.game import _set_current_game
        _set_current_game(None)
    except Exception:
        pass
    # Bridge character-animation controller: host_loop.run() registers a REAL
    # BridgeCharacterAnimController via bridge_character_anim.set_controller()
    # for the lifetime of the run, and nothing tears it down. AT_SAY_LINE's
    # turnTo/turnBack handling (CharacterAction._queue_say_line) now calls
    # bridge_character_anim.get_controller(), so a controller leaked from an
    # earlier host-loop test makes a LATER, unrelated unit test's turn/speak
    # calls route through request_turn_to()'s queue-for-next-update() path
    # instead of the headless (controller-is-None) inline-speak fallback --
    # silently dropping the spoken line and any subtitle/GetLastTalkTime
    # side effects the test expects synchronously. Clear it so each test
    # starts headless (no controller) unless it registers its own.
    try:
        from engine import bridge_character_anim
        bridge_character_anim.clear_controller()
    except Exception:
        pass
    # Global AI/game difficulty is now a mutable module global (set via the
    # Configuration > Gameplay > AI Difficulty control). Reset to MEDIUM so a
    # test that changes it can't leak into another test's multiplier accessors.
    try:
        App.Game_SetDifficulty(1)
    except Exception:
        pass
    # Difficulty multipliers are global game state a mission sets at init
    # (E2M2.py:155 defensive 0.75); a mission that sets none (E1M2) built its
    # player with the last test's (tests/unit/test_conftest_resets_
    # difficulty_multipliers.py).
    try:
        App.Game_SetDefaultDifficultyMultipliers()
    except Exception:
        pass
    # Audio singleton: the audio tests' teardown (shutdown_audio_for_tests)
    # leaves TGSoundManager._instance and App.g_kSoundManager as None. A later
    # bridge load then calls App.g_kSoundManager.GetSound(...) -> AttributeError
    # on None. Restore the import-time invariant that App.g_kSoundManager is a
    # valid manager (GetSound on an empty manager returns None, which every
    # caller already guards for).
    try:
        from engine.audio import tg_sound
        if tg_sound.TGSoundManager._instance is None:
            tg_sound.TGSoundManager._instance = tg_sound.TGSoundManager()
        _mgr = tg_sound.TGSoundManager._instance
        tg_sound.g_kSoundManager = _mgr
        App.g_kSoundManager = _mgr
    except Exception:
        pass
    # Accumulator lists drained per mission tick in production (one list,
    # shared with headless_mission.clear_in_flight).
    from tests.helpers.in_flight import IN_FLIGHT as _in_flight
    for _mod, _attr in _in_flight:
        try:
            _m = sys.modules.get(_mod)
            if _m is not None:
                getattr(_m, _attr).clear()
        except Exception:
            pass
    # The native VFX tables (Stage 9+10 Task D2; tests/helpers/in_flight.py
    # IN_FLIGHT_RESETS): hit VFX, shockwaves and the explosion lights'
    # blasts and pending death sequences -- a rock's crack flash
    # (register_at) or a ship death left glowing by one test would light
    # every later test's scene. The camera shake's energy too.
    from tests.helpers.in_flight import IN_FLIGHT_RESETS as _in_flight_resets
    for _mod, _fn in _in_flight_resets:
        try:
            _m = sys.modules.get(_mod)
            if _m is not None:
                getattr(_m, _fn)()
        except Exception:
            pass
    try:
        _cs = sys.modules.get("engine.appc.camera_shake")
        if _cs is not None:
            _cs.reset()
    except Exception:
        pass
    # Rock death registry + the render-side chunk/VFX queues it fills: a rock
    # left dying by one test would be retired (by NAME, from its set) in a
    # later test's advance().
    try:
        _rd = sys.modules.get("engine.rocks.death")
        if _rd is not None:
            _rd.reset()
    except Exception:
        pass
    # Current-tooltip-owner (engine.appc.characters._current_tooltip_owner): a
    # scalar module global, same leak class as the accumulator lists just
    # above. A test that calls CharacterClass_SetCurrentToolTipOwner would
    # otherwise leak that character into a later, unrelated test's
    # _should_drop_tooltips() check.
    try:
        import engine.appc.characters as _chars
        _chars.CharacterClass_SetCurrentToolTipOwner(None)
    except Exception:
        pass
    # Subtitles flag (engine.appc.crew_speech._subtitles_enabled): a scalar
    # module global that host_loop.run() sets from the USER'S real
    # settings.json (settings_store.apply_all). One test boots the real host
    # loop (tests/host/test_host_loop_lighting.py::
    # test_verbose_mode_logs_lighting_on_tick0), so on a machine whose
    # settings.json says "subtitles": false every later crew-speech /
    # subtitle test saw a disabled channel and failed while passing alone
    # (17 tests, 2026-09-20). Restore the code default, not the user's.
    try:
        import engine.appc.crew_speech as _crew_speech
        _crew_speech.set_subtitles_enabled(True)
    except Exception:
        pass
    # Cached real-BridgeHandlers module (engine.ui.tooltip_dispatch
    # ._real_bridge_handlers): a test that calls _bridge_handlers() caches the
    # real module on this global; leaving it set would let a later test's
    # monkeypatch of tooltip_dispatch._bridge_handlers (or an assumption of a
    # fresh cache) silently observe the previous test's cached module instead.
    try:
        import engine.ui.tooltip_dispatch as _td
        _td._real_bridge_handlers = None
    except Exception:
        pass
    # scene_scope (guide §11 one-active-scene rule): _active_frame is a
    # scalar, not a container, so it needs its own reset_for_tests() rather
    # than a plain .clear() -- same leak class as attached_sources/_attached
    # and hum_allocator/_humming just above (a test that calls
    # set_active_frame would otherwise leak the active frame key into a
    # later, unrelated test).
    try:
        _m = sys.modules.get("engine.audio.scene_scope")
        if _m is not None:
            _m.reset_for_tests()
    except Exception:
        pass
    # engine_rumble._muted: a scalar bool, same leak class as scene_scope's
    # _rendered just above. hum_allocator._start_hum now reads it (review
    # finding #1 -- a ship entering the top-4 while muted must start silent),
    # so a test that calls engine_rumble.set_muted(True) and never unmutes
    # would otherwise leak True into a later, unrelated test's hums, silently
    # muting them with no assertion failure to explain why.
    try:
        _m = sys.modules.get("engine.audio.engine_rumble")
        if _m is not None:
            _m.reset_for_tests()
    except Exception:
        pass
    # Global TGObject id -> object registry (THE STRONG TABLE, native/src/host/
    # object_ids.h; engine.core.ids._registry before Task 8 fix round 1). Every
    # TGObject.__init__ inserts itself and nothing removes it, so the table grows
    # for the whole session. Some SDK object lookups (ObjectClass_GetObject ->
    # get_object_by_id) and the character get-or-create idiom assume an id is
    # *absent* until vivified; a leaked object squatting that id makes a fresh
    # test see a stale/foreign object (auto-vivify returns non-None of the wrong
    # class). Clearing between tests restores per-test isolation. The counter is
    # left monotonic so ids never repeat within a run. Unguarded: a failed
    # clear would leak every object into the next test silently.
    import _dauntless_host as _ids_host
    _ids_host.ids_strong_clear()
    # implements() answers from a process-lifetime {class: {name: bool}} cache
    # (engine.core.ids._IMPLEMENTS_CACHE). Its staleness argument is "classes do
    # not gain or lose methods while the game runs" — true in production, false
    # in a test suite, where monkeypatching a CLASS method is routine. Without
    # this, the first test to ask implements() about a patched class pins that
    # answer for every LATER test in the process, order-dependently and
    # silently. clear_implements_cache() exists for exactly this.
    try:
        from engine.core.ids import clear_implements_cache
        clear_implements_cache()
    except Exception:
        pass
    # Same leak class, same key (a class): ai_driver._DISPATCH_BY_TYPE caches
    # the resolved AI handler per (foreign, since Stage 5a Task 6a) node type
    # for the whole process. AI test modules install a stand-in handler for
    # their own node class; one surviving into an unrelated later test
    # silently replaces the driver's dispatch. Production repopulates it
    # lazily on the next visit, so clearing costs one isinstance chain per
    # node type. The native walk's per-type handler-kind cache (spec R9) holds
    # a strong reference to every node type it has seen, a test's own
    # classes included (5a spec R9): cleared beside it.
    try:
        from engine.appc import ai_driver as _ai_driver
        _ai_driver._DISPATCH_BY_TYPE.clear()
    except Exception:
        pass
    try:
        import _dauntless_host as _h_kind
        if hasattr(_h_kind, "aitree_kind_cache_clear"):
            _h_kind.aitree_kind_cache_clear()
    except ImportError:
        pass
    # Every TEST-ONLY seam (an observer, a stand-in body, the fault seam, a
    # forced flag, a scripted stream) went off above, with the in-flight
    # tables: tests/helpers/in_flight.py TEST_SEAMS / HELPER_SEAMS, through
    # IN_FLIGHT_RESETS' clear_test_seams (checkpoint A sweep A8b END-1a;
    # Rulings CPA-3 D4, CPA-8 OD8; tests/unit/test_seam_clear_drift.py).
    # Pending timers on the game-time and wall-clock timer managers. A test that
    # loads a mission and plays a TGSequence (e.g. E1M2's ScanComplete dialogue,
    # which schedules deferred EnableScanMenu / clear-flag actions) leaves live
    # timers in g_kTimerManager. The next test that advances time (tick) fires
    # them against now-reset singletons — e.g. a leaked EnableScanMenu hits a
    # rebuilt TacticalControlWindow whose FindMenu returns None. Nothing should
    # inherit a prior test's pending timers; tests set up and pump their own
    # within one test, so clearing between tests is safe.
    #
    # The clock itself (`_time`) leaks the same way: a test that advances
    # g_kTimerManager directly (e.g. test_particles_death_probe.py's
    # `_advance_game_time`, which ticks it 5.1s of real game time) never
    # resets it, so App.g_kUtopiaModule.GetGameTime() -- which reads this
    # same `_time` -- stays pinned at that stale value for every later test in
    # the process. A caller with no explicit "now" (e.g.
    # sensor_contacts.schedule_scan's `now_gt=None` -> `_now()`) silently
    # schedules against that polluted clock instead of a fresh one, which is
    # why dozens of individual tests hand-reset `_time = 0.0` in their own
    # setup/teardown already -- this makes that the default instead of an
    # opt-in each test has to remember.
    for _mgr_name in ("g_kTimerManager", "g_kRealtimeTimerManager"):
        try:
            _mgr = getattr(App, _mgr_name, None)
            if _mgr is not None and hasattr(_mgr, "_timers"):
                _mgr._timers.clear()
            if _mgr is not None and hasattr(_mgr, "_time"):
                _mgr._time = 0.0
        except Exception:
            pass
    # TimeSliceProcess scheduler: TimeSliceProcess.__init__ now self-registers
    # with g_kAIManager (mirrors real Appc's C++ ctor). SDK module globals hold
    # some processes STRONGLY for the interpreter's lifetime -- e.g.
    # Bridge/HelmMenuHandlers.py:269 g_pCollisionCheckProcess and
    # Bridge/PowerDisplay.py:328 g_pPowerRefreshProcess -- so once any test
    # builds the helm menu or power display, those processes stay registered
    # and fire on every later GameLoop.tick() in the session. The manager
    # itself only holds weak refs, so clearing its process list here is safe:
    # any process a test still needs re-adds itself (or was never dropped by
    # the SDK module, in which case it's the leak we're clearing).
    try:
        App.g_kAIManager.clear()
    except Exception:
        pass
    # Skip-candidate registry tracks actions whose deferred-completion timers
    # live in the managers just cleared above; drop it in lockstep so a leaked
    # action can't be "skipped" (Completed against reset singletons) later.
    try:
        from engine.appc import actions as _appc_actions
        _appc_actions.reset_deferred_playing()
        _appc_actions.reset_launched_sequences()
    except Exception:
        pass
    # UI singletons rebuilt per bridge load.
    try:
        from engine.sdk_ui.widgets import ship_display
        ship_display._reset_for_bridge_teardown()
    except Exception:
        pass
    try:
        from engine.appc.windows import TacticalControlWindow
        TacticalControlWindow._instance = None
    except Exception:
        pass
    try:
        from engine.appc.target_menu import _reset_target_menu_singleton
        _reset_target_menu_singleton()
    except Exception:
        pass
    try:
        from engine.appc.tg_ui import st_widgets
        st_widgets._reset_module_state()
    except Exception:
        pass
    try:
        from engine.appc.tg_ui.eng_power import _reset_eng_power_singletons
        _reset_eng_power_singletons()
    except Exception:
        pass
    try:
        from engine.appc.tg_ui import eng_power as _eng_power
        _eng_power.set_engineering_open_check(None)
    except Exception:
        pass
    # Warp module hooks: host_loop.run() installs realize/teardown/VFX closures
    # on the warp module globals and never clears them. A later warp test then
    # picks up the host loop's leaked _vfx_enabled() and takes the flythrough
    # path (warp.py:485) instead of the direct spine, so the source set is never
    # terminated synchronously (test_warp_end_to_end "GetSet('Src') is not None").
    # Reset to the un-hooked default; tests that need hooks install their own.
    try:
        from engine.appc import warp
        warp.configure_warp_hooks(realize=None, teardown=None, current_player=None)
        warp.configure_warp_vfx(start=None, stop=None, enabled=None, vantage_of=None)
    except Exception:
        pass
    # run() installs a weapons-panel hook closing over the HUD registry.
    try:
        from engine.appc import weapon_config
        weapon_config.on_change = None
    except Exception:
        pass
    # TGPoint3_GetRandomUnitVector's seeded RNG (engine/appc/math.py): seeded
    # once per process, so without a rewind a test's draws depended on how
    # many draws every earlier test made -- the avoidance tests
    # (test_pursuers_avoid_each_other, test_avoid_cadence_still_clears)
    # flipped red whenever unrelated new code changed the draw count.
    try:
        from engine.appc.math import reset_random_unit_vector_rng
        reset_random_unit_vector_rng()
    except Exception:
        pass
    # The presentation generator (engine/appc/presentation_rng.py): reseeded
    # at every mission load in play, so per test here, for the same reason.
    try:
        from engine.appc import presentation_rng
        presentation_rng.reset()
        # Its TEST-ONLY hooks (presrng_script, presrng_set_log) are
        # in_flight.TEST_SEAMS'.
    except Exception:
        pass
    # Defensive-cloak controller: per-ship DEFENSIVE mode set leaks between tests
    # since nothing else clears it. A ship id surviving from a prior test
    # would suppress tick_all_ai for an unrelated test's ship.
    try:
        from engine.appc.defensive_cloak import reset_defensive_cloak_state
        reset_defensive_cloak_state()
    except Exception:
        pass
    # The AI sensor gate (engine/appc/ai_sensor_gate.py) is a process-lifetime
    # CLASS patch the host bootstrap installs (host_loop.run ->
    # _bootstrap_firing_pipeline). Left on, every later headless fight's
    # SelectTarget filtered candidates through can_detect: after the native
    # combat scene audit's host run, the K1 game-loop differential's AI dropped
    # its targets at the first cloak and never fired a torpedo. Tests that
    # want the gate install it themselves.
    try:
        from engine.appc.ai_sensor_gate import uninstall_ai_sensor_gate
        uninstall_ai_sensor_gate()
    except Exception:
        pass
    # Warp-state facade: begin_flythrough registers a ship on the module
    # global _flythrough_ship and nothing else clears it. A leaked ship from
    # a prior test would make sync_flythrough act on a stale/foreign object in
    # an unrelated later test.
    try:
        from engine.appc import warp_state
        warp_state.reset()
    except Exception:
        pass
    # ContactIndex buckets ships by SetClass; sets created in one test would
    # otherwise leak into the next and make membership assertions order-dependent.
    try:
        from engine.appc import contact_index
        contact_index.reset()
    except Exception:
        pass
    # can_detect latches a per-(observer, target) broken lock so re-acquisition
    # needs a HYSTERESIS margin. Production clears it on mission swap
    # (host_loop); nothing cleared it between tests, so any test that put a
    # contact in a dense nebula left the latch set for the next one. Cleared
    # here so no test has to remember to do it itself.
    try:
        from engine.appc.sensor_detection import reset_concealment_state
        reset_concealment_state()
    except Exception:
        pass
    # Sensor dials: module-level state, so a test that steps a dial up or down
    # would otherwise leave it changed for every later test.
    try:
        from engine.appc import sensor_dials
        sensor_dials.reset()
    except Exception:
        pass
    # Running-light dials: same leak shape as the sensor dials above.
    try:
        from engine.appc import running_light_dials as _rl_dials
        _rl_dials.reset()
    except Exception:
        pass
    # Bridge AO dials: same leak shape, plus a push callback into native.
    try:
        from engine import bridge_ao_dials as _bao_dials
        _bao_dials.reset()
    except Exception:
        pass
    # Occlusion caches: per-(observer,target) and per-set major-rock lists
    # keyed on game time/tick time/bucket size, so a test that cached a
    # blocked() answer would otherwise leave it stale for the next test.
    try:
        from engine.appc import sensor_occlusion
        sensor_occlusion.reset()
        sensor_occlusion.reset_enabled()
    except Exception:
        pass
    # Unknown labels: allocator keyed by contact object identity, so a test that
    # allocates placeholders would otherwise leave them registered for every later test.
    try:
        from engine.appc import unknown_labels
        unknown_labels.reset()
    except Exception:
        pass
    # (The contact manager is reset by reset_mission_state above: the ONE
    # list the mission swap shares.)
    # Mission re-identification guards: the E5M2 Outpost first-identification
    # latch is module-level state, so a test that identifies the Outpost
    # would otherwise leave later tests' Outpost identifications silently
    # skipped.
    try:
        from engine.appc import sensor_mission_guards
        sensor_mission_guards.reset()
    except Exception:
        pass
    # Damage-geometry switches (App.DamageableObject_*Enabled): in Dauntless
    # damage is always on, but the setters are honoured so a mission can
    # suppress damage for a cutscene. Module-level state, so a test that flips
    # one flag would otherwise leak it into every later test.
    try:
        from engine.appc import damage_geometry
        damage_geometry.reset()
    except Exception:
        pass
    # THE GROUP REGISTRY (objects_native.h): every live group, which
    # ObjectGroup.broadcast_membership walks (the listed ones) to find groups
    # watching an object's name on every AddObjectToSet/RemoveObjectFromSet.
    # Every group is unlisted here (the deleted ObjectGroup._live.clear()).
    # A stale group left
    # over from a prior test (something still holding a strong ref to it)
    # can carry an SDK instance handler that dereferences
    # App.Game_GetCurrentGame() -- None once that test's Game singleton is
    # torn down -- so every LATER test's set add would run that dead
    # handler. Clearing here ensures a prior test's groups can never receive
    # membership events again.
    try:
        import _dauntless_host as _host_groups
        _host_groups.object_groups_unlist()
    except Exception:
        pass
    # Bird of Prey articulated-part snapshot: production populates the rig
    # store's "birdofprey" entry via sdk_overrides.on_sdk_module_exec, fired
    # only when a real ship goes through the SDK loader (loadspacehelper
    # .CreateShip). Every test double in the part-articulation suite sets its
    # leaf to "birdofprey" directly (tests/helpers/art_members.set_leaf) and
    # never goes through that loader, so it is seeded here.
    #
    # Seeded from a FROZEN FIXTURE (bop_fixture_rig), never from the real
    # engine/appc/hardpoint_overrides.py. That file is AUTHORED DATA -- the
    # SPV's Save button rewrites it -- and when the mechanism tests read it,
    # every legitimate authoring edit turned the gate red (marking the head
    # detachable in-game broke 8 tests, none of them about the head). The
    # real file is checked separately, for invariants only, by
    # tests/unit/test_authored_part_data.py.
    #
    # UNCONDITIONAL, every test: a membership check here let whichever test
    # ran first decide what every later test saw, including a test that loads
    # a real BoP through the SDK loader and snapshots the real file.
    #
    # Every other leaf is dropped first: the store is process-wide, one entry
    # per hardpoint file, so a leaf a previous test seeded (or a junk value
    # it wrote) would otherwise reach every later test. Test-only: the game
    # never clears it on a mission swap (articulated_part.reset's docstring
    # says why). Not swallowed: a raise here is a real break.
    from engine.appc import articulated_part as _articulated_part
    _articulated_part.reset()
    try:
        from tests.helpers import art_members as _art_members
        _art_members.set_rig("birdofprey", bop_fixture_rig())
    except Exception:
        pass
    # Bird of Prey per-part boxes: `articulation.part_boxes_for` derives
    # these from the realized model (renderer::model_parts), which needs a
    # REAL renderer instance -- something no unit test can create. This seeds
    # the attribution table's "birdofprey" boxes with the exact geometry the
    # old hand-authored PART_BOXES constant used to carry (measured off
    # BirdOfPrey.nif — see docs/superpowers/specs/
    # 2026-09-23-ship-part-articulation-design.md section 2.4), so every part
    # -attribution test still exercises the real `part_for_point` /
    # `part_boxes_for` code path, just against a pre-populated table instead
    # of a live model. Seeded only when absent: the table is process-lifetime
    # and never reset by production code (the geometry never changes).
    # Authored-point part answers (part_severance.part_for_mount) and the
    # leaf -> model handles they query are both process-lifetime too, so a
    # test's fake geometry would otherwise answer for every later test: they
    # are forgotten every test (articulation_native.h THE ATTRIBUTION TABLE).
    try:
        import _dauntless_host as _art_host
        _art_host.art_attribution_forget(models=True, mounts=True)
        if not _art_host.art_part_boxes_for("birdofprey"):
            _art_host.art_set_leaf_boxes("birdofprey", {
                "head": ((-0.1010, 0.1377, -0.0885), (0.1010, 0.9044, 0.0747)),
                "left wing": ((-1.0258, -0.6777, -0.7125), (-0.1236, 0.5344, 0.1862)),
                "left wing01": ((0.1236, -0.6777, -0.7125), (1.0258, 0.5344, 0.1862)),
                "birdofprey": ((-0.3112, -0.7044, -0.1331), (0.3137, 0.2922, 0.2125)),
            })
    except Exception:
        pass
    # Rock catalogue: the Developer Options "Catalogue Rocks" toggle and the
    # manifest read cache are both process-lifetime module globals (Task 9/10,
    # engine/rocks/catalogue.py). A test that calls set_enabled(False) or
    # seeds a fake catalogue_root would otherwise leave every later test's
    # stock-asteroid realise redirected to a fake/disabled state.
    try:
        from engine.rocks import catalogue as _rock_catalogue
        _rock_catalogue._enabled = True
        _rock_catalogue._memo.clear()
        _rock_catalogue._warned.clear()
    except Exception:
        pass
    # Planet geosphere (planet-geosphere spec §4.5): the Developer Options
    # "Geosphere Planets" toggle is a process-lifetime module global that a
    # test can flip (e.g. the planet-cache-key test) -- reset it so every
    # later test's planet realize sees the default On.
    try:
        from engine import planet_geosphere as _planet_geosphere
        _planet_geosphere._enabled = True
    except Exception:
        pass
    # Planet atmosphere (planet-atmosphere spec §3): a test that loads the
    # catalogue from a temp path would otherwise leave the memoised result,
    # causing later tests to read from that temp path instead of the real one.
    try:
        from engine.planets import atmosphere as _planet_atmosphere
        _planet_atmosphere._memo.clear()
        _planet_atmosphere._warned.clear()
        _planet_atmosphere._live.clear()
        _planet_atmosphere._overrides.clear()
    except Exception:
        pass
    # Planet surface detail (planet-surface-detail spec §7): same reset as
    # the atmosphere live registry above, for the sibling `surface` catalogue
    # entries and their own live-instance registry.
    try:
        from engine.planets import surface as _planet_surface
        _planet_surface.clear_live()
        _planet_surface._overrides.clear()
    except Exception:
        pass
    # Atmosphere dial group (planet-atmosphere spec §7): a test that sets the
    # module-level target/push functions would otherwise leave later tests'
    # dials.step() calls pointed at a stale fake.
    try:
        from engine.planets import atmosphere_dials as _atmo_dials
        _atmo_dials.set_target_fn(lambda: None)
        _atmo_dials.set_push_fn(lambda iid, a: None)
    except Exception:
        pass
    # "surface" dial group (planet-surface-detail spec §7): same reset as the
    # atmosphere dial group above, for its two extra native-binding hooks and
    # its locally-tracked budget.
    try:
        from engine.planets import surface_dials as _surface_dials
        _surface_dials.set_target_fn(lambda: None)
        _surface_dials.set_push_fn(lambda iid, s: None)
        _surface_dials.set_target_type_fn(lambda: 0)
        _surface_dials.set_type_params_fns(lambda t: {}, lambda t, p: None)
        _surface_dials.set_budget_fn(lambda cost: None)
        _surface_dials._budget = 65536 * 8
    except Exception:
        pass
    # Planet atmosphere dev toggle (planet-atmosphere spec §4): the Developer
    # Options "Planet Atmospheres" toggle is a process-lifetime module global
    # a test can flip -- reset it so every later test's planet realize sees
    # the default On.
    try:
        from engine import planet_atmosphere as _planet_atmosphere_toggle
        _planet_atmosphere_toggle._enabled = True
    except Exception:
        pass
    # Planet surface detail dev toggle (planet-surface-detail spec §7): same
    # reset as the atmosphere toggle above, for its own module global.
    try:
        from engine import planet_surface as _planet_surface_toggle
        _planet_surface_toggle._enabled = True
    except Exception:
        pass
    # Dev dial groups (minor-rocks spec §5): a test that registers a group
    # would otherwise leave every later test's / L O acting on it.
    try:
        import engine.dev_dial_groups as _ddg
        _ddg.reset()
    except Exception:
        pass
    try:
        from engine.rocks import minor_dials as _md
        _md.reset()
    except Exception:
        pass
    try:
        from engine.rocks import far_dials as _fd
        _fd.reset()
    except Exception:
        pass
    # far-tier density warnings (engine/rocks/density.py): one-shot "[far]"
    # prints are deduped per (system[, kind]) -- clear so a test asserting
    # on a fresh warning isn't silenced by an earlier test's own dedup set.
    try:
        from engine.rocks import density as _density
        _density._warned_truncate.clear()
        _density._warned_no_match.clear()
    except Exception:
        pass
    # Minor-cloud registry (engine/rocks/minors.py): held ids, free clouds and
    # the fragment memo would otherwise carry one test's clouds into the next.
    try:
        _mn = sys.modules.get("engine.rocks.minors")
        if _mn is not None:
            _mn.reset(None)
    except Exception:
        pass
    # Far-tier registry (engine/rocks/far_tier.py): noted rock models and
    # the push memos would otherwise make the next test's first reconcile
    # skip pushes it expects.
    try:
        _ft = sys.modules.get("engine.rocks.far_tier")
        if _ft is not None:
            _ft.reset(None)
    except Exception:
        pass
    # Fly-through response token buckets (engine/rocks/minor_contact.py):
    # a test that drives the rate limiter would otherwise leave partially
    # spent buckets for the next test's own rate-limit assertions.
    try:
        _mc = sys.modules.get("engine.rocks.minor_contact")
        if _mc is not None:
            _mc.reset()
    except Exception:
        pass
    # TransformStore is deliberately NOT reset here. On the native backend
    # `_reset_store_for_tests()` only drops the Python wrapper object — the
    # C++ `dauntless::transform_store()` singleton and every slot it holds
    # survive the process regardless, so the reset bought nothing. On the
    # Python backend it was actively harmful: `ObjectClass.__init__`
    # (engine/appc/objects.py) captured `_store` once for its finalizer (pre-Stage 7e; now the native base + drain) while
    # every accessor calls `get_store()` fresh, so any object that outlived a
    # reset would raise StaleHandleError the next time it was read. The real
    # fix is the rule the conformance suite already states and follows:
    # every test that allocates a transform handle must free it.
    # Legacy FX API surface (spec 2026-10-16): global glow/specular flags and
    # per-object glow disables.
    try:
        from engine.appc import glow_maps as _glow_maps
        _glow_maps.reset()
    except Exception:
        pass
    try:
        from engine.compat import claimed as _claimed
        _claimed.reset()
    except Exception:
        pass
    try:
        from engine.planets import atmosphere as _atmo_req
        _atmo_req.clear_requested()
    except Exception:
        pass
    try:
        from engine import sprites as _sprites
        _sprites.reset()
        from engine.appc import texture_anim as _texture_anim
        _texture_anim.reset()
    except Exception:
        pass


def bop_fixture_rig():
    """The Bird of Prey rig the mechanism tests run against.

    A frozen copy of the numbers migrated out of the retired _RIGS /
    DETACHABLE dicts: two wings, mirrored anchors and swing signs, warp and
    yellow seeded to the cruise pose, red left unset (the NIF pose), both
    shearing at 20%. Authored through the POSE surface (anchor + per-state
    poses, spec 2026-09-25): each pose is the old hinge -- about the Y axis
    through the anchor, +/-45 degrees -- built by `part_pose.hinge_pose` and
    emitted through `SetStatePose`, so the rig is geometrically the one the
    legacy hinge calls described. Deliberately NOT read from
    hardpoint_overrides.py -- see the seeding comment in
    _reset_leakable_engine_globals. Change it only when a mechanism test
    needs a different shape, never to track what someone authored.
    """
    from engine.appc import part_pose
    from engine.appc.articulated_part import ArticulatedPartProperty
    rig = []
    for name, x, angle in (("left wing", -0.16, 45.0),
                           ("left wing01", 0.16, -45.0)):
        p = ArticulatedPartProperty(name)
        anchor = (x, 0.0, 0.05)
        p.SetAnchor(*anchor)
        pose6 = part_pose.pose_to6(
            part_pose.hinge_pose(anchor, (0.0, 1.0, 0.0), angle))
        for state in ("cruise", "yellow", "warp"):
            p.SetStatePose(state, *pose6)
        p.SetBreakFraction(0.20)
        rig.append(p)
    return tuple(rig)


_SETS_AT_SETUP = []
_SNAPSHOT_TAKEN = [False]  # this test's setup snapshot ran
_SET_EPOCH = [None]       # the proximity epoch after the last reset


def _set_epoch():
    import _dauntless_host
    return _dauntless_host.proximity_epoch()


def _snapshot_sets():
    """The sets present at the test's setup (see THE SETS A TEST MADE):
    held, so an id cannot be reused by a set the test makes."""
    import App as _App
    _SETS_AT_SETUP[:] = list(_App.g_kSetManager._sets.values())
    _SNAPSHOT_TAKEN[0] = True


def _drop_the_test_s_sets():
    """Delete every set the test made (THE SETS A TEST MADE) through the
    engine's own set delete (SetManager.delete_sets, the mission load's
    DeleteAllSets path: its objects are released and their AI trees torn
    down, so the SDK's module tables let go of them). True when a set dict
    was written since the last reset: objects may be garbage. With no
    snapshot this test (a setup error before it ran), nothing is dropped:
    every set would look like the test's own."""
    import App as _App
    kept = _SETS_AT_SETUP[:]
    del _SETS_AT_SETUP[:]
    taken = _SNAPSHOT_TAKEN[0]
    _SNAPSHOT_TAKEN[0] = False
    manager = _App.g_kSetManager
    mine = [(name, s) for name, s in list(manager._sets.items())
            if not any(s is k for k in kept)]
    changed = _set_epoch() != _SET_EPOCH[0]
    if not taken:
        return changed
    if mine:
        manager.delete_sets([name for name, _s in mine], spare_in_transit=False)
        changed = True
    return changed


@pytest.fixture(autouse=True)
def _isolate_engine_globals():
    moved = _set_epoch() != _SET_EPOCH[0]   # a module fixture's teardown
    _reset_leakable_engine_globals()
    if moved:
        gc.collect()
    _SET_EPOCH[0] = _set_epoch()
    _snapshot_sets()
    yield


# ── Fail the test that mutates an engine class and leaves it changed ─────────
#
# A bare `ShipClass.GetRadius = lambda ...` in a test outlives it and breaks
# unrelated files far later in the run (2026-11-01: ~190 native-combat
# failures an hour after the two polluting tests). This compares every engine
# class's own methods/descriptors across the test's window and FAILS that test
# (reported as an ERROR in teardown) naming class and attribute, after
# restoring the original so one polluter does not cascade. Defined after
# _isolate_engine_globals so the reset's own changes are part of the baseline;
# being a root-conftest autouse fixture it is set up before monkeypatch and the
# test's own fixtures and so torn down AFTER they have undone their changes
# (pinned by tests/unit/test_engine_class_guard.py). Plain data attributes are
# ignored. Escape hatch for a test that deliberately leaves a change:
# @pytest.mark.mutates_engine_classes (none today).
from tests.helpers.engine_class_guard import (  # noqa: E402
    EngineClassGuard as _EngineClassGuard,
    fail_on_mutations as _fail_on_mutations,
)

_ENGINE_CLASS_GUARD = _EngineClassGuard()


@pytest.fixture(autouse=True)
def _guard_engine_classes(request):
    _ENGINE_CLASS_GUARD.sync()
    yield
    changed_sets = _drop_the_test_s_sets()
    if request.node.get_closest_marker("mutates_engine_classes") is None:
        # The engine's own boot hooks (ai_sensor_gate wraps
        # ObjectGroup.GetActiveObjectTupleInSet, ...) are uninstalled by the
        # reset, which otherwise only runs at the NEXT test's setup: run it
        # now, so only a change the reset does not undo counts as a leak.
        _reset_leakable_engine_globals()
        if changed_sets:
            gc.collect()
        _SET_EPOCH[0] = _set_epoch()
        _fail_on_mutations(_ENGINE_CLASS_GUARD.check())
    # (A `mutates_engine_classes` test runs no reset here, so its objects
    # are still pinned by the registries: the epoch is NOT stamped, and the
    # next setup collects after ITS reset -- 20-Xa review Y m-5 / X m-4.)


# ── Fail the test whose native call swallowed a row-growth failure ───────────
#
# tests/helpers/row_growth.py moves a mirror row from inside a callout, and
# the native code under test often swallows what the callout raises (a
# GetObjID, a __del__, a display hook): the helper's own AssertionError then
# shows up only as "moved False", or not at all. The helper keeps each
# failure; one no test took fails that test here, with its reason (fix slice
# D1, Ruling CPA-62). Only when a test has imported the helper.
@pytest.fixture(autouse=True)
def _no_swallowed_row_growth_failure():
    helper = sys.modules.get("tests.helpers.row_growth")
    if helper is not None:
        helper.take_failures()      # a failed test's own are not the next's
    yield
    helper = sys.modules.get("tests.helpers.row_growth")
    if helper is not None:
        helper.check_no_swallowed_failure()


@pytest.fixture(scope="session", autouse=True)
def _silence_undefined_event_summary_atexit():
    """The undefined-event-type summary prints from an atexit hook, which fires
    AFTER the last test -- so the per-test reset (which runs before each test)
    cannot clear what the final test registered. Clear it at session teardown
    so a pytest run does not end with a block naming ET_* names the hardening
    tests defined as undefined on purpose."""
    yield
    try:
        from engine.appc import events as _events
        _events._undefined_event_types.clear()
    except Exception:
        pass


@pytest.fixture
def fake_bc_install(tmp_path):
    """A minimal BC game install: only the markers engine.paths validates
    (the data folders and the scripts folder's MissionLib.pyc, empty).

    Deliberately omits stbc.exe, which is never loaded. It does NOT pass
    the stock-scripts install check (engine.stock_scripts.check_install):
    paths validation is markers only.

    Returns the game root, under tmp_path/"install" so a test can pass its
    parent to reproduce the commonest mistake.
    """
    install = tmp_path / "install"
    game = install / "game"   # paths-guard: fixture builds a fake install tree
    for rel in ("data", "data/Models", "data/Textures", "data/Icons", "scripts"):
        (game / rel).mkdir(parents=True, exist_ok=True)
    (game / "scripts" / "MissionLib.pyc").write_bytes(b"")
    return game
