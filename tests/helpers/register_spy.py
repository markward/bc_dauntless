"""The launch's registration observer (TEST-ONLY; native/src/host/
weapons_native.cc THE REGISTER OBSERVER), held for the life of a
``MonkeyPatch``.

``projectiles.register`` is C (torpedoes_native.h register_torpedo), and its
one C caller, the launch (SPAWN's delivery, weapons_native.cc), asks the
observer first. A test or recorder that watches every torpedo registered
sets it through this module:

- ``before(mp, fn)`` / ``after(mp, fn)``: ``fn(torpedo, *args)`` runs before
  / after the real registration, at SPAWN (``args`` = ``(kset,)``) and for a
  Python caller of ``projectiles.register`` (its own arguments): each ALSO
  wraps the module attribute, so a Python caller (tests/helpers/
  k3_fight.py ``fire``, a test registering by hand) meets it too -- the
  coverage the module patch alone gave while SPAWN looked the name up.
- ``install(mp, observer)``: the raw ``observer(args, body)``; ``args`` is
  ``(torpedo, kset)``, ``body`` the binding (``_dauntless_host.
  torpedo_register``), so ``body(*args)`` registers.

Spies nest as the module patches they replace did: a new observer calls the
one it replaced (or the body), and a new module wrapper the attribute it
replaced. Each observer is an attribute of a slot object that ``mp.setattr``
sets, so ``mp.undo()`` puts the previous one back. tests/conftest.py's
per-test block calls :func:`clear`, and so does tests/helpers/in_flight.py
IN_FLIGHT_RESETS between a test's arms: the C seam and the slot together (a
slot left naming a cleared observer would be a later ``mp.setattr``'s "old"
value, re-armed by its undo).
"""
import _dauntless_host as _h


class _Slot:
    """The C observer as an attribute (a MonkeyPatch undoes attributes)."""

    def __init__(self, setter_name):
        self._setter_name = setter_name
        self._fn = None

    @property
    def fn(self):
        return self._fn

    @fn.setter
    def fn(self, observer):
        getattr(_h, self._setter_name)(observer)
        self._fn = observer


_REGISTER = _Slot("spawn_set_register_observer")


def install(mp, observer):
    """``observer(args, body)`` for every registration SPAWN makes until
    ``mp`` is undone."""
    mp.setattr(_REGISTER, "fn", observer)


def _spy(mp, fn, first):
    from engine.appc import projectiles
    prev = _REGISTER.fn

    def observer(args, body):
        if first:
            fn(*args)
        if prev is None:
            body(*args)
        else:
            prev(args, body)
        if not first:
            fn(*args)
    install(mp, observer)
    orig = projectiles.register

    def register(torpedo, *args, **kwargs):
        if first:
            fn(torpedo, *args)
        r = orig(torpedo, *args, **kwargs)
        if not first:
            fn(torpedo, *args)
        return r
    mp.setattr(projectiles, "register", register)


def before(mp, fn):
    """``fn(torpedo, *args)`` before every registration (SPAWN's and a
    Python caller's) until ``mp`` is undone; the real one runs after."""
    _spy(mp, fn, True)


def after(mp, fn):
    """``fn(torpedo, *args)`` after every registration (SPAWN's and a
    Python caller's) until ``mp`` is undone."""
    _spy(mp, fn, False)


def clear():
    """No observer, in C and in the slot (tests/conftest.py's per-test
    block; tests/helpers/in_flight.py IN_FLIGHT_RESETS)."""
    _REGISTER.fn = None
