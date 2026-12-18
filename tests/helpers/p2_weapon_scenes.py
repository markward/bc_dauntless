"""The C runtime phase 2 weapon contracts' recorder (phase 2, Task 2: r2
§6 "A", "D" and "E"; plan docs/superpowers/plans/2026-11-21-c-runtime-
phase2-native-objects.md). Three fixtures, recorded by
``python -m tests.helpers.p2_weapon_scenes --record``:

* ``p2_weapon_surface_vectors.json.gz`` (D, :data:`SURFACE_CASES`): the
  weapon App surface as scripted SDK calls on stock ships (the
  p2_subsystem_scenes world and call log): TorpedoSystem ammo calls
  (LoadAmmoType / SetAmmoType / RemoveAmmoType / CycleAmmoType /
  SetCurrentAmmoSlot / FillAmmoType / IsAmmoTypeSelectable / GetNumReady /
  SetFiringChainMode / SetSkewFire), TorpedoTube ReloadTorpedo /
  UnloadTorpedo / Set / Inc / DecNumReady and their broadcasts,
  PhaserSystem SetPowerLevel, PhaserBank CanHit / SetChargeLevel, the
  tractor's SetMode / IsEngaged / IsTryingToFire, a weapon system's target
  list (StartFiring / IsInTargetList / StopFiringAtTarget / StopFiring)
  and its IsDamaged / IsDisabled / IsDestroyed aggregates.
* ``p2_k0_per_weapon_vectors.json.gz`` (A, :data:`K0_CASES`): the
  charging and reloading kernel K0 per weapon per tick, on the K0 fight
  world (tests/helpers/k0_fight.World: real ships, the host's weapon order,
  the native arm): per tick, each weapon whose state moved, by label --
  ``GetChargeLevel``, ``IsFiring``, ``GetNumReady``, the charge watcher's
  value and, through state_probe (no App getter), the depleted latch, the
  beam-on countdown, the cooldown and the tube's reload slots and their
  advance clocks -- and the tick's events (ET_TORPEDO_RELOAD,
  ET_CHARGE_TOGGLE, ET_WEAPON_FIRED, ET_TORPEDO_FIRED). Scenarios:
  powered, starved, damaged, held, depleted, cloaked, tractors.
* ``p2_launch_trace_vectors.json.gz`` (E, :data:`LAUNCH_CASES`): a
  launch's order, per stock projectile kind (a tube, a pulse cannon, a dumb
  fire): the projectile module's ``Create`` callout (with whether the
  torpedo is in a set yet), the ``ET_TORPEDO_ENTERED_SET`` post and an SDK
  handler of it (the torpedo's App answers there), the launch sound's
  ``Play``, ``ET_TORPEDO_FIRED`` / ``ET_WEAPON_FIRED``; the torpedo's App
  answers after the launch (DRF override, velocity, target offset, pulse
  damage scale) and, through state_probe, its source and target ships.

SEAMS -- a BINDING constraint on Task 11 (weapons and torpedoes): the
launch trace patches and observes, and the native launch must keep calling
through each, as an attribute LOOKED UP AT CALL TIME (never a callable
captured at import, configure or fire time):

* the projectile module's ``Create`` (``mod.Create(torp)``, looked up on
  the module object at the spawn: the trace patches it);
* ``engine.audio.tg_sound.TGSound.Play``, called through the class (an
  instance method lookup: the trace patches the class attribute), after
  ``TGSoundManager.instance().GetSound(name)``;
* ``App.g_kEventManager.AddEvent`` for ET_TORPEDO_ENTERED_SET,
  ET_TORPEDO_FIRED and ET_WEAPON_FIRED (looked up on the manager at each
  post), and the SDK broadcast-handler dispatch by module-function name
  (the ENTERED_SET handler runs mid-launch and reads the torpedo's App
  answers there).

K0 (``p2_k0_per_weapon``) observes through k0_fight.World's AddEvent spy
and reads the depleted latch, countdowns and reload slots through
tests/helpers/state_probe (Task 11 repoints those entries).

RNG: K0 draws nothing; a launch's fire-time values do not draw on the
gameplay RNG in these scenes (no AI, no random target offset); each case
is seeded (p2_surface.seed), and all three are measured seed-independent
(the replay is identical seeded 7 instead of SEED). A moved vector is BLOCKED (spec §10):
diagnose, then Mark rules; never re-record it.
"""
from __future__ import annotations

import math
import sys

import App

from tests.helpers import contract_vectors as cv
from tests.helpers import event_posts
from tests.helpers import p2_surface as ps
from tests.helpers import state_probe
from tests.helpers.p2_subsystem_scenes import Script, World

FORMAT = 1
SEED = 20261121


# ── D: the weapon App surface ───────────────────────────────────────────────

def _torpedoes(s, w):
    g = w.ships["Galaxy"]
    t = g.GetTorpedoSystem()
    tube = t.GetChildSubsystem(0)
    for slot in range(3):
        s.do(t, "IsAmmoTypeSelectable", slot, snap=False)
        s.do(t, "GetNumAvailableTorpsToType", slot, snap=False)
    s.do(t, "SetAmmoType", 1)
    s.do(t, "SetAmmoType", 0, 0)
    s.do(t, "CycleAmmoType")
    s.do(t, "SetCurrentAmmoSlot", 0)
    s.do(t, "LoadAmmoType", 0, 5)
    s.do(t, "LoadAmmoType", 1, -3)
    s.do(t, "RemoveAmmoType", 1)
    # An emptied magazine: not selectable, then filled again.
    s.do(t, "LoadAmmoType", 0, -1000)
    s.do(t, "IsAmmoTypeSelectable", 0)
    s.do(t, "GetNumAvailableTorpsToType", 0)
    s.do(t, "CycleAmmoType")
    s.do(t, "FillAmmoType", 0)
    s.do(t, "IsAmmoTypeSelectable", 0)
    s.do(t, "SetFiringChainMode", 1)
    s.do(t, "SetFiringChainMode", 99)
    s.do(t, "SetSkewFire", 1)
    s.do(tube, "IsSkewFire")
    s.do(t, "SetSkewFire", 0)
    s.do(tube, "UnloadTorpedo")
    s.do(tube, "UnloadTorpedo")
    s.do(tube, "ReloadTorpedo")
    s.do(tube, "SetNumReady", 0)
    s.do(tube, "IncNumReady")
    s.do(tube, "IncNumReady")
    s.do(tube, "DecNumReady")
    s.do(tube, "DecNumReady")
    s.do(tube, "DecNumReady")
    s.do(tube, "SetLastFireTime", 3.5)
    s.do(t, "GetNumReady")
    s.do(tube, "SetConditionPercentage", 0.0)
    s.do(t, "IsDamaged")
    s.do(t, "IsDisabled")
    s.do(t, "IsDestroyed")


def _phasers(s, w):
    g = w.ships["Galaxy"]
    tgt = w.ships["Target"]
    p = g.GetPhaserSystem()
    for lv in (0, 1, 2, 7):
        s.do(p, "SetPowerLevel", lv)
    bank = p.GetChildSubsystem(0)
    ahead = tgt.GetWorldLocation()
    behind = App.TGPoint3()
    behind.SetXYZ(0.0, -60.0, 0.0)
    above = App.TGPoint3()
    above.SetXYZ(0.0, 0.0, 60.0)
    for pt in (ahead, behind, above):
        for i in range(p.GetNumChildSubsystems()):
            s.do(p.GetChildSubsystem(i), "CanHit", pt, snap=False)
    s.do(bank, "SetChargeLevel", 0.5)
    s.do(bank, "SetChargeLevel", -1.0)
    s.do(bank, "SetChargeLevel", 1.0e6)
    s.do(bank, "CanFire")
    s.do(p, "StartFiring", tgt)
    s.do(p, "IsInTargetList", tgt)
    s.do(p, "IsInTargetList", w.ships["Bop"])
    s.do(p, "StartFiring", w.ships["Bop"])
    s.do(p, "StopFiringAtTarget", tgt)
    s.do(p, "IsInTargetList", tgt)
    s.do(p, "StopFiring")
    for i in range(p.GetNumChildSubsystems()):
        s.do(p.GetChildSubsystem(i), "SetConditionPercentage",
             0.5 if i % 2 else 0.0, snap=False)
    s.do(p, "IsDamaged")
    s.do(p, "IsDisabled")
    s.do(p, "IsDestroyed")


def _tractors(s, w):
    g = w.ships["Galaxy"]
    tr = g.GetTractorBeamSystem()
    tgt = w.ships["Bop"]
    for mode in (App.TractorBeamSystem.TBS_TOW, App.TractorBeamSystem.TBS_PUSH,
                 App.TractorBeamSystem.TBS_HOLD):
        s.do(tr, "SetMode", mode)
    s.do(tr, "IsTryingToFire")
    s.do(tr, "IsEngaged")
    s.do(tr, "StartFiring", tgt)
    s.do(tr, "IsTryingToFire")
    s.do(tr, "IsEngaged")
    s.do(tr, "StopFiring")
    s.do(tr, "IsTryingToFire")


def _pulse(s, w):
    b = w.ships["Bop"]
    pw = b.GetPulseWeaponSystem()
    cannon = pw.GetChildSubsystem(0)
    s.do(cannon, "CanFire")
    s.do(cannon, "SetChargeLevel", 0.0)
    s.do(cannon, "CanFire")
    s.do(cannon, "GetDamageScale")
    s.do(pw, "StartFiring", w.ships["Galaxy"])
    s.do(pw, "IsFiring")
    s.do(pw, "StopFiring")
    s.do(pw, "SetPowerPercentageWanted", 0.25)
    s.do(cannon, "GetDamageScale")


SURFACE_CASES = {"torpedoes": (_torpedoes, None), "phasers": (_phasers, None),
                 "tractors": (_tractors, None), "pulse": (_pulse, None)}


def _run_surface(mp, fn):
    w = World(mp)
    s = Script(w)
    fn(s, w)
    return s.rows


# ── A: K0 per weapon ─────────────────────────────────────────────────────────

#: The K0 world's ships: (name, hardpoint, position, yaw).
DUEL = (("Galaxy", "galaxy", (0.0, 0.0, 0.0), 0.0),
        ("Vorcha", "vorcha", (10.0, 240.0, 5.0), math.pi))
CLOSE = (("Galaxy", "galaxy", (0.0, 0.0, 0.0), 0.0),
         ("Bop", "birdofprey", (0.0, 60.0, 0.0), math.pi))


def _leaves(w):
    out = []
    for ship in w.order:
        for getter in ("GetPhaserSystem", "GetPulseWeaponSystem",
                       "GetTractorBeamSystem", "GetTorpedoSystem"):
            g = ps.public(ship, getter)()
            if g is None:
                continue
            for i in range(g.GetNumWeapons()):
                out.append(g.GetWeapon(i))
    return out


def _hx(v):
    return ps.enc(v)


def _probe(obj, name):
    v = state_probe.read(obj, name, None)
    return _hx(tuple(v) if isinstance(v, list) else v)


def k0_state(weapon) -> list:
    """One weapon's charging and reload state (module doc)."""
    if type(weapon).__name__ == "TorpedoTube":
        return [_hx(weapon.GetNumReady()), _probe(weapon, "_reload_timers"),
                _probe(weapon, "_reload_advanced_at")]
    watcher = weapon.GetChargeWatcher() if type(weapon).__name__ in (
        "PulseWeapon",) else None
    return [_hx(weapon.GetChargeLevel()), _hx(weapon.IsFiring()),
            _probe(weapon, "_depleted"), _probe(weapon, "_beam_on_countdown"),
            _probe(weapon, "_cooldown_remaining"),
            None if watcher is None else _probe(watcher, "_value")]


def _loader(delay):
    """k0_fight's hardpoint load, with every TorpedoTubeProperty's reload
    delay set to `delay` s on the template (``SetReloadDelay``) before
    ``SetupProperties`` copies it: stock tubes reload in 20-40 s."""
    import importlib

    def load(ship, name):
        mod_name = "ships.Hardpoints." + name
        App.g_kModelPropertyManager.ClearLocalTemplates()
        if mod_name in sys.modules:
            importlib.reload(sys.modules[mod_name])
        else:
            importlib.import_module(mod_name)
        sys.modules[mod_name].LoadPropertySet(ship.GetPropertySet())
        if delay is not None:
            # By class name: GetPropertiesByType(CT_TORPEDO_TUBE_PROPERTY)
            # raises today (the tag resolves to no class).
            for prop in ship.GetPropertySet().GetPropertyList():
                if type(prop).__name__ == "TorpedoTubeProperty":
                    prop.SetReloadDelay(delay)
        ship.SetupProperties()
    return load


def _fire_all(w, at_ship, target):
    s = w.ships[at_ship]
    for getter in ("GetPhaserSystem", "GetPulseWeaponSystem",
                   "GetTorpedoSystem"):
        g = ps.public(s, getter)()
        if g is not None:
            g.StartFiring(w.ships[target])


def _watch(cannon, fraction=0.6):
    """ConditionPulseReady's range check on a cannon's charge watcher (the
    SDK's App calls): ET_CHARGE_TOGGLE at `fraction`, both directions."""
    from tests.helpers import k0_fight
    evt = App.TGFloatEvent_Create()
    evt.SetEventType(k0_fight.charge_toggle_type())
    evt.SetDestination(cannon)
    cannon.GetChargeWatcher().AddRangeCheck(
        fraction, App.FloatRangeWatcher.FRW_BOTH, evt)


def _k0_powered(w, t):
    if t == 0:
        _watch(w.ships["Vorcha"].GetPulseWeaponSystem().GetWeapon(0))
        _fire_all(w, "Galaxy", "Vorcha")
        _fire_all(w, "Vorcha", "Galaxy")
    elif t == 200:
        pw = w.ships["Vorcha"].GetPulseWeaponSystem()
        for i in range(pw.GetNumWeapons()):
            pw.GetWeapon(i).SetChargeLevel(0.0)


def _k0_starved(w, t):
    g = w.ships["Galaxy"]
    if t == 0:
        _fire_all(w, "Galaxy", "Vorcha")
    elif t == 30:
        g.GetPhaserSystem().SetPowerPercentageWanted(0.0)
    elif t == 90:
        g.GetPhaserSystem().SetPowerPercentageWanted(1.0)
        plant = g.GetPowerSubsystem()
        plant.SetMainBatteryPower(0.0)
        plant.SetBackupBatteryPower(0.0)
        plant.SetAvailablePower(0.0)
    elif t == 150:
        g.GetPowerSubsystem().SetMainBatteryPower(1.0e5)
    elif t == 200:
        g.GetTorpedoSystem().SetPowerPercentageWanted(0.0)


def _k0_damaged(w, t):
    g = w.ships["Galaxy"]
    if t == 0:
        _fire_all(w, "Galaxy", "Vorcha")
    elif t == 40:
        p = g.GetPhaserSystem()
        for i in range(p.GetNumWeapons()):
            p.GetWeapon(i).SetConditionPercentage((0.0, 0.3, 0.9)[i % 3])
    elif t == 80:
        tubes = g.GetTorpedoSystem()
        tubes.GetWeapon(0).SetConditionPercentage(0.0)
        tubes.GetWeapon(1).SetConditionPercentage(0.4)
    elif t == 160:
        g.GetPhaserSystem().SetConditionPercentage(0.0)


def _k0_held(w, t):
    g = w.ships["Galaxy"]
    if t == 0:
        _fire_all(w, "Galaxy", "Vorcha")
    elif t == 60:
        g.GetPhaserSystem().StopFiring()
        g.GetTorpedoSystem().StopFiring()
    elif t == 120:
        g.GetPhaserSystem().StartFiring(w.ships["Vorcha"])
    elif t == 180:
        g.GetPhaserSystem().StopFiringAtTarget(w.ships["Vorcha"])


def _k0_depleted(w, t):
    g = w.ships["Galaxy"]
    p = g.GetPhaserSystem()
    if t == 0:
        _fire_all(w, "Galaxy", "Vorcha")
        _fire_all(w, "Vorcha", "Galaxy")
    elif t in (20, 140):
        for ship in ("Galaxy", "Vorcha"):
            ph = w.ships[ship].GetPhaserSystem()
            for i in range(ph.GetNumWeapons()):
                bank = ph.GetWeapon(i)
                if bank.IsFiring():
                    bank.SetChargeLevel(0.2)
    elif t == 60:
        p.SetPowerLevel(0)
    elif t == 100:
        p.SetPowerLevel(2)
    elif t == 120:
        pw = w.ships["Vorcha"].GetPulseWeaponSystem()
        for i in range(pw.GetNumWeapons()):
            pw.GetWeapon(i).SetChargeLevel(0.0)


def _k0_cloaked(w, t):
    b = w.ships["Bop"]
    if t == 0:
        _fire_all(w, "Bop", "Galaxy")
        _fire_all(w, "Galaxy", "Bop")
    elif t == 30:
        b.GetCloakingSubsystem().InstantCloak()
    elif t == 90:
        b.GetCloakingSubsystem().InstantDecloak()
    elif t == 120:
        b.GetCloakingSubsystem().StartCloaking()
    elif t == 200:
        b.GetCloakingSubsystem().StopCloaking()


def _k0_tractors(w, t):
    g = w.ships["Galaxy"]
    tr = g.GetTractorBeamSystem()
    if t == 0:
        w.ships["Bop"].SetAlertLevel(App.ShipClass.GREEN_ALERT)
        tr.TurnOn()
        tr.StartFiring(w.ships["Bop"])
    elif t == 40:
        tr.TurnOff()
    elif t == 60:
        tr.TurnOn()
        tr.StartFiring(w.ships["Bop"])
    elif t == 90:
        tr.SetPowerPercentageWanted(0.0)
    elif t == 110:
        tr.SetPowerPercentageWanted(1.0)
    elif t == 140:
        tr.StopFiring()


#: name -> ((script(world, tick), ships, ticks, reload delay or None), None).
K0_CASES = {
    "powered": ((_k0_powered, DUEL, 420, 2.0), None),
    "starved": ((_k0_starved, DUEL, 300, 1.5), None),
    "damaged": ((_k0_damaged, DUEL, 240, 2.0), None),
    "held": ((_k0_held, DUEL, 240, None), None),
    "depleted": ((_k0_depleted, DUEL, 240, None), None),
    "cloaked": ((_k0_cloaked, CLOSE, 260, 3.0), None),
    "tractors": ((_k0_tractors, CLOSE, 160, None), None),
}


def _run_k0(mp, spec):
    from tests.helpers import k0_fight
    script, ships, ticks, delay = spec
    mp.setattr(k0_fight, "_load_hardpoint", _loader(delay))
    w = k0_fight.World(mp, True, "p2_k0", ships)
    try:
        labels = cv.Labels()
        leaves = _leaves(w)
        names = {}
        for wp in leaves:
            lab = labels.name(wp, "W")
            names[lab] = "%s/%s" % (
                wp.GetParentSubsystem().GetParentShip().GetName(),
                wp.GetName())
        last = {}
        rows = []
        seen_events = 0
        for t in range(ticks):
            w.tick(before=lambda w, t=t: script(w, t))
            moved = []
            for wp in leaves:
                st = k0_state(wp)
                lab = labels.get(wp)
                if last.get(lab) != st:
                    last[lab] = st
                    moved.append([lab, st])
            events = [list(e[:3]) for e in w.events[seen_events:]]
            seen_events = len(w.events)
            if moved or events:
                rows.append([t, moved, events])
        return {"names": names, "ticks": rows}
    finally:
        w.close()


# ── E: the launch trace ─────────────────────────────────────────────────────

_TRACE = []
_TRACE_LABELS = [None]
#: The launched torpedoes, in label order (held for the case).
_TRACE_TORPS = []


def _trace_torp(torp):
    labels = _TRACE_LABELS[0]
    if labels.get(torp, False) is False:
        labels.name(torp, "TORP")
        _TRACE_TORPS.append(torp)
    return labels.get(torp)


def on_torpedo_entered_set(_dest, evt):
    """An SDK-shaped ET_TORPEDO_ENTERED_SET broadcast handler: logs the
    torpedo's App answers at the moment the handlers run."""
    labels = _TRACE_LABELS[0]
    torp = evt.GetDestination() or evt.GetSource()
    _TRACE.append(["handler", "ET_TORPEDO_ENTERED_SET",
                   _trace_torp(torp) if torp is not None else None,
                   ps.enc(torp.GetContainingSet(), labels)
                   if torp is not None else None,
                   ps.answers(torp, labels) if torp is not None else None])


def _install_trace(mp, w, labels, module_names):
    from engine.audio import tg_sound
    _TRACE.clear()
    del _TRACE_TORPS[:]
    _TRACE_LABELS[0] = labels
    names = {App.ET_TORPEDO_ENTERED_SET: "ET_TORPEDO_ENTERED_SET",
             App.ET_TORPEDO_EXITED_SET: "ET_TORPEDO_EXITED_SET",
             App.ET_TORPEDO_FIRED: "ET_TORPEDO_FIRED",
             App.ET_WEAPON_FIRED: "ET_WEAPON_FIRED",
             App.ET_TORPEDO_RELOAD: "ET_TORPEDO_RELOAD"}
    orig_add = App.g_kEventManager.AddEvent

    def add_event(evt, _orig=orig_add):
        kind = names.get(evt.GetEventType())
        if kind is not None:
            src, dst = evt.GetSource(), evt.GetDestination()
            _TRACE.append(["post", kind, _lab(labels, src),
                           _lab(labels, dst)])
        return _orig(evt)
    event_posts.observe(mp, add_event)
    for name in module_names:
        mod = sys.modules.get(name) or __import__(name, fromlist=["x"])
        orig_create = mod.Create

        def create(torp, _o=orig_create, _n=name):
            lab = _trace_torp(torp)
            _TRACE.append(["create", _n, lab,
                           ps.enc(torp.GetContainingSet(), labels)])
            out = _o(torp)
            _TRACE.append(["created", _n, lab,
                           ps.answers(torp, labels)])
            return out
        mp.setattr(mod, "Create", create)
    orig_play = tg_sound.TGSound.Play

    def play(self, *a, **k):
        _TRACE.append(["sound", str(self.GetSoundName())])
        return orig_play(self, *a, **k)
    mp.setattr(tg_sound.TGSound, "Play", play)
    App.g_kEventManager.AddBroadcastPythonFuncHandler(
        App.ET_TORPEDO_ENTERED_SET, None,
        __name__ + ".on_torpedo_entered_set")


def _lab(labels, obj):
    if obj is None:
        return None
    if type(obj).__name__ == "Torpedo":
        return _trace_torp(obj)
    got = labels.get(obj, False)
    return got if got is not False else "?" + type(obj).__name__


def _module_of(system):
    """The projectile module names a weapon system launches (its ammo
    types' scripts, or a pulse cannon property's module)."""
    out = []
    if type(system).__name__ == "TorpedoSystem":
        for s in range(system.GetNumAmmoTypes()):
            a = system.GetAmmoType(s)
            if a is not None and a.GetTorpedoScript():
                out.append(str(a.GetTorpedoScript()))
    else:
        for i in range(system.GetNumWeapons()):
            m = system.GetWeapon(i).GetProperty().GetModuleName()
            if m:
                out.append(str(m))
    return sorted(set(out))


def _launch(mp, spec):
    from tests.helpers import k0_fight
    shooter, getter, target, ticks, how = spec
    w = k0_fight.World(mp, True, "p2_launch", DUEL if shooter != "Bop"
                       else CLOSE)
    try:
        labels = cv.Labels()
        for name, ship in w.ships.items():
            labels.name(ship, name)
            for sub in ps.tree(ship):
                labels.name(sub, "%s/%s" % (name, sub.GetName()))
        system = ps.public(w.ships[shooter], getter)()
        # The SDK's tactical sounds, as a mission's load does (the launch
        # sound is found only when it is loaded), on the null audio backend.
        import LoadTacticalSounds
        from engine.audio import tg_sound
        tg_sound.init_audio_for_tests()
        # LoadSounds loads through the current game's LoadSound
        # (engine.core.game.Game.LoadSound, which reads nothing of the game
        # itself): a stand-in game with that one method.
        import types
        from engine.core.game import Game
        game = types.SimpleNamespace(
            LoadSound=lambda p, n, f: Game.LoadSound(None, p, n, f))
        with mp.context() as m2:
            m2.setattr(App, "Game_GetCurrentGame", lambda: game)
            LoadTacticalSounds.LoadSounds()
        _install_trace(mp, w, labels, _module_of(system))
        rows = []
        for t in range(ticks):
            def before(w, t=t):
                if t == 0:
                    how(w, system, None if target is None
                        else w.ships[target])
            w.tick(before=before)
            if _TRACE:
                rows.append([t, list(_TRACE)])
                del _TRACE[:]
        after = []
        for torp in list(_TRACE_TORPS):
            after.append([labels.get(torp), ps.answers(torp, labels),
                          _lab(labels, state_probe.read(torp, "_source_ship",
                                                        None)),
                          _lab(labels, state_probe.read(torp, "_target_ship",
                                                        None))])
        return {"trace": rows, "after": after}
    finally:
        App.g_kEventManager.RemoveBroadcastHandler(
            App.ET_TORPEDO_ENTERED_SET, None,
            __name__ + ".on_torpedo_entered_set")
        w.close()
        from engine.audio import tg_sound
        tg_sound.shutdown_audio_for_tests()


def _how_start(w, system, target):
    system.StartFiring(target)


def _how_dumb(w, system, _target):
    system.GetWeapon(0).FireDumb()


LAUNCH_CASES = {
    "tube": (("Galaxy", "GetTorpedoSystem", "Vorcha", 30, _how_start), None),
    "pulse": (("Bop", "GetPulseWeaponSystem", "Galaxy", 40, _how_start),
              None),
    "dumb": (("Galaxy", "GetTorpedoSystem", None, 30, _how_dumb), None),
}


FIXTURES = {
    "p2_weapon_surface_vectors.json.gz": SURFACE_CASES,
    "p2_k0_per_weapon_vectors.json.gz": K0_CASES,
    "p2_launch_trace_vectors.json.gz": LAUNCH_CASES,
}


def run(mp, case):
    fn, arg = case
    ps.seed(SEED)
    try:
        if fn in (_torpedoes, _phasers, _tractors, _pulse):
            return _run_surface(mp, fn)
        if isinstance(fn, tuple) and len(fn) == 4:
            return _run_k0(mp, fn)
        return _launch(mp, fn)
    finally:
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()


# ── Completeness ────────────────────────────────────────────────────────────

def check_p2_weapon_surface(doc):
    cases = doc["cases"]
    assert sorted(cases) == sorted(SURFACE_CASES)
    reload_type = App.ET_TORPEDO_RELOAD
    assert any(e[0] == reload_type for r in cases["torpedoes"] for e in r[4])


def check_p2_k0_per_weapon(doc):
    cases = doc["cases"]
    assert sorted(cases) == sorted(K0_CASES)
    kinds = {e[0] for c in cases.values() for row in c["ticks"]
             for e in row[2]}
    assert {"reload", "fired", "torpedo_fired", "charge_toggle"} <= kinds, \
        kinds
    for name, c in cases.items():
        assert c["ticks"], name


def check_p2_launch_trace(doc):
    cases = doc["cases"]
    assert sorted(cases) == sorted(LAUNCH_CASES)
    for name, c in cases.items():
        steps = [s[0] for row in c["trace"] for s in row[1]]
        assert "create" in steps and "handler" in steps, (name, steps)
        assert "sound" in steps, (name, steps)
        assert c["after"], name


if __name__ == "__main__":
    sys.exit(cv.run_recorder("tests/unit/test_p2_contracts_a.py",
                             ",".join(FIXTURES), sys.argv[1:]))
