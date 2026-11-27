"""Release an AI tree at the moment BC deletes it.

BC deletes a ship's AI tree with the ship, and deletes a replaced or cleared
tree at SetAI / ClearAI(bDelete=1) (decompile, unreviewed; ClearAI(0, pAI)
keeps it, SDK-forced: Bridge/HelmMenuHandlers.py:2323-2325). The C++ nodes
and ConditionScripts go, each releasing its Python script instance, so from
that instant none of them handles an event, fires a timer or watches a
proximity sphere, and each SDK condition's __del__ runs.

Ours used to keep all of it forever (the strong id registry held the ship),
which leaked but was at least deterministic. Freed only by the cyclic GC,
the tree would keep reacting until a collection that allocation noise can
move -- tests/integration/test_presentation_rng_falsifier.py saw an AI timer
reach a dead condition in one arm and not the other; and a replaced tree's
ConditionIncomingTorps conditions were rooted for the whole session by the
SDK's module global g_dInternalInstances. So the release is explicit, here,
at those delete points: the script instances are dropped, the wrappers
they own stop dispatching to them, their broadcast handlers are removed and
their time-slice processes stopped. What the GC later collects can no longer
do anything.
"""
from __future__ import annotations


import _dauntless_host as _h


# The release is C (Ruling OVR-1 slices 4e-i and 4e-ii;
# native/src/host/ai_teardown_native.h, which states each body statement
# for statement): these names are its bindings, for Python callers. Native
# callers (the death walk's _mark_dead, ShipClass's SetAI / ClearAI
# retirement, the delete broadcast) call the C functions directly, so a
# patch of these module attributes changes Python callers only.
#
# release_tree(root, spare=None): release the AI tree under `root`, as BC
# deletes it: every node drops its script and preprocessing instance and its
# two native memos, every ConditionalAI stops handling its conditions, and
# each condition no handler outside the released nodes still watches drops
# its script instance, and so does each condition a released instance
# watches only through its own ConditionEventCreator (our design). Then
# their wrappers, broadcast handlers and processes are silenced. `spare`
# (SetAI passes the new tree): whatever it reaches is left whole, and the
# rest of `root`'s tree is released (a graft without ClearAI(0, old) first:
# DauntlessWings.WrapTree(pShip, pShip.GetAI()), a mod's
# `new.AddAI(ship.GetAI(), 2)`; our design). The instances die (and run the
# SDK's __del__) as the C frame releases the list holding them, last
# appended first, the last instance read after it
# (tests/unit/test_ai_teardown_free_order.py). Releasing a released tree
# does nothing.
release_tree = _h.ai_teardown_release_tree

# tear_down(ship): release `ship`'s AI tree and detach it (ShipClass's C
# GetAI and detach: never an override of GetAI, Ruling OVR-1; the detach
# retires nothing and posts no ET_AI_DONE). A no-op for a ship with no AI.
tear_down = _h.ai_teardown_tear_down

# silence(owners): stop every wrapper, broadcast handler and time-slice
# process that belongs to one of `owners`, an owner matched by identity or
# by its __dict__ (the native SelectTarget binding is an alias object
# sharing the SDK instance's __dict__); the event manager's method handlers
# filtered through the C filter, never a patch of RemoveBroadcastHandlersIf.
silence = _h.ai_teardown_silence
