"""The host bindings' source files, read as ONE text (C runtime phase 2
hygiene, Task 3; Ruling H-28).

native/src/host/host_bindings.cc is being split into per-system translation
units. The source guards that read it read the split set instead, through
this module, so a slice that moves code only appends its new file to
``SPLIT``:

- ``text()`` is every file of ``SPLIT`` concatenated in order, each preceded
  by a ``// FILE: <name>`` marker line. A count, an absence check or a
  unique match reads it and means the same before and after a move.
- ``read(name)`` is one file. A check that depends on order or position
  within a file ("the next m.def after this one", "defined before the
  module") reads the file it names, never the concatenation.
- ``joined()`` is ``text()`` with each file's span, and ``locate(pos,
  joined)`` maps an offset back to its file and line, so a scanner that
  resolves names across the whole set (the lookup guard, tests/helpers/
  cpp_lookups.py) still reports and keys every site by its real file.
  ``joined(texts)`` takes a self-test's own split set.

``SPLIT`` holds .cc and .h names alike (a family's header goes in when a
slice adds it), in the order the slices add them.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOST = ROOT / "native" / "src" / "host"

#: The split set: native/src/host file names, in order. Each split slice
#: appends the file(s) it creates.
SPLIT = ("host_bindings.cc", "geometry_type_bindings.cc", "geometry_type_bindings.h",
         "damage_bindings.cc", "damage_bindings.h",
         "host_bindings_shared.cc", "host_bindings_shared.h",
         "proximity_query_bindings.cc", "proximity_query_bindings.h", "avoid.h",
         "field_strength_bindings.cc", "field_strength_bindings.h",
         "firefb.h", "startfire.h", "k1session.h",
         "set_index_bindings.cc", "set_index_bindings.h",
         "ai_memo_bindings.cc", "ai_memo_bindings.h", "typefacts.h", "rating.h",
         "preprocessor_entry_bindings.cc", "preprocessor_entry_bindings.h", "fireupd.h",
         "fire_script_bindings.cc", "fire_script_bindings.h", "owned.h",
         "k1_session_bindings.cc", "k1_session_bindings.h", "k1_step.h",
         "compute_release.cc", "compute_release.h",
         "kernel_bindings.cc", "kernel_bindings.h", "render_host_state.h",
         "transform_bindings.cc", "transform_bindings.h",
         "torpedo_scan_bindings.cc", "torpedo_scan_bindings.h",
         "mirror_store_bindings.cc", "mirror_store_bindings.h",
         "articulation_bindings.cc", "articulation_bindings.h",
         "motion_bindings.cc", "motion_bindings.h",
         "subsystem_stage_bindings.cc", "subsystem_stage_bindings.h",
         "k0_charging_bindings.cc", "k0_charging_bindings.h",
         "roster_bindings.cc", "roster_bindings.h",
         "collision_bindings.cc", "collision_bindings.h",
         "defensive_cloak_bindings.cc", "defensive_cloak_bindings.h",
         "warp_state_bindings.cc", "warp_state_bindings.h",
         "environment_bindings.cc", "environment_bindings.h",
         "sensor_kernel_bindings.cc", "sensor_kernel_bindings.h",
         "combat_geometry_bindings.cc", "combat_geometry_bindings.h",
         "k1_fire_control_bindings.cc", "k1_fire_control_bindings.h",
         "k2_beam_bindings.cc", "k2_beam_bindings.h",
         "render_feed_bindings.cc", "render_feed_bindings.h",
         "k3_torpedo_bindings.cc", "k3_torpedo_bindings.h",
         "effect_queue_bindings.cc", "effect_queue_bindings.h",
         "step_scan_bindings.cc", "step_scan_bindings.h",
         "k4_eligibility_bindings.cc", "k4_eligibility_bindings.h",
         "compute_release_bindings.cc", "compute_release_bindings.h",
         "frame_prepare.cc", "frame_prepare.h", "host_globals.cc", "host_globals.h",
         "publish.cc", "publish.h", "publish_core.h",
         "render_frame.cc", "render_frame.h", "render_mirror.h",
         "render_thread.cc", "render_thread.h", "packet_checksum.h")

#: The line that starts each file in text(); a // comment, so every C
#: scanner blanks it.
MARKER = "// FILE: %s\n"


def rel(name: str) -> str:
    """`name`'s path relative to the project root, '/'-separated."""
    return (HOST / name).relative_to(ROOT).as_posix()


def rels() -> tuple:
    """Every file of SPLIT as rel()."""
    return tuple(rel(n) for n in SPLIT)


def paths() -> tuple:
    """Every file of SPLIT as an absolute Path, in order."""
    return tuple(HOST / n for n in SPLIT)


def read(name: str) -> str:
    """One file of the split set."""
    if name not in SPLIT:
        raise ValueError("%s is not in host_sources.SPLIT" % name)
    return (HOST / name).read_text(encoding="utf-8")


def _join(texts) -> tuple:
    """(the concatenation, [(name, body start, body end)]) of (name, text)
    pairs. A file not ending in a newline gets one, so the next marker
    starts its own line."""
    out, spans, at = [], [], 0
    for name, body in texts:
        if body and not body.endswith("\n"):
            body += "\n"
        head = MARKER % name
        out.append(head + body)
        spans.append((name, at + len(head), at + len(head) + len(body)))
        at += len(head) + len(body)
    return "".join(out), tuple(spans)


def text() -> str:
    """Every file of SPLIT, concatenated in order, each after its marker."""
    return _join((n, read(n)) for n in SPLIT)[0]


def joined(texts=None) -> tuple:
    """(text(), spans()) in one read; `texts` = [(name, text)] replaces the
    files on disk (a scanner's self-test builds a split set of its own)."""
    if texts is None:
        texts = [(n, read(n)) for n in SPLIT]
    return _join(texts)


def locate(pos: int, joined_=None) -> tuple:
    """(file name, 1-based line in that file) of the offset `pos` of a
    joined() text (default: the files on disk)."""
    full, spans_ = joined() if joined_ is None else joined_
    for name, a, b in spans_:
        if a <= pos <= b:
            return name, full.count("\n", a, pos) + 1
    raise ValueError("offset %d is in no file's body (a marker line?)" % pos)
