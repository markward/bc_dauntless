"""FROZEN ORACLE: SensorSubsystem's deleted Python band methods (C runtime
phase 2, T19b part B slice S1).

engine/appc/subsystems.py's `GetIdentificationTime`, `GetSensorRange`,
`_band_distance`, `_own_band`, `_probe_band`, `IsObjectNear`, `IsObjectFar`
and `IsObjectVisible`, copied verbatim at the commit that deleted them. The
methods are C now (native/src/host/subsystems_native.cc, rows of
methods/subsystem.def).

This copy is the REFERENCE: tests/unit/test_sensor_band_methods_native.py
compares the C with it, and tests/helpers/oracle_sensor_detection.py
`stand_in` puts it on the class for the differentials' reference arm (the C
methods call the C sensor queries directly, so without it the reference arm
would ask the kernel). Never edit it to match the C; the C changes to match
this.

What differs from the deleted text, and nothing else:
  * the methods are module functions taking the sensor first, and a call of
    another moved method (`self.GetSensorRange()`, `self._own_band(...)`,
    `ps._own_band(...)`) goes to this module's function: the helper names no
    longer exist on the class;
  * `_owner_ship` is `GetParentShip()` (its `_climb_to_ship` arm was dead:
    GetParentShip's C body climbs).
The sensor rule's names (`effective_sensor_range`, `can_detect`) are still
imported from engine.appc.sensor_detection at the call, as the methods did:
under `stand_in` they are the detection oracle's.
"""
from engine.appc.subsystems import _get_xyz
from engine.core.ids import implements

def _owner_ship(self):
    return self.GetParentShip()


def GetIdentificationTime(self) -> float:
    from engine.appc import sensor_dials
    return sensor_dials.get("identification_time_s")


def GetSensorRange(self) -> float:
    ship = _owner_ship(self)
    if ship is None:
        return 0.0
    from engine.appc.sensor_detection import effective_sensor_range
    return float(effective_sensor_range(ship))


def _band_distance(self, obj):
    ship = _owner_ship(self)
    if ship is None or obj is None:
        return None
    pset = ship.GetContainingSet()
    if pset is None or obj.GetContainingSet() is not pset:
        return None
    ox, oy, oz = _get_xyz(ship)
    tx, ty, tz = _get_xyz(obj)
    return ((tx - ox) ** 2 + (ty - oy) ** 2 + (tz - oz) ** 2) ** 0.5


def _own_band(self, obj, fraction) -> bool:
    d = _band_distance(self, obj)
    r = GetSensorRange(self)
    return d is not None and r > 0.0 and d <= r * fraction


def _probe_band(self, obj, fraction) -> bool:
    ship = _owner_ship(self)
    pset = ship.GetContainingSet() if ship is not None else None
    if pset is None or obj is None or obj.GetContainingSet() is not pset:
        return False
    for probe in self.probes():
        ps = probe.GetSensorSubsystem() if implements(probe, "GetSensorSubsystem") else None
        if (ps is not None and probe.GetContainingSet() is pset
                and _own_band(ps, obj, fraction)):
            return True
    return False


def IsObjectNear(self, obj) -> int:
    from engine.appc import sensor_dials
    nf = sensor_dials.get("near_fraction")
    return 1 if (_own_band(self, obj, nf) or _probe_band(self, obj, nf)) else 0


def IsObjectFar(self, obj) -> int:
    return 1 if (_own_band(self, obj, 1.0) or _probe_band(self, obj, 1.0)) else 0


def IsObjectVisible(self, obj) -> int:
    ship = _owner_ship(self)
    if ship is None or obj is None:
        return 0
    pset = ship.GetContainingSet()
    if pset is None or obj.GetContainingSet() is not pset:
        return 0
    from engine.appc.sensor_detection import can_detect
    return 1 if can_detect(ship, obj) else 0


#: What `stand_in` puts on SensorSubsystem, each under its own name.
METHODS = (GetIdentificationTime, GetSensorRange, IsObjectNear, IsObjectFar,
           IsObjectVisible)
