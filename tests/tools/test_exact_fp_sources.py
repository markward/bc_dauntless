"""Every host source that must round floats exactly as Python does is built
with the exact-float flags.

The C getters (method_getters.cc and the getters_*.cc it was split into,
Stage 4d Task 6), the AI tree engine (aitree.cc) and the event bus
(event_bus.cc) replace Python arithmetic bit for bit, so no multiply-add may
be contracted: `-ffp-contract=off` (MSVC `/fp:precise`). They are also
optimised in Debug (`-O2`). native/src/host/CMakeLists.txt gives them those
flags through ONE list, DAUNTLESS_HOST_EXACT_FP_SOURCES, and a foreach over
it. A new getters_*.cc left off that list would still build and pass every
test that does not happen to hit a contractible expression; this guard fails
instead.

Spec: docs/superpowers/specs/2026-11-16-native-app-stage4d-main-design.md
section 2.6.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOST = ROOT / "native" / "src" / "host"
CMAKE = HOST / "CMakeLists.txt"

LIST = "DAUNTLESS_HOST_EXACT_FP_SOURCES"

# The host sources that must be on the list (our design, spec 4d R8): the
# getters, wherever they are split, and the other exact-arithmetic files
# (timer_table.cc: Stage 8 spec §3.1, the timer walk's += and >=;
# timer_bindings.cc: the clock's += delta, Task 8a.3; the TimeSlice table's
# due / restamp sums: Stage 8 Task 8b.2; presentation_rng.cc: P's test-only
# script maps a value with hit_present_corpus.ScriptedP's arithmetic, Stage
# 9+10 Task D1; hit_present.cc: HIT_PRESENT's body, the deleted dispatch's
# arithmetic, Stage 9+10 Task D5; properties_native.cc: WeaponProperty.
# SetOrientation's cross product, C runtime phase 2 Task 7;
# promotion_native.cc: rock promotion's math.dist, demote cap and tumble,
# C runtime phase 2 T19b S6; shuttle_native.cc: the shuttle service's ring,
# bands, float_pow distance and turn angle, T19b S7a; sensor_queries.cc: the
# sensor entries' int -> double bound for dist_sq_gu, T20 slice 20k-c;
# sensor_contacts_native.cc: the contact manager's due time and glimpse
# age, T19b part B slice S3; perception_native.cc: perception's squared
# distances, T19b part B slice S5 (combat_raw_reads.cc, T20 slice 20-G1's
# five raw read bindings, is deleted: T20 slice 20-G5b); row_register.cc: no
# arithmetic, every object's construction runs it, listed for the Debug
# -O2, T20 slice 20-E; kernel_session.cc: no arithmetic, the kernel
# sessions' shared pieces moved out of host_bindings.cc (Debug -O2 as it),
# and kernel_drivers.cc: the K2, K0 and tractor drivers, no arithmetic,
# T20 slice 20-I1a; render_feeds.cc: the render feed drivers, no
# arithmetic, T20 slice 20-I1b; launch_cache.cc: the launch cache, no
# arithmetic, T20 slice 20-I2a; step_drivers.cc: the step scan, K3 and K4
# drivers, no arithmetic, T20 slice 20-I2b; part_slots.cc: the part state,
# no arithmetic, T20 slice 20-I3a; set_frames.cc: the set frames and the
# profile table, and mirror_globals.cc: the mirror's globals and the
# player, no arithmetic, T20 slice 20-I3b; combat_drain.cc: the drain and
# the deferred frees, no arithmetic, T20 slice 20-F2; class_facts.cc: the
# class facts, no arithmetic, T20 slice 20-G5a; collision_doors.cc: the SDK
# collision doors, no arithmetic, T20 slice 20-J).
_MUST = re.compile(
    r"^(getters_.*|method_getters|event_bus|aitree|timer_table|timer_bindings"
    r"|time_slice_table|time_slice_bindings|presentation_rng|hit_present"
    r"|properties_native|promotion_native|shuttle_native|sensor_queries|sensor_contacts_native|perception_native"
    r"|watcher_native|row_register|kernel_session|kernel_drivers|render_feeds"
    r"|launch_cache|step_drivers|part_slots|set_frames|mirror_globals"
    r"|combat_drain|class_facts|collision_doors)\.cc$")


def _code(text):
    """CMake source with `#` comments removed (no `#` inside the strings
    this guard reads)."""
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


def _listed(code):
    m = re.search(r"\bset\s*\(\s*%s\b(.*?)\)" % LIST, code, re.S)
    assert m, "native/src/host/CMakeLists.txt: no set(%s ...)" % LIST
    return m.group(1).split()


def _foreach_body(code):
    m = re.search(
        r"\bforeach\s*\(\s*(\w+)\s+IN\s+LISTS\s+%s\s*\)(.*?)\bendforeach\s*\(" % LIST,
        code, re.S)
    assert m, "native/src/host/CMakeLists.txt: no foreach(... IN LISTS %s)" % LIST
    return m.group(1), m.group(2)


def test_every_exact_source_is_on_the_list():
    listed = set(_listed(_code(CMAKE.read_text(encoding="utf-8"))))
    on_disk = sorted(p.name for p in HOST.glob("*.cc") if _MUST.match(p.name))
    assert "method_getters.cc" in on_disk  # the pattern still finds the getters
    missing = [name for name in on_disk if name not in listed]
    assert missing == [], "add to %s: %s" % (LIST, missing)


def test_every_listed_source_exists():
    listed = _listed(_code(CMAKE.read_text(encoding="utf-8")))
    assert [n for n in listed if not (HOST / n).is_file()] == []


def test_the_list_gets_the_exact_flags():
    var, body = _foreach_body(_code(CMAKE.read_text(encoding="utf-8")))
    applied = re.findall(
        r"set_source_files_properties\s*\(\s*\$\{%s\}\s+PROPERTIES\s+"
        r"COMPILE_OPTIONS\s+\"([^\"]*)\"" % var, body)
    assert "/fp:precise" in applied, applied
    assert "-ffp-contract=off;$<$<CONFIG:Debug>:-O2>" in applied, applied


def test_no_listed_source_has_flags_of_its_own():
    # set_source_files_properties replaces the property: a per-file call
    # after the foreach would silently drop the exact flags for that file.
    code = _code(CMAKE.read_text(encoding="utf-8"))
    listed = set(_listed(code))
    own = re.findall(r"set_source_files_properties\s*\(\s*([^\s$][^\s)]*)", code)
    assert [n for n in own if n in listed] == []
