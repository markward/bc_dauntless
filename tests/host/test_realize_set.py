import engine.host_loop as hl


class _FakeRenderer:
    def __init__(self):
        self.loaded = []
        self.created = []
        self.destroyed = []
        self.transforms = {}
        self.interior_flags = []
        self._next = 1

    def load_model(self, nif_abs, tex_abs, *, interior=False, sibling_overlay_dirs=None):
        self.loaded.append((nif_abs, tex_abs))
        self.interior_flags.append(interior)
        return 100 + len(self.loaded)

    def create_bridge_instance(self, handle):
        iid = ("bridge", self._next); self._next += 1
        self.created.append(("bridge", handle, iid)); return iid

    def create_comm_instance(self, handle):
        iid = ("comm", self._next); self._next += 1
        self.created.append(("comm", handle, iid)); return iid

    def set_world_transform(self, iid, mat): self.transforms[iid] = mat
    def destroy_instance(self, iid): self.destroyed.append(iid)


def _bridge_set_with_geometry(nif="data/Models/Sets/DBridge/DBridge.nif"):
    from engine.appc.bridge_set import BridgeObjectClass, BridgeSet
    s = BridgeSet(); s.SetName("bridge")
    obj = BridgeObjectClass(nif)
    s.AddObjectToSet(obj, "bridge")
    return s, obj


def test_realize_set_loads_bridge_geometry_and_tags_instance():
    s, obj = _bridge_set_with_geometry()

    class _C:
        bridge_instance = None
        nif_to_handle = {}
        comm_instances_by_set = {}
        officer_instances = []
    c = _C(); r = _FakeRenderer()

    hl.realize_set(c, r, s, is_bridge=True)

    assert len(r.created) == 1
    kind, _handle, iid = r.created[0]
    assert kind == "bridge"
    assert obj.render_instance == iid
    assert c.bridge_instance == iid


def test_realize_set_loads_set_geometry_as_interior():
    s, obj = _bridge_set_with_geometry()

    class _C:
        bridge_instance = None
        nif_to_handle = {}
        comm_instances_by_set = {}
        officer_instances = []
    c = _C(); r = _FakeRenderer()

    hl.realize_set(c, r, s, is_bridge=True)

    assert r.interior_flags and all(r.interior_flags)


def test_realize_set_bridge_geometry_is_idempotent():
    s, obj = _bridge_set_with_geometry()

    class _C:
        bridge_instance = None
        nif_to_handle = {}
        comm_instances_by_set = {}
        officer_instances = []
    c = _C(); r = _FakeRenderer()

    hl.realize_set(c, r, s, is_bridge=True)
    hl.realize_set(c, r, s, is_bridge=True)   # same carrier -> no second instance
    assert len(r.created) == 1


def test_realize_set_realizes_bridge_viewscreen():
    from engine.appc.bridge_set import ViewScreenObject
    s, _obj = _bridge_set_with_geometry()
    vs = ViewScreenObject("data/Models/Sets/DBridge/DBridgeViewscreen.nif")
    s.SetViewScreen(vs)

    class _C:
        bridge_instance = None
        viewscreen_instance = None
        viewscreen_obj = None
        nif_to_handle = {}
        comm_instances_by_set = {}
        officer_instances = []
    c = _C()

    class _R(_FakeRenderer):
        def __init__(s2): super().__init__(); s2.vs_model = None
        def set_viewscreen_model(s2, h): s2.vs_model = h
    r = _R()

    hl.realize_set(c, r, s, is_bridge=True)

    assert vs.render_instance is not None
    assert c.viewscreen_instance == vs.render_instance
    assert c.viewscreen_obj is vs
    assert r.vs_model is not None      # registered for the RTT feed
    assert vs.IsOn()                   # defaults on (SDK doesn't SetIsOn on load)


def test_realize_set_viewscreen_is_idempotent():
    from engine.appc.bridge_set import ViewScreenObject
    s, _obj = _bridge_set_with_geometry()
    vs = ViewScreenObject("data/Models/Sets/DBridge/DBridgeViewscreen.nif")
    s.SetViewScreen(vs)

    class _C:
        bridge_instance = None
        viewscreen_instance = None
        viewscreen_obj = None
        nif_to_handle = {}
        comm_instances_by_set = {}
        officer_instances = []
    c = _C()

    class _R(_FakeRenderer):
        def __init__(s2): super().__init__(); s2.vs_model = None
        def set_viewscreen_model(s2, h): s2.vs_model = h
    r = _R()

    hl.realize_set(c, r, s, is_bridge=True)
    first_instance = vs.render_instance
    bridge_created_count = sum(1 for kind, _, _ in r.created if kind == "bridge")

    hl.realize_set(c, r, s, is_bridge=True)   # same ViewScreenObject -> no second instance

    assert vs.render_instance is first_instance
    assert sum(1 for kind, _, _ in r.created if kind == "bridge") == bridge_created_count


def test_realize_set_places_characters_with_pass_matching_set_kind(monkeypatch):
    # A comm set with one character must place it via create_comm_instance and
    # track it under the set name.
    from engine.appc.sets import SetClass
    from engine.appc.characters import CharacterClass

    s = SetClass(); s.SetName("StarbaseSet")
    s.SetBackgroundModel("data/Models/Sets/StarbaseControl/starbasecontrolRM.nif")
    liu = CharacterClass("body.nif", "head.nif"); liu.SetCharacterName("Liu")
    s.AddObjectToSet(liu, "Liu")

    placed = []
    # Stub the heavy skinned-assembly path: realize_set must call a single
    # helper per character; assert it receives create_comm_instance for comm.
    monkeypatch.setattr(hl, "_place_one_character",
                        lambda c, r, ch, set_name, is_bridge, **kw: placed.append((ch.GetCharacterName(), is_bridge)))

    class _C:
        bridge_instance = None
        viewscreen_instance = None
        viewscreen_obj = None
        nif_to_handle = {}
        comm_instances_by_set = {}
    hl.realize_set(_C(), _FakeRenderer(), s, is_bridge=False)
    assert placed == [("Liu", False)]


def test_realize_set_tears_down_prior_officers_on_bridge_re_realize():
    # Mission swap re-realizes the bridge set. The prior load's officer render
    # instances must be destroyed and officer_instances reset before re-placing,
    # otherwise they leak in the renderer and the list grows unbounded.
    s, _obj = _bridge_set_with_geometry()

    class _C:
        bridge_instance = None
        nif_to_handle = {}
        comm_instances_by_set = {}
        officer_instances = None
    c = _C(); r = _FakeRenderer()

    # Simulate a prior load having placed two officers.
    c.officer_instances = [("officer", 1), ("officer", 2)]

    hl.realize_set(c, r, s, is_bridge=True)

    # Both prior officer instances were torn down...
    assert ("officer", 1) in r.destroyed
    assert ("officer", 2) in r.destroyed
    # ...and the tracking list was reset (not the stale, growing list).
    assert ("officer", 1) not in c.officer_instances
    assert ("officer", 2) not in c.officer_instances


# ── BridgeRuntime wiring (engine.bridge_editor.runtime, spec
# 2026-10-09-bridge-pbr §7, §9) -- realize_set must attach/detach it as
# controller.bridge_instance is set/cleared, or the per-bridge lighting
# document (material overrides, spot lights, probe origin) never reaches the
# renderer for a bridge realized outside the host loop's own test coverage. ──

class _RecordingBridgeRuntime:
    def __init__(self):
        self.calls = []

    def attach(self, iid):
        self.calls.append(("attach", iid))

    def detach(self):
        self.calls.append(("detach",))


def test_realize_set_attaches_the_bridge_runtime_on_first_realize():
    s, _obj = _bridge_set_with_geometry()

    class _C:
        bridge_instance = None
        nif_to_handle = {}
        comm_instances_by_set = {}
        officer_instances = []
    c = _C(); c.bridge_runtime = _RecordingBridgeRuntime(); r = _FakeRenderer()

    hl.realize_set(c, r, s, is_bridge=True)

    assert c.bridge_runtime.calls == [("attach", c.bridge_instance)]


def test_realize_set_detaches_then_reattaches_the_bridge_runtime_on_rerealize():
    # Mission swap re-realizes the bridge set against a FRESH carrier (see
    # test_realize_set_tears_down_prior_officers_on_bridge_re_realize above):
    # the prior render instance is destroyed and a new one created. The
    # runtime must detach() at the moment bridge_instance is cleared to None
    # and attach(new_iid) once the replacement exists -- never leaving the
    # old bridge's material overrides/spots live on the new bridge.
    from engine.appc.bridge_set import BridgeObjectClass
    s, _first_obj = _bridge_set_with_geometry()

    class _C:
        bridge_instance = None
        nif_to_handle = {}
        comm_instances_by_set = {}
        officer_instances = []
    c = _C(); c.bridge_runtime = _RecordingBridgeRuntime(); r = _FakeRenderer()

    hl.realize_set(c, r, s, is_bridge=True)
    first_iid = c.bridge_instance
    c.bridge_runtime.calls.clear()

    # A brand-new carrier under the same "bridge" identifier (the old one is
    # replaced, not mutated) -- __dict__ has no render_instance, so the
    # geometry guard re-realizes exactly like a mission swap.
    new_obj = BridgeObjectClass("data/Models/Sets/DBridge/DBridge.nif")
    s.AddObjectToSet(new_obj, "bridge")

    hl.realize_set(c, r, s, is_bridge=True)
    second_iid = c.bridge_instance

    assert second_iid != first_iid
    assert c.bridge_runtime.calls[0] == ("detach",)
    assert c.bridge_runtime.calls[1] == ("attach", second_iid)


def test_realize_set_bridge_runtime_is_optional():
    """A bare controller fake with no bridge_runtime attribute at all (every
    other test in this file) must realize exactly as before -- the wiring is
    read with getattr(..., None), never assumed present."""
    s, _obj = _bridge_set_with_geometry()

    class _C:
        bridge_instance = None
        nif_to_handle = {}
        comm_instances_by_set = {}
        officer_instances = []
    c = _C(); r = _FakeRenderer()   # no bridge_runtime attribute

    hl.realize_set(c, r, s, is_bridge=True)   # must not raise

    assert c.bridge_instance is not None


def test_realize_all_sets_realizes_bridge_and_comm_sets(monkeypatch):
    import App as _App
    from engine.appc.sets import SetClass
    from engine.appc.bridge_set import BridgeObjectClass

    # Reset + register a bridge set and a comm set in the SetManager.
    _App.g_kSetManager._sets.clear()
    seen = []
    monkeypatch.setattr(hl, "realize_set",
                        lambda c, r, s, *, is_bridge, comm_set_id=None: seen.append((s.GetName(), is_bridge)))
    bridge = SetClass(); bridge.SetName("bridge")
    bridge.AddObjectToSet(BridgeObjectClass("b.nif"), "bridge")
    comm = SetClass(); comm.SetName("StarbaseSet"); comm.SetBackgroundModel("c.nif")
    _App.g_kSetManager.AddSet(bridge, "bridge")
    _App.g_kSetManager.AddSet(comm, "StarbaseSet")

    class _C:
        comm_set_ids = {}
    # Use a renderer that HAS create_comm_instance so the comm set is realized.
    hl.realize_all_sets(_C(), _FakeRenderer())
    assert ("bridge", True) in seen
    assert ("StarbaseSet", False) in seen


def test_realize_all_sets_assigns_stable_comm_set_ids_and_tags_instances(monkeypatch):
    """Each comm set gets a small positive id (sequential from 1), stored in
    controller.comm_set_ids[set_name], and every comm instance for that set is
    tagged via r.set_comm_set_id(iid, set_id). The bridge set gets no id."""
    import App as _App
    from engine.appc.sets import SetClass
    from engine.appc.bridge_set import BridgeObjectClass, BridgeSet_Create

    _App.g_kSetManager._sets.clear()
    # SDK LoadBridge builds the bridge with BridgeSet_Create; GetViewScreen is
    # BridgeSet surface only (BC's SetClass has none).
    bridge = BridgeSet_Create(); bridge.SetName("bridge")
    bridge.AddObjectToSet(BridgeObjectClass("b.nif"), "bridge")
    a = SetClass(); a.SetName("AlphaSet"); a.SetBackgroundModel("a.nif")
    b = SetClass(); b.SetName("BetaSet"); b.SetBackgroundModel("b2.nif")
    _App.g_kSetManager.AddSet(bridge, "bridge")
    _App.g_kSetManager.AddSet(a, "AlphaSet")
    _App.g_kSetManager.AddSet(b, "BetaSet")

    class _R(_FakeRenderer):
        def __init__(s2): super().__init__(); s2.tagged = []
        def set_comm_set_id(s2, iid, set_id): s2.tagged.append((iid, set_id))

    class _C:
        bridge_instance = None
        viewscreen_instance = None
        viewscreen_obj = None
        nif_to_handle = {}
        comm_instances_by_set = {}
        officer_instances = []
        comm_set_ids = {}
    c = _C(); r = _R()

    hl.realize_all_sets(c, r)

    # Comm sets got sequential positive ids; bridge got none.
    assert "bridge" not in c.comm_set_ids
    assert set(c.comm_set_ids.keys()) == {"AlphaSet", "BetaSet"}
    ids = sorted(c.comm_set_ids.values())
    assert ids == [1, 2]
    # Every comm instance is tagged with its set's id.
    for set_name, iids in c.comm_instances_by_set.items():
        sid = c.comm_set_ids[set_name]
        for iid in iids:
            assert (iid, sid) in r.tagged


def test_realize_all_sets_realizes_comm_set(monkeypatch):
    """create_comm_instance is a REQUIRED renderer binding (validated at boot),
    so realize_all_sets always reaches realize_set for a comm set with geometry.
    The old hasattr(r, 'create_comm_instance') skip-guard is gone (it was dead
    defensive cruft — a missing REQUIRED binding is a loud boot failure, not a
    silent skip). Both the bridge set and the comm set are realized."""
    import App as _App
    from engine.appc.sets import SetClass
    from engine.appc.bridge_set import BridgeObjectClass

    _App.g_kSetManager._sets.clear()
    seen = []
    monkeypatch.setattr(hl, "realize_set",
                        lambda c, r, s, *a, **k: seen.append(
                            (s.GetName(), k.get("is_bridge"))))

    bridge = SetClass(); bridge.SetName("bridge")
    bridge.AddObjectToSet(BridgeObjectClass("b.nif"), "bridge")
    comm = SetClass(); comm.SetName("StarbaseSet"); comm.SetBackgroundModel("c.nif")
    _App.g_kSetManager.AddSet(bridge, "bridge")
    _App.g_kSetManager.AddSet(comm, "StarbaseSet")

    class _Ctl:
        comm_set_ids = {}

    hl.realize_all_sets(_Ctl(), _FakeRenderer())

    # Bridge realized; comm set now realized too (REQUIRED binding always present).
    assert ("bridge", True) in seen
    assert ("StarbaseSet", False) in seen


# ── Comm-set (remote/look-at set) realization regressions ────────────────────
# A comm set is a plain SetClass with a background model (MissionLib.
# SetupBridgeSet). SetClass.__getattr__ returns a truthy _RendererStub for
# unknown attributes — which hid the comm geometry (see the __dict__ guard).

def _comm_set_with_geometry(name="StarbaseSet",
                            nif="data/Models/Sets/StarbaseControl/starbasecontrolRM.nif"):
    from engine.appc.sets import SetClass
    s = SetClass(); s.SetName(name)
    s.SetBackgroundModel(nif, 0, 0, 0)
    return s


class _CommCtl:
    bridge_instance = None
    nif_to_handle = {}
    comm_instances_by_set = {}
    comm_set_ids = {}
    officer_instances = []


def _comm_renderer():
    r = _FakeRenderer()
    r.set_comm_set_id = lambda *a, **k: None
    return r


def test_realize_set_comm_geometry_creates_instance_despite_setclass_getattr():
    """Regression: SetClass.__getattr__ returns a truthy stub for unknown attrs,
    so the old getattr(set, 'render_instance', None) guard was never None and the
    room geometry never realized (viewscreen rendered black). The __dict__ guard
    must let a fresh comm set realize its room."""
    s = _comm_set_with_geometry()
    c = _CommCtl(); c.comm_instances_by_set = {}; c.nif_to_handle = {}
    r = _comm_renderer()
    hl.realize_set(c, r, s, is_bridge=False, comm_set_id=1)
    comm = [x for x in r.created if x[0] == "comm"]
    assert len(comm) == 1, "comm room geometry instance was not created"
    assert c.comm_instances_by_set.get("StarbaseSet")


def test_realize_set_comm_geometry_is_idempotent():
    s = _comm_set_with_geometry()
    c = _CommCtl(); c.comm_instances_by_set = {}; c.nif_to_handle = {}
    r = _comm_renderer()
    hl.realize_set(c, r, s, is_bridge=False, comm_set_id=1)
    hl.realize_set(c, r, s, is_bridge=False, comm_set_id=1)
    comm = [x for x in r.created if x[0] == "comm"]
    assert len(comm) == 1, "second realize must reuse the room instance"


def test_realize_set_comm_texture_path_is_model_dir_high():
    """env_for is None for comm sets (SetupBridgeSet uses SetBackgroundModel, not
    LoadModel) — the texture search path must be <model_dir>/High, not the
    DBridge fallback (which holds only DBridge's textures). Now a mod-aware
    list of search dirs (paths.game_asset_dirs). With no mods configured it
    is the stock NIF folder (packs ship textures flat beside the NIF; no stock
    set has any there) then the stock <model_dir>/High, which stays LAST for
    the interior sibling policy (host_loop._set_texture_dirs)."""
    s = _comm_set_with_geometry()
    c = _CommCtl(); c.comm_instances_by_set = {}; c.nif_to_handle = {}
    r = _comm_renderer()
    hl.realize_set(c, r, s, is_bridge=False, comm_set_id=1)
    _nif_abs, tex_abs = r.loaded[0]
    assert isinstance(tex_abs, list)
    dirs = [d.replace("\\", "/") for d in tex_abs]
    assert len(dirs) == 2
    assert dirs[0].endswith("data/Models/Sets/StarbaseControl")
    assert dirs[-1].endswith("data/Models/Sets/StarbaseControl/High")


def test_realize_set_bridge_texture_dir_searches_mod_override(monkeypatch, tmp_path):
    """The env-truthy branch (is_bridge=True and ModelManager.LoadModel
    recorded a real env, per test_bridge_set_stubs.py:145-154's
    test_model_manager_load_model_records_env) is the COMMON case: DBridge
    and EBridge, the standard player bridges, always take it. Task 8's review
    found this branch unconverted — game_asset(env) is an exact-key lookup
    against a single mod FILE, and `env` here is a directory-shaped string
    ("data/Models/Sets/DBridge/High/"), so it could never equal a leaf-file
    key and the branch was structurally inert for mods no matter what a mod
    provided. Proves a mod file under that directory now surfaces as a
    search dir ahead of stock, mirroring the /High fallback branch above and
    the structurally-parallel viewscreen site."""
    import App
    from engine import mods, paths

    nif = "data/Models/Sets/DBridge/DBridge.nif"
    env = "data/Models/Sets/DBridge/High/"
    s, _obj = _bridge_set_with_geometry(nif)

    mod_file = (tmp_path / "mods" / "M" / "Data" / "Models" / "Sets"
                / "DBridge" / "High" / "hull.tga")
    mod_file.parent.mkdir(parents=True, exist_ok=True)
    mod_file.write_text("x")

    game_root = tmp_path / "g"
    monkeypatch.setattr(paths, "game_root", lambda: game_root)
    monkeypatch.setattr(mods, "_INDEX", mods.build_index(tmp_path / "mods"))
    # Hermetic: the project's real replacements overlay may hold DBridge
    # textures, which would (correctly) sort ahead of the mod dir.
    monkeypatch.setattr(paths, "project_asset_root", lambda: tmp_path / "no_assets")
    monkeypatch.setattr(mods, "_REPLACEMENTS", None)

    prior_env = App.g_kModelManager._env.get(nif)
    App.g_kModelManager.LoadModel(nif, None, env)
    try:
        class _C:
            bridge_instance = None
            nif_to_handle = {}
            comm_instances_by_set = {}
            officer_instances = []
        c = _C(); r = _FakeRenderer()

        hl.realize_set(c, r, s, is_bridge=True)

        _nif_abs, tex_abs = r.loaded[0]
        assert isinstance(tex_abs, list)
        assert tex_abs[0] == str(mod_file.parent)
        assert tex_abs[-1] == str(game_root / "data" / "Models" / "Sets"
                                  / "DBridge" / "High")
    finally:
        if prior_env is None:
            App.g_kModelManager._env.pop(nif, None)
        else:
            App.g_kModelManager._env[nif] = prior_env


def test_realize_set_bridge_texture_dirs_include_the_replacements_overlay(
        monkeypatch, tmp_path):
    """A mesh-fix texture op (bridge-shape-diff spec §6) names a .tga that may
    exist ONLY in the project's replacements overlay
    (native/assets/replacements/data/Models/Sets/DBridge/High/...). The C++
    loader searches only the dirs it is handed, so the bridge's texture
    search list must carry the overlay dir, ahead of stock."""
    import App
    from engine import mods, paths

    nif = "data/Models/Sets/DBridge/DBridge.nif"
    env = "data/Models/Sets/DBridge/High/"
    s, _obj = _bridge_set_with_geometry(nif)

    assets = tmp_path / "assets"
    overlay_tex = (assets / "replacements" / "data" / "Models" / "Sets"
                   / "DBridge" / "High" / "g_new_panel.tga")
    overlay_tex.parent.mkdir(parents=True)
    overlay_tex.write_bytes(b"tga")
    game_root = tmp_path / "g"
    monkeypatch.setattr(paths, "game_root", lambda: game_root)
    monkeypatch.setattr(paths, "project_asset_root", lambda: assets)
    monkeypatch.setattr(mods, "_REPLACEMENTS", None)
    monkeypatch.setattr(mods, "_INDEX", None)

    prior_env = App.g_kModelManager._env.get(nif)
    App.g_kModelManager.LoadModel(nif, None, env)
    try:
        class _C:
            bridge_instance = None
            nif_to_handle = {}
            comm_instances_by_set = {}
            officer_instances = []
        r = _FakeRenderer()

        hl.realize_set(_C(), r, s, is_bridge=True)

        _nif_abs, tex_abs = r.loaded[0]
        assert tex_abs[0] == str(overlay_tex.parent)
        assert tex_abs[-1] == str(game_root / "data" / "Models" / "Sets"
                                  / "DBridge" / "High")
    finally:
        mods._REPLACEMENTS = None
        if prior_env is None:
            App.g_kModelManager._env.pop(nif, None)
        else:
            App.g_kModelManager._env[nif] = prior_env


def test_realize_set_comm_tears_down_prior_instances_on_swap():
    """Mission swap re-realizes a comm set against a FRESH SetClass carrier
    (reset_sdk_globals cleared g_kSetManager._sets, so the next load enumerates
    new carriers). The prior load's comm instances — room geometry AND posed
    characters, both tracked under the set name — must be destroyed and the
    per-set list reset before re-realizing, or they orphan in the Pass::Comm
    scenegraph and comm_instances_by_set grows unbounded. Mirrors the bridge
    officer swap-teardown test (test_realize_set_tears_down_prior_officers...)."""
    c = _CommCtl(); c.comm_instances_by_set = {}; c.nif_to_handle = {}
    r = _comm_renderer()

    # First load: realize a comm set (creates the room geometry instance).
    s1 = _comm_set_with_geometry()
    hl.realize_set(c, r, s1, is_bridge=False, comm_set_id=1)
    first_geom = c.comm_instances_by_set["StarbaseSet"][0]
    assert len([x for x in r.created if x[0] == "comm"]) == 1
    # Simulate a posed character instance the first load also tracked here.
    c.comm_instances_by_set["StarbaseSet"].append(("comm", 99))

    # Swap: a brand-new SetClass carrier with the SAME set name (the old
    # carrier was dropped when _sets was cleared). Geometry guard sees a fresh
    # carrier (__dict__ has no render_instance) and re-realizes.
    s2 = _comm_set_with_geometry()
    hl.realize_set(c, r, s2, is_bridge=False, comm_set_id=1)

    # Every prior instance was torn down...
    assert first_geom in r.destroyed
    assert ("comm", 99) in r.destroyed
    # ...and the per-set list did NOT accumulate (only the fresh geometry iid).
    final = c.comm_instances_by_set["StarbaseSet"]
    assert len(final) == 1
    assert first_geom not in final
    assert ("comm", 99) not in final


# ── Hidden comm-set characters (Soams / Admiral Liu) ─────────────────────────
# Comm characters are hidden at load (mission SetHidden(1)) and un-hidden at
# runtime by MissionLib.ViewscreenOn -> SetHidden(0) when they hail. They must be
# assembled up front (invisible) and revealed per-frame from IsHidden(), else the
# room renders on the viewscreen but the character never does.

class _OfficerRenderer(_FakeRenderer):
    """Fake renderer implementing the skinned-officer assembly surface."""
    def __init__(self):
        super().__init__()
        self.visible = {}
        self.set_comm_set_id = lambda *a, **k: None
    def assemble_officer(self, *a, **k):
        iid = ("model", self._next); self._next += 1; return iid
    def set_instance_rest_pose(self, iid, idx, at_start): pass
    def set_visible(self, iid, vis): self.visible[iid] = vis
    def load_instance_clip(self, iid, nif): return -1
    def play_instance_idle(self, iid, idx): pass


def _stub_placement(monkeypatch, hidden):
    import engine.appc.bridge_placement as bp
    monkeypatch.setattr(bp, "capture_placement",
                        lambda ch: {"clip_nif": "data/animations/MiscEng02.NIF",
                                    "hidden": hidden, "sample_at_start": True})
    monkeypatch.setattr(bp, "capture_breathing", lambda ch: None)


def _hidden_comm_character(name="Soams"):
    from engine.appc.characters import CharacterClass
    ch = CharacterClass("body.nif", "head.nif")
    ch.SetCharacterName(name)
    ch.SetHidden(1)
    return ch


class _PlaceCtl:
    officer_instances = []
    comm_instances_by_set = {}


def test_place_one_hidden_comm_character_is_assembled_but_invisible(monkeypatch):
    _stub_placement(monkeypatch, hidden=True)
    ch = _hidden_comm_character()
    c = _PlaceCtl(); c.comm_instances_by_set = {}
    r = _OfficerRenderer()

    hl._place_one_character(c, r, ch, "MiscEng", is_bridge=False, comm_set_id=1)

    iid = ch._render_instance
    assert iid is not None, "hidden comm character must still be assembled"
    assert r.visible[iid] is False, "it must start invisible until the hail"


def test_place_one_hidden_bridge_character_is_skipped(monkeypatch):
    # Bridge officers explicitly hidden (E1M1 Picard in the turbolift) stay
    # unplaced — the comm-only exception must not leak to the bridge.
    _stub_placement(monkeypatch, hidden=True)
    ch = _hidden_comm_character("Picard")
    c = _PlaceCtl(); c.comm_instances_by_set = {}; c.officer_instances = []
    r = _OfficerRenderer()

    hl._place_one_character(c, r, ch, "bridge", is_bridge=True)

    assert getattr(ch, "_render_instance", None) is None
    assert r.created == [] and r.visible == {}


def test_sync_comm_character_visibility_tracks_is_hidden(monkeypatch):
    import App as _App
    from engine.appc.sets import SetClass

    _App.g_kSetManager._sets.clear()
    s = SetClass(); s.SetName("MiscEng")
    ch = _hidden_comm_character()
    ch._render_instance = ("model", 7)
    s.AddObjectToSet(ch, "Soams")
    _App.g_kSetManager.AddSet(s, "MiscEng")

    class _C:
        comm_set_ids = {"MiscEng": 1}
    c = _C(); r = _OfficerRenderer()

    # Hidden -> instance invisible.
    hl._sync_comm_character_visibility(c, r)
    assert r.visible[("model", 7)] is False

    # ViewscreenOn un-hides the hailing character -> next sync reveals it.
    ch.SetHidden(0)
    hl._sync_comm_character_visibility(c, r)
    assert r.visible[("model", 7)] is True


def test_realize_set_comm_load_failure_is_nonfatal():
    """A comm set is non-critical: a load_model failure must log+skip, not abort
    the mission load (which would take the whole bridge down with it)."""
    s = _comm_set_with_geometry()
    c = _CommCtl(); c.comm_instances_by_set = {}; c.nif_to_handle = {}

    class _BoomRenderer(_FakeRenderer):
        def load_model(self, *a, **kw):
            raise RuntimeError("texture not found: chair.tga")
    r = _BoomRenderer()
    r.set_comm_set_id = lambda *a, **k: None
    hl.realize_set(c, r, s, is_bridge=False, comm_set_id=1)   # must not raise
    assert [x for x in r.created if x[0] == "comm"] == []


def test_realize_comm_sets_realizes_late_created_set():
    """A comm set created AFTER mission load (E6M2's FedOutpostSet_Graff, built
    lazily by SetupGraffSet at dock time) must still be realized + get a
    comm_set_id — the per-tick _realize_comm_sets sweep. Without it the
    viewscreen shows a black void behind Graff."""
    import App
    from engine.appc.sets import SetClass_Create
    from engine.appc.characters import CharacterClass

    App.g_kSetManager._sets.clear()

    class _C:
        bridge_instance = None
        nif_to_handle = {}
        comm_instances_by_set = {}
        officer_instances = []
        comm_set_ids = {}
    c = _C(); r = _FakeRenderer()

    # Load-time pass: only the bridge exists -> no comm sets yet.
    hl.realize_all_sets(c, r)
    assert c.comm_set_ids == {}

    # LATE: a comm set with a background model appears (SetupGraffSet).
    graff = SetClass_Create(); graff.SetName("FedOutpostSet_Graff")
    graff.SetBackgroundModel("data/Models/Sets/FedOutpost/fedoutpost.nif", 0, 0, 0)
    App.g_kSetManager.AddSet(graff, "FedOutpostSet_Graff")

    before = len(r.created)
    hl._realize_comm_sets(c, r)                 # the per-tick sweep

    # It got a stable comm_set_id and its background was realized as a comm inst.
    assert c.comm_set_ids.get("FedOutpostSet_Graff") is not None
    assert len(r.created) > before
    assert r.created[-1][0] == "comm"

    # Idempotent: a second sweep does not re-create it.
    again = len(r.created)
    hl._realize_comm_sets(c, r)
    assert len(r.created) == again
    App.g_kSetManager._sets.clear()
