"""A body whose location is NOT in the transform store (Ruling CPA-28).

Stored-ness is a TYPE question: an ObjectClass with a native record has its
location in the transform store, whatever its class or its instance dict
says ``GetWorldLocation`` is (native code ignores a Python override). So a
test that needs an entry the store cannot test -- the proximity table's
``_ALWAYS`` rows, GetNearObjects' "asked" entries -- must use a type that
really is unstored: one that is NO ObjectClass, as the engine's own such
type is (``DebrisChunk``, a separate C type that answers its own location).

:class:`UnstoredBody` is that double: a plain Python object with the small
surface the proximity code reads from any object (``GetWorldLocation``,
``GetContainingSet``, ``GetRadius``), plus the writers a scene needs. It has
no native record, no ``_xform`` and no SetDeleteMe flag
(``_h.object_delete_me`` is False for anything that is no ObjectClass).
The set doors keep its ``_containing_set`` (sets._store_containing_set's
rule for an object that is no ObjectClass and has the attribute). Its radius
and scale are deliberately NOT named ``_radius`` / ``_scale``: the native
near query reads those two names from any object's dict as the engine's
GetRadius state, and this body's GetRadius is its own to answer.
"""
from engine.appc.math import TGPoint3


class UnstoredBody:
    def __init__(self, xyz=(0.0, 0.0, 0.0)):
        self._own = [float(c) for c in xyz]
        self._containing_set = None
        self._name = ""
        self._body_radius = 0.0
        self._body_scale = 1.0

    def GetWorldLocation(self):
        return TGPoint3(*self._own)

    def SetTranslateXYZ(self, x, y, z):
        self._own = [float(x), float(y), float(z)]

    def GetContainingSet(self):
        return self._containing_set

    def SetName(self, name):
        self._name = name

    def GetName(self):
        return self._name

    def SetRadius(self, radius):
        self._body_radius = float(radius)

    def SetScale(self, scale):
        self._body_scale = float(scale)

    def GetRadius(self):
        return self._body_radius * self._body_scale

    def AttachObject(self, check):
        """ObjectClass.AttachObject's effect for a ProximityCheck: the check
        is anchored on this body."""
        check._anchor = self
