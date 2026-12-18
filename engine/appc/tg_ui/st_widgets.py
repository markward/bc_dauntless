"""ST stylized widgets — headless subclasses of the characters.py menu
primitives plus the SortedRegionMenu module-function registry.

Warp/set-course *behaviour* is out of scope (spec non-goal); these classes
exist so Bridge/*MenuHandlers.CreateMenus() completes with real objects.
"""
from engine.appc.characters import STButton, STMenu
from engine.appc.tg_ui.widgets import TGPane
from engine.appc.radar import _RadarDisplay
from engine.appc.windows import _STStylizedWindow


class STCharacterMenu(STMenu):
    """Crew-interaction submenu (Hail list, character dialog root)."""

    def __init__(self, label: str = ""):
        super().__init__(label)
        self._sub_pane: "STSubPane | None" = None

    def GetSubPane(self) -> "STSubPane":
        # SDK TacticalMenuHandlers.CreateOrdersStatusDisplay:644 calls
        # App.STSubPane_Cast(pPopupMenu.GetSubPane()).SetExpandToFillParent(0)
        # to opt out of the sub-pane's fill-to-parent layout behaviour.
        # Headless: return a stable STSubPane so the cast succeeds.
        if self._sub_pane is None:
            self._sub_pane = STSubPane()
        return self._sub_pane

    def Open(self, *_args) -> None:   pass
    def Close(self, *_args) -> None:  pass
    def GetDesiredSize(self, size_out=None) -> None:
        # TacticalMenuHandlers:673,677: pMenu.GetDesiredSize(kSize)
        # kSize is an App.NiPoint2; set x/y to 0.0 to avoid layout errors.
        if size_out is not None and hasattr(size_out, "x"):
            size_out.x = 0.0
            size_out.y = 0.0

    # ── Sibling traversal ──
    # TacticalMenuHandlers.UpdateOrderMenus/CallFuncOnMenuAndChildren walk
    # g_pTacticsStatusUIMenu/g_pManeuversStatusUIMenu (STCharacterMenu
    # instances built by CreateOrderMenu) with
    # `pChild = pMenu.GetFirstChild(); while pChild: ... pChild =
    # pMenu.GetNextChild(pChild)`. STMenu (the base class) has no
    # GetFirstChild/GetNextChild, so those calls resolved to a truthy
    # _Stub (TGObject's catch-all, since removed) and the `while pChild:` loop never
    # terminated (confirmed live: Sub-step 3a probe hung). Mirrors
    # STTargetMenu's identical override in engine/appc/target_menu.py.
    def GetFirstChild(self):
        return self._children[0] if self._children else None

    def GetLastChild(self):
        return self._children[-1] if self._children else None

    # GetNthChild lives on STMenu now (it is TGPane surface, and
    # SortedRegionMenu needs it too). TacticalMenuHandlers.GetOrderString:1908
    # depends on it here: without it the current-order lookup fell through to
    # a truthy _Stub, the disabled-order fallback never ran, and for the two
    # attack orders StartPlayerAI bailed at :1838 -- the tactical officer
    # never engaged.

    def GetNextChild(self, child):
        try:
            i = self._children.index(child)
        except ValueError:
            return None
        return self._children[i + 1] if i + 1 < len(self._children) else None

    def GetPrevChild(self, child):
        try:
            i = self._children.index(child)
        except ValueError:
            return None
        return self._children[i - 1] if i > 0 else None


class STToggle(STButton):
    """Two-state button (on/off). State sink in Phase 2 headless tier."""

    def __init__(self, label: str = "", event=None, flags: int = 0):
        super().__init__(label, event, flags)
        self._toggled = False

    def SetToggled(self, *args) -> None:    self._toggled = True
    def SetNotToggled(self, *args) -> None: self._toggled = False
    def IsToggled(self) -> int:             return 1 if self._toggled else 0
    def GetToggleState(self) -> int:        return self.IsToggled()


# Where the player drops out of warp when a mission has not said otherwise.
# BC names it in LinkMenuToPlacement's own docstring (MissionLib.py:2636):
# "Links one of the helm menu buttons to a placement other than the default
# 'Player Start'." Every Systems/*/<name>.py placement file defines one.
DEFAULT_ARRIVAL_PLACEMENT = "Player Start"


class STWarpButton(STButton):
    """Warp trigger button — stores config; warp execution is a follow-up."""

    def __init__(self, label: str = "", event=None, flags: int = 0):
        super().__init__(label, event, flags)
        self._warp_time = 0.0
        self._course_menu = None
        self._destination = None
        self._placement_name = DEFAULT_ARRIVAL_PLACEMENT
        self._mission_name = ""
        self._episode_name = ""
        self._mission_destination = None
        # BC's five warp-button queues (SDK App.py:8723-8738). Missions fill them
        # from their ET_WARP_BUTTON_PRESSED handlers (E6M5:2672 queues the
        # Episode 7 cutscene BeforeDuring; E4M5:1646 AddActionAfterWarp(seq, 0.0)).
        # The C++ that merged them into the warp is not in the SDK; where each
        # plays is spec §1's table (inferred from WarpSequence.SetupSequence).
        self._queues = {k: [] for k in ("before", "before_during", "during", "after_during", "after")}

    def SetWarpTime(self, t) -> None:     self._warp_time = float(t)
    def GetWarpTime(self) -> float:       return self._warp_time
    def SetCourseMenu(self, m) -> None:   self._course_menu = m
    def GetCourseMenu(self):              return self._course_menu

    # Destination is read in SDK truth-branches and string comparisons
    # (BridgeHandlers.py:1409, E6M1/E6M5/E7M6 warp handlers) — must be a
    # real falsy default, never a truthy _Stub.
    #
    # FOUR args, not one. E6M5.py:2666 and E7M6.py:996 pass the full form
    # (module, mission, placement, episode); E7M1.py:2792 passes two. Against
    # a one-arg signature all three raise TypeError *inside a broadcast
    # handler*, which swallows the exception — so the episode transition
    # half-ran with no visible error.
    def SetDestination(self, dest, mission_name=None, placement_name=None,
                       episode_name=None) -> None:
        self._destination = dest
        self._mission_name = str(mission_name) if mission_name else ""
        self._episode_name = str(episode_name) if episode_name else ""
        if placement_name:
            self.SetPlacementName(placement_name)
        # Latch (engine-only, see set_player_destination).
        self._mission_destination = dest

    def GetDestination(self):                return self._destination

    # "Enable warp button if it has a destination" — BC's own rule, stated in
    # BridgeUtils.RestoreWarpButton. HelmMenuHandlers creates this button and
    # never enables it, and the SDK only ever RESTORES it after a mission
    # deliberately barred warp, so the engine is what held the invariant.
    #
    # Unimplemented, the button was live with no course plotted. Clicking it
    # greyed the Helm menu (warp_button.engage, matching WarpPressed) while
    # execute_warp no-opped for want of a destination — and the re-enable is
    # scheduled INSIDE the warp sequence, so the menu never came back.
    #
    # An explicit SetDisabled still wins: BridgeUtils.DisableWarpButton bars
    # warp mid-mission with a course still plotted (E3M2:1163, inside the
    # nebula), and that bar has to outrank merely having somewhere to go.
    def IsEnabled(self) -> int:
        return 1 if (self._enabled and self._destination) else 0

    # --- engine-only, deliberately snake_case: NOT published SDK surface ---
    # A mission names its own destination by calling SetDestination above
    # (E3M2.py:2124 -> "Systems.Vesuvi.Vesuvi4"). Reading GetDestination() to
    # find it would work only until the player clicked any other row in the
    # star map, since that overwrites the same field. So the player's own
    # selection comes in HERE and leaves the latch alone, and the mission's
    # intent survives the player browsing.
    #
    # This split is OUR design, not recovered BC behaviour: the original
    # engine had no star map to browse, so it never needed to tell the two
    # writers apart.
    def set_player_destination(self, dest) -> None:
        self._destination = dest
        # A player pick never inherits a mission's SetDestination mission name
        # (E3M2.py:2124 et al.) or the previous course's Set Course menu
        # mission/episode. set_course_placement re-applies the NEW menu's
        # names right after this call; a plain course leaves both cleared.
        self._mission_name = ""
        self._episode_name = ""

    def get_mission_destination(self):
        return self._mission_destination

    # engine-only: the player has arrived at ``dest``. A course still naming
    # it is spent -- left set, Warp stayed live and jumped to the same place
    # again (Mark, 2026-10-20). A course plotted since the warp engaged names
    # somewhere else and is kept; so is a mission latch naming somewhere else.
    # The SDK never clears this field; BridgeHandlers.HelmUpdateToolTip's
    # no-destination branch (:1421) says BC's C++ did (where: inferred).
    def clear_course(self, dest) -> None:
        if dest and self._destination == dest:
            self._destination = None
            self._mission_name = ""
            self._episode_name = ""
        if dest and self._mission_destination == dest:
            self._mission_destination = None

    def get_mission_name(self) -> str:
        return self._mission_name

    def get_episode_name(self) -> str:
        return self._episode_name

    # engine-only: the Set Course menu's own mission/episode markers
    # (SortedRegionMenu.SetMissionName/SetEpisodeName) carried onto the button
    # by warp.set_course_placement — the same carry BC's SortedRegionMenu
    # course buttons did directly, before the CEF Set Course modal replaced
    # them (see set_course_placement's docstring).
    def set_course_mission(self, mission_name, episode_name) -> None:
        self._mission_name = str(mission_name or "")
        self._episode_name = str(episode_name or "")

    # Where THIS course drops the player out of warp. Real published surface
    # (sdk/.../App.py:8738 STWarpButton_SetPlacementName). The button is the
    # carrier: the course menu owns the mission's choice, the button holds it
    # from the moment a course is set until the warp actually runs.
    def SetPlacementName(self, name) -> None:
        self._placement_name = (str(name) if name
                                else DEFAULT_ARRIVAL_PLACEMENT)

    def GetPlacementName(self) -> str:
        return self._placement_name

    def AddActionBeforeWarp(self, action):         self._queues["before"].append((action, 0.0))
    def AddActionBeforeDuringWarp(self, action):   self._queues["before_during"].append((action, 0.0))
    def AddActionDuringWarp(self, action):         self._queues["during"].append((action, 0.0))
    def AddActionAfterDuringWarp(self, action):    self._queues["after_during"].append((action, 0.0))
    def AddActionAfterWarp(self, action, delay=0.0):
        self._queues["after"].append((action, float(delay)))

    def ClearBDASequences(self):
        for v in self._queues.values():
            v.clear()

    # engine-only: the warp that is built consumes the queues.
    def take_queues(self):
        taken = {k: list(v) for k, v in self._queues.items()}
        self.ClearBDASequences()
        return taken

    # engine-only: a warp that was taken but never started (a dash cancelled
    # during its align) hands its queues back, ahead of anything queued
    # since, so the next warp plays them.
    def put_back_queues(self, queues):
        for k, v in queues.items():
            self._queues.setdefault(k, [])[:0] = list(v)

    # ── ET_WARP_BUTTON_PRESSED chain (spec §1) ──────────────────────────────
    def AddPythonFuncHandlerForInstance(self, event_type, qualified_name) -> None:
        import App
        from engine.appc import warp_button
        # SDK WarpPressed is replaced by the engine step (spec §1).
        if (event_type == App.ET_WARP_BUTTON_PRESSED
                and warp_button.is_warp_replaced(qualified_name)):
            return
        super().AddPythonFuncHandlerForInstance(event_type, qualified_name)

    def ProcessEvent(self, event) -> None:
        import App
        from engine.appc import warp_button
        if event.GetEventType() == App.ET_WARP_BUTTON_PRESSED:
            warp_button.ensure_engine_step(self)
        super().ProcessEvent(event)


class SortedRegionMenu(STMenu):
    """Set-course region list. Sorting/pause flags recorded, unused.

    `region` is the SDK region-module string (e.g. "Systems.Vesuvi.Vesuvi4")
    passed as the 2nd arg of SortedRegionMenu_CreateW — the warp destination
    module. Retained so the offline catalog baker can record it.
    """

    def __init__(self, label: str = "", region=None):
        super().__init__(label)
        self._pause_sorting = 0
        self._region = str(region) if region is not None else None
        self._placement_name = DEFAULT_ARRIVAL_PLACEMENT
        self._mission_name = ""
        self._episode_name = ""

    def GetRegionModule(self):
        return self._region

    # BC's own name for the same field (App.py:8760/:8766). On a SYSTEM node
    # it is the system's default — "Region file that you go to if you select
    # the menu" (Systems/Utils.py:24) — and missions move it: Episode4.py:187
    # sends Nepenthe to Nepenthe1 instead of its stock Nepenthe3 (also
    # E4M5.py:1438, E4M6.py:2046/:2095). Unimplemented this was a silent
    # _Stub (heatmap rank 170), so those overrides were lost.
    def SetRegionName(self, region) -> None:
        self._region = str(region) if region is not None else None

    def GetRegionName(self):
        return self._region

    # BC's own "warping here starts mission X" marker, and the thing that
    # makes the star map's blue reticle mean *objective* rather than merely
    # *reachable*. Real published surface (sdk/.../App.py:8762/:8768).
    # Missions set it on the SYSTEM node — E3M2.py:258 marks Vesuvi for the
    # current mission — and CLEAR it by calling with no argument at all
    # (E3M2.py:254, E4M4.py:2034, E3M4.py:258), so the no-arg form is load
    # bearing, not a convenience.
    #
    # The default is a falsy "" for the usual reason: unimplemented, this was
    # a truthy _Stub (heatmap rank 143, 6 hits), and a truthy mission name on
    # every node reads as "every destination is an objective" — the exact
    # inversion of what the marker is for.
    def SetMissionName(self, name=None) -> None:
        self._mission_name = str(name) if name else ""

    def GetMissionName(self) -> str:
        return self._mission_name

    # Same shape, one SDK caller (Episode4.py:202). Implemented alongside
    # GetMissionName rather than left as a truthy _Stub next to a real one,
    # which is precisely the trap the stub heatmap exists to catch.
    def SetEpisodeName(self, name=None) -> None:
        self._episode_name = str(name) if name else ""

    def GetEpisodeName(self) -> str:
        return self._episode_name

    # A mission's override of where this destination drops the player out of
    # warp. Real published surface (sdk/.../App.py:8763/:8769), and the sole
    # target of MissionLib.LinkMenuToPlacement — which E1M1.py:673 uses to move
    # the Starbase 12 arrival from "Player Start" (93 km from the mission's own
    # nav point) out to "PlayerSpecialStart" (312 km), far enough that the
    # scripted in-system-warp approach has somewhere to run. Unimplemented this
    # was a silent _Stub: heatmap rank 144, 57 hits over 56/233 runs.
    def SetPlacementName(self, name) -> None:
        self._placement_name = (str(name) if name
                                else DEFAULT_ARRIVAL_PLACEMENT)

    def GetPlacementName(self) -> str:
        return self._placement_name

    def ClearInfo(self, *args) -> None:
        # Region-info reset on set-course rebuild (Systems/Utils.py:70).
        pass


class STRoundedButton(STButton):
    pass


class STSubPane(TGPane):
    def SetExpandToFillParent(self, *_args) -> None:
        # TacticalMenuHandlers:644 opts out of fill-to-parent layout.
        pass

    def GetButtonW(self, label) -> "STButton | None":
        """Child button by label, or None when absent.

        SWIG declares GetButtonW on STSubPane itself, not on TGPane
        (sdk/Build/scripts/App.py:7781), and wraps the result as
        `if val: val = STButtonPtr(val)` -- a NULL button stays falsy, so
        None-when-absent is the faithful contract (same as STMenu.GetButtonW).

        QuickBattle builds the AI Level selector as a bare STSubPane
        (QuickBattle.py:1587) and drives the Low/Medium/High radio state
        through `g_pAIMenu.GetButtonW(label).SetChosen(n)` (:2485-2487,
        :2545-2555). Without this override the lookup fell through
        TGObject's catch-all (since removed) to a truthy _Stub and every SetChosen was a
        silent no-op.

        Linear scan over TGPane's `_children` rather than a parallel
        label->button dict: STSubPane children arrive through the inherited
        TGPane.AddChild/InsertChild/DeleteChild, so a second registry would be
        a duplicate source of truth that those three would have to maintain.
        Menus stay in the single digits.
        """
        key = str(label)
        for child, _x, _y in self._children:
            if isinstance(child, STButton) and child.GetLabel() == key:
                return child
        return None


# ── Module-level registry (SDK: SortedRegionMenu_* module functions) ─────────

_warp_button: "STWarpButton | None" = None
_pause_sorting: int = 0


def _reset_module_state() -> None:
    """Test-only — clear module registry between tests."""
    global _warp_button, _pause_sorting
    _warp_button = None
    _pause_sorting = 0


def SortedRegionMenu_SetWarpButton(button) -> None:
    global _warp_button
    _warp_button = button


def SortedRegionMenu_GetWarpButton():
    return _warp_button


def SortedRegionMenu_GetRoot():
    """The Set Course menu: the root BridgeHandlers.FindCourseButton walks
    (SDK BridgeHandlers.py:1352) to name the Helm tooltip's destination.

    INFERRED from the SDK, not measured: the RE symbol table lists GetRoot
    only as a static. The one SortedRegionMenu created with no region is Set
    Course (HelmMenuHandlers.py:197), every system and region menu is added
    beneath it (Systems/Utils.py:76-93), and HelmMenuHandlers.py:206 hands
    exactly that menu to the warp button with SetCourseMenu. None before the
    Helm menu exists -- never a truthy stub, which the walk would descend.
    Unimplemented this was a _NamedStub (heatmap rank 7, 19,307 hits).
    """
    if _warp_button is None:
        return None
    return _warp_button.GetCourseMenu()


def SortedRegionMenu_SetPauseSorting(flag) -> None:
    global _pause_sorting
    _pause_sorting = int(flag)


def SortedRegionMenu_ClearSetCourseMenu(*args) -> None:
    pass


def SortedRegionMenu_IsSortingPaused() -> int:
    # Systems/Utils.py:32 branches on `if not bPaused:` — must return the
    # real flag, not a truthy stub.
    return _pause_sorting


# ── Factories ────────────────────────────────────────────────────────────────

def STCharacterMenu_CreateW(label="", *_extra) -> STCharacterMenu:
    return STCharacterMenu(str(label))


def STWarpButton_CreateW(label="", event=None, flags=0) -> STWarpButton:
    return STWarpButton(str(label), event, flags)


def STToggle_CreateW(label="", default=0, label_on="", event_on=None,
                     label_off="", event_off=None, *_extra) -> STToggle:
    """SDK signature (BridgeUtils.py:76): STToggle_CreateW(pName, iDefault,
    pNameOn, pOnEvent, pNameOff, pOffEvent)."""
    t = STToggle(str(label), event_on)
    t._label_on = str(label_on)
    t._label_off = str(label_off)
    t._event_on = event_on
    t._event_off = event_off
    if default:
        t.SetToggled()
    return t


def SortedRegionMenu_CreateW(label="", region=None, *_extra) -> SortedRegionMenu:
    return SortedRegionMenu(str(label), region)


def STRoundedButton_CreateW(label="", event=None, flags=0, *_extra) -> STRoundedButton:
    # SDK QuickBattle.CreateBridgeMenuButton calls this as
    # STRoundedButton_CreateW(pName, pEvent, fWidth, fHeight) — width/height are
    # layout-only and ignored headless (absorbed by *_extra, with the existing
    # 3-arg flags form still honoured for other call sites).
    return STRoundedButton(str(label), event, flags if not _extra else 0)


def STSubPane_Create(*args) -> STSubPane:
    return STSubPane()


# ── Strict-ish casts (None for wrong type — SDK null-guards these) ───────────

def STButton_Cast(obj):
    return obj if isinstance(obj, STButton) else None


def STStylizedWindow_Cast(obj):
    """Strict cast. Our radar shim is not an _STStylizedWindow, but BC's
    RadarDisplay derives STStylizedWindow (app_surface_generated
    'RadarDisplay') and ResizeTacticalEngineer:1692 casts the radar this way
    and reads GetHeight() unguarded, so it casts too."""
    return obj if isinstance(obj, (_STStylizedWindow, _RadarDisplay)) else None


def STRoundedButton_Cast(obj):
    return obj if isinstance(obj, STRoundedButton) else None


def STSubPane_Cast(obj):
    return obj if isinstance(obj, STSubPane) else None


def STToggle_Cast(obj):
    return obj if isinstance(obj, STToggle) else None


def STWarpButton_Cast(obj):
    return obj if isinstance(obj, STWarpButton) else None


def SortedRegionMenu_Cast(obj):
    """Lenient pass-through, same rationale as characters.STMenu_Cast:
    SDK chains the result without null-guarding (Systems/Utils.py:70
    `pSystemMenu.ClearInfo()`, MissionLib.py:2613 `assert pMenu`), and the
    input may be a plain STMenu (GetSubmenuW is strict: it returns an
    existing submenu). Real SortedRegionMenus cast cleanly; other objects
    flow through and, since Stage 4d, answer only their own class's BC
    names: a SortedRegionMenu-only call on one raises AttributeError (BC
    would crash on that wrong-class cast too)."""
    if isinstance(obj, SortedRegionMenu):
        return obj
    if obj is None:
        return None
    return obj
