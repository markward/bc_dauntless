"""Real sets as the AI roster, for scheduler and walk tests.

Since native App layer Stage 3c Task 10 (spec 2026-11-14 5.2) the AI roster
is read from the native set index, in ``iter_non_rock_ships``' order: a ship
is ticked only while a set in ``App.g_kSetManager._sets`` holds it, and only
a ShipClass (the index's ship flag) that is not a rock. So a test's ship must
be a real ShipClass in a real set; a patched ``iter_non_rock_ships`` or a
fake ship object is no longer seen by the native roster (the frozen oracle,
tests/helpers/ai_walker_oracle.py, still walks ``iter_non_rock_ships``,
which reads the same sets)."""


def roster_sets(mp, layout):
    """Make `layout`, ``((set name, [ship, ...]), ...)``, the whole of
    ``App.g_kSetManager._sets``, in that order, for the length of `mp` (a
    MonkeyPatch; its undo restores the manager's own dict and pushes its
    order again). Each ship is added under its own name. Returns
    ``{set name: SetClass}``."""
    import App
    made = {}
    for name, _ships in layout:
        pSet = App.SetClass_Create()
        pSet.SetName(name)
        made[name] = pSet
    mp.setattr(App.g_kSetManager, "_sets", dict(made))
    for name, ships in layout:
        for ship in ships:
            ident = ship.GetName()
            if ident in made[name]._objects:
                raise ValueError("roster_sets: two ships named %r in set %r"
                                 % (ident, name))
            made[name].AddObjectToSet(ship, ident)
    return made
