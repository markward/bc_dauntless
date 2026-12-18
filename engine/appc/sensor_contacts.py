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

# THE MANAGER IS C (C runtime phase 2 T19b part B slices S3 and S4;
# native/src/host/sensor_contacts_native.h). Its tables (near, far, pending,
# concealed_since, scanned_at, shown_real), its next sweep time and its
# player record live there, weak by OBJECT as this module's WeakSets and
# WeakKeyDictionaries were; so do tick, the due commits, the sweep, the
# continuity clock, the lost track and the Science label sync. There is no
# Python copy (the deleted one's traces are recorded test vectors,
# tests/fixtures/sensor_vectors.json.gz) and no Python door into the
# state. The names below are bound to the C functions: native code calls
# those functions, never these names, so a patch of one is seen by Python
# callers only. The pending check and the player sync have no Python name
# (sensor_contacts_is_pending / sensor_contacts_sync_player). The clock is
# the sensor queries' (float(App.g_kUtopiaModule.GetGameTime()), 0.0 on any
# Exception).
#
# `_helm_exited_set` and `_scan_menu` stay Python: they are the SDK
# callouts, which the C calls BY NAME at each call (a test's patch of one
# is seen).
reset = _h.sensor_contacts_reset
current_player = _h.sensor_contacts_current_player
_sensors_of = _h.sensor_contacts_sensors_of
player_knows = _h.sensor_contacts_player_knows
shows_identity = _h.sensor_contacts_shows_identity
is_concealed = _h.sensor_contacts_is_concealed
concealed_since = _h.sensor_contacts_concealed_since
schedule_scan = _h.sensor_contacts_schedule_scan
on_exited_set = _h.sensor_contacts_on_exited_set
_lose_track = _h.sensor_contacts_lose_track
_scan_blocked = _h.sensor_contacts_scan_blocked
_sweep = _h.sensor_contacts_sweep
tick = _h.sensor_contacts_tick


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


def _scan_menu():
    try:
        import MissionLib
        return MissionLib.GetCharacterSubmenu("Science", "Scan Object")
    except Exception:
        return None
