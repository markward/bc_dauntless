"""The AI method-name table and the method flag rules are C (C runtime
phase 2, Task 20 slice 20-B1; Ruling T20-1 D9; our design).

The table maps a `_preprocessing_method` name (an exact str) to the id an
AI node's record holds (`ain_pre_method_id`, `ain_arity_method_id`):
process-global, append-only, an id is the table's size when the name is
first seen. It lived in engine/appc/native_combat.py (`_method_ids`,
`_method_names`) with the flag rules (`_method_flag`,
`_damage_event_flag`) the C flags handed a foreign metatype to; both are C
now (native/src/host/ai_mutators.cc); the Python rules' answers are
recorded in tests/fixtures/class_fact_vectors.json.gz (their frozen copy,
tests/helpers/method_flag_oracle.py, deleted by hygiene slice 2.11).

Read through two TEST-ONLY bindings: `_test_method_id(value)` (a lookup
that never inserts: KeyError for a name the table has not seen, -1 for a
value that is not an exact str) and `_test_method_name(id)`.
"""
import threading
import uuid

import pytest

import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc.ai import PreprocessingAI
from tests.helpers import ai_fields
from tests.helpers.row_read import get as _get_row
from _dauntless_host import handle_of


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.drain()
    nc.reset()


def _pre_id(node):
    return _get_row(handle_of(node), "ain_pre_method_id")


def _fresh():
    return "T20B1_" + uuid.uuid4().hex


# ── the Python copies are gone ─────────────────────────────────────────────

_RETIRED = ("_method_ids", "_method_names", "_method_id", "_node_handle",
            "_NO_CLASS_ATTR", "_OBJECT_GETATTRIBUTE", "_class_attr",
            "DAMAGE_EVENT_NONE", "DAMAGE_EVENT_CLASS", "DAMAGE_EVENT_ASK",
            "_damage_event_flag", "_class_method_flag", "METHOD_NONE",
            "METHOD_CLASS", "METHOD_ASK", "_method_flag", "_FUNCTION_TYPE")


def test_native_combat_holds_no_method_table_or_flag_rule():
    left = [name for name in _RETIRED if hasattr(nc, name)]
    assert left == []


def test_the_install_binding_is_gone():
    """Nothing hands C native_combat's module dict any more."""
    assert not hasattr(_h, "ai_mutators_install")


# ── the table ──────────────────────────────────────────────────────────────

def test_a_production_write_interns_the_name_and_the_id_reads_back():
    pre = PreprocessingAI()
    name = _fresh()
    with pytest.raises(KeyError):
        _h._test_method_id(name)
    ai_fields.set(pre, "_preprocessing_method", name)
    i = _h._test_method_id(name)
    assert i >= 0 and _pre_id(pre) == i
    assert _h._test_method_name(i) is name     # the value itself, held


def test_ids_are_the_table_size_at_insert():
    """Append-only: two new names get consecutive ids, and an equal name
    written again gets the first one's."""
    a, b = _fresh(), _fresh()
    pa, pb, pc = PreprocessingAI(), PreprocessingAI(), PreprocessingAI()
    ai_fields.set(pa, "_preprocessing_method", a)
    ai_fields.set(pb, "_preprocessing_method", b)
    assert _pre_id(pb) == _pre_id(pa) + 1
    ai_fields.set(pc, "_preprocessing_method", "".join([a[:3], a[3:]]))
    assert _pre_id(pc) == _pre_id(pa)
    with pytest.raises(IndexError):
        _h._test_method_name(_pre_id(pb) + 1)


def test_the_lookup_never_inserts():
    name = _fresh()
    for _ in range(2):
        with pytest.raises(KeyError):
            _h._test_method_id(name)


def test_only_an_exact_str_has_an_id():
    class S(str):
        pass
    assert _h._test_method_id(5) == -1
    assert _h._test_method_id(None) == -1
    assert _h._test_method_id(S("Update")) == -1


def test_a_negative_id_counts_from_the_end_as_a_list_index():
    """`_method_names[id]` was a list index (PySequence_GetItem)."""
    name = _fresh()
    ai_fields.set(PreprocessingAI(), "_preprocessing_method", name)
    assert _h._test_method_name(-1) is name


class _Inst:
    def Update(self):
        pass


_WRITERS = {
    "SetPreprocessingMethod":
        lambda pre, name: pre.SetPreprocessingMethod(_Inst(), name),
    "member_set": lambda pre, name: ai_fields.set(
        pre, "_preprocessing_method", name),
    "arity_memo": lambda pre, name: ai_fields.set(
        pre, "_preprocess_arity_cache", (_Inst(), name, 1)),
}


def test_an_off_main_write_leaves_the_table_unchanged():
    """The table is written on the main thread only: every writer that
    interns a name (SetPreprocessingMethod; a member write of the
    preprocessing method or of the arity memo, through member_set) refuses
    off it first (AB-2), so the name is never interned. The same writes on
    the main thread do intern it."""
    names = {w: _fresh() for w in _WRITERS}
    pre = PreprocessingAI()
    errors = []

    def write():
        for w, fn in _WRITERS.items():
            try:
                fn(pre, names[w])
            except RuntimeError as e:
                errors.append((w, e))
    t = threading.Thread(target=write)
    t.start()
    t.join()
    assert [w for w, _e in errors] == list(_WRITERS)
    assert all("main thread" in str(e) for _w, e in errors), errors
    for w in _WRITERS:
        with pytest.raises(KeyError):
            _h._test_method_id(names[w])
    for w, fn in _WRITERS.items():
        fn(pre, names[w])
        assert _h._test_method_id(names[w]) >= 0, w
