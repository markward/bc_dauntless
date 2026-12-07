"""The host must push DOF params from the same place it sets the camera.

This is the seam where a feature silently dies: the solver can be perfect and
the shader can be perfect, and if nothing calls set_dof_params the effect
simply never happens with every test still green.
"""
import ast
import pathlib

HOST_LOOP = pathlib.Path(__file__).resolve().parents[2] / "engine" / "host_loop.py"


def _block_of_each_call(node, out, block=None):
    """Map every Call in `node` to the innermost statement list containing it.

    Recurses outer-block-first, so a nested block overwrites the provisional
    outer assignment and each call ends up owned by its TIGHTEST block.
    """
    for field in ("body", "orelse", "finalbody"):
        lst = getattr(node, field, None)
        if not isinstance(lst, list):
            continue
        for stmt in lst:
            if not isinstance(stmt, ast.stmt):
                continue
            for sub in ast.walk(stmt):
                if isinstance(sub, ast.Call):
                    out[id(sub)] = id(lst)
            _block_of_each_call(stmt, out)
    return out


def _block_owners(node, out, containing=None):
    """Map every statement list to (the list containing its owner, the owner
    statement, the field) -- how a block is walked up to its enclosing one."""
    for field in ("body", "orelse", "finalbody"):
        lst = getattr(node, field, None)
        if not isinstance(lst, list):
            continue
        out[id(lst)] = (containing, node, field)
        for stmt in lst:
            if isinstance(stmt, ast.stmt):
                _block_owners(stmt, out, id(lst))
    return out


def _is_director_gate(owner, field):
    """`if _cine_pose is None:` body -- the cinematic director (spec
    2026-12-04 §6) skips the Python DOF solve on the frames it draws, since
    it writes DOF natively. The only branch the push may sit under."""
    if not (isinstance(owner, ast.If) and field == "body"):
        return False
    t = owner.test
    return (isinstance(t, ast.Compare)
            and isinstance(t.left, ast.Name) and t.left.id == "_cine_pose"
            and len(t.ops) == 1 and isinstance(t.ops[0], ast.Is)
            and isinstance(t.comparators[0], ast.Constant)
            and t.comparators[0].value is None)


def _calls_named(tree, name):
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            if ((isinstance(fn, ast.Attribute) and fn.attr == name)
                    or (isinstance(fn, ast.Name) and fn.id == name)):
                out.append(node)
    return out


# Every SPACE camera reaches the renderer through host_loop._push_space_camera
# (render space: eye/target minus the render origin, system-frames Plan 3
# Task 6), so that is the call the exterior-solve structure is read from.
SPACE_CAMERA = "_push_space_camera"


def test_host_loop_pushes_dof_params():
    tree = ast.parse(HOST_LOOP.read_text(encoding="utf-8"))
    assert _calls_named(tree, "set_dof_params"), (
        "host_loop never calls r.set_dof_params -- DOF would be inert"
    )


def test_dof_push_sits_in_the_same_block_as_the_exterior_set_camera():
    """The push must run beside the exterior camera solve, not in some
    unrelated branch: it needs THAT frame's eye position to measure the
    subject, and `eye` is a local of the block they share.

    Asserted STRUCTURALLY -- same innermost statement list -- rather than as a
    line-distance budget. The budget version was a proxy for this, and a bad
    one in both directions: it tripped on a comment added between the two
    calls while nothing moved branch, and it could not tell the exterior
    solve from the bridge one except by accident of spacing. This check can
    tell them apart by construction, and no amount of prose between the calls
    can break it.

    The one sanctioned nesting is the cinematic director's gate: the push may
    sit inside `if _cine_pose is None:` blocks directly in the camera's block
    (the director writes DOF natively on the frames it draws). Any other
    branch between them -- or the push leaving the block -- still fails.
    The camera is the EXTERIOR one: its eye argument is the frame's `eye`.
    """
    tree = ast.parse(HOST_LOOP.read_text(encoding="utf-8"))
    blocks = _block_of_each_call(tree, {})
    owners = _block_owners(tree, {})
    exterior = [c for c in _calls_named(tree, SPACE_CAMERA)
                if len(c.args) > 1 and isinstance(c.args[1], ast.Name)
                and c.args[1].id == "eye"]
    assert len(exterior) == 1, "expected one exterior _push_space_camera(r, eye, ...)"
    cam_block = blocks[id(exterior[0])]
    dofs = _calls_named(tree, "set_dof_params")
    assert dofs, "no set_dof_params call"
    for dof in dofs:
        b = blocks[id(dof)]
        while b != cam_block:
            containing, owner, field = owners[b]
            assert _is_director_gate(owner, field), (
                "set_dof_params does not share a block with the exterior "
                "set_camera (only the director's `if _cine_pose is None:` "
                "may sit between them)"
            )
            b = containing


def test_the_bridge_camera_solve_is_a_different_block():
    """Guards the test above from degenerating into a tautology. host_loop has
    more than one set_camera; if they all shared one block, the check would
    pass no matter where the DOF push sat. The bridge solve is deliberately
    elsewhere, so the set intersection above is load-bearing."""
    tree = ast.parse(HOST_LOOP.read_text(encoding="utf-8"))
    blocks = _block_of_each_call(tree, {})
    cam_blocks = {blocks[id(c)] for c in _calls_named(tree, SPACE_CAMERA)}
    assert len(cam_blocks) > 1, (
        "every set_camera shares one block -- the same-block assertion above "
        "no longer distinguishes the exterior solve from any other"
    )


def test_host_loop_constructs_a_focus_solver():
    src = HOST_LOOP.read_text(encoding="utf-8")
    assert "FocusSolver()" in src, "no FocusSolver constructed"


def test_focus_solver_assignment_is_module_level_not_local():
    """_focus_solver must be a top-level module attribute, not a local built
    inside some function or class -- that is exactly the property the dev
    keybindings depend on. dev_keybindings resolves it via
    getattr(host_loop, "_focus_solver", None); if the assignment moved inside
    def run(...) (or any other function/class body), that getattr would
    silently and permanently return None and the live tuning keys would do
    nothing, with every other test still green.

    Checking `ast.parse(...).body` (not `ast.walk`) is the point: walk finds
    an assignment nested arbitrarily deep, which is exactly what this test
    must reject.
    """
    tree = ast.parse(HOST_LOOP.read_text(encoding="utf-8"))
    top_level_assigned_names = set()
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    top_level_assigned_names.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            top_level_assigned_names.add(node.target.id)

    assert "_focus_solver" in top_level_assigned_names, (
        "_focus_solver is not assigned at module scope -- "
        "dev_keybindings' getattr(host_loop, '_focus_solver', None) "
        "would silently and permanently return None"
    )
