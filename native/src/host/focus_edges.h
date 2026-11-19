// native/src/host/focus_edges.h
//
// The AI focus edges' host reads and the focus captures (native App layer
// Stage 9+10 Task B2; spec docs/superpowers/specs/
// 2026-11-19-native-app-stage9-10-design.md §5.2 B-E4; our design). The
// `focus_hook` op itself is aitree.cc's HostBridge; the walk core's side is
// native/src/combat ai_walk.h THE FOCUS EDGES.
//
//  - verdict_state(h, on): ai_walk::Verdict::Focus for AiNode row `h`, with
//    no Python code run. Override (the Python path) when the row's focus
//    flags cannot speak for the object: its class's `__getattribute__` is
//    not object's; a node with no PlainAI isa bit has `_script_instance` in
//    its own dict (the oracle's `__dict__.get("_script_instance")`); a node
//    with no PreprocessingAI isa bit, whose `_script_instance` is not set,
//    answers `_preprocessing_instance` some other way (its class, its own
//    dict, a `__getattr__`); or the row says an instance is set and its
//    keep cannot be read (so the queue's non-op capture never falls back to
//    the descriptor). `on` (the queue): Current then. Not `on` (a
//    departure): also, when the instance's LostFocus flag is NONE, B1's
//    instance check on it (condition_edges::instance_method_state): a
//    LostFocus patched onto its class or a base is Stale, one of its own
//    is Override.
//  - THE CAPTURES: a table of strong references, one per pending GotFocus
//    entry with an instance (the oracle's `(node, inst)` tuple held it),
//    by token. `capture_put` takes one (a new reference; -1 out of
//    memory, with MemoryError), `capture_get` reads it (borrowed),
//    `capture_release_quiet` lets it go only when that cannot finalise the
//    instance (another reference exists: no Python code runs), and
//    `capture_release` lets it go (its slot freed first: a finaliser may
//    take another). Transient: the core releases each at the flush's
//    return, the rollback's cut, a root walk's reset or release_walk_state,
//    so the table is empty between walks (a C++ exception unwinding the
//    core leaks its entries, as the pins). Not traversed by the cyclic GC:
//    a capture is an external reference while it lives, as the pending
//    list's tuple was (a module global the collector could never free).
//  - capture_has_no_hook(t, got): capture `t`'s instance provably has no
//    GotFocus (`got`) / LostFocus to call (instance_method_state Current).
//  - install: aitree_focus_capture_count() (tests: no capture left).
#pragma once

#include <Python.h>

#include <cstddef>
#include <cstdint>

namespace dauntless::host::focus_edges {

int verdict_state(std::int64_t h, bool on);

std::int64_t capture_put(PyObject* o);
PyObject* capture_get(std::int64_t t);
bool capture_release_quiet(std::int64_t t);
void capture_release(std::int64_t t);
bool capture_has_no_hook(std::int64_t t, bool got);
std::size_t capture_count();

int install(PyObject* module);

}  // namespace dauntless::host::focus_edges
