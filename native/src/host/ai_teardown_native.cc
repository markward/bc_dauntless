// native/src/host/ai_teardown_native.cc -- the AI tree release
// (ai_teardown_native.h): the deleted engine/appc/ai_teardown.py silence,
// release_tree with its helpers, and tear_down.
#include "ai_teardown_native.h"

#include <cstdint>
#include <unordered_set>
#include <vector>

#include "ai_native_objects.h"
#include "callout.h"
#include "cxx_errors.h"
#include "event_bus.h"
#include "method_table.h"
#include "native_base.h"
#include "ships_native.h"
#include "store_offmain.h"

namespace dauntless::host::ai_teardown {

namespace {

namespace mt = dauntless::host::method_table;

// An owned reference.
class Ref {
public:
    Ref() = default;
    explicit Ref(PyObject* p) : p_(p) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    ~Ref() { Py_XDECREF(p_); }
    PyObject* get() const { return p_; }
    explicit operator bool() const { return p_ != nullptr; }
    void reset(PyObject* p) {
        PyObject* old = p_;
        p_ = p;
        Py_XDECREF(old);
    }

private:
    PyObject* p_ = nullptr;
};

// `module.attr`, NEW, or nullptr: read at each call (callout.h; no import
// machinery on a sys.modules hit).
using callout::mod_attr;

// `getattr(obj, name, None)` (only AttributeError caught): NEW, or nullptr.
PyObject* getattr_or_none(PyObject* obj, PyObject* name) {
    PyObject* v = PyObject_GetAttr(obj, name);
    if (v != nullptr || !PyErr_ExceptionMatches(PyExc_AttributeError)) return v;
    PyErr_Clear();
    return Py_NewRef(Py_None);
}

// `obj.<name>(*args)` as native code calls it (THE RULE, method_table.h):
// NEW, or nullptr.
PyObject* ncall(PyObject* obj, const char* name, std::initializer_list<PyObject*> args) {
    Ref pyname(PyUnicode_InternFromString(name));
    if (!pyname) return nullptr;
    return mt::call_native(obj, name, pyname.get(), args.begin(),
                           static_cast<Py_ssize_t>(args.size()));
}

PyObject* dunder_dict() {
    static PyObject* const s = PyUnicode_InternFromString("__dict__");
    return s;
}

// The deleted body's frame: its sets (ids: no reference held, as Python's
// id() sets) and the locals that hold objects, released in its slot order
// (ai_teardown_native.h FREE ORDER).
struct Frame {
    std::unordered_set<PyObject*> owner_ids;
    std::unordered_set<PyObject*> owner_dicts;
    std::vector<PyObject*> wrappers;  // owned, insertion order
    std::unordered_set<PyObject*> wrapper_ids;
    Ref o, v, w, proc, resolve;

    Frame() = default;
    Frame(const Frame&) = delete;
    Frame& operator=(const Frame&) = delete;
    ~Frame() {
        o.reset(nullptr);
        v.reset(nullptr);
        w.reset(nullptr);
        proc.reset(nullptr);
        resolve.reset(nullptr);
        for (PyObject* x : wrappers) Py_DECREF(x);
    }

    // (may throw std::bad_alloc: the reference is taken only once both
    // containers hold the wrapper, so a throw leaks none)
    void add_wrapper(PyObject* x) {
        if (!wrapper_ids.insert(x).second) return;
        wrappers.push_back(x);
        Py_INCREF(x);
    }
};

// `owned(py)`: 1 / 0 / -1.
int owned(const Frame& f, PyObject* py) {
    if (py == Py_None) return 0;
    if (f.owner_ids.count(py) != 0) return 1;
    Ref d(getattr_or_none(py, dunder_dict()));
    if (!d) return -1;
    return d.get() != Py_None && f.owner_dicts.count(d.get()) != 0 ? 1 : 0;
}

int teardown_body(Frame& f, PyObject* w);

// The deleted closure `teardown(w, _method)`: 1 drop / 0 keep / -1. A C
// callback event_bus's C filter calls: a C++ exception never unwinds
// through the filter (cxx_errors.h; OVR-1 fix round 1 F2) -- it is a -1
// with its Python error, so the filter keeps that list as it was.
int teardown(void* ctx, PyObject* w, PyObject* /*method*/) {
    try {
        cxx_errors::fault_point("ai_teardown.teardown");
        return teardown_body(*static_cast<Frame*>(ctx), w);
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

int teardown_body(Frame& f, PyObject* w) {
    if (f.wrapper_ids.count(w) != 0) return 1;
    // A TGPythonInstanceWrapper's owner is the stock body's, as the bus
    // reads it (event_bus.h stock_py_wrapper; T20 slice 20-Xa, 20-L review
    // X m5): a subclass's override is never asked. Anything else (a duck)
    // by `type(w).GetPyWrapper`, as before. The Python twin is
    // engine/core/mission_change.py _mission_scoped.
    PyObject* stock = nullptr;
    const int is_wrapper = event_bus::stock_py_wrapper(w, &stock);
    if (is_wrapper < 0) return -1;
    Ref py(stock);
    if (is_wrapper == 0) {
        static PyObject* const get_name = PyUnicode_InternFromString("GetPyWrapper");
        Ref get(getattr_or_none(reinterpret_cast<PyObject*>(Py_TYPE(w)), get_name));
        if (!get) return -1;
        if (get.get() == Py_None) return 0;
        py.reset(PyObject_CallOneArg(get.get(), w));
        if (!py) return -1;
    }
    const int is = owned(f, py.get());
    if (is <= 0) return is;
    f.add_wrapper(w);
    return 1;
}

int silence_body(PyObject* owners, Frame& f) {
    Ref app(PyImport_ImportModule("App"));
    if (!app) return -1;
    Ref wrapper_cls(mod_attr("engine.appc.events", "TGPythonInstanceWrapper"));
    if (!wrapper_cls) return -1;
    Ref manager(mod_attr("engine.appc.time_slice", "g_kAIManager"));
    if (!manager) return -1;

    // owner_ids, then owner_dicts (each a pass over the owners).
    {
        Ref it(PyObject_GetIter(owners));
        if (!it) return -1;
        while (PyObject* x = PyIter_Next(it.get())) {
            Ref held(x);  // the owners hold it (released even on a throw)
            f.owner_ids.insert(x);
        }
        if (PyErr_Occurred()) return -1;
    }
    {
        Ref it(PyObject_GetIter(owners));
        if (!it) return -1;
        while (PyObject* x = PyIter_Next(it.get())) {
            Ref o(x);
            Ref d(getattr_or_none(o.get(), dunder_dict()));
            if (!d) return -1;
            if (d.get() != Py_None) f.owner_dicts.insert(d.get());
        }
        if (PyErr_Occurred()) return -1;
    }
    // The wrappers the owners keep: `for o in owners: for v in
    // list(getattr(o, "__dict__", {}).values())`.
    {
        Ref it(PyObject_GetIter(owners));
        if (!it) return -1;
        while (PyObject* x = PyIter_Next(it.get())) {
            f.o.reset(x);
            Ref d(getattr_or_none(f.o.get(), dunder_dict()));
            if (!d) return -1;
            if (d.get() == Py_None) d.reset(PyDict_New());
            if (!d) return -1;
            static PyObject* const values = PyUnicode_InternFromString("values");
            Ref view(PyObject_CallMethodNoArgs(d.get(), values));
            if (!view) return -1;
            Ref vals(PySequence_List(view.get()));
            if (!vals) return -1;
            for (Py_ssize_t i = 0; i < PyList_GET_SIZE(vals.get()); ++i) {
                f.v.reset(Py_NewRef(PyList_GET_ITEM(vals.get(), i)));
                const int is = PyObject_IsInstance(f.v.get(), wrapper_cls.get());
                if (is < 0) return -1;
                if (is) f.add_wrapper(f.v.get());
            }
        }
        if (PyErr_Occurred()) return -1;
    }
    // In place: a dispatch in progress iterates a snapshot (the C filter;
    // THE RULE: never a patch of RemoveBroadcastHandlersIf).
    {
        Ref events(PyObject_GetAttrString(app.get(), "g_kEventManager"));
        if (!events) return -1;
        if (dauntless::host::event_bus::remove_broadcast_methods_if(events.get(), &teardown, &f) <
            0)
            return -1;
    }
    // Events addressed to the wrapper (an AI timer's) now reach nobody.
    for (std::size_t i = 0; i < f.wrappers.size(); ++i) {
        f.w.reset(Py_NewRef(f.wrappers[i]));
        Ref r(ncall(f.w.get(), "SetPyWrapper", {Py_None}));
        if (!r) return -1;
    }
    {
        Ref live(ncall(manager.get(), "_live", {}));
        if (!live) return -1;
        Ref it(PyObject_GetIter(live.get()));
        if (!it) return -1;
        static PyObject* const resolve_name = PyUnicode_InternFromString("_resolve_instance");
        while (PyObject* x = PyIter_Next(it.get())) {
            f.proc.reset(x);
            f.resolve.reset(getattr_or_none(f.proc.get(), resolve_name));
            if (!f.resolve) return -1;
            if (f.resolve.get() == Py_None) continue;
            Ref inst(PyObject_CallNoArgs(f.resolve.get()));
            if (!inst) return -1;
            const int is = owned(f, inst.get());
            if (is < 0) return -1;
            if (is) {
                Ref r(ncall(manager.get(), "Remove", {f.proc.get()}));
                if (!r) return -1;
            }
        }
        if (PyErr_Occurred()) return -1;
    }  // the snapshot released here, after its loop
    return 0;
}


// ── release_tree ────────────────────────────────────────────────────────────

using Ids = std::unordered_set<PyObject*>;

PyObject* intern(const char* s) { return PyUnicode_InternFromString(s); }

// `getattr(obj, name, ())` (only AttributeError caught): NEW, or nullptr.
PyObject* getattr_or_empty(PyObject* obj, PyObject* name) {
    PyObject* v = PyObject_GetAttr(obj, name);
    if (v != nullptr || !PyErr_ExceptionMatches(PyExc_AttributeError)) return v;
    PyErr_Clear();
    return PyTuple_New(0);
}

// The engine.appc.ai classes the deleted body imported (`from
// engine.appc.ai import ...`, read at each call).
struct Classes {
    Ref ai_node, plain, pre, conditional, tgcondition, cec, list_or_tuple;

    int load() {
        Ref m(PyImport_ImportModule("engine.appc.ai"));
        if (!m) return -1;
        ai_node.reset(PyObject_GetAttrString(m.get(), "ArtificialIntelligence"));
        if (!ai_node) return -1;
        plain.reset(PyObject_GetAttrString(m.get(), "PlainAI"));
        if (!plain) return -1;
        pre.reset(PyObject_GetAttrString(m.get(), "PreprocessingAI"));
        if (!pre) return -1;
        conditional.reset(PyObject_GetAttrString(m.get(), "ConditionalAI"));
        if (!conditional) return -1;
        tgcondition.reset(PyObject_GetAttrString(m.get(), "TGCondition"));
        if (!tgcondition) return -1;
        cec.reset(PyObject_GetAttrString(m.get(), "ConditionEventCreator"));
        if (!cec) return -1;
        list_or_tuple.reset(PyTuple_Pack(2, reinterpret_cast<PyObject*>(&PyList_Type),
                                         reinterpret_cast<PyObject*>(&PyTuple_Type)));
        return list_or_tuple ? 0 : -1;
    }
};

// The deleted `_nodes_of(root)`: list(root.GetAllAIsInTree()) (the C
// method), an Exception -> [root]. NEW list, or nullptr.
PyObject* nodes_of(PyObject* root) {
    {
        Ref tree(ncall(root, "GetAllAIsInTree", {}));
        if (tree) {
            PyObject* out = PySequence_List(tree.get());
            if (out != nullptr) return out;
        }
    }
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return nullptr;
    PyErr_Clear();
    return Py_BuildValue("[O]", root);
}

// The deleted `_reachable(spare)` into `out`: the ids of every node under
// `spare` and of their script / preprocessing instances. 0 / -1.
int reachable(PyObject* spare, Ids& out) {
    static PyObject* const script = intern("_script_instance");
    static PyObject* const pre = intern("_preprocessing_instance");
    Ref nodes(nodes_of(spare));
    if (!nodes) return -1;
    Ref node;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(nodes.get()); ++i) {
        node.reset(Py_NewRef(PyList_GET_ITEM(nodes.get(), i)));
        out.insert(node.get());
        Ref d(getattr_or_none(node.get(), dunder_dict()));
        if (!d) return -1;
        if (d.get() == Py_None) continue;
        Ref a(getattr_or_none(node.get(), script));
        if (!a) return -1;
        Ref b(getattr_or_none(node.get(), pre));
        if (!b) return -1;
        for (PyObject* inst : {a.get(), b.get()})
            if (inst != Py_None) out.insert(inst);
    }
    return 0;
}

// The deleted `_condition_instance(cond)`: None for an object with no
// __dict__, else `getattr(cond, "_instance", None)`. NEW, or nullptr.
PyObject* condition_instance(PyObject* cond) {
    static PyObject* const instance = intern("_instance");
    Ref d(getattr_or_none(cond, dunder_dict()));
    if (!d) return nullptr;
    if (d.get() == Py_None) return Py_NewRef(Py_None);
    return getattr_or_none(cond, instance);
}

// The deleted `_watched_outside(cond, *released)`: whether a live handler
// of `cond` is in none of the released id collections (`creators` may be
// null). No handler list counts as watched. 1 / 0 / -1.
int watched_outside(PyObject* cond, const Ids& in_tree, const Ids* creators) {
    Ref live(dauntless::host::ai_objects::condition_live_handlers(cond));
    if (!live) return -1;
    if (live.get() == Py_None) return 1;
    Ref it(PyObject_GetIter(live.get()));
    if (!it) return -1;
    while (PyObject* x = PyIter_Next(it.get())) {
        Ref h(x);
        if (in_tree.count(h.get()) == 0 && (creators == nullptr || creators->count(h.get()) == 0))
            return 1;
    }
    return PyErr_Occurred() ? -1 : 0;
}

// `o`'s REAL type is `cls` or a subclass (PyObject_TypeCheck: no Python
// runs, a `__class__` claim or a metaclass __instancecheck__ is not asked).
bool real_instance(PyObject* o, const Ref& cls) {
    return PyType_Check(cls.get()) &&
           PyObject_TypeCheck(o, reinterpret_cast<PyTypeObject*>(cls.get()));
}

// The deleted `_release_condition(cond)`: a native condition's record, any
// other object's `_instance` attribute set to None. 0 / -1.
int release_condition(PyObject* cond, const Classes& cls) {
    static PyObject* const instance = intern("_instance");
    // By the REAL type (F3; checkpoint A sweep A9d): condition_release
    // reads the condition's record. Never isinstance (a `__class__` claim).
    const bool is = real_instance(cond, cls.tgcondition);
    if (is && dauntless::host::native_base::handle_of(cond) >= 0)
        return dauntless::host::ai_objects::condition_release(cond);
    return PyObject_SetAttr(cond, instance, Py_None);
}

// The deleted `_event_creators_of(inst)`: the ConditionEventCreators `inst`
// holds in an attribute, directly or in a list or tuple. NEW list, or
// nullptr.
PyObject* event_creators_of(PyObject* inst, const Classes& cls) {
    static PyObject* const values = intern("values");
    Ref d(getattr_or_none(inst, dunder_dict()));
    if (!d) return nullptr;
    const int any = PyObject_IsTrue(d.get());
    if (any < 0) return nullptr;
    if (!any) return PyList_New(0);
    Ref out(PyList_New(0));
    if (!out) return nullptr;
    Ref view(PyObject_CallMethodNoArgs(d.get(), values));
    if (!view) return nullptr;
    Ref vals(PySequence_List(view.get()));
    if (!vals) return nullptr;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(vals.get()); ++i) {
        PyObject* v = PyList_GET_ITEM(vals.get(), i);
        const int is = PyObject_IsInstance(v, cls.cec.get());
        if (is < 0) return nullptr;
        if (is) {
            if (PyList_Append(out.get(), v) < 0) return nullptr;
            continue;
        }
        const int seq = PyObject_IsInstance(v, cls.list_or_tuple.get());
        if (seq < 0) return nullptr;
        if (!seq) continue;
        Ref it(PyObject_GetIter(v));
        if (!it) return nullptr;
        while (PyObject* x = PyIter_Next(it.get())) {
            Ref c(x);
            const int ok = PyObject_IsInstance(c.get(), cls.cec.get());
            if (ok < 0 || (ok && PyList_Append(out.get(), c.get()) < 0)) return nullptr;
        }
        if (PyErr_Occurred()) return nullptr;
    }
    return Py_NewRef(out.get());
}

// The deleted `_release_event_creator_children(owners, in_tree)`: the
// conditions a released instance watches only through its own
// ConditionEventCreator, appended to `owners` (a list) and released, pass
// by pass. Its frame's locals released at the return in slot order
// (creators, in insertion order; then inst, c, creator, cond). 0 / -1.
int release_event_creator_children(PyObject* owners, const Ids& in_tree, const Classes& cls) {
    static PyObject* const conditions = intern("_conditions");
    struct Frame {
        std::vector<PyObject*> creators;  // owned, insertion order
        Ids creator_ids;
        Ref inst, c, creator, cond;
        Frame() = default;
        Frame(const Frame&) = delete;
        Frame& operator=(const Frame&) = delete;
        ~Frame() {
            for (PyObject* x : creators) Py_DECREF(x);
            inst.reset(nullptr);
            c.reset(nullptr);
            creator.reset(nullptr);
            cond.reset(nullptr);
        }
    } f;
    Py_ssize_t scanned = 0;
    while (scanned < PyList_GET_SIZE(owners)) {
        {
            Ref slice(PyList_GetSlice(owners, scanned, PyList_GET_SIZE(owners)));
            if (!slice) return -1;
            for (Py_ssize_t i = 0; i < PyList_GET_SIZE(slice.get()); ++i) {
                f.inst.reset(Py_NewRef(PyList_GET_ITEM(slice.get(), i)));
                Ref found(event_creators_of(f.inst.get(), cls));
                if (!found) return -1;
                for (Py_ssize_t j = 0; j < PyList_GET_SIZE(found.get()); ++j) {
                    f.c.reset(Py_NewRef(PyList_GET_ITEM(found.get(), j)));
                    if (f.creator_ids.insert(f.c.get()).second) {
                        f.creators.push_back(f.c.get());  // may throw: no ref yet
                        Py_INCREF(f.c.get());
                    }
                }
            }
        }
        scanned = PyList_GET_SIZE(owners);
        // Each child is decided against every released creator known so
        // far; what that releases is scanned on the next pass.
        const std::vector<PyObject*> snapshot = f.creators;  // f holds them
        for (PyObject* cr : snapshot) {
            f.creator.reset(Py_NewRef(cr));
            Ref held(getattr_or_empty(f.creator.get(), conditions));
            if (!held) return -1;
            Ref conds(PySequence_List(held.get()));
            if (!conds) return -1;
            for (Py_ssize_t i = 0; i < PyList_GET_SIZE(conds.get()); ++i) {
                f.cond.reset(Py_NewRef(PyList_GET_ITEM(conds.get(), i)));
                f.inst.reset(condition_instance(f.cond.get()));
                if (!f.inst) return -1;
                if (f.inst.get() == Py_None) continue;
                const int out = watched_outside(f.cond.get(), in_tree, &f.creator_ids);
                if (out < 0) return -1;
                if (out) continue;
                if (PyList_Append(owners, f.inst.get()) < 0) return -1;
                if (release_condition(f.cond.get(), cls) < 0) return -1;
            }
        }
    }
    return 0;
}

// release_tree's frame: the locals that hold objects, released in the
// deleted body's slot order at the return (ai_teardown_native.h FREE
// ORDER); `keep` and `in_tree` are id sets (no reference held).
struct ReleaseFrame {
    Ref nodes, owners, node, d, inst, cond, remove;
    Ids keep, in_tree;

    ReleaseFrame() = default;
    ReleaseFrame(const ReleaseFrame&) = delete;
    ReleaseFrame& operator=(const ReleaseFrame&) = delete;
    ~ReleaseFrame() {
        nodes.reset(nullptr);
        owners.reset(nullptr);
        node.reset(nullptr);
        d.reset(nullptr);
        inst.reset(nullptr);
        cond.reset(nullptr);
        remove.reset(nullptr);
    }
};

// The deleted `_conditions_of(node)` as a list() snapshot: a
// ConditionalAI's C GetConditions, any other node's `_conditions`
// attribute, else none. NEW list, or nullptr.
PyObject* conditions_of(PyObject* node, const Classes& cls) {
    static PyObject* const conditions = intern("_conditions");
    const int is = PyObject_IsInstance(node, cls.conditional.get());
    if (is < 0) return nullptr;
    Ref held(is ? ncall(node, "GetConditions", {}) : getattr_or_empty(node, conditions));
    if (!held) return nullptr;
    return PySequence_List(held.get());
}

// `cond.RemoveHandler(node)` as native code calls it: the C method of the
// first App class of cond's MRO that declares it; an object with none
// asked by attribute (`getattr(cond, "RemoveHandler", None)`, called when
// present). `remove` keeps what the deleted local held (the bound method,
// so its condition). 0 / -1.
int remove_handler(PyObject* cond, PyObject* node, Ref& remove) {
    namespace mtn = dauntless::host::method_table;
    static PyObject* const name = intern("RemoveHandler");
    if (const mtn::Entry* e = mtn::resolve_fixed(cond, "RemoveHandler")) {
        remove.reset(Py_NewRef(cond));
        Ref r(mtn::call_fixed(*e, cond, &node, 1));
        return r ? 0 : -1;
    }
    remove.reset(getattr_or_none(cond, name));
    if (!remove) return -1;
    if (remove.get() == Py_None) return 0;
    Ref r(PyObject_CallOneArg(remove.get(), node));
    return r ? 0 : -1;
}

int release_tree_body(PyObject* root, PyObject* spare, ReleaseFrame& f) {
    static PyObject* const script_key = intern("_script_instance");
    static PyObject* const pre_key = intern("_preprocessing_instance");
    Classes cls;
    if (cls.load() < 0) return -1;
    f.nodes.reset(nodes_of(root));
    if (!f.nodes) return -1;
    if (spare != Py_None) {
        if (reachable(spare, f.keep) < 0) return -1;
        Ref kept(PyList_New(0));
        if (!kept) return -1;
        for (Py_ssize_t i = 0; i < PyList_GET_SIZE(f.nodes.get()); ++i) {
            PyObject* n = PyList_GET_ITEM(f.nodes.get(), i);
            if (f.keep.count(n) == 0 && PyList_Append(kept.get(), n) < 0) return -1;
        }
        f.nodes.reset(Py_NewRef(kept.get()));
    }
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(f.nodes.get()); ++i)
        f.in_tree.insert(PyList_GET_ITEM(f.nodes.get(), i));
    f.owners.reset(PyList_New(0));
    if (!f.owners) return -1;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(f.nodes.get()); ++i) {
        f.node.reset(Py_NewRef(PyList_GET_ITEM(f.nodes.get(), i)));
        PyObject* const node = f.node.get();
        f.d.reset(getattr_or_none(node, dunder_dict()));
        if (!f.d) return -1;
        if (f.d.get() == Py_None) continue;
        // The node's slots (ai_native_objects.h THE SLOTS): read as
        // attributes, released by the node's record (node_release), which
        // also drops the two native memos the walk keeps an object alive
        // for (each holds the node back through pCodeAI).
        bool release_script = false, release_pre = false;
        for (PyObject* key : {script_key, pre_key}) {
            f.inst.reset(getattr_or_none(node, key));
            if (!f.inst) return -1;
            if (f.inst.get() != Py_None && f.keep.count(f.inst.get()) == 0) {
                if (PyList_Append(f.owners.get(), f.inst.get()) < 0) return -1;
                (key == script_key ? release_script : release_pre) = true;
            }
        }
        // A native node by its REAL type (F3; checkpoint A sweep A9d):
        // node_release reads its record, and which members that record
        // has is its real class's. Never isinstance (a `__class__` claim).
        const bool native = dauntless::host::native_base::handle_of(node) >= 0 &&
                            real_instance(node, cls.ai_node);
        bool member_script = false, member_pre = false;
        if (native) {
            member_script = real_instance(node, cls.plain);
            member_pre = real_instance(node, cls.pre);
            if (dauntless::host::ai_objects::node_release(node, release_script, release_pre) < 0)
                return -1;
        }
        // A foreign node type's own attribute of that name (no member), in
        // `release`'s order.
        if (release_script && !member_script &&
            PyObject_SetAttr(node, script_key, Py_None) < 0)
            return -1;
        if (release_pre && !member_pre && PyObject_SetAttr(node, pre_key, Py_None) < 0) return -1;
        Ref conds(conditions_of(node, cls));
        if (!conds) return -1;
        for (Py_ssize_t j = 0; j < PyList_GET_SIZE(conds.get()); ++j) {
            f.cond.reset(Py_NewRef(PyList_GET_ITEM(conds.get(), j)));
            PyObject* const cond = f.cond.get();
            // BC's ConditionalAI destructor removes itself from each
            // condition (TGConditionHandler::RemoveCondition).
            if (remove_handler(cond, node, f.remove) < 0) return -1;
            f.inst.reset(condition_instance(cond));
            if (!f.inst) return -1;
            if (f.inst.get() == Py_None) continue;
            // A condition something outside the released nodes also
            // watches is not this release's to delete.
            const int out = watched_outside(cond, f.in_tree, nullptr);
            if (out < 0) return -1;
            if (out) continue;
            if (PyList_Append(f.owners.get(), f.inst.get()) < 0) return -1;
            if (release_condition(cond, cls) < 0) return -1;
        }
    }
    if (release_event_creator_children(f.owners.get(), f.in_tree, cls) < 0) return -1;
    return silence(f.owners.get());
}

PyObject* g_release_observer = nullptr;

// THE THREAD CHECK FIRST (Stage 11+12 AB-2, Task 7's pattern; Ruling OVR-1
// slice 4f): 0 on the main thread; off it -1 with
// RuntimeError naming `method`, before anything is read or written (a
// foreign node's own slot attribute is written by the release itself, not
// by a node_release that would refuse).
int main_first(const char* method) {
    const int main = dauntless::host::store_offmain::on_main_thread();
    if (main < 0) return -1;
    if (main) return 0;
    PyErr_Format(PyExc_RuntimeError,
                 "ai_teardown.%s: an AI tree is released on the main thread only "
                 "(the main thread); nothing was written",
                 method);
    return -1;
}

// The body's C++ containers may throw std::bad_alloc: the Python error
// (cxx_errors.h; OVR-1 fix round 1 F2), the frame released by the unwind.
int release_tree_raw(PyObject* root, PyObject* spare) {
    if (main_first("release_tree") < 0) return -1;   // the body called alone
    try {
        cxx_errors::fault_point("ai_teardown.release_tree");
        ReleaseFrame f;
        return release_tree_body(root, spare, f);
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

// The body as the observer's third argument: body(root, spare=None).
PyObject* py_release_body(PyObject*, PyObject* args, PyObject* kw) {
    static const char* kw_names[] = {"root", "spare", nullptr};
    PyObject* root = nullptr;
    PyObject* spare = Py_None;
    if (!PyArg_ParseTupleAndKeywords(args, kw, "O|O:release_tree", const_cast<char**>(kw_names),
                                     &root, &spare))
        return nullptr;
    if (release_tree_raw(root, spare) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyMethodDef g_release_body_def = {
    "release_tree_body", cxx_errors::meth<&py_release_body>(),
    METH_VARARGS | METH_KEYWORDS,
    "ai_teardown.release_tree's C body (the release observer's third argument)."};

PyObject* py_release_tree(PyObject*, PyObject* args, PyObject* kw) {
    static const char* kw_names[] = {"root", "spare", nullptr};
    PyObject* root = nullptr;
    PyObject* spare = Py_None;
    if (!PyArg_ParseTupleAndKeywords(args, kw, "O|O:release_tree", const_cast<char**>(kw_names),
                                     &root, &spare))
        return nullptr;
    if (release_tree(root, spare) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_tear_down(PyObject*, PyObject* ship) {
    if (tear_down(ship) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_set_release_observer(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs > 1) {
        PyErr_SetString(PyExc_TypeError, "ai_set_release_tree_observer(fn_or_None=None)");
        return nullptr;
    }
    PyObject* fn = nargs == 1 ? args[0] : Py_None;
    Py_XSETREF(g_release_observer, fn == Py_None ? nullptr : Py_NewRef(fn));
    Py_RETURN_NONE;
}

PyObject* py_silence(PyObject*, PyObject* owners) {
    if (silence(owners) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"ai_teardown_silence", cxx_errors::meth<&py_silence>(), METH_O,
     "ai_teardown.silence(owners): stop every wrapper, broadcast handler and time-slice "
     "process that belongs to one of `owners` (native/src/host/ai_teardown_native.h)."},
    {"ai_teardown_release_tree",
     cxx_errors::meth<&py_release_tree>(),
     METH_VARARGS | METH_KEYWORDS,
     "ai_teardown.release_tree(root, spare=None): release the AI tree under `root` as BC "
     "deletes it, sparing what `spare` reaches (native/src/host/ai_teardown_native.h)."},
    {"ai_teardown_tear_down", cxx_errors::meth<&py_tear_down>(), METH_O,
     "ai_teardown.tear_down(ship): release `ship`'s AI tree and detach it; nothing for a "
     "ship with no AI (native/src/host/ai_teardown_native.h)."},
    {"ai_set_release_tree_observer",
     cxx_errors::meth<&py_set_release_observer>(),
     METH_FASTCALL,
     "ai_set_release_tree_observer(fn_or_None=None): TEST-ONLY. With a callable, every "
     "release_tree (native or Python caller) calls fn(root, spare, body) in place of its "
     "body; fn calls body(root, spare) (ai_teardown_native.h)."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

// The body's C++ containers may throw std::bad_alloc: the Python error
// (cxx_errors.h; OVR-1 fix round 1 F2), the frame released by the unwind.
// The main-thread rule FIRST (AB-2; checkpoint A sweep A7-X9): the silence
// writes the manager's handler lists and the wrappers, so off the main
// thread it refuses before reading `owners` or reaching its fault point.
int silence(PyObject* owners) {
    if (main_first("silence") < 0) return -1;
    const int any = PyObject_IsTrue(owners);
    if (any <= 0) return any;
    try {
        cxx_errors::fault_point("ai_teardown.silence");
        Frame f;
        return silence_body(owners, f);
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

int release_tree(PyObject* root, PyObject* spare) {
    if (main_first("release_tree") < 0) return -1;
    if (g_release_observer == nullptr) return release_tree_raw(root, spare);
    static PyObject* const body_fn = PyCFunction_New(&g_release_body_def, nullptr);
    if (body_fn == nullptr) return -1;
    Ref fn(Py_NewRef(g_release_observer));  // the call may clear the hook
    PyObject* const a[3] = {root, spare, body_fn};
    Ref r(PyObject_Vectorcall(fn.get(), a, 3, nullptr));
    return r ? 0 : -1;
}

int tear_down(PyObject* ship) {
    if (main_first("tear_down") < 0) return -1;
    // The deleted body's `from engine.appc import ships` and
    // `ships._C_GET_AI(ship)`: ShipClass's GetAI descriptor, which refuses
    // any other object (its TypeError), then the C getter.
    Ref cls(mod_attr("engine.appc.ships", "ShipClass"));
    if (!cls) return -1;
    if (!PyType_Check(cls.get()) ||
        !PyObject_TypeCheck(ship, reinterpret_cast<PyTypeObject*>(cls.get()))) {
        PyErr_Format(PyExc_TypeError,
                     "descriptor 'GetAI' for 'ShipClass' objects doesn't apply to a '%s' object",
                     Py_TYPE(ship)->tp_name);
        return -1;
    }
    Ref root(dauntless::host::ships::get_ai(ship, nullptr));
    if (!root) return -1;
    if (root.get() == Py_None) return 0;
    if (release_tree(root.get(), Py_None) < 0) return -1;
    return dauntless::host::ships::detach_ai(ship);
}  // `root` released here, after the detach, as the deleted frame's local

int install(PyObject* module) { return PyModule_AddFunctions(module, kDefs); }

}  // namespace dauntless::host::ai_teardown
