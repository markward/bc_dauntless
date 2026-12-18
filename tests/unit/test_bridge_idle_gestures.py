import random
from engine.bridge_idle_gestures import IdleGestureScheduler


class _Controller:
    """Retained only to satisfy the scheduler's call signature; the
    scheduler no longer submits through it."""
    def is_busy(self, ch):
        return False
    def submit(self, ch, clips, priority):
        raise AssertionError("scheduler must not call controller.submit anymore")


class _Char:
    def __init__(self, registrations, standing=1):
        self._random_animations = registrations
        self._render_instance = 1
        self._standing = standing
        self._animating = 0
        self.enqueued = []
    CAT_BREATHE = 0
    def IsStanding(self):
        return self._standing
    def IsHidden(self):
        return 0
    def IsMenuUp(self):
        return 1 if getattr(self, "_menu_up", False) else 0
    def IsAnimating(self):
        return self._animating
    def SetCurrentAnimation(self, play, category, flags=0, name=None, **kw):
        self.enqueued.append((play, category))


def _builder_returns_one_clip(monkeypatch):
    # Stub the SDK builder resolution so no real SDK import is needed.
    import engine.bridge_idle_gestures as mod
    monkeypatch.setattr(
        mod, "build_sequence_clips",
        lambda module_path, ch, anim_mgr: [("clip.nif", 1.0)],
    )


def test_fires_after_interval_and_submits_idle(monkeypatch):
    _builder_returns_one_clip(monkeypatch)
    sched = IdleGestureScheduler(random.Random(0), interval=(5.0, 5.0))
    ctrl = _Controller()
    ch = _Char([("Bridge.Characters.CommonAnimations.LookAroundConsole",)])

    sched.update(4.0, [ch], renderer=None, anim_mgr=None, controller=ctrl)
    assert ch.enqueued == []                        # not yet
    sched.update(2.0, [ch], renderer=None, anim_mgr=None, controller=ctrl)
    assert len(ch.enqueued) == 1
    play, category = ch.enqueued[0]
    assert category == 0                            # CAT_BREATHE
    assert play == [("clip.nif", 1.0)]


def test_respects_sitting_only_mode(monkeypatch):
    _builder_returns_one_clip(monkeypatch)
    sched = IdleGestureScheduler(random.Random(0), interval=(0.0, 0.0))
    ctrl = _Controller()
    from engine.appc.characters import CharacterClass
    standing_char = _Char(
        [("Bridge.Characters.CommonAnimations.Foo", CharacterClass.SITTING_ONLY)],
        standing=1,
    )
    sched.update(0.0, [standing_char], renderer=None, anim_mgr=None, controller=ctrl)
    assert standing_char.enqueued == []             # sitting-only skipped while standing


def test_skips_busy_character(monkeypatch):
    _builder_returns_one_clip(monkeypatch)
    sched = IdleGestureScheduler(random.Random(0), interval=(0.0, 0.0))
    ctrl = _Controller()
    ch = _Char([("Bridge.Characters.CommonAnimations.Foo",)])
    ch._animating = 1                                # RE self-gate: IsAnimating() -> 1
    sched.update(1.0, [ch], renderer=None, anim_mgr=None, controller=ctrl)
    assert ch.enqueued == []


def test_menu_up_officer_is_suppressed(monkeypatch):
    _builder_returns_one_clip(monkeypatch)
    sched = IdleGestureScheduler(random.Random(0), interval=(0.0, 0.0))
    ctrl = _Controller()
    ch = _Char([("Bridge.Characters.CommonAnimations.Foo",)])
    ch._menu_up = True                       # IsMenuUp() -> 1 (see _Char below)
    sched.update(1.0, [ch], renderer=None, anim_mgr=None, controller=ctrl)
    assert ch.enqueued == []                 # suppressed while menu is up


# ── build_sequence_clips: the canonical MissionLib-style sequence walk ───────
# Real App classes throughout — the walk's identity reads are cast-based
# (TGSequence_Cast / CharacterAction_Cast / TGAnimAction), so duck-typed fakes
# would not be recognised, exactly as in the native engine.

class _AnimMgr:
    def __init__(self, table):
        self._table = table
    def path_for(self, name):
        return self._table.get(name)


def _install_factory(monkeypatch, seq):
    import sys, types
    fake = types.ModuleType("fake_anim_mod")
    fake.Foo = staticmethod(lambda ch: seq)
    monkeypatch.setitem(sys.modules, "fake_anim_mod", fake)


def test_build_sequence_clips_reads_sdk_getduration(monkeypatch):
    # TGAnimAction extends TGTimedAction, whose SetDuration/GetDuration are
    # real SWIG surface (sdk App.py:2473-2474) — the SDK's explicit
    # per-gesture SetDuration (e.g. CommonAnimations.ShrugRight) must land in
    # the flattened clip list.
    import App
    from engine.bridge_idle_gestures import build_sequence_clips
    seq = App.TGSequence_Create()
    act = App.TGAnimAction_Create(None, "looking_left", 0, 0)
    act.SetDuration(2.5)
    seq.AppendAction(act)
    _install_factory(monkeypatch, seq)
    clips = build_sequence_clips(
        "fake_anim_mod.Foo", object(),
        _AnimMgr({"looking_left": "data/animations/looking_left.nif"}))
    assert clips == [("data/animations/looking_left.nif", 2.5)]


def test_build_sequence_clips_recurses_nested_sequences(monkeypatch):
    # MissionLib.GetVoiceLinesFromSequence idiom: an entry may itself be a
    # TGSequence (test with TGSequence_Cast, recurse, bound by GetNumActions).
    import App
    from engine.bridge_idle_gestures import build_sequence_clips
    inner = App.TGSequence_Create()
    inner.AppendAction(App.TGAnimAction_Create(None, "nod", 0, 0))
    outer = App.TGSequence_Create()
    outer.AppendAction(inner)
    _install_factory(monkeypatch, outer)
    clips = build_sequence_clips(
        "fake_anim_mod.Foo", object(),
        _AnimMgr({"nod": "data/animations/nod.nif"}))
    assert clips == [("data/animations/nod.nif", 0.0)]


def test_build_sequence_clips_flattens_play_animation_file(monkeypatch):
    # A CharacterAction in the walked sequence is read via the canonical
    # CharacterAction_Cast + GetActionType/GetDetail idiom. For
    # AT_PLAY_ANIMATION_FILE the detail is a bare registered clip name, so
    # path_for(detail) applies directly; there is no native duration (no such
    # getter on CharacterAction) — 0.0 lets the controller resolve the clip's
    # real length.
    import App
    from engine.bridge_idle_gestures import build_sequence_clips
    from engine.appc.ai import CharacterAction
    seq = App.TGSequence_Create()
    seq.AppendAction(App.CharacterAction_Create(
        None, CharacterAction.AT_PLAY_ANIMATION_FILE, "db_P_Point_C_P", None, 1))
    _install_factory(monkeypatch, seq)
    clips = build_sequence_clips(
        "fake_anim_mod.Foo", object(),
        _AnimMgr({"db_P_Point_C_P": "data/animations/point.nif"}))
    assert clips == [("data/animations/point.nif", 0.0)]


def test_build_sequence_clips_skips_non_animation_actions(monkeypatch):
    # Speak lines (and any other non-animation CharacterAction verb) must not
    # be flattened into the gesture clip list even when the anim manager could
    # resolve their detail string to a path — the walk filters on
    # GetActionType, it does not blindly path_for every detail.
    import App
    from engine.bridge_idle_gestures import build_sequence_clips
    from engine.appc.ai import CharacterAction
    seq = App.TGSequence_Create()
    seq.AppendAction(App.CharacterAction_Create(
        None, CharacterAction.AT_SAY_LINE, "E1M1_HELM_025", None, 1))
    _install_factory(monkeypatch, seq)
    clips = build_sequence_clips(
        "fake_anim_mod.Foo", object(),
        _AnimMgr({"E1M1_HELM_025": "data/animations/wrong.nif"}))
    assert clips == []


def test_build_sequence_clips_runs_the_builder_in_the_presentation_scope(
        monkeypatch):
    """An animation builder's own draws (37 SDK builders call
    GetRandomNumber, HitStanding on every player hit) come from the
    presentation generator: the bridge view and the frame rate never shift
    a gameplay roll (rng-map §0.3)."""
    import App
    from engine.appc import presentation_rng
    from engine.bridge_idle_gestures import build_sequence_clips
    seq = App.TGSequence_Create()
    act = App.TGAnimAction_Create(None, "lean_%d" % 0, 0, 0)
    seq.AppendAction(act)
    seen = []

    def builder(ch):
        seen.append(presentation_rng.in_scope())
        App.g_kSystemWrapper.GetRandomNumber(2)
        return seq

    import sys, types
    fake = types.ModuleType("fake_anim_mod")
    fake.Foo = builder
    monkeypatch.setitem(sys.modules, "fake_anim_mod", fake)
    import _dauntless_host as _h
    s1 = _h.rng_state()
    clips = build_sequence_clips("fake_anim_mod.Foo", object(),
                                 _AnimMgr({"lean_0": "lean_0.nif"}))
    assert clips == [("lean_0.nif", 0.0)]
    assert seen == [True]
    assert _h.rng_state() == s1


# --- Unused BC fidgets added to the idle rotation (OUR design) ---------------

_EG = "engine.bridge_extra_gestures."


class _Named(_Char):
    def __init__(self, name, registrations=(), standing=1):
        super().__init__(list(registrations), standing)
        self._name = name

    def GetCharacterName(self):
        return self._name


def test_extra_fidgets_by_officer():
    from engine.bridge_extra_gestures import extra_entries
    everyone = {_EG + "ShrugLeft", _EG + "ShakeHead"}

    def paths(name):
        return {e[0] for e in extra_entries(_Named(name))}

    assert paths("Felix") == everyone | {_EG + "HeadScratchFelix"}
    assert paths("Brex") == everyone | {_EG + "StretchSmall"}
    assert paths("Miguel") == everyone | {_EG + "StretchSmall"}
    assert paths("Kiska") == everyone
    assert paths("MaleExtra1") == everyone


def test_extra_fidgets_carry_no_posture_mode():
    """They key only arms, head and spine: the legs keep the officer's own
    seated or standing idle, so they play in either posture."""
    from engine.bridge_extra_gestures import extra_entries
    for e in extra_entries(_Named("Felix")):
        assert len(e) == 1, e


def test_scheduler_picks_from_sdk_and_extra_fidgets(monkeypatch):
    import engine.bridge_idle_gestures as mod
    picked = []
    monkeypatch.setattr(
        mod, "build_sequence_clips",
        lambda module_path, ch, anim_mgr: picked.append(module_path) or
        [("clip.nif", 0.0)])
    sdk = ("Bridge.Characters.CommonAnimations.TiltHeadLeft",)
    seen = set()
    for seed in range(40):
        picked.clear()
        ch = _Named("Felix", [sdk])
        IdleGestureScheduler(random.Random(seed), interval=(0.0, 0.0)).update(
            0.0, [ch], renderer=None, anim_mgr=None, controller=_Controller())
        seen.update(picked)
    assert sdk[0] in seen
    assert _EG + "HeadScratchFelix" in seen
    assert _EG + "ShrugLeft" in seen


def test_officer_without_a_name_still_gets_his_sdk_gestures(monkeypatch):
    _builder_returns_one_clip(monkeypatch)
    ch = _Char([("Bridge.Characters.CommonAnimations.Foo",)])
    IdleGestureScheduler(random.Random(0), interval=(0.0, 0.0)).update(
        0.0, [ch], renderer=None, anim_mgr=None, controller=_Controller())
    assert len(ch.enqueued) == 1


def test_extra_fidget_builders_load_their_clips():
    import App
    import engine.bridge_extra_gestures as eg
    from engine.appc.actions import TGAnimAction

    class _Ch:
        def GetAnimNode(self):
            return object()

    want = {"HeadScratchFelix": "Head_Scratch_Felix_L",
            "StretchSmall": "Stretch_S",
            "ShrugLeft": "shrug_left",
            "ShakeHead": "shake_head"}
    for func, clip in want.items():
        seq = getattr(eg, func)(_Ch())
        anims = [seq.GetAction(i) for i in range(seq.GetNumActions())
                 if isinstance(seq.GetAction(i), TGAnimAction)]
        assert [a._clip for a in anims] == [clip], func
        path = App.g_kAnimationManager.path_for(clip)
        assert path and path.lower().endswith(
            "data/animations/" + clip.lower() + ".nif"), (func, path)
