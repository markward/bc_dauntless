"""CEF view for the SDK ShipDisplay widget.

The SDK creates two ShipDisplay widgets per game (player + target).
Spec: docs/superpowers/specs/2026-05-28-ship-display-panel-design.md
"""
from __future__ import annotations

import json
from typing import Optional

from engine.appc.constants_generated import CLASS_CONSTANTS
from engine.ui.panel import Panel
from engine.ui import ship_icons
from engine.ui.species_icons import stem_for_ship
from engine.ui.subsystem_tree import build_families, subsystem_state
import engine.dev_mode as dev_mode
from engine.core.ids import implements


ROLE_PLAYER = "player"
ROLE_TARGET = "target"
_VALID_ROLES = (ROLE_PLAYER, ROLE_TARGET)


class _SubviewBase:
    """Common base — sub-views forward mutations to the parent panel.

    The SDK constructs sub-views via factory calls BEFORE adoption
    (parent=None), then the parent ShipDisplay adopts them via
    SetXxxDisplay. Before adoption, the parent ref is None and
    invalidation signals are silently dropped. Adoption (via
    `ShipDisplayPanel.SetXxxDisplay`) wires the parent ref and
    subsequent mutations propagate.
    """
    def __init__(self, parent: Optional["ShipDisplayPanel"]):
        self.parent: Optional["ShipDisplayPanel"] = parent

    def _invalidate(self) -> None:
        if self.parent is not None:
            self.parent._last_snapshot = None

    # SDK layout/visibility no-ops (CSS owns layout).
    def Resize(self, *args, **kwargs) -> None: pass
    def Layout(self, *args, **kwargs) -> None: pass
    def SetSkipParent(self, *args, **kwargs) -> None: pass
    def SetVisible(self, *args, **kwargs) -> None: pass
    def SetNotVisible(self, *args, **kwargs) -> None: pass
    def SetBatchChildPolys(self, *args, **kwargs) -> None: pass
    def RemoveEvents(self, *args, **kwargs) -> None: pass
    def GetHeight(self) -> float: return 0.0
    def GetWidth(self) -> float: return 0.0
    def SetPosition(self, *args, **kwargs) -> None: pass
    def GetConceptualParent(self):
        return self.parent


_SHIELDS_DISPLAY = CLASS_CONSTANTS["ShieldsDisplay"]


class _ShieldsSubview(_SubviewBase):
    """BC's ShieldsDisplay pane tree, at its measured indices: child
    DISPLAY_PANE holds TOP_PANE, SHIP_ICON and BOTTOM_PANE. Walked by
    Actions.ShipScriptActions.FlickerShields (10 campaign missions' beam-outs);
    without it that script raised and stalled the calling conversation (E1M2
    supply transfer with shields up). TOP_PANE holds BC's TOP, FRONT, REAR,
    LEFT and RIGHT shield icons, BOTTOM_PANE the BOTTOM one; the CEF arcs
    follow both through ShipDisplayPanel's `shields_hidden` payload field.
    SHIP_ICON is their sibling, so the silhouette never flickers."""
    DISPLAY_PANE = _SHIELDS_DISPLAY["DISPLAY_PANE"]
    TOP_PANE = _SHIELDS_DISPLAY["TOP_PANE"]
    SHIP_ICON = _SHIELDS_DISPLAY["SHIP_ICON"]
    BOTTOM_PANE = _SHIELDS_DISPLAY["BOTTOM_PANE"]

    def __init__(self, parent: Optional["ShipDisplayPanel"]):
        super().__init__(parent)
        from engine.appc.tg_ui.widgets import TGPane
        self._display_pane = TGPane()
        inner = {self.TOP_PANE: TGPane(), self.SHIP_ICON: TGPane(),
                 self.BOTTOM_PANE: TGPane()}
        for index in sorted(inner):
            self._display_pane.AddChild(inner[index])
        self._top_pane = inner[self.TOP_PANE]
        self._bottom_pane = inner[self.BOTTOM_PANE]

    def hidden_panes(self) -> tuple:
        """(top_hidden, bottom_hidden). Read-only: FlickerShields owns the
        state, through the panes' own SetVisible / SetNotVisible."""
        return (not self._top_pane.IsVisible(),
                not self._bottom_pane.IsVisible())

    def GetNthChild(self, n):
        return self._display_pane if n == self.DISPLAY_PANE else None

    def UpdateForNewShip(self) -> None:
        self._invalidate()


class _DamageSubview(_SubviewBase):
    def UpdateForNewShip(self) -> None:
        self._invalidate()
    def RepositionUI(self, *args, **kwargs) -> None: pass
    def HideIcons(self, *args, **kwargs) -> None: pass
    def ShowIcons(self, *args, **kwargs) -> None: pass


class _HullGaugeSubview(_SubviewBase):
    def __init__(self, parent: Optional["ShipDisplayPanel"]):
        super().__init__(parent)
        self._object = None
    def SetObject(self, hull) -> None:
        self._object = hull
        self._invalidate()
    def SetFillColor(self, *args, **kwargs) -> None: pass
    def SetEmptyColor(self, *args, **kwargs) -> None: pass


# How often the PLAYER ship display is polled. The target role stays per-frame.
PLAYER_SHIP_POLL_S = 0.1


class ShipDisplayPanel(Panel):
    def __init__(self, role: str):
        super().__init__()
        assert role in _VALID_ROLES, "role must be 'player' or 'target'"
        self._role: str = role
        self._ship_id: int = 0  # App.NULL_ID — bound in Task 4
        self._last_snapshot: Optional[tuple] = None
        # Both roles can minimize (user-driven UX; the SDK's role gate
        # on SetMinimized predates our CEF UI). Player honours
        # SetMinimizable so SDK scripts can still hard-disable if needed.
        self._minimizable: bool = True
        self._minimized: bool = False
        self._visible: bool = True
        # Target role: the family the player opened, scoped to one ship.
        self._open_family: Optional[str] = None
        self._open_ship_id: int = 0
        self._shields = _ShieldsSubview(parent=self)
        self._damage  = _DamageSubview(parent=self)
        self._gauge   = _HullGaugeSubview(parent=self)

    @property
    def name(self) -> str:
        return "ship-" + self._role

    # SDK widget API ----------------------------------------------------
    def SetShipID(self, ship_id) -> None:
        self._ship_id = int(ship_id)
        self._last_snapshot = None  # force re-emit on next tick

    def SetShipIDVar(self, ship_id) -> None:
        """SDK alias used by ShipDisplay.SetShipID at line 148."""
        self._ship_id = int(ship_id)
        self._last_snapshot = None

    def GetShipID(self) -> int:
        return self._ship_id

    def SetMinimizable(self, value) -> None:
        self._minimizable = bool(value)
        self._last_snapshot = None

    def SetMinimized(self, value) -> None:
        self._minimized = bool(value)
        self._last_snapshot = None

    def SetNotMinimized(self, *_args) -> None:
        """BC's STStylizedWindow.SetNotMinimized (ShipDisplay derives it).
        E1M2.DamageDisplay:5434-5435 restores both displays this way before
        its tutorial step."""
        self.SetMinimized(False)

    def IsMinimized(self) -> int:
        return 1 if self._minimized else 0

    def IsMinimizable(self) -> int:
        return 1 if self._minimizable else 0

    # SDK visibility API — mirrors what TacticalControlWindow.py:441
    # calls on pEnemyShipDisplay. Tracks a Python-side _visible flag
    # separate from CSS hidden so SDK queries get a sensible answer.
    def SetVisible(self, *args, **kwargs) -> None:
        self.visible = True
        self._last_snapshot = None

    def SetNotVisible(self, *args, **kwargs) -> None:
        self.visible = False
        self._last_snapshot = None

    def IsVisible(self) -> int:
        return 1 if self._visible else 0

    def GetObjID(self) -> int:
        """SDK identity. Stable for the panel's lifetime; not a real
        TGObject ID but distinct per instance."""
        return id(self) & 0x7FFFFFFF  # positive 31-bit int for SDK compat

    # Sub-view getters/adopters -----------------------------------------
    def GetShieldsDisplay(self) -> "_ShieldsSubview": return self._shields
    def GetDamageDisplay(self)  -> "_DamageSubview":  return self._damage
    def GetHealthGauge(self)    -> "_HullGaugeSubview": return self._gauge

    def SetShieldsDisplay(self, subview: "_ShieldsSubview") -> None:
        self._shields.parent = None
        subview.parent = self
        self._shields = subview
        self._last_snapshot = None

    def SetDamageDisplay(self, subview: "_DamageSubview") -> None:
        self._damage.parent = None
        subview.parent = self
        self._damage = subview
        self._last_snapshot = None

    def SetHealthGauge(self, subview: "_HullGaugeSubview") -> None:
        self._gauge.parent = None
        subview.parent = self
        self._gauge = subview
        self._last_snapshot = None

    # SDK layout/chrome no-ops. The SDK construction path at
    # sdk/Build/scripts/Tactical/Interface/ShipDisplay.py:79-100 calls
    # these on the parent ShipDisplay — they must exist or construction
    # crashes. CSS owns layout, so they don't do anything except return
    # sensible defaults.
    def SetFixedSize(self, *args, **kwargs) -> None: pass
    def SetMaximumSize(self, *args, **kwargs) -> None: pass
    def SetPosition(self, *args, **kwargs) -> None: pass
    # TacticalControlWindow.RepositionUI:508 nudges the enemy display below
    # the open officer menu (unguarded, whenever a menu is up).
    def Move(self, *args, **kwargs) -> None: pass
    def Resize(self, *args, **kwargs) -> None: pass
    def AlignTo(self, *args, **kwargs) -> None: pass
    def Layout(self, *args, **kwargs) -> None: pass
    def InteriorChangedSize(self, *args, **kwargs) -> None: pass
    def SetBatchChildPolys(self, *args, **kwargs) -> None: pass
    def SetUseFocusGlass(self, *args, **kwargs) -> None: pass
    def SetNoFocus(self, *args, **kwargs) -> None: pass
    def SetAlwaysHandleEvents(self, *args, **kwargs) -> None: pass
    def AddChild(self, *args, **kwargs) -> None: pass
    def SetUseScrolling(self, *args, **kwargs) -> None: pass
    def SetName(self, name: str = "") -> None: pass
    def GetConceptualParent(self):
        """SDK uses this for sub-views to walk back to the owning panel.
        On the panel itself, return None — there is no parent panel."""
        return None

    # Dimension getters return per-role constants so SDK chained math
    # (e.g. RepositionUI's "anchor to corner, chain by widths") resolves
    # without crashing. Values are not authoritative for layout.
    def GetLeft(self)         -> float: return 0.0
    def GetTop(self)          -> float: return 0.0
    def GetWidth(self)        -> float: return 0.2
    def GetHeight(self)       -> float: return 0.2
    def GetBorderWidth(self)  -> float: return 0.0
    def GetBorderHeight(self) -> float: return 0.0
    def GetMaximumInteriorWidth(self)  -> float: return 0.2
    def GetMaximumInteriorHeight(self) -> float: return 0.2

    # GetInteriorPane returns a sentinel that quacks like a pane —
    # the SDK only ever calls Resize/Layout on it, both no-ops.
    def GetInteriorPane(self):
        return self._gauge  # any _SubviewBase instance will accept Resize

    def _snapshot(self) -> tuple:
        # self._visible is driven by the host loop's view-mode wiring —
        # False while in bridge view, True in exterior/tactical. When
        # False, the JS payload's visible=False hides the panel entirely.
        if not self._visible:
            self._open_family, self._open_ship_id = None, 0
            return (None, "", "NONE", "", 0.0, (0.0,) * 6, (),
                    None, self._minimized, False, _NO_TREE,
                    (False, False))
        ship = _resolve_ship_for_role(self._role)
        if ship is None:
            self._open_family, self._open_ship_id = None, 0
            return (None, "", "NONE", "", 0.0, (0.0,) * 6, (),
                    None, self._minimized, False, _NO_TREE,
                    (False, False))
        player       = _get_player()
        ship_id      = ship.GetObjID() if hasattr(ship, "GetObjID") else 0
        name         = ship.GetName() if hasattr(ship, "GetName") else ""
        affiliation  = _affiliation_for(ship, player)
        species_key  = _species_key_for(ship)
        hull_pct     = _hull_pct(ship)
        shields_pct  = _shields_tuple(ship)
        damage_icons_list = _damage_icon_descriptors(ship)
        # Frozen form for snapshot equality. Position2D / icon_key
        # don't change at runtime, so bucket state only — that's the
        # field that actually flips frame-to-frame.
        damage_frozen = tuple(
            (d["icon_key"], d["x_px"], d["y_px"], d["state"])
            for d in damage_icons_list
        )
        # Range is not in the snapshot (nothing displays it, and it changes
        # every frame); speed is rounded to what the page shows.
        speed_kph = None
        if self._role == ROLE_TARGET:
            _range, speed = _range_and_speed_to(ship, player)
            speed_kph = None if speed is None else int(round(speed))
        # FlickerShields only ever walks the player display (pTCW.GetShipDisplay),
        # so the target arcs never hide whatever its panes say.
        shields_hidden = (self._shields.hidden_panes()
                          if self._role == ROLE_PLAYER else (False, False))
        tree = (self._tree_state(ship, ship_id, player)
                if self._role == ROLE_TARGET else _NO_TREE)
        return (ship_id, name, affiliation, species_key, hull_pct,
                shields_pct, damage_frozen, speed_kph,
                self._minimized, True, tree, shields_hidden)

    def _tree_state(self, ship, ship_id: int, player) -> tuple:
        """(families, open_family, locked) for the target role. Frozen
        dataclasses only: no SVG text here, the snapshot is built every
        frame."""
        contact = None
        try:
            import App
            menu = App.STTargetMenu_GetTargetMenu()
            contact = menu.contact_for(ship) if menu is not None else None
        except Exception as _e:
            dev_mode.log_swallowed("target panel contact lookup", _e)
        # A cloaked contact is targetable at ship level only.
        targetable = contact is None or contact.subsystems_targetable
        families = build_families(ship) if targetable else ()
        if (ship_id != self._open_ship_id
                or self._open_family not in {f.name for f in families}):
            self._open_family = None
        self._open_ship_id = ship_id
        locked = None
        if targetable and player is not None and player.GetTarget() is ship:
            sub = player.GetTargetSubsystem()
            if sub is not None:
                locked = sub.GetName()
        return (families, self._open_family, locked)

    # Panel framework ---------------------------------------------------
    def render_payload(self) -> Optional[str]:
        snap = self._snapshot()
        if snap == self._last_snapshot:
            return None
        self._last_snapshot = snap
        (ship_id, name, affiliation, species, hull_pct,
         shields, damage_frozen, speed_kph,
         minimized, visible, tree, (top_hidden, bottom_hidden)) = snap
        ship_now = _resolve_ship_for_role(self._role) if visible else None
        damage_icons_list = _damage_icon_descriptors(ship_now) if ship_now else []
        range_km = None
        if ship_now is not None and self._role == ROLE_TARGET:
            range_km, _speed = _range_and_speed_to(ship_now, _get_player())
        payload = {
            "visible":      visible,
            "ship_name":    name,
            "affiliation":  affiliation,
            "species":      species,
            "hull_pct":     hull_pct,
            "shields_pct":  list(shields),
            "damage_icons": damage_icons_list,
            "range_km":     range_km,
            "speed_kph":    speed_kph,
            "minimized":    minimized,
            "shields_hidden": {"top_pane": top_hidden,
                               "bottom_pane": bottom_hidden},
            "families":     [_family_json(f) for f in tree[0]],
            "icons":        _icons_json(tree[0]),
            "open_family":  tree[1],
            "locked":       tree[2],
        }
        payload["silhouette_url"] = ship_icons.icon_path_for_species(payload["species"])
        return ("setShipDisplay(" + json.dumps(self._role) + ", " +
                json.dumps(payload) + ");")

    def dispatch_event(self, action: str) -> bool:
        if action == "minimize-toggle":
            self._minimized = not self._minimized
            self._last_snapshot = None
            return True
        if self._role == ROLE_TARGET:
            verb, _, family = action.partition("/")
            if verb == "open" and family:
                self._open_family = (None if self._open_family == family
                                     else family)
                self._last_snapshot = None
                return True
            if verb == "show" and family:
                self._open_family = family
                self._last_snapshot = None
                return True
            if verb == "close" and not family:
                self._open_family = None
                self._last_snapshot = None
                return True
        return False

    @property
    def poll_interval_s(self) -> float:
        """Player role polled at 10 Hz; the target role stays per-frame.

        Shield and hull bars are continuous data (shields only change at BC's
        0.5 s charge tick), so a bar may trail a hit by up to 100 ms --
        accepted. The target role carries the subsystem picker and its lock
        marker, so it is not throttled.

        Interaction is unaffected: input goes through dispatch_event, visibility
        flips through the visible setter, and discrete state changes through
        mark_due (host_loop._mark_hud_due_on_changes), all of which draw on the
        next frame.
        """
        return PLAYER_SHIP_POLL_S if self._role == ROLE_PLAYER else 0.0

    def invalidate(self) -> None:
        self._last_snapshot = None


_NO_TREE = ((), None, None)


def _icons_json(families) -> dict:
    """{icon_key: svg} for every distinct key the families and members use,
    so each glyph crosses the wire once."""
    from engine.ui import subsystem_icons
    keys = []
    for fam in families:
        keys.append(fam.icon_key)
        keys.extend(m.icon_key for m in fam.members)
    return {k: subsystem_icons.svg_for_key(k) for k in dict.fromkeys(keys)}


def _family_json(fam) -> dict:
    return {
        "name": fam.name, "state": fam.state, "icon_key": fam.icon_key,
        "lockable": fam.lockable, "x_px": fam.x_px, "y_px": fam.y_px,
        "members": [{
            "name": m.name, "state": m.state, "icon_key": m.icon_key,
            "x_px": m.x_px, "y_px": m.y_px, "pct": m.pct,
        } for m in fam.members],
    }


# ---------------------------------------------------------------------
# Snapshot generation helpers
# ---------------------------------------------------------------------

def _get_player():
    """Returns the current player ship, or None."""
    try:
        from engine.core.game import Game_GetCurrentGame
        game = Game_GetCurrentGame()
        return game.GetPlayer() if game is not None else None
    except Exception:
        return None


def _current_episode():
    """Returns the current episode, or None if no game is loaded."""
    try:
        from engine.core.game import Game_GetCurrentGame
        game = Game_GetCurrentGame()
        return game.GetCurrentEpisode() if game else None
    except Exception:
        return None


def player_sensors_offline() -> bool:
    """True iff the player's own SensorSubsystem reports IsDisabled or
    IsDestroyed. Used to gate target-list visibility, IFF colouring, and
    target-panel resolution. Spec §4.3."""
    from engine.appc.subsystems import _is_offline
    from engine.core.game import Game_GetCurrentGame
    game = Game_GetCurrentGame()
    player = game.GetPlayer() if game else None
    if player is None:
        return False
    sensors = (player.GetSensorSubsystem()
               if hasattr(player, "GetSensorSubsystem") else None)
    return _is_offline(sensors)


def _resolve_ship_for_role(role: str):
    """Returns the ship the panel renders for, or None for the no-target
    empty state.

    The SDK gates target display behind SensorSubsystem.IsObjectKnown()
    (ShieldsDisplay.SetShipIcon at sdk/Build/scripts/Tactical/Interface/
    ShieldsDisplay.py:329-338): an unidentified target shows no data.
    Contacts are now identified by the player-only contact manager after
    a dwell (sensor-tiers spec §5), so the gate is applied here.

    Project 5 sensor gate (§4.3): when the player's sensors are offline,
    target-role resolves to None (panel goes to empty state). Player
    role is unaffected — you always know who you are.
    """
    player = _get_player()
    if player is None:
        return None
    if role == ROLE_PLAYER:
        return player
    if player_sensors_offline():
        return None
    target = player.GetTarget() if hasattr(player, "GetTarget") else None
    # The SDK resolves the target via ShipClass_GetObjectByID and renders
    # nothing when it isn't a ship (ShieldsDisplay.py:349) — a targeted
    # planet or sun must not draw as a 0%-hull ship.
    from engine.appc.ships import ShipClass_Cast
    ship = ShipClass_Cast(target)
    # The SDK gate (ShieldsDisplay.SetShipIcon, ShieldsDisplay.py:329-338):
    # an unidentified target shows no data. Contacts are now identified by
    # the contact manager, so the gate is applied (sensor-tiers spec §5).
    sensors = (player.GetSensorSubsystem()
               if hasattr(player, "GetSensorSubsystem") else None)
    if ship is not None and sensors is not None and not sensors.IsObjectKnown(ship):
        return None
    return ship


def _affiliation_for(ship, player) -> str:
    """Map ship affiliation to the snapshot string used by the CSS layer.

    Project 5 sensor gate (§4.3): when the player's own sensors are
    offline, every non-player ship maps to UNKNOWN. Player-self
    short-circuits FRIENDLY above this check so you can always see who
    you are.
    """
    try:
        if player is None or ship is None:
            return "NONE"
        if ship is player:
            return "FRIENDLY"
        if player_sensors_offline():
            return "UNKNOWN"
        episode = _current_episode()
        mission = episode.GetCurrentMission() if episode else None
        if mission is not None:
            for kind, group_getter in (
                ("FRIENDLY", "GetFriendlyGroup"),
                ("ENEMY",    "GetEnemyGroup"),
                ("NEUTRAL",  "GetNeutralGroup"),
            ):
                group = getattr(mission, group_getter, lambda: None)()
                if group is not None and group.IsNameInGroup(ship.GetName()):
                    return kind
    except Exception as _e:
        dev_mode.log_swallowed("resolve ship allegiance", _e)
    return "UNKNOWN"


def _species_key_for(ship) -> str:
    """Returns the TGA filename stem (e.g. 'Galaxy', 'BirdOfPrey') for
    the ship's species, or '' when no icon is registered.

    Phase 1 ships expose `GetSpecies()` returning the integer enum
    from sdk/Build/scripts/Multiplayer/SpeciesToShip.py; we map that
    to the filename stem from sdk/Build/scripts/Icons/ShipIcons.py via
    species_icons.stem_for_ship, which prefers a Foundation ShipDef's
    authored `iconName` over the species (a mod ship reuses a stock
    species id, so the species alone draws the wrong hull).
    """
    try:
        stem = stem_for_ship(ship)
        return stem if stem else ""
    except Exception:
        return ""


def _hull_pct(ship) -> float:
    try:
        hull = ship.GetHull()
        if hull is None:
            return 0.0
        mx = hull.GetMaxCondition()
        if mx <= 0:
            return 0.0
        return float(hull.GetCondition()) / float(mx)
    except Exception:
        return 0.0


def _shields_tuple(ship) -> tuple[float, ...]:
    try:
        sh = ship.GetShieldSubsystem()
        if sh is None:
            return (0.0,) * 6
        # THE BAR MUST AGREE WITH WHETHER SHIELDS ACTUALLY BLOCK. Drawing a
        # full bar for shields that absorb nothing is the panel contradicting
        # the shield bubble rendered beside it, which is gated on this same
        # predicate (host_loop.py:1551) — as is the beam stop.
        #
        # This generalises a rule that used to be written here for ONE reason:
        # a ship mid cloak-transition has its shields down, so the panel showed
        # them down rather than the preserved charge. `shields_block` covers
        # that case and every sibling — generator missing, powered off,
        # disabled, destroyed, and the dev disable-NPC-shields cheat.
        #
        # Measured before changing, because two of those were live bugs and one
        # was not: a DISABLED or DESTROYED generator drew its stored charge as
        # a full bar (shoot out a ship's shield generator and the panel claimed
        # it still had shields), while a merely powered-OFF one already read
        # zero via GetSingleShieldPercentage's own short-circuit.
        #
        # Hides, does not drain: the stored charge is untouched and returns the
        # moment the generator does — the same snap-back the cloak case relied
        # on.
        from engine.appc.combat import shields_block
        if not shields_block(ship):
            return (0.0,) * sh.NUM_SHIELDS
        return tuple(sh.GetSingleShieldPercentage(f) for f in range(sh.NUM_SHIELDS))
    except Exception:
        return (0.0,) * 6


# Source getters for the hardpoint walk. Each getter returns either
# a single subsystem or None. We recurse into children to pick up
# per-bank phasers, per-tube torpedoes, etc. — those carry their own
# Position2D from the hardpoint.
_DAMAGE_SOURCE_GETTERS = (
    "GetHull",
    "GetSensorSubsystem",
    "GetShieldSubsystem",
    "GetImpulseEngineSubsystem",
    "GetWarpEngineSubsystem",
    "GetPowerSubsystem",
    "GetRepairSubsystem",
    "GetCloakingSubsystem",
    "GetPhaserSystem",
    "GetTorpedoSystem",
    "GetPulseWeaponSystem",
    "GetTractorBeamSystem",
)


def _iter_damage_subsystems(ship):
    """Yield every ShipSubsystem reachable from ``ship`` via the
    standard damage source getters, recursing into child subsystems
    so per-bank phasers and per-tube torpedoes surface alongside
    their parent weapon systems. No filtering here — the caller
    decides which rows to render."""
    if ship is None:
        return
    seen = set()
    for getter_name in _DAMAGE_SOURCE_GETTERS:
        getter = getattr(ship, getter_name, None)
        if getter is None:
            continue
        try:
            sub = getter()
        except Exception:
            continue
        if sub is None or id(sub) in seen:
            continue
        seen.add(id(sub))
        yield sub
        try:
            n = sub.GetNumChildSubsystems()
        except Exception:
            continue
        for i in range(n):
            try:
                child = sub.GetChildSubsystem(i)
            except Exception:
                continue
            if child is None or id(child) in seen:
                continue
            seen.add(id(child))
            yield child


def _damage_icon_descriptors(ship):
    """Per-row descriptors for the damage overlay. Filters to
    subsystems with a non-zero Position2D — the SDK uses (0, 0) to
    mean "don't display." Each descriptor:

        {
          "icon_key": str,        # engine.ui.subsystem_icons key
          "icon_svg": str | None, # inline SVG, or None if no glyph available
          "x_px":    float,       # hardpoint pixel coord, SDK 640x480 frame
          "y_px":    float,
          "state":   "healthy" | "damaged" | "disabled" | "destroyed",
        }
    """
    from engine.ui import subsystem_icons
    out: list[dict] = []
    for sub in _iter_damage_subsystems(ship):
        try:
            pos = sub.GetPosition2D()
        except Exception:
            continue
        if not isinstance(pos, tuple) or len(pos) != 2:
            continue
        x_px, y_px = float(pos[0]), float(pos[1])
        if x_px == 0.0 and y_px == 0.0:
            continue
        icon_key = subsystem_icons.icon_key_for(sub)
        out.append({
            "icon_key": icon_key,
            "icon_svg": subsystem_icons.svg_for_key(icon_key),
            "x_px":     x_px,
            "y_px":     y_px,
            "state":    _row_state(sub),
        })
    return out


# Moved to engine.ui.subsystem_tree; kept as a name for the damage descriptors.
_row_state = subsystem_state


def _range_and_speed_to(ship, player):
    """Returns (range_km, speed_kph) for the target panel; None,None on error.

    Positions and velocities are read in BC's internal game units (GU);
    convert to km / kph at this display boundary via engine.units.

    Range is the distance to the target's BOUNDING SPHERE, not its centre —
    BC's readout convention (confirmed live: orbiting Haven, radius 90 GU,
    the original game reads ~25 km = the authored radius+150 GU orbit
    measured from the surface). Negligible for small ships, decisive for
    planets/stations.

    target_menu.surface_gu_to is the ONE place the player-to-contact vector is
    derived — the frame's Contact record when there is one, and the same
    perception._surface_gu arithmetic (via perception.measure_surface_gu_to) when
    there is not (a targeted planet or station is an ObjectClass, and
    contact_index buckets ships only). No local fallback: this function used to
    repeat the whole derivation behind an `is None` guard, so what was billed as
    replacing five independent derivations actually left two of them in place.
    It is also why the GetWorldLocation()/GetTranslate() split with
    reticle_text's twin could persist; both now go through
    engine.appc.subsystems._get_xyz.
    """
    from engine.appc.target_menu import surface_gu_to
    from engine.units import GU_TO_KM, GUPS_TO_KPH
    try:
        if player is None or ship is None:
            return None, None
        range_km = surface_gu_to(ship, player) * GU_TO_KM
        # implements: a planet has no GetVelocityTG; TGObject's catch-all
        # used to answer a stub whose speed read 0.0, as None does (Stage 4d
        # R1).
        vel = ship.GetVelocityTG() if implements(ship, "GetVelocityTG") else None
        if vel is None:
            speed_kph = 0.0
        else:
            speed_gups = (vel.x*vel.x + vel.y*vel.y + vel.z*vel.z) ** 0.5
            speed_kph = speed_gups * GUPS_TO_KPH
        return range_km, speed_kph
    except Exception:
        return None, None
