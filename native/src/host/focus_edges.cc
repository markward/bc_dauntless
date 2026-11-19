// native/src/host/focus_edges.cc -- see focus_edges.h.
#include "focus_edges.h"

#include <vector>

#include "condition_edges.h"
#include "dauntless/combat/mirror.h"
#include "instance_dict.h"  // k1_built_dict

namespace dauntless::host::focus_edges {
namespace {

namespace cb = dauntless::combat;
namespace ce = condition_edges;

// ain_isa bits (native_combat._ain_isa: bit k-1 for handler kind k):
// PlainAI (kind 1), PreprocessingAI (kind 6).
constexpr std::int64_t kIsaPlain = std::int64_t{1} << 0;
constexpr std::int64_t kIsaPreprocessing = std::int64_t{1} << 5;
constexpr std::int64_t kMethodNone = 0;  // native_combat.METHOD_NONE

struct Names {
    PyObject* script_instance;
    PyObject* script_instance_keep;
    PyObject* preprocessing_instance;
    PyObject* preprocessing_instance_keep;
    PyObject* getattr;
    PyObject* got_focus;
    PyObject* lost_focus;
};

const Names* names() {
    static const Names* g = nullptr;
    if (g != nullptr) return g;
    auto* n = new Names{
        PyUnicode_InternFromString("_script_instance"),
        PyUnicode_InternFromString("_script_instance_keep"),
        PyUnicode_InternFromString("_preprocessing_instance"),
        PyUnicode_InternFromString("_preprocessing_instance_keep"),
        PyUnicode_InternFromString("__getattr__"),
        PyUnicode_InternFromString("GotFocus"),
        PyUnicode_InternFromString("LostFocus"),
    };
    PyObject* const* all = &n->script_instance;
    for (std::size_t i = 0; i < sizeof(Names) / sizeof(PyObject*); ++i) {
        if (all[i] == nullptr) {
            PyErr_Clear();
            return nullptr;  // leaked: interning failed (out of memory)
        }
    }
    g = n;
    return n;
}

// THE CAPTURES: slots by token, the free ones reused (never freed).
std::vector<PyObject*>* g_slots = nullptr;
std::vector<std::int64_t>* g_free = nullptr;
std::size_t g_live = 0;

// `o`'s pre-built instance dict's `key`, borrowed, or nullptr (no error).
PyObject* dict_item(PyObject* o, PyObject* key) {
    PyObject* d = k1_built_dict(o);
    if (d == nullptr) return nullptr;
    PyObject* v = PyDict_GetItemWithError(d, key);  // str key: no Python
    if (v == nullptr) PyErr_Clear();
    return v;
}

}  // namespace

int verdict_state(std::int64_t h, bool on) {
    const Names* n = names();
    if (n == nullptr) return ce::kStale;
    const cb::AiNodeRow* r = cb::mirror().ai_node(h);
    PyObject* o = r != nullptr ? ce::row_object(h) : nullptr;
    if (o == nullptr) return ce::kStale;
    const bool plain = (r->ain_isa & kIsaPlain) != 0;
    const bool pre = (r->ain_isa & kIsaPreprocessing) != 0;
    if (!plain && !pre) return ce::kStale;  // the core never trusts such a row
    PyTypeObject* t = Py_TYPE(o);
    if (!ce::getattribute_is_objects(t)) return ce::kOverride;
    // script_inst = <the owned field> or __dict__.get("_script_instance")
    if (!plain && ce::own_dict_has(o, n->script_instance)) return ce::kOverride;
    const bool script = plain && r->ain_script_inst_set != 0;
    // return getattr(node, "_preprocessing_instance", None): only the owned
    // field may answer
    if (!script && !pre &&
        (ce::class_attr(t, n->preprocessing_instance) != nullptr ||
         ce::class_attr(t, n->getattr) != nullptr ||
         ce::own_dict_has(o, n->preprocessing_instance)))
        return ce::kOverride;
    // the instance as the row names it: set, its keep unreadable -> the
    // Python path (the queue's capture and a departure alike: B2 review N-2)
    PyObject* inst = nullptr;
    if (script) inst = dict_item(o, n->script_instance_keep);
    else if (pre && r->ain_pre_inst_set != 0) inst = dict_item(o, n->preprocessing_instance_keep);
    else return ce::kCurrent;  // no instance
    if (inst == nullptr) return ce::kOverride;
    if (on) return ce::kCurrent;
    // a departure: the LostFocus flag of that instance
    if (r->ain_focus_lost != kMethodNone) return ce::kCurrent;
    return ce::instance_method_state(inst, n->lost_focus);
}

std::int64_t capture_put(PyObject* o) {
    try {
        if (g_slots == nullptr) g_slots = new std::vector<PyObject*>();
        if (g_free == nullptr) g_free = new std::vector<std::int64_t>();
        // the free list can hold every slot: a release never allocates
        // (B2 review N-6; release_pin runs inside a release)
        g_free->reserve(g_slots->size() + 1);
        std::int64_t t;
        if (!g_free->empty()) {
            t = g_free->back();
            g_free->pop_back();
        } else {
            g_slots->push_back(nullptr);
            t = static_cast<std::int64_t>(g_slots->size()) - 1;
        }
        (*g_slots)[static_cast<std::size_t>(t)] = Py_NewRef(o);
        ++g_live;
        return t;
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return -1;
    }
}

PyObject* capture_get(std::int64_t t) {
    if (g_slots == nullptr || t < 0 || static_cast<std::size_t>(t) >= g_slots->size())
        return nullptr;
    return (*g_slots)[static_cast<std::size_t>(t)];
}

namespace {

// Slot `t` emptied, its reference handed back (nullptr: none held).
PyObject* take(std::int64_t t) {
    PyObject* o = capture_get(t);
    if (o == nullptr) return nullptr;
    (*g_slots)[static_cast<std::size_t>(t)] = nullptr;
    g_free->push_back(t);  // reserved by capture_put: never allocates
    --g_live;
    return o;
}

}  // namespace

bool capture_release_quiet(std::int64_t t) {
    PyObject* o = capture_get(t);
    if (o == nullptr) return true;
    if (Py_REFCNT(o) <= 1) return false;
    Py_DECREF(take(t));  // another reference holds it: no finaliser runs
    return true;
}

void capture_release(std::int64_t t) { Py_XDECREF(take(t)); }

bool capture_has_no_hook(std::int64_t t, bool got) {
    const Names* n = names();
    PyObject* inst = capture_get(t);
    if (n == nullptr || inst == nullptr) return false;
    return ce::instance_method_state(inst, got ? n->got_focus : n->lost_focus) == ce::kCurrent;
}

std::size_t capture_count() { return g_live; }

namespace {

PyObject* capture_count_py(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "aitree_focus_capture_count()");
        return nullptr;
    }
    return PyLong_FromSize_t(g_live);
}

PyMethodDef kDefs[] = {
    {"aitree_focus_capture_count", reinterpret_cast<PyCFunction>(
         reinterpret_cast<void (*)(void)>(&capture_count_py)), METH_FASTCALL,
     "aitree_focus_capture_count(): the focus captures held now (the pending "
     "GotFocus instances; Stage 9+10 Task B2; tests)."},
};

}  // namespace

int install(PyObject* module) {
    PyObject* modname = PyModule_GetNameObject(module);
    if (modname == nullptr) return -1;
    for (PyMethodDef& def : kDefs) {
        PyObject* fn = PyCFunction_NewEx(&def, nullptr, modname);
        if (fn == nullptr || PyModule_AddObject(module, def.ml_name, fn) < 0) {
            Py_XDECREF(fn);
            Py_DECREF(modname);
            return -1;
        }
    }
    Py_DECREF(modname);
    return 0;
}

}  // namespace dauntless::host::focus_edges
