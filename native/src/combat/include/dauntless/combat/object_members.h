// dauntless/combat/object_members.h -- an ObjectClass's typed members that
// no kernel reads (C runtime phase 2 Task 8; spec docs/superpowers/specs/
// 2026-11-21-c-runtime-phase2-native-objects-design.md §5.1).
//
// An ObjectClass (engine/appc/objects.py: ObjectClass, PhysicsObjectClass,
// DamageableObject and every Python subclass) is a native object: its
// record is its combat mirror Object row (mirror.h ObjectRow, THE NATIVE
// OBJECT RECORD), or, while it has none, the same struct parked on its
// native base (native/src/host/objects_native.h THE PARKED RECORD). The
// family members a kernel reads (_radius, _scale, _hidden, _containing_set,
// _velocity, _mass, _angular_velocity, _angular_space, _static, _dead,
// _dying, _life_time, the splash, obj_deleted) are the row's own fields;
// these are the rest. The family's C methods (objects_native.cc, the
// method table's object family) are their only readers and writers.
//
// Python-free (the combat library never includes Python): the values a
// Python object is held for (the name, the display name, the script, the
// containing set's referent, the property set) live in the object's
// instance dict, never here.
#pragma once

#include <string>
#include <cstdint>

namespace dauntless::combat {

struct ObjectMembers {
    // ── ObjectClass ──────────────────────────────────────────────────────
    bool delete_me = false;   // SetDeleteMe
    bool hailable = false;    // SetHailable (ShipClass's default is true)
    bool scannable = true;    // SetScannable
    bool targetable = true;   // SetTargetable (a placement's default is false)

    // ── PhysicsObjectClass ───────────────────────────────────────────────
    double rotational_inertia = 0.0;
    bool use_physics = false;

    // ── DamageableObject ─────────────────────────────────────────────────
    double vis_dmg_radius_mod = 1.0;
    double vis_dmg_strength_mod = 1.0;

    // ── ShipClass: the hardpoint leaf (C runtime phase 2 Task 16;
    // native/src/host/articulation_native.h) ─────────────────────────────
    // Unset: not resolved (the deleted `_articulation_leaf` None); "" a
    // resolved leaf with no rig. As written, and lowercased (Python's
    // str.lower(), what the rig store is keyed by); the row's art_leaf is
    // the lowercased one's interned id.
    bool art_leaf_set = false;
    std::string art_leaf, art_leaf_lower;

    // ── ShipClass: InSystemWarp's latch (C runtime phase 2 Task 15;
    // native/src/host/travel_native.h): one AI warp per StopInSystemWarp
    // cycle (the deleted `__dict__["_warp_consumed"]`).
    bool warp_consumed = false;
    // ── ShipClass (C runtime phase 2 Task 13; native/src/host/
    // ships_native.h): the identity a hardpoint's ShipProperty copies in
    // (SetupProperties) and the plain flags. The strings (ship name, AI
    // string, model file, death explosion sound, death script) and the raw
    // net type are Python objects, held in the instance dict.
    std::int64_t genus = 0, species = 0, affiliation = 0;
    double damage_resolution = 0.0;
    double specular_ks = 0.0;
    bool specular_ks_set = false;  // None until SetSpecularKs
    std::int64_t net_player_id = -1;
    bool docked = false;
    bool destroy_broken_systems = true;

    // ── ShipClass: a rock's catalogue family and break-up generation (T20
    // slice 20-R3b; native/src/host/rocks_native.h THE ROCK MEMBERS): the
    // deleted `_rock_family` / `_rock_generation` instance-dict state,
    // their defaults the deleted readers' ("silicate", 0).
    std::string rock_family = "silicate";
    std::int64_t rock_generation = 0;
};

}  // namespace dauntless::combat
