"""THE ROW-HANDLE-ORDER PIN (T20 slice 20-E, Ruling T20-2; our design).

Which handle an object gets, and where its row sits in THE ROW OBJECT TABLE,
is decided by the statement that registers it and by every row made and
freed before it. Three things are observable, and each is held here as a
LITERAL, written from a run of the tree before registration moved to C:

(a) the handle VALUES (per kind the mirror reuses the last freed index
    first and bumps its generation, so a value depends on every earlier
    alloc and every drain-time free);
(b) the row object table's ORDER (`native_combat.row_objects()`:
    registration order, what every row walk reads);
(c) the PENDING order (objects built before configure(): their rows are
    made by it in the order they were built).

The scene (tests/helpers/row_order_scene.py) runs in a fresh interpreter:
in this process the values would depend on every test that ran before. A
difference here is a moved handle order: it is not re-recorded to make the
test pass (spec §10: a moved order is a stop, Mark rules).

The literals were re-recorded ONCE, on 2026-12-01, by Mark's ruling, when
the scene began controlling the cyclic collector (``gc.collect();
gc.disable()`` before it builds anything). A freed ship is a reference
cycle, so the order its rows die in, and so the free lists' order, had
been decided by when the collector last ran: import allocation counts and
.pyc cache state moved it with no change to registration. The values that
re-record changed are the C ship's property templates, three of its
weapon systems, and the rows that carry them.
"""
import json
import os
import subprocess
import sys

import pytest

import App

EXPECTED = {
    'live': {
        "handles": [
            ('Set', 216172782113783809), ('A', 1), ('A/Sensors', 72057594037927940),
            ('A/Impulse', 72057594037927941), ('A/Shields', 72057594037927943),
            ('A/Power', 72057594037927944), ('A/Hull', 72057594037927946),
            ('A/prop:Mass', 144115188075855872), ('A/prop:Hull', 144115188075855873),
            ('A/prop:Shields', 144115188075855874), ('A/prop:Sensors', 144115188075855875),
            ('A/prop:Power', 144115188075855876), ('A/prop:Impulse', 144115188075855877),
            ('B', 2), ('B/Sensors', 72057594037927951), ('B/Impulse', 72057594037927952),
            ('B/Shields', 72057594037927954), ('B/Power', 72057594037927955),
            ('B/Hull', 72057594037927957), ('B/prop:Mass', 144115188075855878),
            ('B/prop:Hull', 144115188075855879), ('B/prop:Shields', 144115188075855880),
            ('B/prop:Sensors', 144115188075855881), ('B/prop:Power', 144115188075855882),
            ('B/prop:Impulse', 144115188075855883), ('Loose', 3), ('LooseSub', 72057594037927958),
            ('Ammo', 360287970189639680), ('LooseProp', 144115188075855884),
            ('AI', 432345564227567616), ('Cond', 504403158265495552),
        ],
        "rows": [
            ('~_NullMenuClass', 0), ('~_NullSet', 216172782113783808),
            ('Set', 216172782113783809), ('A', 1), ('~TorpedoSystem', 72057594037927936),
            ('~PhaserSystem', 72057594037927937), ('~PulseWeaponSystem', 72057594037927938),
            ('~TractorBeamSystem', 72057594037927939), ('A/Sensors', 72057594037927940),
            ('A/Impulse', 72057594037927941), ('~WarpEngineSubsystem', 72057594037927942),
            ('A/Shields', 72057594037927943), ('A/Power', 72057594037927944),
            ('~RepairSubsystem', 72057594037927945), ('A/prop:Mass', 144115188075855872),
            ('A/prop:Hull', 144115188075855873), ('A/prop:Shields', 144115188075855874),
            ('A/prop:Sensors', 144115188075855875), ('A/prop:Power', 144115188075855876),
            ('A/prop:Impulse', 144115188075855877), ('A/Hull', 72057594037927946), ('B', 2),
            ('~TorpedoSystem', 72057594037927947), ('~PhaserSystem', 72057594037927948),
            ('~PulseWeaponSystem', 72057594037927949), ('~TractorBeamSystem', 72057594037927950),
            ('B/Sensors', 72057594037927951), ('B/Impulse', 72057594037927952),
            ('~WarpEngineSubsystem', 72057594037927953), ('B/Shields', 72057594037927954),
            ('B/Power', 72057594037927955), ('~RepairSubsystem', 72057594037927956),
            ('B/prop:Mass', 144115188075855878), ('B/prop:Hull', 144115188075855879),
            ('B/prop:Shields', 144115188075855880), ('B/prop:Sensors', 144115188075855881),
            ('B/prop:Power', 144115188075855882), ('B/prop:Impulse', 144115188075855883),
            ('B/Hull', 72057594037927957), ('Loose', 3), ('LooseSub', 72057594037927958),
            ('Ammo', 360287970189639680), ('LooseProp', 144115188075855884),
            ('AI', 432345564227567616), ('Cond', 504403158265495552),
        ],
    },
    'reuse': {
        "handles": [
            ('Set', 216172782113783809), ('B', 2), ('B/Sensors', 72057594037927951),
            ('B/Impulse', 72057594037927952), ('B/Shields', 72057594037927954),
            ('B/Power', 72057594037927955), ('B/Hull', 72057594037927957),
            ('B/prop:Mass', 144115188075855878), ('B/prop:Hull', 144115188075855879),
            ('B/prop:Shields', 144115188075855880), ('B/prop:Sensors', 144115188075855881),
            ('B/prop:Power', 144115188075855882), ('B/prop:Impulse', 144115188075855883),
            ('LooseProp', 144115188075855884), ('AI', 432345564227567616),
            ('Cond', 504403158265495552), ('C', 8589934593), ('C/Sensors', 72057602627862532),
            ('C/Impulse', 72057602627862528), ('C/Shields', 72057602627862530),
            ('C/Power', 72057602627862531), ('C/Hull', 72057602627862537),
            ('C/prop:Mass', 144115196665790468), ('C/prop:Hull', 144115196665790466),
            ('C/prop:Shields', 144115196665790465), ('C/prop:Sensors', 144115196665790469),
            ('C/prop:Power', 144115196665790467), ('C/prop:Impulse', 144115196665790464),
            ('Loose2', 8589934595), ('LooseSub2', 72057602627862550),
            ('Ammo2', 360287978779574272),
        ],
        "rows": [
            ('~_NullMenuClass', 0), ('~_NullSet', 216172782113783808),
            ('Set', 216172782113783809), ('B', 2), ('~TorpedoSystem', 72057594037927947),
            ('~PhaserSystem', 72057594037927948), ('~PulseWeaponSystem', 72057594037927949),
            ('~TractorBeamSystem', 72057594037927950), ('B/Sensors', 72057594037927951),
            ('B/Impulse', 72057594037927952), ('~WarpEngineSubsystem', 72057594037927953),
            ('B/Shields', 72057594037927954), ('B/Power', 72057594037927955),
            ('~RepairSubsystem', 72057594037927956), ('B/prop:Mass', 144115188075855878),
            ('B/prop:Hull', 144115188075855879), ('B/prop:Shields', 144115188075855880),
            ('B/prop:Sensors', 144115188075855881), ('B/prop:Power', 144115188075855882),
            ('B/prop:Impulse', 144115188075855883), ('B/Hull', 72057594037927957),
            ('LooseProp', 144115188075855884), ('AI', 432345564227567616),
            ('Cond', 504403158265495552), ('C', 8589934593),
            ('~TorpedoSystem', 72057602627862536), ('~PhaserSystem', 72057602627862535),
            ('~PulseWeaponSystem', 72057602627862538), ('~TractorBeamSystem', 72057602627862533),
            ('C/Sensors', 72057602627862532), ('C/Impulse', 72057602627862528),
            ('~WarpEngineSubsystem', 72057602627862529), ('C/Shields', 72057602627862530),
            ('C/Power', 72057602627862531), ('~RepairSubsystem', 72057602627862534),
            ('C/prop:Mass', 144115196665790468), ('C/prop:Hull', 144115196665790466),
            ('C/prop:Shields', 144115196665790465), ('C/prop:Sensors', 144115196665790469),
            ('C/prop:Power', 144115196665790467), ('C/prop:Impulse', 144115196665790464),
            ('C/Hull', 72057602627862537), ('Loose2', 8589934595),
            ('LooseSub2', 72057602627862550), ('Ammo2', 360287978779574272),
        ],
    },
    'rereg': {
        "handles": [
            ('Set', 216172790703718401), ('B', 17179869187), ('B/Sensors', 72057611217797142),
            ('B/Impulse', 72057602627862549), ('B/Shields', 72057602627862548),
            ('B/Power', 72057602627862547), ('B/Hull', 72057602627862546),
            ('B/prop:Mass', 144115188075855878), ('B/prop:Hull', 144115188075855879),
            ('B/prop:Shields', 144115188075855880), ('B/prop:Sensors', 144115188075855881),
            ('B/prop:Power', 144115188075855882), ('B/prop:Impulse', 144115188075855883),
            ('LooseProp', 144115188075855884), ('AI', 432345564227567616),
            ('Cond', 504403158265495552), ('C', 8589934594), ('C/Sensors', 72057602627862545),
            ('C/Impulse', 72057602627862544), ('C/Shields', 72057602627862543),
            ('C/Power', 72057602627862542), ('C/Hull', 72057602627862541),
            ('C/prop:Mass', 144115196665790468), ('C/prop:Hull', 144115196665790466),
            ('C/prop:Shields', 144115196665790465), ('C/prop:Sensors', 144115196665790469),
            ('C/prop:Power', 144115196665790467), ('C/prop:Impulse', 144115196665790464),
            ('Loose2', 17179869185), ('LooseSub2', 72057602627862540),
            ('Ammo2', 360287987369508864),
        ],
        "rows": [
            ('B/prop:Mass', 144115188075855878), ('B/prop:Hull', 144115188075855879),
            ('B/prop:Shields', 144115188075855880), ('B/prop:Sensors', 144115188075855881),
            ('B/prop:Power', 144115188075855882), ('B/prop:Impulse', 144115188075855883),
            ('LooseProp', 144115188075855884), ('AI', 432345564227567616),
            ('Cond', 504403158265495552), ('C/prop:Mass', 144115196665790468),
            ('C/prop:Hull', 144115196665790466), ('C/prop:Shields', 144115196665790465),
            ('C/prop:Sensors', 144115196665790469), ('C/prop:Power', 144115196665790467),
            ('C/prop:Impulse', 144115196665790464), ('Set', 216172790703718401),
            ('B', 17179869187), ('B/Sensors', 72057611217797142),
            ('B/Impulse', 72057602627862549), ('B/Shields', 72057602627862548),
            ('B/Power', 72057602627862547), ('B/Hull', 72057602627862546), ('C', 8589934594),
            ('C/Sensors', 72057602627862545), ('C/Impulse', 72057602627862544),
            ('C/Shields', 72057602627862543), ('C/Power', 72057602627862542),
            ('C/Hull', 72057602627862541), ('Loose2', 17179869185),
            ('LooseSub2', 72057602627862540), ('Ammo2', 360287987369508864),
        ],
    },
    'pending': {
        "pending": [
            'Second', 'Third', 'Set', 'A', '~TorpedoSystem', '~PhaserSystem',
            '~PulseWeaponSystem', '~TractorBeamSystem', '~SensorSubsystem',
            '~ImpulseEngineSubsystem', '~WarpEngineSubsystem', '~ShieldSubsystem',
            '~PowerSubsystem', '~RepairSubsystem', 'B', '~TorpedoSystem', '~PhaserSystem',
            '~PulseWeaponSystem', '~TractorBeamSystem', '~SensorSubsystem',
            '~ImpulseEngineSubsystem', '~WarpEngineSubsystem', '~ShieldSubsystem',
            '~PowerSubsystem', '~RepairSubsystem', 'Loose', 'LooseSub', 'Ammo',
        ],
        "handles": [
            ('Second', 360287995959443456), ('Third', 360287970189639681),
            ('Set', 216172799293652993), ('A', 25769803779), ('B', 17179869186),
            ('Loose', 25769803777), ('LooseSub', 72057611217797122), ('Ammo', 360287970189639682),
            ('LooseProp', 144115196665790476), ('AI', 432345572817502208),
            ('Cond', 504403166855430144),
        ],
        "rows": [
            ('~ShipProperty', 144115188075855878), ('~HullProperty', 144115188075855879),
            ('~ShieldProperty', 144115188075855880), ('~SensorProperty', 144115188075855881),
            ('~PowerProperty', 144115188075855882),
            ('~ImpulseEngineProperty', 144115188075855883), ('~ShipProperty', 144115196665790468),
            ('~HullProperty', 144115196665790466), ('~ShieldProperty', 144115196665790465),
            ('~SensorProperty', 144115196665790469), ('~PowerProperty', 144115196665790467),
            ('~ImpulseEngineProperty', 144115196665790464), ('LooseProp', 144115196665790476),
            ('AI', 432345572817502208), ('Cond', 504403166855430144),
            ('Second', 360287995959443456), ('Third', 360287970189639681),
            ('Set', 216172799293652993), ('A', 25769803779),
            ('~TorpedoSystem', 72057619807731734), ('~PhaserSystem', 72057611217797141),
            ('~PulseWeaponSystem', 72057611217797140), ('~TractorBeamSystem', 72057611217797139),
            ('~SensorSubsystem', 72057611217797138),
            ('~ImpulseEngineSubsystem', 72057611217797137),
            ('~WarpEngineSubsystem', 72057611217797136), ('~ShieldSubsystem', 72057611217797135),
            ('~PowerSubsystem', 72057611217797134), ('~RepairSubsystem', 72057611217797133),
            ('B', 17179869186), ('~TorpedoSystem', 72057611217797132),
            ('~PhaserSystem', 72057602627862539), ('~PulseWeaponSystem', 72057611217797130),
            ('~TractorBeamSystem', 72057611217797129), ('~SensorSubsystem', 72057611217797128),
            ('~ImpulseEngineSubsystem', 72057611217797127),
            ('~WarpEngineSubsystem', 72057611217797126), ('~ShieldSubsystem', 72057611217797125),
            ('~PowerSubsystem', 72057611217797124), ('~RepairSubsystem', 72057611217797123),
            ('Loose', 25769803777), ('LooseSub', 72057611217797122), ('Ammo', 360287970189639682),
        ],
    },
}


@pytest.fixture(scope="module")
def got():
    root = os.path.dirname(os.path.abspath(App.__file__))
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    r = subprocess.run(
        [sys.executable, "-c",
         "from tests.helpers import row_order_scene; row_order_scene.main()"],
        cwd=root, env=env, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, (r.stdout[-2000:], r.stderr[-4000:])
    lines = [ln for ln in r.stdout.splitlines() if ln.startswith("ROW-ORDER ")]
    assert len(lines) == 1, r.stdout[-2000:]
    doc = json.loads(lines[0][len("ROW-ORDER "):])
    return {step: {key: [tuple(v) if isinstance(v, list) else v for v in vals]
                   for key, vals in rec.items()}
            for step, rec in doc.items()}


def test_the_scene_has_exactly_the_pinned_steps(got):
    assert sorted(got) == sorted(EXPECTED)
    assert {s: sorted(r) for s, r in got.items()} == {
        s: sorted(r) for s, r in EXPECTED.items()}


def test_live_registration_handles_and_table_order(got):
    """Every object built with the mirror live: its row is made at its
    constructor's register statement."""
    assert got["live"]["handles"] == EXPECTED["live"]["handles"]
    assert got["live"]["rows"] == EXPECTED["live"]["rows"]


def test_freed_rows_are_reused_in_the_free_lists_order(got):
    """A ship, a loose object, a subsystem and an ammo type freed, one
    drain, then new ones: each takes the index the free list hands out,
    one generation on."""
    assert got["reuse"]["handles"] == EXPECTED["reuse"]["handles"]
    assert got["reuse"]["rows"] == EXPECTED["reuse"]["rows"]


def test_pending_objects_get_their_rows_in_the_order_built(got):
    """Built before configure(): the pending order (an object that takes a
    dead one's id is last, not in the dead one's place), then the handles
    and the table order configure() gives."""
    assert got["pending"]["pending"] == EXPECTED["pending"]["pending"]
    assert got["pending"]["handles"] == EXPECTED["pending"]["handles"]
    assert got["pending"]["rows"] == EXPECTED["pending"]["rows"]


def test_re_registration_after_a_wipe(got):
    """forget_rows, combat_clear, configure, then every kept object
    registered again in the scene's order (what tests' helpers do)."""
    assert got["rereg"]["handles"] == EXPECTED["rereg"]["handles"]
    assert got["rereg"]["rows"] == EXPECTED["rereg"]["rows"]
