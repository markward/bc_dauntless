# engine/appc/presentation_rng.py
"""The presentation random-number generator, P.

Every cosmetic draw -- a hit sound's pick, a smoke puff, a particle seed, a
death blast's size, a bridge animation -- comes from here, so that whether
one happens never shifts a gameplay roll. Gameplay keeps the two streams it
has always drawn: the SDK's ``App.g_kSystemWrapper.GetRandomNumber`` (S1) and
Python's process-global ``random`` (S2).

Engine code that presents draws P directly (``rand``, ``random``, ...). An
SDK script the engine runs ONLY to present (``LoadTacticalSounds
.GetRandomSound``, ``Effects.CreateSmokeHigh``, a bridge animation builder, a
mission death script) is called inside ``scope()``: while one is open on
this thread, ``GetRandomNumber`` and ``ObjectClass.GetRandomPointOnModel``
answer from P. ``combat.apply_hit`` checks no scope is open (raising under tests, logging
once per call site under ``--developer``), so a presentation script that
reaches gameplay is caught rather than silently drawing gameplay numbers
from P.

The scope is thread-local: presentation is moving to its own queue and the
Python work to its own thread, and a global flag would leak across them.

P has a fixed seed and is reseeded at every mission load
(host_loop._reset_session_scratch: the initial load, a swap, an in-transit
mission change), by the test reset and by Damage Preview's seed, so a
capture of a mission looks the same whatever ran before it.

The generator is NATIVE (native/src/host/presentation_rng.{h,cc}; Stage
9+10 Task D1, decision 3): xoshiro256** seeded by splitmix64, re-sequenced
rather than an MT19937 port, since no draw of P is gameplay. The draws below
ARE the C bindings (no Python frame); native presentation code draws the
same generator. ``state()`` is an opaque tuple of ints for "did it move"
tests. The bindings also carry two TEST-ONLY hooks, a scripted draw mode and
a draw log (tests/helpers/contract_vectors.install_p_log).

Spec: docs/superpowers/specs/2026-11-02-presentation-rng-design.md; map:
docs/reference/engine/native-combat/rng-map.md; native:
docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §7.2 D1.
"""
import contextlib
import sys
import threading

import _dauntless_host as _h

PRESENTATION_SEED = 0x9E5E17   # any constant: P never needs to be unpredictable

_local = threading.local()


def reset(seed=PRESENTATION_SEED) -> None:
    """Reseed P (mission load, tests, Damage Preview's seed): any int."""
    _h.presrng_reset(seed)


#: ``GetRandomNumber`` semantics on P: an int in [0, n), 0 for n <= 0.
rand = _h.presrng_rand
random = _h.presrng_random
uniform = _h.presrng_uniform
gauss = _h.presrng_gauss
#: Python's ``randrange`` argument rules and errors, drawn from P.
randrange = _h.presrng_randrange
state = _h.presrng_state


def in_scope() -> bool:
    """True while a ``scope()`` is open on this thread."""
    return getattr(_local, "depth", 0) > 0


@contextlib.contextmanager
def scope():
    """Run presentation-only code with the SDK's draws answered from P.
    Nests; an exception inside still closes it."""
    _local.depth = getattr(_local, "depth", 0) + 1
    try:
        yield
    finally:
        _local.depth -= 1


_reported = set()   # call sites --developer has already reported


def check_gameplay(where: str, modules=None) -> None:
    """Gameplay is never drawn from P: report a presentation scope open on
    this thread at a gameplay entry point (``combat.apply_hit``). Under
    tests (pytest imported) it raises. Under ``--developer`` it logs once
    per call site to stderr and carries on, so a dev session plays the same
    game as production (raising would skip the rest of the presenting
    script, and the damage). Production pays one thread-local read."""
    if not in_scope():
        return
    if modules is None:
        modules = sys.modules
    message = ("%s ran inside a presentation scope: presentation code "
               "reached gameplay, whose draws would come from the "
               "presentation generator" % where)
    if "pytest" in modules:
        raise AssertionError(message)
    from engine import dev_mode
    if dev_mode.is_enabled() and where not in _reported:
        _reported.add(where)
        sys.stderr.write("[presentation-rng] %s\n" % message)
