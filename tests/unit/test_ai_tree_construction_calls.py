"""The host calls one stock AI tree's construction makes (native App layer
Stage 6a Task 2; spec
docs/superpowers/specs/2026-11-17-native-app-stage6a-ai-dips-design.md
§3.2).

Stage 6a makes AI row registration cheaper (``available()`` memoised on the
identity of ``_h``, ``_owned_fields_of`` cached per class, AiNode and
Condition rows tested first in ``_flags`` / ``_push_extras``) and must not
change a single host call. This pins them: one stock ``AI.Compound.FedAttack``
tree built through ``sdk_ai_world`` and its BuilderAI activation run, with
``native_combat._h`` wrapped in a recorder that logs every CALL (an attribute
read such as ``hasattr`` is not a call and is not logged). The fixture was
recorded on the code before the change (base db387fb59).

Normalised so the record is a fact of the tree, not of the process: a row
handle is ``h<n>`` by first appearance, a field id its field name, a kind id
its kind name, an object its type name, an int that is an address (an
``id()``) ``<addr>``, and ``combat_register``'s Object arguments past the
kind (transform slot, object id, address) are dropped. Our design: a test
pin, not BC behaviour.
"""
import collections
import gc
import hashlib

from engine.appc import ai_driver
from engine.appc import native_combat as nc
from tests.helpers import sdk_ai_world


class _Recorder:
    """`real` with every call logged as (name, args, result)."""

    def __init__(self, real):
        self._real = real
        self.calls = []

    def __getattr__(self, name):
        attr = getattr(self._real, name)
        if not callable(attr):
            return attr
        calls = self.calls

        def call(*args, **kwargs):
            assert not kwargs, name
            result = attr(*args)
            calls.append((name, args, result))
            return result
        return call


_FIELD_CALLS = ("combat_set_", "combat_push_", "combat_get_")


def _normalise(calls):
    fields = {v: k for k, v in nc._field_ids.items()}
    kinds = {v: k for k, v in nc._kind_ids.items()}
    handles = {}

    def handle(v):
        if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
            return handles.setdefault(v, "h%d" % len(handles))
        return v

    def value(v):
        if isinstance(v, bool) or v is None or isinstance(v, (float, str)):
            return v
        if isinstance(v, int):
            return "<addr>" if v > 1 << 32 else v
        if isinstance(v, (list, tuple)):
            return tuple(value(x) for x in v)
        if isinstance(v, type):
            return "type:" + v.__name__
        return type(v).__name__

    out = []
    for name, args, result in calls:
        if name == "combat_register":
            out.append((name, kinds[args[0]], handle(result)))
            continue
        norm = [value(a) for a in args]
        if name == "set_index_set_handle":
            norm[1] = handle(args[1])
        elif name == "aitree_kind_of":
            pass
        elif name in ("aitree_bind_row", "combat_set_art_leaf",
                      "combat_set_art_detached"):
            norm[0] = handle(args[0])
        elif name.startswith(_FIELD_CALLS):
            norm[0] = handle(args[0])
            norm[1] = fields[args[1]]
            if name == "combat_set_ref":
                norm[2] = handle(args[2])
            elif name == "combat_set_ids" and \
                    not norm[1].endswith("_priority"):
                norm[2] = tuple(handle(x) for x in args[2])
        else:
            raise AssertionError("unclassified host call %s" % name)
        out.append((name,) + tuple(norm) + (value(result),))
    return out


def _row_calls(seq, token):
    """Every call made for row `token`: its registration and each call
    naming it as its first or second argument."""
    return [c for c in seq
            if (c[0] == "combat_register" and c[-1] == token)
            or token in c[1:3]]


def _build_fed_attack(monkeypatch):
    sdk_ai_world.retire_previous_side()
    ships, target = sdk_ai_world.world()
    rec = _Recorder(nc._h)
    monkeypatch.setattr(nc, "_h", rec)
    gc.collect()
    gc.disable()        # no finaliser of an older object runs in the window
    try:
        build = sdk_ai_world.compound("AI.Compound.FedAttack", "Target")
        builder = build(ships[0], target)
        ai_driver._activate_builder(builder)
    finally:
        gc.enable()
    assert builder._activated and not builder._activation_failed
    seq = _normalise(rec.calls)
    monkeypatch.setattr(nc, "_h", rec._real)
    return builder, seq


def test_fed_attack_construction_makes_the_recorded_host_calls(monkeypatch):
    builder, seq = _build_fed_attack(monkeypatch)
    try:
        counts = dict(collections.Counter(c[0] for c in seq))
        assert counts == EXPECTED_COUNTS
        root = seq[0][-1]
        assert seq[0][:2] == ("combat_register", "AiNode")
        assert _row_calls(seq, root) == EXPECTED_ROOT_CALLS
        cond = next(c[-1] for c in seq
                    if c[:2] == ("combat_register", "Condition"))
        assert _row_calls(seq, cond) == EXPECTED_CONDITION_CALLS
        digest = hashlib.sha256(repr(seq).encode()).hexdigest()
        assert digest == EXPECTED_SEQUENCE_SHA256
    finally:
        del builder
        sdk_ai_world.retire_previous_side()


EXPECTED_COUNTS = {
    'combat_register': 169,
    'set_index_set_handle': 169,
    'aitree_bind_row': 164,
    'aitree_kind_of': 97,
    'combat_set_i': 916,
    'combat_set_ref': 191,
    'combat_push_scalar': 611,
    'combat_get_scalar': 74,
    'combat_set_f': 12,
    'combat_set_ids': 245,
    'combat_get_floats': 72,
    'combat_set_floats': 18,
    'combat_set_art_leaf': 5,
    'combat_set_art_detached': 5,
}

# The root BuilderAI's row, in call order.
EXPECTED_ROOT_CALLS = [
    ('combat_register', 'AiNode', 'h0'),
    ('set_index_set_handle', 'BuilderAI', 'h0', None),
    ('aitree_bind_row', 'h0', 'BuilderAI', None),
    ('combat_set_i', 'h0', 'ain_kind', 7, None),
    ('combat_set_i', 'h0', 'ain_isa', 96, None),
    ('combat_set_ref', 'h0', 'ain_ship', 'h1', None),
    ('combat_push_scalar', 'h0', 'ain_interruptable', 2, True, None),
    ('combat_push_scalar', 'h0', 'ain_has_focus', 2, False, None),
    ('combat_push_scalar', 'h0', 'ain_got_focus_called', 2, False, None),
    ('combat_push_scalar', 'h0', 'ain_status', 1, 0, None),
    ('combat_push_scalar', 'h0', 'ain_next_update_time', 0, 0.0, None),
    ('combat_push_scalar', 'h0', 'ain_is_active_in_tree', 2, False, None),
    ('combat_set_ref', 'h0', 'ain_contained', -1, None),
    ('combat_set_i', 'h0', 'ain_pre_method_truth', 0, None),
    ('combat_set_i', 'h0', 'ain_pre_method_id', 0, None),
    ('combat_set_i', 'h0', 'ain_pre_inst_set', 0, None),
    ('combat_set_i', 'h0', 'ain_pre_inst_addr', 0, None),
    ('combat_set_i', 'h0', 'ain_pre_inst_damage_event', 0, None),
    ('combat_set_i', 'h0', 'ain_select_latched', 0, None),
    ('combat_push_scalar', 'h0', 'ain_last_preprocess_status', 1, 0, None),
    ('combat_push_scalar', 'h0', 'ain_activated', 2, False, None),
    ('combat_push_scalar', 'h0', 'ain_activation_failed', 2, False, None),
    ('combat_set_ref', 'h0', 'ain_contained', 'h175', None),
    ('combat_push_scalar', 'h0', 'ain_activated', 2, True, None),
]

# The first Condition's row, in call order.
EXPECTED_CONDITION_CALLS = [
    ('combat_register', 'Condition', 'h3'),
    ('set_index_set_handle', 'ConditionScript', 'h3', None),
    ('aitree_bind_row', 'h3', 'ConditionScript', None),
    ('combat_set_i', 'h3', 'cond_status', 0, None),
    ('combat_set_i', 'h3', 'cond_status_exact', 1, None),
    ('combat_set_i', 'h3', 'cond_status', 0, None),
    ('combat_set_i', 'h3', 'cond_status_exact', 1, None),
]

# The whole normalised sequence, in call order (2748 calls).
EXPECTED_SEQUENCE_SHA256 = (
    "f52e0044bea7af7a78ab817a61b179e399e147f726a0037b80504d178127dbee")
