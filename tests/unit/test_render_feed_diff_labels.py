"""The render-feed differential names an iid by VALUE (Track D+E review
Minor 1): InstanceId is equal and hashed by (index, generation)
(native/src/host/instance_id_type.h), so a fresh object native code hands
back names the same ship as the scene's own; by id() it read "?" on one arm
(a spurious difference) or on both (equal for the wrong reason)."""
import _dauntless_host as _h

from tests.helpers import render_feed_diff as rfd


class _Ship:
    def __init__(self, name):
        self._name = name

    def GetName(self):
        return self._name


class _Session:
    def __init__(self, ship_instances):
        self.ship_instances = ship_instances


def test_enc_labels_a_fresh_equal_iid_by_its_ship():
    a, b = _h.InstanceId(1000, 0), _h.InstanceId(1001, 0)
    rfd._label_iids(_Session({_Ship("Alpha"): a, _Ship("Beta"): b}))
    fresh = _h.InstanceId(1000, 0)
    assert fresh is not a
    assert rfd._enc(fresh) == ("iid", "Alpha")
    assert rfd._enc((_h.InstanceId(1001, 0),)) == (("iid", "Beta"),)
    assert rfd._enc(_h.InstanceId(1002, 0)) == ("iid", "?")


def test_enc_light_labels_a_fresh_equal_iid_by_its_ship():
    a = _h.InstanceId(1000, 0)
    labels = rfd.iid_labels({_Ship("Alpha"): a})
    got = rfd._enc_light({"instance_id": _h.InstanceId(1000, 0)}, labels)
    assert got == (("instance_id", "Alpha"),)
    got = rfd._enc_light({"instance_id": _h.InstanceId(7, 7)}, labels)
    assert got == (("instance_id", "?"),)
