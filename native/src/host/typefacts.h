// native/src/host/typefacts.h
//
// TWO FACTS ABOUT A TYPE'S LAYOUT (`typefacts`, ai_memo_bindings.cc; C
// runtime phase 2 hygiene, Task 3 slice 3.5; Ruling H-30: the AI memo
// family owns them). What another file's family calls is declared here:
// the StartFiring writes (`owned`), StartFiring (`startfire`) and
// FireScript's Update (`fire`). File-private in host_bindings.cc until the
// Task 3 split; external since, on purpose: another file uses each name
// declared here (Task 5 slice 5O made the family's other names
// file-private). Declarations only.
#pragma once

#include <Python.h>

namespace typefacts {

// `t`'s `__dict__` is CPython's own descriptor, so the instance dict in its
// slot is what `obj.__dict__` returns. No Python runs, nothing allocates.
bool plain_dict(PyTypeObject* t);

// `t`'s version tag, 0 for a type under another metaclass or with no valid
// tag.
unsigned int tag_for(PyTypeObject* t);

}  // namespace typefacts
