import pathlib
import re

from engine.appc.app_surface_generated import SURFACE, surface_of


def _derived(root="TGObject"):
    def anc(c):
        out = set()
        for b in SURFACE[c][0]:
            out |= {b} | anc(b)
        return out
    return [c for c in SURFACE if c == root or root in anc(c)]


def test_ptr_twins_are_excluded():
    assert SURFACE and not any(c.endswith("Ptr") for c in SURFACE)
    assert "ShipClass" in SURFACE and "ShipClassPtr" not in SURFACE


def test_counts_match_the_measured_dump():
    assert len(SURFACE) == 315
    derived = _derived()
    assert len(derived) == 211
    assert sum(len(surface_of(c)) for c in derived) == 16741
    assert len(set().union(*(surface_of(c) for c in derived))) == 1693
    assert sum(len(n) for _b, n in SURFACE.values()) == 2855


def test_tgobject_introduces_exactly_five():
    assert SURFACE["TGObject"] == ((), ("Destroy", "GetObjID", "GetObjType", "IsTypeOf", "Print"))


def test_spot_surfaces():
    assert "GetShields" in surface_of("ShipClass")
    assert "IsDead" not in surface_of("Planet")
    assert "IsDead" in surface_of("ShipClass")  # inherited from DamageableObject
    assert surface_of("TGObject") <= surface_of("ShipClass")


def test_no_dunders_and_bc_spelling():
    for _b, names in SURFACE.values():
        for n in names:
            assert not n.startswith("__") and n[0].isalpha()


def test_introduced_names_are_in_no_direct_base():
    for c, (bases, names) in SURFACE.items():
        for b in bases:
            assert not set(names) & surface_of(b), (c, b)


def test_agrees_with_the_q13b_probe_dump():
    path = (pathlib.Path(__file__).resolve().parents[2]
            / "tools/probes/results/q13b_method_surface.txt")
    probe = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"App\.(\w+)\.(\w+)$", line)
        if m:
            probe.setdefault(m.group(1), set()).add(m.group(2))
    for c in SURFACE:
        assert surface_of(c) <= probe.get(c, set()), c


def test_generator_output_is_byte_identical_to_the_checked_in_file():
    from tools.gen_app_surface import render
    path = (pathlib.Path(__file__).resolve().parents[2]
            / "engine/appc/app_surface_generated.py")
    assert path.read_text(encoding="utf-8") == render()


def test_a_class_naming_an_unknown_base_fails_with_its_name(monkeypatch):
    """A classes row whose direct base is not a non-Ptr class of the dump
    (an export drift) stops the generator naming both, not with a bare
    KeyError."""
    import pytest
    from tools import gen_app_surface as gen
    monkeypatch.setattr(gen, "load", lambda: (
        {"Known": {"A"}, "Child": {"A", "B"}},
        {"Known": (), "Child": ("Known", "Missing")}))
    with pytest.raises(ValueError, match="Child.*Missing"):
        gen.table()
