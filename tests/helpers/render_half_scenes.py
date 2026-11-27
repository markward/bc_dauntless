"""The render half's recorder (native App layer Stage 11+12, Task 0, R1;
spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §7
and §9 R1).

``tests/fixtures/render_half_vectors.json.gz`` is today's render half over
scripted scenes (:data:`CASES`), built in-process from objects (no mission,
no game binary): ships in sets, a REAL ``MissionSession`` (its
``ship_instances`` an owning ``TrackedInstances``), real native render
instances (``_h.create_instance(0)``, model 0) and a FAKE renderer object
recording every call made on it. Each frame runs the host frame's render
half in its production order (``host_loop._run_frame_sim`` and the render
section):

1. ``hull_visibility.begin_frame()``, then the scene's beat (it moves the
   world: spawns, removals, cloak clocks, poses, the warp flag);
2. ``host_loop._reconcile_runtime_instances`` (realize / teardown / scope);
3. a LIVE frame: ``_set_player_interp_mode``, ``xform_buf.capture()``,
   ``_sync_instance_transforms`` (its one warp decision, ``hide_warp``); a
   FROZEN frame (pause, DevTools): no sync,
   ``hull_visibility.begin_frame(frozen=True)`` puts back the last sync's
   warp decision (Task D2; before it, the warp hide re-recorded from
   ``session.warp_hidden_iids``);
4. the other hide writers the scene asks for (SPV, bridge);
5. ``_push_cloak_refraction`` then ``_push_running_lights`` (the cloak
   item's fractions held natively since Task D2);
6. ``hull_visibility.flush()`` (its pushes are recorded sorted by label, as
   when it walked a set).

Per frame it records (:func:`_frame_row`): every call on the fake renderer
in order (realize / teardown order, ``set_visible``, the cloak list, the
running-light levels and re-sends, glow pushes, transforms), the native
item A's applied ops (``native_render_feed._op_log``) and the Python
item A's host_io seams (not the transform buffer's prune: bookkeeping D1's
teardown doors take over), interleaved in call order; the inputs and outputs of
each native render item's kernel run (:func:`observe_feeds`: ONE function,
retargeted at D1 from the bindings' arguments to the items' own record);
``native_render_feed.counts()`` / ``refusals()``; the session map's order;
the scope and warp hides (``session.scope_hidden`` and, before Task D2,
``session.warp_hidden_iids``: since D2 both are the hide mask's bits, read
back with ``hull_visibility.hidden_for``); anything a production ``try``
swallowed (``dev_mode.log_swallowed``).

Labels by creation order (ships ``S<n>``, planets ``P<n>``, render
instances ``I<n>`` by VALUE: ``InstanceId`` compares by (index,
generation)), floats by ``float.hex()``. Recorded by
``python -m tests.helpers.render_half_scenes --record``; a moved vector is
BLOCKED after Task 0 (diagnose, then Mark rules), never re-recorded.

What R1 does NOT reach (P-20): the off-frame PLAYER's realize path of the
native reconcile (a player in a set outside the viewed frame is realized,
then decided hidden); no scene here puts the player out of frame. That path
is pinned by the unit test ``tests/unit/test_render_reconcile.py``, not by
a vector.
"""
from __future__ import annotations
from tests.helpers import sub_members as _sm

import contextlib

import App

from tests.helpers import contract_vectors as cv
from tests.helpers import art_members
from tests.helpers import driver_hooks

FORMAT = 1
DT = 1.0 / 60.0
T0 = 50.0

# The stock Bird of Prey rig the conftest seeds (bop_fixture_rig): a point on
# its starboard wing, and the part it sits on.
STAR_TIP = (1.0, 0.45, -0.67)
WING = "left wing01"


# ── The world ────────────────────────────────────────────────────────────────

class _Warp:
    """``warp_vfx.get()``'s surface the render half reads."""

    def __init__(self):
        self.active = False
        self.streak = 0.0

    def is_active(self):
        return self.active

    def streak_intensity(self):
        return self.streak

    def engine_glow(self):
        return None


class World:
    """One scene's state: the session, the fake renderer, the labels and
    the per-frame switches the beat flips."""

    def __init__(self, mp):
        from engine import host_loop as hl
        from engine.core.native_transform_buffer import NativeTransformBuffer
        self.mp = mp
        self.log = []
        self.labels = cv.Labels()
        self.names = {}
        self.iid_labels = {}
        self.made = []
        self.handles = {}
        self.xforms = {}
        self.session = hl.MissionSession(mission_name="R1")
        self.r = Renderer(self)
        self.xbuf = NativeTransformBuffer()
        # The transform buffer's prune (untrack every dead iid, a SET walk)
        # is bookkeeping the roster's teardown doors take over (spec §7.2
        # D1), not a render-half output: its seams are not recorded. Since
        # Task D1 the session map's drop hook untracks at the door
        # (native_transform_buffer.forget -> untrack), likewise unrecorded.
        self.quiet = False

        def quiet(fn):
            def call(*a, _fn=fn):
                self.quiet = True
                try:
                    return _fn(*a)
                finally:
                    self.quiet = False
            return call
        self.xbuf.prune = quiet(self.xbuf.prune)
        self.xbuf.untrack = quiet(self.xbuf.untrack)
        self.warp = _Warp()
        self.frozen = False
        self.spv = False
        self.bridge = False
        self.interpolated = None
        self.lightning = False
        self.game = None
        # The cloak push serial last recorded (observe_renderer).
        self.cloak_serial = None

    # labels ---------------------------------------------------------------
    def ship_label(self, obj, prefix="S"):
        lab = self.labels.name(obj, prefix)
        self.names.setdefault(lab, str(obj.GetName()))
        return lab

    def iid(self, v):
        try:
            got = self.iid_labels.get(v)
        except TypeError:
            return "<unhashable>"
        if got is None:
            got = "I%d" % len(self.iid_labels)
            self.iid_labels[v] = got
        return got

    def handle_label(self, h):
        return self.handles.get(h, "<h>")

    def enc(self, v, depth=0):
        """A call argument as a canonical JSON value."""
        import _dauntless_host as _h
        if v is None or isinstance(v, (bool, str)):
            return v
        if isinstance(v, int):
            return v
        if isinstance(v, float):
            return ["f", v.hex()]
        if isinstance(v, _h.InstanceId):
            return ["iid", self.iid(v)]
        if depth > 6:
            return "<deep>"
        if isinstance(v, (list, tuple)):
            return [self.enc(x, depth + 1) for x in v]
        if isinstance(v, (set, frozenset)):
            return ["set", sorted(cv.dumps(self.enc(x, depth + 1))
                                  for x in v)]
        if isinstance(v, dict):
            return [[self.enc(k, depth + 1), self.enc(x, depth + 1)]
                    for k, x in sorted(v.items(),
                                       key=lambda kv: cv.dumps(
                                           self.enc(kv[0], depth + 1)))]
        got = self.labels._by_id.get(id(v))
        if got is not None:
            return got
        import dataclasses
        if dataclasses.is_dataclass(v) and not isinstance(v, type):
            return ["dc", type(v).__name__,
                    self.enc(dataclasses.asdict(v), depth + 1)]
        if all(hasattr(v, a) for a in ("x", "y", "z")):
            try:
                return ["pt", float(v.x).hex(), float(v.y).hex(),
                        float(v.z).hex()]
            except (TypeError, ValueError):
                pass
        return "<%s>" % type(v).__name__

    def call(self, kind, name, args):
        self.log.append([kind, name, self.enc(list(args))])


#: :func:`observe_renderer`'s "read it back natively" argument.
NATIVE = object()


def observe_renderer(w, name, args=NATIVE):
    """THE renderer-call observer (review I3): every call the render half
    makes on the renderer, as ``["r", name, args]`` in the frame's call
    stream. ONE function: the fake renderer hands it the calls still made
    on the renderer object (realize, teardown, the planets' warp hide, the
    running lights, ...), and the driver calls it with ``args`` left as
    :data:`NATIVE` right after a push the render half now makes in C, to
    record the same rows from a native readback:

    * ``set_visible`` (RETARGETED at Task D2: ``hull_visibility.flush()`` ->
      ``_h.hide_flush()`` pushes each hull natively, no renderer argument):
      one row ``[iid, visible]`` per push of the last flush,
      ``_h.hide_last_flush()``, in roster order (the driver sorts them, as
      when the Python flush walked a set);
    * ``set_cloak_ships`` (RETARGETED at Task D2: the cloak item pushes the
      cloak pass's list natively): one row ``[list]`` when the item pushed
      since the driver's mark (``w.cloak_serial``), the list as pushed
      (``_h.cloak_last_push()``: ``(iid, frac)`` with frac the double the
      item decided, as the Python push handed the renderer).

    Those readbacks hold what the hide mask PUSHED; the renderer's own state
    after it is ``_h.instance_visible`` / ``_h.cloak_ships_current`` (the
    unit tests read those). D1 / D3: the realize and teardown calls stay
    Python (spec §7.2 D3), so their rows keep coming from the fake.

    Native state that IS readable is recorded beside it, every frame, by
    :func:`observe_native_state`."""
    if args is not NATIVE:
        w.call("r", name, args)
        return
    import _dauntless_host as _h
    if name == "set_visible":
        for iid, visible in _h.hide_last_flush():
            w.call("r", name, (iid, visible))
    elif name == "set_cloak_ships":
        serial, ships = _h.cloak_last_push()
        if serial != w.cloak_serial:
            w.cloak_serial = serial
            w.call("r", name, (ships,))
    else:
        raise ValueError("no native readback for %r" % (name,))


def observe_native_state(w):
    """THE native-state observer (review I3): what the renderer holds after
    the frame, read back from the host's own bindings, so it stays
    comparable whichever side pushed it. Per roster instance (map order,
    then the planets): ``instance_translation`` drawn and sim (view
    space); the frame's dynamic lights (``dynamic_lights_debug``: item E's
    emitter lights land here), each light's instance by label. Not
    recorded here: the running-light levels and positions (the fake
    renderer takes those pushes: no native state to read), and an
    instance's visible flag and the cloak-pass list (Task D2 added their
    readbacks, ``_h.instance_visible`` / ``_h.cloak_ships_current``, after
    the vectors were recorded: the pushes that set them are rows of
    :func:`observe_renderer`)."""
    import _dauntless_host as _h
    s = w.session
    poses = []
    for iid in list(s.ship_instances.values()) + list(
            s.planet_instances.values()):
        drawn = _h.instance_translation(iid, drawn=True)
        sim = _h.instance_translation(iid)
        poses.append([w.iid(iid), w.enc(drawn), w.enc(sim)])
    lights = []
    for row in _h.dynamic_lights_debug():
        *body, index, generation = row
        lights.append(w.enc(list(body)) + [
            ["iid", w.iid(_h.InstanceId(index, generation))]])
    return {"poses": poses, "dynamic_lights": lights}


class Renderer:
    """The renderer surface the render half calls, recorded in order
    through :func:`observe_renderer`. ``create_instance`` makes a REAL
    (model-0) native instance, so the native items apply to it;
    ``destroy_instance`` destroys it."""

    def __init__(self, world):
        self._w = world

    def load_model(self, path, *args, **kw):
        # Only the path: the texture search lists are absolute paths.
        observe_renderer(self._w, "load_model", [path, sorted(kw)])
        return 7

    def model_aabb(self, h):
        observe_renderer(self._w, "model_aabb", [h])
        return ((0.0, 0.0, 0.0), (100.0, 150.0, 40.0))

    def model_bounds(self, h):
        observe_renderer(self._w, "model_bounds", [h])
        return []

    def create_instance(self, h):
        import _dauntless_host as _h
        iid = _h.create_instance(0)
        self._w.made.append(iid)
        self._w.iid(iid)
        observe_renderer(self._w, "create_instance", [h, iid])
        return iid

    def destroy_instance(self, iid):
        import _dauntless_host as _h
        observe_renderer(self._w, "destroy_instance", [iid])
        _h.render_feed_forget(iid)
        _h.destroy_instance(iid)

    def nebula_lightning_enabled(self):
        return self._w.lightning

    def procedural_sky_enabled(self):
        return False

    def __getattr__(self, name):
        if name.startswith(("set_", "prefetch_", "prewarm_")):
            return lambda *a: observe_renderer(self._w, name, a)
        raise AttributeError(name)


# ── Ships ────────────────────────────────────────────────────────────────────

def add_ship(w, pSet, name, pos, *, cloak=False, power=True, lights=(),
             rig=False):
    """A ship in `pSet` at `pos`: a power plant (running lights read it),
    a cloak with a 0.5 s transition, BlinkingLightProperty lights at
    `lights` (rest positions), and with `rig` the conftest's Bird of Prey
    rig."""
    from engine.appc.math import TGPoint3
    from engine.appc.ships import ShipClass_Create
    from engine.appc.subsystems import CloakingSubsystem, PowerSubsystem
    s = ShipClass_Create(name)
    if cloak:
        c = CloakingSubsystem("Cloak")
        _sm.put(c, _transition_duration=0.5)
        s.SetCloakingSubsystem(c)
    if power:
        p = PowerSubsystem("Power Plant")
        p.SetMaxCondition(1000.0)
        p.SetCondition(1000.0)
        p.SetDisabledPercentage(0.5)
        s.SetPowerSubsystem(p)
    for k, at in enumerate(lights):
        prop = App.BlinkingLightProperty_Create("Light %d" % k)
        prop.SetPosition(TGPoint3(*at))
        prop.SetColor(App.TGColorA(1.0, 0.25 * (k + 1), 0.0, 1.0))
        prop.SetRadius(0.2 + 0.05 * k)
        prop.SetPeriod(2.0)
        prop.SetDuration(0.75)
        s.GetPropertySet().AddToSet("Scene Root", prop)
    if rig:
        art_members.set_leaf(s, "birdofprey")
    s.SetTranslateXYZ(*pos)
    pSet.AddObjectToSet(s, name)
    w.ship_label(s)
    return s


def emitter(kind, position, intensity=2.0):
    """One subsystem light emitter spec (item E), as the SPV authors it."""
    from engine.appc import light_emitters
    s = light_emitters.default_emitter_spec(kind)
    s["position"] = position
    s["intensity"] = intensity
    s["color"] = (0.25, 0.5, 1.0)
    if kind == "strip":
        s["length"] = 1.5
        s["axis"] = (1.0, 0.0, 0.0)
    if kind == "cone":
        s["length"] = 3.0
        s["radius_y"] = 0.5
        s["up"] = (0.0, 0.3, 1.0)
    return s


def add_emitters(w, ship, specs):
    """`specs` on `ship`'s power plant, through the production rebuild of
    the instance's emitter cache (host_loop.refresh_ship_emitters, the SPV
    Save path): the ship must be realized."""
    from engine import host_loop as hl
    hl.refresh_ship_emitters(w.session, ship,
                             {id(ship.GetPowerSubsystem()): list(specs)})


def advance_cloak(ship):
    """The subsystem stage's cloak clock, by hand: one frame, then the snap
    at the end of a transition."""
    c = ship.GetCloakingSubsystem()
    if c.IsCloaking() or c.IsDecloaking():
        _sm.put(c, _transition_elapsed=_sm.get(c, '_transition_elapsed') + DT)
        if _sm.get(c, '_transition_elapsed') >= _sm.get(c, '_transition_duration'):
            _sm.put(c, _cloak_state=c.CLOAK_CLOAKED if c.IsCloaking()
                              else c.CLOAK_DECLOAKED)
            _sm.put(c, _transition_elapsed=0.0)


def make_set(name):
    from engine.appc.sets import SetClass_Create
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, name)
    return s


def set_player(w, ship):
    from engine.core.game import Game, _set_current_game
    if w.game is None:
        w.game = Game()
        _set_current_game(w.game)
    w.game.SetPlayer(ship)


# ── The frame ────────────────────────────────────────────────────────────────

def observe_feeds(w, mp):
    """THE render-feed input observer (spec §9 R1): every native render
    item's kernel run this frame, as ``["feed", item, inputs, outputs]``
    rows in the frame's call stream, the ships by label in the order the
    item ran them.

    RETARGETED at Task D1 (the render roster): the items no longer take a
    row list from Python, so there is no binding input to spy. Each item
    builds the same rows from the roster natively and hands them, with the
    rest of the deleted binding's inputs and its outputs in their old
    shapes, to ``native_render_feed._feed_record`` (None in production),
    called once per kernel run at the point the old binding returned (after
    the ops it applied, before the per-ship Python bodies), exactly when
    the old binding was called. Set here, this records the same rows as the
    pre-D1 spy of each binding's arguments: (rows, args, out) with `args`
    the old arguments after the rows, in order."""
    from engine.appc import native_combat
    from engine.appc import native_render_feed as nrf
    h = native_combat._h

    def ship_rows(rows):
        return [[w.handle_label(r[0])] + [w.enc(x) for x in r[1:]]
                for r in rows]

    # (Stage 11+12 Task A3 dropped the bindings' frames-table argument: the
    # same inputs, one position earlier.)
    shapes = {
        "render_feed_ships": lambda a: [
            w.enc(a[0]), a[1], w.enc(a[2]), w.enc(a[3]),
            w.handle_label(a[4])],
        "render_feed_cloak": lambda a: [w.handle_label(a[0])],
        "render_feed_running_levels": lambda a: [w.enc(a[0]), w.enc(a[1])],
        "render_feed_glow_update": lambda a: [
            w.enc(a[0]), a[1], w.enc(a[2]), w.enc(a[3])],
        # Item E (the subsystem emitter lights): its rows (handle, iid,
        # detached), the clock, the player row, the warp envelope, the view
        # and the light fade / cull; its output is the light dicts per row.
        "render_feed_emitter_lights": lambda a: [
            w.enc(a[0]), a[1], w.enc(a[2]), w.handle_label(a[3]),
            w.enc(a[4]), w.enc(a[5]), w.enc(a[6])],
    }

    def record(name, rows, args, out):
        w.log.append(["feed", name, [ship_rows(rows)] + shapes[name](args),
                      w.enc(out)])
    mp.setattr(nrf, "_feed_record", record)

    def spy(point, name, shape):
        # The torpedo feed is native (render_feeds.h): it calls the
        # binding's C body, so the spy is interposed at the feed's hook
        # point and calls the binding itself.
        def wrapper(*args):
            out = getattr(h, name)(*args)
            w.log.append(["feed", name, shape(args), w.enc(out)])
            return out
        driver_hooks.hook(mp, point, wrapper)

    # What the frame's lights push (the emitter lights item E built, in
    # torpedo_feed), and the caps.
    spy("torpedo.lights", "set_dynamic_lights_budgeted",
        lambda a: [w.enc(a[0]), w.enc(a[1])])


def _note_handles(w):
    """Row handles -> object labels (a handle is a number the run hands
    out, never recorded)."""
    from engine.appc import native_combat
    w.handles = {}
    for obj in list(w.labels._held):
        h = native_combat._h.handle_of(obj)
        if type(h) is int:
            w.handles[h] = w.labels.get(obj)
        xf = obj.__dict__.get("_xform")
        if xf is not None:
            w.xforms[tuple(xf)] = w.labels.get(obj)
    from engine.systems import frames
    view = frames.viewing_set()
    if view is not None:
        h = native_combat._h.handle_of(view)
        if type(h) is int:
            w.handles[h] = "view"
    w.handles[-1] = None


@contextlib.contextmanager
def _seams(w):
    """The Python item A body's host_io seams, recorded and applied."""
    from engine import host_io
    names = ("set_instance_sim_source", "interp_snap", "interp_set_live",
             "interp_track")
    old = {n: getattr(host_io, n) for n in names}

    def wrap(n, f):
        def call(*a):
            if not w.quiet:
                w.call("io", n, a)
            return f(*a)
        return call
    for n in names:
        setattr(host_io, n, wrap(n, old[n]))
    try:
        yield
    finally:
        for n, f in old.items():
            setattr(host_io, n, f)


_SIM_SOURCE = ("set_instance_sim_source", "sim_source")


def _frame_row(w, frame):
    from engine import hull_visibility
    from engine.appc import native_render_feed as nrf
    s = w.session
    _note_handles(w)
    ops = []
    for row in w.log:
        if isinstance(row, tuple):           # the native items' op log
            row = ["op", row[0], w.enc(list(row[1:]))]
        if row[1] in _SIM_SOURCE:
            # (iid, slot index, generation, scale, offset): the slot by
            # its object's label (a slot number is the run's, not ours).
            a = row[2]
            row = row[:2] + [[a[0], ["xf", w.xforms.get(
                (a[1], a[2]), "<xf>")]] + a[3:]] + row[3:]
        ops.append(row)
    return {
        "frame": frame,
        "calls": ops,
        "counts": nrf.counts(),
        "refusals": nrf.refusals(),
        "roster": [[w.labels.get(k), w.iid(v)]
                   for k, v in s.ship_instances.items()],
        "planets": [[w.labels.get(k), w.iid(v)]
                    for k, v in s.planet_instances.items()],
        "scope_hidden": sorted(w.iid(i) for i in s.scope_hidden),
        # The warp bits (Task D2): the last live sync's decision, a frozen
        # frame ORs it back. Equal to what session.warp_hidden_iids held
        # only while no hull is dropped during a frozen run: the old set
        # kept a dropped hull's iid, the bit goes with its entry (P-15).
        "warp_hidden": sorted(w.iid(i)
                              for i in hull_visibility.hidden_for("warp")),
        "player": w.labels.get(s.player),
        "native": observe_native_state(w),
    }


#: The production steps :func:`drive_frame` mirrors, in order (review I4):
#: (module, function, the production line's text, the driver's line's
#: text). ``tests/unit/test_contract_frame_drivers.py`` checks that each
#: production text appears, in this order, in that function's source, and
#: each driver text in :func:`drive_frame`'s: a task that changes the
#: production frame (D2's ``begin_frame(frozen=True)``, A3's per-frame
#: ``frame_view_set`` push) fails it until the driver is changed to match.
#: At ``e9bf60e76``: host_loop.py:10739 begin_frame; (Stage 11+12 Task A3:
#: the viewed-set push, ``_push_frame_view``, right before each reconcile,
#: live and frozen); :11380 the live
#: reconcile (``_reconcile_scene`` -> ``_reconcile_runtime_instances``,
#: :7282); :11447 the pre-sync player mode; :11452 the capture; :11477 the
#: sync; :11483-11495 the frozen branch (reconcile, the warp hide
#: re-recorded; Task D2: ``begin_frame(frozen=True)`` in its place, the
#: same position); :13479 the combat feeds (item E); :13977 the cloak;
#: :13978 the running lights; :13998 the flush.
#: NOT mirrored (no camera, no sim): the system load, minors, far tier and
#: celestial parts of ``_reconcile_scene``; the ticks; the camera and
#: ``_apply_render_origin`` (the render origin stays zero); the SPV and
#: bridge hides are applied by the scene's switches where those writers
#: run (after the sync, before the cloak).
PRODUCTION_STEPS = (
    ("engine.host_loop", "_run_frame_sim",
     "hull_visibility.begin_frame()", "hull_visibility.begin_frame()"),
    ("engine.host_loop", "_run_frame_sim",
     "_push_frame_view()", "hl._push_frame_view()"),
    ("engine.host_loop", "_run_frame_sim",
     "_reconcile_scene(", "hl._reconcile_runtime_instances(s, w.r)"),
    ("engine.host_loop", "_run_frame_sim",
     "_set_player_interp_mode(session, _xform_buf, player,",
     "hl._set_player_interp_mode("),
    ("engine.host_loop", "_run_frame_sim",
     "_xform_buf.capture()", "w.xbuf.capture()"),
    ("engine.host_loop", "_run_frame_sim",
     "_sync_instance_transforms(", "hl._sync_instance_transforms("),
    ("engine.host_loop", "_run_frame_sim",
     "hull_visibility.begin_frame(frozen=True)",
     "hull_visibility.begin_frame(frozen=True)"),
    ("engine.host_loop", "run",
     "_push_combat_render_data(", "hl._push_combat_render_data("),
    ("engine.host_loop", "run",
     "_push_cloak_refraction(r, session, player)",
     "hl._push_cloak_refraction(w.r, s, player)"),
    ("engine.host_loop", "run",
     "_push_running_lights(r, session,", "hl._push_running_lights(w.r, s,"),
    ("engine.host_loop", "run",
     "hull_visibility.flush()", "hull_visibility.flush()"),
)
#: And the two the production reconcile calls nest: ``_reconcile_scene``
#: runs ``_reconcile_runtime_instances`` (the driver calls it directly).
NESTED_STEPS = (
    ("engine.host_loop", "_reconcile_scene",
     "_reconcile_runtime_instances("),
)


def drive_frame(w, frame, beat):
    """THE frame driver (review I4): one host frame's render half, in the
    order :data:`PRODUCTION_STEPS` lists (guarded against production)."""
    import _dauntless_host as _h
    from engine import host_loop as hl
    from engine import hull_visibility
    from engine.appc import native_render_feed as nrf
    s = w.session
    w.log = []
    nrf.reset_counts(keep_paths=True)
    hull_visibility.begin_frame()
    t = T0 + frame * DT
    w.mp.setattr(App.g_kUtopiaModule, "GetGameTime", lambda: t)
    if beat is not None:
        beat(w, frame)
    _note_handles(w)
    nrf._op_log = w.log
    try:
        with _seams(w):
            # The viewed set, once a frame, before the reconcile (both the
            # live and the frozen branch push it there).
            hl._push_frame_view()
            hl._reconcile_runtime_instances(s, w.r)
            _note_handles(w)
            player = s.player
            piid = s.ship_instances.get(player)
            spv = (piid,) if (w.spv and piid is not None) else ()
            if not w.frozen:
                if piid is not None:
                    hl._set_player_interp_mode(
                        s, w.xbuf, player, piid, not w.interpolated,
                        python_iids=spv)
                w.xbuf.capture()
                hl._sync_instance_transforms(
                    w.r, s, player, w.xbuf, 0.5, t, hl.BC_MODEL_SCALE,
                    player_control=None,
                    player_is_interpolated=w.interpolated,
                    python_iids=spv)
            else:
                hull_visibility.begin_frame(frozen=True)
            if spv:
                hull_visibility.hide(piid, "spv")
            if w.bridge and piid is not None:
                hull_visibility.hide(piid, "bridge")
            if not w.frozen:
                # A frame frozen from its top pushes no combat feeds.
                hl._push_combat_render_data(
                    list(s.ship_instances), ship_instances=s.ship_instances,
                    ship_emitters=s.ship_emitters, player=player,
                    planet_instances=s.planet_instances)
            w.cloak_serial = _h.cloak_last_push()[0]
            ran = hl._push_cloak_refraction(w.r, s, player)
            observe_renderer(w, "set_cloak_ships")     # pushed natively
            hl._push_running_lights(w.r, s, preview_iids=spv,
                                    cloak_ran=ran)
            # The flush walked a SET of InstanceIds before Task D2 (hash
            # order, which follows the run's instance numbering), so its
            # pushes are recorded as a set, sorted by label (it walks the
            # roster now).
            mark = len(w.log)
            hull_visibility.flush()
            observe_renderer(w, "set_visible")         # pushed natively
            w.log[mark:] = sorted(w.log[mark:], key=cv.dumps)
    finally:
        nrf._op_log = None
    return _frame_row(w, frame)


def run(mp, case):
    """Today's rows for `case` (a :data:`CASES` value): a header, then
    one row per frame."""
    from engine import host_loop as hl, warp_vfx
    from engine.appc import native_render_feed as nrf
    from tests.helpers import swallow_observer
    build, frames = case
    w = World(mp)
    # Every swallow, Python's and native code's, in place of the log (the C
    # log's TEST-ONLY observer, dev_log.h; OVR-1 slice 4f).
    swallow_observer.intercept(
        mp, lambda what, e: w.log.append(
            ["swallowed", what, type(e).__name__]))
    mp.setattr(warp_vfx, "get", lambda: w.warp)
    mp.setattr(hl, "_warp_hidden", False)
    mp.setattr(hl, "_ship_nif_path", lambda ship, **k: "fake.nif")
    mp.setattr(hl, "_planet_nif_path", lambda planet, **k: "planet.nif")
    # A planet's atmosphere and surface are catalogue reads, not the render
    # half: off, so a catalogue edit cannot move this contract (the calls
    # are still made, with None).
    from engine import planet_atmosphere, planet_surface
    mp.setattr(planet_atmosphere, "enabled", lambda: False)
    mp.setattr(planet_surface, "enabled", lambda: False)
    hl._note_camera_eye(None)
    nrf.reset_counts()
    import _dauntless_host as _h
    _h.set_dynamic_lights([])           # no earlier test's lights
    observe_feeds(w, mp)
    beat = build(w)
    rows = []
    try:
        for f in range(frames):
            rows.append(drive_frame(w, f, beat))
    finally:
        w.session.teardown(w.r)
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
        hl._note_camera_eye(None)
    return [{"names": w.names}] + rows


# ── The scenes ───────────────────────────────────────────────────────────────

def _lifecycle(w):
    """Realize at the first frame, a runtime spawn, a removal (the
    reconcile's teardown pop), a re-insert (to the END of the map), a
    whole-set teardown (``teardown_set_objects``), the session clear
    (``MissionSession.teardown``) and the re-realize after it."""
    from engine import host_loop as hl
    s = make_set("Life")
    App.g_kSetManager.MakeRenderedSet("Life")
    p = add_ship(w, s, "Player", (0.0, 0.0, 0.0))
    set_player(w, p)
    a = add_ship(w, s, "Alpha", (10.0, 20.0, 0.0))
    b = add_ship(w, s, "Beta", (-30.0, 5.0, 2.0))
    late = []

    def beat(w, f):
        if f == 2:
            late.append(add_ship(w, s, "Gamma", (0.0, 60.0, 0.0)))
        if f == 4:
            s.RemoveObjectFromSet("Beta")
        if f == 6:
            s.AddObjectToSet(b, "Beta")
        if f == 8:
            hl.teardown_set_objects(w.session, s, w.r)
        if f == 10:
            w.session.teardown(w.r)
        for o in (a, b):
            loc = o.GetTranslate()
            o.SetTranslateXYZ(loc.x + 0.5, loc.y, loc.z)
    return beat


def _cloak(w):
    """Cloak on / off: an enemy cloaker (hidden and not pushed once fully
    cloaked: BC stealth), the player cloaking (pushed at 1.0), a decloak
    through the transition and an instant decloak; running lights fade with
    the cloak; both cloakers carry an emitter light (item E) from frame
    1."""
    s = make_set("Cloak")
    App.g_kSetManager.MakeRenderedSet("Cloak")
    p = add_ship(w, s, "Player", (0.0, 0.0, 0.0), cloak=True,
                 lights=((0.0, 1.0, 0.5),))
    set_player(w, p)
    e = add_ship(w, s, "Enemy", (40.0, 0.0, 0.0), cloak=True,
                 lights=((0.5, 0.0, 0.0), (-0.5, 0.0, 0.0)))
    add_ship(w, s, "Bystander", (-40.0, 0.0, 0.0), lights=((0.0, 0.0, 1.0),))

    def beat(w, f):
        for o in (p, e):
            advance_cloak(o)
        if f == 1:
            add_emitters(w, e, [emitter("point", (0.0, -1.0, 0.2))])
            add_emitters(w, p, [emitter("cone", (0.0, 1.5, 0.0), 1.5)])
            e.GetCloakingSubsystem().StartCloaking()
        if f == 12:
            p.GetCloakingSubsystem().StartCloaking()
        if f == 40:
            e.GetCloakingSubsystem().StopCloaking()
        if f == 50:
            p.GetCloakingSubsystem().InstantDecloak()
    return beat


def _wing_pose(deg):
    from engine.appc import part_pose
    return part_pose.hinge_pose((0.3, 0.0, 0.0), (0.0, 1.0, 0.3), deg)


def _lights(w):
    """Running lights: a lit player and a lit ship whose power plant is
    disabled (flicker), then destroyed, then the ship dying; a Bird of Prey
    rig with a light on its starboard wing (the articulated re-send as the
    wing swings, steady, then back at rest) and one on its body; an unlit
    ship. Item E: emitter lights (point, strip, cone) on the player, the
    flickering ship and the Bird of Prey (one on the swinging wing) from
    frame 1."""
    from engine.appc import native_combat
    s = make_set("Lights")
    App.g_kSetManager.MakeRenderedSet("Lights")
    p = add_ship(w, s, "Player", (0.0, 0.0, 0.0),
                 lights=((0.0, 1.0, 0.5), (0.0, -1.0, 0.5)))
    set_player(w, p)
    a = add_ship(w, s, "Alpha", (30.0, 0.0, 0.0), lights=((0.2, 0.0, 0.0),))
    bop = add_ship(w, s, "BoP", (0.0, 30.0, 0.0), rig=True,
                   lights=(STAR_TIP, (0.0, -0.33, 0.0)))
    add_ship(w, s, "Dark", (0.0, -30.0, 0.0))

    def beat(w, f):
        if f == 1:
            add_emitters(w, p, [emitter("point", (0.0, -2.0, 0.1))])
            add_emitters(w, a, [emitter("strip", (1.5, -1.0, 0.0)),
                                emitter("cone", (0.0, 2.5, 0.0), 1.25)])
            add_emitters(w, bop, [emitter("cone", STAR_TIP),
                                  emitter("point", (0.0, -0.33, 0.0))])
        if 1 <= f <= 6:
            art_members.put(bop, poses={WING: _wing_pose(3.0 * f)})
        if f == 10:
            art_members.put(bop, poses={})
        if f == 4:
            a.GetPowerSubsystem().SetCondition(400.0)
        if f == 8:
            a.GetPowerSubsystem().SetCondition(0.0)
        if f == 12:
            a.GetPowerSubsystem().SetCondition(1000.0)
            a.SetDying(1)
        native_combat.resolve_stale_part_slots(list(w.session.ship_instances))
    return beat


def _warp(w):
    """The warp transit hide: the warp engaged (no streak: no hide), the
    streak (every non-player hull and the planet hidden; a ship spawned
    mid-hide caught), two FROZEN frames during the hide (no sync: the hide
    re-recorded from session.warp_hidden_iids before Task D2, the held
    warp decision put back by begin_frame(frozen=True) since), the stop
    frame (all shown again), the warp off."""
    from engine.appc.math import TGPoint3
    from engine.appc.planet import Planet
    s = make_set("Warp")
    App.g_kSetManager.MakeRenderedSet("Warp")
    p = add_ship(w, s, "Player", (0.0, 0.0, 0.0), lights=((0.0, 1.0, 0.5),))
    set_player(w, p)
    add_ship(w, s, "Alpha", (30.0, 0.0, 0.0), lights=((0.2, 0.0, 0.0),))
    add_ship(w, s, "Beta", (-30.0, 0.0, 0.0))
    planet = Planet(150.0, "")
    planet.SetWorldLocation(TGPoint3(0.0, 2000.0, 0.0))
    s.AddObjectToSet(planet, "Haven")
    w.ship_label(planet, "P")

    def beat(w, f):
        if f == 2:
            w.warp.active = True
        if f == 3:
            w.warp.streak = 0.5
        if f == 4:
            add_ship(w, s, "Gamma", (0.0, 40.0, 0.0))
        w.frozen = f in (6, 7)
        if f == 10:
            w.warp.streak = 0.0
        if f == 12:
            w.warp.active = False
    return beat


def _scope(w):
    """Scope crossings with hysteresis (shown inside 30,000 GU, hidden only
    past 33,000), a far ship never realized until it would be visible, the
    cull centre moved by a camera eye noted in this view, then a cutscene
    viewing another frame (the player and its frame's ships hidden, the
    cutscene set's ship realized with no decision: no centre), and the
    sweep of that set when the cutscene ends."""
    from engine import host_loop as hl
    s = make_set("Scope")
    App.g_kSetManager.MakeRenderedSet("Scope")
    p = add_ship(w, s, "Player", (0.0, 0.0, 0.0), lights=((0.0, 1.0, 0.5),))
    set_player(w, p)
    near = add_ship(w, s, "Near", (100.0, 0.0, 0.0))
    far = add_ship(w, s, "Far", (31000.0, 0.0, 0.0),
                   lights=((0.2, 0.0, 0.0),))
    cut = make_set("Cut")
    add_ship(w, cut, "Extra", (5.0, 0.0, 0.0))
    xs = {2: 29000.0, 4: 32000.0, 6: 34000.0, 8: 32000.0, 10: 29500.0}

    def beat(w, f):
        if f in xs:
            far.SetTranslateXYZ(xs[f], 0.0, 0.0)
        if f == 12:
            hl._note_camera_eye((40000.0, 0.0, 0.0))
        if f == 14:
            hl._note_camera_eye(None)
        if f == 16:
            App.g_kSetManager.MakeRenderedSet("Cut")
        if f == 19:
            App.g_kSetManager.MakeRenderedSet("Scope")
        near.SetTranslateXYZ(100.0, 0.25 * f, 0.0)
    return beat


def _regions(w):
    """Two mapped regions of one system (Ona1, Ona2): a ship in the sibling
    region near the player (realized, its sim source carrying the view
    offset), one far; the player handed off into Ona2 (the view moves: the
    offsets re-pushed)."""
    from engine.systems import frames
    from tests.helpers.mapped_regions import load_region
    ona1 = load_region("Ona", "Ona1")
    ona2 = load_region("Ona", "Ona2")
    off = frames.offset_between(ona1, ona2)
    p = add_ship(w, ona1, "Player", (0.0, 0.0, 0.0))
    set_player(w, p)
    add_ship(w, ona1, "Local", (60.0, 0.0, 0.0))
    add_ship(w, ona2, "Sibling",
             (-off[0] + 50.0, -off[1], -off[2] + 5.0))
    add_ship(w, ona2, "Remote", (0.0, 0.0, 0.0))

    def beat(w, f):
        if f == 4:
            ona1.RemoveObjectFromSet("Player")
            p.SetTranslateXYZ(-off[0], -off[1], -off[2])
            ona2.AddObjectToSet(p, "Player")
    return beat


def _spv(w):
    """The Ship Property Viewer over the player (its item A and its running
    lights on the Python path, the spv hide), then closed (back native);
    the player interpolated for a stretch (a scripted move); the bridge
    view (the bridge hide darkens the lights)."""
    s = make_set("SPV")
    App.g_kSetManager.MakeRenderedSet("SPV")
    p = add_ship(w, s, "Player", (0.0, 0.0, 0.0),
                 lights=((0.0, 1.0, 0.5), (0.3, 0.0, 0.0)))
    set_player(w, p)
    add_ship(w, s, "Alpha", (30.0, 0.0, 0.0), lights=((0.2, 0.0, 0.0),))

    def beat(w, f):
        w.spv = 2 <= f <= 6
        w.interpolated = True if 3 <= f <= 8 else None
        w.bridge = f in (10, 11)
        p.SetTranslateXYZ(0.0, 0.1 * f, 0.0)
    return beat


def _rowless(w):
    """A ship with no mirror row (a test's forget_row): refused by every
    item (nothing drawn for it, its running lights 0.0), the others
    native."""
    from tests.helpers.rowless import forget_row
    s = make_set("Rowless")
    App.g_kSetManager.MakeRenderedSet("Rowless")
    p = add_ship(w, s, "Player", (0.0, 0.0, 0.0))
    set_player(w, p)
    ghost = add_ship(w, s, "Ghost", (20.0, 0.0, 0.0), cloak=True,
                     lights=((0.2, 0.0, 0.0),))
    add_ship(w, s, "Alpha", (-20.0, 0.0, 0.0), lights=((0.2, 0.0, 0.0),))

    def beat(w, f):
        if f == 1:
            forget_row(ghost)
    return beat


CASES = {
    "lifecycle": (_lifecycle, 13),
    "cloak": (_cloak, 74),
    "lights": (_lights, 15),
    "warp": (_warp, 14),
    "scope": (_scope, 22),
    "regions": (_regions, 7),
    "spv": (_spv, 13),
    "rowless": (_rowless, 4),
}


if __name__ == "__main__":
    import sys
    sys.exit(cv.run_recorder("tests/unit/test_render_half_vectors.py",
                             "render_half_vectors.json.gz", sys.argv[1:]))
