"""The recorded vectors of K2, the beam blockers and the weapon geometry (C
runtime phase 2 hygiene, Task 2 slice 2.5; plan
docs/superpowers/plans/2026-11-27-c-runtime-p2-hygiene.md).

Four frozen Python oracles were the reference these tests compared the C
with: K2's loop body (tests/helpers/oracle_k2.py), the beam blockers
(beam_blockers_oracle.py), the bank strip (oracle_strip_geometry.py) and
the weapon geometry (oracle_weapon_geometry.py). Their answers were
recorded here while they still agreed with the C
(tests/helpers/contract_vectors.py ``oracle_case``), so each test runs only
the C and holds it to the recording. One file per oracle family:

* ``k2_kernel``: ``tests/fixtures/k2_kernel_vectors.json.gz`` (oracle_k2);
* ``beam_blocker``: ``beam_blocker_vectors.json.gz`` (the blockers);
* ``weapon_geometry``: ``weapon_geometry_vectors.json.gz`` (the strip and
  the weapon geometry).

Slice 2.6 adds the torpedo kernel's, the eligibility kernel's and their
references' families (K3: oracle_k3.py; K4: oracle_k4.py; the incoming
torpedo test: oracle_incoming.py; fire control's geometry twins:
k1_reference.py):

* ``k3_kernel``: ``k3_kernel_vectors.json.gz`` (K3's scenes and answers);
* ``k4_eligibility``: ``k4_eligibility_vectors.json.gz`` (K4's verdicts);
* ``incoming_torpedo``: ``incoming_torpedo_vectors.json.gz``;
* ``k1_reference``: ``k1_reference_vectors.json.gz``.

Slice 2.7 adds the damage oracles' family (the deleted combat._apply_hit:
oracle_apply_hit.py; the death throes' rolls, plan and splash:
oracle_death.py):

* ``apply_hit``: ``apply_hit_vectors.json.gz`` (the throes' answers, the
  hit's shield faces and HIT_PRESENT / WEAPON_HIT entries).

Slice 2.8 adds the motion oracles' families (kernel M's per-ship step and
the motion stage: oracle_motion.py; the motion law: ship_motion_oracle.py;
the impulse pod walks: impulse_oracle.py; the golden harness's
``python_motion`` arm):

* ``motion_kernel``: ``motion_kernel_vectors.json.gz`` (the motion
  differentials' scenes, tick by tick, and the kernel's answers);
* ``impulse``: ``impulse_vectors.json.gz`` (the pod walks' answers);
* ``golden_motion_branches``: ``golden_motion_branches_vectors.json.gz``
  (the ``python_motion`` arm's rows of the golden ``motion_branches``
  scene; a vector, not a golden).

Slice 2.9 adds the articulation and posed-part oracles' families (the
articulation step's helpers and the deleted push: oracle_articulation.py,
oracle_push_all.py; the pose math and the pose table: oracle_part_pose.py,
oracle_part_slots.py; the mount and the target-offset transform:
oracle_subsystem_mount.py):

* ``articulation``: ``articulation_vectors.json.gz`` (the rig each leaf's
  templates must push);
* ``part_pose``: ``part_pose_vectors.json.gz`` (the pose math's answers and
  the pose table's);
* ``subsystem_mount``: ``subsystem_mount_vectors.json.gz`` (the mount's and
  the target-offset transform's answers).

Slice 2.10 adds the sensor oracles' family (the sensor rule and occlusion:
oracle_sensor_detection.py, oracle_sensor_occlusion.py; SensorSubsystem's
band methods: oracle_sensor_bands.py; the player's contact manager:
oracle_sensor_contacts.py; the perception verdicts: oracle_perception.py):

* ``sensor``: ``sensor_vectors.json.gz`` (the differentials' traces, the
  mission sweeps' and the scenes', and the rule's answers).

Slice 2.11 adds the getter, class-fact, route and torpedo-visual oracles'
families (the App getters' frozen bodies: oracle_app_getters.py,
oracle_slot_getters.py; the class facts and the method flag rule:
oracle_class_facts.py, method_flag_oracle.py; the globals table, the host
walks and the SDK fire routes: oracle_globals.py, oracle_host_walks.py,
oracle_sdk_routes.py; the torpedo visual record: oracle_torpedo_visual.py),
each a stream of outcomes per test (tests/helpers/answer_stream.py):

* ``getter``: ``getter_vectors.json.gz`` (the getters' outcomes);
* ``class_fact``: ``class_fact_vectors.json.gz`` (the class facts and the
  method flags);
* ``sdk_route``: ``sdk_route_vectors.json.gz`` (the globals, the host walks
  and the fire routes);
* ``torpedo_visual``: ``torpedo_visual_vectors.json.gz`` (the visual
  record).

Slice 2.12 adds the world singletons' families (the collision pair
geometry: oracle_collisions.py; the rock plan, debris specs, break-up and
death: oracle_rocks.py, rock_breakup_oracle.py, rock_death_oracle.py; the
chunk spawn: debris_spawn_oracle.py; the proximity queries:
proximity_oracle.py; the render interpolation buffer and lerp:
transform_buffer_oracle.py; the defensive cloak, the warp-state walk, the
nebula tracker and the radiation driver: cloak_warp_oracle.py,
nebula_radiation_oracle.py):

* ``collision_geometry``: ``collision_geometry_vectors.json.gz``;
* ``rock_plan``: ``rock_plan_vectors.json.gz``;
* ``debris_spawn``: ``debris_spawn_vectors.json.gz``;
* ``proximity_candidates``: ``proximity_candidates_vectors.json.gz``;
* ``transform_buffer``: ``transform_buffer_vectors.json.gz``;
* ``environment_step``: ``environment_step_vectors.json.gz`` (cloak, warp
  states, nebula, radiation).

Slice 2.13 adds the in-system warp planner's family (warp_path_oracle.py):

* ``warp_path``: ``warp_path_vectors.json.gz`` (the planner's answers:
  plans, line_clear, drop_out, the margins).

Two kinds of case:

* a SCENE (:func:`hold`): a scene stepped tick by tick, laid out as the
  fights are (tests/helpers/fight_vectors.py :class:`Trace`);
* ANSWERS (:func:`answers`): a list of answers, one per input, in the order
  a seeded loop asks them (a fuzz loop of the old differential: its seed
  and its case count are fixed, so the inputs are the same each run).

A case's name is the test's own node id (:func:`case_name`), with ``#<n>``
for its n-th case after the first. Nothing a process's history decides is
recorded: event types by name (:func:`event_name`), objects by the scene's
labels.

REPLAY ONLY once an oracle is gone: a recording run then raises (a
re-record needs Mark's consent). A TEST helper; our design throughout.
"""
from __future__ import annotations

from tests.helpers import contract_vectors as cv
from tests.helpers import fight_vectors as fv
from tests.helpers import vector_outcome

FAMILIES = ("k2_kernel", "beam_blocker", "weapon_geometry", "k3_kernel",
            "k4_eligibility", "incoming_torpedo", "k1_reference",
            "apply_hit", "motion_kernel", "impulse",
            "golden_motion_branches", "articulation", "part_pose",
            "subsystem_mount", "sensor", "getter", "class_fact",
            "sdk_route", "torpedo_visual", "collision_geometry",
            "rock_plan", "debris_spawn", "proximity_candidates",
            "transform_buffer", "environment_step", "warp_path")


def path(family: str):
    """``tests/fixtures/<family>_vectors.json.gz``."""
    if family not in FAMILIES:
        raise AssertionError("no beam vector family %r" % family)
    return cv.path("%s_vectors.json.gz" % family)


def fmt(family: str) -> str:
    return "%s/1" % family


#: This test's case (:func:`contract_vectors.case_name`).
case_name = cv.case_name


def hold(family: str, case: str, live, reference=None,
         digested: bool = False) -> None:
    """Hold today's C run of scene `case` (``live()``, a
    :class:`fight_vectors.Trace`) to its recorded trace; `reference()` (the
    oracle's run) only at record time."""
    fv.hold_at(path(family), fmt(family), case, live, reference,
               digested=digested)


def answers(family: str, case: str, got, want=None, *,
            compare=vector_outcome.comparable_doc) -> None:
    """Hold today's C answers `got` (a list, made canonical by
    :func:`fight_vectors.canonical`) to case `case`; `want` (the oracle's
    answers to the same inputs) only at record time: a difference is a
    :class:`contract_vectors.VectorStop`. A replay compares a raise by its
    type and door (tests/helpers/vector_outcome.py); `compare`, a test's own
    form for an error its place alone names, replaces that form."""
    got_c = fv.canonical(list(got))
    ref = None if want is None else (lambda: fv.canonical(list(want)))
    cv.oracle_case(path(family), case, fmt(family), lambda: got_c, ref,
                   compare=compare)


def recording(family: str) -> bool:
    """Whether this run records `family`'s file (the oracle is live and
    runs where the engine runs the C)."""
    return cv.recording(path(family))


def reference(family: str, case: str, want=None):
    """The oracle's answer to case `case`, for a test that compares the C
    with it by a tolerance (a float32 readback): recording, ``want()`` (the
    oracle's answer, canonical) is recorded and returned; replay, the
    stored case is returned (``want`` is never called). The test's own
    compare of the C with it is the record-time agreement."""
    target = path(family)
    if cv.recording(target):
        if want is None:
            raise cv.replay_only(target, case)
        value = fv.canonical(want())
        cv.record_reference(target, fmt(family), case, value)
        return value
    return cv.stored_case(target, fmt(family), case)


def unhex(value):
    """A canonical value back to Python: ``["f", hex]`` to a float, lists
    as tuples."""
    if isinstance(value, list):
        if len(value) == 2 and value[0] == "f" and isinstance(value[1], str):
            return float.fromhex(value[1])
        return tuple(unhex(v) for v in value)
    return value


def event_name(t) -> str:
    """An event type by its App constant's name (``ET_*``; the first
    sorted name of a shared value), or a script's own named type. Any other
    number is process history (a type handed out at run time): raises."""
    names = _et_names()
    got = names.get(t)
    if got is not None:
        return got
    try:
        import Conditions.ConditionPulseReady as cpr
        if t == cpr.ET_CHARGE_TOGGLE:
            return "ET_CHARGE_TOGGLE"
    except (ImportError, AttributeError):
        pass
    raise AssertionError("event type %r has no App ET_ name: a run-time "
                         "type is never recorded" % (t,))


_ET = {}


def _et_names():
    if not _ET:
        import App
        for name in sorted(dir(App)):
            if name.startswith("ET_"):
                v = getattr(App, name)
                if isinstance(v, int) and not isinstance(v, bool):
                    _ET.setdefault(v, name)
    return _ET


class Wants(cv.Wants):
    """A family's :class:`contract_vectors.Wants` stream (the one
    harness's): case `case`, by default this test's :func:`case_name`."""

    def __init__(self, family: str, case=None):
        self.family = family
        super().__init__(path(family), fmt(family),
                         case_name() if case is None else case)
