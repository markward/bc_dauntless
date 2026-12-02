"""The orientation check the decal tests assert with (moved out of
engine/ui/decal_editor.py in hygiene Task 5, unchanged: no engine code
asked it)."""


def chirality_ok(p) -> bool:
    """True iff placement `p` reads correctly from outside the hull:
    (u_axis x v_axis) . normal < 0."""
    u, v, n = p.u_axis, p.v_axis, p.normal
    cross = (u[1] * v[2] - u[2] * v[1],
             u[2] * v[0] - u[0] * v[2],
             u[0] * v[1] - u[1] * v[0])
    return cross[0] * n[0] + cross[1] * n[1] + cross[2] * n[2] < 0.0
