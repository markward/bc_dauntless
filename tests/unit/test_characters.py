from tests.helpers import sub_members as _sm
import App
from engine.appc.characters import (
    CharacterClass, CharacterClass_Create, CharacterClass_Cast, CharacterClass_GetObject,
    CharacterClass_SetVolumeForLineType, CharacterClass_GetVolumeForLineType,
    STButton, STMenu, STTopLevelMenu,
    STButton_Create, STButton_CreateW, STTopLevelMenu_CreateW, STMenu_Cast, STTopLevelMenu_Cast,
)
from engine.appc.objects import ObjectClass
from engine.appc.sets import SetClass


# ── CharacterClass basics ────────────────────────────────────────────────────

def test_character_class_inherits_object_class():
    c = CharacterClass_Create("body.nif", "head.nif")
    assert isinstance(c, ObjectClass)


def test_character_class_factory_records_nif_paths():
    c = CharacterClass_Create("Bodies/X.nif", "Heads/Y.nif")
    assert c.GetBodyNIF() == "Bodies/X.nif"
    assert c.GetHeadNIF() == "Heads/Y.nif"


def test_character_class_create_null_returns_empty():
    c = App.CharacterClass_CreateNull()
    assert isinstance(c, CharacterClass)
    assert c.GetBodyNIF() == ""


def test_character_name_round_trip():
    c = CharacterClass_Create()
    c.SetCharacterName("Picard")
    assert c.GetCharacterName() == "Picard"


def test_yes_sir_round_trip():
    c = CharacterClass_Create()
    c.SetYesSir("YesCaptain01.wav")
    assert c.GetYesSir() == "YesCaptain01.wav"


def test_replace_body_and_head():
    # The SDK passes TEXTURE paths to ReplaceBodyAndHead (not NIFs). The body
    # and head NIFs from CharacterClass_Create must be preserved; the textures
    # land in the separate texture fields.
    c = CharacterClass_Create("a.nif", "b.nif")
    c.ReplaceBodyAndHead("c.tga", "d.tga")
    assert c.GetBodyNIF() == "a.nif"
    assert c.GetHeadNIF() == "b.nif"
    ap = c.appearance()
    assert ap["body_tex"] == "c.tga"
    assert ap["head_tex"] == "d.tga"


def test_database_round_trip():
    c = CharacterClass_Create()
    db = object()
    c.SetDatabase(db)
    assert c.GetDatabase() is db


# ── Animation / facial / phoneme registration ────────────────────────────────

def test_add_facial_image_keyed_by_type():
    c = CharacterClass_Create()
    c.AddFacialImage(0, "Picard_neutral.tga")
    c.AddFacialImage(1, "Picard_angry.tga")
    assert c._facial_images[0] == "Picard_neutral.tga"
    assert c._facial_images[1] == "Picard_angry.tga"


def test_add_animation_appends():
    c = CharacterClass_Create()
    c.AddAnimation("walk", 1.0)
    c.AddAnimation("idle", 0.5)
    assert len(c._animations) == 2


def test_clear_animations():
    # Task 9: ClearAnimations() is now queue-aware (drains _anim_current /
    # _anim_pending + the target/glance name buffers — see
    # tests/unit/test_character_anim_queue.py for full coverage of that
    # contract). The legacy AddAnimation (name, path) registry is a separate
    # bookkeeping list that ClearAnimations never touched even in tier-0, so
    # it must survive untouched here; the load-bearing behaviour is that
    # calling ClearAnimations() on a character with animations queued (or
    # none at all) never raises.
    c = CharacterClass_Create()
    c.AddAnimation("walk", 1.0)
    c.ClearAnimations()
    assert c._animations == [("walk", 1.0)]


def test_clear_animations_of_type_removes_matching_queue_records():
    # Task 9: ClearAnimationsOfType now keys on the CAT_ category of queued
    # AnimRec records (the SP2 queue), not the legacy AddAnimation registry
    # (which carries no category and is left untouched).
    from engine.appc.character_anim_queue import AnimRec
    c = CharacterClass_Create()
    c.AddAnimation("walk", 1.0)
    c.AddAnimation("idle", 1.0)
    c._anim_pending.append(AnimRec(category=CharacterClass.CAT_BREATHE, play=object()))
    c._anim_pending.append(AnimRec(category=CharacterClass.CAT_TURN, play=object()))
    c.ClearAnimationsOfType(CharacterClass.CAT_BREATHE)
    assert len(c._animations) == 2
    cats = [r.category for r in c._anim_pending]
    assert cats == [CharacterClass.CAT_TURN]


# ── State flags ──────────────────────────────────────────────────────────────

def test_set_flags_and_is_state_set():
    c = CharacterClass_Create()
    assert c.IsStateSet(CharacterClass.CS_STANDING) == 0
    c.SetFlags(CharacterClass.CS_STANDING)
    assert c.IsStateSet(CharacterClass.CS_STANDING) == 1
    c.ClearFlags(CharacterClass.CS_STANDING)
    assert c.IsStateSet(CharacterClass.CS_STANDING) == 0


def test_set_hidden_flips_is_hidden():
    c = CharacterClass_Create()
    c.SetHidden()
    assert c.IsHidden() == 1


def test_set_hidden_honors_argument_and_can_reveal():
    # BC-faithful: SetHidden(0) REVEALS. MissionLib.ViewscreenOn hides a look-at
    # set then SetHidden(0)s the hailing character to show it on the viewscreen.
    c = CharacterClass_Create()
    c.SetHidden(1)
    assert c.IsHidden() == 1
    c.SetHidden(0)
    assert c.IsHidden() == 0


def test_set_standing_no_arg_flips_state():
    c = CharacterClass_Create()
    c.SetStanding()
    assert c.IsStanding() == 1


def test_set_standing_with_mode_records_mode():
    c = CharacterClass_Create()
    c.SetStanding(CharacterClass.SITTING_ONLY)
    assert c._data["StandingMode"] == CharacterClass.SITTING_ONLY


# ── Speaking / animating queries (Phase 1 quiet defaults) ────────────────────

def test_default_speaking_queries():
    c = CharacterClass_Create()
    assert c.IsSpeaking() == 0
    assert c.IsAnimating() == 0
    # SP3 Task 4: routed through the owned SpeakQueue -- a fresh character has
    # nothing enqueued, so this is 0 (was a hardcoded always-1 stub).
    assert c.IsReadyToSpeak() == 0
    assert c.IsRandomAnimationEnabled() == 1
    assert c.IsMenuEnabled() == 1


# ── Menu wiring ──────────────────────────────────────────────────────────────

def test_get_menu_null_handle_until_set():
    """Appc null-pointer semantics: an unattached character's GetMenu() is a
    FALSY null handle (AttachMenuTo*'s `if (pChar.GetMenu()):` detach-guard
    skips — the old truthy auto-vivified orphan sent re-attach down the
    detach branch, crashing on missing submenus) that is still fully
    dereferenceable (MissionLib.DetachCrewMenus calls DetachMenuFrom*
    unconditionally, and those bodies chain GetSubmenuW/RemoveHandler on it)."""
    from engine.appc.characters import STTopLevelMenu_CreateNull
    c = CharacterClass_Create()
    c.SetCharacterName("Tactical")
    null = c.GetMenu()
    assert not null
    # DetachMenuFromHelm's chain must no-op, not crash.
    null.GetSubmenuW("Orbit Planet").RemoveHandlerForInstance(1076, "x.y")
    assert null.GetButtonW("Report") is None
    # DetachMenuFrom* re-null via SetMenu(STTopLevelMenu_CreateNull()).
    c.SetMenu(STTopLevelMenu("Custom"))
    assert c.GetMenu()
    c.SetMenu(STTopLevelMenu_CreateNull())
    assert not c.GetMenu()


def test_set_menu_replaces_default():
    c = CharacterClass_Create()
    custom = STTopLevelMenu("Custom")
    c.SetMenu(custom)
    assert c.GetMenu() is custom


def test_menu_get_submenu_w_is_strict():
    """GetSubmenuW returns the existing submenu or None (real Appc semantics);
    explicitly-added submenus are found, absent ones are not."""
    menu = STTopLevelMenu("Top")
    assert menu.GetSubmenuW("Helm") is None
    helm = STMenu("Helm")
    menu.AddChild(helm)
    assert menu.GetSubmenuW("Helm") is helm


def test_menu_button_round_trip():
    menu = STMenu("Helm")
    btn = STButton_CreateW("Set Course", None, 0)
    menu.AddChild(btn)
    # After explicit AddChild, the same button comes back.
    assert menu.GetButtonW("Set Course") is btn
    # Strict lookup also finds it (no auto-vivification needed).
    assert menu.GetButtonWStrict("Set Course") is btn


def test_menu_kill_children_clears_everything():
    menu = STMenu("Top")
    menu.AddChild(STButton_CreateW("A"))
    menu.AddChild(STMenu("Sub"))  # explicit AddChild so it's registered
    menu.KillChildren()
    # KillChildren wipes everything; nothing survives.
    assert menu.GetButtonWStrict("A") is None
    assert "Sub" not in menu._submenus


def test_menu_get_button_w_returns_none_when_absent():
    """GetButtonW is faithful to Appc: None for a missing button, the real
    button once present. SDK code depends on None-when-absent as an existence
    check (HelmMenuHandlers.CreateHailButton / AddHailButton dedupe, ExitedSet
    removal, MissionLib goal buttons); an earlier auto-vivifying version broke
    all of those AND injected event-less stub buttons into the Hail submenu."""
    menu = STMenu("Top")
    assert menu.GetButtonW("Dock") is None
    btn = STButton_CreateW("Dock")
    menu.AddChild(btn)
    assert menu.GetButtonW("Dock") is btn


def test_menu_get_button_w_strict_returns_none_when_missing():
    menu = STMenu("Top")
    assert menu.GetButtonWStrict("NotThere") is None


# ── STMenu / STTopLevelMenu casts ────────────────────────────────────────────

def test_st_menu_cast_passes_through_real_menu():
    menu = STMenu("X")
    assert STMenu_Cast(menu) is menu


def test_st_menu_cast_returns_none_for_none():
    assert STMenu_Cast(None) is None


def test_st_menu_cast_passes_through_duck_typed_stubs():
    """SDK pattern lets pButton flow through unchanged so its NamedStub
    __getattr__ absorbs the next .Close() call."""
    class DuckStub:
        def Close(self): pass
    stub = DuckStub()
    out = STMenu_Cast(stub)
    assert out is stub


def test_st_top_level_menu_cast_passes_through():
    top = STTopLevelMenu("Y")
    assert STTopLevelMenu_Cast(top) is top
    assert STTopLevelMenu_Cast(None) is None


def test_st_menu_openable_round_trip():
    # A fresh menu is openable by default (BC explicitly SetNotOpenable's the
    # two it wants closed). Guards against the truthy-_Stub regression where an
    # unimplemented IsOpenable() reported a not-openable menu as openable.
    menu = STMenu("X")
    assert menu.IsOpenable() == 1
    menu.SetNotOpenable()
    assert menu.IsOpenable() == 0
    menu.SetOpenable()
    assert menu.IsOpenable() == 1


def test_st_menu_set_activation_event_stores_event():
    # BC's E1M2 orbit/hail tutorial calls pSubmenu.SetActivationEvent(pEvent)
    # to arm a menu with the event it broadcasts when opened.
    from engine.appc.events import TGEvent
    evt = TGEvent()
    menu = STMenu("Orbit Planet")
    menu.SetActivationEvent(evt)
    assert menu._event is evt


def test_st_menu_send_activation_event_enqueues_stored_event():
    from engine.appc.events import TGEvent
    evt = TGEvent()
    menu = STMenu("Orbit Planet")
    menu.SetActivationEvent(evt)
    captured = []
    real = App.g_kEventManager.AddEvent
    App.g_kEventManager.AddEvent = lambda e: captured.append(e)
    try:
        menu.SendActivationEvent()
    finally:
        App.g_kEventManager.AddEvent = real
    assert captured == [evt]


def test_st_menu_send_activation_event_is_noop_without_event():
    # A menu with no armed event (the common case) broadcasts nothing on open.
    menu = STMenu("Helm")
    captured = []
    real = App.g_kEventManager.AddEvent
    App.g_kEventManager.AddEvent = lambda e: captured.append(e)
    try:
        menu.SendActivationEvent()
    finally:
        App.g_kEventManager.AddEvent = real
    assert captured == []


_menu_open_events = []


def _record_menu_open(dest, event):
    _menu_open_events.append((dest, event.GetEventType()))


def test_st_menu_activation_event_routes_to_parent_destination_handler():
    # Mirrors E1M2's contract: the activation event's destination is the PARENT
    # Helm menu, which holds the AddPythonFuncHandlerForInstance handler. Firing
    # the submenu's activation event must reach that parent-registered handler.
    _menu_open_events.clear()
    parent = STMenu("Helm")
    parent.AddPythonFuncHandlerForInstance(
        App.ET_ALL_STOP, __name__ + "._record_menu_open")

    submenu = STMenu("Orbit Planet")
    evt = App.TGIntEvent_Create()
    evt.SetEventType(App.ET_ALL_STOP)
    evt.SetDestination(parent)
    submenu.SetActivationEvent(evt)

    submenu.SendActivationEvent()
    assert _menu_open_events == [(parent, App.ET_ALL_STOP)]


# ── STButton ─────────────────────────────────────────────────────────────────

def test_st_button_enabled_round_trip():
    btn = STButton_CreateW("X")
    assert btn.IsEnabled() == 1
    btn.SetDisabled()
    assert btn.IsEnabled() == 0
    btn.SetEnabled()
    assert btn.IsEnabled() == 1


def test_st_button_send_activation_event_enqueues_event():
    from engine.appc.events import TGEvent
    evt = TGEvent()
    btn = STButton_CreateW("X", evt, 0)
    captured = []
    real = App.g_kEventManager.AddEvent
    App.g_kEventManager.AddEvent = lambda e: captured.append(e)
    try:
        btn.SendActivationEvent()
    finally:
        App.g_kEventManager.AddEvent = real
    assert captured == [evt]


def test_st_button_set_label_updates_get_label():
    """Tactical-menu weapon commands (weapon_tactical_commands) rebuild their
    labels each tick to reflect current state (e.g. Engage <-> Disengage Cloak)."""
    btn = STButton_CreateW("Engage Cloak", None)
    assert btn.GetLabel() == "Engage Cloak"
    btn.SetLabel("Disengage Cloak")
    assert btn.GetLabel() == "Disengage Cloak"


def test_st_button_create_returns_same_type_as_create_w():
    """QuickBattle.CreateRegionMenuButton calls App.STButton_Create(sName, pEvent);
    it must yield the same STButton type the W (widestring) factory produces."""
    narrow = STButton_Create("Region", None)
    wide = STButton_CreateW("Region", None)
    assert type(narrow) is type(wide)
    assert isinstance(narrow, STButton)


def test_st_button_create_round_trips_label_and_event():
    from engine.appc.events import TGEvent
    evt = TGEvent()
    btn = STButton_Create("Klingon Empire", evt)
    assert btn.GetLabel() == "Klingon Empire"
    captured = []
    real = App.g_kEventManager.AddEvent
    App.g_kEventManager.AddEvent = lambda e: captured.append(e)
    try:
        btn.SendActivationEvent()
    finally:
        App.g_kEventManager.AddEvent = real
    assert captured == [evt]


def test_app_exposes_st_button_create():
    assert App.STButton_Create is STButton_Create


# ── CharacterClass_GetObject + SetClass integration ──────────────────────────

def test_get_object_finds_character_in_set():
    """SDK pattern: pCharacter = App.CharacterClass_GetObject(pBridge, "Tactical")."""
    pSet = SetClass()
    pSet.SetName("bridge")
    tactical = CharacterClass_Create()
    pSet.AddObjectToSet(tactical, "Tactical")
    assert CharacterClass_GetObject(pSet, "Tactical") is tactical


def test_get_object_returns_none_when_missing_in_real_set():
    """BC-faithful: a real set with no character under the name returns None,
    exactly like Appc's CharacterClass_GetObject. This is what makes the
    ubiquitous SDK get-or-create idiom work (see the test below). It must NOT
    vivify a hollow placeholder into the set."""
    pSet = SetClass()
    pSet.SetName("bridge")
    assert CharacterClass_GetObject(pSet, "Tactical") is None
    # Nothing was registered as a side-effect of the failed lookup.
    assert pSet.GetObject("Tactical") is None


def test_get_object_supports_get_or_create_idiom():
    """The SDK's near-universal pattern (e.g. E1M2.CreatePicard):

        pChar = App.CharacterClass_GetObject(pSet, name)
        if not pChar:
            pChar = <Module>.CreateCharacter(pSet)
            pChar.SetLocation(...)

    A truthy vivified placeholder used to defeat the `if not pChar` guard, so
    the real create + SetLocation never ran (Picard rendered hollow/unplaced)."""
    pSet = SetClass()
    pSet.SetName("bridge")
    pChar = CharacterClass_GetObject(pSet, "Picard")
    assert not pChar  # guard must fire -> caller creates the real character
    if not pChar:
        pChar = CharacterClass_Create()
        pSet.AddObjectToSet(pChar, "Picard")
    # Now the real character is found on subsequent lookups.
    assert CharacterClass_GetObject(pSet, "Picard") is pChar


def test_get_object_does_not_overwrite_non_character_in_set():
    """If something non-Character squats the name in the set, don't
    overwrite it — return a free-floating character instead."""
    pSet = SetClass()
    other = ObjectClass()
    pSet.AddObjectToSet(other, "JustAnObject")
    char = CharacterClass_GetObject(pSet, "JustAnObject")
    assert isinstance(char, CharacterClass)
    # The set still holds the original object — the character is free-floating.
    assert pSet.GetObject("JustAnObject") is other


def test_get_object_strict_returns_none_when_missing():
    from engine.appc.characters import CharacterClass_GetObjectStrict
    pSet = SetClass()
    assert CharacterClass_GetObjectStrict(pSet, "NotThere") is None


def test_get_object_with_none_set_returns_free_floating_character():
    """When pSet is None (BridgeSet_Cast on a missing bridge), we still hand
    back a real character — mission scripts assert it's non-None."""
    from engine.appc.characters import _free_characters
    _free_characters.clear()
    char = CharacterClass_GetObject(None, "TacticalNew")
    assert isinstance(char, CharacterClass)
    # Cached so repeat lookups return the same instance.
    assert CharacterClass_GetObject(None, "TacticalNew") is char


def test_set_status_accepts_string_label():
    """Bridge handlers call SetStatus(db.GetString("Waiting")) — a display string."""
    c = CharacterClass_Create()
    c.SetStatus("Waiting")
    assert c.GetStatus() == "Waiting"
    c.ClearStatus(0)
    assert c.GetStatus() == 0


def test_status_string_does_not_touch_flags():
    c = CharacterClass_Create()
    c.SetFlags(CharacterClass.CS_STANDING)
    c.SetStatus("Waiting")
    assert c.IsStateSet(CharacterClass.CS_STANDING) == 1
    assert c.GetStatus() == "Waiting"


def test_character_class_cast():
    plain = ObjectClass()
    char = CharacterClass_Create()
    assert CharacterClass_Cast(plain) is None
    assert CharacterClass_Cast(char) is char


# ── Module-level volume mixer ────────────────────────────────────────────────

def test_set_volume_for_line_type_round_trip():
    CharacterClass_SetVolumeForLineType(5, 0.75)
    assert CharacterClass_GetVolumeForLineType(5) == 0.75


def test_volume_default_is_one():
    assert CharacterClass_GetVolumeForLineType(99999) == 1.0


# ── Data-bag fallback ────────────────────────────────────────────────────────

def test_unknown_setter_round_trips_via_data_bag():
    c = CharacterClass_Create()
    c.SetGender(CharacterClass.MALE)
    c.SetSize(CharacterClass.MEDIUM)
    c.SetBlinkChance(0.05)
    assert c.GetGender() == CharacterClass.MALE
    assert c.GetSize() == CharacterClass.MEDIUM
    assert c.GetBlinkChance() == 0.05


def test_unknown_method_no_op():
    """Methods like ToolTip, MorphBody just absorb without raising."""
    c = CharacterClass_Create()
    c.ToolTip("hello")
    c.MorphBody(0.5)


# ── App namespace ────────────────────────────────────────────────────────────

def test_app_exposes_character_factories():
    assert App.CharacterClass_Create is CharacterClass_Create
    assert App.CharacterClass_GetObject is CharacterClass_GetObject
    assert App.CharacterClass_Cast is CharacterClass_Cast


def test_app_exposes_character_constants():
    assert App.CharacterClass.MALE == 0
    assert App.CharacterClass.FEMALE == 1
    assert App.CharacterClass.CS_HIDDEN == 0x10
    assert App.CharacterClass.CAT_BREATHE == 0


def test_app_exposes_menu_classes():
    assert App.STMenu is STMenu
    assert App.STTopLevelMenu is STTopLevelMenu
    assert App.STButton_CreateW is STButton_CreateW


def test_speakline_routes_text_and_speaker_to_subtitle():
    import App
    from engine.appc import top_window, crew_speech
    from engine.appc.characters import CharacterClass
    from engine.appc.localization import TGLocalizationDatabase
    from engine.appc.ai import CSP_NORMAL

    top_window.reset_for_tests()
    crew_speech.bus().reset()

    char = CharacterClass()
    char.SetCharacterName("Tactical")
    db = TGLocalizationDatabase("x.tgl", strings={"L1": "Shields holding"})

    char.SpeakLine(db, "L1", CSP_NORMAL)

    sub = App.TopWindow_GetTopWindow().FindMainWindow(App.MWT_SUBTITLE)
    snap = sub._snapshot(now=0.0)
    assert snap["speaker"] == "Tactical"
    assert snap["speech"] == "Shields holding"


def test_speakline_without_string_shows_no_subtitle():
    import App
    from engine.appc import top_window, crew_speech
    from engine.appc.characters import CharacterClass
    from engine.appc.localization import TGLocalizationDatabase

    top_window.reset_for_tests()
    crew_speech.bus().reset()

    char = CharacterClass()
    char.SetCharacterName("Eng")
    db = TGLocalizationDatabase("x.tgl")  # no strings -> HasString False

    char.SpeakLine(db, "ge119")  # 2-arg form, default priority

    sub = App.TopWindow_GetTopWindow().FindMainWindow(App.MWT_SUBTITLE)
    assert sub._snapshot(now=0.0) is None  # nothing displayed


def test_sayline_4arg_sdk_form_routes_subtitle_and_does_not_raise():
    # Real SDK call shape: SayLine(db, lineID, addressee, priority) — e.g.
    # g_pMiguel.SayLine(pMissionDatabase, "E7M1EnterpriseDestroyed", "Captain", 1).
    # The "Captain" addressee must NOT be coerced into the priority slot
    # (int("Captain") would raise). SayLine routes a subtitle like SpeakLine.
    import App
    from engine.appc import top_window, crew_speech
    from engine.appc.characters import CharacterClass
    from engine.appc.localization import TGLocalizationDatabase

    top_window.reset_for_tests()
    crew_speech.bus().reset()

    char = CharacterClass()
    char.SetCharacterName("Miguel")
    db = TGLocalizationDatabase("x.tgl", strings={"ack": "Aye sir"})

    char.SayLine(db, "ack", "Captain", 1)  # must not raise

    sub = App.TopWindow_GetTopWindow().FindMainWindow(App.MWT_SUBTITLE)
    snap = sub._snapshot(now=0.0)
    assert snap is not None
    assert snap["speech"] == "Aye sir"


def test_sayline_2arg_form_routes_subtitle():
    import App
    from engine.appc import top_window, crew_speech
    from engine.appc.characters import CharacterClass
    from engine.appc.localization import TGLocalizationDatabase

    top_window.reset_for_tests()
    crew_speech.bus().reset()

    char = CharacterClass()
    char.SetCharacterName("XO")
    db = TGLocalizationDatabase("x.tgl", strings={"ack": "Aye sir"})

    char.SayLine(db, "ack")  # SayLine now routes a subtitle like SpeakLine

    sub = App.TopWindow_GetTopWindow().FindMainWindow(App.MWT_SUBTITLE)
    snap = sub._snapshot(now=0.0)
    assert snap is not None
    assert snap["speech"] == "Aye sir"


def test_sayline_5arg_form_extracts_explicit_priority():
    # Dominant SDK form (59 call sites): the real priority is the OPTIONAL 5th
    # arg, e.g. SayLine(pDatabase, "Shields05", "Captain", 1, App.CSP_SPONTANEOUS).
    # arg4 (1) is a flag and must NOT be read as the priority.
    from engine.appc import top_window, crew_speech
    from engine.appc.characters import CharacterClass
    from engine.appc.localization import TGLocalizationDatabase
    from engine.appc.ai import CSP_SPONTANEOUS

    top_window.reset_for_tests()
    crew_speech.bus().reset()

    char = CharacterClass()
    char.SetCharacterName("Engineering")
    # SayLine is voice-only, so the line needs a registered wav or the bus
    # drops it as "nothing to say" before recording a priority.
    db = TGLocalizationDatabase(
        "x.tgl", strings={"Shields05": "Shields at 5%"},
        sounds={"Shields05": "shields05.wav"})

    char.SayLine(db, "Shields05", "Captain", 1, CSP_SPONTANEOUS)  # must not raise

    # The explicit arg5 priority reached the bus (not the arg4 flag value 1).
    assert crew_speech.bus()._active_priority == CSP_SPONTANEOUS


def test_speakline_with_stub_database_shows_no_subtitle():
    # GetEpisode().GetDatabase() resolves to a _NamedStub when no episode is
    # live; its HasString/GetString/GetFilename return truthy stubs that must
    # never be rendered as subtitle text.
    import App
    from engine.appc import top_window, crew_speech
    from engine.appc.characters import CharacterClass
    from engine.appc.ai import CSP_NORMAL

    top_window.reset_for_tests()
    crew_speech.bus().reset()

    char = CharacterClass()
    char.SetCharacterName("Felix")
    stub_db = App.NoSuchManager.GetDatabase()  # a _NamedStub chain

    char.SpeakLine(stub_db, "E6M1Line", CSP_NORMAL)

    sub = App.TopWindow_GetTopWindow().FindMainWindow(App.MWT_SUBTITLE)
    assert sub._snapshot(now=0.0) is None


def test_setdatabase_loads_path_string_into_db_object():
    from engine.appc.characters import CharacterClass
    from engine.appc.localization import TGLocalizationDatabase
    c = CharacterClass()
    c.SetDatabase("data/TGL/Bridge Menus.tgl")   # path string -> loaded DB
    db = c.GetDatabase()
    assert isinstance(db, TGLocalizationDatabase)
    # HasString is callable on the resolved DB (real method, not a stub).
    assert db.HasString("definitely-not-a-key") in (True, False)


def test_setdatabase_passes_through_db_object():
    from engine.appc.characters import CharacterClass
    from engine.appc.localization import TGLocalizationDatabase
    c = CharacterClass()
    real = TGLocalizationDatabase("x.tgl", strings={"k": "v"})
    c.SetDatabase(real)                            # object -> stored as-is
    assert c.GetDatabase() is real


def test_setdatabase_none_stays_none():
    from engine.appc.characters import CharacterClass
    c = CharacterClass()
    c.SetDatabase(None)
    assert c.GetDatabase() is None


def test_setdatabase_returns_loaded_db():
    # SWIG CharacterClass_SetDatabase returns the loaded database; mirror that.
    from engine.appc.characters import CharacterClass
    from engine.appc.localization import TGLocalizationDatabase
    c = CharacterClass()
    result = c.SetDatabase("data/TGL/Bridge Menus.tgl")
    assert isinstance(result, TGLocalizationDatabase)
    assert result is c.GetDatabase()


# ── STMenu.RemoveItem / RemoveItemW ──────────────────────────────────────────
# Real engine surface: q13b_method_surface.txt (the live BC method dump) lists
# RemoveItem + RemoveItemW on STMenu, STCharacterMenu, STTopLevelMenu,
# STSubPane, STTargetMenu and more; SWIG binds them at
# sdk/Build/scripts/App.py:7728-7729. Neither existed here, so both fell
# through TGObject.__getattr__ to a truthy _Stub.
#
# Bridge/ScienceMenuHandlers.ExitedSet:227 calls
# pScanMenu.RemoveItemW(pObject.GetDisplayName()) to drop a departed object's
# row from Science -> "Scan Object", and PropertyChange:277 calls ExitedSet
# directly as the remove half of a remove-then-re-add refresh. With the remove
# a no-op the row never leaves, and the refresh appends a DUPLICATE: STMenu.
# AddChild dedupes _buttons (a dict) but appends to _children (a list), and
# engine/ui/crew_menu_panel.py:150 renders _children.

def test_remove_item_w_drops_the_button_from_children():
    menu = STMenu("Scan Object")
    keep, drop = STButton_CreateW("Kessok Cruiser"), STButton_CreateW("Vagabond")
    menu.AddChild(keep)
    menu.AddChild(drop)
    menu.RemoveItemW("Vagabond")
    assert _sm.get(menu, '_children') == [keep]


def test_remove_item_w_drops_the_button_from_lookup():
    # GetButtonW is the SDK's existence check; a removed row must read as absent.
    menu = STMenu("Scan Object")
    menu.AddChild(STButton_CreateW("Vagabond"))
    menu.RemoveItemW("Vagabond")
    assert menu.GetButtonW("Vagabond") is None


def test_remove_item_w_on_a_missing_label_is_a_no_op():
    # ExitedSet fires for every object leaving the set, most of which never had
    # a scan row (unscannable, unnamed, cloaked -- CreateScanButton returns
    # None for all three), so a miss must be silent rather than raise.
    menu = STMenu("Scan Object")
    keep = STButton_CreateW("Kessok Cruiser")
    menu.AddChild(keep)
    menu.RemoveItemW("Never Added")
    assert _sm.get(menu, '_children') == [keep]


def test_remove_item_is_the_narrow_string_twin():
    # The engine dump carries both spellings on every ST menu class; they are
    # the same operation over a narrow vs wide string.
    menu = STMenu("Scan Object")
    menu.AddChild(STButton_CreateW("Vagabond"))
    menu.RemoveItem("Vagabond")
    assert _sm.get(menu, '_children') == []


def test_remove_then_re_add_does_not_duplicate_the_row():
    # PropertyChange's refresh shape (ExitedSet -> re-add). This is the one the
    # player sees: without a working remove the menu grows a second identical
    # row every time a scannable object's name or scannability changes.
    menu = STMenu("Scan Object")
    menu.AddChild(STButton_CreateW("Vagabond"))
    menu.RemoveItemW("Vagabond")
    menu.AddChild(STButton_CreateW("Vagabond"))
    assert [b.GetLabel() for b in _sm.get(menu, '_children')] == ["Vagabond"]
