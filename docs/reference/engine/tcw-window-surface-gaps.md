# Tactical control window and menu-window surface: known gaps (triaged 2026-12-03)

Found while making each officer's SDK layout code run (branch
`fix/getcharacterfrommenu-officers`: `App.CharacterClass_GetCharacterFromMenu`
exported, menus and panes know their window, the ship display's `Move` and
`SetNotMinimized`, the radar's `STStylizedWindow_Cast`, the tactical HUD
following the TacticalControlWindow). Each gap below was triaged by Mark on
2026-12-03. SDK citations are relative to the SDK scripts root.

| # | Gap | Player-visible? | Decision | Status |
|---|---|---|---|---|
| 1 | `STMenu.GetText` is a stub: Helm's fleet "Defend Target" never greys out when the target is the commanded ship | Yes: E7M3, E7M6, E8M1 | Fix later, on its own branch | Open |
| 2 | `STStylizedWindow_Create` (narrow form) is not exported: `MissionLib.ExitGame`'s Game Over window is never built | Likely: mission failure, campaign end | Own task; investigate first | Open |
| 3 | An `_STStylizedWindow`'s own `GetConceptualParent` returns itself, not its container | No: no caller | Not built (no caller) | Parked |
| 4 | BC's "skip parent" rule (`SetNoSkipParent`) is not modelled | No: no caller | Not built (no caller) | Parked |
| 5 | The officer layouts now really hide the Orders/Tactics/Maneuvers windows; only Felix's layout re-shows them | No: our orders panel ignores it | Record, ship as is | Latent |

## 1. `STMenu.GetText` stub: "Defend Target" stays enabled on the commanded ship

`Bridge/HelmMenuHandlers.FSTH_CheckDisabled` (:2108-2131) runs when the player's target changes. It reads the commanded ship's submenu as `STMenu_Cast(pButton.GetConceptualParent())` (real since this branch) and compares the menu's title, `pMenu.GetText()` filled into a `TGString`, with the target's display name. If they match (you are targeting the ship you would order to defend your target), the button is disabled.

`STMenu.GetText` is an explicit App stub, so the title reads as an empty string and never matches: the button is enabled whenever you have a target, which is what happened before this branch too. Missions: `MissionLib.AddCommandableShip` in E7M3 (USS Geronimo), E7M6 (USS Geronimo, HoH'egh, Chilvas), E8M1 (USS San Francisco).

The only other SDK reader of a menu's title is `TacticalControlWindow.GetTacticalControlWindowCharacterName`'s fallback (:1774-1806), reached only for a menu with no officer.

**To fix:** a real `STMenu.GetText` returning the label as a `TGString`-compatible object; check the button in one of the three missions.

## 2. `STStylizedWindow_Create` not exported: no Game Over window

`MissionLib.ExitGame` (:1971-2030) builds BC's Game Over screen: a stylized window with "Game Over", **Restart** (`ET_LOAD_GAME` -> `RestartGame`) and **Quit to Main Menu** (`ET_CANCEL` -> `ShutdownGame`), added to the cinematic window. It is queued by `MissionLib`'s game-over sequence (:1952), `Maelstrom/Maelstrom.py:192`, E8M2 (:6454) and the SDK tutorial. `App.STStylizedWindow_Create` (the narrow-string form of `STStylizedWindow_CreateW`) is a `_NamedStub`, so the window is a stub and nothing is drawn; our engine has no game-over interface of its own. `docs/stub_heatmap.md` has it at 2 hits in 2 recorded runs.

What the player sees after failing a mission today has not been checked. **To do first:** reproduce a mission failure, see what happens, then decide on a CEF Game Over screen driven by the SDK window.

## 3. A stylized window's own conceptual parent

`_STStylizedWindow.GetConceptualParent` returns the window itself (an older headless choice); BC returns its container. No SDK caller asks a stylized window for its conceptual parent (callers ask menus, panes and buttons, which are real now), so it is left as is.

## 4. "Skip parent"

`TacticalMenuHandlers.CreateTacticalMenu` (:350-352) calls `SetNoSkipParent` on the Tactical menu so that its items' conceptual parent is the menu, not the window; by default a top-level menu's items "skip" to the window. We always answer the direct container. No SDK caller asks a top-level menu item for its conceptual parent, so it is not modelled.

## 5. Orders windows hidden after an SDK Refresh (latent)

The SDK's `SetupTacticalNone` and the non-Tactical officer layouts call `g_p*StatusUIPane.GetConceptualParent().SetNotVisible(0)` (`TacticalControlWindow.py` :931, 1089, 1161, 1237, 1331, 1400); before this branch that hit a stub. Now it hides the Orders, Tactics and Maneuvers windows, and only `SetupBridgeTactical` / `SetupTacticalTactical` show them again. Our engine runs the SDK `Refresh` only from E1M2's Damage Display step, a tactical-view undock and focus changes, not on every menu open (`engine.appc.windows.refresh_visibility` applies only its visibility rule). So after one of those the windows can stay hidden, and order buttons answer `IsCompletelyVisible() == 0`.

Nothing a player sees: `engine/ui/tactical_orders_panel.py` has its own gate and does not read that visibility. The one thing affected is E1M2's Destroy tutorial-arrow highlight (`ui_attention`), which the orders panel does not draw. **Revisit** if the orders panel ever reads SDK visibility or attention, or if BC is shown to re-run `Refresh` whenever a menu opens.
