// dauntless/combat/property_members.h -- a property template's typed
// members (C runtime phase 2 Task 7; spec docs/superpowers/specs/2026-11-21-
// c-runtime-phase2-native-objects-design.md §5.1, §10 "Property catch-all").
//
// A property template (engine/appc/properties.py's 29 classes) is a native
// object: its record is the combat mirror's Property row (mirror.h
// PropertyRecord), made when the template is and freed with its shadow.
// The record holds the values a kernel reads (MaxCondition, the five power
// values, the two repair values, Groups, the firing chains, the slot-0
// launch; mirror.h) and, here, every OTHER typed member a class's setter
// converts on the way in (float(v), int(v), str(v), a TGPoint3 copy, a
// colour's four floats). No kernel reads these: the property's C methods
// (native/src/host/properties_native.cc, the method table's property
// family) are their only readers and writers.
//
// One struct for every class (our design): each member belongs to exactly
// one class of the hierarchy (two classes' members never share a field),
// so a member's default IS its class's constructor default, and a record
// default-built holds every class's defaults. A member a class does not
// have is never read: the C methods are installed on the classes that
// have them, and a C method descriptor checks its receiver's class.
//
// Python-free (the combat library never includes Python): strings are
// UTF-8, the exact Python value of a BC bag name (SetMaxCondition("bad")
// answers "bad") lives in the template's instance-dict mapping, never here.
//
// Integer members hold int64. A Python int that does not fit (SetGroups(
// 2**70), a mod's value) is held, exact, in the instance-dict mapping and
// its member's bit set in `wide` (properties_native.cc); the member then
// reads 0.
#pragma once

#include <cstdint>
#include <map>
#include <string>
#include <utility>
#include <vector>

namespace dauntless::combat {

// A point a setter may leave unset (None).
struct OptPoint {
    bool set = false;
    double x = 0.0, y = 0.0, z = 0.0;
};

struct Point3 {
    double x = 0.0, y = 0.0, z = 0.0;
};

// A BC bag name's value (SetMaxCondition(v), SetGenus(v), ...; C runtime
// phase 2 Task 9, ruling T7-3): the TYPED value the setter was given, with
// its Python type, so the read answers the same value of the same type. A
// value of any other type (a str or float subclass, an int past int64, an
// object) is held, exact, in the template's instance-dict mapping (`kept`),
// as every bag value was before.
struct NamedValue {
    enum Tag : uint8_t { kUnset = 0, kNone, kFloat, kInt, kBool, kStr, kKept };
    Tag tag = kUnset;  // kUnset reads None, as a never-set bag name
    double f = 0.0;
    int64_t i = 0;     // kInt's value, kBool's truth
    std::string s;     // kStr's UTF-8
};

// The 46 BC bag names, in properties_native_fns.h's Named order.
constexpr int kPropertyNamedCount = 46;

struct PropertyMembers {
    // ── TGModelProperty ──────────────────────────────────────────────────
    bool name_set = false;  // a subclass __init__ that never called ours
    std::string name;
    OptPoint position;      // SetPosition, both overloads (None until set)
    bool physical_parent_set = false;  // None = Auto
    std::string physical_parent;

    // ── PositionOrientationProperty ──────────────────────────────────────
    OptPoint po_forward, po_up, po_right;
    // ── ObjectEmitterProperty ────────────────────────────────────────────
    int64_t emitted_type = 0;  // OEP_UNKNOWN
    // ── BlinkingLightProperty (FUN_0067B590's defaults) ──────────────────
    double bl_color[4] = {1.0, 1.0, 1.0, 1.0};
    double bl_radius = 0.1, bl_period = 3.0, bl_duration = 1.0;
    bool bl_texture_set = false;
    std::string bl_texture;

    // ── SubsystemProperty ────────────────────────────────────────────────
    int64_t targetable = 1;
    double position_2d[2] = {0.0, 0.0};
    int64_t icon_num = 0;
    double icon_x = 0.0, icon_y = 0.0;
    int64_t icon_above_ship = 0;
    int64_t indicator_icon_num = 0;
    double indicator_icon_x = 0.0, indicator_icon_y = 0.0;

    // ── WeaponProperty (firing +Y, right +X, up +Z) ──────────────────────
    Point3 direction{0.0, 1.0, 0.0}, right{1.0, 0.0, 0.0}, up{0.0, 0.0, 1.0};
    double damage_radius_factor = 0.0;
    // Groups' value is the record's `_groups` (mirror.h); a wide one is
    // the mapping's (kWideGroups).

    // ── EnergyWeaponProperty ─────────────────────────────────────────────
    double max_charge = 0.0, min_firing_charge = 0.0,
           normal_discharge_rate = 0.0, recharge_rate = 0.0;
    std::string fire_sound;
    // (lo, hi) radians: full sphere until a hardpoint narrows them.
    double arc_width[2] = {-3.141592653589793, 3.141592653589793};
    double arc_height[2] = {-3.141592653589793 / 2, 3.141592653589793 / 2};
    double max_damage = 0.0, max_damage_distance = 0.0, length = 0.0, width = 0.0,
           length_texture_tile_per_unit = 0.0;

    // ── PhaserProperty ───────────────────────────────────────────────────
    double phaser_width = 0.30, main_radius = 0.15, core_scale = 0.50;
    int64_t num_sides = 6;
    double taper_radius = 0.01, taper_ratio = 0.25, taper_min_length = 5.0,
           taper_max_length = 30.0, perimeter_tile = 1.0, texture_speed = 0.0;
    double outer_shell_color[4] = {1.0, 1.0, 1.0, 1.0};
    double inner_shell_color[4] = {1.0, 1.0, 1.0, 1.0};
    double outer_core_color[4] = {1.0, 1.0, 1.0, 1.0};
    double inner_core_color[4] = {1.0, 1.0, 1.0, 1.0};
    std::string texture_name;

    // ── PulseWeaponProperty ──────────────────────────────────────────────
    double cooldown_time = 0.0;
    std::string module_name;

    // ── TorpedoTubeProperty ──────────────────────────────────────────────
    double immediate_delay = 0.0, reload_delay = 0.0;
    int64_t max_ready = 0;

    // ── ShieldProperty (faces FRONT..RIGHT) ──────────────────────────────
    double max_shields[6] = {0.0, 0.0, 0.0, 0.0, 0.0, 0.0};
    double charge_per_second[6] = {0.0, 0.0, 0.0, 0.0, 0.0, 0.0};
    int64_t skin_shielding = 0;
    double shield_glow_decay = 1.0;
    // The glow colour is any Python object (stored as given): the mapping's.

    // ── WeaponSystemProperty ─────────────────────────────────────────────
    std::map<int64_t, std::string> torpedo_scripts;  // slot -> module name
    std::string firing_chain_string;                 // as last set
    // Each chain's label, in chain order (its group ids are the record's
    // `_firing_chains`, mirror.h).
    std::vector<std::string> chain_labels;
    int64_t aimed_weapon = 0;  // property+0x51, 0 or 1

    // ── TorpedoSystemProperty ────────────────────────────────────────────
    int64_t num_ammo_types = 0;
    std::map<int64_t, int64_t> max_by_slot;  // declared slots only

    // ── EngineProperty / CloakingSubsystemProperty ───────────────────────
    int64_t engine_type = 0;  // EP_IMPULSE
    double cloak_strength = 100.0;
    // ImpulseEngineProperty's engine sound is any Python object: the
    // mapping's.

    // The integer members whose value is a wide Python int, held in the
    // mapping (a bit per member: properties_native.cc's Wide).
    uint32_t wide = 0;

    // ── The BC bag names (every class's; Named order) ────────────────────
    NamedValue named[kPropertyNamedCount];
};

}  // namespace dauntless::combat
