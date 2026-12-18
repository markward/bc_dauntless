"""SDK target-list shim — STTargetMenu / STSubsystemMenu / STComponentMenu.

Mirrors the SDK surface at sdk/Build/scripts/App.py:8051-8201 with only
the calls SDK Python scripts actually make. Engine-internal methods
(ShowUnknownName / ShowRealName) drive the row's caption — `set_contacts`
calls them from `Contact.identified` each push, so an unidentified contact
shows "Unknown N" with a grey UNKNOWN affiliation until the observer's
sensors resolve it.

Plan: docs/superpowers/plans/2026-05-25-target-list-shim.md
"""
from __future__ import annotations

import weakref

from engine.appc.characters import STMenu, STTopLevelMenu

# Every live target list, so a destroyed ship's row can be dropped from all
# of them (forget_ship).
_menus: "weakref.WeakSet" = weakref.WeakSet()


def forget_ship(ship) -> None:
    """`ship` has been destroyed: drop its cached row from every target list
    and release the row's widgets from the id registry, as BC deletes them.

    `_row_cache` keeps one row per ship for the life of the menu, and the
    row holds the ship: every ship a Quick Battle ever spawned stayed alive
    (with ~200 menu widgets per 11-ship battle) for the session."""
    from engine.core.ids import unregister
    for menu in list(_menus):
        row = menu._row_cache.pop(ship, None)
        if row is None:
            continue
        menu._row_gen += 1
        stack = [row]
        while stack:
            widget = stack.pop()
            obj_id = getattr(widget, "_obj_id", None)
            if obj_id is not None:
                unregister(obj_id)
            for child in list(getattr(widget, "__dict__", {}).get("_children", ())):
                stack.append(child[0] if isinstance(child, tuple) else child)


def _is_targetable(sub) -> bool:
    """Whether the player may LOCK ``sub``.

    Defaults to True when the flag is unreadable: a subsystem that cannot
    answer should stay lockable rather than silently drop out of the list.
    """
    if not hasattr(sub, "IsTargetable"):
        return True
    try:
        return bool(sub.IsTargetable())
    except Exception:
        return True


def _has_targetable_descendant(sub) -> bool:
    """True when anything beneath ``sub`` is lockable — i.e. ``sub`` is a
    group header worth drawing even though it is not itself targetable.

    Recursive, so a targetable leaf under two non-targetable levels still
    keeps both headers alive.
    """
    n = sub.GetNumChildSubsystems() if hasattr(sub, "GetNumChildSubsystems") else 0
    for i in range(n):
        child = sub.GetChildSubsystem(i)
        if child is None:
            continue
        if _is_targetable(child) or _has_targetable_descendant(child):
            return True
    return False


class STSubsystemMenu(STMenu):
    """One row in the target list — represents a single ship.

    SDK pattern: target_menu's children are STSubsystemMenu siblings,
    each subsystem-menu's children are per-subsystem rows. CycleTarget
    reads GetShip() and IsVisible() on each STSubsystemMenu sibling.
    """

    def __init__(self, ship, label: str = ""):
        super().__init__(label or (ship.GetDisplayName() if ship else ""))
        self._ship = ship
        self._affiliation: str = "UNKNOWN"
        self._unknown_caption = None    # set while the contact is unidentified

    def GetShip(self):
        return self._ship

    def GetAffiliation(self) -> str:
        return "UNKNOWN" if self._unknown_caption is not None else self._affiliation

    def SetAffiliation(self, token: str) -> None:
        self._affiliation = token

    def IsVisible(self) -> int:
        return 1 if self._visible else 0

    def ShowUnknownName(self, caption=None) -> None:
        """Show the row as an unidentified contact. BC's body is
        unreconstructed (RE'd at 0x535800); the engine drives it from
        Contact.identified. GetLabel() keeps the REAL name because
        STTargetMenu.GetSubmenuW resolves rows by it (E2M0/E1M2 arrows)."""
        self._unknown_caption = str(caption) if caption else "Unknown"

    def ShowRealName(self, *args) -> None:
        self._unknown_caption = None

    def IsShowingUnknownName(self) -> bool:
        return self._unknown_caption is not None

    def GetCaption(self) -> str:
        """What the panel draws: the placeholder while unknown, else the label."""
        return self._unknown_caption if self._unknown_caption is not None else self.GetLabel()


class STComponentMenu(STMenu):
    """Per-component sub-row inside STSubsystemMenu.

    Never invoked from SDK Python; empty subclass satisfies isinstance
    checks if they ever appear in code we load.
    """
    pass


class STTargetMenu(STTopLevelMenu):
    """The whole target list — children are STSubsystemMenu rows.

    Children are DERIVED, not stored. `_row_cache` holds one row per ship ever
    seen (identity-stable, because CycleTarget resolves a row then walks
    siblings from it); `_contacts` is the tuple of perception.Contact records
    pushed each frame. The child list is their intersection, computed on read.

    The records are RETAINED, not unpacked to ships: a contact carries the
    frame's verdict (`perceivable`, `targetable`) and its distance
    (`surface_gu`), and readers reach them through
    `contact_for`. Keeping only the ships would force every reader to run a
    second perception query, which is the duplication this model removes.

    This is why warp needs no target-list code: mid-warp the player's
    containing set is BC's persistent "warp" set (spec §1b), so the pushed
    list is whatever that set holds -- empty unless a mission parked ships
    there -- and the menu follows it like any other set; on arrival it fills
    from the destination set.

    THE LISTING NARROWED ON THIS BRANCH. Before, `_contacts` carried only the
    `IsTargetable()` filter, so `GetObjectEntry` / `GetSubmenuW` /
    `GetNumChildren` still answered for a ship that was out of sensor range or
    cloaked — a caller could resolve a row for a contact the panel never drew.
    Now `_rows()` filters on `Contact.targetable`, which `perceived_by` defines
    as `perceivable and alive_or_wreck and IsTargetable()` — range and cloak
    are folded in, so these three answer for strictly fewer ships than before.
    This is deliberate, and was traced safe rather than assumed safe: the
    displayed list and the radar both take their drawability from this same
    `targetable` projection, not from the row's `IsVisible` flag, so no
    visible UI surface changed; the SDK's `CycleTarget` falls back through its
    `GetFirstChild`/`GetLastChild` path whenever `GetNextChild` returns None,
    so a narrower sibling chain degrades to "wrap to the ends," not a crash;
    and BC's own menu is sensor-gated too —
    `sdk/Build/scripts/Maelstrom/Episode1/E1M2/E1M2.py:6694` calls
    `pSensors.IsObjectVisible(...)` and only *then* asks the menu, which shows
    the SDK does not expect the menu to answer for ships its own sensors have
    already ruled out. A future reader who finds `GetObjectEntry` returning
    None for a ship that is plainly still in the set should land on this
    paragraph, not have to re-derive the reasoning from the diff.
    """

    def __init__(self, label: str = ""):
        # Set before super().__init__ — the base assigns self._children, which
        # is a property here whose getter reads these.
        self._row_cache: dict = {}
        self._contacts: tuple = ()
        # The projection memo (see `_memo`): bumped wherever `_row_cache`
        # gains or loses a row, so the memo never outlives the rows it holds.
        self._row_gen: int = 0
        self._projection_memo = None
        # Ships that were TARGETABLE on the previous push -- the membership
        # this list actually shows (_rows() filters on Contact.targetable).
        # The diff against it is what makes ET_TARGET_LIST_OBJECT_ADDED /
        # _REMOVED possible: set_contacts is pushed on every re-derivation
        # (the sensor sweep and events, host_loop._pump_contacts), so without
        # a previous set there is no crossing to post on.
        self._listed: frozenset = frozenset()
        super().__init__(label)
        _menus.add(self)
        # The last ship the player manually selected — the slot BC's
        # persistent-target hint would live in.
        #
        # NOTHING WRITES IT YET, deliberately. `ClearPersistentTarget` (real
        # SWIG surface, App.py:8074) clears it; the matching Set/Get accessors
        # were ours, unpublished, and had no callers, so they were deleted
        # rather than left looking like a working hook. Build the writer and
        # its reader together if persistent-target restore is ever wanted.
        self._persistent_target_name: str | None = None
        # ...and the subsystem that was locked on it. The original keeps the
        # pair (`m_70`/`m_74`) and the restore re-selects BOTH — the object
        # alone is not what it remembers. Held as the subsystem object rather
        # than a name because a subsystem is only reachable through its ship,
        # which the name half already identifies.
        self._persistent_target_subsystem = None

    # ── Derived membership ───────────────────────────────────────────────────

    def set_contacts(self, contacts) -> None:
        """Push this frame's contacts (perception.Contact records, from
        perception.perceived_by).

        Every row this builds is always `SetVisible()`. `perceived_by`
        defines `targetable = perceivable and alive_or_wreck and
        IsTargetable()`, so `targetable ⇒ perceivable` — a contact this list
        ever draws a row for is, by construction, one it was allowed to
        perceive. A contact that fails detection (nebula, cloak, out of
        sensor range) is simply absent from `_rows()` (filtered on
        `Contact.targetable`, see `_rows`/`GetObjectEntry`); it never becomes
        a greyed-out row, it is removed from the list entirely. There is no
        production path — synthetic or otherwise — that needs this method to
        mark a listed row not-visible.

        THE CONSEQUENCE FOR READERS: this method re-asserts `IsVisible()` for
        everything it lists, on every push, so the flag answers NO question about
        detectability — nothing writes `perceivable` into it. A reader that
        filters on it drops nothing on a pushed frame, and between a
        `SetNotVisible` and the next push it drops the WRONG thing: a live,
        perceivable contact. Read `perceivable` off the record (`contact_for`)
        instead — engine.ui.target_list_view carried exactly such an
        `if is_vis` filter until it was removed.

        THE `SetVisible()` IS NOT DECORATION, and it is not "the row was just
        built so make it visible" either — a fresh row already is. It is state
        NORMALISATION on a REUSED row: `_row_cache` keeps one row per ship for
        the life of the menu, so a row carries whatever the last caller left on
        it. `SetNotVisible` is real SDK surface (STMenu/STSubsystemMenu) driven
        directly against a target-list row today
        (tests/integration/test_target_list_sdk_integration.py::
        test_sdk_cycle_target_skips_invisible), and SDK CycleTarget
        (TacticalInterfaceHandlers.py:701-730) skips any row for which
        `IsVisible() == 0`. Nothing else ever clears that flag, so without the
        re-assert one such call would leave a live, perceivable contact
        permanently unselectable. Pinned by
        tests/unit/test_target_menu_visibility_derived.py::
        test_a_row_left_not_visible_comes_back_on_the_next_push — deleting the
        call fails that test (verified by mutation). Note no *SDK script*
        currently hides a target-list row, so this defends an invariant on
        reused rows rather than fixing a bug the shipped game hits today.

        Idempotent and cheap: rows are built once per ship and reused, so a
        repeated push costs a dict lookup per contact.
        """
        from engine.appc.perception import Contact
        from engine.appc.ships import ShipClass
        self._contacts = tuple(
            c for c in contacts
            if isinstance(c, Contact) and isinstance(c.ship, ShipClass))
        for c in self._contacts:
            if c.ship not in self._row_cache:
                self.RebuildShipMenu(c.ship)
            row = self._row_cache.get(c.ship)
            if row is None:
                continue
            row.SetVisible()
            if c.identified:
                row.ShowRealName()
            elif c.targetable:
                # Allocate "Unknown N" only for a row this list actually
                # draws (_rows() filters on `targetable`) -- `_contacts` now
                # carries a record for every ship in the system, so an
                # untargetable/out-of-range unknown must not consume a number
                # nobody will ever see.
                from engine.appc import unknown_labels
                row.ShowUnknownName(unknown_labels.placeholder(c.ship))
        self._post_membership_changes()

    def set_contact_distances(self, contacts: tuple) -> None:
        """Replace the pushed records with *contacts*, the same records with
        this frame's distances (perception.refresh_distances). Records ONLY:
        no row work, no affiliation, no ET_TARGET_LIST_OBJECT_ADDED /
        _REMOVED. Membership and verdicts change only through set_contacts
        (host_loop._pump_contacts, on the sweep and on events)."""
        self._contacts = contacts

    def contacts(self) -> tuple:
        """The pushed perception.Contact records (every ship in the
        player's system, listed or not)."""
        return self._contacts

    def _post_membership_changes(self) -> None:
        """Post ET_TARGET_LIST_OBJECT_ADDED / _REMOVED for this push's
        crossings, then remember the new membership.

        Gaps #4/#5 in docs/reference/engine/event-emitter-gaps.md. Membership is the
        TARGETABLE subset because that is what this list shows -- a contact
        that is perceivable but not targetable has no row (`_rows`), so it is
        not "on the target list" in the sense the SDK handlers mean.

        Destination is the object itself:
        Bridge/ScienceMenuHandlers.py:244 (ShipIdentified) and :205
        (ExitedSet) both read pEvent.GetDestination(), and
        Maelstrom/Episode3/E3M2/E3M2.py:906 registers ADDED as an INSTANCE
        handler on the Berkeley -- instance dispatch only reaches the
        destination, so a broadcast with some other destination would leave
        that mission beat dead.

        Row LIFETIME is deliberately unchanged: `_row_cache` still keeps one
        row per ship for the life of the menu. This method reports membership;
        it does not manage rows.
        """
        listed = frozenset(c.ship for c in self._contacts if c.targetable)
        if listed == self._listed:
            return
        # Record the NEW membership before posting, not after. AddEvent
        # dispatches synchronously and destination dispatch is deliberately
        # unguarded, so a handler runs inside these loops; one that re-entered
        # set_contacts would otherwise diff against the stale set, double-post,
        # and then have its own result overwritten when this frame resumed.
        # No live re-entrant path exists today -- this is the same ordering
        # ships.py:1592 adopts for ET_TARGET_WAS_CHANGED, and for the same
        # reason. Both differences are computed first so the swap cannot
        # disturb them.
        import App
        added = listed - self._listed
        removed = self._listed - listed
        self._listed = listed
        for ship in added:
            self._post_membership(App.ET_TARGET_LIST_OBJECT_ADDED, ship)
        for ship in removed:
            self._post_membership(App.ET_TARGET_LIST_OBJECT_REMOVED, ship)

    def _post_membership(self, event_type, ship) -> None:
        import App
        evt = App.TGEvent_Create()
        evt.SetEventType(event_type)
        evt.SetSource(self)
        evt.SetDestination(ship)
        App.g_kEventManager.AddEvent(evt)

    def contact_for(self, ship):
        """The pushed Contact record for ``ship``, or None if it is not a
        current contact.

        The read path for everything the record already answers — most of all
        `surface_gu`, BC's range readout. Callers must use this rather than
        re-deriving distance from world positions; that duplication is what
        let five call sites drift onto two different conventions.
        """
        return self._memo()[4].get(ship)

    def surface_gu_to(self, ship, observer) -> float:
        """Surface distance from *observer* to *ship*, in GU. ALWAYS answers.

        The cache half of the two range readouts (see the module-level
        `surface_gu_to`, which is what they actually call): read this frame's
        pushed record if there is a usable one, otherwise measure. It lives on
        the menu because the record is the menu's state — asking perception for
        it made the model layer import App to reach this class, which is the
        cycle this method's move broke.

        Fast path: the record the host loop already pushed this frame
        (host_loop._pump_contacts, before the panels render). Reading it beats
        calling perceived_by again, which would redo the whole per-observer
        pass to answer one number.

        Miss path: `perception.measure_surface_gu_to`, the same arithmetic the
        records themselves were built from — one implementation, not one plus a
        copy. Deliberately NOT inlined here; a second derivation inside the menu
        is precisely how five call sites drifted onto two conventions before.
        Two ways to miss from here (the third, no menu at all, can only be seen
        by the module-level function):

          * a targeted PLANET or station. contact_index buckets ShipClass only,
            so an ObjectClass never has a record — and this is where the
            convention earns its keep (orbiting Haven reads 26 km, not 42; on a
            ship the radius subtraction is a rounding error).
          * a NaN record. RebuildShipMenus synthesises `surface_gu=NaN` on
            purpose because it takes a set, not an observer, and so cannot
            answer distance. NaN is treated as a miss; without that, "nan km"
            would render on screen.

        ⚠️ *observer* is used ONLY on the miss path. The record path returns
        `contact.surface_gu` whoever you pass, because this menu stores no
        observer alongside its contacts and so cannot check: it holds one
        frame's push, and that push came from the player.
        `surface_gu_to(ship, other_ship)` will therefore silently hand back the
        PLAYER's distance whenever a record exists. Both callers pass the
        player, so this is consistent today — but do not read this as answering
        a per-observer question; it does not, and making it do so means putting
        the observer into the pushed record.

        *observer* is required and must not be None: measuring a distance from
        nowhere has no answer, and there is no sentinel to hand back (that is
        the whole point). Both callers already hold the player and bail before
        reaching here without one — ship_display_panel returns (None, None) on
        a null player, and the reticle is not built without one — so requiring
        it deletes two unreachable branches rather than pushing work onto
        anybody.
        """
        from engine.appc.perception import measure_surface_gu_to
        contact = self.contact_for(ship)
        # `x != x` is the NaN test that needs no import and no isinstance:
        # Contact.surface_gu is always a float.
        if contact is not None and contact.surface_gu == contact.surface_gu:
            return contact.surface_gu
        return measure_surface_gu_to(ship, observer)

    def _rows(self) -> list:
        """The projection: cached rows for the current TARGETABLE contacts.

        `targetable` is the record's own verdict — it already folds in
        IsTargetable(), death, and the wreck-linger window — so every reader
        that walks these children (the target list, the radar) gets its
        drawability from ONE answer. It says nothing about the rows'
        `IsVisible` flag, which `set_contacts` asserts True for everything
        listed here; see that method's docstring.

        Defensive on both attributes: `_children` is a property, so anything
        that reads it during base-class construction would land here before
        __init__ finishes. A missing _private name raises AttributeError, so
        getattr-with-default is the guard that works.
        """
        return self._memo()[2]

    def _memo(self) -> tuple:
        """`(contacts_obj, row_gen, rows, index_of, contact_of)`, rebuilt only
        when `_contacts` is a different object or `_row_cache` changed.

        `index_of` is `{id(row): first index}` and `contact_of` is
        `{ship: first record}`: first match, as `list.index` and the old
        `contact_for` loop answered for a duplicated ship. The returned `rows`
        list is shared with internal readers, which never mutate it; the
        `_children` property hands out a copy.

        Defensive on both attributes, for the reason `_rows` always was:
        `_children` is a property, so a read during base-class construction
        lands here before __init__ finishes.
        """
        contacts = getattr(self, "_contacts", None)
        gen = getattr(self, "_row_gen", 0)
        memo = getattr(self, "_projection_memo", None)
        if memo is not None and memo[0] is contacts and memo[1] == gen:
            return memo
        cache = getattr(self, "_row_cache", None)
        rows: list = []
        index_of: dict = {}
        contact_of: dict = {}
        if contacts:
            for c in contacts:
                ship = c.ship
                contact_of.setdefault(ship, c)
                if cache and c.targetable and ship in cache:
                    row = cache[ship]
                    index_of.setdefault(id(row), len(rows))
                    rows.append(row)
        memo = (contacts, gen, rows, index_of, contact_of)
        if hasattr(self, "_row_gen"):
            self._projection_memo = memo
        return memo

    @property
    def _children(self) -> list:
        # STMenu.__init__ assigns self._children = []; the setter below absorbs
        # that. Everything that reads children — base class, SDK, our CEF views
        # — goes through this, so nothing can bypass the projection. A COPY:
        # STMenu.AddChild/RemoveChild/KillChildren mutate it in place, which
        # must stay a no-op rather than corrupt the memo.
        return list(self._rows())

    @_children.setter
    def _children(self, value) -> None:
        # Membership is derived; there is nothing to store. STMenu.__init__ and
        # KillChildren both assign here and both are correctly no-ops.
        pass

    # ── Sibling traversal required by CycleTarget ──
    def GetFirstChild(self):
        rows = self._rows()
        return rows[0] if rows else None

    def GetLastChild(self):
        rows = self._rows()
        return rows[-1] if rows else None

    def GetNextChild(self, child):
        _, _, rows, index_of, _ = self._memo()
        i = index_of.get(id(child))
        if i is None:
            return None
        return rows[i + 1] if i + 1 < len(rows) else None

    def GetPrevChild(self, child):
        _, _, rows, index_of, _ = self._memo()
        i = index_of.get(id(child))
        if i is None:
            return None
        return rows[i - 1] if i > 0 else None

    def GetNumChildren(self) -> int:
        return len(self._rows())

    def GetObjectEntry(self, ship):
        """Return the listed STSubsystemMenu whose GetShip() is ``ship``.

        SDK: TacticalInterfaceHandlers.py:711 (CycleTarget). Identity
        comparison — the SDK passes the actual ShipClass object.

        Returns None for a ship that is not LISTED even if a row is cached, so
        this agrees with the projection by construction — SDK CycleTarget must
        never be able to select a contact the panel drops. `_contacts` is now
        wider than the listing (it carries a record for every ship in the
        system, targetable or not), so the gate is the record's `targetable`
        flag, which is exactly what `_rows` filters on.
        """
        c = self.contact_for(ship)
        if c is None or not c.targetable:
            return None
        return self._row_cache.get(ship)

    def GetSubmenuW(self, label) -> "STMenu | None":
        """Return the listed row whose GetLabel() is ``label``, else None.

        Searches the PROJECTION rather than STMenu._submenus, for the same
        reason GetObjectEntry does: rows are never AddChild'd here (AddChild is
        a no-op on a derived list), so _submenus would stay empty forever, and a
        second registry could disagree with what the panel draws. A ship that is
        not a current contact returns None.

        Rows are labelled with the ship's display name, which is exactly what
        the SDK looks up:
          * Maelstrom/Episode2/E2M0/E2M0.py:3692-3697 — resolves a Warbird's
            row (a localized string from the mission database) to point a
            tutorial arrow at it.
          * Maelstrom/Episode1/E1M2/E1M2.py:6685,6697 — same shape via the
            narrow GetSubmenu spelling, which STMenu delegates to this method,
            so overriding here serves both.
        """
        key = str(label)
        for row in self._rows():
            if row.GetLabel() == key:
                return row
        return None

    # ── Mutators SDK scripts actually call ──

    def ClearTargetList(self) -> None:
        """SDK: Multiplayer/MissionShared.py:353.

        Under a derived list this can only drop the cached rows — the contents
        come back on the next push if those ships are still present. That is
        correct for its real caller (MissionShared.ClearShips deletes the ships
        immediately afterwards, so the next push is empty anyway).

        `_listed` is reset alongside, or it would outlive the rows it
        describes: the next push would find those ships already "listed" and
        skip their ET_TARGET_LIST_OBJECT_ADDED even though their rows were
        destroyed and rebuilt. Resetting means the next push re-announces
        whatever is still there, which is the honest reading -- this method
        empties the list, and everything that comes back has re-entered it.
        """
        self._row_cache.clear()
        self._row_gen += 1
        self._contacts = ()
        self._listed = frozenset()
        # The push is no longer every frame: ask for the next one.
        from engine.appc import contact_refresh
        contact_refresh.mark_dirty("clear_target_list")

    def ClearPersistentTarget(self) -> None:
        """SDK: TacticalInterfaceHandlers.py:656, HelmMenuHandlers.py:947,
        MissionShared.py:354.

        Clears BOTH halves of the pair. The original remembers an object AND
        the subsystem that was targeted on it (`m_70`/`m_74`), and the restore
        re-selects both — so clearing only the object would leave a subsystem
        outliving the thing it belonged to.
        """
        self._persistent_target_name = None
        self._persistent_target_subsystem = None

    def RebuildShipMenu(self, ship) -> None:
        """Create or refresh the cached row for ``ship``. SDK callsites:
        MissionLib.py:2200, MissionLib.py:2225 (HideSubsystems /
        ShowSubsystems).

        It no longer decides whether the ship is LISTED — set_contacts does
        that — so a mission may refresh a ship in another set harmlessly.

        Passes ``App.CT_SHIP_SUBSYSTEM`` to ``StartGetSubsystemMatch`` so
        all subsystems (sensor, impulse, warp, weapons, shields, hull, etc.)
        are iterated and each gets a child STMenu row under the ship row.

        Silently no-ops when ``ship`` is not a ``ShipClass`` instance.
        Reason: before Stage 4d ``TGObject``'s catch-all ``__getattr__``
        returned ``_Stub()`` for any missing attribute, so
        ``hasattr(obj, "StartGetSubsystemMatch")`` was True for every
        TGObject subclass — including the bridge
        interior ObjectClass in the "bridge" set on this codebase.
        Iterating subsystems on such a stub leads to an infinite loop
        (``_Stub() is not None`` is True). The isinstance check rejects
        non-ships at the API boundary.
        """
        import App as _App
        from engine.appc.ships import ShipClass
        if ship is None or not isinstance(ship, ShipClass):
            return
        row = self._row_cache.get(ship)
        if row is None:
            # Target-list label uses the localized display name ("USS Sovereign",
            # "Galor"), not the raw internal identifier ("player",
            # "Cardassian_Galor1"). The hail list already does this; the target
            # list regressed to identifiers once sensor-identification began
            # populating it. Affiliation/group lookups still key off GetName().
            row = STSubsystemMenu(ship, ship.GetDisplayName())
            self._row_cache[ship] = row
            self._row_gen += 1
        row.KillChildren()
        kIter = ship.StartGetSubsystemMatch(_App.CT_SHIP_SUBSYSTEM)
        sub = ship.GetNextSubsystemMatch(kIter)
        while sub is not None:
            self._add_subsystem_row(row, sub)
            sub = ship.GetNextSubsystemMatch(kIter)
        ship.EndGetSubsystemMatch(kIter)

    def _add_subsystem_row(self, parent_row, sub):
        """Add a row for `sub` under `parent_row`, then recurse into its
        child subsystems so aggregators (Phasers, Impulse Engines, Tractors,
        ...) become expandable parents of their leaves.

        Filtering rules:

        * The **hull** is never a subsystem row — it is the ship-level bar.
          (An asteroid's hull property is Targetable(1), so it must be
          excluded by type, not by the targetable flag.)
        * A **targetable** subsystem gets a row; its children recurse under it.
        * A **non-targetable** subsystem gets a row *only if something
          targetable lives beneath it* — it is then a GROUP HEADER. With
          nothing targetable beneath, it is dropped entirely (an inert
          asteroid's Shield Generator / Power Plant, or a childless
          "Engineering", simply vanishes).

        `IsTargetable()` answers "can the player LOCK this?", NOT "should it
        be displayed?". Every aggregator in BC's hardpoints is
        `SetTargetable(0)` — "Warp Engines", "Impulse Engines", "Phasers",
        "Torpedoes", "Tractors" (49/52 WeaponSystem, 23/24 WarpEngine, 28/29
        ImpulseEngine across the 52 files in sdk/.../Hardpoints) — while their
        nacelles/banks/tubes are `SetTargetable(1)`. So treating the flag as a
        display filter deletes every group header on essentially every ship,
        which is what commit 215dfad0 did: a Galaxy rendered as 26 flat rows.

        That commit took its rule from `AI/Preprocessors.
        GetTargetableSubsystems` (Preprocessors.py:949-961), which flattens
        deliberately — it is building the AI's list of lockable leaves, a
        different question from what the menu should draw. `MissionLib.
        HideSubsystems`, cited as the other justification, cannot discriminate
        between the two rules: it sets Targetable(0) on *every* subsystem
        including the leaves, so the menu empties either way.
        """
        from engine.appc.subsystems import HullSubsystem
        if isinstance(sub, HullSubsystem):
            return
        if not (_is_targetable(sub) or _has_targetable_descendant(sub)):
            return
        label = sub.GetName() if hasattr(sub, "GetName") else ""
        sub_row = STMenu(label)
        parent_row.AddChild(sub_row)
        n = sub.GetNumChildSubsystems() if hasattr(sub, "GetNumChildSubsystems") else 0
        for i in range(n):
            child = sub.GetChildSubsystem(i)
            if child is not None:
                self._add_subsystem_row(sub_row, child)

    def RebuildShipMenus(self, source_set=None) -> None:
        """Bulk refresh from a set. Never called from SDK Python.

        NOT the engine auto-population hook — it used to be, and this docstring
        used to call it "a single entry point" for one, which is stale. The
        hook is `host_loop._pump_contacts`, which pushes
        `perception.perceived_by(player)` on the sensor sweep and on events
        (engine.appc.contact_refresh). This is a
        bootstrap/test-population helper and nothing more.

        It pushes membership rather than appending children, so its effect is
        the same as set_contacts over that set's ships. Non-ship members are
        skipped — see RebuildShipMenu for the underlying reason.

        In this codebase the "bridge" set holds the bridge interior
        only; spawned ships live in mission-named spatial sets like
        "Biranu1". Pass that spatial set explicitly to populate the
        target list from real ships.

        ⚠️ It takes a SET, not an observer, so it cannot answer perception:
        the records it synthesises are flat "listed and drawable" with NO
        distance. Only the host loop's `perceived_by` push carries a real one.
        This exists for bootstrap/test population only.

        The distance is NaN, not 0.0, and that is deliberate — keep it.
        `contact_for` cannot tell a synthesised zero from a genuine one, so a
        reader that trusted these would render a perfectly plausible
        "0.00 km", and a believable wrong number is the worst failure mode this
        codebase has (same shape as the silent `_Stub` no-ops in
        docs/stub_heatmap.md). NaN is the value no reader can mistake for an
        answer.

        The hazard is now caught rather than merely visible.
        `surface_gu_to` — the single read path for both range
        readouts — treats a NaN record as a miss and measures against the
        observer instead, so a push from here no longer puts "nan km" on
        screen. That is a property of the reader, not a licence to synthesise
        0.0 here: any NEW reader of `contact_for(...).surface_gu` must handle
        NaN itself (pinned by tests/unit/test_readers_share_one_distance.py::
        test_bulk_rebuild_synthesises_no_distance_at_all).
        """
        import App as _App
        from engine.appc.perception import Contact
        from engine.appc.ships import ShipClass
        if source_set is None:
            source_set = _App.g_kSetManager.GetSet("bridge")
        if source_set is None:
            return
        nan = float("nan")
        self.set_contacts([
            # subsystems_targetable=True is explicit, not the dataclass
            # default acquired by accident: this synthesiser has no cloak
            # state to consult (it takes a SET, not an observer), and a
            # silently-inherited True is exactly the "believable wrong
            # number" this method's own distance handling goes out of its
            # way to avoid — see the NaN-distance note above.
            Contact(ship=o, surface_gu=nan,
                    perceivable=True, targetable=True,
                    subsystems_targetable=True)
            for o in source_set.GetObjectList() if isinstance(o, ShipClass)])

    def ResetAffiliationColors(self) -> None:
        """Recompute every row's affiliation token. SDK callsites:
        Maelstrom/Episode2/E2M2.py:789, E2M6.py:1066 — invoked after
        a mission reassigns ships between groups."""
        from engine.core.game import Game_GetCurrentGame
        game = Game_GetCurrentGame()
        mission = None
        if game is not None:
            ep = game.GetCurrentEpisode()
            if ep is not None:
                mission = ep.GetCurrentMission()
        for child in self._children:
            if isinstance(child, STSubsystemMenu):
                child.SetAffiliation(resolve_affiliation(child.GetShip(), mission))


# ── Module-level singleton + factory ─────────────────────────────────────────

_target_menu_singleton: STTargetMenu | None = None


def STTargetMenu_CreateW(label: str = "") -> STTargetMenu:
    """SDK factory — Bridge/TacticalMenuHandlers.py:492."""
    global _target_menu_singleton
    _target_menu_singleton = STTargetMenu(str(label))
    return _target_menu_singleton


def STTargetMenu_GetTargetMenu() -> "STTargetMenu | None":
    """SDK accessor — TacticalInterfaceHandlers + MissionLib + others."""
    return _target_menu_singleton


def surface_gu_to(ship, observer) -> float:
    """Surface distance from *observer* to *ship*, in GU. ALWAYS answers.

    THE read path for the on-screen range readouts (engine.ui.reticle_text and
    engine.ui.ship_display_panel), and the only distance derivation either of
    them performs. Callers do ONE unconditional read; there is deliberately no
    sentinel for them to branch on, because the branch is how the duplication
    came back last time. Both readouts used to keep their entire original
    computation as a `if dist is None:` fallback, which added a layer instead of
    replacing one — the single worst regression this subsystem has had.

    This function exists rather than making the readouts fetch the singleton
    themselves for exactly that reason: `STTargetMenu_GetTargetMenu()` is None
    on boot frames and in headless fixtures, so a caller holding the menu would
    need an `if menu is None:` branch — and that branch is where a caller-side
    recomputation grows back. Resolving the singleton here keeps the third miss
    case (no menu at all) inside the one implementation.

    The record/NaN/observer semantics are `STTargetMenu.surface_gu_to`'s; read
    that docstring before relying on the *observer* argument, which the record
    path ignores.
    """
    from engine.appc.perception import measure_surface_gu_to
    menu = STTargetMenu_GetTargetMenu()
    if menu is None:
        return measure_surface_gu_to(ship, observer)
    return menu.surface_gu_to(ship, observer)


def _reset_target_menu_singleton() -> None:
    """Test-only — clear singleton between tests."""
    global _target_menu_singleton
    _target_menu_singleton = None


# ── Lenient cast helpers ─────────────────────────────────────────────────────

def STSubsystemMenu_Cast(obj):
    """Mirrors STMenu_Cast lenient pass-through in characters.py (a
    passed-through object answers only its own BC surface: see there)."""
    if isinstance(obj, STSubsystemMenu):
        return obj
    if obj is None:
        return None
    return obj


def STComponentMenu_Cast(obj):
    """Mirrors STMenu_Cast lenient pass-through in characters.py.

    Although STComponentMenu is never invoked from SDK Python
    scripts (engine-internal in original BC), the cast helper is
    exported by App.py and may be hit by tooling that catches
    every public symbol. Same three-branch semantics as
    STSubsystemMenu_Cast.
    """
    if isinstance(obj, STComponentMenu):
        return obj
    if obj is None:
        return None
    return obj


# ── Cloak → target-menu gate ─────────────────────────────────────────────────
#
def resolve_affiliation(ship, mission) -> str:
    """Mission groups override static ship-property affiliation.

    Returns one of "FRIENDLY", "ENEMY", "NEUTRAL", "UNKNOWN" — the
    engine layer maps these to the radar colour palette from
    docs/superpowers/ui_designs/SDK_UI_API.md §1.4.
    """
    if mission is None or ship is None:
        return "UNKNOWN"
    name = ship.GetName()
    if mission.GetFriendlyGroup().IsNameInGroup(name):
        return "FRIENDLY"
    if mission.GetEnemyGroup().IsNameInGroup(name):
        return "ENEMY"
    if mission.GetNeutralGroup().IsNameInGroup(name):
        return "NEUTRAL"
    return "UNKNOWN"


# ── Persistent target: remember, and restore on the periodic refresh ────────
# Emitter gap #10, the last of the twelve. The mechanism is RECOVERED from the
# clean-room RE project's reconstruction of the restore routine, after the
# reference server could not reach it (no object model for STTargetMenu, no
# reconstructed body for ClearPersistentTarget).
#
# What was established, and what this code is built to:
#
#   * The restore is driven from the target menu's PERIODIC REFRESH, not from
#     an object-entered-set event. An event hook was our own earlier guess and
#     it was wrong: it would restore and clear at different moments.
#   * The engine clears the memory in exactly ONE circumstance -- the
#     remembered object no longer resolves, or resolves to something dead.
#     A merely not-currently-targetable object SKIPS THE TICK and keeps the
#     memory. Getting that asymmetry backwards means a ship that cloaks once
#     is forgotten forever and the feature quietly stops working.
#   * Nothing clears the memory after a successful restore.
#   * The restore event is posted BEFORE the target changes.
#   * The restore carries the SUBSYSTEM. In the original this is the second
#     argument to SetTargetHandle, which the reference corpus documents as an
#     int flag -- a mis-typing the RE project corrected: it is a
#     ShipSubsystem*, and the restore is the only one of eight call sites that
#     passes it non-null.
#
# TWO DEFAULTS ARE OURS, not recovered (see docs/reference/engine/event-emitter-gaps.md):
# we restore only when the player has no current target, and we resolve only
# within the player's current set.


def remember_player_target(player) -> None:
    """Record the player's current target + subsystem as the persistent pair.

    Called every frame from the host loop. The original maintains this
    unconditionally on every player target/subsystem change; a per-frame
    capture is the same thing for any target that exists for at least one
    frame, without needing a hook on every mutation site.

    Only ever records a REAL target. Losing the target must not erase the
    memory -- outliving the drop is the entire feature.
    """
    if player is None:
        return
    menu = STTargetMenu_GetTargetMenu()
    if menu is None:
        return
    target = player.GetTarget()
    if target is None:
        return
    name = target.GetName()
    if not name:
        return
    menu._persistent_target_name = name
    menu._persistent_target_subsystem = player.GetTargetSubsystem()


def attempt_persistent_restore(player) -> bool:
    """Re-select the remembered target if it is available again.

    Runs on the periodic target-list refresh. Returns True if a restore
    happened. Guard order is load-bearing and is the RE project's, not ours:

      1. nothing remembered            -> nothing to do
      2. gone, or resolves but dead    -> CLEAR the memory
      3. alive but not targetable      -> SKIP this tick, KEEP the memory
      4. otherwise                     -> restore

    Deliberately NOT called from `set_contacts`. That is a data push, and a
    restore is a game-state mutation; the same separation `reconcile_subsystem_lock`
    needed when it sat inside `render_payload` and the UI throttle silently
    delayed it.
    """
    menu = STTargetMenu_GetTargetMenu()
    if menu is None or player is None:
        return False
    name = menu._persistent_target_name
    if not name:
        return False

    # OUR DEFAULT: never override a live selection.
    if player.GetTarget() is not None:
        return False

    pSet = player.GetContainingSet()
    remembered = pSet.GetObject(name) if pSet is not None else None
    if remembered is None or not _persistent_target_alive(remembered):
        menu.ClearPersistentTarget()
        return False

    contact = menu.contact_for(remembered)
    if contact is None or not contact.targetable:
        return False                      # skip the tick; memory survives

    _post_restore_event(player, remembered)
    player.SetTarget(remembered)
    subsystem = menu._persistent_target_subsystem
    if subsystem is not None:
        player.SetTargetSubsystem(subsystem)
    return True


def _persistent_target_alive(obj) -> bool:
    """The liveness half of the clear test.

    The original gates its clear on the same pair its menu-membership scan
    uses. Ours is `perception.perceived_by`'s `alive_or_wreck`, so this is
    that same predicate rather than a second opinion — a targetable wreck is
    still a legitimate thing to have remembered.
    """
    from engine.appc.ship_death import _out_of_action, is_targetable_wreck
    try:
        return (not _out_of_action(obj)) or is_targetable_wreck(obj)
    except Exception:
        return False


def _post_restore_event(player, remembered) -> None:
    """Post ET_RESTORE_PERSISTENT_TARGET, BEFORE the target actually changes.

    `Bridge/TacticalMenuHandlers.py:958` increments a counter so the
    target-changed handler that follows does not clear Felix's "Target At
    Will". Posted after the change, the counter arrives too late and a
    re-selection the player never made silently cancels their setting.

    The original appends both events to a FIFO queue, relying on ordering
    within it. Our AddEvent dispatches SYNCHRONOUSLY, which gives the same
    invariant more strongly: this handler runs to completion before SetTarget
    is even called. Do not "fix" this into a queue — the warning that
    motivated the queue does not apply to an inline dispatch.

    No integer parameter, deliberately. Of the six engine subscribers to the
    target-changed event five read only the ship, and the multiplayer
    serializer reads the second field behind a null guard: omitting it is
    safe, and putting an int there is the one unsafe choice.
    """
    import App
    evt = App.TGEvent_Create()
    evt.SetEventType(App.ET_RESTORE_PERSISTENT_TARGET)
    evt.SetSource(remembered)
    evt.SetDestination(player)
    App.g_kEventManager.AddEvent(evt)
