"""MetaNebula — point-in-sphere nebula volume (gating geometry only).

Mirrors the SDK App.MetaNebula_Create + AddNebulaSphere + IsObjectInNebula
surface. Rendering and environmental damage are out of scope; this exists so
WarpPressed-style gating (and GetClassObjectList(CT_NEBULA)) works.
"""
import _dauntless_host as _host_mod

from App import Nebula
from engine.appc import c_getters as _c_getters

# freq, gain, density_floor (tunable): every MetaNebula's default fbm dials,
# read by name at each MetaNebula's init (object_init "nebula"). A constant so
# readers of the defaults (profile_builder) need not construct a MetaNebula,
# a TGObject the id registry holds forever.
DEFAULT_FBM_DIALS = (0.02, 1.5, 0.30)


class MetaNebula(Nebula):
    """BC's MetaNebula. Its spheres, damage (SetupDamage), fbm dials and seed
    are its native Object record's (T20 slice 20-NC; native/src/host/
    objects_native.h): AddNebulaSphere, GetNebulaSpheres, SetupDamage,
    IsObjectInNebula, GetDamage, SetFbmDials, GetFbmDials and GetSeed are C
    methods (methods/object.def). No descriptor or attribute holds them. The
    tint, visibility, sensor density and textures are plain attributes."""

    def __init__(self, r=0.0, g=0.0, b=0.0, visibility=0.0, sensor_density=0.0,
                 internal_tex="", external_tex=""):
        super().__init__()
        self._rgb = (r, g, b)
        self._visibility = visibility
        self._sensor_density = sensor_density
        self._internal_tex = internal_tex
        self._external_tex = external_tex
        # No spheres, damage (0.0, 0.0), DEFAULT_FBM_DIALS, the seed unset
        # (derived from the first sphere by GetSeed).
        _host_mod.object_init(self, "nebula")

    def GetTintRGB(self):
        return self._rgb

    def GetVisibility(self):
        return self._visibility

    def GetSensorDensity(self):
        return self._sensor_density

    def GetInternalTexture(self):
        return self._internal_tex

    def GetExternalTexture(self):
        return self._external_tex


# The table's methods for MetaNebula, from the moment the class exists.
_c_getters.install(MetaNebula)


def MetaNebula_Create(r=0.0, g=0.0, b=0.0, visibility=0.0, sensor_density=0.0,
                      internal_tex="", external_tex=""):
    return MetaNebula(r, g, b, visibility, sensor_density,
                      internal_tex, external_tex)


def Nebula_Cast(obj):
    return obj if isinstance(obj, Nebula) else None


def MetaNebula_Cast(obj):
    return obj if isinstance(obj, MetaNebula) else None
