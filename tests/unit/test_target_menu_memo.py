"""STTargetMenu's child projection is memoised: one build per contact push."""
import App
from engine.appc.ships import ShipClass
from engine.appc.perception import Contact


class _CountingContact:
    """Duck-typed contact whose `targetable` read is the projection's per-row
    work, so the read count is the build count times the contact count."""
    reads = 0
    ship_reads = 0

    def __init__(self, ship):
        self._ship = ship
        self.surface_gu = 0.0
        self.perceivable = True

    @property
    def ship(self):
        type(self).ship_reads += 1
        return self._ship

    @property
    def targetable(self):
        type(self).reads += 1
        return True


def _ship(name):
    s = ShipClass()
    s.SetName(name)
    return s


def _menu():
    App._reset_target_menu_singleton()
    return App.STTargetMenu_CreateW("Targets")


def _rec(ship):
    return Contact(ship=ship, surface_gu=0.0, perceivable=True, targetable=True)


def _counting_menu(n):
    menu = _menu()
    ships = [_ship("S%d" % i) for i in range(n)]
    for s in ships:
        menu.RebuildShipMenu(s)
    menu._contacts = tuple(_CountingContact(s) for s in ships)
    _CountingContact.reads = 0
    _CountingContact.ship_reads = 0
    return menu, ships


def test_full_walk_builds_rows_once():
    menu, ships = _counting_menu(20)
    seen = []
    row = menu.GetFirstChild()
    while row is not None:
        seen.append(row.GetShip())
        row = menu.GetNextChild(row)
    assert seen == ships
    assert _CountingContact.reads == 20


def test_contact_for_is_a_lookup():
    menu, ships = _counting_menu(20)
    for s in ships:
        assert menu.contact_for(s).ship is s
    # one projection build + one contact map build: ~2n reads, not n^2/2
    assert _CountingContact.ship_reads <= 3 * 20
    assert _CountingContact.reads == 20


def test_stale_row_next_child_is_none_after_forget_ship():
    from engine.appc.target_menu import forget_ship
    menu = _menu()
    a, b = _ship("A"), _ship("B")
    menu.RebuildShipMenu(a)
    menu.RebuildShipMenu(b)
    menu.set_contacts([_rec(a), _rec(b)])
    row_a = menu.GetFirstChild()
    assert menu.GetNextChild(row_a).GetShip() is b
    forget_ship(a)
    assert menu.GetNextChild(row_a) is None
    assert menu.GetNumChildren() == 1


def test_rebuild_ship_menu_row_appears_without_new_push():
    menu = _menu()
    a, b = _ship("A"), _ship("B")
    menu.RebuildShipMenu(a)
    menu._contacts = (_rec(a), _rec(b))
    assert menu.GetNumChildren() == 1
    menu.RebuildShipMenu(b)
    assert menu.GetNumChildren() == 2
    assert menu.GetLastChild().GetShip() is b


def test_add_child_leaves_projection_unchanged():
    menu = _menu()
    a = _ship("A")
    menu.RebuildShipMenu(a)
    menu.set_contacts([_rec(a)])
    assert menu.GetNumChildren() == 1
    menu.AddChild(App.STMenu_CreateW("extra"))
    assert menu.GetNumChildren() == 1
    assert len(menu._children) == 1
    menu._children.append(object())
    assert menu.GetNumChildren() == 1


def test_duplicate_ship_keeps_first_match():
    menu = _menu()
    a, b = _ship("A"), _ship("B")
    menu.RebuildShipMenu(a)
    menu.RebuildShipMenu(b)
    first, dup = _rec(a), _rec(a)
    menu._contacts = (first, _rec(b), dup)
    row_a = menu.GetFirstChild()
    # list.index semantics: first occurrence of the row is index 0
    assert menu.GetNextChild(row_a).GetShip() is b
    assert menu.GetPrevChild(row_a) is None
    assert menu.contact_for(a) is first


def test_new_contacts_object_invalidates():
    menu = _menu()
    a, b = _ship("A"), _ship("B")
    menu.RebuildShipMenu(a)
    menu.RebuildShipMenu(b)
    menu._contacts = (_rec(a),)
    assert menu.GetNumChildren() == 1
    menu._contacts = (_rec(a), _rec(b))
    assert menu.GetNumChildren() == 2
    assert menu.contact_for(b) is not None
