"""The ArticulatedPartProperty template -- a ship part that moves or comes off.

A BC property template like any other, because a hardpoint file is nothing but
`X = App.Something_Create(name); X.SetAnchor(...); X.SetStatePose(...);
RegisterLocalTemplate(X)`. Choosing that shape means a modded ship can carry
its own rig in its own hardpoint file with no second format, and that
`hardpoint_overrides.py` can carry it for stock ships with no new file. See
spec section 2.2.

`SetAnchor`/`SetTransitionSeconds`/`SetStatePose`/`SetBreakFraction` are the
current authoring surface (spec §3, §6). The legacy `SetPivot`/`SetAxis`/
`SetStateAngle`/`SetDetachFraction` calls are still accepted and read: a
state with a legacy angle but no `SetStatePose` for that state converts
through the hinge at read time.

The template NAME is the NIF node name. One string, and the same key `find()`
already uses. A node named identically to a subsystem would collide in
FindByName; no stock ship does this. Accepted, not designed around.
"""

STATES = ("cruise", "yellow", "red", "warp")


class ArticulatedPartProperty:
    def __init__(self, name):
        self._name = str(name)
        self._pivot = (0.0, 0.0, 0.0)
        self._axis = (0.0, 1.0, 0.0)     # ship-forward
        self._angles = {}
        self._detach = None
        self._anchor = None
        self._transition = 2.0
        self._poses = {}                 # state -> p6

    # ---- BC-style setters (what a hardpoint file calls) ----------------
    def SetPivot(self, x, y, z):
        self._pivot = (float(x), float(y), float(z))
        _repush_holding(self)

    def SetAxis(self, x, y, z):
        self._axis = (float(x), float(y), float(z))
        _repush_holding(self)

    def SetStateAngle(self, state, degrees):
        if state not in STATES:
            raise ValueError(
                "unknown articulation state %r; expected one of %r"
                % (state, STATES))
        self._angles[state] = float(degrees)
        _repush_holding(self)

    def SetDetachFraction(self, fraction):
        self._detach = float(fraction)

    def GetName(self):
        return self._name

    # ---- the pose surface (spec 2026-09-25) -------------------------------
    def SetAnchor(self, x, y, z):
        self._anchor = (float(x), float(y), float(z))
        _repush_holding(self)

    def SetTransitionSeconds(self, seconds):
        self._transition = float(seconds)
        _repush_holding(self)

    def SetStatePose(self, state, tx, ty, tz, rx, ry, rz):
        if state not in STATES:
            raise ValueError(
                "unknown articulation state %r; expected one of %r"
                % (state, STATES))
        self._poses[state] = tuple(float(v) for v in (tx, ty, tz, rx, ry, rz))
        _repush_holding(self)

    def SetBreakFraction(self, fraction):
        self._detach = float(fraction)

    @property
    def anchor(self):
        """Swing centre (ship units, body frame), or None. A legacy hinge
        with no explicit anchor anchors at its pivot."""
        if self._anchor is not None:
            return self._anchor
        if self._angles:
            return self._pivot
        return None

    @property
    def transition_seconds(self):
        return self._transition

    @property
    def break_fraction(self):
        """Fraction of the ship's MAX hull accumulated ON this part that
        shears it, or None (never breaks)."""
        return self._detach

    def pose6_for(self, state):
        """(tx,ty,tz,rx,ry,rz) authored for `state`, or None. A legacy angle
        converts through the hinge."""
        if state in self._poses:
            return self._poses[state]
        if state in self._angles:
            from engine.appc import part_pose
            return part_pose.pose_to6(part_pose.hinge_pose(
                self._pivot, self._axis, self._angles[state]))
        return None

    def pose_for(self, state):
        """The part's pose in `state`; the NIF pose (identity) when unset."""
        from engine.appc import part_pose
        if state in self._poses:
            return part_pose.pose_from6(self._poses[state])
        if state in self._angles:
            return part_pose.hinge_pose(self._pivot, self._axis,
                                        self._angles[state])
        return part_pose.IDENTITY

    def authored_states(self):
        return tuple(s for s in STATES
                     if s in self._poses or s in self._angles)

    # There are deliberately NO legacy readers (`pivot`, `axis`,
    # `angle_for`, `detach_fraction`): the legacy SETTERS above still load a
    # hinge-format file, and `anchor` / `pose_for` / `pose6_for` /
    # `break_fraction` convert what they stored. Every reader goes through
    # the pose surface; tests/unit/test_articulated_part.py keeps it so.


def ArticulatedPartProperty_Create(name):
    """Factory, matching BC's `App.<Type>_Create` convention."""
    return ArticulatedPartProperty(name)


# ── Per-leaf snapshot ─────────────────────────────────────────────────────
#
# WHY A SNAPSHOT AND NOT A LIVE QUERY: TGModelPropertyManager._local
# (engine/appc/properties.py:1021) is a {name: prop} dict that
# ClearLocalTemplates() wipes on every ship load (properties.py:1033, called
# from loadspacehelper.CreateShip before each reload). It holds only the
# MOST RECENTLY loaded ship's templates -- a per-tick parts_for_leaf(leaf)
# reading the manager live would silently return whatever ship happened to
# load last. Templates are load-time scaffolding, consumed at construction;
# per-ship data has to be copied out of the manager at the moment it exists,
# which is what snapshot_for_leaf does.
_ABSENT = object()


class _RigStore(dict):
    """The per-leaf snapshots: a dict that pushes every change to the
    native mirror's rig store (native App layer Stage 3c Task 11, spec 6.2;
    our design), so no writer is missed -- snapshot_for_leaf, restore,
    reset, and a direct write (the test fixture's seed). Reads are plain
    dict reads."""

    def __setitem__(self, leaf, parts) -> None:
        old = self.get(leaf, _ABSENT)
        super().__setitem__(leaf, parts)
        try:
            _push(self, leaf)
        except BaseException:
            # A rig the push could not read (push_rig raises before
            # combat_set_rig, so the native rig is unchanged): the store
            # keeps what it held, so the two still agree and the next
            # push_all_rigs (every configure) does not re-raise on a value
            # that never landed.
            if old is _ABSENT:
                super().__delitem__(leaf)
            else:
                super().__setitem__(leaf, old)
            raise

    def __delitem__(self, leaf) -> None:
        super().__delitem__(leaf)
        _push(self, leaf)

    def pop(self, leaf, *default):
        had = leaf in self
        value = super().pop(leaf, *default)
        if had:
            _push(self, leaf)
        return value

    def popitem(self):
        leaf, parts = super().popitem()
        _push(self, leaf)
        return leaf, parts

    def setdefault(self, leaf, default=None):
        if leaf in self:
            return self[leaf]
        self[leaf] = default
        return default

    def update(self, *args, **kwargs) -> None:
        for leaf, parts in dict(*args, **kwargs).items():
            self[leaf] = parts

    def clear(self) -> None:
        leaves = list(self)
        super().clear()
        for leaf in leaves:
            _push(self, leaf)

    def __ior__(self, other):
        self.update(other)
        return self


def _push(store, leaf) -> None:
    """`leaf`'s rig as `store` holds it now (none: a removed leaf) to the
    native rig store."""
    from engine.appc import native_combat
    native_combat.push_rig(leaf, store.get(leaf, ()))


def _repush_holding(part) -> None:
    """A pose-shaping setter ran on `part`: re-push the rig of every leaf
    whose snapshot holds it. The snapshot holds the template OBJECTS, so a
    setter after the snapshot changes live behaviour today; the native rig
    follows (like for like). A template no snapshot holds yet (a hardpoint
    file still registering) pushes nothing."""
    for leaf, parts in list(_BY_LEAF.items()):
        if any(p is part for p in parts):
            _push(_BY_LEAF, leaf)


_BY_LEAF: dict = _RigStore()

# Bumped wherever _BY_LEAF changes (snapshot_for_leaf, reset, restore): a
# count of rig changes (every ship spawn makes one, through the SDK's
# hardpoint reload). Nothing caches against it since the rigless memo went
# (Stage 3c Task 13: a rig-less leaf is a C++ lookup); tests read it.
_GENERATION: int = 0


def generation() -> int:
    return _GENERATION


def _bump_part_gen() -> None:
    """A rig snapshot changes part lists and order: every native part slot
    (native_combat) reads stale."""
    from engine.appc import native_combat
    native_combat.bump_part_gen()


def snapshot_for_leaf(leaf) -> None:
    """Copy every ArticulatedPartProperty currently registered as a LOCAL
    template into the snapshot kept for `leaf`.

    Call this immediately after `leaf`'s hardpoint file has finished
    registering its templates -- whether that registration came from
    hardpoint_overrides.apply(leaf) (a stock ship) or the hardpoint file's
    own module body (a modded ship carrying its own rig): both are done by
    the time sdk_overrides.on_sdk_module_exec calls this.

    Reaches TGModelPropertyManager's private `_local` store directly --
    there is no public "list every local template" method (FindByName and
    FindByNameAndType both require already knowing a name). Accepted
    coupling: adding a public enumeration method for this one caller would
    be more surface than the one snapshot site needs.
    """
    global _GENERATION
    _GENERATION += 1
    _bump_part_gen()
    import App
    local = getattr(App.g_kModelPropertyManager, "_local", {})
    # Keyed lowercase: a mod's hardpoint module may be mixed-case
    # (`LCintrepidHP`) while articulation.rig_for looks up lowercased.
    _BY_LEAF[str(leaf).lower()] = tuple(
        p for p in local.values() if isinstance(p, ArticulatedPartProperty))


def parts_for_leaf(leaf):
    """The articulated parts snapshotted for `leaf`, as a tuple.

    Returns () for a leaf with no snapshot -- an unrigged ship is the
    overwhelmingly common case and must cost nothing and never raise.
    """
    return _BY_LEAF.get(str(leaf).lower(), ())


def restore(snapshot) -> None:
    """Put _BY_LEAF back to `snapshot` (a dict copy taken earlier), bumping
    the generation like every other writer."""
    global _GENERATION
    _GENERATION += 1
    _bump_part_gen()
    _BY_LEAF.clear()
    _BY_LEAF.update(snapshot)


def reset() -> None:
    """Clear every snapshot. Called by the test suite's per-test reset
    (tests/conftest.py) only.

    NOT on a mission swap (our design, ruled 2026-11-15): _BY_LEAF holds one
    entry per hardpoint file (per ship class), refreshed whenever a ship of
    that class is created, because the SDK's loadspacehelper.CreateShip
    reloads the hardpoint module every time (ClearLocalTemplates + reload;
    SDK-forced) and sdk_overrides.on_sdk_module_exec re-snapshots it. The
    player's ship rides a campaign mission change in the "warp" set and is
    never recreated, so clearing here at a swap would leave it with no rig
    until another ship of its class was built. The store is bounded by the
    number of classes, like the module cache it mirrors."""
    global _GENERATION
    _GENERATION += 1
    _bump_part_gen()
    _BY_LEAF.clear()
