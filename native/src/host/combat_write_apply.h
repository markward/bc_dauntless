// native/src/host/combat_write_apply.h
//
// The damage-write applier (native App layer Stage 3b, spec 2026-11-13
// §3.2; our design). Since Stage 3b the kernels K0, K1 and K2 deliver NO
// write to Python: the mirror rows own every weapon field they write. What
// is still applied to Python objects is the native damage chain's writes
// (damage.h DamageOut::writes: `_condition`, `_threshold_state` plain
// stores and a condition watcher's `_value`), until Stage 3d owns those
// fields: a damage call (native_combat._dmg_call, the fast damage entries),
// K2's post-walk pulse batch, K3's hits and the subsystem stage's damage.
// The binding applies each in order, straight into the Python objects.
//
// THE CONTEXT (combat_set_applier). The driver hands the binding a 5-tuple
//   (pins, registry, walk, kinds, python_setters)
//   pins            the walk's handle -> object dict (`_K1Walk.pins`)
//   registry        native_combat._registry (`.get(h)`: object or None)
//   walk            the `_K1Walk` (unused here; the tuple's shape is kept)
//   kinds           a mapping (type, field) -> apply kind; the binding asks
//                   it once per (type, field) and caches the answer until a
//                   context with ANOTHER kinds object is set
//   python_setters  (type, field) -> (setter, value kind PLAIN/REF), read
//                   for a PYTHON-kind field
// and restores the previous one when its session ends (sessions nest). The
// kernels' queue entries resolve their operands through it too (`live`).
//
// THE APPLY KINDS (combat_apply_kinds; native_combat.APPLY_*), each what
// native_combat._quiet_setter answers:
//   PLAIN    obj.__dict__[field] = value
//   REF      value = walk.obj(value) (pins, else registry checked by
//            `_nslot`; -1 is None), then PLAIN
//   PYTHON   a test's replaced quiet setter, setter(obj, value), its value
//            converted first by the setter's value kind
//   WATCHER  obj.__dict__[field].__dict__["_value"] = value, `field` the
//            attribute holding the FloatRangeWatcher (a condition watcher)
// The first three are a property of (type, field) (the kinds mapping);
// WATCHER is a property of the WRITE: its value is an ApplyWatcher. An
// OWNED field has no quiet write (_quiet_setter raises TypeError): a dict
// store would be a shadow copy no read sees.
//
// THE REGISTRY. `walk.obj` reads `registry.get(h)`; for the real registry
// (an exact weakref.WeakValueDictionary) the applier reads its `data` dict
// and the KeyedRef's referent in C, exactly as `.get` does (a dead ref is
// None), with no Python call. Any other registry is asked through `.get`.
//
// EXCEPTIONS: when a write raises, every later write of the range is still
// applied, in order, and the first exception is re-raised; another raise
// among the rest propagates instead, its __context__ the first. While the
// rest runs, the first exception is the one being handled.
//
// The GIL is held throughout; Python runs inside only through a PYTHON
// setter.
#pragma once

#include <Python.h>

#include <cstddef>
#include <cstdint>
#include <span>
#include <string>
#include <variant>
#include <vector>

#include "dauntless/combat/write_log.h"

namespace dauntless::host {

enum class ApplyKind : int {
    PLAIN = 0,
    REF,
    PYTHON,
    WATCHER,
    kCount
};
const char* apply_kind_name(ApplyKind k);

// The write representation is the combat library's (write_log.h): the
// damage chain logs exactly what this applies (None, bool, int, float, or
// a watcher's value).
using ApplyScalar = combat::WriteScalar;
using ApplyWatcher = combat::WatcherWrite;
using ApplyValue = combat::LoggedValue;
using ApplyWrite = combat::LoggedWrite;

class WriteApplier {
public:
    // Install `ctx` (the 5-tuple above, or None to remove it). Returns the
    // previous context (a new reference; None when there was none), or
    // nullptr with a Python error set (nothing changed) for a bad ctx.
    PyObject* set_context(PyObject* ctx);
    bool has_context() const { return ctx_ != nullptr; }
    // The installed context, borrowed (nullptr: none). Identity only: the
    // native damage entries' "is my reused context in use" check.
    PyObject* context() const { return ctx_; }

    // Apply writes[from, to) (see EXCEPTIONS). False: a Python error is set.
    bool apply(const std::vector<ApplyWrite>& w, size_t from, size_t to);

    // `walk.live(h)` on the context's walk (_K1Walk.live): the object the
    // handle names, pinned on the way, or None (-1, or a row freed since).
    // A new reference; nullptr with a Python error set (also when no
    // context is installed: RuntimeError).
    PyObject* live(std::int64_t h);

    // The Python encoding (a list of (handle, field, value)) -> `out`.
    // False: a Python error is set (TypeError / OverflowError).
    static bool parse_log(PyObject* log, std::vector<ApplyWrite>* out);

    // Writes applied by this path since the last reset_counts().
    std::uint64_t applied() const { return applied_; }
    void reset_counts() { applied_ = 0; }

    // Drop the (type, field) kind cache and the kinds mapping it holds,
    // with their strong references (native_combat.reset). Without it a
    // class a session wrote through stays alive until another mapping is
    // handed in; the next set_context rebuilds the cache.
    void forget_kinds();

    // Implementation hooks (combat_write_apply.cc).
    struct Impl;

private:
    template <class W>
    bool apply_range(const W* w, size_t size, size_t from, size_t to);

    PyObject* ctx_ = nullptr;  // owned: the 5-tuple
    std::uint64_t applied_ = 0;
};

// The process-wide applier (never destroyed: it owns Python references).
WriteApplier& write_applier();

// `registry.get(h)` (native_combat._registry, keyed by int handle `h`), as
// THE REGISTRY above reads it: a new reference (None when absent or dead),
// or nullptr with a Python error set.
PyObject* registry_lookup(PyObject* registry, PyObject* h);

}  // namespace dauntless::host
