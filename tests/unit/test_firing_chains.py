"""Tests for weapon firing-chain state and group resolution.

Covers WeaponSystem._firing_chain_mode, _group_fire_mode, _last_group_fired,
_target_list, and the resolution helpers _active_chain_groups() and
_resolve_working_group().
"""
from tests.helpers import sub_members as _sm

import pytest
from engine.appc.weapon_subsystems import WeaponSystem, PhaserBank
from engine.appc.properties import WeaponSystemProperty


def _system_with_chains(raw="0;Single;123;Dual;53;Quad"):
    sys_ = WeaponSystem("Torpedoes")
    prop = WeaponSystemProperty("Torpedoes")
    prop.SetFiringChainString(raw)
    sys_.SetProperty(prop)
    return sys_


def test_chain_mode_clamps_to_chain_count():
    sys_ = _system_with_chains()
    sys_.SetFiringChainMode(2)
    assert sys_.GetFiringChainMode() == 2
    sys_.SetFiringChainMode(99)          # BC clamps below chain count
    assert sys_.GetFiringChainMode() == 2
    sys_.SetFiringChainMode(-1)
    assert sys_.GetFiringChainMode() == 0


def test_active_chain_groups_ordered_and_group0_fallback():
    sys_ = _system_with_chains()
    sys_.SetFiringChainMode(2)           # "Quad" -> [5, 3] (authored order)
    assert sys_._active_chain_groups() == [5, 3]
    bare = WeaponSystem("NoChains")      # no property / empty chain string
    assert bare._active_chain_groups() == [0]


def test_quad_chain_sweeps_authored_order_not_shipped_ascending_bitmask():
    """Pins a DELIBERATE Dauntless-vs-shipped-BC divergence, not a bug.

    Decompiled stbc.exe (docs/superpowers/specs/2026-07-15-bc-faithful-
    weapon-dispatch-design.md §9) settles how BC's C++ actually parses and
    sweeps ``FiringChainString``:

      - Parse is per-digit, CONFIRMED: ``WeaponSystem::BuildFiringChains``
        @ 0x00585020 (called from Ship_SetupProperties) walks the chain
        string char-by-char, setting bit ``1<<(d-1)`` per digit ``d``.
        Galaxy's ``"0;Single;123;Dual;53;Quad"`` compiles to stored dwords
        0, 7, 20 -- so "53" collapses to the bitmask {3, 5} with the
        authored ORDER destroyed at parse time; only the FiringChain
        node's ``+4`` name field still carries "Quad".
      - Sweep is ascending-bit, NOT authored order: ``GetNextGroup`` @
        0x00586250 scans the stored bitmask low-to-high (wrap via
        ``GetFirstGroup`` @ 0x00586220), and ``LastGroupFired`` resets to
        -1 on every fruitless full sweep -- during the 0.5s inter-volley
        stagger every sweep IS fruitless, so each volley re-seeds at the
        LOWEST group in the mask. For stock Quad (mask 20 = groups {3, 5})
        that means shipped BC fires group 3 -- the AFT pair -- before
        group 5, the four FORWARD tubes -- inverting the author's evident
        "forward quad first" intent implied by writing the chain digits as
        "53" rather than "35".

    Dauntless's ruling (Mark, intent-over-shipped -- the same shape as the
    skew-salvo wire in spec §5, where BC's own SDK docs describe a
    mechanism retail shipped disconnected): keep the per-digit ORDERED-LIST
    reading, so Quad's active groups stay ``[5, 3]`` and the very first
    resolved working group -- from the -1 "no prior fire" sentinel -- is 5,
    the forward tubes, not shipped's aft-first 3. Shipped's ascending-scan-
    with-reset is the documented bug-compatible alternative; it is NOT
    implemented here. Do not "fix" this test toward the binary.
    """
    sys_ = _system_with_chains()
    sys_.SetFiringChainMode(2)           # "Quad" chain ("53" authored digits)
    assert sys_._active_chain_groups() == [5, 3]      # authored order preserved
    assert _sm.get(sys_, '_last_group_fired') == -1               # fresh system, no prior fire
    # The first working group the walk resolves (5, forward quad first, not
    # aft) is the kernel's now (fire control native only, M3): its
    # resume-from-the-chain's-head rule is K1.GroupWalkAdvancesOnDryGroup's
    # (native/tests/combat/k1_fire_control_test.cc).


def test_phaser_bank_is_member_of_group():
    """PhaserBank derives from WeaponSystem and should inherit IsMemberOfGroup."""
    bank = PhaserBank("b")
    # Group 0 is always a member
    assert bank.IsMemberOfGroup(0) == 1
    # With no property, should not be member of group 1+
    assert bank.IsMemberOfGroup(1) == 0
    # Set groups bitmask
    prop = bank.GetProperty()
    if prop is None:
        from engine.appc.properties import WeaponProperty
        prop = WeaponProperty("b")
        bank.SetProperty(prop)
    prop.SetGroups(1)  # bit 0 set -> group 1 member
    assert bank.IsMemberOfGroup(1) == 1
    assert bank.IsMemberOfGroup(2) == 0
    # Set bit 1 for group 2
    prop.SetGroups(2)
    assert bank.IsMemberOfGroup(1) == 0
    assert bank.IsMemberOfGroup(2) == 1


def test_torpedo_system_set_single_fire_is_real_base_surface():
    """SetSingleFire must live on the WeaponSystem BASE, not only on
    _HeldFireWeaponSystem: ships.py's property→system copy calls it on every
    system type behind a hasattr guard that is always true through the _Stub,
    so a TorpedoSystem-only miss silently dropped the authored value (stub
    heatmap rank 33 — resolved 2026-07-15). Stock torpedo hardpoints author
    SetSingleFire(0), masking the miss by coincidence."""
    from engine.appc.weapon_subsystems import TorpedoSystem
    sys_ = TorpedoSystem("Torpedoes")
    assert sys_.GetSingleFire() == 0
    sys_.SetSingleFire(1)
    assert _sm.get(sys_, '_single_fire') == 1
    assert sys_.GetSingleFire() == 1
    sys_.SetSingleFire(0)
    assert sys_.GetSingleFire() == 0


def test_active_chain_groups_reads_the_mode_after_the_chains_length():
    """A property that is no App class (a test double, a template's data
    bag) is asked for its chains by attribute, so the list can be a subclass
    whose `__len__` runs Python: here it moves the system's row and changes
    its chain mode. The mode is read from the row AFTER the length
    (checkpoint A sweep A9a fix round 1, M2)."""
    import _dauntless_host as _h
    from engine.appc import native_combat
    from tests.helpers import row_growth

    sys_ = WeaponSystem("Torpedoes")
    state = {"armed": False, "lens": 0, "keep": []}
    row_growth.prepare(_h.handle_of(sys_), lambda: WeaponSystem("Filler"),
                       state["keep"])

    class _Chains(list):
        def __len__(self):
            state["lens"] += 1
            if state["armed"] and state["lens"] == 2:     # 1: the truth test
                state["armed"] = False
                state["moved"] = row_growth.grow_until_moved(
                    _h.handle_of(sys_), lambda: WeaponSystem("Filler"),
                    state["keep"])
                sys_.SetFiringChainMode(1)
            return list.__len__(self)

    class _Bag:
        def GetFiringChains(self):
            return _Chains([("Single", [1, 2, 3]), ("Dual", [5, 3])])

    native_combat.configure({})
    try:
        sys_.SetProperty(_Bag())
        assert _h.handle_of(sys_) is not None
        assert sys_._active_chain_groups() == [1, 2, 3]
        state["lens"] = 0
        state["armed"] = True
        assert sys_._active_chain_groups() == [5, 3]
        assert state["moved"]
    finally:
        native_combat.reset()
