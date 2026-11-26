import _dauntless_host as _h

from engine.core.ids import TGObject
from engine.appc.events import TGEventHandlerObject

_current_game: "Game | None" = None


def _require_main(what: str) -> None:
    """The player and the current game are the native mirror's inputs
    (native_combat.push_player, which refuses off the main thread): their
    writers refuse there FIRST, before any Python state changes (T20 slice
    20-F1 fix round 1, Ruling CPA-84; no off-main caller exists)."""
    if not _h.is_main_thread():
        raise RuntimeError(
            "%s: off the main thread (the main thread only); nothing was "
            "written" % what)


def Game_GetCurrentGame() -> "Game | None":
    return _current_game


def _set_current_game(game: "Game | None") -> None:
    global _current_game
    _require_main("the current game's switch")
    _current_game = game
    _push_player()


def _push_player() -> None:
    """The current game's player into the native mirror (native App layer
    Stage 3c Task 11: articulation's player rule reads it there)."""
    from engine.appc import native_combat
    native_combat.push_player()


class Mission(TGEventHandlerObject):
    def __init__(self):
        super().__init__()
        self._friendly_group = None
        self._enemy_group = None
        self._neutral_group = None
        self._tractor_group = None
        self._script: str = ""
        self._database = None
        # The module this mission was loaded from ("Maelstrom.Episode7.E7M1.
        # E7M1"); "" until a loader sets it. mission_change reads it to decide
        # whether a warp's mission differs and to find the Terminate to call.
        self._module_name: str = ""

    def SetDatabase(self, db):
        """Load (or store) this mission's localization database and return it.

        SDK pattern (E1M1.py:260): ``g_pMissionDatabase =
        pMission.SetDatabase("data/TGL/Maelstrom/Episode 1/E1M1.tgl")`` — the
        binding loads the TGL and returns the database, which mission scripts
        keep for line lookups and which ``MissionLib.GetMissionDatabase()``
        re-fetches via ``GetDatabase()``. A string is loaded through
        ``g_kLocalizationManager`` (so mission VO text + voice wavs resolve);
        a pre-built database object is stored as-is. Mirrors
        ``CharacterClass.SetDatabase``. Without this the mission database is an
        unresolved stub, so every mission VO line collapses to zero duration.
        """
        if isinstance(db, str):
            try:
                import App
                self._database = App.g_kLocalizationManager.Load(db)
            except Exception:
                self._database = None
        else:
            self._database = db
        return self._database

    def GetDatabase(self):
        return self._database

    def GetScript(self) -> str:
        """Return the mission's script module name (e.g. 'Maelstrom.M1Basic').

        SDK call sites: MissionLib.py:3426/3455/4757, AI.Compound.CallDamageAI,
        Bridge/BridgeUtils.py, Multiplayer/MissionShared.py, mission scripts.
        Used to look up the active mission's Python module for callbacks like
        ``CallDamage`` referenced from BuilderAI sub-AI nodes.
        """
        return self._script

    def SetScript(self, script: str) -> None:
        self._script = script or ""

    def _make_group(self):
        from engine.appc.objects import ObjectGroup
        return ObjectGroup()

    def GetFriendlyGroup(self):
        if self._friendly_group is None:
            self._friendly_group = self._make_group()
        return self._friendly_group

    def GetEnemyGroup(self):
        if self._enemy_group is None:
            self._enemy_group = self._make_group()
        return self._enemy_group

    def GetNeutralGroup(self):
        if self._neutral_group is None:
            self._neutral_group = self._make_group()
        return self._neutral_group

    def GetTractorGroup(self):
        if self._tractor_group is None:
            self._tractor_group = self._make_group()
        return self._tractor_group

    def GetPrecreatedShip(self, script_name: str):
        return None

    def LoadDatabaseSound(self, db, name, flags: int = 2):
        # ScriptObject.LoadDatabaseSound on a Mission tags the sound with the
        # mission's script group (MissionLib.PreloadMissionLine relies on
        # GetGroup() being the mission script so a swap unloads it).
        from engine.audio.tg_sound import TGSoundManager
        return TGSoundManager.instance().LoadDatabaseSoundInGroup(
            db, name, self.GetScript(), flags)


class Episode(TGObject):
    def __init__(self):
        super().__init__()
        self._current_mission: Mission | None = None
        # Episode-level localization DB (Episode2.py:40 sets it via
        # SetDatabase); goal label lookups resolve through it. None until set.
        self._database = None
        # Registered mission objectives, in registration order. RegisterGoal
        # appends; RemoveGoal marks disabled. Recreated per mission (a fresh
        # Episode is built in host_loop._init_mission each load), so goals never
        # leak across a swap.
        self._goals: list[str] = []
        self._disabled_goals: set[str] = set()
        # Module this episode was loaded from; "" until a loader sets it
        # (see Mission._module_name).
        self._module_name: str = ""

    def GetCurrentMission(self) -> Mission | None:
        return self._current_mission

    def SetCurrentMission(self, mission: Mission) -> None:
        self._current_mission = mission

    def SetDatabase(self, db):
        """Load (or store) the episode's localization DB and return it. Mirrors
        Mission.SetDatabase. SDK: Episode2.Initialize does
        ``pEpisode.SetDatabase("data/TGL/Maelstrom/Episode 2/Episode2.tgl")``;
        MissionLib.RemoveGoal reads it back via GetDatabase() to label goal
        buttons."""
        if isinstance(db, str):
            try:
                import App
                self._database = App.g_kLocalizationManager.Load(db)
            except Exception:
                self._database = None
        else:
            self._database = db
        return self._database

    def GetDatabase(self):
        return self._database

    def LoadDatabaseSound(self, db, name, flags: int = 2):
        # Episode has no script group of its own; "" is fine (PreloadMissionLine
        # reassigns untagged preloaded sounds to the mission script group).
        from engine.audio.tg_sound import TGSoundManager
        return TGSoundManager.instance().LoadDatabaseSoundInGroup(
            db, name, "", flags)

    # ── Mission goals / objectives ──────────────────────────────────────────
    # BC's Appc.Episode_RegisterGoal/RemoveGoal add/disable buttons in the XO
    # "Objectives" bridge submenu (MissionLib.AddGoal -> RegisterGoal). Our
    # Episode never implemented them, so goals silently vanished. See
    # engine.appc.mission_goals for the submenu wiring.
    def RegisterGoal(self, goal_id) -> None:
        goal_id = str(goal_id)
        if goal_id not in self._goals:
            self._goals.append(goal_id)
        self._disabled_goals.discard(goal_id)
        from engine.appc import mission_goals
        mission_goals.add_goal_button(self._goal_label(goal_id), goal_id)

    def RemoveGoal(self, goal_id) -> None:
        goal_id = str(goal_id)
        self._disabled_goals.add(goal_id)
        from engine.appc import mission_goals
        mission_goals.disable_goal_button(self._goal_label(goal_id))

    def GetNumGoals(self) -> int:
        return len(self._goals)

    def GetGoals(self) -> list[str]:
        """Active (non-disabled) goal string IDs, in registration order."""
        return [g for g in self._goals if g not in self._disabled_goals]

    def _goal_label(self, goal_id: str) -> str:
        from engine.appc import mission_goals
        mission_db = (self._current_mission.GetDatabase()
                      if self._current_mission is not None else None)
        # Episode DB first (RemoveGoal keys off it), then mission DB, then raw.
        return mission_goals.goal_label(goal_id, self._database, mission_db)

    def AddPersistentModule(self, module_name: str) -> None:
        # SDK Episode.AddPersistentModule(name) — prevents module unload between
        # missions (HelmMenuHandlers.py:31, BridgeHandlers.py, et al.).
        # Headless: no module lifecycle management — accept and ignore.
        pass

    def LoadMission(self, name: str, start_event=None) -> "Mission":
        """SDK Episode.LoadMission. While a mission runs this is a mission
        change (spec §2 "One mission-change path"); otherwise -- boot, or the
        next episode's Initialize inside a change -- a raw load."""
        from engine.core import mission_change
        if mission_change.is_running_mission(Game_GetCurrentGame()):
            mission_change.change(mission=name)
            return self.GetCurrentMission()
        return self._load_mission_raw(name, start_event)

    def _load_mission_raw(self, name: str, start_event=None) -> "Mission":
        """Load and initialize a mission, then post its start event.

        SDK chain: QuickBattleEpisode.Initialize calls
        ``pEpisode.LoadMission("QuickBattle.QuickBattle", pMissionStartEvent)``.
        Mirrors host_loop._init_mission: import the module, create a Mission,
        wire it as current, run optional PreLoadAssets then Initialize, then
        target ``start_event`` at this episode (matching the SDK, which sets the
        event's destination to the episode) and post it to the event manager.

        This is the PRODUCTION campaign mission-load path: reached through
        Episode.LoadMission directly (a raw/boot load) and through
        engine.core.mission_change.change() (a mid-campaign change while a
        mission is already running). Imports via
        sensor_mission_guards.install_after_import, not a raw
        importlib.import_module -- host_loop._init_mission (the dev-loader
        path) is the only OTHER mission importer, and both must re-apply the
        guards right after the import or E5M2.ShipIdentified is never
        wrapped on whichever one skips it (Task 5 review, finding 1: this
        path was the one that skipped it).
        """
        import App
        from engine.appc import sensor_mission_guards

        module = sensor_mission_guards.install_after_import(name)

        mission = Mission()
        mission._module_name = name
        self.SetCurrentMission(mission)

        if hasattr(module, "PreLoadAssets"):
            module.PreLoadAssets(mission)
        module.Initialize(mission)

        # Register localized object display names (campaign/episode/mission TGLs
        # -> GetDisplayName) so the Hail menu + target list show "Vesuvi 6 -
        # Haven" / "Haven Facility" rather than raw internal names. Mirrors the
        # dev-picker path in host_loop._init_mission.
        try:
            from engine.appc import display_names
            display_names.apply_display_names()
        except Exception:
            pass

        if start_event is not None:
            # Mirrors _init_mission / the SDK: ET_MISSION_START targets the
            # episode (QuickBattleEpisode sets SetDestination(pEpisode) before
            # the load; re-assert it here so callers that don't can still rely
            # on episode-targeted dispatch).
            start_event.SetDestination(self)
            App.g_kEventManager.AddEvent(start_event)

        return mission


# ── Global AI / game difficulty ────────────────────────────────────────────────
# Game_GetDifficulty() returns the active difficulty index (0=EASY, 1=MEDIUM,
# 2=HARD). It drives both the AI behaviour-flag prefix in AI.Compound.BasicAttack
# (Easy_/""/Hard_) and the offensive/defensive multiplier accessors below, so it
# is the single knob behind the Configuration > Gameplay > AI Difficulty setting.
# Defaults to MEDIUM to match the original engine's headless behaviour.
_difficulty: int = 1  # MEDIUM


def Game_GetDifficulty() -> int:
    return _difficulty


def Game_SetDifficulty(level: int) -> None:
    """Set the global difficulty index, clamped to [EASY, HARD] (0..2)."""
    global _difficulty
    _difficulty = max(0, min(2, int(level)))


# ── Difficulty multipliers ─────────────────────────────────────────────────────
# Mission scripts call Game_SetDifficultyMultipliers(off_easy, off_med, off_hard,
# def_easy, def_med, def_hard) at mission init (e.g. E6M1.py:159) to tune damage
# scaling.  Get*DifficultyMultiplier() returns the active value for the current
# Game_GetDifficulty().  Defaults are 1.0 across the board (no scaling) — matches
# Appc's pre-init behaviour from loadspacehelper.py:154-155 which calls these
# unconditionally and would multiply by 1.0 with no SetDifficultyMultipliers call.
_difficulty_offensive: list[float] = [1.0, 1.0, 1.0]
_difficulty_defensive: list[float] = [1.0, 1.0, 1.0]


def Game_SetDifficultyMultipliers(
    off_easy: float, off_med: float, off_hard: float,
    def_easy: float, def_med: float, def_hard: float,
) -> None:
    global _difficulty_offensive, _difficulty_defensive
    _difficulty_offensive = [float(off_easy), float(off_med), float(off_hard)]
    _difficulty_defensive = [float(def_easy), float(def_med), float(def_hard)]


def Game_SetDefaultDifficultyMultipliers() -> None:
    global _difficulty_offensive, _difficulty_defensive
    _difficulty_offensive = [1.0, 1.0, 1.0]
    _difficulty_defensive = [1.0, 1.0, 1.0]


def Game_GetOffensiveDifficultyMultiplier() -> float:
    return _difficulty_offensive[Game_GetDifficulty()]


def Game_GetDefensiveDifficultyMultiplier() -> float:
    return _difficulty_defensive[Game_GetDifficulty()]


class Game(TGObject):
    EASY = 0
    MEDIUM = 1
    HARD = 2

    def __init__(self):
        super().__init__()
        self._current_episode: Episode | None = None
        self._player = None
        self._player_camera = None   # lazy MainPlayerCamera (GetPlayerCamera)
        self._preload_done_event = None
        self._database = None

    def SetDatabase(self, db):
        """Load (or store) the campaign-level localization database and return
        it. SDK: the campaign module's Initialize calls
        ``pGame.SetDatabase("data/TGL/Maelstrom/Maelstrom.tgl")``
        (Maelstrom.py:40). This DB holds cross-episode object display names
        (Haven -> "Vesuvi 6 - Haven", Facility -> "Haven Facility"); the
        display-name pass reads it back via GetDatabase(). Mirrors
        Episode/Mission.SetDatabase."""
        if isinstance(db, str):
            try:
                import App
                self._database = App.g_kLocalizationManager.Load(db)
            except Exception:
                self._database = None
        else:
            self._database = db
        return self._database

    def GetDatabase(self):
        return self._database

    def GetCurrentEpisode(self) -> Episode | None:
        return self._current_episode

    def SetCurrentEpisode(self, episode: Episode) -> None:
        self._current_episode = episode

    def LoadEpisode(self, name: str) -> "Episode":
        """SDK Game.LoadEpisode. While a mission runs this is a mission change
        (E2M6's and E5M4's direct loads must not stack on the live mission);
        otherwise a raw load."""
        from engine.core import mission_change
        if mission_change.is_running_mission(self):
            mission_change.change(episode=name)
            return self.GetCurrentEpisode()
        return self._load_episode_raw(name)

    def _load_episode_raw(self, name: str) -> "Episode":
        """Load and initialize an episode.

        SDK chain: QuickBattleGame.Initialize calls
        ``pGame.LoadEpisode("QuickBattle.QuickBattleEpisode")``. Import the
        module, create an Episode, wire it as this game's current episode, then
        run the module's Initialize (which in turn calls LoadMission, completing
        the synchronous Game -> Episode -> Mission cascade).
        """
        import importlib

        module = importlib.import_module(name)

        episode = Episode()
        episode._module_name = name
        self.SetCurrentEpisode(episode)

        module.Initialize(episode)

        return episode

    def SetPreLoadDoneEvent(self, event) -> None:
        """Store the event the engine fires once pre-load (asset streaming)
        finishes. SDK Game.SetPreLoadDoneEvent. The host main loop reads and
        posts it later; this only stores it."""
        self._preload_done_event = event

    def GetPlayer(self):
        return self._player

    def SetPlayer(self, player) -> None:
        _require_main("Game.SetPlayer")
        self._player = player
        if self is _current_game:
            _push_player()
        from engine.appc import contact_refresh
        contact_refresh.mark_dirty("set_player")
        # Camera.MakePlayerCamera_PlayerChanged's table (Camera.py:685-703):
        # anchor every player-relative camera mode on the new player.
        if player is not None:
            cam = self.GetPlayerCamera()
            for _mode_name, _attr in (
                ("Chase", "Target"), ("Target", "Source"),
                ("ReverseChase", "Target"), ("ZoomTarget", "Source"),
                ("Map", "Target"), ("WideTarget", "Source"),
                ("FreeOrbit", "Target"), ("DropAndWatch", "Target"),
                ("ViewscreenZoomTarget", "Source"),
                ("ViewscreenForward", "Target"), ("ViewscreenBack", "Target"),
                ("ViewscreenLeft", "Target"), ("ViewscreenRight", "Target"),
                ("ViewscreenUp", "Target"), ("ViewscreenDown", "Target"),
                ("FirstPerson", "Target"), ("TorpCam", "Target"),
                ("CinematicReverseTarget", "Target"),
            ):
                _mode = cam.GetNamedCameraMode(_mode_name)
                if _mode is not None:
                    _mode.SetAttrIDObject(_attr, player)
        # BC fires ET_SET_PLAYER when the current player is assigned so the
        # HelmMenuHandlers broadcast handlers (OrbitMenuPlayerChanged et al.)
        # (re)wire per-player state and repopulate the Orbit/Nav menus from the
        # player's set. By the time the SDK calls SetPlayer the ship is already
        # in its set (MissionLib.CreatePlayerShip: CreateShip-into-set THEN
        # SetPlayer), so OrbitMenuPlayerChanged -> SetupOrbitMenuFromSet
        # (GetPlayerSet()) populates immediately. Guarded: during early boot /
        # tests the event surface may be absent — repopulation re-runs on the
        # next SetPlayer / mission swap.
        if player is not None:
            # Attach the bridge officers BEFORE the broadcast, as Appc ran
            # LoadBridge.ConfigureForShip on player assignment: the
            # ET_SET_PLAYER listeners must register their player handlers on
            # top of the officers' (bridge_officers.configure_for_player).
            from engine.bridge_officers import configure_for_player
            configure_for_player(player)
            try:
                import App
                evt = App.TGEvent_Create()
                evt.SetEventType(App.ET_SET_PLAYER)
                App.g_kEventManager.AddEvent(evt)
            except Exception:
                pass

    # SDK uses both spellings; GetCurrentPlayer is the module-exposed form.
    GetCurrentPlayer = GetPlayer
    SetCurrentPlayer = SetPlayer

    def GetPlayerCamera(self):
        """BC's "MainPlayerCamera" (Camera.MakePlayerCamera), the SpaceCamera
        that follows the player ship and feeds the bridge viewscreen. Our shim
        never runs MakePlayerCamera, so lazily create a real CameraObjectClass
        the SDK camera-mode surface can drive: MissionLib.ViewscreenWatchObject
        needs GetNamedCameraMode("ViewscreenZoomTarget") + AddModeHierarchy to
        run against a real mode instead of TGObject's truthy _Stub."""
        if self._player_camera is None:
            from engine.appc.bridge_set import CameraObjectClass, _NiFrustum
            from engine.appc.camera_modes import CameraMode_Create
            from engine.appc.math import TGMatrix3
            # Identity object frame (forward +Y, up +Z) — the seed pose pushed
            # modes sweep from. Not CameraObjectClass_Create: that converts an
            # SDK angle-axis set-camera pose, which this stand-in is not.
            self._player_camera = CameraObjectClass(
                "MainPlayerCamera", (0.0, 0.0, 0.0), TGMatrix3(),
                _NiFrustum(), 1.0, 800.0)
            cam = self._player_camera
            # MakePlayerCamera's four always-invalid markers: bare Chase modes
            # never given a Target (Camera.py:624-628).
            for _name in ("InvalidViewscreen", "InvalidSpace",
                          "InvalidCinematic", "InvalidMap"):
                cam.AddNamedCameraMode(_name, CameraMode_Create("Chase", cam))
            # Default fallback edges, verbatim Camera.py:630-646.
            for _parent, _child in (
                ("InvalidViewscreen", "ViewscreenZoomTarget"),
                ("ViewscreenZoomTarget", "ViewscreenForward"),
                ("InvalidSpace", "Target"),
                ("Target", "Chase"),
                ("ZoomTarget", "Chase"),
                ("InvalidCinematic", "DropAndWatch"),
                ("TorpCam", "Chase"),
                ("CinematicReverseTarget", "Chase"),
                ("InvalidMap", "Map"),
            ):
                cam.AddModeHierarchy(_parent, _child)
        return self._player_camera

    def GetPlayerSet(self):
        """Return the App set containing the player ship, or None.

        SDK Conditions/FriendliesInPlayerSetStronger.py:88 calls
        ``pSet = pGame.GetPlayerSet()`` (null-guarded) to scope its friendly /
        enemy strength tally to the player's current set. We resolve the set
        from the player ship's ``GetContainingSet()`` (ObjectClass tracks the
        set it was added to via SetClass.AddObjectToSet). With no player ship —
        or a player not in any set — return None, matching the SDK's tolerance
        of a None result.
        """
        player = self.GetCurrentPlayer()
        if player is None:
            return None
        get_set = getattr(player, "GetContainingSet", None)
        if get_set is None:
            return None
        return get_set()

    def GetPlayerGroup(self):
        # SDK App.py:3712 — returns an ObjectGroup of ships owned by the player.
        # BridgeHandlers/HelmMenuHandlers.AddFleetCommandHandlers call this to
        # register entered-set event handlers; null-guarded at every call site.
        # Headless: no player group — return None so the if-guards skip cleanly.
        return None

    def LoadSound(self, path: str, name: str, loadspec: int):
        # Late import: engine.audio depends on the native extension which may
        # not be ready at game.py import time.
        from engine.audio.tg_sound import TGSoundManager, TGSound
        mgr = TGSoundManager.instance()
        snd = mgr.LoadSound(path, name, loadspec)
        # Appc Game_LoadSound never returns None — it hands back a valid (silent)
        # handle even when the asset is missing or the backend is down, and the
        # SDK chains .SetVolume() on the result unconditionally
        # (LoadTacticalSounds.py:23/29). Register a real-but-unloaded TGSound so
        # that chain works headless. Mirrors LoadSoundInGroup's contract.
        if snd is None:
            positional = (loadspec == TGSound.LS_3D)
            snd = mgr.GetSound(name) or TGSound(name, positional)
            mgr._sounds[name] = snd
        return snd

    def LoadSoundInGroup(self, path: str, name: str, group: str):
        # Late import: engine.audio depends on the native extension which may
        # not be ready at game.py import time.
        from engine.audio.tg_sound import TGSoundManager
        return TGSoundManager.instance().LoadSoundInGroup(path, name, group)

    def LoadDatabaseSoundInGroup(self, db, name, group, flags: int = 0):
        # Resolve a TGL sound key to its wav filename and register it in
        # `group`. The SDK's universal pattern gates on GetSound() before and
        # after this call (MissionLib.py:681, EngineerCharacterHandlers.py),
        # so a missing key registering nothing is exactly BC's bail behaviour.
        from engine.audio.tg_sound import TGSoundManager
        return TGSoundManager.instance().LoadDatabaseSoundInGroup(
            db, name, group, flags)

    def LoadDatabaseSound(self, db, name, flags: int = 2):
        # ScriptObject.LoadDatabaseSound: same as the grouped form but the
        # group defaults to the object's own group string. Game has no stored
        # group, so "" (PreloadMissionLine reassigns "" sounds to the mission).
        from engine.audio.tg_sound import TGSoundManager
        return TGSoundManager.instance().LoadDatabaseSoundInGroup(
            db, name, "", flags)


def Game_GetCurrentPlayer():
    """Return the player ship for the current Game, or None.

    SDK call sites (110+ across MissionLib, BridgeHandlers, TacticalInterface*,
    Camera, mission scripts) follow the pattern:
        pPlayer = App.Game_GetCurrentPlayer()
        if pPlayer:
            ...
    Headless harness runs without creating a player ship, so this returns
    None and the guarded branches skip cleanly.
    """
    if _current_game is None:
        return None
    return _current_game.GetCurrentPlayer()


def Game_SetCurrentPlayer(player) -> None:
    # Setting the current player implies an active game. The real host creates
    # a Game during mission init (host_loop _set_current_game), but direct
    # callers (e.g. the warp end-to-end path / tests) may set a player before
    # any Game exists. Lazily create one so the player is never silently
    # dropped — otherwise Game_GetCurrentPlayer() would return None and the
    # warp executor's player lookup would no-op.
    if _current_game is None:
        # The switch's rule FIRST, before the Game is built (an id-registry
        # entry): T20 slice 20-Xa, 20-F1 re-review O-3.
        _require_main("the current game's switch")
        _set_current_game(Game())
    _current_game.SetCurrentPlayer(player)
