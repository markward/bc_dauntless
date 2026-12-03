"""The kernels release the GIL around exactly their compute call (kernels
off the lock, Task 3; spec docs/superpowers/specs/
2026-11-03-kernels-off-the-lock-design.md goal 3, lock map §5).

Revised deliberately from phase 1b's guard (controller ruling J), which
banned any release in the K1 bindings: a mirror row could then be freed by a
finalizer on another thread mid-read. Task 2 made frees wait for a drain and
queued off-main pushes, so the compute may now run without the lock -- but
ONLY the compute. Everything around it in a binding is CPython (the
applier, the queue appends, the record tuple; K1's walk check and launch
check went with fire control's Python copy, fire control native only, M3)
and must keep the GIL.

A released GIL around the wrong code cannot be caught by a behavioural test
(the race needs a second thread to run at the wrong microsecond), so this
guards the source:

- each of K0-K3's next() bindings, K3's apply_hits, kernel M's steps and
  the subsystem stage's walk (combat_subsys_run, Stage 3d) makes ONE
  released_compute call whose lambda is nothing but the kernel call -- K1's
  through the one shared step function, k1_step (Stage 5b: combat_k1_next
  and the C K1 session both call it, FUNCTIONS below);
- the helper releases the GIL before it opens the compute timer (the span
  never counts the re-acquire) and runs only the compute under it;
- no combat_* binding releases the GIL any other way, and can_detect keeps
  it (a single short call: spec §2 goal 3). K4 releases since native App
  layer Stage 11+12 Task B2 (spec 2026-11-20 §5.2 B2: its input, the step
  scan, is the native roster read);
- outside the helper, the only releases are the named BLOCKING_WAITS: a
  binding that blocks on another thread or the OS (pick_folder's modal
  panel; a render_call waiting for the render thread) releases around that
  ONE call and nothing else.

The behavioural half (the release really happens; a throw re-acquires) is
tests/unit/test_native_gil_release.py.
"""
import re

import pytest

from tests.helpers import host_sources

HOST = host_sources.HOST
# The file that holds namespace kbind (_kbind_body reads its span in that
# one file; a split slice that moves kbind names its new file here).
_KBIND_FILE = "kernel_bindings.cc"
# The file that holds namespace k1session (the same kind of read).
_K1SESSION_FILE = "k1_session_bindings.cc"

# binding -> (its ComputeSite, the one compute call the release wraps)
RELEASED = {
    "combat_k0_next": ("K0", "cb::k0_session().next()"),
    "combat_k2_next": ("K2", "cb::k2_kernel().next()"),
    "combat_k3_next": ("K3", "cb::k3_kernel().next()"),
    "combat_k3_apply_hits": (
        "K3Hits", "cb::k3_kernel().apply_hits(p, out)"),
    "combat_motion_step": (
        "Motion", "cb::motion_step(cb::mirror(), dauntless::transform_store(), "
                  "rows, player, dt, begin, resume)"),
    "combat_rock_drift_step": (
        "Motion", "cb::drift_rows(cb::mirror(), dauntless::transform_store(), "
                  "rows, dt, begin)"),
    "combat_motion_step_rows": (
        "Motion", "cb::motion_step(cb::mirror(), dauntless::transform_store(), "
                  "rows, player, dt, begin, resume)"),
    # The subsystem stage's walk (native App layer Stage 3d, Task 5).
    "combat_subsys_run": (
        "Subsystems", "cb::subsystems::run(cb::mirror(), ships, dt)"),
    # The environment stages (native App layer Stage 11+12 Task B1, spec
    # 2026-11-20 §5.2 B1): gather, ONE release around the library call,
    # apply.
    "combat_defensive_cloak_step": (
        "Cloak", "cb::defensive_cloak::step(cb::mirror(), ships.rows, dt, "
                 "dev)"),
    "combat_warp_states_step": (
        "WarpStates", "cb::warp_in::warp_in_step_all(cb::mirror(), "
                      "dauntless::transform_store(), ships.rows, dt)"),
    "combat_nebula_step": (
        "Nebula", "cb::nebula::step(cb::mirror(), members, dt)"),
    "combat_radiation_step": (
        "Radiation", "cb::radiation::step(cb::mirror(), members, dt, mult)"),
    "combat_tractor_force_step": (
        "Tractors", "cb::tractor_force_step(cb::mirror(), "
                    "dauntless::transform_store(), ships.rows, dt)"),
    # K4 over the step scan (Stage 11+12 Task B2, spec 2026-11-20 §5.2 B2).
    "combat_k4_eligible": (
        "K4", "cb::k4_eligible(cb::mirror(), cb::step_scan(), player, "
              "max_count, prox_w, size_w)"),
    # The collision step (Stage 11+12 Task C1, spec 2026-11-20 §6.2 C1,
    # ruling 5): begin's overlays and snapshot. Each segment of the pair
    # walk between stops is coll_next_step's (FUNCTIONS; Task C4).
    "combat_coll_begin": (
        "Collisions", "cb::collision_step().begin(std::move(roster), "
                      "std::move(frames), k, dt, resolve_pairs, "
                      "npc_shields_off, player)"),
}

# free function -> (its ComputeSite, the one compute call the release
# wraps): the shared steps the bindings call (Stage 5b: K1's step serves
# combat_k1_next and the C K1 session, k1_session_bindings.cc k1session).
FUNCTIONS = {
    "k1_step": ("K1", "cb::k1_kernel().next()"),
    # One segment of the collision walk (Stage 11+12 Task C4): the C stop
    # loop (collision_stops.cc collisions_run) and combat_coll_next.
    "coll_next_step": ("Collisions", "cb::collision_step().next()"),
}

# Any of these inside a binding would release (or let pybind release) the
# GIL outside released_compute.
_RELEASE_TOKENS = ("gil_scoped_release", "Py_BEGIN_ALLOW_THREADS",
                   "PyEval_SaveThread", "call_guard")


def _strip(text):
    """`text` with comments and string literals blanked (same length), so a
    bracket or a token inside one is not code."""
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif text.startswith("/*", i):
            j = text.index("*/", i) + 2
            out.append(re.sub(r"[^\n]", " ", text[i:j]))
            i = j
        elif c == '"' or (c == "'" and not text[i - 1].isalnum()):
            j = i + 1
            while text[j] != c:
                j += 2 if text[j] == "\\" else 1
            out.append(c + " " * (j - i - 1) + c)
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _call_span(code, start):
    """[start, end) of the bracketed call whose "(" is the first after
    `start`, brackets balanced."""
    i = code.index("(", start)
    depth = 0
    for j in range(i, len(code)):
        if code[j] in "([{":
            depth += 1
        elif code[j] in ")]}":
            depth -= 1
            if depth == 0:
                return start, j + 1
    raise AssertionError("unbalanced call at %d" % start)


@pytest.fixture(scope="module")
def source():
    """The split set (host_sources.SPLIT: every file host_bindings.cc is
    split into) as one text, raw and stripped: a count or a unique match
    reads the same wherever a slice moved the code."""
    text = host_sources.text()
    return text, _strip(text)


def _bindings(source):
    """{name: (code, raw)} for every m.def("combat_...") binding and the
    sensor kernel's ("sensor_kernel_...", renamed off the prefix in T20
    slice 20k-c): its whole m.def(...) call, stripped and raw. A binding
    that IS a kernel binding's body (`&dauntless::host::kbind::<fn>`, T20
    slice 20-I1a: the native drivers call the body, kernel_drivers.h), or
    a lambda that checks the main thread and then calls that body alone
    (the final review's m2: the check is the binding's, the drivers check
    first themselves; nothing after the call, Ruling T20-48 M4), reads as
    that body, so the binding's code is still the code it runs after the
    check."""
    text, code = source
    out = {}
    for m in re.finditer(r'm\.def\("((?:combat|sensor_kernel)_\w+)"', text):
        s, e = _call_span(code, m.start())
        k = (re.search(r"&dauntless::host::kbind::(\w+)\b", code[s:e]) or
             re.search(r"\{\s*dauntless::host::store_offmain::require_main\("
                       r'"[^"]*"\);\s*(?:return\s+)?dauntless::host::kbind::'
                       r"(\w+)\([^;{}]*\);\s*\}", code[s:e]))
        out[m.group(1)] = (_kbind_body(source, k.group(1)) if k
                           else (code[s:e], text[s:e]))
    return out


def _kbind_body(source, name):
    """(code, raw) of the kernel binding body `name`'s definition in
    namespace kbind (_KBIND_FILE, read on its own: the namespace's span is
    one file's), stripped and raw."""
    text, code = _source_of(_KBIND_FILE)
    ns = code.index("namespace dauntless::host::kbind {")
    # (The closing comment is blanked in `code`; the offsets are equal.)
    end = text.index("}  // namespace dauntless::host::kbind", ns)
    found = [m for m in re.finditer(r"\b%s\([^;{]*\) \{" % re.escape(name),
                                    code[ns:end])]
    assert len(found) == 1, (name, len(found))
    start = ns + found[0].end() - 1
    depth = 0
    for j in range(start, len(code)):
        if code[j] == "{":
            depth += 1
        elif code[j] == "}":
            depth -= 1
            if depth == 0:
                return code[start:j + 1], text[start:j + 1]
    raise AssertionError("unbalanced body: %s" % name)


def _function(source, name):
    """(code, raw) of the free function `name`'s whole body, stripped and
    raw (the definition must be unique)."""
    text, code = source
    found = [m for m in re.finditer(r"\b%s\(\) \{" % re.escape(name), code)]
    assert len(found) == 1, (name, len(found))
    start = found[0].end() - 1
    depth = 0
    for j in range(start, len(code)):
        if code[j] == "{":
            depth += 1
        elif code[j] == "}":
            depth -= 1
            if depth == 0:
                return code[start:j + 1], text[start:j + 1]
    raise AssertionError("unbalanced body: %s" % name)


def _norm(s):
    """Whitespace collapsed to one space, and none kept just inside a
    bracket, so a reflowed call (a break after "(") reads like its one-line
    form. Only layout is tolerated: any extra token still shows."""
    s = re.sub(r"\s+", " ", s).strip()
    return re.sub(r"([(\[]) | ([)\]])", r"\1\2", s)


@pytest.mark.parametrize("name", sorted(RELEASED) + sorted(FUNCTIONS))
def test_the_release_wraps_exactly_the_compute_call(source, name):
    if name in FUNCTIONS:
        site_name, call = FUNCTIONS[name]
        code, raw = _function(source, name)
    else:
        site_name, call = RELEASED[name]
        code, raw = _bindings(source)[name]
    sites = [m.start() for m in re.finditer(r"\breleased_compute\(", code)]
    assert len(sites) == 1, (name, len(sites))
    s, e = _call_span(code, sites[0])
    site = _norm(raw[s:e])
    pattern = (r"released_compute\( ?ComputeSite::%s, ?\[[^\]]*\] ?(\(\) ?)?"
               r"\{ ?return %s; ?\} ?\)$" % (site_name,
                                               re.escape(_norm(call))))
    assert re.match(pattern, site), (name, site)


def test_k1_applies_after_the_release(source):
    """K1's CPython around its compute -- the queue appends after it --
    stays outside the released lambda, and nothing runs before it: the walk
    check's scan and the launch recheck went with fire control's Python
    copy (fire control native only, M3), and the write apply with the
    weapon write-back (Stage 3b: K1 writes the rows only). The step is
    the shared k1_step (Stage 5b)."""
    code, _raw = _function(source, "k1_step")
    at = code.index("released_compute(")
    s, e = _call_span(code, at)
    assert code.index("k1_append_entries(") > e
    for gone in ("k1_scan(", "k1_launch_recheck(", "applier.apply("):
        assert gone not in code, gone
    assert code.index("k1_append_entries(") > at


def test_the_collision_walks_two_callers_step_through_the_shared_function(
        source):
    """combat_coll_next and the C stop loop (collision_stops.cc, a unit of
    its own) both run a segment of the walk through coll_next_step (Stage
    11+12 Task C4): the Collisions site is released only there and in
    begin's binding."""
    _text, code = source
    binding, _raw = _bindings(source)["combat_coll_next"]
    assert "coll_next_step()" in binding
    assert "released_compute" not in binding
    assert len(re.findall(r"released_compute\(\s*ComputeSite::Collisions\b",
                          code)) == 2
    stops = (HOST / "collision_stops.cc").read_text()
    assert "coll_next_step()" in stops
    assert "released_compute" not in stops


def test_k1s_two_callers_step_through_the_shared_function(source):
    """combat_k1_next and the C K1 session (k1session) both run the session
    through k1_step, and K1's compute site is released nowhere else."""
    _text, code = source
    binding, _raw = _bindings(source)["combat_k1_next"]
    assert "k1_step()" in binding and "released_compute" not in binding
    # The namespace's span, in the one file that holds it (_K1SESSION_FILE).
    own_text, own_code = _source_of(_K1SESSION_FILE)
    m = re.search(r"\bnamespace k1session \{", own_code)
    assert m, "no k1session namespace"
    # Its end is marked by a comment: found in the raw text (the stripped
    # code is the same length).
    session = own_code[m.end():own_text.index("}  // namespace k1session", m.end())]
    assert "k1_step()" in session
    assert "released_compute" not in session
    # (compute_kernel's table also names the site: only releases count.)
    assert len(re.findall(r"released_compute\(\s*ComputeSite::K1\b",
                          code)) == 1


def test_k2_and_k3_cpython_stays_outside_the_release(source):
    """K2's and K3's CPython -- the entry appends, their operands resolved
    -- runs after the release; no write apply is left (Stage 3d: the rows
    own every value a pulse or hit writes)."""
    b = _bindings(source)
    code = b["combat_k2_next"][0]
    at = code.index("released_compute(")
    assert code.index("k2_not_delivering(") < at
    for after in ("k1_append_entries(", "damage_append_held("):
        assert code.index(after) > at, after
    code = b["combat_k3_apply_hits"][0]
    at = code.index("released_compute(")
    assert code.index("k2_pulse_ctx(") < at
    assert code.index("damage_append_held(") > at
    for name in ("combat_k2_next", "combat_k3_apply_hits"):
        assert ".apply(" not in b[name][0], name


_ENV_STAGES = {
    # binding -> (CPython that gathers before the release, CPython that
    # applies after it)
    "combat_defensive_cloak_step": (("roster::handles_of(",),
                                    ("append_native(", "py::dict")),
    "combat_warp_states_step": (("roster::handles_of(",),
                                ("py::list", ".append(")),
    "combat_nebula_step": (("si::key_of(", "ix.record("),
                           ("append_native(", "py::dict")),
    "combat_radiation_step": (("si::key_of(", "ix.record("),
                              ("append_native(", "py::dict")),
    "combat_tractor_force_step": (("roster::handles_of(",),
                                  ("py::list", "py::make_tuple(")),
}


@pytest.mark.parametrize("name", sorted(_ENV_STAGES))
def test_environment_stage_cpython_stays_outside_the_release(source, name):
    """Stage 11+12 Task B1: each environment stage gathers under the GIL
    (the roster or the set index), releases around its one library call,
    and applies under the GIL (the queue appends, the result objects)."""
    code, _raw = _bindings(source)[name]
    at = code.index("released_compute(")
    _s, e = _call_span(code, at)
    before, after = _ENV_STAGES[name]
    for token in before:
        assert code.index(token) < at, (name, token)
    for token in after:
        assert code.index(token, e) > e, (name, token)


def test_k4_cpython_stays_outside_the_release(source):
    """Stage 11+12 Task B2: K4's binding releases around the kernel alone;
    its counts and the result list (CPython) are made after, under the
    GIL."""
    code, _raw = _bindings(source)["combat_k4_eligible"]
    at = code.index("released_compute(")
    _s, e = _call_span(code, at)
    for token in ("k4_counts()", "PyList_New(", "py::make_tuple("):
        assert code.index(token, e) > e, token
    # The body before the release (its first `{`: the lambda's, or since
    # T20 slice 20-I2b the kbind function's the binding is).
    head = code[:at].split("{", 1)[1]
    assert "py::" not in head and "Py" not in head, head


def test_the_step_scan_takes_no_list(source):
    """Stage 11+12 Task B2: combat_step_scan reads the tick's held Ships
    roster read (combat_step_roster), never a Python sequence."""
    text, code = source
    b = _bindings(source)
    scan, _raw = b["combat_step_scan"]
    assert "py::handle" not in scan and not re.search(r"\bships\b", scan), \
        scan
    fn = code[code.index("PyObject* step_scan_ships("):]
    fn = fn[:fn.index("\n}\n")]
    for token in ("PySequence", "k2_dict_of", "PyDict_GetItem"):
        assert token not in fn, token
    assert "cb::gather_roster(s, obj_kind, kind_shift)" in fn
    roster, _raw = b["combat_step_roster"]
    assert "roster_rows(roster::Kind::Ships)" in roster
    assert "hold_roster(" in roster


def test_the_motion_publish_stays_held_by_ruling_5(source):
    """The motion publish keeps the GIL (one short copy; spec 2026-11-20
    ruling 5), and its comment says so."""
    code, raw = _bindings(source)["combat_motion_publish"]
    assert "released_compute" not in code
    text, _code = source
    at = text.index('m.def("combat_motion_publish"')
    lines = text[:at].splitlines()[:-1]
    comment = []
    while lines and lines[-1].strip().startswith("//"):
        comment.insert(0, lines.pop().strip())
    head = " ".join(comment)
    assert "ruling 5" in head, head


def test_motion_step_writes_no_python_object(source):
    """Kernel M commits the motion fields to the mirror rows, which own them
    (native App layer Stage 3c, Task 5): the binding is the released compute
    and its result tuple, with no write-back into a Python object."""
    for name in ("combat_motion_step", "combat_motion_step_rows"):
        code, _raw = _bindings(source)[name]
        assert "released_compute(" in code
        for token in ("apply_motion_writes", "PySequence", "PyObject_Set",
                      "py::object ships"):
            assert token not in code, (name, token)


def test_subsystem_stage_cpython_stays_outside_the_release(source):
    """The subsystem stage (Stage 3d, Task 5): only the walk is released;
    its entry appends and the repair piece's condition-entry batch (the
    damage applier context, the queue) run after it with the GIL held, and
    nothing is written back into a Python object."""
    code, _raw = _bindings(source)["combat_subsys_run"]
    at = code.index("released_compute(")
    s, e = _call_span(code, at)
    for after in ("subsys_append_entries(", "dmg_fast_ctx_ok(",
                  "dmg_fast_run(", "damage_append_entries("):
        assert code.index(after) > e, after
    assert ".apply(" not in code


def test_no_other_combat_binding_releases_the_gil(source):
    """Only the compute sites (RELEASED) release, and only through the helper.
    can_detect keeps the GIL (K4 releases since Stage 11+12 Task B2)."""
    bindings = _bindings(source)
    for name in ("combat_k0_begin", "combat_k1_begin_pump", "combat_k2_begin",
                 "combat_k3_begin", "combat_k4_eligible",
                 "sensor_kernel_can_detect"):
        assert name in bindings, name
    for name, (code, _raw) in bindings.items():
        for token in _RELEASE_TOKENS:
            assert token not in code, (name, token)
        if name not in RELEASED:
            assert "released_compute" not in code, name
    # The public sensor entries (raw, their own file) keep the GIL too.
    entries = _strip((HOST / "sensor_queries.cc").read_text())
    assert "py_can_detect" in entries and "cb::can_detect" in entries
    for token in _RELEASE_TOKENS + ("released_compute",):
        assert token not in entries, token


# Releases that are NOT compute: a binding that blocks on another thread or
# the OS releases the GIL around that one call, so every other Python thread
# keeps running meanwhile. binding -> the one call its release wraps.
#
# They do not go through released_compute, by design: that helper is for
# CPU compute run off the lock, and each of its sites is a ComputeSite with a
# compute timer and a frame-profiler COMPUTE_ROWS row (SITE_TIMERS below),
# whose lambda is one combat-library call (the A1 rule below). A blocking
# wait is not compute -- timing it as compute would put the render thread's
# whole frame, or a player choosing a folder, into a compute row -- and its
# callee is not the combat library. What carries over from A1 is the shape:
# the release's scope holds exactly that one call
# (test_each_blocking_wait_releases_around_its_one_call), and a render_call's
# job names no Python (the render thread runs it while main waits without
# the GIL; render-thread spec 2026-12-03 §4).
BLOCKING_WAITS = {
    # First-run folder picker: modal, for as long as the player takes.
    "pick_folder": "dauntless::platform::pick_folder",
    # render_call (renderer/render_call.h): main blocks until the render
    # thread has run the GL call (render-thread plan Task 4). set_swap_
    # interval left this list in Task 7: a packet request, it no longer
    # blocks.
    "read_pixel": "renderer::render_call",
    "cef_composite": "renderer::render_call",
    # wait_for_render (publish.h): main blocks until every published packet
    # has retired (render-thread plan Task 7).
    "wait_for_render": "dauntless::host::wait_for_render",
    # The bridge setters whose answer the pass computes (render-thread
    # Task 6 fix round 1): main blocks for the render side's count.
    "set_bridge_spots": "renderer::render_call",
    "set_bridge_area_lights": "renderer::render_call",
    "set_bridge_probe_layers": "renderer::render_call",
}


def _binding_spans(source, name):
    """[(start, end)] of every m.def("<name>", ...) call in the split set
    (cef_* bindings are defined twice: the CEF build's and the stubs)."""
    text, code = source
    return [_call_span(code, m.start())
            for m in re.finditer(r'm\.def\("%s"' % re.escape(name), text)]


def _release_sites(code):
    return [k.start() for k in re.finditer(r"gil_scoped_release", code)]


def test_the_helper_releases_before_the_span_and_runs_only_compute(source):
    """released_compute: the release is declared first, so the compute
    timer's span closes before the GIL is re-acquired (the wait for it is
    never compute); between them only the compute (and the test-only probe's
    branch) runs."""
    text, code = source
    m = re.search(r"\bauto released_compute\(", code)
    assert m, "released_compute not defined"
    body_start = code.index("{", m.end())
    depth, j = 0, body_start
    while True:
        if code[j] == "{":
            depth += 1
        elif code[j] == "}":
            depth -= 1
            if depth == 0:
                break
        j += 1
    body = code[body_start:j + 1]
    release = body.index("py::gil_scoped_release")
    span = body.index("ComputeSpan")
    assert release < span
    assert "compute()" in body
    # The release appears once in the helper; every other release is one
    # named blocking wait's, one each: a new, unnamed release fails here.
    sites = _release_sites(code)
    other = [s for s in sites if not body_start <= s <= j]
    assert len(sites) - len(other) == 1, "the helper releases once"
    owned = {}
    for site in other:
        names = [n for n in BLOCKING_WAITS
                 if any(s < site < e for s, e in _binding_spans(source, n))]
        assert len(names) == 1, ("a release outside released_compute and "
                                 "every named blocking wait", site,
                                 text[site - 200:site + 80])
        owned.setdefault(names[0], []).append(site)
    for name in BLOCKING_WAITS:
        assert len(owned.get(name, ())) == 1, (name, owned.get(name))


@pytest.mark.parametrize("name", sorted(BLOCKING_WAITS))
def test_each_blocking_wait_releases_around_its_one_call(source, name):
    """The release is a named guard, and the rest of its scope is exactly
    one statement: the named call (returned or not), nothing before it is
    released and nothing after it. A render_call's job has no CPython."""
    text, code = source
    callee = BLOCKING_WAITS[name]
    spans = [(s, e) for s, e in _binding_spans(source, name)
             if _release_sites(code[s:e])]
    assert len(spans) == 1, (name, spans)
    s, e = spans[0]
    binding = code[s:e]
    decl = re.search(r"py::gil_scoped_release\s+release\s*;", binding)
    assert decl, (name, "not a named release guard")
    # The rest of the release's scope: up to the "}" closing its block.
    depth, end = 0, None
    for k in range(decl.end(), len(binding)):
        if binding[k] in "([{":
            depth += 1
        elif binding[k] in ")]}":
            if depth == 0:
                end = k
                break
            depth -= 1
    assert end is not None and binding[end] == "}", (name, "no enclosing block")
    stmts = _statements(binding[decl.end():end])
    assert len(stmts) == 1, (name, stmts)
    m = re.fullmatch(r"(?:return\s+)?(%s\s*\()" % re.escape(callee),
                     stmts[0][:stmts[0].index("(") + 1], re.S)
    assert m, (name, stmts[0])
    call_s, call_e = _call_span(stmts[0], 0)
    assert stmts[0][call_e:].strip() == "", (name, stmts[0])
    if callee == "renderer::render_call":
        assert not _PYTHON_TOKENS.search(stmts[0]), (name, stmts[0])


# ── Stage 11+12 Task A1 (spec 2026-11-20-native-app-stage11-12-design.md
# §4.2 A1): every release is one library call; the sites and their timers ──

# Tokens that name CPython inside a released lambda's body.
_PYTHON_TOKENS = re.compile(r"\bpy::|\bPy|\bPyObject\b")


def _released_lambdas(source):
    """[(site name, lambda body)] for every released_compute call in the
    file, the body stripped of comments and string literals (its `{` and
    `}` excluded)."""
    _text, code = source
    out = []
    for m in re.finditer(r"\breleased_compute\(\s*ComputeSite::(\w+)\s*,",
                         code):
        s, e = _call_span(code, m.start())
        lam = code[m.end():e - 1]
        lb = lam.index("{")
        depth = 0
        for j in range(lb, len(lam)):
            if lam[j] == "{":
                depth += 1
            elif lam[j] == "}":
                depth -= 1
                if depth == 0:
                    break
        head = lam[:lb].strip()
        assert re.fullmatch(r"\[[^\]]*\]\s*(\(\s*\))?", head), (m.group(1),
                                                                 head)
        assert lam[j + 1:].strip() == "", (m.group(1), lam[j + 1:])
        out.append((m.group(1), lam[lb + 1:j]))
    return out


def _statements(body):
    """`body` split at its top-level `;` (brackets balanced), blanks
    dropped."""
    out, depth, start = [], 0, 0
    for i, c in enumerate(body):
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == ";" and depth == 0:
            out.append(body[start:i].strip())
            start = i + 1
    tail = body[start:].strip()
    if tail:
        out.append(tail)
    return [s for s in out if s]


def test_every_released_lambda_is_one_library_call(source):
    """Every released_compute(ComputeSite::X, [...] { ... }) in the file:
    the lambda is ONE statement, `return <call>;`, whose callee is the
    combat library (`cb::`) or the transform store
    (`dauntless::transform_store()`), with no CPython token in it -- the
    released region can reach no Python (spec §4.2 A1, the source guard).
    """
    lambdas = _released_lambdas(source)
    assert lambdas, "no released_compute call found"
    for site, body in lambdas:
        stmts = _statements(body)
        assert len(stmts) == 1, (site, stmts)
        m = re.fullmatch(r"return\s+(.*)", stmts[0], re.S)
        assert m, (site, stmts[0])
        call = _norm(m.group(1))
        assert (call.startswith("cb::")
                or call.startswith("dauntless::transform_store()")), (
            site, call)
        assert call.endswith(")"), (site, call)
        assert not _PYTHON_TOKENS.search(call), (site, call)


# ComputeSite, in its enum order -> (the compute timer it accumulates into,
# the frame profiler row that timer reports as). K3Hits is K3's (its
# apply_hits is counted as K3's); K4 keeps index 4; the Stage 11+12 sites
# take 7-13, one each (spec §4.2 A1).
SITE_TIMERS = (
    ("K0", 0, "k0.compute"),
    ("K1", 1, "k1.compute"),
    ("K2", 2, "k2.compute"),
    ("K3", 3, "k3.compute"),
    ("K3Hits", 3, "k3.compute"),
    ("Motion", 5, "motion.kernel"),
    ("Subsystems", 6, "subsystems.kernel"),
    ("K4", 4, "k4.compute"),
    ("Cloak", 7, "cloak.compute"),
    ("WarpStates", 8, "warp_states.compute"),
    ("Nebula", 9, "nebula.compute"),
    ("Radiation", 10, "radiation.compute"),
    ("Tractors", 11, "tractors.compute"),
    ("Collisions", 12, "collisions.compute"),
    ("ProxReport", 13, "prox.compute"),
)


def test_sites_enum_matches_timer_rows(source):
    """The ComputeSite enum, compute_kernel's timer index per site,
    kComputeKernels and the frame profiler's COMPUTE_ROWS (the row name
    each timer reports as) agree with SITE_TIMERS, and every timer has a
    site."""
    from engine.core import frame_profiler as fp

    _text, code = source
    m = re.search(r"enum class ComputeSite\s*:\s*int\s*\{([^}]*)\}", code)
    assert m, "no ComputeSite enum"
    names = [n.strip() for n in m.group(1).split(",") if n.strip()]
    assert names == [s for s, _k, _r in SITE_TIMERS] + ["kCount"], names

    m = re.search(r"constexpr int kComputeKernels = (\d+);", code)
    assert m, "no kComputeKernels"
    kernels = int(m.group(1))
    assert kernels == 14

    m = re.search(r"constexpr int compute_kernel\(ComputeSite s\)\s*\{", code)
    assert m, "no compute_kernel"
    body = code[m.end():code.index("\n}", m.end())]
    cases = dict((n, int(k)) for n, k in re.findall(
        r"case ComputeSite::(\w+):\s*return (\d+);", body))
    assert cases == {s: k for s, k, _r in SITE_TIMERS}, cases

    rows = fp.COMPUTE_ROWS
    assert len(rows) == kernels, rows
    for site, k, row in SITE_TIMERS:
        assert rows[k] == row, (site, k, rows[k], row)
    assert sorted(set(cases.values())) == list(range(kernels))


# THE MAIN-THREAD RULE's place (CPA-53; final review m2, Ruling T20-48 M1):
# each binding that runs a released compute (or opens the K3 session one
# runs), the K1 session's raw entries and the incoming-torpedo table's
# writers check the main thread as their FIRST statement. A source-order
# check, as this file's release checks are: their off-main pins
# (test_kernel_drivers_native.py OFF_MAIN) cannot arm a write for every
# stage (an empty roster writes nothing either way).
# (file, binding): the m.def("<binding>", ...) lambda in that file
# (native/src/host/; the hygiene phase's slice 1.1).
# The combat mirror scope's bindings by file (the hygiene phase's Task 3
# slice 3.12 split the scope per system); every name below has one.
_SCOPE_FILE = {n: f for f, names in (
    ("mirror_store_bindings.cc", (
        "combat_register", "combat_unregister", "combat_row_bind")),
    ("motion_bindings.cc", (
        "combat_tractor_force_step", "combat_motion_step",
        "combat_motion_step_rows", "combat_rock_drift_step",
        "combat_motion_publish", "combat_motion_published_clear",
        "combat_motion_published_close")),
    ("subsystem_stage_bindings.cc", (
        "combat_subsys_run", "combat_subsys_skip_counts_reset",
        "combat_subsys_roster")),
    ("k0_charging_bindings.cc", (
        "combat_k0_next", "combat_k0_begin", "combat_k0_end",
        "combat_k0_abandon", "combat_k0_reset_counts")),
    ("roster_bindings.cc", (
        "combat_coll_roster",)),
    ("collision_bindings.cc", (
        "combat_coll_begin", "combat_coll_next", "combat_coll_add_overlay",
        "combat_coll_clear", "combat_coll_end", "combat_coll_forget",
        "combat_coll_reset_frame_skips", "combat_coll_set_disabled",
        "combat_coll_set_on", "combat_coll_set_overlay",
        "combat_coll_set_pieces")),
    ("defensive_cloak_bindings.cc", (
        "combat_defensive_cloak_step",)),
    ("warp_state_bindings.cc", (
        "combat_warp_states_step",)),
    ("environment_bindings.cc", (
        "combat_nebula_step", "combat_radiation_step")),
    ("sensor_kernel_bindings.cc", (
        "combat_sensor_reset_skip_counts", "sensor_kernel_can_detect",
        "sensor_kernel_latch_restore", "sensor_kernel_occ_blocked",
        "sensor_kernel_set_latched", "combat_memo_clear")),
    ("k1_fire_control_bindings.cc", (
        "combat_k1_next", "combat_k1_begin_pump", "combat_k1_begin_system",
        "combat_k1_begin_tractor", "combat_k1_begin_dumb",
        "combat_k1_begin_fire", "combat_k1_end", "combat_k1_abandon",
        "combat_k1_reset_counts")),
    ("k2_beam_bindings.cc", (
        "combat_k2_next", "combat_k2_begin", "combat_k2_end",
        "combat_k2_abandon", "combat_k2_drain", "combat_k2_take_hits",
        "combat_k2_reset_counts")),
    ("k3_torpedo_bindings.cc", (
        "combat_k3_begin", "combat_k3_next", "combat_k3_apply_hits",
        "combat_k3_end", "combat_k3_abandon", "combat_k3_reset_counts",
        "combat_torp_add", "combat_torp_clear", "combat_torp_drop",
        "combat_torp_reorder", "combat_torp_set_visual")),
    ("effect_queue_bindings.cc", (
        "combat_effect_clear", "combat_effect_post",
        "combat_effect_post_native", "combat_effect_post_typed",
        "combat_effect_take")),
    ("step_scan_bindings.cc", (
        "combat_step_reset_counts",)),
    ("k4_eligibility_bindings.cc", (
        "combat_k4_eligible", "combat_k4_reset_counts")),
    ("compute_release_bindings.cc", (
        "combat_compute_take",)),
) for n in names}
_MAIN_FIRST_LAMBDAS = tuple((_SCOPE_FILE[n], n) for n in (
    "combat_k0_next", "combat_k1_next", "combat_k2_next", "combat_k3_begin",
    "combat_k3_next", "combat_k3_apply_hits", "combat_k4_eligible",
    "combat_tractor_force_step", "combat_coll_begin", "combat_coll_next",
    "combat_motion_step", "combat_motion_step_rows", "combat_rock_drift_step",
    "combat_defensive_cloak_step", "combat_warp_states_step",
    "combat_subsys_run", "combat_nebula_step", "combat_radiation_step",
    # (The hygiene phase's slice 1.1, CPA-53) the kernel sessions' doors:
    # each opens, pushes or closes a session a released compute runs.
    "combat_k0_begin", "combat_k0_end", "combat_k0_abandon",
    "combat_k1_begin_pump", "combat_k1_begin_system", "combat_k1_begin_tractor",
    "combat_k1_begin_dumb", "combat_k1_begin_fire", "combat_k1_end",
    "combat_k1_abandon", "combat_k2_begin", "combat_k2_end", "combat_k2_abandon",
    "combat_k2_drain", "combat_k2_take_hits", "combat_k3_end",
    "combat_k3_abandon",
    # (The hygiene phase's slice 1.2, CPA-53) the writers of state a
    # released compute, a kernel or a roster reads, and the runtime's
    # counters: the collision store and the held roster, the compute
    # timers, the effect queue, the kernels' and stages' counts, the
    # published poses, the mirror's registration and row table, the
    # stage's roster cursor, the torpedo table, the sensor kernel's latch
    # and caches, and the set index.
    "combat_coll_add_overlay", "combat_coll_clear", "combat_coll_end",
    "combat_coll_forget", "combat_coll_reset_frame_skips", "combat_coll_roster",
    "combat_coll_set_disabled", "combat_coll_set_on", "combat_coll_set_overlay",
    "combat_coll_set_pieces", "combat_compute_take", "combat_effect_clear",
    "combat_effect_post", "combat_effect_post_native", "combat_effect_post_typed",
    "combat_effect_take", "combat_k0_reset_counts", "combat_k1_reset_counts",
    "combat_k2_reset_counts", "combat_k3_reset_counts", "combat_k4_reset_counts",
    "combat_sensor_reset_skip_counts", "combat_step_reset_counts",
    "combat_subsys_skip_counts_reset",
    "combat_motion_publish", "combat_motion_published_clear",
    "combat_motion_published_close", "combat_register", "combat_unregister",
    "combat_row_bind", "combat_subsys_roster", "combat_torp_add",
    "combat_torp_clear", "combat_torp_drop", "combat_torp_reorder",
    "combat_torp_set_visual", "sensor_kernel_can_detect",
    "sensor_kernel_latch_restore", "sensor_kernel_occ_blocked",
    "sensor_kernel_set_latched",
    # (Slice 1.3, Ruling H-4) the step memo's native clear: K1 and K2 read
    # and write its maps with the GIL released.
    "combat_memo_clear")) + tuple(("set_index_bindings.cc", n) for n in (
    # (Slice 1.2) the set index's writers (moved by the hygiene phase's
    # slice 3.4).
    "set_index_forget_set", "set_index_reset", "set_index_set_delete_me",
    "set_index_write_contacts")) + tuple(("torpedo_scan_bindings.cc", n) for n in (
    # The incoming-torpedo table's writers (moved by the hygiene phase's
    # Task 3, Ruling H-27 (e)).
    "torpedo_scan_add", "torpedo_scan_remove", "torpedo_scan_set_velocity",
    "torpedo_scan_set_source", "torpedo_scan_set_group", "torpedo_scan_clear")) + (
    # (Slice 1.2) the drain's presentation constants (k2_present.cc).
    ("k2_present.cc", "combat_k2_present_constants"),) + (
    # (The hygiene phase's slice 1.3, CPA-53) the last UNCHECKED writers'
    # pybind lambdas, outside host_bindings.cc (`store_offmain::` resolves
    # to the same function inside namespace dauntless::host).
    ("collision_stops.cc", "collisions_reset_stop_counts"),
    ("contacts_refresh.cc", "contacts_refresh_reset_counts"),
    ("countdown_walks.cc", "lifetime_register"),
    ("countdown_walks.cc", "lifetime_advance"),
    ("countdown_walks.cc", "lifetime_reset"),
    ("countdown_walks.cc", "subsys_cascade_schedule"),
    ("countdown_walks.cc", "subsys_cascade_advance"),
    ("countdown_walks.cc", "subsys_cascade_reset"),
    ("countdown_walks.cc", "rock_death_begin"),
    ("countdown_walks.cc", "rock_death_advance"),
    ("damage_queues.cc", "dq_vd_queue_scuff"),
    ("death_walk.cc", "death_begin"),
    ("native_base.cc", "native_set_handle"),
    ("native_base.cc", "native_own_xform"),
    ("native_base.cc", "native_release"),
    ("rock_ghosts.cc", "ghosts_advance"),
    ("travel_native.cc", "dash_start_set_course"),
    ("travel_native.cc", "warp_set_system_bodies"),
    ("travel_native.cc", "warp_silence_ship_weapons"),
    )
# (its file, raw function) -> (the statements allowed before the check, the
# check's normalised text)
_MAIN_FIRST_FUNCTIONS = {
    ("k1_session_bindings.cc", "system_fn"): (
        (), 'if (!main_first("combat_k1_session_system")) return nullptr;'),
    ("k1_session_bindings.cc", "run_fn"): (
        (), 'if (!main_first("combat_k1_session_run")) return nullptr;'),
    # (Slice 1.1) before its arity check; tractor_start's first write (the
    # engage intent) checked only inside the record's own writer before.
    ("k1_session_bindings.cc", "tractor_fn"): (
        (), 'if (!main_first("combat_k1_session_tractor")) return nullptr;'),
    ("collision_stops.cc", "run"): (
        (), 'store_offmain::require_main("collisions_run");'),
    ("proximity_pass.cc", "pass_fn"): (
        ('DAUNTLESS_REQUIRE_GIL("proximity_pass");',),
        'dauntless::host::store_offmain::require_main("proximity_pass");'),
}
# (The hygiene phase's slice 1.1, CPA-53) THE GAME RNG's doors (game_rng.h):
# GetRandomNumber and SetRandomSeed are bound into App.py, so a mod's
# thread reaches them; each checks before its argument's conversion.
_MAIN_FIRST_FUNCTIONS.update({
    ("game_rng.cc", fn): ((), 'if (!main_first("%s")) return nullptr;' % door)
    for fn, door in (
        ("get_random_number_fn", "rng_get_random_number"),
        ("seed_fn", "rng_seed"), ("setstate_fn", "rng_setstate"),
        ("randrange_fn", "rng_randrange"), ("uniform_fn", "rng_uniform"),
        ("gauss_fn", "rng_gauss"), ("choice_index_fn", "rng_choice_index"))})
# P's reseed (presentation_rng.h): before the seed's conversion.
_MAIN_FIRST_FUNCTIONS[("presentation_rng.cc", "reset_fn")] = (
    (), 'if (!main_first("presrng_reset")) return nullptr;')
# (The hygiene phase's slice 1.2, CPA-53) the host bindings' raw writers:
# the three fast damage entries (damage_bindings.cc; before their arity
# check and any conversion), the field counts' reset and the FireScript sync.
_MAIN_FIRST_FUNCTIONS.update({
    (file, fn): (
        (), 'if (!main_first("%s")) return nullptr;' % door)
    for file, fn, door in (
        ("damage_bindings.cc", "combat_dmg_set_condition", "combat_dmg_set_condition"),
        ("damage_bindings.cc", "combat_dmg_damage_system", "combat_dmg_damage_system"),
        ("damage_bindings.cc", "combat_dmg_set_max_condition",
         "combat_dmg_set_max_condition"),
        ("field_strength_bindings.cc", "reset_counts_fn", "combat_field_reset_counts"),
        ("fire_script_bindings.cc", "sync_fn", "fire_sync_target_subsystem"))})

# (The hygiene phase's slice 1.3, Ruling H-3) the two ObjectClass methods
# that draw the C game stream: the check before the presentation-scope
# test and any draw.
_MAIN_FIRST_FUNCTIONS.update({
    ("objects_native.cc", fn): (
        (), 'if (refuse_off_main(self, "%s") < 0) return nullptr;' % meth)
    for fn, meth in (("get_random_point_on_model", "GetRandomPointOnModel"),
                     ("random_orientation", "RandomOrientation"))})

# (The hygiene phase's slice 1.3, CPA-53) the last UNCHECKED writers' raw
# entries and pybind function bodies: the check before any arity check or
# conversion (a GIL assertion may come first: it reads nothing).
_CHECK = 'if (dauntless::host::store_offmain::check_main("%s") < 0) return nullptr;'
_REQUIRE = 'store_offmain::require_main("%s");'
_FIRST = ('if (objects::main_only(nargs > 0 ? args[0] : Py_None, %s) < 0) '
          'return nullptr;')
_MAIN_FIRST_FUNCTIONS.update({
    ("articulation_native.cc", "py_set_mount_part"): (
        (), 'if (main_only_door("art_set_mount_part") < 0) return nullptr;'),
    ("articulation_native.cc", "py_attribution_forget"): (
        (), 'if (main_only_door("art_attribution_forget") < 0) return nullptr;'),
    ("debris_chunks.cc", "spawn"): ((), _REQUIRE % "chunk_spawn"),
    ("debris_chunks.cc", "spawn_from_parent_body"): (
        (), _REQUIRE % "debris_chunk.spawn"),
    ("contacts_refresh.cc", "refresh"): (
        (), "dauntless::host::" + _REQUIRE % "contacts_refresh"),
    ("rock_ghosts.cc", "add"): (
        (), "dauntless::host::" + _REQUIRE % "ghosts_add"),
    ("rock_ghosts.cc", "clear_table"): (
        (), "dauntless::host::" + _REQUIRE % "ghosts_clear"),
    ("objects_native.cc", "py_forget_deleted_all"): (
        (), _CHECK % "object_forget_deleted_all"),
    ("objects_native.cc", "py_forget_with_sets"): (
        (), _CHECK % "object_forget_deleted_with_sets"),
    ("properties_native.cc", "property_set_slot0"): (
        (), _CHECK % "property_set_slot0"),
    ("rocks_native.cc", "py_maybe_become"): (
        (), 'if (refuse_off_main("ship_maybe_become_rock") < 0) return nullptr;'),
    # (The helm and the torpedo record keep the record's own message: THE
    # MAIN-THREAD RULE of objects_native.h, on the first argument.)
    ("ship_motion_native.cc", "py_helm_fly"): (
        ('static const char* const kWhat = "helm_fly";',), _FIRST % "kWhat"),
    ("ship_motion_native.cc", "py_helm_seed_ship"): (
        ('static const char* const kWhat = "helm_seed_ship";',),
        _FIRST % "kWhat"),
    ("tick_queues.cc", "clear"): (
        ('DAUNTLESS_REQUIRE_GIL("tick_queues clear");',),
        _CHECK % "tickq_clear"),
    ("tick_queues.cc", "drain_conditions_fn"): (
        ('DAUNTLESS_REQUIRE_GIL("tick_queues drain_conditions_fn");',),
        _CHECK % "tickq_drain_conditions"),
    ("torpedoes_native.cc", "py_init"): (
        (), 'if (objects::main_only(t, "Torpedo.__init__") < 0) return nullptr;'),
    ("torpedoes_native.cc", "py_park"): ((), _FIRST % '"torpedo_park"'),
    ("torpedoes_native.cc", "py_unpark"): ((), _FIRST % '"torpedo_unpark"'),
    ("torpedoes_native.cc", "py_register"): ((), _FIRST % '"register"'),
    ("torpedoes_native.cc", "py_set_members"): (
        (), 'if (objects::main_only(PyTuple_GET_SIZE(args) > 0 ? '
            'PyTuple_GET_ITEM(args, 0) : Py_None, "torpedo_set_members") < 0) '
            'return nullptr;'),
    ("watcher_native.cc", "py_set_members"): (
        (), 'if (only_main("watcher_set_members") < 0) return nullptr;'),
    ("weapons_native.cc", "py_tractor_sync"): (
        (), _CHECK % "weapon_tractor_sync"),
    # (Ruling H-5) a RandomAI's TEST-ONLY draw: the C game stream.
    ("ai_native_objects.cc", "py_random_draw"): (
        (), _CHECK % "ai_random_draw"),
    # The re-review's mislabel: the walk's thread check before its arity.
    ("aitree.cc", "tick_all"): (
        (), "if (require_main_walk() < 0) return nullptr;"),
})


def _first_statements(text, code, brace, n):
    """The first `n` statements after the body's "{" at `brace`: raw text,
    whitespace collapsed (comments are blanked in `code`; an `if (...)
    return x;` is one statement)."""
    out, i = [], brace + 1
    for _ in range(n):
        j = code.index(";", i)
        raw = re.sub(r"//[^\n]*", "", text[i:j + 1])   # the comments
        out.append(re.sub(r"\s+", " ", raw).strip())
        i = j + 1
    return out


_SOURCES = {}


def _source_of(file):
    """(raw, stripped) of native/src/host/<file>, read once."""
    if file not in _SOURCES:
        text = (HOST / file).read_text()
        _SOURCES[file] = (text, _strip(text))
    return _SOURCES[file]


@pytest.mark.parametrize("file, name", _MAIN_FIRST_LAMBDAS,
                         ids=[n for _f, n in _MAIN_FIRST_LAMBDAS])
def test_the_binding_checks_its_own_main_thread_first(file, name):
    text, code = _source_of(file)
    at = [m.start() for m in re.finditer(r'm\.def\(\s*"%s"' % name, text)]
    assert len(at) == 1, (name, len(at))
    first = _first_statements(text, code, code.index("{", at[0]), 1)[0]
    assert re.fullmatch(r'(?:dauntless::host::)?store_offmain::require_main'
                        r'\("%s"\);' % re.escape(name), first), (name, first)


@pytest.mark.parametrize("file, fn", sorted(_MAIN_FIRST_FUNCTIONS),
                         ids=["%s:%s" % k for k in sorted(_MAIN_FIRST_FUNCTIONS)])
def test_the_raw_entry_checks_the_main_thread_first(file, fn):
    before, check = _MAIN_FIRST_FUNCTIONS[file, fn]
    text, code = _source_of(file)
    found = [m for m in re.finditer(r"\b%s\([^;{]*\) \{" % re.escape(fn), code)
             if not code[:m.start()].rstrip().endswith((".", "->", "::"))]
    assert len(found) == 1, (fn, len(found))
    got = _first_statements(text, code, found[0].end() - 1, len(before) + 1)
    assert got == list(before) + [check], (fn, got)
