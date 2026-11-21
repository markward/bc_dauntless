// native/src/host/method_table.h
//
// The generated per-family App method tables (C runtime phase 2 Task 6;
// spec docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-
// design.md §5.2 "The method table", §10 "Method table source").
//
// ONE C declaration per family, an X-macro file
// native/src/host/methods/<family>.def, generates the registry here; every
// later task adds its methods only through its family's `.def`
// (methods/families.inc lists the families, in registry order). Entry form:
//
//   METHOD(Class, Name, c_function, flags)
//       `Class.Name` is bound to `c_function`, a C function of the flags'
//       calling convention (METH_NOARGS, METH_O, or METH_FASTCALL |
//       METH_KEYWORDS; any signature, cast here). Two more forms of
//       `c_function` keep the Stage 4a bindings:
//         SLOT(attr)               exactly `return self.<attr>`
//                                  (method_getters.h, install_slot_getter)
//         GLOBAL_CALL(global, call) exactly `return <global>.<call>()`, the
//                                  global looked up at call time in the
//                                  class's defining module
//                                  (method_getters.h, install_global_call)
//       A template argument list holds a comma: parenthesise the function,
//       `(store_column<1, false>)`.
//   DOC(Class, Name, "text")
//       The descriptor's __doc__ (none without one).
//   ENGINE(Class, Name, "Tnn: why")
//       Marks an entry whose name is NOT on its class's BC surface
//       (engine/appc/app_surface_generated.py) with the task that removes
//       it. Ruling: allowed only with a removal track, and the END state of
//       the programme has none (tests/unit/test_method_table.py).
//
// The Python side (engine/appc/c_getters.py) asks this registry for a
// class's entries and installs each as an ordinary class attribute; there
// is no Python twin of the table. A patch or subclass override changes
// Python callers only: native code calls the C function (`entries()[i]
// .impl.fn`), never the class attribute (programme spec §3.2).
//
// Python surface (raw METH_FASTCALL):
//   method_table(class_name) -> ((name, id), ...)   in .def order; () when
//                                                    the class has none
//   method_table_classes() -> (class_name, ...)      registry order
//   method_table_families() -> (family, ...)         registry order
//   method_table_info(id) -> {class, name, id, family, kind, reads, flags,
//                             engine, doc, fn}       (tests, install_all)
//   install_method(cls, id, globals) -> None         c_getters.install
//   method_table_call(id, obj, *args)                TEST ONLY: the entry's
//                                                    C function called as
//                                                    native code calls it
#pragma once

#include <Python.h>

#include <cstddef>
#include <span>

namespace dauntless::host::method_table {

enum class Kind : unsigned char { kFixed, kSlot, kGlobal };

// What METHOD's `c_function` names.
struct Impl {
    Kind kind = Kind::kFixed;
    PyCFunction fn = nullptr;  // kFixed
    const char* a = nullptr;   // kSlot: the attribute; kGlobal: the global
    const char* b = nullptr;   // kGlobal: the method called on it
};

struct SlotRead {
    const char* attr;
};
struct GlobalCall {
    const char* global;
    const char* call;
};

// Any C function pointer, as the PyCFunction a PyMethodDef holds (the
// flags say how CPython calls it).
template <class F>
Impl impl(F* f) {
    return Impl{Kind::kFixed, reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(f)),
                nullptr, nullptr};
}
inline Impl impl(SlotRead s) { return Impl{Kind::kSlot, nullptr, s.attr, nullptr}; }
inline Impl impl(GlobalCall g) { return Impl{Kind::kGlobal, nullptr, g.global, g.call}; }

struct Entry {
    const char* family;
    const char* cls;
    const char* name;
    const char* id;  // "Class.Name": a fixed getter's id (method_getter_target)
    Impl impl;
    int flags;
    const char* doc;     // DOC's text, or nullptr
    const char* engine;  // ENGINE's removal track, or nullptr
};

// Every entry, in registry order (families in kFamilies order, each in
// .def order).
std::span<const Entry> entries();

// The fixed entry whose id is `id`, or nullptr.
const Entry* find_fixed(const char* id);

// The functions above, for host_bindings.cc to add to the module.
std::span<PyMethodDef> method_defs();

}  // namespace dauntless::host::method_table
