"""MetaNebula — point-in-sphere nebula volume (gating geometry only).

Mirrors the SDK App.MetaNebula_Create + AddNebulaSphere + IsObjectInNebula
surface. Rendering and environmental damage are out of scope; this exists so
WarpPressed-style gating (and GetClassObjectList(CT_NEBULA)) works.
"""
from App import Nebula
from engine.appc import native_combat

# freq, gain, density_floor (tunable): every MetaNebula's default fbm dials.
# A constant so readers of the defaults (profile_builder) need not construct a
# MetaNebula, a TGObject the id registry holds forever.
DEFAULT_FBM_DIALS = (0.02, 1.5, 0.30)


class MetaNebula(Nebula):
    # OWNED by the nebula's Object row (native App layer Stage 7b Task 5,
    # spec 2026-11-18 B8; our design): the row is the only copy while it
    # lives, a plain __dict__ attribute with none. Reads are fresh
    # immutable values: `_spheres` a tuple of (x, y, z, r) float tuples
    # (AddNebulaSphere makes a whole write), `_fbm` / `_seed` float
    # 3-tuples. `_seed` None = not derived yet: native derives
    # seed_for(first sphere centre), equal to the Python's lazy value
    # because spheres only append; a value GetSeed already wrote wins.
    _spheres = native_combat.OwnedSpheres()
    _fbm = native_combat.OwnedVecTuple(3)
    _seed = native_combat.OwnedVecTuple(3, optional=True)
    # (hull, shields), SetupDamage's: the native nebula tracker's GetDamage
    # (native App layer Stage 4d Task 1; nebula_runtime). Floats.
    _damage = native_combat.OwnedOptTuple(2, key="_damage")

    def __init__(self, r=0.0, g=0.0, b=0.0, visibility=0.0, sensor_density=0.0,
                 internal_tex="", external_tex=""):
        super().__init__()
        self._rgb = (r, g, b)
        self._visibility = visibility
        self._sensor_density = sensor_density
        self._internal_tex = internal_tex
        self._external_tex = external_tex
        self._spheres = []          # list of (x, y, z, radius)
        self._damage = (0.0, 0.0)   # (hull, shields): SetupDamage
        self._fbm = DEFAULT_FBM_DIALS
        self._seed = None               # lazily derived from first sphere

    def AddNebulaSphere(self, x, y, z, radius):
        # A whole write (the read is an immutable tuple): off the main thread
        # the read sees this thread's queued adds (read-your-writes).
        self._spheres = self._spheres + (
            (float(x), float(y), float(z), float(radius)),)

    def GetNebulaSpheres(self):
        return list(self._spheres)

    def SetupDamage(self, hull, shields=None):
        """SetupDamage(hull, shields) arms the nebula's creation hit (see
        nebula_runtime).  The one-argument form (Multi6's `SetupDamage(1.0)`)
        does nothing measurable on the original exe (stbc-oracle bible §15)
        and arms nothing here."""
        if shields is None:
            self._damage = (0.0, 0.0)
            return
        self._damage = (float(hull), float(shields))

    def IsObjectInNebula(self, obj):
        loc = obj.GetWorldLocation()
        px, py, pz = loc.x, loc.y, loc.z
        for (cx, cy, cz, rad) in self._spheres:
            dx, dy, dz = px - cx, py - cy, pz - cz
            if dx * dx + dy * dy + dz * dz <= rad * rad:
                return 1
        return 0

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

    def GetDamage(self):
        return self._damage

    # ── fbm dials + seed (consumed by sensor_detection.concealment_at) ──────

    def SetFbmDials(self, freq, gain, floor):
        """Override the default fbm parameters for this nebula's density field.

        freq  — spatial frequency multiplier (default 0.02)
        gain  — output gain (default 1.2; raise for denser cores)
        floor — density_floor subtracted before saturate (default 0.5)
        """
        self._fbm = (float(freq), float(gain), float(floor))

    def GetFbmDials(self):
        """Return (freq, gain, density_floor) as set by SetFbmDials or defaults."""
        return self._fbm

    def GetSeed(self):
        """Deterministic per-nebula seed tuple derived from the first sphere.

        Lazily evaluated on first call; returns (0,0,0)-based seed if no
        spheres have been added yet.
        """
        if self._seed is None:
            from engine.appc.nebula_density import seed_for
            if self._spheres:
                cx, cy, cz, _ = self._spheres[0]
            else:
                cx = cy = cz = 0.0
            self._seed = seed_for(cx, cy, cz)
        return self._seed


# R5's stock identities (native App layer Stage 4d; our design): MetaNebula's
# own IsObjectInNebula and GetDamage as defined, captured at import.
# native_combat._nebula_stock compares a class's
# against THESE, so a patch of MetaNebula's own method is not stock either:
# the native nebula tracker refuses it -- when the patch is made before the
# class's first mirror row registers. The verdict is cached per type at that
# registration (until native_combat.reset): a patch made after it is ignored
# (our design).
_STOCK_IS_OBJECT_IN_NEBULA = MetaNebula.__dict__["IsObjectInNebula"]
_STOCK_GET_DAMAGE = MetaNebula.__dict__["GetDamage"]


def MetaNebula_Create(r=0.0, g=0.0, b=0.0, visibility=0.0, sensor_density=0.0,
                      internal_tex="", external_tex=""):
    return MetaNebula(r, g, b, visibility, sensor_density,
                      internal_tex, external_tex)


def Nebula_Cast(obj):
    return obj if isinstance(obj, Nebula) else None


def MetaNebula_Cast(obj):
    return obj if isinstance(obj, MetaNebula) else None
