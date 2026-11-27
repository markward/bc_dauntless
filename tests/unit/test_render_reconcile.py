"""The native reconcile diff (native App layer Stage 11+12 Task D3; spec
docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §7.2 D3,
ruling 12).

``host_loop._reconcile_runtime_instances``'s viewed-frame branch asks
``_h.render_reconcile(view, player, centre, realize)`` for its diff: per set
of the viewed or the player's frame, in ``g_kSetManager._sets`` order, the
set's ships in ``_objects`` order; the scope decision (the draw distance and
its hysteresis, from the SIM pose); the realize list of each set handed to
``realize`` (Python's unchanged ``realize_set_objects``) at the point the
deleted walk realized it, the scope-bit flips applied natively after it; and
the teardown list (the roster's ships in no kept set) returned in roster
order. Steady state: no realize, an empty list.

R1 (``tests/unit/test_render_half_vectors.py``) is the contract; these pin
the rules one at a time.
"""
import pytest

import _dauntless_host as _h
from tests.helpers import once_log

import App  # noqa: F401  (loads the engine shim)
from engine.appc.sets import SetClass_Create
from engine.systems import render_scope

L = render_scope.SHIP_DRAW_DISTANCE_GU


class _Renderer:
    """The realize / teardown surface, with REAL (model-0) native render
    instances so the interpolation buffer can track them."""

    def __init__(self):
        self.made = []
        self.destroyed = []

    def load_model(self, path, *a, **k):
        return 7

    def model_aabb(self, h):
        return ((0.0, 0.0, 0.0), (1.0, 1.0, 1.0))

    def model_bounds(self, h):
        return []

    def create_instance(self, h):
        iid = _h.create_instance(0)
        self.made.append(iid)
        return iid

    def destroy_instance(self, iid):
        self.destroyed.append(iid)
        _h.render_feed_forget(iid)
        _h.destroy_instance(iid)

    def __getattr__(self, name):
        if name.startswith(("set_", "prefetch_", "prewarm_")):
            return lambda *a: None
        raise AttributeError(name)


@pytest.fixture
def hl(monkeypatch):
    from engine import host_loop
    from engine.core.game import _set_current_game
    monkeypatch.setattr(host_loop, "_ship_nif_path",
                        lambda ship, **k: "fake.nif")
    App.g_kSetManager.DeleteAllSets()
    App.g_kSetManager.ClearRenderedSet()
    host_loop._note_camera_eye(None)
    _set_current_game(None)
    yield host_loop
    _set_current_game(None)
    host_loop._note_camera_eye(None)
    App.g_kSetManager.ClearRenderedSet()
    App.g_kSetManager.DeleteAllSets()


@pytest.fixture
def session(hl):
    r = _Renderer()
    sess = hl.MissionSession(mission_name="t")
    yield sess, r
    sess.teardown(r)


def _make_set(name):
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, name)
    return s


def _add_ship(s, name, pos=(0.0, 0.0, 0.0)):
    ship = App.ShipClass_Create()
    ship.SetName(name)
    ship.SetTranslateXYZ(*pos)
    s.AddObjectToSet(ship, name)
    return ship


def _set_player(ship):
    from engine.core.game import Game, _set_current_game
    game = Game()
    game.SetPlayer(ship)
    _set_current_game(game)


def _hidden(sess, ship):
    return sess.ship_instances[ship] in sess.scope_hidden


def test_steady_state_returns_empty_lists(hl, session):
    sess, r = session
    s = _make_set("S")
    App.g_kSetManager.MakeRenderedSet("S")
    p = _add_ship(s, "Player")
    _add_ship(s, "Alpha", (100.0, 0.0, 0.0))
    _add_ship(s, "Far", (2.0 * L, 0.0, 0.0))          # never realized
    _set_player(p)
    hl._reconcile_runtime_instances(sess, r)
    assert len(sess.ship_instances) == 2
    before = dict(sess.ship_instances)

    realized = []
    for _ in range(3):
        out = _h.render_reconcile(s, p, (0.0, 0.0, 0.0),
                                  lambda *a: realized.append(a))
        assert out == []
    assert realized == []
    assert dict(sess.ship_instances) == before
    assert sess.scope_hidden == frozenset()


def test_hysteresis_band(hl, session):
    """Shown at 1.05x the limit stays shown; hidden at 1.05x stays hidden;
    past 1.1x a shown ship hides, inside 1x a hidden one shows."""
    sess, r = session
    s = _make_set("S")
    App.g_kSetManager.MakeRenderedSet("S")
    p = _add_ship(s, "Player")
    shown = _add_ship(s, "Shown", (0.5 * L, 0.0, 0.0))
    hidden = _add_ship(s, "Hidden", (0.0, 0.5 * L, 0.0))
    _set_player(p)
    hl._reconcile_runtime_instances(sess, r)
    assert not _hidden(sess, shown) and not _hidden(sess, hidden)

    hidden.SetTranslateXYZ(0.0, 1.2 * L, 0.0)
    hl._reconcile_runtime_instances(sess, r)
    assert _hidden(sess, hidden)

    shown.SetTranslateXYZ(1.05 * L, 0.0, 0.0)
    hidden.SetTranslateXYZ(0.0, 1.05 * L, 0.0)
    hl._reconcile_runtime_instances(sess, r)
    assert not _hidden(sess, shown)
    assert _hidden(sess, hidden)

    shown.SetTranslateXYZ(1.11 * L, 0.0, 0.0)
    hidden.SetTranslateXYZ(0.0, 0.99 * L, 0.0)
    hl._reconcile_runtime_instances(sess, r)
    assert _hidden(sess, shown)
    assert not _hidden(sess, hidden)
    # Hidden, never destroyed.
    assert r.destroyed == []


def test_player_off_frame_realized_hidden(hl, session):
    """A cutscene views another frame: the player (unrealized) is realized
    and hidden in the same reconcile; its frame's other ships are not
    realized; the viewed set's ship is realized with no decision (no
    centre: no eye, the player in another frame)."""
    sess, r = session
    main = _make_set("Main")
    cut = _make_set("Cut")
    p = _add_ship(main, "Player")
    wing = _add_ship(main, "Wing", (50.0, 0.0, 0.0))
    extra = _add_ship(cut, "Extra", (5.0, 0.0, 0.0))
    _set_player(p)
    App.g_kSetManager.MakeRenderedSet("Cut")

    hl._reconcile_runtime_instances(sess, r)

    assert p in sess.ship_instances and _hidden(sess, p)
    assert wing not in sess.ship_instances
    assert extra in sess.ship_instances and not _hidden(sess, extra)


def test_no_centre_realizes_viewed_set_only(hl, session):
    """No player and no eye: no visibility decision; only the viewed set's
    own ships are realized, never a sibling region's (same frame)."""
    from tests.helpers.mapped_regions import load_region
    sess, r = session
    ona1 = load_region("Ona", "Ona1")
    ona2 = load_region("Ona", "Ona2")
    local = _add_ship(ona1, "Local", (60.0, 0.0, 0.0))
    sibling = _add_ship(ona2, "Sibling", (0.0, 0.0, 0.0))
    App.g_kSetManager.MakeRenderedSet(ona1.GetName())

    hl._reconcile_runtime_instances(sess, r)

    assert local in sess.ship_instances and not _hidden(sess, local)
    assert sibling not in sess.ship_instances


def test_sim_pose_not_drawn_pose(hl, session):
    """The scope reads the SIM pose (GetWorldLocation, the transform
    store), never the drawn pose the interpolation buffer composes."""
    from engine.core.native_transform_buffer import NativeTransformBuffer
    sess, r = session
    s = _make_set("S")
    App.g_kSetManager.MakeRenderedSet("S")
    p = _add_ship(s, "Player")
    out = _add_ship(s, "Out", (0.5 * L, 0.0, 0.0))
    back = _add_ship(s, "Back", (0.0, 0.5 * L, 0.0))
    _set_player(p)
    hl._reconcile_runtime_instances(sess, r)
    xbuf = NativeTransformBuffer()
    out_iid, back_iid = sess.ship_instances[out], sess.ship_instances[back]
    xbuf.track(out_iid, compose=True)
    xbuf.track(back_iid, compose=True)

    # `Back` hidden at 2x the limit, captured there.
    back.SetTranslateXYZ(0.0, 2.0 * L, 0.0)
    hl._reconcile_runtime_instances(sess, r)
    assert _hidden(sess, back)
    xbuf.capture()

    # The sim moves; the drawn pose (no capture) does not.
    out.SetTranslateXYZ(2.0 * L, 0.0, 0.0)
    back.SetTranslateXYZ(0.0, 0.5 * L, 0.0)
    assert xbuf.sample(out_iid, 1.0)[0].x == 0.5 * L
    assert xbuf.sample(back_iid, 1.0)[0].y == 2.0 * L

    hl._reconcile_runtime_instances(sess, r)
    assert _hidden(sess, out)
    assert not _hidden(sess, back)
    for iid in (out_iid, back_iid):
        xbuf.untrack(iid)


def test_render_reconcile_realize_before_capture(monkeypatch):
    """Review Focus 1: a ship realized this frame is tracked and drawn this
    frame. Through the render half's frame driver (the production order,
    tests/unit/test_contract_frame_drivers.py): every realize of the frame
    (create_instance) precedes the frame-end capture; the player realized
    this frame is tracked before it; every ship realized this frame ends
    the frame tracked, with a drawn pose (its sim pose)."""
    from engine import host_loop as hl
    from engine.core import native_transform_buffer as ntb
    from tests.helpers import render_half_scenes as scenes

    events = []
    real_capture = ntb.NativeTransformBuffer.capture
    real_track = ntb.NativeTransformBuffer.track
    real_note = ntb.NativeTransformBuffer.note_tracked
    real_create = scenes.Renderer.create_instance
    real_reconcile = hl._reconcile_runtime_instances

    def capture(self):
        events.append(("capture",))
        return real_capture(self)

    def track(self, iid, compose):
        events.append(("track", iid))
        return real_track(self, iid, compose)

    def note_tracked(self, iids):
        iids = list(iids)
        for iid in iids:
            events.append(("track", iid))
        return real_note(self, iids)

    def create_instance(self, h):
        iid = real_create(self, h)
        events.append(("create", iid))
        return iid

    def reconcile(*a, **k):
        events.append(("frame",))
        return real_reconcile(*a, **k)

    monkeypatch.setattr(ntb.NativeTransformBuffer, "capture", capture)
    monkeypatch.setattr(ntb.NativeTransformBuffer, "track", track)
    monkeypatch.setattr(ntb.NativeTransformBuffer, "note_tracked",
                        note_tracked)
    monkeypatch.setattr(scenes.Renderer, "create_instance", create_instance)
    monkeypatch.setattr(hl, "_reconcile_runtime_instances", reconcile)

    held = {}

    def build(w):
        s = scenes.make_set("Order")
        App.g_kSetManager.MakeRenderedSet("Order")
        p = scenes.add_ship(w, s, "Player", (0.0, 0.0, 0.0))
        scenes.set_player(w, p)
        scenes.add_ship(w, s, "Alpha", (30.0, 0.0, 0.0))
        held["w"] = w

        def beat(w, f):
            if f == 2:
                nxt = scenes.add_ship(w, s, "Next", (0.0, 10.0, 0.0))
                scenes.set_player(w, nxt)
                held["next"] = nxt
                held["gamma"] = scenes.add_ship(w, s, "Gamma",
                                                (0.0, 60.0, 0.0))
        return beat

    rows = scenes.run(monkeypatch, (build, 4))[1:]
    w = held["w"]

    starts = [i for i, e in enumerate(events) if e == ("frame",)]
    assert len(starts) == 4
    for f in range(4):
        end = starts[f + 1] if f + 1 < len(starts) else len(events)
        frame = events[starts[f]:end]
        creates = [i for i, e in enumerate(frame) if e[0] == "create"]
        cap = frame.index(("capture",))
        assert all(i < cap for i in creates), (f, frame)
        if f in (0, 2):
            assert creates, (f, frame)
        if f == 2:
            made = {e[1] for e in frame if e[0] == "create"}
            assert len(made) == 2
            tracked = [e[1] for e in frame if e[0] == "track"]
            assert set(tracked) >= made, (frame, made)
            # The new player: tracked before the capture.
            nxt = rows[f]["roster"]
            labels = dict((lab, iid) for lab, iid in nxt)
            next_lab = w.labels.get(held["next"])
            next_iid = [i for i in made if w.iid(i) == labels[next_lab]]
            assert len(next_iid) == 1
            first = next(i for i, e in enumerate(frame)
                         if e == ("track", next_iid[0]))
            assert first < cap
            # Drawn this frame: a drawn pose, at its sim pose.
            poses = {lab: (drawn, sim)
                     for lab, drawn, sim in rows[f]["native"]["poses"]}
            for iid in made:
                drawn, sim = poses[w.iid(iid)]
                assert drawn is not None and drawn == sim


def test_the_viewed_branch_asks_the_native_diff(hl, session, monkeypatch):
    """The viewed-frame branch is one native call a frame (the deleted
    Python walk made the decisions); its realize callback runs Python's
    realize_set_objects. The no-view branch never calls it."""
    sess, r = session
    s = _make_set("S")
    App.g_kSetManager.MakeRenderedSet("S")
    p = _add_ship(s, "Player")
    _set_player(p)
    calls = []
    real = _h.render_reconcile

    def spy(*a):
        calls.append(a[:3])
        return real(*a)
    monkeypatch.setattr(_h, "render_reconcile", spy)
    hl._reconcile_runtime_instances(sess, r)
    assert calls == [(s, p, (0.0, 0.0, 0.0))]
    assert p in sess.ship_instances
    App.g_kSetManager.ClearRenderedSet()
    from engine.core.game import _set_current_game
    _set_current_game(None)
    hl._reconcile_runtime_instances(sess, r)        # nothing viewed
    assert len(calls) == 1


def test_a_ship_in_two_kept_sets_is_decided_after_its_realize(hl, session):
    """The realize of a set runs before the next set is walked (the deleted
    walk's order): a ship held by two sets of one frame is realized in the
    first (near in its coordinates) and decided in the second, where the
    region offset puts it past the draw distance: hidden."""
    from engine.systems import frames
    from tests.helpers.mapped_regions import load_region
    sess, r = session
    ona1 = load_region("Ona", "Ona1")
    ona2 = load_region("Ona", "Ona2")
    off = frames.offset_between(ona1, ona2)
    assert sum(c * c for c in off) > (1.1 * L) ** 2
    order = list(App.g_kSetManager._sets.values())
    assert order.index(ona1) < order.index(ona2)
    p = _add_ship(ona1, "Player")
    _set_player(p)
    twice = _add_ship(ona1, "Twice", (40.0, 0.0, 0.0))
    ona2.AddObjectToSet(twice, "Twice")

    hl._reconcile_runtime_instances(sess, r)

    assert twice in sess.ship_instances
    assert _hidden(sess, twice)
    assert not _hidden(sess, p)


def test_a_second_set_reads_the_first_sets_scope_decision(hl, session):
    """Final review W-2: the hysteresis reads the scope bit LIVE, as the
    deleted walk's ``shown=iid not in hidden`` did (``hidden`` aliased
    ``session.scope_hidden``, which ``_set_scope_visible`` updated after
    each set). A shown ship held by two kept sets of one frame: the first
    set (Ona1, offset 0) puts it past 1.1x the limit and hides it; the
    second (Ona2) puts it at 1.05x, inside the hysteresis band, where the
    first set's decision makes it ``shown=False``, so it stays hidden (a
    start-of-walk snapshot would read it shown and show it again)."""
    from engine.systems import frames
    from tests.helpers.mapped_regions import load_region
    sess, r = session
    ona1 = load_region("Ona", "Ona1")
    ona2 = load_region("Ona", "Ona2")
    off = frames.offset_between(ona1, ona2)
    norm = sum(c * c for c in off) ** 0.5
    assert norm > 2.15 * L          # Ona1's reading is past 1.1x the limit
    order = list(App.g_kSetManager._sets.values())
    assert order.index(ona1) < order.index(ona2)
    p = _add_ship(ona1, "Player")
    _set_player(p)
    # Ona2 reads the ship at loc + off: at its origin first, shown.
    twice = _add_ship(ona1, "Twice", tuple(-c for c in off))
    ona2.AddObjectToSet(twice, "Twice")
    hl._reconcile_runtime_instances(sess, r)
    assert twice in sess.ship_instances and not _hidden(sess, twice)

    # Ona1: |loc| = |off| - 1.05 L > 1.1 L (hide); Ona2: |loc + off| =
    # 1.05 L, in (L, 1.1 L].
    band = 1.05 * L / norm
    twice.SetTranslateXYZ(*(c * (band - 1.0) for c in off))
    hl._reconcile_runtime_instances(sess, r)

    assert _hidden(sess, twice)
    assert not _hidden(sess, p)


def test_a_rowless_set_is_a_counted_refusal(hl, session):
    """A set with no Set row (a test's forget_row; every App Set has a row,
    Task 8): its offsets are a counted REFUSAL, no Python call (T20 slice
    20-Xb X-2, Ruling T20-26: frames_rows.h offset_between_sets), so it
    shares no frame with anything -- its objects are not in the view -- and
    the refusal is said once (native_combat._log_once)."""
    from engine.appc import native_combat as nc
    from tests.helpers.rowless import forget_row
    sess, r = session
    s = _make_set("S")
    other = _make_set("Other")
    App.g_kSetManager.MakeRenderedSet("S")
    p = _add_ship(s, "Player")
    near = _add_ship(s, "Near", (100.0, 0.0, 0.0))
    away = _add_ship(other, "Away", (5.0, 0.0, 0.0))
    _set_player(p)
    forget_row(s)
    before = _h.render_reconcile_counts()["rowless_offsets"]
    hl._reconcile_runtime_instances(sess, r)
    assert _h.render_reconcile_counts()["rowless_offsets"] > before
    assert ("frame_offset_refused", "rowless") in once_log.keys()
    # No frame: nothing of the row-less set is in the view (the deleted
    # Python fallback answered its zero offset and drew both).
    assert p not in sess.ship_instances and near not in sess.ship_instances
    assert away not in sess.ship_instances


def test_an_unresolved_frame_is_its_own_counted_refusal(hl, session,
                                                         monkeypatch):
    """X-2's second refusal reason (T20 slice 20-Xb fix round 1, Ruling
    T20-36 item 5; review Y I-2): a set whose row frame is UNRESOLVED (its
    frame_of raised at the door) has no frame offset -- counted
    rowless_offsets, logged once under its OWN reason "unresolved" (not
    "rowless") -- and its objects are not in the view (never at a zero
    offset, in the viewed set's coordinates)."""
    from engine.appc import native_combat as nc
    from tests.helpers.unresolved_frame import unresolve_frame
    sess, r = session
    s = _make_set("S")
    broken = _make_set("Broken")
    App.g_kSetManager.MakeRenderedSet("S")
    p = _add_ship(s, "Player")
    stray = _add_ship(broken, "Stray", (5.0, 0.0, 0.0))
    _set_player(p)
    unresolve_frame(monkeypatch, broken)
    assert _h.frame_of_set(_h.handle_of(broken))[0] == nc.FRAME_UNRESOLVED
    once_log.forget()
    before = _h.render_reconcile_counts()["rowless_offsets"]
    hl._reconcile_runtime_instances(sess, r)
    assert _h.render_reconcile_counts()["rowless_offsets"] > before
    assert ("frame_offset_refused", "unresolved") in once_log.keys()
    assert ("frame_offset_refused", "rowless") not in once_log.keys()
    assert p in sess.ship_instances
    assert stray not in sess.ship_instances


# ── Fix round 1 (review D3-2): the walk reads the native tables ─────────────

def test_the_walk_reads_iter_ships_in_set(hl):
    """The walk's per-set ships come from the set index
    (``render_reconcile_ships``), equal to ``_iter_ships_in_set``'s list:
    ``_objects`` slot order, a ship under two names twice, rocks (a ship
    made a rock by SetupProperties after it joined) in, planets and plain
    objects out; a ship removed is gone."""
    from engine.appc.objects import ObjectClass
    from engine.appc.planet import Planet_Create
    from engine.appc.properties import HullProperty, ShipProperty
    from engine.rocks.rock import is_rock
    s = _make_set("S")
    a = _add_ship(s, "Alpha")
    s.AddObjectToSet(Planet_Create(10.0, ""), "Haven")
    s.AddObjectToSet(ObjectClass(), "Thing")
    rock = _add_ship(s, "Rock")
    b = _add_ship(s, "Beta")
    s.AddObjectToSet(a, "Alpha again")
    ps = rock.GetPropertySet()
    sp = ShipProperty("Mass")
    sp.SetGenus(App.GENUS_ASTEROID)
    sp.SetMass(400.0)
    ps.AddToSet("Scene Root", sp)
    hp = HullProperty("Hull")
    hp.SetMaxCondition(100.0)
    hp.SetPrimary(1)
    ps.AddToSet("Scene Root", hp)
    rock.SetupProperties()
    assert is_rock(rock)

    def same():
        want = list(hl._iter_ships_in_set(s))
        got = _h.render_reconcile_ships(s)
        assert len(got) == len(want)
        assert all(g is w for g, w in zip(got, want))
        return got
    got = same()
    assert [id(x) for x in got] == [id(a), id(rock), id(b), id(a)]
    s.RemoveObjectFromSet("Beta")
    same()
    assert _h.render_reconcile_ships(_make_set("Empty")) == []


def test_a_get_world_location_override_is_never_called(hl, session):
    """A class with its own GetWorldLocation, or an instance-assigned one,
    changes Python callers only: the reconcile reads every ObjectClass from
    the transform store (C runtime phase 2 Task 8: frames_rows.cc reads the
    C function, programme spec §3.2). No attribute path is left to count
    (checkpoint A sweep A6-4d: routed by type)."""
    from engine.appc.math import TGPoint3
    from engine.appc.ships import ShipClass
    sess, r = session

    class _Elsewhere(ShipClass):
        def GetWorldLocation(self):
            return TGPoint3(2.0 * L, 0.0, 0.0)

    s = _make_set("S")
    App.g_kSetManager.MakeRenderedSet("S")
    p = _add_ship(s, "Player")
    near = _add_ship(s, "Near", (100.0, 0.0, 0.0))
    liar = _add_ship(s, "Liar", (100.0, 0.0, 0.0))   # stored: near
    liar.__class__ = _Elsewhere
    _set_player(p)
    _h.render_reconcile_reset_counts()

    hl._reconcile_runtime_instances(sess, r)

    assert near in sess.ship_instances
    assert liar in sess.ship_instances               # the store: near
    near.GetWorldLocation = lambda: TGPoint3(0.0, 2.0 * L, 0.0)
    hl._reconcile_runtime_instances(sess, r)
    assert not _hidden(sess, near)
    assert "python_locations" not in _h.render_reconcile_counts()


def test_a_class_level_get_world_location_patch_is_never_called(
        hl, session, monkeypatch):
    """ShipClass.GetWorldLocation patched on the class itself (checkpoint A
    sweep A6-4d): the reconcile routes a ship by TYPE to the transform
    store, so the patch is neither called nor believed."""
    from engine.appc.math import TGPoint3
    from engine.appc.ships import ShipClass
    asked = []

    def elsewhere(self):
        asked.append(self)
        return TGPoint3(2.0 * L, 0.0, 0.0)

    s = _make_set("S")
    App.g_kSetManager.MakeRenderedSet("S")
    p = _add_ship(s, "Player")
    _add_ship(s, "Near", (100.0, 0.0, 0.0))
    _add_ship(s, "Far", (2.0 * L, 0.0, 0.0))
    _set_player(p)
    monkeypatch.setattr(ShipClass, "GetWorldLocation", elsewhere)
    realized = []

    # The native walk itself, its centre given (host_loop's own centre is a
    # Python caller's read, which the patch does reach).
    _h.render_reconcile(s, p, (0.0, 0.0, 0.0),
                        lambda pset, ships: realized.extend(ships))

    assert [x.GetName() for x in realized] == ["Player", "Near"]
    assert asked == []


class _NotAnObject(App.TGEventHandlerObject):
    """A native-base class that is no ObjectClass (the layout a ship's
    `__class__` can be set to)."""


def test_a_ship_that_is_no_object_class_is_refused(hl, session):
    """What A6-4d changed: the reconcile routes by TYPE, not by "has a
    record". An object that is no ObjectClass has no Python path, so it is
    refused by name (RuntimeError, the entry leading the message) and the
    frame's walk stops, even though this one still HAS its record (before,
    a record sent it to the store read). Nothing in the engine puts one in
    a set's ship records: here a ship's class is swapped under the index.

    (The other half, an ObjectClass with no record at all taking the store
    read, has no engine entry: every initialised ObjectClass has a record,
    parked while the mirror is not live. It is pinned through the read's
    TEST-ONLY door, below.)"""
    s = _make_set("S")
    App.g_kSetManager.MakeRenderedSet("S")
    p = _add_ship(s, "Player")
    far = _add_ship(s, "Far", (100.0, 0.0, 0.0))
    _set_player(p)
    real = type(far)
    realized = []
    far.__class__ = _NotAnObject
    try:
        with pytest.raises(RuntimeError) as e:
            _h.render_reconcile(s, p, (0.0, 0.0, 0.0),
                                lambda pset, ships: realized.extend(ships))
    finally:
        far.__class__ = real
    assert str(e.value).startswith("render_reconcile:"), e.value
    assert realized == []
    # The control: the same ship, an ObjectClass again, is reconciled.
    _h.render_reconcile(s, p, (0.0, 0.0, 0.0),
                        lambda pset, ships: realized.extend(ships))
    assert [x.GetName() for x in realized] == ["Player", "Far"]


def test_the_draw_distance_boundary_is_inclusive(hl, session):
    """``<=``: an unrealized ship exactly at the limit (dx^2 == L^2) is
    within it, so realized; one ulp further is not."""
    import math
    sess, r = session
    s = _make_set("S")
    App.g_kSetManager.MakeRenderedSet("S")
    p = _add_ship(s, "Player")
    edge = _add_ship(s, "Edge", (L, 0.0, 0.0))
    past = _add_ship(s, "Past", (0.0, math.nextafter(L, math.inf), 0.0))
    _set_player(p)
    assert L * L == 900000000.0

    hl._reconcile_runtime_instances(sess, r)

    assert edge in sess.ship_instances and not _hidden(sess, edge)
    assert past not in sess.ship_instances


def test_the_counts_are_zeroed_by_reset_mission_state(hl, session):
    from tests.helpers.rowless import forget_row
    sess, r = session
    s = _make_set("S")
    App.g_kSetManager.MakeRenderedSet("S")
    p = _add_ship(s, "Player")
    _set_player(p)
    forget_row(s)
    hl._reconcile_runtime_instances(sess, r)
    assert _h.render_reconcile_counts()["rowless_offsets"] > 0
    hl.reset_mission_state(None)
    assert _h.render_reconcile_counts() == {
        "rowless_offsets": 0, "python_containing": 0}


def test_an_object_class_with_no_record_takes_the_store_read():
    """The other half of what A6-4d changed (item 8), through the read's
    TEST-ONLY door (`frame_sim_world_location`: the function the reconcile
    and the audio pump call): an ObjectClass with NO record -- neither a
    mirror row nor a parked record, which only an object whose `__init__`
    never ran is -- is routed by its TYPE to the transform store's read.
    (Before, "has a record" was the gate: no record meant no store read.)"""
    from engine.appc.objects import ObjectClass
    from engine.appc.ships import ShipClass
    donor = ShipClass()
    donor.SetTranslateXYZ(11.0, 22.0, 33.0)
    bare = ObjectClass.__new__(ObjectClass)
    assert _h.handle_of(bare) is None and vars(bare) == {}
    # No transform slot yet: the store read fails as the C getter does,
    # which is still the store's path, not the no-record refusal.
    with pytest.raises(AttributeError):
        _h.frame_sim_world_location(bare)
    # With a slot (the donor's), the store answers for it.
    vars(bare)["_xform"] = vars(donor)["_xform"]
    assert _h.frame_sim_world_location(bare) == ("doubles", (11.0, 22.0, 33.0))
    # The control: an object that is no ObjectClass is refused by name.
    with pytest.raises(RuntimeError) as e:
        _h.frame_sim_world_location(_NotAnObject())
    assert str(e.value).startswith("frame_sim_world_location:"), e.value
