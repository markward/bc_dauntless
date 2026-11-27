// native/src/host/collision_doors.cc
//
// THE SDK COLLISION DOORS: see collision_doors.h.
#include "collision_doors.h"

#include <algorithm>
#include <cstdint>
#include <optional>
#include <vector>

#include "cxx_errors.h"
#include "dev_log.h"  // THE ONCE TABLE (the keyless refusal's line)
#include "debris_chunks.h"
#include "native_base.h"
#include "offmain_queue.h"
#include "store_offmain.h"  // THE main-thread test

#include "dauntless/combat/collision_store.h"
#include "dauntless/combat/mirror.h"  // refuse_during_compute

namespace py = pybind11;
namespace cb = dauntless::combat;

namespace dauntless::host::collision_doors {

namespace {

struct Key {
    int kind;
    std::int64_t key;
};

// collision_state.key_of: the chunk key first, then the Object handle. No
// Python runs, no error set.
std::optional<Key> key_of(PyObject* obj) {
    const std::int64_t ck = debris_chunks::key_of(obj);
    if (ck >= 0) return Key{cb::kCollChunk, ck};
    const std::int64_t h = native_base::handle_of(obj);
    if (h >= 0) return Key{cb::kCollObject, h};
    return std::nullopt;
}

// THE SUPERSEDE COUNTS as they are now (0: no key, or no state yet). A read:
// any thread holding the GIL (no insert).
std::uint64_t on_count(const std::optional<Key>& k) {
    if (!k) return 0;
    const cb::CollisionState* s = cb::collision_store().find(k->kind, k->key);
    return s ? s->on_writes : 0;
}

std::uint64_t with_count(const std::optional<Key>& k, std::int64_t peer) {
    if (!k) return 0;
    const cb::CollisionState* s = cb::collision_store().find(k->kind, k->key);
    if (s == nullptr) return 0;
    const auto it = s->with_writes.find(peer);
    return it == s->with_writes.end() ? 0 : it->second;
}

// The compute tripwire as a C-API result: 0, or -1 with RuntimeError.
int tripwire(const char* door) {
    try {
        cb::refuse_during_compute(door);
        return 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

// THE KEYLESS REFUSALS (collision_doors.h): the count.
std::int64_t g_keyless = 0;

// THE KEYLESS REFUSAL (the deleted collision_state._refuse, statement for
// statement): counted, then said once through THE ONCE TABLE. 0 / -1.
int refuse_keyless(PyObject* obj, const char* what) {
    g_keyless += 1;
    PyObject* tname = PyType_GetName(Py_TYPE(obj));   // type(obj).__name__
    if (tname == nullptr) return -1;
    PyObject* key = Py_BuildValue("(ss)", "collision_state", "keyless");
    PyObject* msg =
        key == nullptr
            ? nullptr
            : PyUnicode_FromFormat(
                  "collision state: a %s write on a %U, which has neither a mirror row nor "
                  "a chunk key -- refused, nothing changes (refusals keyless)",
                  what, tname);
    Py_DECREF(tname);
    const int rc = msg == nullptr ? -1 : dauntless::host::dev_log::log_once(key, msg);
    Py_XDECREF(key);
    Py_XDECREF(msg);
    return rc < 0 ? -1 : 0;
}

// The peer id as an int64: 0, or -1 with the conversion's error.
int peer_of(PyObject* peer_id, std::int64_t* out) {
    const long long v = PyLong_AsLongLong(peer_id);
    if (v == -1 && PyErr_Occurred()) return -1;
    *out = static_cast<std::int64_t>(v);
    return 0;
}

// Steps 1-3 of SetCollisionsOn (collision_doors.h); `count` false at the
// drain (a queued write that lands does not count). The value is parsed
// BEFORE the count goes up (fix round 1, review X M-5): a raising value
// counts and writes nothing. The key is read again after the parse (it may
// run Python that released a chunk) and the count and the write go through
// that key, as in write_with (review Y m-9).
int write_on(PyObject* obj, PyObject* on, bool count) {
    if (tripwire("SetCollisionsOn") < 0) return -1;
    if (!key_of(obj)) return refuse_keyless(obj, "SetCollisionsOn");
    const int t = PyObject_IsTrue(on);
    if (t < 0) return -1;
    const std::optional<Key> k = key_of(obj);
    if (!k) return refuse_keyless(obj, "SetCollisionsOn");
    cb::CollisionState& st = cb::collision_store().state(k->kind, k->key);
    if (count) ++st.on_writes;
    st.on = t != 0;
    return 0;
}

// Steps 1-3 of EnableCollisionsWith (the value parsed before the count, the
// key read again after the parse: write_on).
int write_with(PyObject* obj, std::int64_t peer, PyObject* enabled, bool count) {
    if (tripwire("EnableCollisionsWith") < 0) return -1;
    const std::optional<Key> k = key_of(obj);
    std::vector<std::int64_t> ids;
    if (k) {
        if (const cb::CollisionState* s = cb::collision_store().find(k->kind, k->key))
            ids = s->disabled;  // a copy: the truthiness below may run Python
    }
    const int t = PyObject_IsTrue(enabled);
    if (t < 0) return -1;
    const auto at = std::lower_bound(ids.begin(), ids.end(), peer);
    const bool held = at != ids.end() && *at == peer;
    if (t != 0) {
        if (held) ids.erase(at);
    } else if (!held) {
        ids.insert(at, peer);
    }
    // The key again, as the Python's set_disabled_ids read it (the
    // truthiness above may have run Python that released a chunk).
    const std::optional<Key> k2 = key_of(obj);
    if (!k2) return refuse_keyless(obj, "disabled-ids");
    cb::CollisionState& st = cb::collision_store().state(k2->kind, k2->key);
    if (count) ++st.with_writes[peer];
    st.disabled = std::move(ids);
    return 0;
}

// THE DRAIN'S APPLIERS (offmain_queue.h CollOn / CollWith): the owner live,
// the GIL held, on the main thread. 1: the writer ran (the record landed);
// 0: superseded, dropped; -1 with a Python error. A C-API entry: no C++
// exception crosses it (the as_c rule; fix round 1, review X M-4).
int apply_on(PyObject* owner, PyObject* on, std::uint64_t seen) {
    try {
        if (on_count(key_of(owner)) != seen) return 0;  // superseded: dropped
        return write_on(owner, on, false) < 0 ? -1 : 1;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

int apply_with(PyObject* owner, PyObject* arg, std::uint64_t seen) {
    try {
        // arg: (peer id, enabled), made by set_collision_with.
        PyObject* peer_id = PyTuple_GET_ITEM(arg, 0);
        PyObject* enabled = PyTuple_GET_ITEM(arg, 1);
        std::int64_t peer = 0;
        if (peer_of(peer_id, &peer) < 0) return -1;
        if (with_count(key_of(owner), peer) != seen) return 0;  // superseded
        return write_with(owner, peer, enabled, false) < 0 ? -1 : 1;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

}  // namespace

int set_collisions_on(PyObject* obj, PyObject* on) {
    try {
        if (obj != Py_None) {
            const int main = store_offmain::on_main_thread();
            if (main < 0) return -1;
            if (main == 0)
                return offmain_queue::push_value(offmain_queue::Kind::CollOn, obj, on,
                                                 on_count(key_of(obj)));
        }
        return write_on(obj, on, true);
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

int set_collision_with(PyObject* obj, PyObject* peer_id, PyObject* enabled) {
    try {
        std::int64_t peer = 0;
        if (peer_of(peer_id, &peer) < 0) return -1;
        if (obj != Py_None) {
            const int main = store_offmain::on_main_thread();
            if (main < 0) return -1;
            if (main == 0) {
                PyObject* arg = PyTuple_Pack(2, peer_id, enabled);
                if (arg == nullptr) return -1;
                const int rc = offmain_queue::push_value(offmain_queue::Kind::CollWith, obj, arg,
                                                         with_count(key_of(obj), peer));
                Py_DECREF(arg);
                return rc;
            }
        }
        return write_with(obj, peer, enabled, true);
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

void install(py::module_& m) {
    offmain_queue::set_apply_value(offmain_queue::Kind::CollOn, &apply_on);
    offmain_queue::set_apply_value(offmain_queue::Kind::CollWith, &apply_with);
    m.def("coll_set_collisions_on",
          [](py::handle obj, py::handle on) {
              if (set_collisions_on(obj.ptr(), on.ptr()) < 0) throw py::error_already_set();
          },
          py::arg("obj"), py::arg("on"),
          "SetCollisionsOn's body (collision_doors.h): off the main thread a typed "
          "record for the drain, queued first; on it, the flag.");
    // THE KEYLESS REFUSALS' doors (T20 slice 20-Z2 B2): the refusal for the
    // engine's own store writers (collision_state.set_overlay / add_overlay
    // / set_disabled_ids), the count's read and its reset; each writer
    // checks the main thread first.
    m.def("coll_refuse_keyless",
          [](py::handle obj, const std::string& what) {
              store_offmain::require_main("coll_refuse_keyless");
              if (refuse_keyless(obj.ptr(), what.c_str()) < 0) throw py::error_already_set();
          },
          py::arg("obj"), py::arg("what"),
          "THE KEYLESS REFUSAL (collision_doors.h): counted and said once. The main "
          "thread only.");
    m.def("coll_keyless_refusals", [] { return g_keyless; },
          "Writes refused for an object with no store key, since the last "
          "coll_reset_keyless.");
    m.def("coll_reset_keyless",
          [] {
              store_offmain::require_main("coll_reset_keyless");
              g_keyless = 0;
          },
          "Zero the keyless refusal count (collision_state.clear). The main thread "
          "only.");
    m.def("coll_set_collision_with",
          [](py::handle obj, py::handle peer_id, py::handle enabled) {
              if (set_collision_with(obj.ptr(), peer_id.ptr(), enabled.ptr()) < 0)
                  throw py::error_already_set();
          },
          py::arg("obj"), py::arg("peer_id"), py::arg("enabled"),
          "EnableCollisionsWith's body with the peer's ObjID (collision_doors.h): off "
          "the main thread a typed record for the drain, queued first; on it, the "
          "pair's mask.");
}

}  // namespace dauntless::host::collision_doors
