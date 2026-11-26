"""What Python does after a kernel applied hits in its compute (native
damage Task 4; the K3 driver's hits-landed point, native/src/host/
step_drivers.h, THE K3 STEP, since T20 slice 20-I2b).

combat.apply_hit forgets the step memo on entry and exit -- the Python
tables (engine.core.step_memo) and, through the on_forget hook, the
native memo. A kernel's hit clears the native memo itself, at the hit
(k2_beams.h THE DAMAGE PULSE, DM H13); the Python tables are cleared before
the next Python reader, at the kernel's next record -- and ONLY them: the
native memo the kernel filled since the hit must survive, as it does in the
reference (a memo hit skips a latch write a recompute would make)."""
from engine.appc import hit_feedback
from engine.appc import native_combat as nc
from engine.core import step_memo


def test_forget_tables_empties_the_tables_and_calls_no_hook(monkeypatch):
    called = []
    monkeypatch.setattr(step_memo, "_forget_hooks", [lambda: called.append(1)])
    table = step_memo.table()
    try:
        table["answer"] = 1
        step_memo.forget_tables()
        assert table == {}
        assert called == []
        table["answer"] = 2
        step_memo.forget()
        assert table == {} and called == [1]
    finally:
        step_memo._tables[:] = [t for t in step_memo._tables if t is not table]


def _k3_step_with_hits(monkeypatch, applied):
    """One K3 step (the C driver, native_combat.run_k3; T20 slice 20-I2b)
    whose DONE carries a hit and whose apply_hits reports `applied` hits
    landed (its TEST-ONLY driver hooks "k3.next" / "k3.apply_hits"): the
    driver's hits-landed point is what follows."""
    import _dauntless_host as _h
    from tests.helpers import driver_hooks

    def next_with_a_hit():
        kind, writes, expired, _hits, fresh = _h.combat_k3_next()
        return (kind, writes, expired, [("a hit",)], fresh)
    driver_hooks.hook(monkeypatch, "k3.next", next_with_a_hit)
    driver_hooks.hook(monkeypatch, "k3.apply_hits",
                      lambda pulse: (applied, []))
    try:
        assert nc.run_k3(1.0 / 60.0, [], None) == []
    finally:
        nc.clear_step()


def test_hits_landed_forgets_the_tables(monkeypatch):
    """Only the Python tables: the native memo is left. No map is handed
    over any more (Stage 9+10 Task D5: HIT_PRESENT reads each ship row's
    obj_iid). A step whose hits landed none forgets nothing."""
    called = []
    monkeypatch.setattr(step_memo, "_forget_hooks", [lambda: called.append(1)])
    table = step_memo.table()
    try:
        table["answer"] = 1
        _k3_step_with_hits(monkeypatch, 1)
        assert table == {} and called == []
        table["answer"] = 2
        _k3_step_with_hits(monkeypatch, 0)
        assert table == {"answer": 2} and called == []
    finally:
        step_memo._tables[:] = [t for t in step_memo._tables if t is not table]
    assert not hasattr(hit_feedback, "use_instances")
