"""Give every ship in the scene a rig, so the native subsystem stage's
ARTICULATION piece steps every ship (native since Stage 3c Task 12; a
rigless ship's piece does nothing) and the driver's after-walk Python (the
render push, pose_sink) runs for each while its parts swing."""
import App

from engine.appc import articulated_part, articulation
from engine.appc.ship_iter import iter_non_rock_ships


def rig_all_ships():
    """Snapshot a one-part rig for each ship's leaf; returns the previous
    snapshot table for `articulated_part.restore`."""
    before = dict(articulated_part._BY_LEAF)
    for leaf in sorted({articulation.leaf_for(s)
                        for s in iter_non_rock_ships()}):
        part = articulated_part.ArticulatedPartProperty_Create("test wing")
        part.SetStateAngle("cruise", 10.0)
        part.SetStateAngle("red", 40.0)
        App.g_kModelPropertyManager.RegisterLocalTemplate(part)
        articulated_part.snapshot_for_leaf(leaf)
    return before
