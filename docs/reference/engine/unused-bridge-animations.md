# Unused bridge animations

BC ships 549 animation clips in `data/animations`. **149 of them are never
named by any SDK script.** They are fully authored clips that the original game
loads but never plays: crew-to-crew talking, walks to secondary posts, falls
and medics, captain greetings, personal fidgets, Picard's hit set and more.

This is a reference for deciding which of them to bring back. Playing any of
them is **our design, not BC behaviour**: BC itself never shows them. Nothing
here has been checked in game unless it says so.

Measured 2026-12-12 against the retail install with the method at the end of
this doc.

## How to read the tables

- **Body.** Clips are authored for one body, and a clip only fits officers on
  that body (taken from the name's `_S`/`_M`/`_L` suffix). "any" means the name
  carries no size.

  | Body | Officers |
  |---|---|
  | S (`BodyMaleS`) | Brex (engineering), Miguel (science) |
  | M (`BodyMaleM`, `BodyFemM`) | Kiska (helm), Saffi (XO), Picard, Data, all six bridge extras |
  | L (`BodyMaleL`) | Felix (tactical) |

- **Posts.** In clip names, `DB` = Galaxy bridge, `EB` = Sovereign bridge.
  `H` helm, `T` tactical, `C` commander (XO), `S` science, `E` engineering,
  `X` guest, `G` extras, `L` turbolift. A digit is a secondary spot, for
  example `E1` (a second engineering post), and `_P` marks Picard's clips.
  `A to B` walks are named `<from>to<to>` (`DB_G1toL1_M`); talk clips
  `<speaker>_Talk_<listener>`.
- **Keys** says which parts the clip moves. "root" means the whole officer
  moves or turns, not just limbs.
- **Ends** says where the officer is when the clip ends, relative to where it
  started. Distances are in bridge model units; a standing officer's hips sit
  about 57-65 units up, so 100 units is roughly one stride and a half of floor.
  "pose differs N°" means the limbs end N° away from where they began (the worst
  of spine, neck, head, upper arms and legs), so the clip relies on the blend
  back to the idle. Clips that keep the bridge position baked in (most `DB_`/`EB_`
  clips) only line up at that post.

## What stands out

1. **Picard's hit set** (`DB_Hit_*_P*`, 5 clips, M body) is **not** reusable
   on other officers. Each ends back at its start (1.3-1.7 s, one 7.3 s), but
   the root is baked at one spot, (50.5, 73.2, 21.4): seated (hips 21 units up)
   in a Galaxy bridge chair. Anyone else who played them would jump there. They
   fit only Picard himself, seated at that spot.
2. **Falls and medics** (Galaxy and Sovereign `G2`/`G3` extras, M body). The
   `Hit_Hard_Flat`/`_Roll` clips throw an extra to the floor (36-48 units down,
   84-164 away) with no get-up clip. Each fall has a matching `Hit_Medic` clip
   (10.7-13.2 s) in which another officer walks over to the fallen one. Usable
   as a casualty or death moment for extras only; main officers have no fall
   clip. The Sovereign's `EB_E/S_Hit_Hard_S` throw Brex and Miguel out of their
   chairs (32 away, 12 down) with no way back, and `EB_E/S_Hit_Medic_M` walk to
   where they land.
3. **Idle fidgets that return to their start**: `Head_Scratch_Felix_L`,
   `Stretch_S` (Brex/Miguel), `shrug_left`, `shake_head`, `Rest_Start`,
   `_lean_left/right`, `Turbo_Lift_Arms_Folded_M` / `_At_Ease_M`. The first
   four key only the head, arms and spine, with no root, so they play seated or
   standing, and all their bones exist on the bodies that play them. **They are
   now in the idle rotation** (`engine/bridge_extra_gestures.py`). The rest key
   the legs, so they fit standing officers only.
   `Rest_Saffi_Start_M` / `_End_M` is a pair: settle into a rest pose, then out
   of it. **`Neck_Rub_Miguel_S` cannot play on any body as it stands**: its
   bones are named `Miguel …`, not `Bip01 …`, and the channel binder matches
   bone names exactly (`native/src/renderer/channel_binder.cc`).
4. **Crew-to-crew talk** (16): short turns (0.33-0.67 s, one 3.1 s) of one post
   toward another, such as helm turning to tactical (`DB_H_Talk_T_M`). They
   would suit an officer addressing a colleague rather than the captain. Four
   load no keyframes we read (see below).
5. **Captain greetings and attention.** `DB/EB_Greeting_Start/End_C*_M` is a
   start/end pair for the XO greeting the captain. The `H`/`T` `Attention`
   clips end lower and turned about 180°, which looks like "turn back and sit
   down", but there is no matching opening half in the unused set (unverified).
6. **Walks to secondary posts** (45). Most connect Galaxy spots the SDK never
   sets up. On the Galaxy bridge the SDK's only secondary locations are
   `DBCommander1/2` and `DBGuest1`. There is no `DBEngineer1`, `DBScience1` or
   extras (`G`) location, although the Sovereign has `EBEngineer1/2` and
   `EBScience1/2`. So `DB_E1toG1_S` and its kin lead to spots no officer is ever
   placed at, and using them needs new locations.
7. **Console variety the SDK left out**: `DB_H_pushing_buttons_G` and
   `DB_T_pushing_buttons_G`. The SDK builds `<post>_pushing_buttons_<letter>` at
   runtime but only ever asks for A-F. `DB_C_pushgingbuttons_A` (misspelled) is
   **not** a byte copy of `DB_C_pushingbuttons_A`.
8. **Props.** `DB/EB_doors_open_close` and the Galaxy `DB_chair_turn_H/T`
   (30° swivel, with `_reverse`) animate the set, not a character.
9. **Not keyframes we can read**: `DB_C_Talk_H_M`, `DB_C_Talk_T_M`,
   `EB_H_Talk_T_M`, `EB_T_Talk_H_L`, `MouthClosed` hold node blocks but no
   keyframe data our loader parses. They may be static poses; not checked
   further.

## The clips

### Walks between posts (45)

| Clip | Length | Body | Keys | Ends |
|---|---|---|---|---|
| `DB_E1toE_S` | 3.67 s | S | arms, legs, root | 78 away, turned 171° |
| `DB_E1toG1_S` | 3.67 s | S | arms, legs, root | 93 away |
| `DB_E1toL1_L` | 3.67 s | L | arms, legs, root | 133 away, turned 48° |
| `DB_E1toL1_M` | 3.67 s | M | arms, legs, root | 125 away, turned 41° |
| `DB_E1toL1_S` | 4.13 s | S | arms, legs, root | 132 away, turned 37° |
| `DB_EtoE1_S` | 3.67 s | S | arms, legs, root | 78 away, turned 171° |
| `DB_EtoG1_S` | 4.13 s | S | arms, legs, root | 107 away, turned 161° |
| `DB_G1toE1_S` | 3.67 s | S | arms, legs, root | 94 away |
| `DB_G1toE_S` | 4.13 s | S | arms, legs, root | 105 away, turned 167° |
| `DB_G1toL1_L` | 5.13 s | L | arms, legs, root | 211 away, turned 68° |
| `DB_G1toL1_M` | 5.67 s | M | arms, legs, root | 230 away, turned 75° |
| `DB_G1toS1_S` | 3.67 s | S | arms, legs, root | 94 away |
| `DB_G1toS_S` | 4.13 s | S | arms, legs, root | 105 away, turned 167° |
| `DB_G2toL2_M` | 5.67 s | M | arms, legs, root | 201 away, 14 lower |
| `DB_G3toL3_M` | 5.67 s | M | arms, legs, root | 123 away, 13 lower, turned 46° |
| `DB_L1toE1_L` | 3.67 s | L | arms, legs, root | 104 away, turned 140° |
| `DB_L1toE1_M` | 3.67 s | M | arms, legs, root | 102 away, turned 120° |
| `DB_L1toE1_S` | 4.13 s | S | arms, legs, root | 104 away, turned 136° |
| `DB_L1toG1_L` | 5.13 s | L | arms, legs, root | 194 away, turned 108° |
| `DB_L1toS1_L` | 6.67 s | L | arms, legs, root | 279 away, turned 84° |
| `DB_L1toS1_M` | 7.13 s | M | arms, legs, root | 280 away, turned 77° |
| `DB_L1toS1_S` | 8.13 s | S | arms, legs, root | 280 away, turned 70° |
| `DB_L2toG2_M` | 5.53 s | M | arms, legs, root | 178 away, 12 higher, turned 124° |
| `DB_L3toG3_M` | 5.47 s | M | arms, legs, root | 128 away, 12 higher, turned 173° |
| `DB_S1toG1_S` | 3.67 s | S | arms, legs, root | 93 away |
| `DB_S1toL1_L` | 6.67 s | L | arms, legs, root | 309 away, turned 103° |
| `DB_S1toL1_M` | 7.13 s | M | arms, legs, root | 310 away, turned 94° |
| `DB_S1toL1_S` | 7.67 s | S | arms, legs, root | 298 away, turned 109° |
| `DB_S1toS_S` | 3.67 s | S | arms, legs, root | 78 away, turned 171° |
| `DB_StoG1_S` | 4.13 s | S | arms, legs, root | 107 away, turned 161° |
| `DB_StoS1_S` | 3.67 s | S | arms, legs, root | 78 away, turned 171° |
| `EB_C1toC2_M` | 4.33 s | M | arms, legs, root | 121 away, 10 higher, turned 113° |
| `EB_C2toC1_M` | 3.60 s | M | arms, legs, root | 121 away, 10 lower, turned 113° |
| `EB_C2toC_M` | 2.60 s | M | arms, legs, root | 57 away, turned 97° |
| `EB_CtoC2_M` | 3.67 s | M | arms, legs, root | 53 away, turned 156° |
| `EB_L1toX_L` | 5.13 s | L | arms, legs, root | 193 away, 8 lower, turned 47° |
| `EB_L1toX_S` | 5.67 s | S | arms, legs, root | 194 away, 9 lower, turned 45° |
| `EB_X1toX_L` | 3.13 s | L | arms, legs, root | 105 away, 9 higher, turned 126° |
| `EB_X1toX_S` | 3.67 s | S | arms, legs, root | 108 away, 10 higher, turned 123° |
| `EB_X2toL1_M` | 6.40 s | M | arms, legs, root | 285 away, 8 higher, turned 109° |
| `EB_XtoL1_L` | 6.67 s | L | arms, legs, root | 239 away, 8 higher, turned 78° |
| `EB_XtoL1_S` | 7.13 s | S | arms, legs, root | 222 away, 8 higher, turned 67° |
| `EB_XtoX1_L` | 3.67 s | L | arms, legs, root | 110 away, 9 lower |
| `EB_XtoX1_S` | 4.13 s | S | arms, legs, root | 113 away, 10 lower |
| `EB_XtoX2_M` | 4.73 s | M | arms, legs, root | 73 away, turned 139° |

### Hits, falls and medics (22)

| Clip | Length | Body | Keys | Ends |
|---|---|---|---|---|
| `_hit_hard_right` | 1.60 s | any | arms, legs | back at start |
| `DB_G2_Hit_Hard_Flat_M` | 3.93 s | M | arms, legs, root | on the floor (122 away) |
| `DB_G2_Hit_Hard_Roll_M` | 3.93 s | M | arms, legs, root | on the floor (112 away) |
| `DB_G2_Hit_Medic_M` | 10.67 s | M | arms, legs, root | 168 away, 22 lower |
| `DB_G3_Hit_Hard_Flat_M` | 3.07 s | M | arms, legs, root | on the floor (84 away) |
| `DB_G3_Hit_Hard_Roll_M` | 4.27 s | M | arms, legs, root | on the floor (114 away) |
| `DB_G3_Hit_Medic_M` | 10.67 s | M | arms, legs, root | 132 away, 21 lower, turned 34° |
| `DB_Hit_Hard_P` | 7.33 s | Picard (M) | arms, legs | back at start |
| `DB_Hit_Hard_P_M` | 1.27 s | Picard (M) | arms, legs | back at start |
| `DB_Hit_Medium_P_M` | 1.47 s | Picard (M) | arms, legs | back at start |
| `DB_Hit_P_M` | 1.27 s | Picard (M) | arms, legs | back at start |
| `DB_Hit_Soft_P_M` | 1.67 s | Picard (M) | arms, legs | back at start |
| `EB_E_Hit_Hard_S` | 1.00 s | S | arms, legs, root | 32 away, 12 lower, turned 102° |
| `EB_E_Hit_Medic_M` | 11.73 s | M | arms, legs, root | 222 away, 21 lower, turned 50° |
| `EB_G2_Hit_Hard_Flat_M` | 3.13 s | M | arms, legs, root | on the floor (153 away) |
| `EB_G2_Hit_Hard_Roll_M` | 3.93 s | M | arms, legs, root | on the floor (148 away) |
| `EB_G2_Hit_Medic_M` | 13.20 s | M | arms, legs, root | 296 away, 29 lower |
| `EB_G3_Hit_Hard_Flat_M` | 2.87 s | M | arms, legs, root | on the floor (164 away) |
| `EB_G3_Hit_Hard_Roll_M` | 4.27 s | M | arms, legs, root | on the floor (160 away) |
| `EB_G3_Hit_Medic_M` | 12.13 s | M | arms, legs, root | 227 away, 30 lower, turned 61° |
| `EB_S_Hit_Hard_S` | 1.00 s | S | arms, legs, root | 32 away, 13 lower, turned 102° |
| `EB_S_Hit_Medic_M` | 19.20 s | M | arms, legs, root | 559 away, 20 lower, turned 40° |

### Seated jolts (4)

| Clip | Length | Body | Keys | Ends |
|---|---|---|---|---|
| `seated_console_explode_left` (used by Dauntless) | 1.20 s | any | arms, legs | turned 38° |
| `seated_console_explode_right` (used by Dauntless) | 1.20 s | any | arms, legs | turned 38° |
| `seated_react_console_left` (used by Dauntless) | 0.67 s | any | arms, legs | turned 37° |
| `seated_react_console_right` (used by Dauntless) | 0.67 s | any | arms, legs | turned 37° |

### Crew-to-crew talk (16)

| Clip | Length | Body | Keys | Ends |
|---|---|---|---|---|
| `DB_C_Talk_H_M` | - | M | - | no keyframes we read |
| `DB_C_Talk_T_M` | - | M | - | no keyframes we read |
| `DB_E_Talk_TH_S` | 0.53 s | S | arms, legs | back at start |
| `DB_H_Talk_T_M` | 0.53 s | M | arms | turned 84° |
| `DB_S_Talk_TH_S` | 0.53 s | S | arms, legs | back at start |
| `DB_T_Talk_H_L` | 0.67 s | L | arms | turned 78° |
| `DB_X_Talk_C_M` | 0.53 s | M | arms | turned 70° |
| `DB_X_Talk_X_S` | 0.33 s | S | arms, legs | turned 31° |
| `EB_E2_Talk_G2_S` | 0.53 s | S | legs | pose differs 20° |
| `EB_E2_Talk_TH_S` | 0.53 s | S | legs | pose differs 22° |
| `EB_H_Talk_G2_M` | 3.13 s | M | legs | turned 38° |
| `EB_H_Talk_T_M` | - | M | - | no keyframes we read |
| `EB_S2_Talk_C_S` | 0.53 s | S | legs | back at start |
| `EB_S2_Talk_G3_S` | 0.53 s | S | head/torso | back at start |
| `EB_S2_Talk_TH_S` | 0.53 s | S | head/torso | back at start |
| `EB_T_Talk_H_L` | - | L | - | no keyframes we read |

### Attention and greetings (13)

| Clip | Length | Body | Keys | Ends |
|---|---|---|---|---|
| `Attention_M` | 0.67 s | M | arms, legs | back at start |
| `DB_C1_Attention_M` | 3.00 s | M | arms, legs, root | turned 125° |
| `DB_Greeting_End_C_M` | 1.00 s | M | arms, legs | pose differs 87° |
| `DB_Greeting_Start_C_M` | 0.80 s | M | arms, legs | pose differs 87° |
| `DB_H_Attention_M` | 4.00 s | M | arms, legs, root | 49 away, 16 lower, turned 179° |
| `DB_T_Attention_L` | 4.13 s | L | arms, legs, root | 56 away, 17 lower, turned 175° |
| `EB_C1_Attention_M` | 3.00 s | M | arms, legs, root | turned 98° |
| `EB_face_capt_X1` | 1.13 s | any | arms, legs, root | turned 118° |
| `EB_face_capt_X1_reverse` | 1.13 s | any | arms, legs, root | turned 118° |
| `EB_Greeting_End_C1_M` | 1.13 s | M | arms, legs | pose differs 39° |
| `EB_Greeting_Start_C1_M` | 2.20 s | M | arms, legs, root | turned 99° |
| `EB_H_Attention_M` | 2.80 s | M | arms, legs, root | 27 away, 15 lower, turned 175° |
| `EB_T_Attention_L` | 2.60 s | L | arms, legs, root | 27 away, 18 lower, turned 178° |

### Console work (6)

| Clip | Length | Body | Keys | Ends |
|---|---|---|---|---|
| `DB_C_pushgingbuttons_A` | 2.47 s | any | arms, legs | back at start |
| `DB_Engage_P` | 1.53 s | Picard (M) | arms, legs | pose differs 25° |
| `DB_H_pushing_buttons_G` | 0.40 s | any | arms | back at start |
| `DB_pushing_buttons_C` | 1.33 s | any | arms, legs | back at start |
| `DB_T_pushing_buttons_G` | 0.40 s | any | arms | back at start |
| `seated_x` | 2.00 s | any | arms | back at start |

### Personal fidgets (14)

| Clip | Length | Body | Keys | Ends |
|---|---|---|---|---|
| `_dusting_uniform` | 1.20 s | any | arms, legs | pose differs 50° |
| `DB_clap_P` | 0.47 s | Picard (M) | arms, legs | pose differs 32° |
| `hands_to_side` | 0.40 s | any | arms | pose differs 83° |
| `Head_Scratch_Felix_L` | 1.67 s | L | arms | back at start |
| `Neck_Rub_Miguel_S` | 2.87 s | S | arms | pose differs 26° |
| `Rest_End` | 0.67 s | any | arms | pose differs 84° |
| `Rest_Saffi_End_M` | 0.67 s | M | arms | pose differs 62° |
| `Rest_Saffi_Start_M` | 1.33 s | M | arms, legs | pose differs 66° |
| `Rest_Start` | 1.53 s | any | arms | back at start |
| `shake_head` | 1.13 s | any | arms | back at start |
| `shrug_left` | 0.80 s | any | arms | back at start |
| `standing_to_hands_on_hips` | 0.40 s | any | arms | pose differs 83° |
| `Stretch_S` | 2.53 s | S | arms | back at start |
| `Tuck_P` | 1.20 s | Picard (M) | arms, legs | back at start |

### Turns, leans and posture (11)

| Clip | Length | Body | Keys | Ends |
|---|---|---|---|---|
| `_180_turn_left` | 1.87 s | any | arms, legs, root | 12 away, turned 180° |
| `_180_turn_right` | 1.87 s | any | arms, legs, root | 12 away, turned 180° |
| `_90_turn_left` | 1.60 s | any | arms, legs, root | turned 90° |
| `_90_turn_right` | 1.60 s | any | arms, legs, root | turned 90° |
| `_lean_left` | 0.80 s | any | arms, legs | back at start |
| `_lean_right` | 0.80 s | any | arms, legs | back at start |
| `DB_T_Turn_P` | 1.27 s | Picard (M) | arms, legs | turned 74° |
| `EB_stand_X_L` | 1.07 s | L | arms, legs, root | 17 away, 17 higher, turned 60° |
| `EB_stand_X_S` | 1.07 s | S | arms, legs, root | 15 away, 13 higher, turned 60° |
| `Turbo_Lift_Arms_Folded_M` | 2.00 s | M | arms, legs | back at start |
| `Turbo_Lift_At_Ease_M` | 2.00 s | M | arms, legs | back at start |

### Wall presses and slides (6)

| Clip | Length | Body | Keys | Ends |
|---|---|---|---|---|
| `Wall_Press_Far_Left` | 1.27 s | any | arms | back at start |
| `Wall_Press_Far_Right` | 1.27 s | any | arms | back at start |
| `Wall_Press_Left_Mid` | 1.27 s | any | arms | back at start |
| `Wall_Press_Right_Mid` | 1.27 s | any | arms | back at start |
| `Wall_Slide_Left_Horizontal` | 1.53 s | any | arms | back at start |
| `Wall_Slide_Right_Horizontal` | 1.53 s | any | arms | back at start |

### Props (doors, chairs) (6)

| Clip | Length | Body | Keys | Ends |
|---|---|---|---|---|
| `DB_chair_turn_H` | 0.60 s | any | head/torso | turned 30° |
| `DB_chair_turn_H_reverse` | 0.60 s | any | head/torso | turned 30° |
| `DB_chair_turn_T` | 0.60 s | any | head/torso | turned 30° |
| `DB_chair_turn_T_reverse` | 0.60 s | any | head/torso | turned 30° |
| `DB_doors_open_close` | 1.00 s | any | head/torso | back at start |
| `EB_doors_open_close` | 1.00 s | any | head/torso | back at start |

### Faces and mouths (6)

| Clip | Length | Body | Keys | Ends |
|---|---|---|---|---|
| `korbus_eyes_open_mouth_close` | 0.20 s | any | head/torso | turned 57° |
| `mouth_close` | 0.20 s | any | head/torso | back at start |
| `mouth_flapping` | 4.00 s | any | head/torso | back at start |
| `MouthClosed` | - | any | - | no keyframes we read |
| `MouthOpen` | 0.13 s | any | head/torso | back at start |
| `MouthOpenPartly` | 0.13 s | any | head/torso | back at start |

## Method

- **Unused.** A clip counts as used if its file stem appears as a whole word
  (case-insensitive) anywhere in the SDK's `Build/scripts`, or if it is one of
  the 68 names the SDK builds at runtime through
  `CommonAnimations.PushingButtons(pCharacter, "<post>", "<letter>")` and
  `ConsoleSlide(...)`. Those are the only `"data/animations/" + …` builders in
  the SDK. A name built some other way would be missed, so this is an upper
  bound. An earlier rough count said 155.
- **Measurements** come from `_dauntless_host.load_animation_clips`, the same
  parser the renderer uses:
  - length is the clip duration;
  - the root is the `Bip01` track, or the unspaced track with the most
    translation keys;
  - "away", "higher", "lower" and "turned" compare its first and last keys;
  - "pose differs" is the largest end-versus-start rotation among the spine,
    neck, head, upper arm, thigh, calf and pelvis bones.
- **Dauntless use.** We play eight of these clips:
  - the four seated jolts, through `engine/bridge_seated_reactions.py` (the
    bridge hit-reaction fallback);
  - `Head_Scratch_Felix_L`, `Stretch_S`, `shrug_left` and `shake_head` in the
    idle rotation, through `engine/bridge_extra_gestures.py`.
