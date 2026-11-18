"""The Q5 prototype's descriptors (native App layer Stage 7b Task 1, spec
docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
§3.1 option A, §3.2; our design). Test and benchmark only.

Option A was a C descriptor base, `_dauntless_host.OwnedDescr`
(native/src/host/owned_descr.cc), whose tp_descr_get answers the row path
of an owned scalar, point or ref in C and hands every other case to the
class's Python body, `_get_slow`. The §3.2 microbenchmark
(tools/bench/owned_read_bench.py) chose option B, per-getter C replicas, so
no engine descriptor takes the base. These classes keep the prototype
measurable and its exactness tested (tests/unit/test_owned_descr_base.py):
each is today's engine kind with the base mixed in and its `__get__` set
back to the base's slot wrapper (OwnedField's Python `__get__` comes first
in the MRO otherwise), plus `_arm`, which the C get calls at the first
instance read to learn the kind and field id.
"""
import _dauntless_host as _h

from engine.appc import native_combat as nc

#: combat_get_scalar's result type by push code: 0 float, 1 int, 2 bool.
_SCALARS = {"PUSH_FLOAT": 0, "PUSH_INT": 1, "PUSH_OPT_INT": 1,
            "PUSH_BOOL": 2, "PUSH_IS_TRUE": 2}
NEVER, SCALAR, POINT, REF = -1, 1, 2, 3


class CScalar(nc.OwnedScalar, _h.OwnedDescr):
    """OwnedScalar read by the prototype's C get."""
    __get__ = _h.OwnedDescr.__get__

    def _arm(self) -> None:
        sub = _SCALARS.get(self._scalar)
        if sub is None:
            self._c_arm(NEVER, 0, 0)
        else:
            self._c_arm(SCALAR, nc._fid(self._key), sub)


class CPoint(nc.OwnedPoint, _h.OwnedDescr):
    """OwnedPoint read by the prototype's C get."""
    __get__ = _h.OwnedDescr.__get__

    def _arm(self) -> None:
        self._c_arm(POINT, nc._fid(self._key), 1 if self._optional else 0)


class CRef(nc.OwnedRef, _h.OwnedDescr):
    """OwnedRef read by the prototype's C get."""
    __get__ = _h.OwnedDescr.__get__

    def _arm(self) -> None:
        self._c_arm(REF, nc._fid(self._key), 0)
