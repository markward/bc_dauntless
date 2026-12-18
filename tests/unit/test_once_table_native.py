"""THE ONCE TABLE is C (native/src/host/dev_log.h; T20 slice 20-Z, decision
Z-2; Ruling T20-27): the deleted `native_combat._log_once` and its
`_logged_once` set, statement for statement. One stderr line per key, the
first time; the key added before the message is made; a callable message
called only then; reset() empties the table (its clear refuses off the
main thread first, tests/unit/test_kernel_drivers_native.py's multi-door
test); `native_combat._log_once` is the binding. THE LIVE FLAG's setter has
its own pins in tests/unit/test_native_enabled_is_true.py.
"""
import gc

import pytest

import _dauntless_host as _h
from engine.appc import native_combat as nc
from tests.helpers import once_log


def test_native_combat_logs_through_the_c_table():
    assert nc._log_once is _h.combat_log_once
    assert not hasattr(nc, "_logged_once")


def test_one_line_per_key_the_first_time(capsys):
    once_log.forget()
    for _ in range(3):
        _h.combat_log_once(("t-once", 1), "the line")
    assert capsys.readouterr().err == "[native-combat] the line\n"
    assert ("t-once", 1) in once_log.keys()
    _h.combat_log_once(("t-once", 2), "the line")       # another key
    assert capsys.readouterr().err == "[native-combat] the line\n"


def test_a_callable_message_is_called_only_the_first_time(capsys):
    once_log.forget()
    calls = []

    def message():
        calls.append(("t-call",) in once_log.keys())    # the key added first
        return "made"
    _h.combat_log_once(("t-call",), message)
    _h.combat_log_once(("t-call",), message)
    assert calls == [True]
    assert capsys.readouterr().err == "[native-combat] made\n"


def test_a_message_is_written_as_its_str(capsys):
    once_log.forget()
    _h.combat_log_once("t-str", 42)
    assert capsys.readouterr().err == "[native-combat] 42\n"


def test_an_unhashable_key_raises_type_error_and_logs_nothing(capsys):
    with pytest.raises(TypeError):
        _h.combat_log_once(["no", "hash"], "x")
    assert capsys.readouterr().err == ""


def test_reset_empties_the_table(capsys):
    _h.combat_log_once(("t-reset",), "first")
    nc.reset()
    assert ("t-reset",) not in once_log.keys()
    _h.combat_log_once(("t-reset",), "again")
    assert capsys.readouterr().err.endswith("[native-combat] again\n")


def test_the_observer_sees_every_call_before_the_body(monkeypatch, capsys):
    seen = []
    once_log.observe(monkeypatch, lambda k, m: seen.append(
        (k, m, k in once_log.keys())))
    once_log.forget()
    _h.combat_log_once(("t-obs",), "line")
    _h.combat_log_once(("t-obs",), "line")
    assert seen == [(("t-obs",), "line", False), (("t-obs",), "line", True)]
    assert capsys.readouterr().err == "[native-combat] line\n"


def test_the_observers_setter_hands_back_the_one_it_replaced():
    def a(k, m):
        pass
    assert _h.log_once_set_observer(a) is None
    assert _h.log_once_set_observer(None) is a
    assert _h.log_once_set_observer() is None


def test_the_keys_read_copies_the_table_first():
    """CPA-66: the read copies the keys before it builds the frozenset, so a
    collection's callback that logs keys meanwhile -- enough to resize the
    table (4000; review Y I-1) -- does not change what the read walks (the
    read called bare): every key of before is in the answer, and none the
    callback logged."""
    once_log.forget()
    for i in range(64):
        _h.combat_log_once(("t-gc", i), lambda: "x")
    ran = []

    def log_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            for j in range(4000):
                _h.combat_log_once(("t-gc-meanwhile", j), lambda: "y")

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        gc.set_threshold(1)
        gc.callbacks.append(log_meanwhile)
        gc.enable()
        got = _h.combat_logged_once()
    finally:
        gc.callbacks.remove(log_meanwhile)
        gc.set_threshold(*threshold)
        if not was_enabled:
            gc.disable()
        del hold
    assert ran, "no collection ran inside the read"
    assert type(got) is frozenset
    assert {("t-gc", i) for i in range(64)} <= got
    assert not [k for k in got if k[0] == "t-gc-meanwhile"]
    assert ("t-gc-meanwhile", 3999) in _h.combat_logged_once()


def test_the_keys_read_leaves_the_collector_as_it_found_it():
    """The read pauses the collector for its copy and puts it back as it
    found it (review Y m-4): enabled stays enabled, and a caller's disabled
    collector stays disabled."""
    was = gc.isenabled()
    try:
        gc.enable()
        _h.combat_logged_once()
        assert gc.isenabled()
        gc.disable()
        _h.combat_logged_once()
        assert not gc.isenabled()
    finally:
        if was:
            gc.enable()
        else:
            gc.disable()
