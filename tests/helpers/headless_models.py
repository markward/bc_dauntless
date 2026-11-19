"""Real hull models on headless render instances, for the contract vectors
(native App layer Stage 9+10, Task 0 review C2 / I6).

The mesh queries a damage, presentation or K2 rest body makes
(``ray_trace_mesh``, ``world_to_body``) must hit a REAL mesh: Tracks C3, D5
and E move those bodies into C, which calls the host's own binding bodies,
so a Python-scripted answer could not be replayed. :class:`Models` brings
the renderer up headless (``OPEN_STBC_HOST_HEADLESS``, ``init(1, 1)``),
loads stock hulls through the configured content root (``bc_assets``; the
test SKIPS when the install is missing, as every asset-backed test does),
places one instance per ship with the transform the host computes
(``host_loop._ship_world_matrix``, BC's 0.01 model scale) and shuts the
renderer down after. Our design (test plumbing).
"""
from __future__ import annotations

import os

import pytest

#: name -> (NIF, texture search dir), relative to the game root.
HULLS = {
    "galaxy": ("data/Models/Ships/Galaxy/Galaxy.nif",
               "data/Models/SharedTextures/FedShips/High"),
    "vorcha": ("data/Models/Ships/Vorcha/Vorcha.nif",
               "data/Models/Ships/Vorcha/High"),
}
MODEL_SCALE = 0.01


def _paths(hull):
    from tests.helpers import bc_assets
    nif, tex = HULLS[hull]
    nif_p = bc_assets.resolve_game_path(nif)
    tex_p = bc_assets.resolve_game_path(tex)
    if nif_p is None or not nif_p.is_file():
        pytest.skip("BC asset %s not available" % nif)
    if tex_p is None:
        tex_p = nif_p.parent
    return str(nif_p), str(tex_p)


class Models:
    """``with Models(mp) as m:`` the renderer up headless; ``m.place(ship,
    hull)`` a real instance of `hull` at `ship`'s transform (returns the
    InstanceId); ``m.stale()`` an id whose instance was destroyed."""

    def __init__(self, mp):
        self.mp = mp
        self.models = {}
        self.iids = []

    def __enter__(self):
        import _dauntless_host as _h
        self.mp.setenv("OPEN_STBC_HOST_HEADLESS", "1")
        _h.init(1, 1, "contract_vectors")
        return self

    def model(self, hull):
        import _dauntless_host as _h
        if hull not in self.models:
            self.models[hull] = _h.load_model(*_paths(hull))
        return self.models[hull]

    def place(self, ship, hull):
        import _dauntless_host as _h
        from engine import host_loop
        iid = _h.create_instance(self.model(hull))
        _h.set_world_transform(iid, host_loop._ship_world_matrix(
            ship, MODEL_SCALE))
        self.iids.append(iid)
        return iid

    def move(self, ship, iid):
        """Re-place `iid` at `ship`'s current transform."""
        import _dauntless_host as _h
        from engine import host_loop
        _h.set_world_transform(iid, host_loop._ship_world_matrix(
            ship, MODEL_SCALE))

    def stale(self, hull="galaxy"):
        import _dauntless_host as _h
        iid = _h.create_instance(self.model(hull))
        _h.destroy_instance(iid)
        return iid

    def __exit__(self, *exc):
        import _dauntless_host as _h
        for iid in self.iids:
            try:
                _h.destroy_instance(iid)
            except Exception:                               # noqa: BLE001
                pass
        self.iids = []
        _h.shutdown()
        return False
