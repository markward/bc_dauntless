"""AddBroadcastPythonMethodHandler does not walk the handler list.

SDK Conditions/ConditionInRange.SetTarget registers its handler set on every
AI retarget. With a walk per registration (and a dead-entry check per entry),
a large Quick Battle spent ~1.2 ms per registration once a type held
thousands of handlers, and a few retargets on one tick were a 25-30 ms
gl.ai hitch. The duplicate check now reads an index kept on the list.
"""
import gc

from engine.appc.events import (
    TGEvent_Create, TGEventManager, TGPythonInstanceWrapper,
)


class _Target:
    """A weakly referenceable filter target."""


class _Rec:
    def __init__(self):
        self.hits = []

    def Hit(self, evt):
        self.hits.append(evt.GetDestination())


def _wrapper(rec):
    w = TGPythonInstanceWrapper()
    w.SetPyWrapper(rec)
    return w


def _post(mgr, dest=None, event_type=42):
    evt = TGEvent_Create()
    evt.SetEventType(event_type)
    if dest is not None:
        evt.SetDestination(dest)
    mgr.AddEvent(evt)


class _CountingWrapper:
    """A duck wrapper (no TGPythonInstanceWrapper) that counts the
    dead-entry checks made against its entries: each check asks the entry's
    wrapper's CLASS for `_owner_gone` first. A duck, because the bus runs a
    TGPythonInstanceWrapper's `_owner_gone` as the stock body inline and
    never calls a subclass's (T20 slice 20-L, Ruling T20-25 L-3 (a)); the
    checks it makes are the same for both."""
    checks = 0

    def __init__(self, rec):
        self._rec = rec

    def GetPyWrapper(self):
        return self._rec

    def _owner_gone(self):
        type(self).checks += 1
        return False


def test_registration_cost_does_not_grow_with_the_list():
    _CountingWrapper.checks = 0
    mgr = TGEventManager()
    rec = _Rec()
    w = _CountingWrapper(rec)
    targets = [_Target() for _ in range(2000)]
    for t in targets:
        mgr.AddBroadcastPythonMethodHandler(42, w, "Hit", t)
    # A walk per add was ~n^2/2 = 2,000,000 checks; the doubling prune is
    # under 2 per handler in total.
    assert 0 < _CountingWrapper.checks < 4 * len(targets)
    assert len(mgr.GetBroadcastMethodHandlers()[42]) == len(targets)


class _RefCountingWrapper(TGPythonInstanceWrapper):
    """A real TGPythonInstanceWrapper (no method override: the bus runs its
    stock _owner_gone inline, T20 slice 20-L) whose `_py_ref` attribute
    counts its reads: the stock body's first step is `self._py_ref`, so
    each dead-entry check of the stock path counts once (fix round 1, X
    Minor 3)."""
    reads = 0

    @property
    def _py_ref(self):
        type(self).reads += 1
        return self.__dict__.get("_py_ref_held")

    @_py_ref.setter
    def _py_ref(self, value):
        self.__dict__["_py_ref_held"] = value


def test_registration_cost_does_not_grow_with_the_list_on_the_stock_path():
    rec = _Rec()
    w = _RefCountingWrapper()
    w.SetPyWrapper(rec)
    mgr = TGEventManager()
    targets = [_Target() for _ in range(2000)]
    _RefCountingWrapper.reads = 0
    for t in targets:
        mgr.AddBroadcastPythonMethodHandler(42, w, "Hit", t)
    assert 0 < _RefCountingWrapper.reads < 4 * len(targets)
    assert len(mgr.GetBroadcastMethodHandlers()[42]) == len(targets)


def test_duplicates_are_still_kept_once():
    mgr = TGEventManager()
    rec = _Rec()
    w = _wrapper(rec)
    t = _Target()
    for _ in range(5):
        mgr.AddBroadcastPythonMethodHandler(42, w, "Hit", t)
        mgr.AddBroadcastPythonMethodHandler(42, w, "Hit")
    assert len(mgr.GetBroadcastMethodHandlers()[42]) == 2
    _post(mgr, t)
    assert rec.hits == [t, t]          # the filtered one and the open one


def test_delivery_order_is_registration_order():
    mgr = TGEventManager()
    order = []

    class R:
        def __init__(self, n):
            self.n = n

        def Hit(self, evt):
            order.append(self.n)

    keep = [R(i) for i in range(50)]
    for r in keep:
        mgr.AddBroadcastPythonMethodHandler(42, _wrapper(r), "Hit")
    _post(mgr)
    assert order == list(range(50))


def test_dedupe_survives_an_in_place_filter_from_outside():
    """mission_change._drop_event_handlers filters the lists in place
    (RemoveBroadcastHandlersIf)."""
    mgr = TGEventManager()
    a, b = _Rec(), _Rec()
    wa, wb = _wrapper(a), _wrapper(b)
    mgr.AddBroadcastPythonMethodHandler(42, wa, "Hit")
    mgr.AddBroadcastPythonMethodHandler(42, wb, "Hit")
    mgr.RemoveBroadcastHandlersIf(methods=lambda w, _m: w is not wb)
    mgr.AddBroadcastPythonMethodHandler(42, wa, "Hit")   # gone: added again
    mgr.AddBroadcastPythonMethodHandler(42, wb, "Hit")   # still there: kept
    assert [h[0] for h in mgr.GetBroadcastMethodHandlers()[42]] == [wb, wa]


def test_dedupe_survives_the_handler_dict_being_cleared():
    mgr = TGEventManager()
    rec = _Rec()
    w = _wrapper(rec)
    mgr.AddBroadcastPythonMethodHandler(42, w, "Hit")
    mgr.RemoveAllBroadcastHandlers(funcs=False)                         # the resets do this
    mgr.AddBroadcastPythonMethodHandler(42, w, "Hit")
    mgr.AddBroadcastPythonMethodHandler(42, w, "Hit")
    assert len(mgr.GetBroadcastMethodHandlers()[42]) == 1


def test_remove_then_add_registers_again():
    mgr = TGEventManager()
    rec = _Rec()
    w = _wrapper(rec)
    t = _Target()
    mgr.AddBroadcastPythonMethodHandler(42, w, "Hit", t)
    mgr.RemoveBroadcastHandler(42, w, "Hit", t)
    assert len(mgr.GetBroadcastMethodHandlers()[42]) == 0
    mgr.AddBroadcastPythonMethodHandler(42, w, "Hit", t)
    assert len(mgr.GetBroadcastMethodHandlers()[42]) == 1
    _post(mgr, t)
    assert rec.hits == [t]


def test_a_freed_filter_never_blocks_a_new_registration():
    """The index keys on id(); a new target may reuse a freed one's id."""
    gc.disable()
    try:
        mgr = TGEventManager()
        rec = _Rec()
        w = _wrapper(rec)
        for _ in range(200):
            t = _Target()
            mgr.AddBroadcastPythonMethodHandler(42, w, "Hit", t)
            del t                       # freed: likely id reused next pass
        live = _Target()
        mgr.AddBroadcastPythonMethodHandler(42, w, "Hit", live)
        _post(mgr, live)
        assert rec.hits == [live]
        assert len(mgr.GetBroadcastMethodHandlers()[42]) == 1      # dispatch pruned
    finally:
        gc.enable()


def test_clearing_the_handlers_frees_the_index_with_them():
    """The index lives on the list: once the resets clear the dict, nothing
    of the event manager's still holds an entry."""
    mgr = TGEventManager()
    mgr.AddBroadcastPythonMethodHandler(42, _wrapper(_Rec()), "Hit")
    entry = mgr.GetBroadcastMethodHandlers()[42][0]
    mgr.RemoveAllBroadcastHandlers(funcs=False)
    gc.collect()
    holders = [r for r in gc.get_referrers(entry)
               if isinstance(r, (list, dict))]
    assert holders == []
