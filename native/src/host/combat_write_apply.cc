// native/src/host/combat_write_apply.cc -- see combat_write_apply.h.
//
// The damage chain's writes (native App layer Stage 3b: the kernels deliver
// no write to Python any more; spec 2026-11-13 §3.2, until Stage 3d).

#include "combat_write_apply.h"

#include <algorithm>
#include <cstring>
#include <string_view>
#include <type_traits>
#include <unordered_map>
#include <unordered_set>
#include <utility>

namespace dauntless::host {

namespace cb = dauntless::combat;

const char* apply_kind_name(ApplyKind k) {
    switch (k) {
        case ApplyKind::PLAIN: return "PLAIN";
        case ApplyKind::REF: return "REF";
        case ApplyKind::PYTHON: return "PYTHON";
        case ApplyKind::WATCHER: return "WATCHER";
        case ApplyKind::kCount: break;
    }
    return "?";
}

WriteApplier& write_applier() {
    static WriteApplier* a = new WriteApplier;  // owns Python references
    return *a;
}

namespace {

constexpr int kPlain = static_cast<int>(ApplyKind::PLAIN);
constexpr int kRef = static_cast<int>(ApplyKind::REF);
constexpr int kPython = static_cast<int>(ApplyKind::PYTHON);

// The applier runs once per logged write: its small helpers are forced
// inline, as the K0 scan's are (a Debug, -O0 build otherwise pays a call for
// each, every write).
#if defined(__clang__) || defined(__GNUC__)
#define APPLY_INLINE inline __attribute__((always_inline))
#else
#define APPLY_INLINE inline
#endif

// An owned reference, released at scope exit.
class Ref {
public:
    APPLY_INLINE explicit Ref(PyObject* p = nullptr) : p_(p) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    APPLY_INLINE Ref& operator=(Ref&& o) noexcept {
        if (this != &o) {
            Py_XDECREF(p_);
            p_ = o.release();
        }
        return *this;
    }
    APPLY_INLINE ~Ref() { Py_XDECREF(p_); }
    APPLY_INLINE PyObject* get() const { return p_; }
    APPLY_INLINE explicit operator bool() const { return p_ != nullptr; }
    APPLY_INLINE PyObject* release() {
        PyObject* p = p_;
        p_ = nullptr;
        return p;
    }

private:
    PyObject* p_;
};

// Interned names, created on first use (the GIL held), never released.
struct Names {
    PyObject* dict;
    PyObject* get;
    PyObject* nslot;
    PyObject* value;
    PyObject* data;
    PyObject* minus_one;
    PyObject* handle_fmt;
};

Names* g_names = nullptr;
const Names* make_names();

APPLY_INLINE const Names* names() {
    return g_names != nullptr ? g_names : make_names();
}

const Names* make_names() {
    Names*& n = g_names;
    if (n != nullptr) return n;
    auto* t = new Names;
    t->dict = PyUnicode_InternFromString("__dict__");
    t->get = PyUnicode_InternFromString("get");
    t->nslot = PyUnicode_InternFromString("_nslot");
    t->value = PyUnicode_InternFromString("_value");
    t->data = PyUnicode_InternFromString("data");
    t->minus_one = PyLong_FromLong(-1);
    // native_combat._K1Walk.obj's message, verbatim.
    t->handle_fmt = PyUnicode_FromString(
        "combat K1: handle %#x names no pinned or live object");
    for (PyObject* o : {t->dict, t->get, t->nslot, t->value, t->data,
                        t->minus_one, t->handle_fmt}) {
        if (o == nullptr) return nullptr;  // error set; retried next call
    }
    n = t;
    return n;
}

// A field name as an interned str (owned by the table, never released).
// Names are views of static or pooled storage (write_log.h), so the answer
// is cached by the view's address in a direct-mapped table in front of the
// by-name table; a hit is confirmed by length and content (an address can
// only be reused by a name that is not static -- never in the kernels --
// and then the content check sends it to the by-name table).
PyObject* intern_field(std::string_view s) {
    struct Slot {
        const char* p = nullptr;
        size_t n = 0;
        PyObject* o = nullptr;
    };
    static Slot by_addr[128];
    Slot& e = by_addr[(reinterpret_cast<std::uintptr_t>(s.data()) >> 3) & 127u];
    if (e.o != nullptr && e.p == s.data() && e.n == s.size() &&
        std::memcmp(PyUnicode_AsUTF8(e.o), s.data(), s.size()) == 0)
        return e.o;
    static auto* table = new std::unordered_map<std::string, PyObject*>;
    std::string key(s);
    auto it = table->find(key);
    PyObject* o;
    if (it != table->end()) {
        o = it->second;
    } else {
        o = PyUnicode_InternFromString(key.c_str());
        if (o == nullptr) return nullptr;
        table->emplace(std::move(key), o);
    }
    e = Slot{s.data(), s.size(), o};
    return o;
}

// A parsed Python log's field name, as a view of the never-freed pool (one
// copy per distinct name).
std::string_view pooled_name(const char* s, size_t n) {
    static auto* pool = new std::unordered_set<std::string>;
    return *pool->emplace(s, n).first;
}

// The context's parts, borrowed from its tuple.
struct Ctx {
    PyObject* pins;
    PyObject* registry;
    PyObject* walk;
    PyObject* kinds;
    PyObject* setters;
};

Ctx unpack(PyObject* t) {
    return Ctx{PyTuple_GET_ITEM(t, 0), PyTuple_GET_ITEM(t, 1),
               PyTuple_GET_ITEM(t, 2), PyTuple_GET_ITEM(t, 3),
               PyTuple_GET_ITEM(t, 4)};
}

// ── The (type, field) -> kind cache ──────────────────────────────────────
// Filled from the context's `kinds` mapping, once per (type, field), and
// emptied when a context with another `kinds` object is installed. Keys and
// setters are owned, so a cached type's address is never reused.

struct KindKey {
    PyObject* type;
    PyObject* field;
    bool operator==(const KindKey& o) const {
        return type == o.type && field == o.field;
    }
};
struct KindKeyHash {
    size_t operator()(const KindKey& k) const {
        return std::hash<const void*>()(k.type) * 31u ^
               std::hash<const void*>()(k.field);
    }
};
struct KindEntry {
    int kind = kPlain;
    int conv = kPlain;          // PYTHON: the value kind of its setter
    PyObject* setter = nullptr; // PYTHON only
};
struct KindCache {
    PyObject* kinds = nullptr;  // owned: the mapping the entries came from
    std::unordered_map<KindKey, KindEntry, KindKeyHash> map;
    // A direct-mapped table in front of `map` for the kinds with no setter
    // (PLAIN, REF): an entry is valid while its epoch is the cache's
    // (every reset bumps it). Keys borrowed: `map` owns them.
    struct Front {
        PyObject* type = nullptr;
        PyObject* field = nullptr;
        std::uint64_t epoch = 0;
        int kind = kPlain;
    };
    Front front[256];
    std::uint64_t epoch = 1;
};

std::size_t front_slot(PyObject* type, PyObject* field) {
    const std::uint64_t h =
        (static_cast<std::uint64_t>(reinterpret_cast<std::uintptr_t>(type)) ^
         (static_cast<std::uint64_t>(reinterpret_cast<std::uintptr_t>(field))
          << 1)) *
        0x9E3779B97F4A7C15ull;
    return static_cast<std::size_t>(h >> 56);
}

KindCache& kind_cache() {
    static auto* c = new KindCache;
    return *c;
}

void reset_kind_cache(PyObject* kinds) {
    KindCache& c = kind_cache();
    // Moved out first: a release may run Python, which must see the cache
    // already consistent.
    auto old = std::move(c.map);
    c.map.clear();
    ++c.epoch;  // every front entry stale
    PyObject* old_kinds = c.kinds;
    Py_INCREF(kinds);
    c.kinds = kinds;
    for (auto& kv : old) {
        Py_DECREF(kv.first.type);
        Py_DECREF(kv.first.field);
        Py_XDECREF(kv.second.setter);
    }
    Py_XDECREF(old_kinds);
}

// The kind of `field` on a `type` instance; out->setter a new reference
// (PYTHON) or nullptr. False: a Python error is set (the mapping's lookup
// raised -- _quiet_setter's TypeError for a field with no quiet write --
// or answered something that is not a kind).
bool kind_of(const Ctx& c, PyObject* type, PyObject* field, KindEntry* out) {
    KindCache& cache = kind_cache();
    KindCache::Front& f = cache.front[front_slot(type, field)];
    if (f.epoch == cache.epoch && f.type == type && f.field == field &&
        cache.kinds == c.kinds) {
        out->kind = out->conv = f.kind;
        out->setter = nullptr;
        return true;
    }
    auto it = cache.map.find(KindKey{type, field});
    if (it != cache.map.end()) {
        *out = it->second;
        Py_XINCREF(out->setter);
        if (it->second.kind != kPython && cache.kinds == c.kinds)
            f = KindCache::Front{type, field, cache.epoch, it->second.kind};
        return true;
    }
    Ref key(PyTuple_Pack(2, type, field));
    if (!key) return false;
    Ref k(PyObject_GetItem(c.kinds, key.get()));
    if (!k) return false;
    const long kind = PyLong_AsLong(k.get());
    if (kind == -1 && PyErr_Occurred()) return false;
    if (kind < kPlain || kind > kPython) {
        PyErr_Format(PyExc_ValueError,
                     "combat apply: kind %ld for %R is not PLAIN..PYTHON",
                     kind, key.get());
        return false;
    }
    KindEntry e;
    e.kind = e.conv = static_cast<int>(kind);
    if (kind == kPython) {
        Ref st(PyObject_GetItem(c.setters, key.get()));
        if (!st) return false;
        if (!PyTuple_Check(st.get()) || PyTuple_GET_SIZE(st.get()) != 2) {
            PyErr_Format(PyExc_TypeError,
                         "combat apply: python_setters[%R] is not "
                         "(setter, value kind)",
                         key.get());
            return false;
        }
        const long conv = PyLong_AsLong(PyTuple_GET_ITEM(st.get(), 1));
        if (conv == -1 && PyErr_Occurred()) return false;
        if (conv != kPlain && conv != kRef) {
            PyErr_Format(PyExc_ValueError,
                         "combat apply: value kind %ld for %R is not "
                         "PLAIN/REF",
                         conv, key.get());
            return false;
        }
        e.conv = static_cast<int>(conv);
        e.setter = PyTuple_GET_ITEM(st.get(), 0);
    }
    // Cached only against the mapping it came from (a nested session may
    // have installed another since this apply began).
    if (cache.kinds == c.kinds) {
        Py_INCREF(type);
        Py_INCREF(field);
        Py_XINCREF(e.setter);
        cache.map.emplace(KindKey{type, field}, e);
    }
    Py_XINCREF(e.setter);
    *out = e;
    return true;
}

// ── walk.obj ─────────────────────────────────────────────────────────────

// weakref.WeakValueDictionary (borrowed from the module, kept alive by it);
// nullptr when it cannot be found (every registry then takes `.get`).
PyTypeObject* weak_value_dict_type() {
    static PyTypeObject* t = [] {
        PyObject* mod = PyImport_ImportModule("weakref");
        PyObject* type =
            mod != nullptr ? PyObject_GetAttrString(mod, "WeakValueDictionary")
                           : nullptr;
        Py_XDECREF(mod);
        if (type == nullptr || !PyType_Check(type)) {
            PyErr_Clear();
            Py_XDECREF(type);
            return static_cast<PyTypeObject*>(nullptr);
        }
        return reinterpret_cast<PyTypeObject*>(type);  // kept: never freed
    }();
    return t;
}

// `registry.get(h)` (a new reference; nullptr with an error set). For an
// exact WeakValueDictionary, its own lines in C -- `wr = self.data[h]`
// (KeyError -> None), `o = wr()` (a dead KeyedRef -> None) -- with no
// Python call. One difference no caller can see: `.get` first commits the
// removals deferred while the dict is being iterated (dead refs whose keys
// it drops); the C read finds those keys too and answers None for them,
// as `.get` would. Anything else -- a plain dict, a subclass, a `data`
// that is not a dict or an entry that is not a weakref -- is asked as the
// reference asks it.
PyObject* registry_get(PyObject* registry, PyObject* h) {
    const Names* n = names();
    if (PyDict_CheckExact(registry)) {
        PyObject* r = PyDict_GetItemWithError(registry, h);
        if (r == nullptr && PyErr_Occurred()) return nullptr;
        return Py_NewRef(r != nullptr ? r : Py_None);
    }
    PyTypeObject* wvd = weak_value_dict_type();
    if (wvd != nullptr && Py_TYPE(registry) == wvd) {
        PyObject* data = PyObject_GetAttr(registry, n->data);  // self.data
        if (data == nullptr) return nullptr;
        if (PyDict_CheckExact(data)) {
            PyObject* wr = PyDict_GetItemWithError(data, h);
            if (wr == nullptr) {
                Py_DECREF(data);
                if (PyErr_Occurred()) return nullptr;
                return Py_NewRef(Py_None);
            }
            if (PyWeakref_CheckRef(wr)) {
                // Borrowed; Py_None when the referent is gone.
                PyObject* o = PyWeakref_GetObject(wr);
                Py_INCREF(o);
                Py_DECREF(data);
                return o;
            }
        }
        Py_DECREF(data);
    }
    return PyObject_CallMethodOneArg(registry, n->get, h);
}

// _K1Walk.live(h) for any object `h`: None for -1 (`*minus_one` set); the
// pinned object; else the registry's, checked by its `_nslot`, then pinned;
// else None (a row freed since). A new reference, or nullptr with an error
// set.
PyObject* walk_live(const Ctx& c, PyObject* h, bool* minus_one) {
    const Names* n = names();
    if (n == nullptr) return nullptr;
    const int none = PyObject_RichCompareBool(h, n->minus_one, Py_EQ);
    if (none < 0) return nullptr;
    *minus_one = none != 0;
    if (none) return Py_NewRef(Py_None);
    PyObject* o = PyDict_GetItemWithError(c.pins, h);  // self.pins.get(h)
    if (o == nullptr && PyErr_Occurred()) return nullptr;
    if (o != nullptr && o != Py_None) return Py_NewRef(o);
    Ref reg(registry_get(c.registry, h));
    if (!reg) return nullptr;
    bool live = reg.get() != Py_None;
    if (live) {
        Ref d(PyObject_GetAttr(reg.get(), n->dict));
        if (!d) return nullptr;
        // Owned: the compare can run Python that mutates the dict.
        Ref slot;
        if (PyDict_Check(d.get())) {
            PyObject* s = PyDict_GetItemWithError(d.get(), n->nslot);
            if (s == nullptr && PyErr_Occurred()) return nullptr;
            slot = Ref(Py_NewRef(s != nullptr ? s : Py_None));
        } else {
            slot = Ref(PyObject_CallMethodObjArgs(d.get(), n->get, n->nslot,
                                                  nullptr));
            if (!slot) return nullptr;
        }
        const int ne = PyObject_RichCompareBool(slot.get(), h, Py_NE);
        if (ne < 0) return nullptr;
        live = !ne;
    }
    if (!live) return Py_NewRef(Py_None);
    if (PyDict_SetItem(c.pins, h, reg.get()) < 0) return nullptr;
    return reg.release();
}

// _K1Walk.obj(h): walk.live(h), but a handle (other than -1) naming no
// pinned or live object raises the reference's RuntimeError. A new
// reference, or nullptr with an error set.
PyObject* walk_obj(const Ctx& c, PyObject* h) {
    bool minus_one = false;
    PyObject* o = walk_live(c, h, &minus_one);
    if (o != Py_None || minus_one) return o;
    Py_DECREF(o);
    Ref msg(PyUnicode_Format(names()->handle_fmt, h));
    if (msg) PyErr_SetObject(PyExc_RuntimeError, msg.get());
    return nullptr;
}

PyObject* walk_obj_int(const Ctx& c, std::int64_t h) {
    if (h == -1) return Py_NewRef(Py_None);
    Ref key(PyLong_FromLongLong(h));
    if (!key) return nullptr;
    return walk_obj(c, key.get());
}

// One log's last handle: consecutive writes on the same handle (a weapon's
// several fields) share one int key, and -- where the pins dict's PEP 509
// version proves it unchanged since (CPython 3.11, as the K0 scan's object
// cache) -- the object walk.obj found: `pins.get(h)` is then that object
// still (pins holds it, so it is alive), exactly what walk.obj answers.
#if PY_VERSION_HEX >= 0x030B0000 && PY_VERSION_HEX < 0x030C0000
constexpr bool kPinsVersion = true;
APPLY_INLINE std::uint64_t pins_version(PyObject* pins) {
    return reinterpret_cast<PyDictObject*>(pins)->ma_version_tag;
}
#else
constexpr bool kPinsVersion = false;
APPLY_INLINE std::uint64_t pins_version(PyObject*) { return 0; }
#endif

struct KeyCache {
    std::int64_t h = -1;
    PyObject* key = nullptr;  // owned
    PyObject* obj = nullptr;  // borrowed from pins (valid at `version`)
    std::uint64_t version = 0;
    KeyCache() = default;
    KeyCache(const KeyCache&) = delete;
    KeyCache& operator=(const KeyCache&) = delete;
    ~KeyCache() { Py_XDECREF(key); }
};

PyObject* walk_obj_keyed(const Ctx& c, std::int64_t h, KeyCache& kc) {
    if (h == -1) return Py_NewRef(Py_None);
    if (kc.key != nullptr && kc.h == h) {
        if (kPinsVersion && kc.obj != nullptr &&
            pins_version(c.pins) == kc.version)
            return Py_NewRef(kc.obj);
    } else {
        PyObject* key = PyLong_FromLongLong(h);
        if (key == nullptr) return nullptr;
        Py_XSETREF(kc.key, key);
        kc.h = h;
    }
    kc.obj = nullptr;
    PyObject* o = walk_obj(c, kc.key);
    // Pinned now (walk.obj pins every object it answers): reusable while
    // the pins dict stays as it is.
    if (o != nullptr && o != Py_None) {
        kc.obj = o;
        kc.version = pins_version(c.pins);
    }
    return o;
}

// ── Values ───────────────────────────────────────────────────────────────

template <class T, class V>
struct is_alternative;
template <class T, class... Ts>
struct is_alternative<T, std::variant<Ts...>>
    : std::bool_constant<(std::is_same_v<T, Ts> || ...)> {};

PyObject* box_scalar(const ApplyScalar& v) {
    return std::visit(
        [](const auto& x) -> PyObject* {
            using T = std::decay_t<decltype(x)>;
            if constexpr (std::is_same_v<T, std::monostate>)
                return Py_NewRef(Py_None);
            else if constexpr (std::is_same_v<T, bool>)
                return PyBool_FromLong(x ? 1 : 0);
            else if constexpr (std::is_same_v<T, std::int64_t>)
                return PyLong_FromLongLong(x);
            else
                return PyFloat_FromDouble(x);
        },
        v);
}

// The value as the Python-encoded log carries it.
template <class V>
PyObject* box(const V& value) {
    if (names() == nullptr) return nullptr;
    return std::visit(
        [](const auto& x) -> PyObject* {
            using T = std::decay_t<decltype(x)>;
            if constexpr (std::is_same_v<T, std::monostate>)
                return Py_NewRef(Py_None);
            else if constexpr (std::is_same_v<T, bool>)
                return PyBool_FromLong(x ? 1 : 0);
            else if constexpr (std::is_same_v<T, std::int64_t>)
                return PyLong_FromLongLong(x);
            else if constexpr (std::is_same_v<T, double>)
                return PyFloat_FromDouble(x);
            else
                return box_scalar(x.value);     // a watcher's value
        },
        value);
}

// `walk.obj(value)` (a REF field).
template <class V>
PyObject* ref_value(const Ctx& c, const V& value) {
    if (const auto* h = std::get_if<std::int64_t>(&value))
        return walk_obj_int(c, *h);
    Ref boxed(box(value));
    if (!boxed) return nullptr;
    return walk_obj(c, boxed.get());
}

// obj.__dict__[field] = value; `dict_out` (when given) keeps the dict.
bool store(PyObject* obj, PyObject* field, PyObject* value,
           Ref* dict_out = nullptr) {
    Ref d(PyObject_GetAttr(obj, names()->dict));
    if (!d || PyObject_SetItem(d.get(), field, value) < 0) return false;
    if (dict_out != nullptr) *dict_out = Ref(d.release());
    return true;
}

// obj.__dict__[field].__dict__["_value"] = value (steals `value`).
bool watcher_store(PyObject* obj, PyObject* field, PyObject* value) {
    const Names* n = names();
    Ref v(value);
    if (!v) return false;
    Ref d(PyObject_GetAttr(obj, n->dict));
    if (!d) return false;
    Ref watcher(PyObject_GetItem(d.get(), field));
    if (!watcher) return false;
    Ref wd(PyObject_GetAttr(watcher.get(), n->dict));
    if (!wd) return false;
    return PyObject_SetItem(wd.get(), n->value, v.get()) == 0;
}

bool apply_watcher(PyObject* obj, PyObject* field, const ApplyWatcher& w) {
    return watcher_store(obj, field, box_scalar(w.value));
}

// The PLAIN store: obj.__dict__[field] = v.
bool store_plain(PyObject* obj, PyObject* field, PyObject* v) {
    return store(obj, field, v);
}

// ── One write: _apply_write ──────────────────────────────────────────────

// `value` stored on `obj` by the kind `k` (kind_of's answer for its type
// and `field`, asked once: its setter reference is taken over).
template <class V>
bool apply_value_as(const Ctx& c, PyObject* obj, PyObject* field,
                    const V& value, const KindEntry& k) {
    Ref setter(k.setter);
    const int conv = k.kind == kPython ? k.conv : k.kind;
    Ref v;
    if (conv == kRef) {
        v = Ref(ref_value(c, value));
    } else {
        v = Ref(box(value));
    }
    if (!v) return false;
    if (k.kind == kPython) {
        Ref r(PyObject_CallFunctionObjArgs(setter.get(), obj, v.get(),
                                           nullptr));
        return static_cast<bool>(r);
    }
    return store_plain(obj, field, v.get());
}

// `value` stored on `obj` (walk.obj(h), resolved) as _apply_write does.
template <class V>
bool apply_value(const Ctx& c, PyObject* obj, PyObject* field,
                 const V& value) {
    // A condition watcher's value (damage.h: WatcherWrite).
    if constexpr (is_alternative<ApplyWatcher, V>::value) {
        if (const auto* w = std::get_if<ApplyWatcher>(&value))
            return apply_watcher(obj, field, *w);
    }
    KindEntry k;                                    // _quiet_setter(...)
    if (!kind_of(c, reinterpret_cast<PyObject*>(Py_TYPE(obj)), field, &k))
        return false;
    return apply_value_as(c, obj, field, value, k);
}

template <class V>
bool apply_one(const Ctx& c, std::int64_t handle, std::string_view name,
               const V& value, KeyCache& kc) {
    if (names() == nullptr) return false;
    PyObject* field = intern_field(name);
    if (field == nullptr) return false;
    Ref obj(walk_obj_keyed(c, handle, kc));         // obj = walk.obj(h)
    if (!obj) return false;
    return apply_value(c, obj.get(), field, value);
}

template <class W>
bool apply_write(const Ctx& c, const W& w, KeyCache& kc) {
    return apply_one(c, w.handle, w.field, w.value, kc);
}

// ── The handled exception ────────────────────────────────────────────────
// Inside a write-apply's `except BaseException as e:` (and the rest
// drain's `except Exception as e2:`) the caught exception is the one being
// handled: a raise there gets it as __context__. HandledAs makes `e` the
// handled exception for its scope, as the bytecode's PUSH_EXC_INFO /
// POP_EXCEPT do,
// through the public 3.11 API (PyErr_Get/SetHandledException). One
// difference from swapping the item's own field: the getter answers the
// TOPMOST handled exception, so when the apply runs inside a generator or
// coroutine whose own item held none while its caller was handling one,
// the restore leaves the caller's exception in the generator's item; it
// shows only if that generator later yields and resumes outside the
// caller's except block.
class HandledAs {
public:
    explicit HandledAs(PyObject* e) : saved_(PyErr_GetHandledException()) {
        PyErr_SetHandledException(e);
    }
    HandledAs(const HandledAs&) = delete;
    HandledAs& operator=(const HandledAs&) = delete;
    ~HandledAs() {
        PyErr_SetHandledException(saved_);
        Py_XDECREF(saved_);
    }

private:
    PyObject* saved_;
};

// The raised exception, normalised, its traceback attached: (type, value,
// traceback), all owned.
struct Raised {
    PyObject* type = nullptr;
    PyObject* value = nullptr;
    PyObject* tb = nullptr;
    Raised() {
        PyErr_Fetch(&type, &value, &tb);
        PyErr_NormalizeException(&type, &value, &tb);
        if (tb != nullptr && value != nullptr)
            PyException_SetTraceback(value, tb);
    }
    Raised(const Raised&) = delete;
    Raised& operator=(const Raised&) = delete;
    ~Raised() {
        Py_XDECREF(type);
        Py_XDECREF(value);
        Py_XDECREF(tb);
    }
    void restore() {
        PyErr_Restore(type, value, tb);
        type = value = tb = nullptr;
    }
};

// The rest of the range after a write raised `exc` (handled meanwhile):
// every write applied, in order; a raise among them propagates, its
// __context__ the first.
template <class W>
bool apply_rest(const Ctx& c, const W* w, size_t from, size_t to,
                std::uint64_t* applied, KeyCache& kc) {
    for (size_t j = from; j < to; ++j) {
        if (!apply_write(c, w[j], kc)) return false;
        ++*applied;
    }
    return true;
}

// writes[from:to], in order (EXCEPTIONS, combat_write_apply.h).
template <class W>
bool apply_log(const Ctx& c, const W* w, size_t from, size_t to,
               std::uint64_t* applied) {
    KeyCache kc;
    for (size_t i = from; i < to; ++i) {
        if (apply_write(c, w[i], kc)) {
            ++*applied;
            continue;
        }
        if (!PyErr_Occurred())
            PyErr_SetString(PyExc_SystemError,
                            "combat apply: a write failed with no error");
        Raised e;
        bool ok;
        {
            HandledAs handling(e.value);
            ok = apply_rest(c, w, i + 1, to, applied, kc);
        }
        if (ok) e.restore();  // re-raise the first; else the rest's own
        return false;
    }
    return true;
}

// ── The Python encoding (combat_apply_log) ───────────────────────────────

bool parse_scalar(PyObject* o, ApplyScalar* out) {
    if (o == Py_None) {
        *out = std::monostate{};
    } else if (PyBool_Check(o)) {
        *out = o == Py_True;
    } else if (PyLong_Check(o)) {
        const long long v = PyLong_AsLongLong(o);
        if (v == -1 && PyErr_Occurred()) return false;
        *out = static_cast<std::int64_t>(v);
    } else if (PyFloat_Check(o)) {
        *out = PyFloat_AS_DOUBLE(o);
    } else {
        PyErr_Format(PyExc_TypeError,
                     "combat_apply_log: cannot encode the value %R", o);
        return false;
    }
    return true;
}

bool parse_int(PyObject* o, std::int64_t* out) {
    if (!PyLong_Check(o) || PyBool_Check(o)) {
        PyErr_Format(PyExc_TypeError, "combat_apply_log: %R is not an int",
                     o);
        return false;
    }
    const long long v = PyLong_AsLongLong(o);
    if (v == -1 && PyErr_Occurred()) return false;
    *out = static_cast<std::int64_t>(v);
    return true;
}

bool tagged(PyObject* t, const char* tag, Py_ssize_t size) {
    if (PyTuple_GET_SIZE(t) != size) return false;
    PyObject* first = PyTuple_GET_ITEM(t, 0);
    return PyUnicode_Check(first) &&
           PyUnicode_CompareWithASCIIString(first, tag) == 0;
}

bool parse_value(PyObject* o, ApplyValue* out) {
    if (PyTuple_Check(o)) {
        if (tagged(o, "watcher", 2)) {
            ApplyWatcher w;
            if (!parse_scalar(PyTuple_GET_ITEM(o, 1), &w.value)) return false;
            *out = w;
            return true;
        }
        PyErr_Format(PyExc_TypeError,
                     "combat_apply_log: unknown tagged value %R", o);
        return false;
    }
    ApplyScalar s;
    if (!parse_scalar(o, &s)) return false;
    std::visit([out](const auto& x) { *out = x; }, s);
    return true;
}

}  // namespace

PyObject* registry_lookup(PyObject* registry, PyObject* h) {
    return registry_get(registry, h);
}

// ── WriteApplier ─────────────────────────────────────────────────────────

void WriteApplier::forget_kinds() { reset_kind_cache(Py_None); }

PyObject* WriteApplier::set_context(PyObject* ctx) {
    PyObject* next = nullptr;
    if (ctx != Py_None) {
        if (!PyTuple_Check(ctx) || PyTuple_GET_SIZE(ctx) != 5) {
            PyErr_SetString(PyExc_TypeError,
                            "combat_set_applier: (pins, registry, walk, "
                            "kinds, python_setters) or None");
            return nullptr;
        }
        if (!PyDict_CheckExact(PyTuple_GET_ITEM(ctx, 0))) {
            PyErr_SetString(PyExc_TypeError,
                            "combat_set_applier: pins must be a dict");
            return nullptr;
        }
        if (names() == nullptr) return nullptr;
        next = Py_NewRef(ctx);
        PyObject* kinds = PyTuple_GET_ITEM(ctx, 3);
        if (kind_cache().kinds != kinds) reset_kind_cache(kinds);
    }
    PyObject* prev = ctx_;
    ctx_ = next;
    return prev != nullptr ? prev : Py_NewRef(Py_None);
}

template <class W>
bool WriteApplier::apply_range(const W* w, size_t size, size_t from,
                               size_t to) {
    if (ctx_ == nullptr) {
        PyErr_SetString(PyExc_RuntimeError,
                        "combat apply: no applier context "
                        "(combat_set_applier)");
        return false;
    }
    to = std::min(to, size);
    if (from >= to) return true;
    // Held for the apply: Python run inside may install another context.
    Ref ctx(Py_NewRef(ctx_));
    return apply_log(unpack(ctx.get()), w, from, to, &applied_);
}

PyObject* WriteApplier::live(std::int64_t h) {
    if (ctx_ == nullptr) {
        PyErr_SetString(PyExc_RuntimeError,
                        "combat apply: no applier context "
                        "(combat_set_applier)");
        return nullptr;
    }
    Ref ctx(Py_NewRef(ctx_));
    Ref key(PyLong_FromLongLong(h));
    if (!key) return nullptr;
    bool minus_one = false;
    return walk_live(unpack(ctx.get()), key.get(), &minus_one);
}

bool WriteApplier::apply(const std::vector<ApplyWrite>& w, size_t from,
                         size_t to) {
    return apply_range(w.data(), w.size(), from, to);
}

bool WriteApplier::parse_log(PyObject* log, std::vector<ApplyWrite>* out) {
    Ref seq(PySequence_Fast(log, "combat_apply_log: a list of writes"));
    if (!seq) return false;
    const Py_ssize_t n = PySequence_Fast_GET_SIZE(seq.get());
    out->clear();
    out->reserve(static_cast<size_t>(n));
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* item = PySequence_Fast_GET_ITEM(seq.get(), i);
        if (!PyTuple_Check(item) || PyTuple_GET_SIZE(item) != 3) {
            PyErr_Format(PyExc_TypeError,
                         "combat_apply_log: %R is not (handle, field, "
                         "value)",
                         item);
            return false;
        }
        ApplyWrite w;
        PyObject* field = PyTuple_GET_ITEM(item, 1);
        if (!parse_int(PyTuple_GET_ITEM(item, 0), &w.handle)) return false;
        if (!PyUnicode_Check(field)) {
            PyErr_Format(PyExc_TypeError,
                         "combat_apply_log: field %R is not a str", field);
            return false;
        }
        Py_ssize_t len = 0;
        const char* s = PyUnicode_AsUTF8AndSize(field, &len);
        if (s == nullptr) return false;
        w.field = pooled_name(s, static_cast<size_t>(len));
        if (!parse_value(PyTuple_GET_ITEM(item, 2), &w.value)) return false;
        out->push_back(std::move(w));
    }
    return true;
}

}  // namespace dauntless::host
