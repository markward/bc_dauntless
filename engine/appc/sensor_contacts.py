"""For the player's sensors: which contacts are in which band, and which are
on their way to being identified (sensor-tiers spec §1).

BC keeps this on a player-only singleton (RE'd: the global contact manager
@0x0098C000, every entry point gated on GetParentShip() == GetPlayerShip()), so
this module is player-only too. AI ships never identify.

- A sweep every `sweep_period_s` (BC: 1.0 s) walks the player's set and diffs
  near (`near_fraction` x range, BC: half) and far (full range) membership.
  Bands are PURE DISTANCE, as BC's are: E8M1 relies on FAR firing for a ship
  inside a nebula before it can be seen.
- Crossings post ET_SENSORS_SHIP_FAR/NEAR_PROXIMITY as a TGBoolEvent
  (1 entered / 0 left), source = the contact (the SDK handlers read
  GetSource()), destination = the player's sensors.
- A contact in the near band that can_detect passes and is not known gets a
  pending identification at now + identification_time_s (BC: 4.0 s). A passive
  entry re-checks near band + can_detect when it falls due; a scan entry
  (schedule_scan) commits unconditionally. Commit = _identify_one.
- Identity survives leaving range. A contact leaving the set is purged and
  forgotten; the player leaving its set wipes the lot (BC HandleExitSet).

Continuity (sensor continuity/occlusion spec):

- A contact is CONCEALED (`is_concealed`) when it is in the player's set,
  inside player sensor range, and HIDDEN (`not can_detect`: a major rock, the
  dense nebula core) -- and not fully cloaked. Mark's rulings (2026-10-05):
  1A, cloak never starts the clock -- identity survives cloak, as in BC
  (perception still asks can_detect, so the row behaves as before); 2A, a
  medium alone (`sensor_media.medium_unknown`: an asteroid field, moderate
  nebula) never loses the track -- it only changes the DISPLAY to Unknown
  (`shows_identity`). Leaving range is never concealment either.
- Each sweep, a KNOWN contact that is concealed starts (or keeps) its clock in
  the `concealed_since` table; one that is not has its clock cleared. Concealed for
  `continuity_window_s` (dial, 5.0 s) => LOST TRACK: RemoveKnownObject, then
  `Bridge.HelmMenuHandlers.ExitedSet(obj)` called directly (via the
  `_helm_exited_set` seam) to drop its Hail button. Never a synthetic
  ET_EXITED_SET. The clock is read on the sweep, so the window is accurate to
  one `sweep_period_s`.
- Passive arming and passive commit both require can_detect and the contact
  not to read Unknown by medium (`_unknown_by_medium`): no passive
  identification inside a field or nebula. A scan entry is dropped if a major
  rock blocks the line when it falls due (only while
  `ENHANCED_SENSOR_CONTEST` is on, as for can_detect); a successful scan
  records `scanned_at` (a one-window name glimpse in a medium, after which
  the display reverts to Unknown and the ship stays known), and if the
  contact is concealed (hidden) its clock restarts from the scan -- one
  window, then the track is lost.
- `shows_identity(obj)` is the ONE display answer for the target-list
  caption, the reticle name and the Science Scan button label: known AND
  (not unknown-by-medium OR scanned within the window). Never re-derive it at
  a call site.
- Each sweep the Science Scan Object button of every contact is renamed
  between its "Unknown N" placeholder and its real name whenever its
  shows_identity answer changes (the `shown_real` table remembers the last one).
  Because it syncs on the 1 s sweep, the Science label can lag the target
  list and reticle (which ask shows_identity every frame) by up to one
  sweep -- it never shows a name the player had not legitimately seen.
  Caveat: Scan buttons are keyed by label, so two KNOWN ships sharing a
  display name share one Scan button.
- Only ships have a signature: a planet (any non-ShipClass contact) is never
  concealed and never reads Unknown by medium (`_has_signature`).
- A scan of a KNOWN contact that reads Unknown in a medium is re-armed; its
  commit restarts the glimpse and the clock without a second
  ET_SENSORS_SHIP_IDENTIFIED. A scan in clear space whose contact then
  enters a medium keeps its glimpse until that window (from the scan) ends.

Ticked every sim frame from host_loop (sim-gated). Never call from
render_payload.
"""
import _dauntless_host as _h

import App
import engine.dev_mode as dev_mode
from engine.appc import contact_refresh, sensor_dials
from engine.core.ids import implements

# THE STATE AND THE SMALL ENTRIES ARE C (C runtime phase 2 T19b part B slice
# S3; native/src/host/sensor_contacts_native.h). The manager's tables (near,
# far, pending, concealed_since, scanned_at, shown_real), its next sweep time
# and its player record live there, weak by OBJECT as the module's WeakSets
# and WeakKeyDictionaries were; there is no Python copy. The names below are
# bound to the C functions: native code calls those functions, never these
# names, so a patch of one is seen by Python callers only. The clock is the
# sensor queries' (float(App.g_kUtopiaModule.GetGameTime()), 0.0 on any
# Exception).
#
# Still Python, until slice S4: tick, the sweep, the commit, the continuity
# clock, the lost track and the Science label sync, which read and write the
# C state through `_get` / `_put` / `_drop` and friends below (private; S4
# deletes them). `_helm_exited_set` and `_scan_menu` stay Python for good:
# they are the SDK callouts, called by name.
reset = _h.sensor_contacts_reset
is_pending = _h.sensor_contacts_is_pending
current_player = _h.sensor_contacts_current_player
_sensors_of = _h.sensor_contacts_sensors_of
player_knows = _h.sensor_contacts_player_knows
shows_identity = _h.sensor_contacts_shows_identity
concealed_since = _h.sensor_contacts_concealed_since
schedule_scan = _h.sensor_contacts_schedule_scan
on_exited_set = _h.sensor_contacts_on_exited_set
_sync_player = _h.sensor_contacts_sync_player

_get = _h.sensor_contacts_get
_put = _h.sensor_contacts_put
_drop = _h.sensor_contacts_drop


def _has_signature(obj) -> bool:
    """Only ships can be concealed or read Unknown by medium. A planet (any
    non-ShipClass contact) has no signature to hide -- the same exemption
    sensor_detection.clear_undetectable_player_lock makes -- so it never
    loses track and never reads Unknown (controller ruling, Task 4 fix 1)."""
    from engine.appc.ships import ShipClass
    return isinstance(obj, ShipClass)


def is_concealed(player, obj) -> bool:
    """Does *obj* run the lost-track clock? In the player's set, IN REACH
    (sensor_detection.in_reach: unshrunk range, or BC's memory / over-boost
    unless jammed -- sub-project 3), HIDDEN (`not can_detect`) and not fully
    cloaked. Cloak (ruling 1A) and a medium alone (ruling 2A) never conceal;
    leaving REACH is never concealment. Never true for a non-ShipClass
    contact (`_has_signature`)."""
    if player is None or obj is None or not _has_signature(obj):
        return False
    try:
        pset = player.GetContainingSet() if implements(player, "GetContainingSet") else None
        oset = obj.GetContainingSet() if implements(obj, "GetContainingSet") else None
        if pset is None or oset is not pset:
            return False
        from engine.appc.sensor_detection import (can_detect, in_reach,
                                                  is_hidden_by_cloak)
        if not in_reach(player, obj):
            return False
        if is_hidden_by_cloak(obj):
            return False
        return not can_detect(player, obj)
    except Exception as e:
        dev_mode.log_swallowed("sensor_contacts.is_concealed", e)
        return False


def _unknown_by_medium(obj) -> bool:
    """Does *obj* read Unknown by medium? Ships only (`_has_signature`).
    Gates passive identification; never starts the lost-track clock."""
    if not _has_signature(obj):
        return False
    from engine.appc import sensor_media
    try:
        return bool(sensor_media.medium_unknown(obj))
    except Exception as e:
        dev_mode.log_swallowed("sensor_contacts._unknown_by_medium", e)
        return False


def _helm_exited_set(obj) -> None:
    """Drop *obj*'s Hail button (or fleet submenu) the way BC does when a
    contact leaves: the SDK's own `Bridge.HelmMenuHandlers.ExitedSet`, called
    directly with no event. A seam so unit tests (no bridge menus) can record
    the call; the real call is exercised by
    tests/integration/test_sensor_continuity_science.py."""
    try:
        import Bridge.HelmMenuHandlers as helm
    except ImportError:
        return
    helm.ExitedSet(obj)


def _lose_track(player, sensors, obj) -> None:
    """Concealed for the whole window: forget identity and drop the Hail
    button. Never posts ET_EXITED_SET -- the contact is still in the set."""
    try:
        sensors.RemoveKnownObject(obj)
    except Exception as e:
        dev_mode.log_swallowed("sensor_contacts lost-track RemoveKnownObject", e)
    try:
        _helm_exited_set(obj)
    except Exception as e:
        dev_mode.log_swallowed("sensor_contacts lost-track Helm ExitedSet", e)
    _drop("concealed_since", obj)
    _drop("scanned_at", obj)
    contact_refresh.mark_dirty("lose_track")


def _scan_menu():
    try:
        import MissionLib
        return MissionLib.GetCharacterSubmenu("Science", "Scan Object")
    except Exception:
        return None


def _sync_science_label(obj, now_gt) -> None:
    """Rename *obj*'s Scan Object button between its placeholder and its real
    name when its shows_identity answer changes. No-op without a button."""
    want_real = shows_identity(obj, now_gt)
    prior = _get("shown_real", obj)
    if prior is want_real:
        return
    _put("shown_real", obj, want_real)
    if prior is None and not want_real and not player_knows(obj):
        # First sight of a never-identified contact: its button (if any) was
        # built with the placeholder already (science_scan_labels wraps
        # CreateScanButton). Buttons are keyed by LABEL, so looking one up by
        # this contact's real name could find a known NAMESAKE's button.
        return
    try:
        from engine.appc import unknown_labels
        menu = _scan_menu()
        real = obj.GetDisplayName()
        has_real_button = menu is not None and menu.GetButtonW(real) is not None
        label = unknown_labels.current(obj)
        if want_real:
            if label is not None and menu is not None:
                menu.RenameButton(label, real)
            return
        if label is None and (has_real_button or _listed(obj)):
            label = unknown_labels.placeholder(obj)
        if label is not None and has_real_button:
            menu.RenameButton(real, label)
    except Exception as e:
        dev_mode.log_swallowed("sensor_contacts science label sync", e)


def _listed(obj) -> bool:
    """Is *obj* a targetable row in the player's target list?"""
    try:
        from engine.appc.target_menu import STTargetMenu_GetTargetMenu
        tm = STTargetMenu_GetTargetMenu()
        c = tm.contact_for(obj) if tm is not None else None
        return bool(c is not None and c.targetable)
    except Exception:
        return False


def _contacts(player):
    """Ships and planets in the player's set, minus the player — exactly the
    filter the old passive sweep used (contact_index buckets ships only, and
    planets must still be identifiable). Rock asteroids (the rock flag) are ShipClass and
    are included, as they were before; rock-field scenery rocks are not set
    objects and never appear here."""
    from engine.appc.ships import ShipClass
    from engine.appc.planet import Planet
    pset = player.GetContainingSet() if implements(player, "GetContainingSet") else None
    if pset is None or not hasattr(pset, "GetObjectList"):
        return ()
    return tuple(o for o in pset.GetObjectList()
                 if o is not None and o is not player
                 and isinstance(o, (ShipClass, Planet)))


def _post(event_type, obj, entered: bool, sensors) -> None:
    evt = App.TGBoolEvent_Create()
    evt.SetEventType(event_type)
    evt.SetBool(1 if entered else 0)
    evt.SetSource(obj)
    evt.SetDestination(sensors)
    App.g_kEventManager.AddEvent(evt)


def _in_near_band(player, obj) -> bool:
    from engine.appc.sensor_detection import effective_sensor_range
    if effective_sensor_range(player) <= 0.0:
        return False
    sensors = player.GetSensorSubsystem()
    return sensors is not None and bool(sensors.IsObjectNear(obj))


def _scan_blocked(player, obj) -> bool:
    """A scan never sees through a major rock -- under the same toggle that
    gates occlusion inside can_detect."""
    from engine.appc import sensor_detection, sensor_occlusion
    return bool(sensor_detection.ENHANCED_SENSOR_CONTEST
                and sensor_occlusion.blocked(player, obj))


def _commit_due(player, sensors, now_gt) -> None:
    from engine.appc.sensor_detection import can_detect
    from engine.appc.sensor_identification import _identify_one
    for obj, (due, by_scan) in _h.sensor_contacts_pending_items():
        if now_gt < due:
            continue
        _drop("pending", obj)
        known = bool(sensors.IsObjectKnown(obj))
        if by_scan:
            if _scan_blocked(player, obj):
                continue
            # A KNOWN contact here is a rescan of one reading Unknown in a
            # medium: restart its glimpse without re-identifying it (no
            # second ET_SENSORS_SHIP_IDENTIFIED -- _identify_one would
            # refuse a known contact anyway).
            if known or _identify_one(sensors, obj):
                _put("scanned_at", obj, now_gt)
                if is_concealed(player, obj):
                    _put("concealed_since", obj, now_gt)   # one window from the scan
        elif (not known and _in_near_band(player, obj)
              and can_detect(player, obj) and not _unknown_by_medium(obj)):
            _identify_one(sensors, obj)


def _sweep(player, sensors, now_gt) -> None:
    from engine.appc.sensor_detection import can_detect, effective_sensor_range
    alive = effective_sensor_range(player) > 0.0   # BC's sweep bails on dead sensors
    dwell = sensor_dials.get("identification_time_s")
    for obj in _contacts(player):
        far = alive and bool(sensors.IsObjectFar(obj))
        near = alive and bool(sensors.IsObjectNear(obj))
        was_far = _get("far", obj) is not None
        was_near = _get("near", obj) is not None
        if far and not was_far:
            _put("far", obj, True)
            _post(App.ET_SENSORS_SHIP_FAR_PROXIMITY, obj, True, sensors)
        if near and not was_near:
            _put("near", obj, True)
            _post(App.ET_SENSORS_SHIP_NEAR_PROXIMITY, obj, True, sensors)
        if was_near and not near:
            _drop("near", obj)
            _post(App.ET_SENSORS_SHIP_NEAR_PROXIMITY, obj, False, sensors)
        if was_far and not far:
            _drop("far", obj)
            _post(App.ET_SENSORS_SHIP_FAR_PROXIMITY, obj, False, sensors)
        known = bool(sensors.IsObjectKnown(obj))
        if known:
            _continuity(player, sensors, obj, now_gt)
        else:
            _drop("concealed_since", obj)
            if (near and not is_pending(obj) and can_detect(player, obj)
                    and not _unknown_by_medium(obj)):
                _put("pending", obj, (now_gt + dwell, False))
        _sync_science_label(obj, now_gt)
    # The contact list's membership and verdicts follow the sweep (range and
    # cloak-bubble crossings, sensor damage and media have no event).
    contact_refresh.mark_dirty("sweep")


def _continuity(player, sensors, obj, now_gt) -> None:
    """Run the continuity clock for one KNOWN contact (see module doc)."""
    if not is_concealed(player, obj):
        _drop("concealed_since", obj)
        return
    since = _get("concealed_since", obj)
    if since is None:
        _put("concealed_since", obj, now_gt)
        since = now_gt
    if now_gt - since >= sensor_dials.get("continuity_window_s"):
        _lose_track(player, sensors, obj)


def tick(player, now_gt: float) -> None:
    from engine.appc import sensor_occlusion
    sensor_occlusion.begin_tick(now_gt)
    _sync_player(player)
    sensors = _sensors_of(player)
    if sensors is None:
        # No sweep without sensors, so nothing else would re-derive the
        # contact list's range crossings: every tick, as before the sweep
        # cadence (engine.appc.contact_refresh).
        contact_refresh.mark_dirty("no_sensors")
        return
    _commit_due(player, sensors, now_gt)
    next_sweep_gt = _h.sensor_contacts_sweep_due()
    if next_sweep_gt is None or now_gt >= next_sweep_gt:
        _h.sensor_contacts_sweep_due_put(now_gt + sensor_dials.get("sweep_period_s"))
        _sweep(player, sensors, now_gt)
