"""The collision walk's C damage entry, pinned by its OUTCOMES (native App
layer Stage 11+12, Track C fix round 1, finding C-I1 / ruling C-1, and
C-m3).

native/src/host/collision_stops.cc builds each collision hit's input itself
(collision_stops.h THE DAMAGE ENTRY): the player (the current game's
``_player`` field), the cheat flags AND-ed with developer mode, r_hit
(``combat.PHASER_DEFAULT_DAMAGE_RADIUS``), the weapon codes,
``shield_point is hit_point``, ``has_instances``, the applier context. R2
(tests/unit/test_collision_vectors.py) records the entry's ARGUMENTS
before it runs, not what it did; these tests pin what it did:

* outcomes of one collision -- God Mode spares the player's hull, 2x
  player weapons doubles what the player's collision deals, NPC shields
  off takes the NPC's shield layer out -- each with developer mode off
  too (the cheat then ignored);
* THE DIFFERENTIAL: the entries a collision made through the C entry
  (their arguments recorded by ``native_collisions._damage_observer``, with
  every body's position at that moment) replayed on a fresh, identical
  world through ``native_combat.apply_hit(*args, **kw)`` -- the weapon
  path's builder of the same hit input -- and the two compared exactly:
  every hull, shield face and shield generator condition, and every
  combat effect entry the hits queued (HIT_PRESENT, WEAPON_HIT: r_hit, the
  weapon codes, has_instances, the points);
* C-m3: the argument build's ``except (TypeError, ValueError,
  AttributeError, OverflowError)`` is a refusal (counted, the Python body
  runs) as in ``native_combat.apply_hit``; a missing ``_dmg_counts`` and a
  step-memo table list that is not a list behave as the Python does.

Nothing here boots a mission.
"""
from __future__ import annotations

from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import _dauntless_host as _h
import pytest

import App

import engine.dev_combat_cheats as cheats
from engine.appc import collisions, debris_chunk, effect_queue
from engine.appc import native_collisions
from engine.appc import native_combat as nc
from engine.core import game as game_mod
from engine.core import step_memo
from tests.helpers import collision_diff as cd
from tests.helpers import fake_instances

DT = 1.0 / 60.0
HULL = 1.0e6
_KEEP = []


def _wipe():
    game_mod._set_current_game(None)
    App.g_kSetManager._sets.clear()
    debris_chunk.clear(False)
    nc.reset()
    native_collisions.reset_counts()
    cheats.reset()
    del _KEEP[:]


@pytest.fixture(autouse=True)
def _clean():
    _wipe()
    yield
    _h.combat_coll_end()
    _wipe()


# ── the scenes ─────────────────────────────────────────────────────────────

def _ram():
    """Two ships head on (shields down): an impact on the first frame."""
    s = cd._v_set("Entry")
    a = cd._v_ship(s, "A", (0.0, 0.0, 0.0), (3.0, 0.0, 0.0), hull=HULL)
    b = cd._v_ship(s, "B", (3.0, 0.0, 0.0), (-3.0, 0.0, 0.0), hull=HULL)
    return s, [a, b]


def _rock():
    """A rock into a shielded ship's bubble: a shielded impact on the first
    frame (the shield takes it)."""
    s = cd._v_set("Entry")
    ship = cd._v_ship(s, "Shielded", (0.0, 0.0, 0.0), shields_up=True,
                      half=(1.0, 3.0, 0.5), radius=2.0, hull=HULL)
    rock = cd._v_rock(s, "Rock", (0.0, 2.2, 0.0), (0.0, -4.0, 0.0),
                      hull=HULL)
    return s, [ship, rock]


SCENES = {"ram": _ram, "rock": _rock}


def _world(mp, scene, player, cheat, dev):
    _wipe()
    mp.setattr(_h, "developer_mode", dev, raising=False)
    if cheat is not None:
        getattr(cheats, "set_" + cheat)(True)
    s, objs = SCENES[scene]()
    _KEEP.extend([s] + objs)
    g = game_mod.Game()
    game_mod._set_current_game(g)
    by_name = {o.GetName(): o for o in objs}
    g.SetPlayer(by_name.get(player))
    _h.combat_effect_take()             # the queue starts empty
    return objs, by_name


def _state(objs):
    """Every body's conditions, by name: hull, shield faces, generator."""
    out = {}
    for o in objs:
        row = [o.GetHull().GetCondition()]
        ss = o.GetShields() if hasattr(type(o), "GetShields") else None
        if ss is not None:
            row.append(ss.GetCondition())
            row.extend(ss.GetCurShields(f) for f in range(ss.NUM_SHIELDS))
        out[o.GetName()] = [float(v).hex() for v in row]
    return out


def _effects(objs):
    """The combat effect entries queued since the last take: each operand
    by its kind's layout (combat_effect_operands: R a row handle, by the
    name of the body or subsystem it names; H an object, by name; D a
    float, by hex; I / B as they are)."""
    names = {}
    for o in objs:
        for label, x in ((o.GetName(), o),
                         (o.GetName() + ".hull", o.GetHull()),
                         (o.GetName() + ".shields",
                          o.GetShields() if hasattr(type(o), "GetShields")
                          else None)):
            h = None if x is None else handle_of(x)
            if h is not None:
                names[h] = label
    layouts = _h.combat_effect_operands()
    kinds = {v: k for k, v in _h.combat_effect_kinds().items()}

    def enc(letter, v):
        if letter == "R" and isinstance(v, int) and not isinstance(v, bool):
            return None if v == -1 else ("row", names.get(v, "unnamed"))
        if letter == "R" and v is not None:     # resolved to its object
            owner = getattr(v, "GetParentShip", None)
            ship = owner() if owner is not None else None
            return ("obj", (ship.GetName() + "." if ship is not None else "")
                    + v.GetName())
        if letter == "D" or isinstance(v, float):
            return float(v).hex()
        if letter == "H" or not isinstance(v, (bool, int, type(None))):
            get = getattr(v, "GetName", None)
            return ("obj", get() if get is not None else type(v).__name__)
        return v

    out = []
    for kind, native, ops in _h.combat_effect_take():
        layout = layouts.get(kinds[kind], "?" * len(ops))
        out.append((kinds[kind], native,
                    [enc(c, v) for c, v in zip(layout, ops)]))
    return out


def _collide(mp, scene, player=None, cheat=None, dev=True):
    """The first frame with damage, through the collision stage (the C
    entry): (entries, effects, state). Each entry is (args, kwargs, every
    body's position at the entry)."""
    objs, _by = _world(mp, scene, player, cheat, dev)
    entries = []

    def observe(args, kw):
        pos = {}
        for o in objs:
            p = o.GetTranslate()
            pos[o.GetName()] = (p.x, p.y, p.z)
        entries.append((args, dict(kw), pos))
    mp.setattr(native_collisions, "_damage_observer", observe)
    si = fake_instances.make()
    drive = cd._v_drive(objs)
    hits0 = nc.damage_counts()["hits"]
    for f in range(10):
        drive(f)
        collisions.tick_collisions(DT, ship_instances=si)
        if entries:
            break
    mp.setattr(native_collisions, "_damage_observer", None)
    assert entries, "no collision damage in %s" % scene
    assert nc.damage_counts()["hits"] - hits0 == len(entries)
    assert nc.damage_counts()["fallbacks"] == 0
    return entries, _effects(objs), _state(objs)


def _replay(mp, scene, entries, player=None, cheat=None, dev=True):
    """The same entries on a fresh identical world through the weapon
    path's builder, native_combat.apply_hit: (effects, state)."""
    objs, by_name = _world(mp, scene, player, cheat, dev)
    si = fake_instances.make()
    for args, kw, pos in entries:
        for name, xyz in pos.items():
            by_name[name].SetTranslateXYZ(*xyz)
        ship = by_name[args[0].GetName()]
        kw2 = dict(kw, source=by_name[kw["source"].GetName()],
                   ship_instances=si)
        assert nc.apply_hit(ship, args[1], args[2], **kw2) is True
    return _effects(objs), _state(objs)


CASES = [
    ("ram", None, None, True),
    ("ram", "A", "god_mode", True),
    ("ram", "A", "god_mode", False),
    ("ram", "A", "double_player_weapons", True),
    ("ram", "A", "double_player_weapons", False),
    ("ram", "B", "disable_npc_shields", True),
    ("rock", None, None, True),
    ("rock", "Shielded", None, True),
    ("rock", "Shielded", "god_mode", True),
    ("rock", "Shielded", "disable_npc_shields", True),
    ("rock", None, "disable_npc_shields", True),
    ("rock", None, "disable_npc_shields", False),
]


@pytest.mark.parametrize("scene,player,cheat,dev", CASES)
def test_the_c_entry_matches_the_weapon_paths_builder(monkeypatch, scene,
                                                      player, cheat, dev):
    entries, effects, state = _collide(monkeypatch, scene, player, cheat,
                                       dev)
    assert {"HIT_PRESENT", "WEAPON_HIT"} <= {e[0] for e in effects}, effects
    assert ("row", "unnamed") not in [x for e in effects for x in e[2]]
    effects2, state2 = _replay(monkeypatch, scene, entries, player, cheat,
                               dev)
    assert state == state2
    assert _first_difference(effects, effects2) is None


def _first_difference(a, b):
    """None, or (entry, operand, C entry's, weapon path's) where the two
    effect streams first differ."""
    if len(a) != len(b):
        return ("count", len(a), len(b))
    for i, (x, y) in enumerate(zip(a, b)):
        if x[:2] != y[:2] or len(x[2]) != len(y[2]):
            return (i, "kind", x[:2], y[:2])
        for j, (u, v) in enumerate(zip(x[2], y[2])):
            if u != v:
                return (i, j, x[0], u, v)
    return None


def _hull(state, name):
    return float.fromhex(state[name][0])


def _shields(state, name):
    return [float.fromhex(x) for x in state[name][2:]]


def test_god_mode_spares_the_players_hull(monkeypatch):
    _e, _f, on = _collide(monkeypatch, "ram", "A", "god_mode", True)
    assert _hull(on, "A") == HULL
    assert _hull(on, "B") < HULL
    _e, _f, off = _collide(monkeypatch, "ram", "A", "god_mode", False)
    assert _hull(off, "A") < HULL               # developer mode off: ignored


def _damage_on(entries, name):
    return [args[1] for args, _kw, _p in entries
            if args[0].GetName() == name][0]


def test_double_player_weapons_doubles_the_players_collision_damage(
        monkeypatch):
    """The player (A) is the SOURCE of B's hit: B takes twice the damage;
    A's hit (source B) is unchanged. combat.apply_hit doubled a player-
    sourced collision before C4 too (its double_damage rule has no weapon
    test)."""
    entries, _f, on = _collide(monkeypatch, "ram", "A",
                               "double_player_weapons", True)
    d = _damage_on(entries, "B")
    assert _hull(on, "B") == HULL - d * 2.0
    assert _hull(on, "A") == HULL - _damage_on(entries, "A")
    entries, _f, off = _collide(monkeypatch, "ram", "A",
                                "double_player_weapons", False)
    assert _hull(off, "B") == HULL - _damage_on(entries, "B")


def test_npc_shields_off_skips_the_npc_shield_layer(monkeypatch):
    """No player: the shielded ship is an NPC. NPC shields off: its faces
    are untouched and the hull takes the hit; developer mode off: the
    shield takes it."""
    _e, _f, on = _collide(monkeypatch, "rock", None, "disable_npc_shields",
                          True)
    full = _shields(on, "Shielded")
    assert full and all(f == full[0] for f in full)
    assert _hull(on, "Shielded") < HULL
    _e, _f, off = _collide(monkeypatch, "rock", None, "disable_npc_shields",
                           False)
    faces = _shields(off, "Shielded")
    assert min(faces) < max(faces)              # a face absorbed the hit
    assert _hull(off, "Shielded") == HULL


# ── the argument build's refusals and C-API edges (C-m3) ──────────────────

def _body_calls(monkeypatch):
    """combat._apply_hit (the Python body a refusal runs, looked up by name)
    recorded, not run."""
    from engine.appc import combat
    calls = []
    monkeypatch.setattr(combat, "_apply_hit",
                        lambda *a, **k: calls.append(a[0]))
    return calls


def test_an_int_failing_weapon_code_is_a_counted_refusal(monkeypatch):
    """int(combat._WEAPON_TYPE_IDS.get("collision", ...)) raising
    ValueError: refused "unrepresentable" and the Python body run, as
    native_combat.apply_hit does -- never a raise out of the stage."""
    from engine.appc import combat
    objs, _by = _world(monkeypatch, "ram", None, None, True)
    calls = _body_calls(monkeypatch)
    monkeypatch.setitem(combat._WEAPON_TYPE_IDS, "collision", "not an int")
    before = nc.damage_python_calls()["unrepresentable"]
    cd._v_drive(objs)(0)
    collisions.tick_collisions(DT)
    assert calls == objs
    assert nc.damage_python_calls()["unrepresentable"] - before == 2


def test_a_weapon_code_table_without_get_is_a_counted_refusal(monkeypatch):
    """effect_queue._HIT_WEAPON_CODES with no .get: AttributeError, refused
    as the reference refuses it."""
    objs, _by = _world(monkeypatch, "ram", None, None, True)
    calls = _body_calls(monkeypatch)
    monkeypatch.setattr(effect_queue, "_HIT_WEAPON_CODES", None)
    before = nc.damage_python_calls()["unrepresentable"]
    cd._v_drive(objs)(0)
    collisions.tick_collisions(DT)
    assert calls == objs
    assert nc.damage_python_calls()["unrepresentable"] - before == 2


def test_a_missing_dmg_counts_raises_name_error(monkeypatch):
    """native_combat._dmg_counts gone: the counting raises NameError, as
    `_dmg_counts["hits"] += 1` does in the Python (never a null read)."""
    objs, _by = _world(monkeypatch, "ram", None, None, True)
    monkeypatch.delattr(nc, "_dmg_counts")
    cd._v_drive(objs)(0)
    with pytest.raises(NameError, match="_dmg_counts"):
        collisions.tick_collisions(DT)


def test_step_memo_tables_and_hooks_need_not_be_lists(monkeypatch):
    """step_memo.forget() iterates whatever its `_tables` / `_forget_hooks`
    hold (`for t in _tables`): tuples work, every table is cleared and
    every hook called, around each entry."""
    objs, _by = _world(monkeypatch, "ram", None, None, True)
    t = {"stale": 1}
    hooks = []
    monkeypatch.setattr(step_memo, "_tables", (t,))
    monkeypatch.setattr(step_memo, "_forget_hooks",
                        (lambda: hooks.append(1),))
    cd._v_drive(objs)(0)
    collisions.tick_collisions(DT)
    assert t == {}
    assert len(hooks) == 4                      # in and out, both entries
