"""Window shims for App.py — TacticalControlWindow, SubtitleWindow, STStylizedWindow.

TacticalControlWindow: a TGPane, as in BC (App.py:7428); visibility follows
  the SDK's Refresh rule (see refresh_visibility).
SubtitleWindow: singleton state machine for mission-objective / cinematic
  banner text; snapshotted by SDKMirrorPanel once per tick.
STStylizedWindow: per-instance centred panel (LCARS-framed in BC; dauntless
  re-styles as a modal stack); title + visibility + recorded children.
"""
import time

from engine.appc.events import TGEventHandlerObject
from engine.appc.tg_ui.widgets import TGPane
from engine.core.ids import hold_tree_weakly
from engine.appc.actions import _DEFAULT_BANNER_FX, _DEFAULT_BANNER_FY

# Pane-index constant, mirrored from the SDK module
# Tactical/Interface/TacticalControlWindow.py so host-side layout invocation
# reads the same slot the SDK does. Only the one we use is defined here (the
# officer-menu window is the interface pane's child TACTICAL_MENU, 0, there).
INTERFACE_PANE = 0   # TacticalControlWindow.GetNthChild(INTERFACE_PANE)


class TacticalControlWindow(TGPane):
    """BC: `class TacticalControlWindow(TGPane)` (App.py:7428). As a
    TGEventHandlerObject every pane call we had not re-implemented fell
    through to a TRUTHY _Stub (GetNextChild, GetNumChildren, SetVisible...)."""
    _instance: "TacticalControlWindow | None" = None

    def __init__(self):
        super().__init__()             # TGPane: _children (child, x, y), _visible
        self._radar_display = None
        self._menus: list = []         # STTopLevelMenu roots, in add order
        self._tactical_menu = None
        self._ignore_next_mouse_key_event = 0

    @classmethod
    def GetInstance(cls) -> "TacticalControlWindow":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    # CallNextHandler is inherited from TGEventHandlerObject (advances the LIFO
    # instance-handler chain). Previously a no-op, which silently dropped
    # chain propagation.

    def AddChild(self, child, x: float = 0.0, y: float = 0.0, *_extra) -> None:
        self._children.append((child, float(x), float(y)))
        # Back-ref read by _STStylizedWindow.GetParent: MissionLib.DestroyInfoBox
        # ends `pBox.GetParent().DeleteChild(pBox)` on a box added here.
        if isinstance(child, TGPane):
            child._visibility_parent = self

    def AddMenuToList(self, menu) -> None:
        if menu not in self._menus:
            self._menus.append(menu)

    def GetMenuList(self) -> list:
        return list(self._menus)

    def FindMenu(self, label):
        """Menu lookup by label. SDK: 66 call sites, all null-guarded with
        `if pMenu:` — None for a missing label is the faithful contract."""
        key = str(label)
        for menu in self._menus:
            if menu.GetLabel() == key:
                return menu
        return None

    def GetMenuParentPane(self, label):
        """The AddChild-recorded pane whose subtree holds the labelled menu.
        SDK: LoadBridge.py:155, guarded `if pPane != None:`.

        For most menus (Science, XO, Helm, Engineer) the menu's containing
        STStylizedWindow is a direct AddChild of the TCW.  For Tactical the
        pane is nested one level deeper inside kInterfacePane; search
        recursively up to 2 levels so both layouts are covered.
        """
        menu = self.FindMenu(label)
        if menu is None:
            return None

        def _contains_menu(container, target_menu, depth):
            """Return the container if target_menu is a direct child, else None."""
            # __dict__ read — the container's own children only (written
            # when TGObject's catch-all, removed in Stage 4d, answered a
            # truthy _Stub, and iterating a _Stub is infinite). STButton has
            # no _children; this must yield [].
            children = container.__dict__.get("_children", [])  # owned-guard: UI widget, not a subsystem
            for item in children:
                # TGPane stores tuples (child, x, y); _STStylizedWindow/STMenu
                # stores plain objects.
                child = item[0] if isinstance(item, tuple) else item
                if child is target_menu:
                    return container
                if depth > 0:
                    result = _contains_menu(child, target_menu, depth - 1)
                    if result is not None:
                        return result
            return None

        for (child, _x, _y) in self._children:
            found = _contains_menu(child, menu, depth=2)
            if found is not None:
                return found
        return None

    def SetTacticalMenu(self, menu) -> None:
        # Engine-internal in original BC (Appc binding has no Python
        # caller); our LoadBridge.CreateCharacterMenus stands in.
        self._tactical_menu = menu

    def GetTacticalMenu(self):
        return self._tactical_menu

    # Radar display accessor — SDK TacticalMenuHandlers.CreateRadarDisplay
    # at sdk/Build/scripts/Bridge/TacticalMenuHandlers.py:475 calls
    # pTacticalWindow.SetRadarDisplay(p); RadarDisplay.py:55 calls
    # pTCW.GetRadarDisplay() to get it back.
    def SetRadarDisplay(self, p) -> None:
        self._radar_display = p

    def GetRadarDisplay(self):
        return self._radar_display

    # ── Additional state sinks for TacticalMenuHandlers.CreateMenus() ────────
    # These accessors are recorded for future use by the tactical interface
    # but have no effect in the headless bridge-menu build phase.
    def SetTargetMenu(self, p) -> None:
        self._target_menu = p

    def GetTargetMenu(self):
        return getattr(self, "_target_menu", None)

    def SetShipDisplay(self, p) -> None:
        self._ship_display = p

    def GetShipDisplay(self):
        return getattr(self, "_ship_display", None)

    def SetEnemyShipDisplay(self, p) -> None:
        self._enemy_ship_display = p

    def GetEnemyShipDisplay(self):
        return getattr(self, "_enemy_ship_display", None)

    def SetWeaponsDisplay(self, p) -> None:
        self._weapons_display = p

    def GetWeaponsDisplay(self):
        return getattr(self, "_weapons_display", None)

    def SetWeaponsControl(self, p) -> None:
        self._weapons_control = p

    def GetWeaponsControl(self):
        return getattr(self, "_weapons_control", None)

    def SetRadarToggle(self, p) -> None:
        self._radar_toggle = p

    def GetRadarToggle(self):
        return getattr(self, "_radar_toggle", None)

    def SetMousePickFire(self, v) -> None:
        self._mouse_pick_fire = bool(v)

    def GetMousePickFire(self) -> int:
        return 1 if getattr(self, "_mouse_pick_fire", False) else 0

    # BridgeHandlers.HandleMouse:375 sets this when a click was consumed by a
    # bridge object; HandleKeyboard:519 then swallows the matching WC_LBUTTON/
    # WC_RBUTTON key event once. As a truthy _Stub it read as always-set.
    def IgnoreNextMouseKeyEvent(self) -> int:
        return self._ignore_next_mouse_key_event

    def SetIgnoreNextMouseKeyEvent(self, value) -> None:
        self._ignore_next_mouse_key_event = 1 if value else 0

    def GetOpenMenu(self):
        """The open top-level menu, or None. Read by Refresh (:321) and
        HandleMinimized (:215) to decide whether the bridge needs the TCW, and
        by CharacterMenuInterfaceHandlers:279 to hide it. Assumption: this is
        the same menu STTopLevelMenu_GetOpenMenu reports -- one open-menu
        source, the wired CrewMenuPanel."""
        from engine.appc.characters import STTopLevelMenu_GetOpenMenu
        return STTopLevelMenu_GetOpenMenu()

    def Layout(self, *_args) -> None:
        """Run the layout resolver over the interface pane's direct children.

        The SDK's Tactical/Interface/TacticalControlWindow.RepositionUI() ends
        with ``pTacCtrlWindow.Layout()`` to cascade the recorded SetPosition/
        AlignTo placements into absolute rects. In real BC Layout() lays out
        the TCW's whole subtree; here we drive the resolver explicitly over the
        part the downstream tasks need.

        We lay out only the interface pane's *direct* children (that is all the
        officer-menu window — TACTICAL_MENU=0 — and the downstream tasks need),
        each resolved independently: several interface children AlignTo display
        widgets (RadarDisplay, ShipDisplay) that never opt into resolver state.
        We reuse the TGPane resolver's own _resolve_child_rect, which already
        falls back to parent-origin + local placement when an AlignTo target
        isn't resolved (never raises), so a single unresolvable AlignTo can't
        abort its siblings. We do not recurse into the stylized-window menu
        subtrees (their children are STMenu/STButton, not positioned resolver
        panes).
        """
        from engine.appc.tg_ui.layout import Rect

        ipane = self.GetNthChild(INTERFACE_PANE)
        if not isinstance(ipane, TGPane):
            return
        ipane._ensure_layout_state()
        if ipane._abs_rect is None:            # interface pane is the layout root
            ipane._abs_rect = Rect(ipane._local_left, ipane._local_top,
                                   ipane._width, ipane._height)
        origin_l = ipane._abs_rect.left
        origin_t = ipane._abs_rect.top
        for child, _x, _y in ipane._children:
            if not isinstance(child, TGPane):  # display widgets: not resolver panes
                continue
            child._ensure_layout_state()
            child._abs_rect = ipane._resolve_child_rect(child, origin_l, origin_t)



def refresh_visibility(*, gained_focus: bool = False) -> None:
    """Show or hide the TCW by the SDK's own rule.

    Tactical.Interface.TacticalControlWindow.Refresh (:321-341): on the bridge
    the TCW is visible only while a top-level menu is open; on tactical it is
    visible. With `gained_focus`, the tactical branch first applies
    TacticalInterfaceHandlers.GotFocus (:139-142): hidden while a cutscene or
    the cinematic window owns the screen.

    We do not run Refresh itself -- its Setup*/Resize* layout half re-parents
    and re-sizes SDK windows our CEF UI does not draw. Callers are the moments
    BC runs it: bridge/tactical focus changes (ForceBridgeVisible,
    ForceTacticalVisible, ToggleBridgeAndTactical) and a menu opening or
    closing (MenuUp/MenuDown). The menu trigger is inferred, not read from the
    binary: E1M1 shows every bridge tutorial box as StartCutscene (TCW hidden)
    -> ChangeToBridge -> AT_MENU_UP -> ShowInfoBox, and those boxes are on
    screen in BC. BridgeHandlers.GotFocus's no-player early-out is not
    modelled. Neither bridge nor tactical visible: left as is, like Refresh.
    """
    tcw = TacticalControlWindow._instance
    if tcw is None:
        return
    from engine.appc.top_window import TopWindow_GetTopWindow
    top = TopWindow_GetTopWindow()
    if top.IsBridgeVisible():
        visible = tcw.GetOpenMenu() is not None
    elif top.IsTacticalVisible():
        visible = not (gained_focus
                       and (top.IsCutsceneMode() or top.is_cinematic_active()))
    else:
        return
    if visible:
        tcw.SetVisible(0)
    else:
        tcw.SetNotVisible(0)


# ── SubtitleWindow ──────────────────────────────────────────────────────────
# Singleton main window hosting three independent text slots: crew-speech
# captions (set_crew_line), mission banners (_add_text, from TGCreditAction),
# and the episode title card (_add_episode_title). The mirror panel snapshots
# (and prunes expired entries) once per tick, computing fade opacity in Python.
# Spec: docs/superpowers/specs/2026-07-13-subtitle-episode-title-visual-language-design.md

# Fallback placement for a banner created without an explicit placement dict
# (or via _add_text's default arg) -- centred-X, top-anchored fY=0.05. Reuses
# TGCreditAction's own fallback constants (see the banner-placement brief) so
# the 0.05 default has one source of truth instead of a second hardcoded
# copy; matches MissionLib.TextBanner's bHCentered=1/bVCentered=0 defaults.
_DEFAULT_BANNER_PLACEMENT = {
    "center_x": True, "x": _DEFAULT_BANNER_FX,
    "center_y": False, "y": _DEFAULT_BANNER_FY,
}


class _SubtitleWindow:
    # SM_* constants are duplicated on the exported SubtitleWindow class
    # below — SDK code accesses them as App.SubtitleWindow.SM_TACTICAL.
    _SM_BRIDGE, _SM_TACTICAL, _SM_FELIX, _SM_NONFELIX = 0, 1, 2, 3
    _SM_MAP, _SM_CINEMATIC, _SM_END_CINEMATIC, _SM_SPECIAL_FELIX = 4, 5, 6, 7

    def __init__(self):
        self._id = "subtitle-0"
        self._visible = False
        self._mode = self._SM_TACTICAL
        # (text, start, expiry, fade_in, fade_out, placement) -- mission
        # banners. placement is a dict — see _DEFAULT_BANNER_PLACEMENT and
        # TGCreditAction._placement (engine/appc/actions.py).
        self._active_texts: list[
            tuple[str, float, float, float, float, dict]
        ] = []
        # Single replaceable crew-speech slot (speaker, text, expiry). Separate
        # from _active_texts so a SpeakLine preemption is a clean replacement
        # and never collides with a mission banner. Owned by CrewSpeechBus.
        # Captions carry no SDK fade args: they pop on and pop off.
        self._crew_line: tuple[str, str, float] | None = None
        # (eyebrow, title, start, expiry, fade_in, fade_out) -- the episode
        # title card. Single slot: a second title replaces the first.
        self._episode_title: (
            tuple[str, str, float, float, float, float] | None
        ) = None

    def SetOn(self) -> None:    self._visible = True
    def SetOff(self) -> None:   self._visible = False
    def SetVisible(self) -> None:
        # Inherited from TGUIObject in the SDK; we flip the same _visible
        # flag used by the BC-specific SetOn. Called by MissionLib.TextBanner.
        self._visible = True
    def IsOn(self) -> bool:     return self._visible

    def SetPositionForMode(self, mode: int, *_extra) -> None:
        # Second positional arg (a "reposition" flag) is used in some Maelstrom
        # missions (e.g. E1M1:2298, E1M2:4916) but has no meaning in dauntless.
        self._mode = int(mode)

    def set_crew_line(self, speaker: str, text: str, duration: float) -> None:
        # Replaces the crew slot wholesale -- preemption == replacement.
        self._crew_line = (
            str(speaker), str(text), time.monotonic() + float(duration),
        )

    def clear_crew_line(self) -> None:
        # Skip (Backspace) cuts the line short: drop the subtitle immediately
        # instead of letting it dwell to its original expiry.
        self._crew_line = None

    def _add_text(
        self, text: str, duration_s: float,
        fade_in: float = 0.0, fade_out: float = 0.0,
        placement: dict | None = None,
    ) -> None:
        now = time.monotonic()
        self._active_texts.append((
            str(text), now, now + float(duration_s),
            float(fade_in), float(fade_out),
            placement if placement is not None else _DEFAULT_BANNER_PLACEMENT,
        ))

    def _add_episode_title(
        self, eyebrow: str, title: str, duration_s: float,
        fade_in: float = 0.0, fade_out: float = 0.0,
    ) -> None:
        now = time.monotonic()
        self._episode_title = (
            str(eyebrow), str(title), now, now + float(duration_s),
            float(fade_in), float(fade_out),
        )

    @staticmethod
    def _fade_opacity(
        now: float, start: float, expiry: float,
        fade_in: float, fade_out: float,
    ) -> float:
        # Computed here, in Python, and pushed per-frame -- NOT a CSS
        # transition. The payload's opacity is authoritative and rewritten
        # every frame; a CSS transition would interpolate between those
        # per-frame writes and fight this fade (smearing/lagging it). Note
        # this runs on time.monotonic() (wall clock), same as dwell/expiry
        # above, so it does NOT freeze under pause -- pausing mid-fade lets
        # the fade keep running and the item can expire while the sim is
        # frozen. That's an accepted limitation, not a bug: crew captions
        # must track their still-playing MP3 (real time, not game time),
        # and this panel is pumped while paused (the pause menu is itself a
        # panel). See the spec for the full rationale.
        alpha = 1.0
        if fade_in > 0.0:
            alpha = min(alpha, (now - start) / fade_in)
        if fade_out > 0.0:
            alpha = min(alpha, (expiry - now) / fade_out)
        return max(0.0, min(1.0, alpha))

    def _snapshot(self, now: float) -> dict | None:
        self._active_texts = [e for e in self._active_texts if e[2] > now]
        if self._crew_line is not None and self._crew_line[2] <= now:
            self._crew_line = None
        if self._episode_title is not None and self._episode_title[3] <= now:
            self._episode_title = None
        has_crew = self._crew_line is not None
        has_title = self._episode_title is not None
        if (not self._visible and not self._active_texts
                and not has_crew and not has_title):
            return None
        snap = {
            "type": "subtitle",
            "id": self._id,
            "visible": (self._visible or bool(self._active_texts)
                        or has_crew or has_title),
            "mode": self._mode,
            "lines": [
                {
                    "text": t,
                    "opacity": self._fade_opacity(now, s, e, fi, fo),
                    **placement,
                }
                for (t, s, e, fi, fo, placement) in self._active_texts
            ],
        }
        if has_crew:
            snap["speaker"] = self._crew_line[0]
            snap["speech"] = self._crew_line[1]
        if has_title:
            eyebrow, title, start, expiry, fade_in, fade_out = self._episode_title
            snap["title_eyebrow"] = eyebrow
            snap["title_text"] = title
            snap["title_opacity"] = self._fade_opacity(
                now, start, expiry, fade_in, fade_out,
            )
        return snap


class SubtitleWindow:
    """SDK-facing class exposing SM_* constants.

    SDK code reads App.SubtitleWindow.SM_TACTICAL etc.; the actual instances
    are _SubtitleWindow. The two are kept separate so the SM_* surface is
    a stable class attribute namespace rather than an instance attribute set.
    """
    SM_BRIDGE         = _SubtitleWindow._SM_BRIDGE
    SM_TACTICAL       = _SubtitleWindow._SM_TACTICAL
    SM_FELIX          = _SubtitleWindow._SM_FELIX
    SM_NONFELIX       = _SubtitleWindow._SM_NONFELIX
    SM_MAP            = _SubtitleWindow._SM_MAP
    SM_CINEMATIC      = _SubtitleWindow._SM_CINEMATIC
    SM_END_CINEMATIC  = _SubtitleWindow._SM_END_CINEMATIC
    SM_SPECIAL_FELIX  = _SubtitleWindow._SM_SPECIAL_FELIX


def SubtitleWindow_Cast(obj):
    """SDK cast helper; returns obj if it walks like a SubtitleWindow else None."""
    if obj is None: return None
    if isinstance(obj, _SubtitleWindow): return obj
    return None


# ── OptionsWindow ───────────────────────────────────────────────────────────

class _OptionsWindow:
    """Never-visible stand-in for BC's Options main window.

    In real BC the Options main window always exists in the Appc UI hierarchy,
    so SDK code dereferences FindMainWindow(MWT_OPTIONS) without a None check —
    Bridge/HelmMenuHandlers.ObjectEnteredSet:407 crashed on warp set-entry when
    our _TopWindow returned None. Dauntless renders no SDK Options window
    (options live in the CEF configuration panel), so it is never visible:
    returning 0 from IsCompletelyVisible both avoids the None crash and enables
    the SDK "Entering <system>" banner, which is gated on
    ``pOptions.IsCompletelyVisible() == 0``.

    Plain class, no __getattr__ catch-all — matching _TopWindow's philosophy
    that unimplemented methods should raise loudly, not silently no-op.
    """

    def IsCompletelyVisible(self) -> int:
        return 0

    def IsVisible(self) -> int:
        return 0


# ── CinematicWindow ─────────────────────────────────────────────────────────

class _CinematicWindow(TGEventHandlerObject):
    """Never-visible stand-in for BC's Cinematic main window.

    Same rationale as _OptionsWindow just above: in real BC the Cinematic
    main window always exists in the Appc UI hierarchy, so SDK code
    dereferences FindMainWindow(MWT_CINEMATIC) without a None check.
    AI/Compound/DockWithStarbase.SetupCutscene does exactly that:

        pFocus = pTopWindow.GetFocus()
        pCinematic = pTopWindow.FindMainWindow(App.MWT_CINEMATIC)
        if (not pFocus) or (pFocus.GetObjID() != pCinematic.GetObjID()):

    `or` short-circuits on `not pFocus`, so this was silent as long as
    GetFocus() was always None — but Bridge/XOMenuHandlers.ShowLog (wired
    live via LoadBridge.Load -> XOMenuHandlers.CreateMenus, the "Show
    Mission Log" XO-menu button) calls pTopWindow.SetFocus(pLog) and never
    clears it, so any later dock crashed with
    AttributeError: 'NoneType' object has no attribute 'GetObjID'
    once FindMainWindow(MWT_CINEMATIC) returned raw None.

    Inherits TGEventHandlerObject (-> TGObject) purely for a real,
    stable GetObjID() and its explicit BC stubs.

    IsWindowActive/IsInteractive are given explicit, BC-faithful normal-
    state answers rather than being left to a stub's truthy _Stub:
    several SDK sites call FindMainWindow(MWT_CINEMATIC) WITHOUT a None
    guard and then query these methods directly in an OR-guard (e.g.
    Bridge/TacticalInterfaceHandlers.GotFocus, MissionLib.ExitGame) —
    a truthy stub for IsWindowActive() silently flips those guards.
    """

    def __init__(self):
        super().__init__()
        # BC's normal-state default is interactive; StartCinematicMode passes
        # bInteractive explicitly when a script wants it non-interactive.
        self._interactive = 1

    def SetInteractive(self, value):
        self._interactive = 1 if value else 0

    def IsInteractive(self):
        return self._interactive

    def IsWindowActive(self):
        """Active == holds TopWindow focus. Derived, never stored: a second
        flag could disagree with focus, and focus is what routing reads."""
        import App
        top = App.TopWindow_GetTopWindow()
        return 1 if (top is not None and top.GetFocus() is self) else 0


def CinematicWindow_Cast(obj):
    """SDK cast helper; returns obj if it walks like a CinematicWindow else None.

    A REAL cast, not an identity function. Seven SDK sites take the
    `pCinematic = App.CinematicWindow_Cast(pTop.FindMainWindow(MWT_CINEMATIC))`
    / `if pCinematic:` shape (MissionLib.py:784,
    Bridge/TacticalInterfaceHandlers.py:1038, WarpSequence.py:504,
    CinematicInterfaceHandlers.py:316, Actions/CameraScriptActions.py:396+413,
    QuickBattle/QuickBattle.py:3324) and then call SetInteractive/IsInteractive
    on the result. Absent, the name resolved through App's module __getattr__
    to a truthy _NamedStub — docs/stub_heatmap.md rank 64, 246 live hits in
    230/233 recorded runs, with rank 65 being CinematicWindow_Cast().
    SetInteractive — so all seven operated on a stub and the window's real
    interactive state was unreachable from SDK code. Same class of gap as the
    WarpSequence_Cast bug and the armed MapWindow_Cast trap documented at
    top_window.py:269.
    """
    if obj is None:
        return None
    if isinstance(obj, _CinematicWindow):
        return obj
    return None


class _MainViewWindow(TGEventHandlerObject):
    """Never-composited stand-in for BC's MWT_BRIDGE / MWT_TACTICAL main windows.

    Real BC always has both; SDK UI code re-parents the TacticalControlWindow
    into whichever one is visible and dereferences the result with no None
    guard. Tactical.Interface.TacticalControlWindow.Refresh does exactly that:

        elif pTop.IsTacticalVisible():
            pTacticalWindow = pTop.FindMainWindow(App.MWT_TACTICAL)
            pTacticalWindow.AddChild(pTacCtrlWindow, 0.0, 0.0, 0)

    Returning raw None there crashed FinishedUndocking at the end of the E6M2
    dock (AttributeError: 'NoneType' has no attribute 'AddChild'). Same class of
    gap as _CinematicWindow / _OptionsWindow.

    Deliberately NOT a BridgeWindow/TacticalWindow/TGPane, so the cast-guarded
    SDK sites (BridgeWindow_Cast/TacticalWindow_Cast/TGPane_Cast(FindMainWindow(
    ...))) still resolve None and skip exactly as they did when the whole window
    was None — no new code paths are activated. Only the direct-AddChild sites
    are fixed. AddChild/RemoveChild record children (like the TCW); visibility is
    a tracked no-op; IsWindowActive answers the BC normal-state value so a truthy
    _Stub can't flip an OR-guard (see _CinematicWindow)."""

    def __init__(self):
        super().__init__()
        self._children: list = []
        self._visible = True

    def AddChild(self, child, x: float = 0.0, y: float = 0.0, *_extra) -> None:
        self._children.append((child, float(x), float(y)))

    def RemoveChild(self, child, *_extra) -> None:
        self._children = [c for c in self._children if c[0] is not child]

    def SetVisible(self, *_a) -> None:
        self._visible = True

    def SetNotVisible(self, *_a) -> None:
        self._visible = False

    def IsVisible(self) -> int:
        return 1 if self._visible else 0

    def IsWindowActive(self):
        return 0


# ── STStylizedWindow ────────────────────────────────────────────────────────
# Centred LCARS-framed content panel in BC; dauntless re-styles as a centred
# modal panel via #sdk-stylized-stack. SDK pixel coords (x/y/w/h) are
# accepted at the factory but ignored at render time — slot CSS decides layout.
# The factory's content-pane argument becomes the window's child.

class _STStylizedWindow(TGPane):
    """LCARS-framed content panel.

    Inherits TGPane so that TGPane_Cast(an_STStylizedWindow) succeeds,
    matching the real SDK hierarchy where STStylizedWindow(TGWindow(TGPane)).
    sdk/Build/scripts/App.py:7604 — class STStylizedWindow(TGWindow) where
    TGWindow(TGPane) at line 1805.

    Children are stored as bare objects (not (child, x, y) tuples) to match
    the original _STStylizedWindow contract; GetNthChild/GetFirstChild etc.
    are overridden accordingly.

    ⚠️ That flat _children makes every INHERITED TGPane method that assumes
    triples wrong here. This docstring used to claim "no TGPane behaviour
    leaks through" — it was wrong, and the wrongness shipped a bug: the
    PRIVATE recursion hook _layout_children() was left inherited, so a parent
    pane's Layout() unpacked our bare children and raised, killing that whole
    layout pass (QuickBattle.SelectShipType:2611). AddChild, KillChildren,
    DeleteChild, InsertChild, _layout_children and the GetNthChild family are
    all overridden below for this reason; GetChildren and GetNumChildren are
    correct as inherited (list()/len() of a flat list).

    When adding a method to TGPane that touches _children, either override it
    here or confirm it cannot be reached on this class. Overriding the public
    entry point alone is NOT sufficient — TGPane recurses through private
    hooks, which is precisely how the layout bug survived a Layout() override.
    """
    _counter = 0  # class-level; reset by top_window.reset_for_tests()

    def __init__(self, title: str = ""):
        super().__init__()   # TGPane.__init__ — initialises _children=[], etc.
        type(self)._counter += 1
        self._id = f"stylized-{type(self)._counter}"
        self._title = str(title)
        self._visible = True
        self._children: list = []       # bare children (not (child,x,y) tuples)
        self._handler_registrations: list[tuple[int, str]] = []
        self._max_w: float = 0.0
        self._max_h: float = 0.0
        # Lazy interior/exterior panes — allocated on first access so the
        # (common) case of never calling these methods stays lightweight.
        self._interior_pane: "TGPane | None" = None
        self._exterior_pane: "TGPane | None" = None
        self._name_paragraph: "TGParagraph | None" = None

    def AddChild(self, child, x: float = 0.0, y: float = 0.0, *_extra) -> None:
        self._children.append(child)
        _adopt(self, child)

    # DeleteChild/InsertChild below are the rest of the flat-_children family
    # described in the class docstring. Neither is reached by SDK code today
    # (the 63 DeleteChild/InsertChild call sites all have a cinematic/main
    # window or an STMenu as the receiver, never a stylized window), but both
    # are wrong the moment one is -- and they fail in DIFFERENT ways, so
    # neither can be relied on to announce itself:
    #   DeleteChild raises TypeError, like the layout crash;
    #   InsertChild raises NOTHING and wedges a (child, x, y) triple into the
    #   flat list, so the failure surfaces later and somewhere else.
    # GetChildren is deliberately NOT overridden: `list(self._children)` is
    # already a flat copy, i.e. correct here by construction.

    def DeleteChild(self, child) -> None:
        before = len(self._children)
        self._children = [c for c in self._children if c is not child]
        if len(self._children) != before:
            _orphan(self, child)
            hold_tree_weakly((child,))      # BC deletes it (ids.hold_tree_weakly)

    def InsertChild(self, index, child, x: float = 0.0, y: float = 0.0,
                    *_extra) -> None:
        # x/y discarded, exactly as AddChild above discards them: this class
        # positions nothing (Layout is a no-op; dauntless re-styles via CSS).
        self._children.insert(int(index), child)
        _adopt(self, child)

    def SetVisible(self, *_args) -> None:    self._visible = True
    def SetNotVisible(self, *_args) -> None: self._visible = False

    # NO GetObjID override here. It used to return id(self) -- unique, and
    # unresolvable: TGObject.GetObjID hands back the key this object is
    # REGISTERED under (engine/core/ids.py), and TGObject_GetTGObjectPtr looks
    # ids up in that registry. MissionLib's info-box registry is built entirely
    # on the round trip (g_lInfoBoxes stores pBox.GetObjID(); every
    # Open/Close/ToggleInfoTarget does TGObject_GetTGObjectPtr(idBox) ->
    # STStylizedWindow_Cast -> SetVisible), so id(self) turned each of those
    # into a None dereference -- including E1M1's Picard tutorial box, which
    # closes on ET_CHARACTER_MENU and therefore fires whenever his menu is
    # raised.

    def AddPythonFuncHandlerForInstance(self, event_type, qualified_name, *_extra) -> None:
        # Inherited from TGEventHandlerObject; SDK records per-instance
        # handlers (e.g. menu button → mission-init callback). v1 does
        # not dispatch through these — the future SDK→Python click spec
        # will consume _handler_registrations like _TopWindow does.
        self._handler_registrations.append((int(event_type), str(qualified_name)))

    def ProcessEvent(self, event) -> None:
        # The base TGEventHandlerObject.ProcessEvent dispatches from _handlers,
        # but this class records handlers in _handler_registrations (kept as the
        # introspection surface for the future click-dispatch spec). Dispatch
        # from that list so the Close button's ET_INPUT_CLOSE_MENU event reaches
        # MissionLib.CloseInfoBox + the mission's own handler.
        from engine.appc.events import _resolve_handler
        etype = event.GetEventType()
        for reg_type, qualified_name in list(self._handler_registrations):
            if reg_type != etype:
                continue
            fn = _resolve_handler(qualified_name)
            if fn is not None:
                fn(self, event)

    def InteriorChangedSize(self, *_args) -> None:
        # Inherited from TGPane; SDK fires this after AddChild in some
        # layout flows. Dauntless re-styles via slot CSS so no layout
        # propagation is needed — accept and ignore.
        pass

    def SetNoFocus(self, *_args) -> None:
        # Inherited from TGUIObject; disables keyboard focus traversal for
        # this pane. Dauntless has no focus system yet — accept and ignore.
        pass

    # ── Geometry (headless: all 0.0 — no real pixel layout) ─────────────────
    def GetWidth(self) -> float:             return 0.0
    def GetHeight(self) -> float:            return 0.0
    def GetBorderWidth(self) -> float:       return 0.0
    def GetBorderHeight(self) -> float:      return 0.0
    def GetMaximumWidth(self) -> float:      return self._max_w
    def GetMaximumHeight(self) -> float:     return self._max_h
    # Interior-size variants used by TacticalControlWindow.ResizeUI to size
    # child menus to the available interior area (width minus frame borders).
    # Headless: same as the outer maximum since we have no rendered borders.
    def GetMaximumInteriorWidth(self) -> float:  return self._max_w
    def GetMaximumInteriorHeight(self) -> float: return self._max_h
    def Resize(self, *_args) -> None:        pass
    def ResizeUI(self, *_args) -> None:      pass
    def RepositionUI(self, *_args) -> None:  pass
    def Layout(self, *_args) -> None:        pass
    def ResizeToContents(self, *_args) -> None: pass

    def _layout_children(self) -> None:
        """No-op, mirroring Layout() above — and it MUST be overridden here.

        TGPane._layout_children recurses into `child._layout_children()`, NOT
        `child.Layout()`, for every isinstance(child, TGPane). Overriding only
        the public Layout() therefore does not protect this class: a parent
        pane's layout pass reaches straight past it into the inherited
        implementation, which unpacks `(child, x, y)` triples against our FLAT
        _children and raises

            TypeError: cannot unpack non-iterable STRoundedButton object

        killing the parent's whole pass (QuickBattle.SelectShipType:2611).

        A no-op is the behaviour-preserving fix, not a shortcut: Layout() has
        always been a no-op here, so a stylized window has never laid its
        children out, and AddChild above never seeds resolver state
        (_ensure_layout_state / _local_left) on them — there is nothing to
        resolve. Dauntless re-styles these via slot CSS; see InteriorChangedSize.
        """
        pass

    def SetMaximumSize(self, w, h) -> None:
        # TacticalMenuHandlers / EngineerMenuHandlers use this to cap layout;
        # headless stores the values for potential introspection.
        self._max_w = float(w) if not isinstance(w, type(None)) else 0.0
        self._max_h = float(h) if not isinstance(h, type(None)) else 0.0
        # The layout resolver reads a widget's box from the _width/_height
        # attributes (TGPane._resolve_child_rect). A stylized window has no
        # separate laid-out size — for the fixed tactical-menu window its
        # on-screen box IS its maximum size — so mirror it here. The SDK-facing
        # GetWidth()/GetHeight() stay 0.0 (BC pixel geometry we never render);
        # only the resolver-input attributes are populated.
        self._width = self._max_w
        self._height = self._max_h

    def SetFixedSize(self, *_args) -> None:  pass
    def AlignTo(self, *_args) -> None:       pass  # layout-relative positioning; no-op headless
    def SetPosition(self, *_args) -> None:   pass
    def SetLeft(self, *_args) -> None:       pass
    def SetTop(self, *_args) -> None:        pass
    def GetLeft(self) -> float:              return 0.0
    def GetTop(self) -> float:              return 0.0

    # ── Child access ─────────────────────────────────────────────────────────
    def GetFirstChild(self):
        return self._children[0] if self._children else None

    def GetLastChild(self):
        return self._children[-1] if self._children else None

    def GetNextChild(self, child):
        try:
            idx = self._children.index(child)
            return self._children[idx + 1] if idx + 1 < len(self._children) else None
        except ValueError:
            return None

    def GetPrevChild(self, child):
        try:
            idx = self._children.index(child)
            return self._children[idx - 1] if idx > 0 else None
        except ValueError:
            return None

    def GetNthChild(self, n):
        n = int(n)
        return self._children[n] if 0 <= n < len(self._children) else None

    def KillChildren(self) -> None:
        killed = list(self._children)
        self._children.clear()
        for child in killed:
            _orphan(self, child)
        self._interior_pane = None
        hold_tree_weakly(killed)            # BC deletes them (ids.hold_tree_weakly)

    # ── Interior/exterior pane (LCARS frame structure) ───────────────────────
    # BC's STStylizedWindow wraps a content pane (interior) and a decorative
    # frame pane (exterior).  Headless: interior = self (children live here),
    # exterior = an empty TGPane (glass-icon queries return None → no-ops).
    def GetInteriorPane(self):
        if self._interior_pane is None:
            self._interior_pane = _STStylizedWindowInterior(self)
        return self._interior_pane

    def GetExteriorPane(self):
        if self._exterior_pane is None:
            # EngineerMenuHandlers gets three glass TGIcons via GetLastChild /
            # GetPrevChild, then calls SetColor / SetIconNum on each.  Pre-populate
            # the exterior pane with three TGIcon stubs so TGIcon_Cast returns a real
            # object and those calls succeed as state-sinks.
            from engine.appc.tg_ui.widgets import TGPane, TGIcon  # lazy — avoids circular import
            p = TGPane()
            for _ in range(3):
                p.AddChild(TGIcon())
            self._exterior_pane = p
        return self._exterior_pane

    def GetNameParagraph(self):
        # EngineerMenuHandlers changes the power-window title font/color.
        if self._name_paragraph is None:
            from engine.appc.tg_ui.widgets import TGParagraph  # lazy — avoids circular import
            self._name_paragraph = TGParagraph(self._title)
        return self._name_paragraph

    # ── Focus / visibility ────────────────────────────────────────────────────
    def SetFocus(self, *_args) -> None:                pass
    def SetUseFocusGlass(self, *_args) -> None:        pass
    def SetUseScrolling(self, *_args) -> None:         pass
    def SetNotMinimized(self, *_args) -> None:         pass
    def SetEnabled(self, *_args) -> None:              pass
    def IsVisible(self) -> int:                        return 1 if self._visible else 0
    def IsEnabled(self) -> int:                        return 1

    # ── Containing-window linkage (bridge menus ask menus for their window) ──
    # STButton / STMenu call GetContainingWindow() to find their host frame.
    # Headless: the stylized window IS the containing window.
    def GetContainingWindow(self): return self
    def GetConceptualParent(self):  return self
    def GetParent(self):
        # The pane/TCW that AddChild-ed us (MissionLib.DestroyInfoBox calls
        # DeleteChild on it). Unparented: a no-op placeholder, as before.
        parent = self._visibility_parent
        return parent if parent is not None else _NullBatchPane()

    def SetNotBatchChildPolys(self, *_args) -> None:   pass

    def _snapshot(self) -> dict:
        return {
            "type": "stylized",
            "id": self._id,
            "visible": self._visible,
            "title": self._title,
        }


class _STStylizedWindowInterior:
    """Proxy that forwards child operations back to the owning STStylizedWindow.

    BC's interior pane IS the content area — AddChild calls on the interior
    and on the stylized window itself should see the same child list.
    Uses duck-typing so no TGPane import is needed at class-definition time.
    """

    def __init__(self, owner: "_STStylizedWindow"):
        self._owner = owner

    def AddChild(self, child, x: float = 0.0, y: float = 0.0, *_extra) -> None:
        self._owner.AddChild(child, x, y)

    def GetFirstChild(self):
        return self._owner.GetFirstChild()

    def GetNextChild(self, child):
        return self._owner.GetNextChild(child)

    def GetParent(self):
        return _NullBatchPane()

    def SetNotBatchChildPolys(self, *_args) -> None:
        pass


class _NullBatchPane:
    """Minimal pane returned by GetParent() so SetNotBatchChildPolys no-ops."""
    def SetNotBatchChildPolys(self, *_args) -> None: pass
    def DeleteChild(self, *_args) -> None:           pass
    def SetVisible(self, *_args) -> None:            pass
    def SetNotVisible(self, *_args) -> None:         pass
    def IsVisible(self) -> int:                      return 0


def _adopt(window, child) -> None:
    """Record `window` as the container of a pane or menu added to it: the
    one back-reference TGPane.GetConceptualParent, STMenu.
    GetConceptualParent / GetContainingWindow and IsCompletelyVisible read
    (TGPane.AddChild sets the same field for its own children). Anything
    else (a duck-typed display panel) is left alone."""
    from engine.appc.characters import STMenu
    if isinstance(child, (TGPane, STMenu)):
        child._visibility_parent = window


def _orphan(window, child) -> None:
    from engine.appc.characters import STMenu
    if isinstance(child, (TGPane, STMenu)) and child._visibility_parent is window:
        child._visibility_parent = None


def STStylizedWindow_CreateW(style_name="StylizedWindow", border_style="",
                             title=None, x=0.0, y=0.0, content=None,
                             *_extra) -> _STStylizedWindow:
    """SDK signature: STStylizedWindow_CreateW(style_name, border_style,
    title, x, y, content_pane, …). The title is the THIRD argument: every SDK
    call site opens with the literal ("StylizedWindow", <"RightBorder" |
    "NoMinimize" | "NormalStyle">, <title>) — MissionLib.py:4209 (info
    boxes), BridgeMenus.py:167/200, the five Bridge/*MenuHandlers. Reading
    arg 0 as the title labelled every in-game info box "StylizedWindow".
    `None` (MissionLib.py:1998) means untitled.

    The sixth argument is the window's CONTENT pane, not its parent:
    TacticalMenuHandlers.CreateOrdersStatusDisplay:591-611 creates
    g_pOrdersStatusUIPane, passes it here, fills it with the order buttons,
    then adds the WINDOW to the orders display (:664); Setup*Tactical reads
    the window back as the pane's GetConceptualParent() (:619, :1002).
    mainmenu.py:3319 passes a fresh STSubPane the same way; BridgeMenus.py:167
    passes None. So a pane given here is added as the window's child.
    x/y and anything after are accepted and ignored — dauntless re-styles via
    slot CSS rather than SDK pixel coords."""
    window = _STStylizedWindow("" if title is None else title)
    if content is not None:
        window.AddChild(content, 0.0, 0.0, 0)
    return window
