// native/src/host/ai_teardown_native.cc -- the AI tree release's silence
// (ai_teardown_native.h): the deleted engine/appc/ai_teardown.py silence.
#include "ai_teardown_native.h"

#include <unordered_set>
#include <vector>

#include "event_bus.h"
#include "method_table.h"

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

// `module.attr` (an import at each call): NEW, or nullptr.
PyObject* mod_attr(const char* module, const char* attr) {
    Ref m(PyImport_ImportModule(module));
    if (!m) return nullptr;
    return PyObject_GetAttrString(m.get(), attr);
}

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

    void add_wrapper(PyObject* x) {
        if (wrapper_ids.insert(x).second) wrappers.push_back(Py_NewRef(x));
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

// The deleted closure `teardown(w, _method)`: 1 drop / 0 keep / -1.
int teardown(void* ctx, PyObject* w, PyObject* /*method*/) {
    Frame& f = *static_cast<Frame*>(ctx);
    if (f.wrapper_ids.count(w) != 0) return 1;
    static PyObject* const get_name = PyUnicode_InternFromString("GetPyWrapper");
    Ref get(getattr_or_none(reinterpret_cast<PyObject*>(Py_TYPE(w)), get_name));
    if (!get) return -1;
    if (get.get() == Py_None) return 0;
    Ref py(PyObject_CallOneArg(get.get(), w));
    if (!py) return -1;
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
            f.owner_ids.insert(x);
            Py_DECREF(x);  // the owners hold it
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

PyObject* py_silence(PyObject*, PyObject* owners) {
    if (silence(owners) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"ai_teardown_silence", &py_silence, METH_O,
     "ai_teardown.silence(owners): stop every wrapper, broadcast handler and time-slice "
     "process that belongs to one of `owners` (native/src/host/ai_teardown_native.h)."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

int silence(PyObject* owners) {
    const int any = PyObject_IsTrue(owners);
    if (any <= 0) return any;
    Frame f;
    return silence_body(owners, f);
}

int install(PyObject* module) { return PyModule_AddFunctions(module, kDefs); }

}  // namespace dauntless::host::ai_teardown
