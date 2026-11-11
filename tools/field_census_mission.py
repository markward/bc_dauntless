"""combat_stress with the field census armed (tools/field_census.py).

DAUNTLESS_MISSION=tools.field_census_mission runs engine.dev_missions.combat_stress
unchanged and arms the census after its Initialize. Dev tool only.
"""
from engine.dev_missions import combat_stress as _cs
from engine.dev_missions.combat_stress import *  # noqa: F401,F403 -- the mission's hooks


def Initialize(pMission):
    result = _cs.Initialize(pMission)
    from tools import field_census
    field_census.arm()
    return result
