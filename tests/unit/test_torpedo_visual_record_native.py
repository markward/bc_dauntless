"""THE VISUAL RECORD, natively (native/src/host/torpedoes_native.cc; C
runtime phase 2, T20 slice 20-I2a, Ruling T20-9 I2-3): the C record against
the frozen Python it replaced (its answers recorded in
tests/fixtures/torpedo_visual_vectors.json.gz, tests/helpers/
answer_stream.py; the copy, tests/helpers/oracle_torpedo_visual.py, deleted
by hygiene slice 2.11), the values and the order of every read
(CC-5), and the bare torpedo's record.
The render goldens and the feed differential (tests/host/
test_native_torpedo_feed.py) pin what the feed draws from it."""
import types

import pytest

try:
    import _dauntless_host as _h
except ImportError:                               # pragma: no cover
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "test_torpedo_visual_record"),
    reason="needs the native host module with the C visual record")

from tests.helpers import answer_stream as ans  # noqa: E402

from tests.helpers import contract_vectors as _cv

# Renamed tests replay the cases stored under their old names (no
# re-record).
_cv.replays_old_names({
    "test_torpedo_visual_record_native.py::"
    "test_the_c_record_is_the_recorded_one":
        "test_torpedo_visual_record_native.py::"
        "test_the_c_record_is_the_frozen_python",
    "test_torpedo_visual_record_native.py::"
    "test_the_reads_are_made_in_the_recorded_order":
        "test_torpedo_visual_record_native.py::"
        "test_the_reads_are_made_in_the_python_order",
})


@pytest.fixture(autouse=True)
def _answers(request):
    """The frozen record's recorded answers, one stream per test."""
    yield from ans.stream(request, "torpedo_visual", "visual")


def _norm(v):
    """A value with every float by hex and its type kept (a tuple's items
    each)."""
    if isinstance(v, tuple):
        return tuple(_norm(x) for x in v)
    if type(v) is float:
        return ("float", v.hex())
    return (type(v).__name__, v)


class _Color:
    """A colour with the getter spelling only (the r/g/b/a set fails)."""

    def __init__(self, r, g, b, a):
        self._v = (r, g, b, a)

    def GetRed(self):
        return self._v[0]

    def GetGreen(self):
        return self._v[1]

    def GetBlue(self):
        return self._v[2]

    def GetAlpha(self):
        return self._v[3]


class _BadFloat:
    """r/g/b/a readable, but `a` is no float: the getter set is next."""
    r, g, b, a = 0.25, 0.5, 0.75, "no float"

    def GetRed(self):
        return 0.1

    def GetGreen(self):
        return 0.2

    def GetBlue(self):
        return 0.3

    def GetAlpha(self):
        return 0.4


class _Neither:
    """Neither set reads: white."""
    r = 1


def _torp(**over):
    import App
    base = dict(
        _core_texture="data/Textures/Tactical/TorpedoCore.tga",
        _glow_texture="", _flares_texture="data/x.tga",
        _core_color=App.TGColorA(1.0, 0.5, 0.25, 1.0), _glow_color=None,
        _flares_color=_Color(0.9, 0.8, 0.7, 0.6),
        _shell_color=_BadFloat(), _bolt_core_color=_Neither(),
        _core_size_a=0.2, _core_size_b=1, _glow_size_a=3.0, _glow_size_b=4.5,
        _glow_size_c=0.75, _num_flares=4, _flares_size_a=0.4,
        _flares_size_b=0.8, _is_disruptor=[1], _bolt_length=2,
        _bolt_width=0.125)
    base.update(over)
    return types.SimpleNamespace(**base)


_SHAPES = {
    "mixed": {},
    "max_tie_keeps_the_first": {"_glow_size_a": 1, "_glow_size_b": 1.0},
    "max_takes_the_greater_second": {"_glow_size_a": 1, "_glow_size_b": 2.5},
    "all_none": {"_core_color": None, "_flares_color": None,
                 "_shell_color": None, "_bolt_core_color": None},
    "falsy_textures": {"_core_texture": None, "_flares_texture": 0},
    "big_flares": {"_num_flares": 2 ** 70},
    "not_disruptor": {"_is_disruptor": ()},
}


@pytest.mark.parametrize("shape", sorted(_SHAPES))
def test_the_c_record_is_the_recorded_one(shape):
    t = _torp(**_SHAPES[shape])
    ans.hold("the record", _norm(_h.test_torpedo_visual_record(t)))


class _Logged:
    """Every attribute read logged, in order, into `log` (shared with the
    texture spy); the attribute named `raise_at` raises `exc`."""

    def __init__(self, log, values, raise_at=None, exc=None):
        object.__setattr__(self, "_log", log)
        object.__setattr__(self, "_values", values)
        object.__setattr__(self, "_raise_at", raise_at)
        object.__setattr__(self, "_exc", exc)

    def __getattr__(self, name):
        self._log.append(("read", name))
        if name == self._raise_at:
            raise self._exc
        return self._values[name]


def _run(fn, t):
    try:
        return ("ok", _norm(fn(t)))
    except BaseException as e:      # noqa: BLE001 - compared, not handled
        return ("raised", type(e).__name__)


@pytest.mark.parametrize("raise_at", [
    None, "_core_texture", "_flares_texture", "_glow_color", "_num_flares",
    "_is_disruptor", "_bolt_width", "_glow_size_b"])
def test_the_reads_are_made_in_the_recorded_order(raise_at, monkeypatch):
    """CC-5: each attribute is read where the Python read it -- the
    textures (each resolved by name, engine.paths.game_asset, before the
    next read), the colours (each colour's own reads in their set's order),
    the sizes, then the glow sizes again for max() -- and a read that
    raises stops the record there."""
    from engine import paths
    values = dict(vars(_torp()))

    def side(fn):
        log = []
        values["_core_color"] = _Logged(log, {"r": 1.0, "g": 0.5,
                                              "b": 0.25, "a": 1.0})
        real = paths.game_asset
        monkeypatch.setattr(paths, "game_asset",
                            lambda p, _l=log, _r=real: (_l.append(("asset", p)),
                                                        _r(p))[1])
        t = _Logged(log, values, raise_at, AttributeError("planted"))
        try:
            return (_run(fn, t), log)
        finally:
            monkeypatch.setattr(paths, "game_asset", real)
    got = side(_h.test_torpedo_visual_record)
    ans.hold("the reads", got)
    assert got[1], "nothing was read"


def test_a_base_exception_in_a_colour_read_is_not_swallowed():
    class Interrupting:
        @property
        def r(self):
            raise KeyboardInterrupt

    t = _torp(_glow_color=Interrupting())
    with pytest.raises(KeyboardInterrupt):
        _h.test_torpedo_visual_record(t)


def test_the_bare_torpedos_record_is_one_held_tuple():
    from engine.appc.projectiles import Torpedo
    default = _h.torpedo_default_visual()
    ans.hold("the default", _norm(default))
    assert _h.torpedo_default_visual() is default
    t = Torpedo()
    assert t.__dict__["_vis_native"] is default
    ans.hold("the bare record", _norm(_h.test_torpedo_visual_record(t)))
    assert _norm(_h.test_torpedo_visual_record(t)) == _norm(default)


def test_a_record_read_that_raises_a_base_exception_propagates(monkeypatch):
    """torpedo_visual_changed's `except Exception: pass`: a BaseException
    leaves Create*Model, the old record already popped."""
    from engine import paths
    from engine.appc.projectiles import Torpedo

    def interrupt(path):
        raise KeyboardInterrupt
    t = Torpedo()
    assert "_vis_native" in t.__dict__
    monkeypatch.setattr(paths, "game_asset", interrupt)
    with pytest.raises(KeyboardInterrupt):
        t.CreateTorpedoModel("a.tga", None, 1, 2, "b.tga", None, 7, 5, 1,
                             "c.tga", None, 2, 0.5, 0.25)
    assert "_vis_native" not in t.__dict__
