#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <string>
#include <vector>

#include "dauntless/combat/collision_frames.h"
#include "dauntless/combat/frames_table.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/transform_store.h"

using namespace dauntless::combat;
using dauntless::TransformStore;

namespace {

struct Fixture {
    TransformStore store;
    Mirror m{store};
};

}  // namespace

TEST(Mirror, RegisterSetReadBack) {
    Fixture f;
    int64_t o = f.m.register_row(Kind::Object, 3, 4, 77);
    int64_t s = f.m.register_row(Kind::Subsystem);
    f.m.set_f(o, Field::o_radius, 2.5);
    f.m.set_i(o, Field::_dead, 1);
    f.m.set_ref(o, Field::_sensor_subsystem, s);
    f.m.set_fv(o, Field::_seed, {1.0, 2.0, 3.0});
    f.m.set_ids(s, Field::_known_objects, {9, 3, 9, 5});
    EXPECT_EQ(f.m.get_f(o, Field::o_radius), 2.5);
    EXPECT_EQ(f.m.get_i(o, Field::_dead), 1);
    EXPECT_EQ(f.m.get_i(o, Field::xform_index), 3);
    EXPECT_EQ(f.m.get_i(o, Field::obj_id), 77);
    EXPECT_EQ(f.m.get_ref(o, Field::_sensor_subsystem), s);
    EXPECT_EQ(f.m.get_ref(o, Field::_cloaking_subsystem), -1);
    EXPECT_EQ(f.m.get_fv(o, Field::_seed), (std::vector<double>{1, 2, 3}));
    EXPECT_TRUE(f.m.get_fv(o, Field::_fbm).empty());
    EXPECT_EQ(f.m.get_ids(s, Field::_known_objects),
              (std::vector<int64_t>{3, 5, 9}));
    EXPECT_EQ(f.m.find_by_obj_id(77), o);
    f.m.set_fv(o, Field::_seed, {});
    EXPECT_TRUE(f.m.get_fv(o, Field::_seed).empty());
    // A field of another kind is rejected.
    EXPECT_THROW(f.m.set_f(s, Field::o_radius, 1.0), std::invalid_argument);
    EXPECT_THROW(f.m.set_i(o, Field::obj_id, 1), std::invalid_argument);
    EXPECT_THROW(f.m.set_f(o, Field::_dead, 1.0), std::invalid_argument);
}

// THE PER-KIND RECORDS (C runtime phase 2 Task 9, ruling T9-2;
// subsystem_members.h): a row holds one kind record, made by the first
// write of its fields when the row holds none; a read of another kind reads
// that kind's defaults and makes nothing; a write of another kind throws.
TEST(Mirror, ASubsystemRowIsOneKind) {
    Fixture f;
    int64_t s = f.m.register_row(Kind::Subsystem);
    const SubsystemRow* r = f.m.subsystem(s);
    ASSERT_NE(r, nullptr);
    EXPECT_EQ(r->kind(), SubsystemKind::None);
    EXPECT_FALSE(r->is_powered());
    // A read makes nothing.
    EXPECT_TRUE(f.m.get_floats(s, Field::_max_shields).empty());
    EXPECT_EQ(f.m.get_i(s, Field::_cloak_state), 0);
    EXPECT_EQ(r->kind(), SubsystemKind::None);
    // The first write makes the record; the row is that kind from then on.
    f.m.set_ids(s, Field::_known_objects, {4, 2});
    EXPECT_EQ(r->kind(), SubsystemKind::Sensors);
    EXPECT_THROW(f.m.set_floats(s, Field::_max_shields, {1, 2, 3, 4, 5, 6}),
                 std::invalid_argument);
    EXPECT_THROW(f.m.set_i(s, Field::_cloak_state, 2), std::invalid_argument);
    EXPECT_EQ(r->kind(), SubsystemKind::Sensors);
    EXPECT_TRUE(r->shields()._max_shields.empty());  // the defaults
    EXPECT_EQ(f.m.get_ids(s, Field::_known_objects), (std::vector<int64_t>{2, 4}));
    // The powered consumer's record is independent of the kind.
    f.m.set_i(s, Field::_is_on, 1);
    EXPECT_TRUE(r->is_powered());
    EXPECT_EQ(r->powered()._is_on, 1);
    // A hull-like row that is never written holds neither.
    int64_t h = f.m.register_row(Kind::Subsystem);
    f.m.set_f(h, Field::_condition, 3.0);
    EXPECT_EQ(f.m.subsystem(h)->kind(), SubsystemKind::None);
    EXPECT_FALSE(f.m.subsystem(h)->is_powered());
}

// A failed set_float_at writes nothing: an index past the list on a row that
// holds no kind record leaves the row kind-less (the range is checked on the
// read before the write makes the record; checkpoint A sweep 9f-L1).
TEST(Mirror, AFailedSetFloatAtLeavesAKindLessRowKindLess) {
    Fixture f;
    const int64_t s = f.m.register_row(Kind::Subsystem);
    const uint64_t epoch = f.m.epoch();
    EXPECT_THROW(f.m.set_float_at(s, Field::_max_shields, 0, 1.0), std::out_of_range);
    EXPECT_EQ(f.m.subsystem(s)->kind(), SubsystemKind::None);
    EXPECT_EQ(f.m.epoch(), epoch);
    // A sensor write still types it afterwards (nothing was made above).
    f.m.set_ids(s, Field::_known_objects, {1});
    EXPECT_EQ(f.m.subsystem(s)->kind(), SubsystemKind::Sensors);
    // An in-range write on a shield row lands.
    const int64_t h = f.m.register_row(Kind::Subsystem);
    f.m.set_floats(h, Field::_max_shields, {1, 2, 3, 4, 5, 6});
    f.m.set_float_at(h, Field::_max_shields, 5, 9.0);
    EXPECT_EQ(f.m.get_floats(h, Field::_max_shields)[5], 9.0);
    EXPECT_THROW(f.m.set_float_at(h, Field::_max_shields, 6, 1.0), std::out_of_range);
}

// THE COMPUTE TRIPWIRE (native App layer Stage 3e, spec §2.5; our design):
// while a released compute runs (compute_depth() > 0), a row table must not
// grow or shrink under the compute's row references.
TEST(Mirror, RegisterAndUnregisterThrowWhileAComputeIsReleased) {
    Fixture f;
    const int64_t s = f.m.register_row(Kind::Set);
    const uint64_t epoch = f.m.epoch();
    compute_depth().fetch_add(1);
    EXPECT_THROW(f.m.register_row(Kind::Subsystem), std::logic_error);
    EXPECT_THROW(f.m.register_row(Kind::Object, 1, 1, 5), std::logic_error);
    EXPECT_THROW(f.m.unregister_row(s), std::logic_error);
    compute_depth().fetch_sub(1);
    EXPECT_EQ(f.m.epoch(), epoch);      // nothing changed
    EXPECT_TRUE(f.m.valid(s));
    EXPECT_LT(f.m.find_by_obj_id(5), 0);
    f.m.unregister_row(s);              // depth 0: allowed again
    EXPECT_FALSE(f.m.valid(s));
}

// The TEST-ONLY shrink moves every row of a table: refused under a released
// compute like every other change of a table's storage (A9d fix round 1, M2).
TEST(Mirror, ShrinkRowTableIsRefusedDuringACompute) {
    Fixture f;
    const int64_t h = f.m.register_row(Kind::Object, 1, 1, 5);
    Mirror::RowTableStats before;
    ASSERT_TRUE(f.m.row_table_stats(h, &before));
    compute_depth().fetch_add(1);
    EXPECT_THROW(f.m.shrink_row_table(h), std::logic_error);
    compute_depth().fetch_sub(1);
    Mirror::RowTableStats after;
    ASSERT_TRUE(f.m.row_table_stats(h, &after));
    EXPECT_EQ(after.capacity, before.capacity);
    EXPECT_TRUE(f.m.shrink_row_table(h));  // depth 0: allowed again
}

TEST(Mirror, StaleHandleRejected) {
    Fixture f;
    int64_t a = f.m.register_row(Kind::Subsystem);
    f.m.unregister_row(a);
    int64_t b = f.m.register_row(Kind::Subsystem);
    EXPECT_EQ(a & 0xFFFFFFFF, b & 0xFFFFFFFF);  // the index was reused
    EXPECT_NE(a, b);
    EXPECT_THROW(f.m.set_f(a, Field::_condition, 1.0), std::invalid_argument);
    EXPECT_THROW(f.m.unregister_row(a), std::invalid_argument);
    EXPECT_NO_THROW(f.m.set_f(b, Field::_condition, 1.0));
}

TEST(Mirror, StaleRefReadsAsNone) {
    Fixture f;
    int64_t o = f.m.register_row(Kind::Object, -1, -1, 1);
    int64_t s = f.m.register_row(Kind::Subsystem);
    f.m.set_ref(o, Field::_hull, s);
    f.m.unregister_row(s);
    int64_t s2 = f.m.register_row(Kind::Subsystem);  // reuses s's index
    ASSERT_NE(s, s2);
    EXPECT_EQ(f.m.get_ref(o, Field::_hull), -1);
}

TEST(Mirror, RefUnrepresentableSentinelStored) {
    // R6: a non-None Python referent the mirror cannot name (a test fake, an
    // unregistered set) is -2, distinct from None (-1), and reads back as -2.
    Fixture f;
    int64_t o = f.m.register_row(Kind::Object);
    int64_t s = f.m.register_row(Kind::Subsystem);
    f.m.set_ref(o, Field::_sensor_subsystem, kRefUnrepresentable);
    EXPECT_EQ(kRefUnrepresentable, -2);
    EXPECT_EQ(f.m.get_ref(o, Field::_sensor_subsystem), kRefUnrepresentable);
    EXPECT_EQ(f.m.object(o)->_sensor_subsystem, kRefUnrepresentable);
    f.m.set_ref(o, Field::_containing_set, kRefUnrepresentable);
    EXPECT_EQ(f.m.get_ref(o, Field::_containing_set), kRefUnrepresentable);
    f.m.set_ref(s, Field::_property, kRefUnrepresentable);
    EXPECT_EQ(f.m.get_ref(s, Field::_property), kRefUnrepresentable);
    f.m.set_ref(o, Field::_sensor_subsystem, -1);
    EXPECT_EQ(f.m.get_ref(o, Field::_sensor_subsystem), -1);
    // Every other non-handle value is still rejected.
    EXPECT_THROW(f.m.set_ref(o, Field::_sensor_subsystem, -3),
                 std::invalid_argument);
    EXPECT_THROW(f.m.set_ref(o, Field::_sensor_subsystem, 12345),
                 std::invalid_argument);
}

TEST(Mirror, WrongKindRejected) {
    Fixture f;
    int64_t o = f.m.register_row(Kind::Object);
    int64_t p = f.m.register_row(Kind::Property);
    EXPECT_THROW(f.m.set_f(o, Field::MaxCondition, 1.0), std::invalid_argument);
    EXPECT_THROW(f.m.set_f(p, Field::o_radius, 1.0), std::invalid_argument);
    EXPECT_THROW(f.m.set_spheres(p, {}), std::invalid_argument);
    EXPECT_THROW(f.m.set_ref(o, Field::_sensor_subsystem, p),
                 std::invalid_argument);
    EXPECT_THROW(f.m.set_f(-1, Field::MaxCondition, 1.0),
                 std::invalid_argument);
}

TEST(Mirror, ClearInvalidatesAll) {
    Fixture f;
    int64_t o = f.m.register_row(Kind::Object, -1, -1, 5);
    int64_t pr = f.m.register_row(Kind::Profile);
    f.m.clear();
    EXPECT_THROW(f.m.set_i(o, Field::_dead, 1), std::invalid_argument);
    EXPECT_THROW(f.m.set_profile_rows(pr, {}, 0.0), std::invalid_argument);
    EXPECT_EQ(f.m.find_by_obj_id(5), -1);
    EXPECT_FALSE(f.m.valid(o));
}

// C runtime phase 2 Task 7: a property template's record is a native object
// its shadow owns, not a mirror row (mirror.h THE NATIVE PROPERTY OBJECT):
// clear() (a test's combat_clear) keeps it, values and handle; only its
// shadow's death (unregister_row at the drain) frees it.
TEST(Mirror, ClearKeepsPropertyRecords) {
    Fixture f;
    const int64_t p = f.m.register_row(Kind::Property);
    f.m.property_mut(p)->MaxCondition = 250.0;
    f.m.property_mut(p)->members.phaser_width = 0.5;
    const int64_t o = f.m.register_row(Kind::Object, -1, -1, 5);
    f.m.clear();
    EXPECT_FALSE(f.m.valid(o));
    ASSERT_TRUE(f.m.valid(p));
    EXPECT_EQ(f.m.property(p)->MaxCondition, 250.0);
    EXPECT_EQ(f.m.property(p)->members.phaser_width, 0.5);
    EXPECT_EQ(f.m.get_f(p, Field::MaxCondition), 250.0);
    f.m.unregister_row(p);
    EXPECT_FALSE(f.m.valid(p));
    EXPECT_EQ(f.m.property_mut(p), nullptr);
}

// ids.unregister(obj_id) / ids.register(obj) (final review M5): an Object
// row whose Python id stops resolving is not found by its obj_id either,
// while the row itself (pending a deferred free) stays valid.
TEST(Mirror, AnObjectRowCanStopAndResumeBeingFoundByItsObjId) {
    Fixture f;
    int64_t o = f.m.register_row(Kind::Object, -1, -1, 42);
    const uint64_t e0 = f.m.epoch();
    f.m.set_obj_id_findable(o, false);
    EXPECT_EQ(f.m.find_by_obj_id(42), -1);
    EXPECT_TRUE(f.m.valid(o));
    EXPECT_GT(f.m.epoch(), e0);
    f.m.set_obj_id_findable(o, false);              // idempotent
    EXPECT_EQ(f.m.find_by_obj_id(42), -1);
    f.m.set_obj_id_findable(o, true);
    EXPECT_EQ(f.m.find_by_obj_id(42), o);
    // Unfindable, then freed: nothing to erase, nothing found.
    f.m.set_obj_id_findable(o, false);
    f.m.unregister_row(o);
    EXPECT_EQ(f.m.find_by_obj_id(42), -1);
    EXPECT_THROW(f.m.set_obj_id_findable(o, true), std::invalid_argument);
    // Only Object rows have an obj_id.
    int64_t s = f.m.register_row(Kind::Subsystem);
    EXPECT_THROW(f.m.set_obj_id_findable(s, false), std::invalid_argument);
}

TEST(Mirror, EpochRisesOnEverySetterAndClear) {
    Fixture f;
    int64_t o = f.m.register_row(Kind::Object);
    int64_t s = f.m.register_row(Kind::Subsystem);
    int64_t st = f.m.register_row(Kind::Set);
    int64_t pr = f.m.register_row(Kind::Profile);
    uint64_t e = f.m.epoch();
    auto rises = [&] {
        EXPECT_GT(f.m.epoch(), e);
        e = f.m.epoch();
    };
    f.m.set_f(s, Field::_condition, 1.0); rises();
    f.m.set_i(s, Field::_destroyed, 1); rises();
    f.m.set_ref(s, Field::_parent_ship, o); rises();
    f.m.set_ids(s, Field::_probe_ids, {1, 2}); rises();
    f.m.set_fv(st, Field::anchor, {1, 2, 3}); rises();
    f.m.set_spheres(o, {{0, 0, 0, 1}}); rises();
    f.m.set_profile_rows(pr, {{1.0, 0.5}}, 0.25); rises();
    f.m.clear(); rises();
}

TEST(Mirror, SetListsDropFreedShips) {
    Fixture f;
    int64_t st = f.m.register_row(Kind::Set);
    int64_t a = f.m.register_row(Kind::Object, -1, -1, 1);
    int64_t b = f.m.register_row(Kind::Object, -1, -1, 2);
    f.m.set_ids(st, Field::ships, {a, b});
    f.m.unregister_row(a);
    EXPECT_EQ(f.m.get_ids(st, Field::ships), (std::vector<int64_t>{b}));
    EXPECT_THROW(f.m.set_ids(st, Field::ships, {st}), std::invalid_argument);
}

TEST(Mirror, SetListsKeepUnrepresentableEntries) {
    // A ship Python cannot name (its row was dropped) keeps its place in the
    // ordered list as kRefUnrepresentable; the list never shortens.
    Fixture f;
    int64_t st = f.m.register_row(Kind::Set);
    int64_t b = f.m.register_row(Kind::Object, -1, -1, 2);
    f.m.set_ids(st, Field::ships, {kRefUnrepresentable, b});
    EXPECT_EQ(f.m.get_ids(st, Field::ships),
              (std::vector<int64_t>{kRefUnrepresentable, b}));
    f.m.set_ids(st, Field::nebulae, {kRefUnrepresentable});
    EXPECT_EQ(f.m.get_ids(st, Field::nebulae),
              (std::vector<int64_t>{kRefUnrepresentable}));
    EXPECT_THROW(f.m.set_ids(st, Field::ships, {-1}), std::invalid_argument);
    EXPECT_THROW(f.m.set_ids(st, Field::ships, {-3}), std::invalid_argument);
}

TEST(Mirror, SetFrameResolved) {
    Fixture f;
    int64_t st = f.m.register_row(Kind::Set);
    int64_t pr = f.m.register_row(Kind::Profile);
    uint64_t e = f.m.epoch();
    f.m.set_frame(st, pr, {1.0, 122000.0, 0.0}, {0.0, 0.0, 0.5});
    EXPECT_GT(f.m.epoch(), e);
    EXPECT_EQ(f.m.get_i(st, Field::mapped), 1);
    EXPECT_EQ(f.m.get_ref(st, Field::profile), pr);
    EXPECT_EQ(f.m.get_fv(st, Field::anchor),
              (std::vector<double>{1.0, 122000.0, 0.0}));
    EXPECT_EQ(f.m.get_fv(st, Field::star), (std::vector<double>{0.0, 0.0, 0.5}));

    f.m.set_frame(st, -1, {0, 0, 0}, {0, 0, 0});        // unmapped
    EXPECT_EQ(f.m.get_i(st, Field::mapped), 0);
    EXPECT_EQ(f.m.get_ref(st, Field::profile), -1);
    EXPECT_EQ(f.m.get_fv(st, Field::anchor), (std::vector<double>{0, 0, 0}));

    f.m.set_frame(st, kRefUnrepresentable, {0, 0, 0}, {0, 0, 0});
    EXPECT_EQ(f.m.get_i(st, Field::mapped), 0);
    EXPECT_EQ(f.m.get_ref(st, Field::profile), kRefUnrepresentable);

    EXPECT_THROW(f.m.set_frame(st, st, {0, 0, 0}, {0, 0, 0}),
                 std::invalid_argument);                  // not a Profile
    EXPECT_THROW(f.m.set_frame(pr, -1, {0, 0, 0}, {0, 0, 0}),
                 std::invalid_argument);                  // not a Set
    f.m.unregister_row(pr);
    EXPECT_THROW(f.m.set_frame(st, pr, {0, 0, 0}, {0, 0, 0}),
                 std::invalid_argument);                  // stale profile
}

// The frames table on the Set row (Stage 11+12 Task A3, frames_table.h):
// the two fields named and typed, a fresh row its own frame, the write
// round-trips and bumps the epoch, a value below -2 or a non-Set refused,
// and live_sets lists exactly the live Set rows.
TEST(Mirror, SetSystemFrame) {
    EXPECT_STREQ(field_name(Field::set_frame_sys), "set_frame_sys");
    EXPECT_STREQ(field_name(Field::set_frame_anchor), "set_frame_anchor");
    EXPECT_EQ(field_kind(Field::set_frame_sys), Kind::Set);
    EXPECT_EQ(field_kind(Field::set_frame_anchor), Kind::Set);
    EXPECT_EQ(field_type(Field::set_frame_sys), FieldType::I);
    EXPECT_EQ(field_type(Field::set_frame_anchor), FieldType::Vec3);
    Fixture f;
    const int64_t a = f.m.register_row(Kind::Set);
    const int64_t b = f.m.register_row(Kind::Set);
    const int64_t pr = f.m.register_row(Kind::Profile);
    EXPECT_EQ(f.m.get_i(a, Field::set_frame_sys), kFrameOwn);
    EXPECT_EQ(f.m.get_fv(a, Field::set_frame_anchor),
              (std::vector<double>{0, 0, 0}));
    const uint64_t e = f.m.epoch();
    f.m.set_system_frame(a, 3, {1.5, -2.25, 1e9});
    EXPECT_GT(f.m.epoch(), e);
    EXPECT_EQ(f.m.set(a)->set_frame_sys, 3);
    EXPECT_EQ(f.m.get_fv(a, Field::set_frame_anchor),
              (std::vector<double>{1.5, -2.25, 1e9}));
    f.m.set_system_frame(a, kFrameUnresolved, {0, 0, 0});
    EXPECT_EQ(f.m.get_i(a, Field::set_frame_sys), kFrameUnresolved);
    EXPECT_THROW(f.m.set_system_frame(a, -3, {0, 0, 0}),
                 std::invalid_argument);
    EXPECT_THROW(f.m.set_system_frame(pr, 0, {0, 0, 0}),
                 std::invalid_argument);                  // not a Set
    EXPECT_EQ(f.m.live_sets(), (std::vector<int64_t>{a, b}));
    f.m.unregister_row(a);
    EXPECT_EQ(f.m.live_sets(), (std::vector<int64_t>{b}));
    EXPECT_THROW(f.m.set_system_frame(a, 0, {0, 0, 0}),
                 std::invalid_argument);                  // stale
}

// The set-manager membership on the Set row (Stage 11+12 Task A3 fix 1):
// the field, default 0; frame_offset refuses a set outside the manager
// (`outside`, after `unnamed`, before `unresolved`), the same set to itself
// excepted; the collision table holds a mapped set only while it is in the
// manager or one of the chunks' sets.
TEST(Mirror, SetInManager) {
    EXPECT_STREQ(field_name(Field::set_in_manager), "set_in_manager");
    EXPECT_EQ(field_kind(Field::set_in_manager), Kind::Set);
    EXPECT_EQ(field_type(Field::set_in_manager), FieldType::I);
    Fixture f;
    const int64_t a = f.m.register_row(Kind::Set);
    const int64_t b = f.m.register_row(Kind::Set);
    EXPECT_EQ(f.m.get_i(a, Field::set_in_manager), 0);
    f.m.set_system_frame(a, 0, {1.0, 0.0, 0.0});
    f.m.set_system_frame(b, 0, {3.0, 0.0, 0.0});
    f.m.set_i(a, Field::set_in_manager, 1);
    Vec3 out{};
    EXPECT_EQ(frame_offset(f.m, a, b, out), FrameStatus::outside);
    EXPECT_EQ(frame_offset(f.m, b, a, out), FrameStatus::outside);
    EXPECT_EQ(frame_offset(f.m, -1, b, out), FrameStatus::outside);
    EXPECT_EQ(frame_offset(f.m, b, b, out), FrameStatus::ok);
    EXPECT_EQ(frame_offset(f.m, a, kRefUnrepresentable, out),
              FrameStatus::unnamed);
    f.m.set_system_frame(b, kFrameUnresolved, {0.0, 0.0, 0.0});
    EXPECT_EQ(frame_offset(f.m, a, b, out), FrameStatus::outside);
    f.m.set_i(b, Field::set_in_manager, 1);
    EXPECT_EQ(frame_offset(f.m, a, b, out), FrameStatus::unresolved);
    f.m.set_system_frame(b, 0, {3.0, 0.0, 0.0});
    ASSERT_EQ(frame_offset(f.m, a, b, out), FrameStatus::ok);
    EXPECT_EQ(out, (Vec3{2.0, 0.0, 0.0}));
    // The collision table.
    f.m.set_i(b, Field::set_in_manager, 0);
    auto t = coll_frames_from_rows(f.m);
    EXPECT_EQ(t.size(), 1u);
    EXPECT_EQ(t.count(a), 1u);
    EXPECT_FALSE(coll_offset_between(a, b, t).has_value());
    t = coll_frames_from_rows(f.m, {b});                 // a chunk's set
    EXPECT_EQ(t.size(), 2u);
    ASSERT_TRUE(coll_offset_between(a, b, t).has_value());
    // The count of sets left out for an UNRESOLVED frame (Track A+B fix
    // round 1, ruling AB-3): only those the table would otherwise hold.
    std::size_t unresolved = 99;
    t = coll_frames_from_rows(f.m, {}, &unresolved);
    EXPECT_EQ(unresolved, 0u);
    f.m.set_system_frame(a, kFrameUnresolved, {0.0, 0.0, 0.0});
    f.m.set_system_frame(b, kFrameUnresolved, {0.0, 0.0, 0.0});
    t = coll_frames_from_rows(f.m, {}, &unresolved);     // b outside
    EXPECT_EQ(unresolved, 1u);
    EXPECT_TRUE(t.empty());
    t = coll_frames_from_rows(f.m, {b}, &unresolved);
    EXPECT_EQ(unresolved, 2u);
    const int64_t own = f.m.register_row(Kind::Set);       // own frame
    f.m.set_i(own, Field::set_in_manager, 1);
    t = coll_frames_from_rows(f.m, {b}, &unresolved);
    EXPECT_EQ(unresolved, 2u);
}

TEST(Mirror, GlobalsByName) {
    Fixture f;
    EXPECT_EQ(global_by_name("sensorless_range_gu"),
              Global::sensorless_range_gu);
    EXPECT_STREQ(global_name(Global::CLOAK_DETECTION_BASE_GU),
                 "CLOAK_DETECTION_BASE_GU");
    EXPECT_TRUE(global_is_int(Global::dev_mode));
    EXPECT_TRUE(global_is_int(Global::occ_enabled));
    EXPECT_TRUE(global_is_int(Global::enhanced_sensor_contest));
    EXPECT_FALSE(global_is_int(Global::conceal_cap));
    EXPECT_THROW(global_by_name("nope"), std::invalid_argument);
    for (int i = 0; i < static_cast<int>(Global::kCount); ++i) {
        auto g = static_cast<Global>(i);
        EXPECT_EQ(global_by_name(global_name(g)), g);
    }

    uint64_t e = f.m.epoch();
    f.m.set_global_f(Global::sensorless_range_gu, 2250.0);
    EXPECT_GT(f.m.epoch(), e);
    f.m.set_global_i(Global::dev_mode, 1);
    EXPECT_EQ(f.m.get_global_f(Global::sensorless_range_gu), 2250.0);
    EXPECT_EQ(f.m.globals().sensorless_range_gu, 2250.0);
    EXPECT_EQ(f.m.get_global_i(Global::dev_mode), 1);
    EXPECT_EQ(f.m.globals().dev_mode, 1);
    EXPECT_THROW(f.m.set_global_f(Global::dev_mode, 1.0), std::invalid_argument);
    EXPECT_THROW(f.m.set_global_i(Global::HYSTERESIS, 1), std::invalid_argument);

    f.m.clear();                                          // tests only
    EXPECT_EQ(f.m.globals().sensorless_range_gu, 0.0);
    EXPECT_EQ(f.m.globals().dev_mode, 0);
}

// ── Phase 1b: weapon systems, banks, tubes, ammo, chains ────────────────────

TEST(MirrorWeapons, AmmoRowRegistersAndFreesLikeAnyKind) {
    Fixture f;
    int64_t a = f.m.register_row(Kind::Ammo);
    EXPECT_EQ(Mirror::kind_of(a), Kind::Ammo);
    f.m.set_i(a, Field::_unlimited, 1);
    f.m.set_i(a, Field::_available, 7);
    EXPECT_EQ(f.m.get_i(a, Field::_unlimited), 1);
    EXPECT_EQ(f.m.get_i(a, Field::_available), 7);
    EXPECT_EQ(f.m.ammo(a)->_available, 7);
    // A field of another kind is rejected on an Ammo row, and the reverse.
    int64_t s = f.m.register_row(Kind::Subsystem);
    EXPECT_THROW(f.m.set_i(a, Field::_fire_held, 1), std::invalid_argument);
    EXPECT_THROW(f.m.set_i(s, Field::_available, 1), std::invalid_argument);
    f.m.unregister_row(a);
    EXPECT_EQ(f.m.ammo(a), nullptr);
    EXPECT_THROW(f.m.set_i(a, Field::_available, 1), std::invalid_argument);
    int64_t b = f.m.register_row(Kind::Ammo);          // reuses the index
    EXPECT_NE(a, b);
    EXPECT_EQ(f.m.get_i(b, Field::_available), 0);     // a fresh row
}

TEST(MirrorWeapons, OrderedListsKeepOrderAndCheckKind) {
    Fixture f;
    int64_t sys = f.m.register_row(Kind::Subsystem);
    int64_t b0 = f.m.register_row(Kind::Subsystem);
    int64_t b1 = f.m.register_row(Kind::Subsystem);
    int64_t t0 = f.m.register_row(Kind::Object, -1, -1, 1);
    int64_t t1 = f.m.register_row(Kind::Object, -1, -1, 2);
    // Order is the list's own order (not sorted, duplicates untouched).
    f.m.set_ids(sys, Field::_children, {b1, b0});
    EXPECT_EQ(f.m.get_ids(sys, Field::_children),
              (std::vector<int64_t>{b1, b0}));
    f.m.set_ids(sys, Field::_target_list, {t1, kRefUnrepresentable, t0});
    EXPECT_EQ(f.m.get_ids(sys, Field::_target_list),
              (std::vector<int64_t>{t1, kRefUnrepresentable, t0}));
    EXPECT_THROW(f.m.set_ids(sys, Field::_children, {t0}),
                 std::invalid_argument);               // an Object, not a Subsystem
    EXPECT_THROW(f.m.set_ids(sys, Field::_target_list, {b0}),
                 std::invalid_argument);
    // A freed row's entry drops out; -2 keeps its place.
    f.m.unregister_row(t1);
    EXPECT_EQ(f.m.get_ids(sys, Field::_target_list),
              (std::vector<int64_t>{kRefUnrepresentable, t0}));
}

TEST(MirrorWeapons, AmmoBySlotIsSlotHandlePairs) {
    Fixture f;
    int64_t sys = f.m.register_row(Kind::Subsystem);
    int64_t a0 = f.m.register_row(Kind::Ammo);
    int64_t a1 = f.m.register_row(Kind::Ammo);
    f.m.set_ids(sys, Field::_ammo_by_slot, {0, a0, 3, a1, 5, kRefUnrepresentable});
    EXPECT_EQ(f.m.get_ids(sys, Field::_ammo_by_slot),
              (std::vector<int64_t>{0, a0, 3, a1, 5, kRefUnrepresentable}));
    EXPECT_THROW(f.m.set_ids(sys, Field::_ammo_by_slot, {0, a0, 1}),
                 std::invalid_argument);               // odd length
    EXPECT_THROW(f.m.set_ids(sys, Field::_ammo_by_slot, {0, sys}),
                 std::invalid_argument);               // not an Ammo handle
    EXPECT_NO_THROW(f.m.set_ids(sys, Field::_ammo_by_slot, {}));
    // A slot holding None is -1.
    f.m.set_ids(sys, Field::_ammo_by_slot, {0, -1, 2, a0});
    EXPECT_EQ(f.m.get_ids(sys, Field::_ammo_by_slot),
              (std::vector<int64_t>{0, -1, 2, a0}));
}

TEST(MirrorWeapons, OffsetsAreNullableButMountVectorsAreNot) {
    Fixture f;
    int64_t s = f.m.register_row(Kind::Subsystem);
    EXPECT_TRUE(f.m.get_fv(s, Field::_held_offset).empty());
    EXPECT_TRUE(f.m.get_fv(s, Field::_target_offset).empty());
    f.m.set_fv(s, Field::_held_offset, {0.25, -0.5, 1.5});
    EXPECT_EQ(f.m.get_fv(s, Field::_held_offset),
              (std::vector<double>{0.25, -0.5, 1.5}));
    EXPECT_TRUE(f.m.get_fv(s, Field::_target_offset).empty());  // independent
    f.m.set_fv(s, Field::_held_offset, {});
    EXPECT_TRUE(f.m.get_fv(s, Field::_held_offset).empty());
    // A mount vector (and the ship velocity) is never "unset".
    EXPECT_THROW(f.m.set_fv(s, Field::_position, {}), std::invalid_argument);
    f.m.set_fv(s, Field::_position, {1, 2, 3});
    EXPECT_EQ(f.m.get_fv(s, Field::_position), (std::vector<double>{1, 2, 3}));
    int64_t o = f.m.register_row(Kind::Object);
    EXPECT_THROW(f.m.set_fv(o, Field::_velocity, {1, 2}), std::invalid_argument);
    f.m.set_fv(o, Field::_velocity, {1.5, -2.25, 0.125});
    EXPECT_EQ(f.m.get_fv(o, Field::_velocity),
              (std::vector<double>{1.5, -2.25, 0.125}));
}

TEST(MirrorWeapons, RefsCheckTheirTargetKind) {
    Fixture f;
    int64_t o = f.m.register_row(Kind::Object);
    int64_t other = f.m.register_row(Kind::Object);
    int64_t s = f.m.register_row(Kind::Subsystem);
    f.m.set_ref(s, Field::_target, other);
    f.m.set_ref(s, Field::_held_target, kRefUnrepresentable);
    EXPECT_EQ(f.m.get_ref(s, Field::_target), other);
    EXPECT_EQ(f.m.get_ref(s, Field::_held_target), kRefUnrepresentable);
    EXPECT_THROW(f.m.set_ref(s, Field::_target, s), std::invalid_argument);
    f.m.set_ref(o, Field::_phaser_system, s);
    EXPECT_EQ(f.m.get_ref(o, Field::_phaser_system), s);
    EXPECT_THROW(f.m.set_ref(o, Field::_torpedo_system, other),
                 std::invalid_argument);               // an Object, not a Subsystem
}

TEST(MirrorWeapons, FiringChainsAreAnOrderedListOfGroupLists) {
    Fixture f;
    int64_t p = f.m.register_row(Kind::Property);
    EXPECT_TRUE(f.m.get_id_lists(p, Field::_firing_chains).empty());
    f.m.set_id_lists(p, Field::_firing_chains, {{0, 1}, {0, 1, 2, 3}, {}});
    EXPECT_EQ(f.m.get_id_lists(p, Field::_firing_chains),
              (std::vector<std::vector<int64_t>>{{0, 1}, {0, 1, 2, 3}, {}}));
    EXPECT_EQ(f.m.property(p)->_firing_chains.size(), 3u);
    f.m.set_i(p, Field::_groups, 5);
    EXPECT_EQ(f.m.get_i(p, Field::_groups), 5);
    int64_t s = f.m.register_row(Kind::Subsystem);
    EXPECT_THROW(f.m.set_id_lists(s, Field::_firing_chains, {}),
                 std::invalid_argument);               // not a Property
    EXPECT_THROW(f.m.set_ids(p, Field::_children, {}), std::invalid_argument);
}

TEST(MirrorWeapons, ClearFreesAmmoToo) {
    Fixture f;
    int64_t a = f.m.register_row(Kind::Ammo);
    f.m.clear();
    EXPECT_EQ(f.m.ammo(a), nullptr);
    EXPECT_FALSE(f.m.valid(a));
}

// ── K2 (phase 2): what the beam kernel reads ──────────────────────────────

TEST(MirrorK2, ShipRefsAndOffsets) {
    Fixture f;
    int64_t o = f.m.register_row(Kind::Object);
    int64_t other = f.m.register_row(Kind::Object);
    int64_t s = f.m.register_row(Kind::Subsystem);
    f.m.set_ref(o, Field::_target_subsystem, s);
    f.m.set_ref(o, Field::_shield_subsystem, kRefUnrepresentable);
    EXPECT_EQ(f.m.get_ref(o, Field::_target_subsystem), s);
    EXPECT_EQ(f.m.get_ref(o, Field::_shield_subsystem), kRefUnrepresentable);
    EXPECT_THROW(f.m.set_ref(o, Field::_target_subsystem, other),
                 std::invalid_argument);             // an Object, not a Subsystem
    EXPECT_TRUE(f.m.get_fv(o, Field::_manual_target_offset).empty());
    f.m.set_fv(o, Field::_manual_target_offset, {1.5, -2.0, 0.25});
    EXPECT_EQ(f.m.get_fv(o, Field::_manual_target_offset),
              (std::vector<double>{1.5, -2.0, 0.25}));
    f.m.set_fv(o, Field::_manual_target_offset, {});
    EXPECT_TRUE(f.m.get_fv(o, Field::_manual_target_offset).empty());
    f.m.set_i(o, Field::_use_target_offset, 1);
    f.m.set_i(o, Field::is_ship_class, 1);
    EXPECT_EQ(f.m.object(o)->_use_target_offset, 1);
    EXPECT_EQ(f.m.object(o)->is_ship_class, 1);
}

TEST(MirrorK2, HullBoxIsTwoVectorsAndAFlag) {
    Fixture f;
    int64_t o = f.m.register_row(Kind::Object);
    EXPECT_EQ(f.m.get_i(o, Field::hull_box_set), 0);
    EXPECT_THROW(f.m.set_fv(o, Field::_shield_hull_box_half, {}),
                 std::invalid_argument);             // never "unset" itself
    f.m.set_fv(o, Field::_shield_hull_box_center, {1, 2, 3});
    f.m.set_fv(o, Field::_shield_hull_box_half, {4, 5, 6});
    f.m.set_i(o, Field::hull_box_set, 1);
    const ObjectRow* r = f.m.object(o);
    EXPECT_EQ(r->_shield_hull_box_center, (Vec3{1, 2, 3}));
    EXPECT_EQ(r->_shield_hull_box_half, (Vec3{4, 5, 6}));
    EXPECT_EQ(r->hull_box_set, 1);
}

// ShieldSubsystem.HasShields (`sum(self._max_shields) > 0.0`), derived by
// the mirror on every write of _max_shields (Stage 3e spec §2.3): never
// written from outside, so a patched HasShields cannot move it.
TEST(MirrorK2, HasShieldsIsDerivedFromMaxShields) {
    Fixture f;
    const int64_t s = f.m.register_row(Kind::Subsystem);
    EXPECT_EQ(f.m.get_i(s, Field::has_shields), 0);   // no faces yet
    f.m.set_floats(s, Field::_max_shields, {0, 0, 0, 0, 0, 0});
    EXPECT_EQ(f.m.get_i(s, Field::has_shields), 0);
    f.m.set_float_at(s, Field::_max_shields, 4, 25.0);
    EXPECT_EQ(f.m.get_i(s, Field::has_shields), 1);
    f.m.set_float_at(s, Field::_max_shields, 4, 0.0);
    EXPECT_EQ(f.m.get_i(s, Field::has_shields), 0);
    // A sum, not "any face": a negative face cancels (Python's own sum).
    f.m.set_floats(s, Field::_max_shields, {5.0, -5.0, 0, 0, 0, 0});
    EXPECT_EQ(f.m.get_i(s, Field::has_shields), 0);
    f.m.set_floats(s, Field::_max_shields, {5.0, -4.0, 0, 0, 0, 0});
    EXPECT_EQ(f.m.get_i(s, Field::has_shields), 1);
    // In order, from 0.0: 1e16 + 1 rounds back to 1e16, so the sum is 0
    // (CPython 3.11's float sum is the same plain left-to-right sum).
    f.m.set_floats(s, Field::_max_shields, {1e16, 1.0, -1e16});
    EXPECT_EQ(f.m.get_i(s, Field::has_shields), 0);
    f.m.set_floats(s, Field::_max_shields, {});
    EXPECT_EQ(f.m.get_i(s, Field::has_shields), 0);
    EXPECT_THROW(f.m.set_i(s, Field::has_shields, 1), std::invalid_argument);
    EXPECT_EQ(f.m.get_i(s, Field::has_shields), 0);
}

TEST(MirrorK2, BankAndShieldFields) {
    Fixture f;
    // A row is one kind (C runtime phase 2 Task 11): the bank's fields on
    // one row, the generator's on another.
    int64_t s = f.m.register_row(Kind::Subsystem);
    int64_t g = f.m.register_row(Kind::Subsystem);
    f.m.set_f(s, Field::_length, 3.5);
    f.m.set_f(s, Field::_beam_on_countdown, 0.66);
    f.m.set_f(s, Field::_dwell, 0.125);
    f.m.set_floats(g, Field::_max_shields, {0, 0, 2.0, 0, 0, 0});
    const SubsystemRow* r = f.m.subsystem(s);
    EXPECT_EQ(r->_length, 3.5);
    EXPECT_EQ(r->energy()._beam_on_countdown, 0.66);
    EXPECT_EQ(r->energy()._dwell, 0.125);
    EXPECT_EQ(f.m.subsystem(g)->shields().has_shields, 1);
    EXPECT_THROW(f.m.set_floats(s, Field::_max_shields, {0, 0, 1.0, 0, 0, 0}),
                 std::invalid_argument);
    int64_t o = f.m.register_row(Kind::Object);
    EXPECT_THROW(f.m.set_f(o, Field::_dwell, 1.0), std::invalid_argument);
}

TEST(MirrorK2, Globals) {
    Fixture f;
    f.m.set_global_f(Global::BEAM_DWELL_FLUSH_S, 0.5);
    f.m.set_global_f(Global::SHIELD_ELLIPSOID_AXIS_SCALE, 1.7320508075688772);
    EXPECT_EQ(f.m.globals().BEAM_DWELL_FLUSH_S, 0.5);
    EXPECT_EQ(f.m.globals().SHIELD_ELLIPSOID_AXIS_SCALE, 1.7320508075688772);
    EXPECT_EQ(global_by_name("BEAM_DWELL_FLUSH_S"), Global::BEAM_DWELL_FLUSH_S);
    EXPECT_FALSE(global_is_int(Global::SHIELD_ELLIPSOID_AXIS_SCALE));
}

// ── K3/K4: py_id and the torpedo table ──────────────────────────────────────

TEST(TorpedoTable, AddDropKeepsOrder) {
    TorpedoTable t;
    int64_t a = t.add(1, 0), b = t.add(2, 0), c = t.add(3, 0);
    EXPECT_EQ(t.handles(), (std::vector<int64_t>{a, b, c}));
    EXPECT_TRUE(t.drop(b));
    EXPECT_FALSE(t.drop(b));               // already gone
    EXPECT_EQ(t.handles(), (std::vector<int64_t>{a, c}));
    EXPECT_EQ(t.size(), 2u);
    int64_t d = t.add(4, 0);
    EXPECT_NE(d, b);                       // handles are never reused
    EXPECT_EQ(t.handles(), (std::vector<int64_t>{a, c, d}));
    EXPECT_EQ(t.find(b), nullptr);
    EXPECT_THROW(t.checked(b), std::invalid_argument);
    ASSERT_NE(t.find(c), nullptr);
    EXPECT_EQ(t.find(c)->xform_index, 3);
    // Rows in order, tombstones included and flagged.
    std::vector<int64_t> alive;
    for (const TorpedoRow& r : t.rows())
        if (r.alive) alive.push_back(r.handle);
    EXPECT_EQ(alive, t.handles());
    t.clear();
    EXPECT_EQ(t.size(), 0u);
    EXPECT_TRUE(t.handles().empty());
    EXPECT_EQ(t.find(a), nullptr);
}

TEST(TorpedoTable, TombstonesCompact) {
    TorpedoTable t;
    std::vector<int64_t> hs;
    for (int i = 0; i < 200; ++i) hs.push_back(t.add(i, 0));
    t.find(hs[199])->age = 7.5;
    // Drop all but every tenth: the tombstones outnumber the living, so the
    // table compacts, and order and contents survive it.
    std::vector<int64_t> kept;
    for (int i = 0; i < 200; ++i) {
        if (i % 10 == 0 || i == 199) kept.push_back(hs[i]);
        else EXPECT_TRUE(t.drop(hs[i]));
    }
    EXPECT_LT(t.rows().size(), 200u);      // compacted
    EXPECT_EQ(t.handles(), kept);
    EXPECT_EQ(t.find(hs[199])->age, 7.5);
    EXPECT_EQ(t.find(hs[190])->xform_index, 190);
    for (int64_t h : kept) EXPECT_TRUE(t.drop(h));
    EXPECT_EQ(t.size(), 0u);
}

TEST(TorpedoTable, VisualSurvivesCompaction) {
    TorpedoTable t;
    std::vector<int64_t> hs;
    for (int i = 0; i < 200; ++i) hs.push_back(t.add(i, 0));
    EXPECT_FALSE(t.find(hs[199])->visual_set);   // none until pushed
    TorpedoVisual v;
    v.core_texture = "core.tga";
    v.glow_texture = "glow.tga";
    v.flares_texture = "";
    v.core_color = {0.1, 0.2, 0.3, 0.4};
    v.shell_color = {1.0, 0.5, 0.25, 1.0};
    v.core_size_a = 0.2; v.glow_size_b = 3.5; v.num_flares = 4;
    v.id = 77; v.is_disruptor = true; v.bolt_length = 1.5;
    v.light_base = 3.5;
    t.set_visual(hs[199], v);
    EXPECT_TRUE(t.find(hs[199])->visual_set);
    for (int i = 0; i < 199; ++i) EXPECT_TRUE(t.drop(hs[i]));
    EXPECT_LT(t.rows().size(), 200u);            // compacted
    const TorpedoRow* r = t.find(hs[199]);
    ASSERT_NE(r, nullptr);
    ASSERT_TRUE(r->visual_set);
    EXPECT_EQ(r->visual.core_texture, "core.tga");
    EXPECT_EQ(r->visual.glow_texture, "glow.tga");
    EXPECT_EQ(r->visual.core_color[2], 0.3);
    EXPECT_EQ(r->visual.shell_color[1], 0.5);
    EXPECT_EQ(r->visual.glow_size_b, 3.5);
    EXPECT_EQ(r->visual.num_flares, 4);
    EXPECT_EQ(r->visual.id, 77);
    EXPECT_TRUE(r->visual.is_disruptor);
    EXPECT_EQ(r->visual.bolt_length, 1.5);
    EXPECT_EQ(r->visual.light_base, 3.5);
    EXPECT_THROW(t.set_visual(hs[0], v), std::invalid_argument);
}

TEST(TorpedoTable, FieldsAndUnrepresentable) {
    TorpedoTable t;
    int64_t h = t.add(5, 6);
    t.set_f(h, TorpField::_ttl, 12.5);
    t.set_v(h, TorpField::_last_seen_target_pos, true, {1, 2, 3});
    const TorpedoRow* r = t.find(h);
    EXPECT_EQ(r->ttl, 12.5);
    EXPECT_TRUE(r->last_seen_set);
    EXPECT_EQ(r->last_seen, (Vec3{1, 2, 3}));
    t.set_unrepresentable(h, TorpField::_ttl);
    EXPECT_NE(r->unrepresentable, 0u);
    t.set_f(h, TorpField::_ttl, 1.0);      // a good push clears the flag
    EXPECT_EQ(r->unrepresentable, 0u);
    t.set_v(h, TorpField::_last_seen_target_pos, false, {0, 0, 0});
    EXPECT_FALSE(r->last_seen_set);
    EXPECT_THROW(t.set_f(h, TorpField::_velocity, 1.0), std::invalid_argument);
    EXPECT_THROW(t.set_v(h, TorpField::_velocity, false, {0, 0, 0}),
                 std::invalid_argument);   // the velocity is never unset
    EXPECT_STREQ(torp_field_name(TorpField::_age), "_age");
}

TEST(TorpedoTable, OwnedGetters) {
    TorpedoTable t;
    int64_t h = t.add(1, 0);
    t.set_f(h, TorpField::_age, 0.25);
    t.set_v(h, TorpField::_velocity, true, {1, 2, 3});
    t.set_v(h, TorpField::_last_target_vel, true, {4, 5, 6});
    EXPECT_EQ(t.get_f(h, TorpField::_age), 0.25);
    EXPECT_EQ(*t.get_v(h, TorpField::_velocity), (Vec3{1, 2, 3}));
    EXPECT_EQ(*t.get_v(h, TorpField::_last_target_vel), (Vec3{4, 5, 6}));
    EXPECT_FALSE(t.get_v(h, TorpField::_last_seen_target_pos).has_value());
    EXPECT_THROW(t.get_f(h, TorpField::_velocity), std::invalid_argument);
    EXPECT_THROW(t.get_v(h, TorpField::_age), std::invalid_argument);
    EXPECT_THROW(t.get_f(h + 1, TorpField::_age), std::invalid_argument);
}

// `_mount_key` (native App layer Stage 3c, owned): the row keeps the key's
// target handle, and its attributed flag is Python's `key[0] is
// _target_ship`, recomputed by the row on a write of either.
TEST(TorpedoTable, MountKeyAttributedFollowsTarget) {
    TorpedoTable t;
    const int64_t h = t.add(1, 0);
    t.set_ref(h, TorpField::_target_ship, 7);
    EXPECT_FALSE(t.get_mount(h).has_value());
    t.set_mount(h, true, 7, 5, {1, 2, 3});
    EXPECT_TRUE(t.find(h)->mount_attributed);
    auto k = t.get_mount(h);
    ASSERT_TRUE(k.has_value());
    EXPECT_EQ(k->target, 7);
    EXPECT_EQ(k->sub, 5);
    EXPECT_EQ(k->offset, (Vec3{1, 2, 3}));
    t.set_ref(h, TorpField::_target_ship, 8);       // retarget
    EXPECT_FALSE(t.find(h)->mount_attributed);
    EXPECT_EQ(t.get_mount(h)->target, 7);           // the key is kept
    t.set_ref(h, TorpField::_target_ship, 7);
    EXPECT_TRUE(t.find(h)->mount_attributed);
    t.set_ref(h, TorpField::_source_ship, 8);       // another ref: no effect
    EXPECT_TRUE(t.find(h)->mount_attributed);
    // None is None.
    t.set_ref(h, TorpField::_target_ship, -1);
    t.set_mount(h, true, -1, -1, {0, 0, 0});
    EXPECT_TRUE(t.find(h)->mount_attributed);
    // An unnamed target is never attributed: the row cannot tell.
    t.set_ref(h, TorpField::_target_ship, kRefUnrepresentable);
    t.set_mount(h, true, kRefUnrepresentable, -1, {0, 0, 0});
    EXPECT_FALSE(t.find(h)->mount_attributed);
    // No key.
    t.set_ref(h, TorpField::_target_ship, 7);
    t.set_mount(h, false, -1, -1, {0, 0, 0});
    EXPECT_FALSE(t.find(h)->mount_attributed);
    EXPECT_FALSE(t.get_mount(h).has_value());
    EXPECT_THROW(t.get_mount(h + 1), std::invalid_argument);
}

// The incoming-torpedo scan key (the torpedo's GetObjID), set at add.
TEST(TorpedoTable, ScanIdSetAtAdd) {
    TorpedoTable t;
    const int64_t a = t.add(1, 0, 42);
    const int64_t b = t.add(2, 0);
    EXPECT_EQ(t.find(a)->scan_id, std::optional<int64_t>{42});
    EXPECT_FALSE(t.find(b)->scan_id.has_value());
    t.reorder({b, a});
    EXPECT_EQ(t.find(a)->scan_id, std::optional<int64_t>{42});
}

TEST(TorpedoTable, ReorderKeepsRowsDropsAbsent) {
    TorpedoTable t;
    int64_t a = t.add(1, 0), b = t.add(2, 0), c = t.add(3, 0);
    t.set_f(b, TorpField::_age, 1.5);
    t.set_v(c, TorpField::_velocity, true, {7, 8, 9});
    t.set_v(a, TorpField::_last_seen_target_pos, true, {1, 1, 1});
    // c, b in that order; a absent: dropped.
    t.reorder({c, b});
    EXPECT_EQ(t.handles(), (std::vector<int64_t>{c, b}));
    EXPECT_EQ(t.size(), 2u);
    EXPECT_EQ(t.find(a), nullptr);
    EXPECT_EQ(t.get_f(b, TorpField::_age), 1.5);
    EXPECT_EQ(t.find(b)->xform_index, 2);
    EXPECT_EQ(*t.get_v(c, TorpField::_velocity), (Vec3{7, 8, 9}));
    // New rows append after a reorder; handles are still never reused.
    int64_t d = t.add(4, 0);
    EXPECT_GT(d, c);
    t.reorder({d, c, b});
    EXPECT_EQ(t.handles(), (std::vector<int64_t>{d, c, b}));
    // A stale or repeated handle throws and changes nothing.
    EXPECT_THROW(t.reorder({a, b}), std::invalid_argument);
    EXPECT_THROW(t.reorder({b, b}), std::invalid_argument);
    EXPECT_EQ(t.handles(), (std::vector<int64_t>{d, c, b}));
    // Reorder compacts tombstones away: a drop then reorder keeps order.
    EXPECT_TRUE(t.drop(c));
    t.reorder({b, d});
    EXPECT_EQ(t.handles(), (std::vector<int64_t>{b, d}));
    EXPECT_EQ(t.rows().size(), 2u);
    t.reorder({});
    EXPECT_EQ(t.size(), 0u);
}

TEST(MirrorK3, PyIdAndTorpedoRefs) {
    Fixture f;
    int64_t o = f.m.register_row(Kind::Object, 1, 2, 3, 0xFFFF000012345678ull);
    EXPECT_EQ(f.m.object(o)->py_id, 0xFFFF000012345678ull);
    int64_t s = f.m.register_row(Kind::Set);
    int64_t sub = f.m.register_row(Kind::Subsystem);
    TorpedoTable& tt = f.m.torpedoes();
    int64_t h = tt.add(9, 1);
    f.m.set_torpedo_ref(h, TorpField::_target_ship, o);
    f.m.set_torpedo_ref(h, TorpField::_containing_set, s);
    f.m.set_torpedo_mount(h, true, o, sub, {1, 2, 3});
    EXPECT_EQ(f.m.torpedo_ref(*tt.find(h), TorpField::_target_ship), o);
    EXPECT_EQ(f.m.torpedo_ref(*tt.find(h), TorpField::_mount_key), sub);
    EXPECT_EQ(f.m.torpedo_mount_target(*tt.find(h)), o);
    EXPECT_TRUE(tt.find(h)->mount_attributed);
    // The key's target is an Object, its mount a Subsystem.
    EXPECT_THROW(f.m.set_torpedo_mount(h, true, s, sub, {1, 2, 3}),
                 std::invalid_argument);
    EXPECT_THROW(f.m.set_torpedo_mount(h, true, o, s, {1, 2, 3}),
                 std::invalid_argument);
    // Kinds are checked: a Set is not a target, an Object is not a set.
    EXPECT_THROW(f.m.set_torpedo_ref(h, TorpField::_target_ship, s),
                 std::invalid_argument);
    EXPECT_THROW(f.m.set_torpedo_ref(h, TorpField::_containing_set, o),
                 std::invalid_argument);
    f.m.set_torpedo_ref(h, TorpField::_source_ship, kRefUnrepresentable);
    EXPECT_EQ(f.m.torpedo_ref(*tt.find(h), TorpField::_source_ship),
              kRefUnrepresentable);
    // A ref to a since-freed row reads UNREPRESENTABLE, never none: the
    // torpedo holds its referents strongly, so a dead handle means the row
    // was dropped (the object took the Python path), not that it is gone.
    f.m.unregister_row(o);
    EXPECT_EQ(f.m.torpedo_ref(*tt.find(h), TorpField::_target_ship),
              kRefUnrepresentable);
    EXPECT_EQ(f.m.torpedo_mount_target(*tt.find(h)), kRefUnrepresentable);
    f.m.set_torpedo_ref(h, TorpField::_target_ship, -1);
    EXPECT_EQ(f.m.torpedo_ref(*tt.find(h), TorpField::_target_ship), -1);
    // The globals carry the lead term; clear() empties the table.
    f.m.set_global_f(Global::LEAD_ACCEL_K, 0.5);
    EXPECT_EQ(f.m.globals().LEAD_ACCEL_K, 0.5);
    f.m.clear();
    EXPECT_EQ(tt.size(), 0u);
}

// Posed parts (native-combat posed parts, Task 1): the per-ship pose table
// and mount order, the per-subsystem part slot, and the global part-map
// generation. Storage only; no kernel reads them yet.
TEST(MirrorPosedParts, DefaultsReadUnresolved) {
    Fixture f;
    int64_t o = f.m.register_row(Kind::Object);
    int64_t s = f.m.register_row(Kind::Subsystem);
    EXPECT_TRUE(f.m.object(o)->part_poses.empty());
    EXPECT_TRUE(f.m.object(o)->mount_order.empty());
    EXPECT_EQ(f.m.subsystem(s)->part_slot, -1);
    EXPECT_EQ(f.m.subsystem(s)->part_gen, 0u);
    // The global starts at 1, so a never-resolved slot (gen 0) is stale.
    EXPECT_EQ(f.m.part_gen(), 1u);
}

TEST(MirrorPosedParts, StoresPoseTableSlotAndMountOrder) {
    Fixture f;
    int64_t o = f.m.register_row(Kind::Object);
    int64_t s1 = f.m.register_row(Kind::Subsystem);
    int64_t s2 = f.m.register_row(Kind::Subsystem);
    PartPose a{{1, 0, 0, 0, 1, 0, 0, 0, 1}, {0, 0, 0}, true, false};
    PartPose b{{0, -1, 0, 1, 0, 0, 0, 0, 1}, {0.5, -0.0, 2.0}, false, true};
    uint64_t e0 = f.m.epoch();
    f.m.set_part_poses(o, {a, b});
    EXPECT_GT(f.m.epoch(), e0);
    const auto& t = f.m.object(o)->part_poses;
    ASSERT_EQ(t.size(), 2u);
    EXPECT_EQ(t[1].r[1], -1.0);
    EXPECT_EQ(t[1].t[0], 0.5);
    EXPECT_TRUE(std::signbit(t[1].t[1]));
    EXPECT_TRUE(t[0].identity);
    EXPECT_FALSE(t[0].detached);
    EXPECT_FALSE(t[1].identity);
    EXPECT_TRUE(t[1].detached);
    f.m.set_part_slot(s1, 1, 7);
    EXPECT_EQ(f.m.subsystem(s1)->part_slot, 1);
    EXPECT_EQ(f.m.subsystem(s1)->part_gen, 7u);
    f.m.set_mount_order(o, {s2, kRefUnrepresentable, s1});
    EXPECT_EQ(f.m.object(o)->mount_order,
              (std::vector<int64_t>{s2, kRefUnrepresentable, s1}));
    f.m.set_part_gen(9);
    EXPECT_EQ(f.m.part_gen(), 9u);
}

TEST(MirrorPosedParts, RejectsBadHandlesAndEntries) {
    Fixture f;
    int64_t o = f.m.register_row(Kind::Object);
    int64_t s = f.m.register_row(Kind::Subsystem);
    // Wrong row kinds.
    EXPECT_THROW(f.m.set_part_poses(s, {}), std::invalid_argument);
    EXPECT_THROW(f.m.set_part_slot(o, 0, 1), std::invalid_argument);
    EXPECT_THROW(f.m.set_mount_order(s, {}), std::invalid_argument);
    // A mount-order entry must be a Subsystem handle or -2.
    EXPECT_THROW(f.m.set_mount_order(o, {o}), std::invalid_argument);
    EXPECT_THROW(f.m.set_mount_order(o, {-1}), std::invalid_argument);
    // A slot below -1 is not an index.
    EXPECT_THROW(f.m.set_part_slot(s, -2, 1), std::invalid_argument);
    f.m.unregister_row(s);
    EXPECT_THROW(f.m.set_part_slot(s, 0, 1), std::invalid_argument);
}

TEST(MirrorPosedParts, ClearResetsRowsAndGeneration) {
    Fixture f;
    int64_t o = f.m.register_row(Kind::Object);
    f.m.set_part_poses(o, {PartPose{}});
    f.m.set_part_gen(42);
    f.m.clear();
    EXPECT_EQ(f.m.part_gen(), 1u);
    int64_t o2 = f.m.register_row(Kind::Object);
    EXPECT_TRUE(f.m.object(o2)->part_poses.empty());
}

// ── K0: the charging kernel's inputs (native weapon state, Task 3) ──────────

namespace {

bool same_bits(const std::vector<double>& a, const std::vector<double>& b) {
    if (a.size() != b.size()) return false;
    return a.empty() ||
           std::memcmp(a.data(), b.data(), a.size() * sizeof(double)) == 0;
}

}  // namespace

TEST(MirrorTest, FloatListRoundTrip) {
    Fixture f;
    int64_t s = f.m.register_row(Kind::Subsystem);
    EXPECT_EQ(field_type(Field::_reload_timers), FieldType::FloatList);
    EXPECT_EQ(field_type(Field::_reload_advanced_at), FieldType::FloatList);
    EXPECT_EQ(field_kind(Field::_reload_timers), Kind::Subsystem);
    EXPECT_STREQ(field_name(Field::_reload_timers), "_reload_timers");
    EXPECT_STREQ(field_name(Field::_reload_advanced_at), "_reload_advanced_at");
    EXPECT_TRUE(f.m.get_floats(s, Field::_reload_timers).empty());

    // Every bit survives: -0.0, a NaN payload, the loaded sentinel.
    const std::vector<double> timers{-1.0, 0.0, -0.0, std::nan("7"), 12.5};
    uint64_t e = f.m.epoch();
    f.m.set_floats(s, Field::_reload_timers, timers);
    EXPECT_GT(f.m.epoch(), e);
    EXPECT_TRUE(same_bits(f.m.get_floats(s, Field::_reload_timers), timers));
    EXPECT_TRUE(same_bits(f.m.subsystem(s)->tube()._reload_timers, timers));

    // The two lists are independent fields.
    f.m.set_floats(s, Field::_reload_advanced_at, {3.0, -0.0});
    EXPECT_TRUE(same_bits(f.m.get_floats(s, Field::_reload_advanced_at),
                          {3.0, -0.0}));
    EXPECT_TRUE(same_bits(f.m.get_floats(s, Field::_reload_timers), timers));
    f.m.set_floats(s, Field::_reload_timers, {});
    EXPECT_TRUE(f.m.get_floats(s, Field::_reload_timers).empty());

    // Typed: a list setter on a scalar field, a scalar setter on a list
    // field, a list field on another kind's row and a stale handle all throw.
    EXPECT_THROW(f.m.set_floats(s, Field::_condition, {1.0}),
                 std::invalid_argument);
    EXPECT_THROW(f.m.get_floats(s, Field::_condition), std::invalid_argument);
    EXPECT_THROW(f.m.set_f(s, Field::_reload_timers, 1.0),
                 std::invalid_argument);
    int64_t o = f.m.register_row(Kind::Object);
    EXPECT_THROW(f.m.set_floats(o, Field::_reload_timers, {1.0}),
                 std::invalid_argument);
    int64_t gone = f.m.register_row(Kind::Subsystem);
    f.m.unregister_row(gone);
    EXPECT_THROW(f.m.set_floats(gone, Field::_reload_timers, {1.0}),
                 std::invalid_argument);
    EXPECT_THROW(f.m.get_floats(gone, Field::_reload_timers),
                 std::invalid_argument);

    // A cleared (or reused) row reads empty again.
    f.m.set_floats(s, Field::_reload_timers, timers);
    f.m.clear();
    int64_t s2 = f.m.register_row(Kind::Subsystem);
    EXPECT_TRUE(f.m.get_floats(s2, Field::_reload_timers).empty());
}

TEST(MirrorTest, ChargingScalarInputs) {
    Fixture f;
    // One row per kind (C runtime phase 2 Task 11): a pulse cannon (an
    // energy field first, then a pulse field widens its record, keeping
    // it), a tube, a phaser system.
    int64_t s = f.m.register_row(Kind::Subsystem);
    int64_t t = f.m.register_row(Kind::Subsystem);
    int64_t p = f.m.register_row(Kind::Subsystem);
    f.m.set_f(s, Field::_recharge_rate, 0.3);
    f.m.set_f(t, Field::_reload_delay, -0.0);
    f.m.set_i(s, Field::_watch_checks, 2);
    f.m.set_i(p, Field::_power_level, 1);
    const SubsystemRow* r = f.m.subsystem(s);
    EXPECT_EQ(r->kind(), SubsystemKind::PulseWeapon);
    EXPECT_EQ(r->energy()._recharge_rate, 0.3);
    EXPECT_TRUE(std::signbit(f.m.subsystem(t)->tube()._reload_delay));
    EXPECT_EQ(r->pulse()._watch_checks, 2);
    EXPECT_EQ(f.m.subsystem(p)->phaser_system()._power_level, 1);
    EXPECT_EQ(f.m.get_i(p, Field::_power_level), 1);
    EXPECT_THROW(f.m.set_i(t, Field::_power_level, 1), std::invalid_argument);
    EXPECT_THROW(f.m.set_f(s, Field::_reload_delay, 1.0), std::invalid_argument);
    EXPECT_EQ(f.m.get_f(s, Field::_recharge_rate), 0.3);
    EXPECT_THROW(f.m.set_i(s, Field::_recharge_rate, 1), std::invalid_argument);
    EXPECT_THROW(f.m.set_f(s, Field::_watch_checks, 1.0),
                 std::invalid_argument);
}

TEST(MirrorTest, PhaserDischargeTableGlobals) {
    Fixture f;
    f.m.set_global_f(Global::PHASER_DISCHARGE_0, 0.35);
    f.m.set_global_f(Global::PHASER_DISCHARGE_1, 1.0);
    f.m.set_global_f(Global::PHASER_DISCHARGE_2, 1.0);
    f.m.set_global_i(Global::PHASER_DISCHARGE_LEN, 3);
    EXPECT_EQ(f.m.globals().PHASER_DISCHARGE_0, 0.35);
    EXPECT_EQ(f.m.globals().PHASER_DISCHARGE_LEN, 3);
    EXPECT_EQ(global_by_name("PHASER_DISCHARGE_2"), Global::PHASER_DISCHARGE_2);
    EXPECT_TRUE(global_is_int(Global::PHASER_DISCHARGE_LEN));
    EXPECT_FALSE(global_is_int(Global::PHASER_DISCHARGE_1));
    EXPECT_THROW(f.m.set_global_f(Global::PHASER_DISCHARGE_LEN, 3.0),
                 std::invalid_argument);
}

TEST(MirrorTest, FloatListElementInPlace) {
    Fixture f;
    int64_t s = f.m.register_row(Kind::Subsystem);
    f.m.set_floats(s, Field::_reload_timers, {-1.0, 2.0, 3.0});
    const double* data = f.m.subsystem(s)->tube()._reload_timers.data();
    uint64_t e = f.m.epoch();
    f.m.set_float_at(s, Field::_reload_timers, 1, -0.0);
    EXPECT_GT(f.m.epoch(), e);
    EXPECT_TRUE(same_bits(f.m.get_floats(s, Field::_reload_timers),
                          {-1.0, -0.0, 3.0}));
    // In place: the list is not reallocated.
    EXPECT_EQ(f.m.subsystem(s)->tube()._reload_timers.data(), data);
    // Out of range, the wrong field type, the wrong row, a stale handle.
    EXPECT_THROW(f.m.set_float_at(s, Field::_reload_timers, 3, 1.0),
                 std::out_of_range);
    EXPECT_THROW(f.m.set_float_at(s, Field::_condition, 0, 1.0),
                 std::invalid_argument);
    int64_t o = f.m.register_row(Kind::Object);
    EXPECT_THROW(f.m.set_float_at(o, Field::_reload_timers, 0, 1.0),
                 std::invalid_argument);
    f.m.unregister_row(s);
    EXPECT_THROW(f.m.set_float_at(s, Field::_reload_timers, 0, 1.0),
                 std::invalid_argument);
}

// PhysicsObjectClass._angular_space is row-owned (Stage 4d Task 4): any
// int round-trips exactly, any set_i of it marks it present, and clearing
// the presence flag (Python's `del`) leaves the value to its writer.
TEST(Mirror, AngularSpacePresence) {
    Fixture f;
    int64_t o = f.m.register_row(Kind::Object);
    const ObjectRow* r = f.m.object(o);
    for (int64_t v : {int64_t{5}, int64_t{-3}, INT64_MAX, int64_t{1}}) {
        f.m.set_i(o, Field::_angular_space_set, 0);
        f.m.set_i(o, Field::_angular_space, v);
        EXPECT_EQ(r->_angular_space, v);
        EXPECT_EQ(r->_angular_space_set, 1);
    }
    f.m.set_i(o, Field::_angular_space_set, 0);
    EXPECT_EQ(r->_angular_space_set, 0);
    EXPECT_EQ(r->_angular_space, 1);
    EXPECT_STREQ(field_name(Field::_angular_space_set), "_angular_space_set");
    EXPECT_EQ(field_kind(Field::_angular_space_set), Kind::Object);
}

// Kernel M's inputs (native motion phase 2, Task 2): every field round-trips
// through its typed setter into the row the kernel reads, with its default
// before any push.
TEST(Mirror, MotionFieldsRoundTrip) {
    Fixture f;
    int64_t o = f.m.register_row(Kind::Object);
    int64_t s = f.m.register_row(Kind::Subsystem);
    const ObjectRow* r = f.m.object(o);
    // Defaults: _angular_space is DIRECTION_WORLD_SPACE (getattr's default),
    // the vectors are unset, the setpoint empty, the ref none.
    EXPECT_EQ(r->_angular_space, 1);
    EXPECT_EQ(r->_angular_space_set, 0);  // absent (Stage 4d Task 4)
    EXPECT_EQ(r->_current_angular_velocity_state, 0);
    EXPECT_TRUE(r->_speed_setpoint.empty());
    EXPECT_EQ(f.m.get_ref(o, Field::_impulse_engine_subsystem), -1);

    f.m.set_f(o, Field::_current_speed, -0.0);
    f.m.set_fv(o, Field::_current_angular_velocity, {0.1, -0.2, 0.3});
    f.m.set_fv(o, Field::_target_angular_velocity_setpoint, {1.0, 2.0, 3.0});
    f.m.set_fv(o, Field::_drift_velocity, {4.0, 5.0, 6.0});
    f.m.set_fv(o, Field::_angular_velocity, {7.0, 8.0, 9.0});
    const std::vector<double> sp{3.5, 0.25, 1.0, -0.5, 1.0};
    f.m.set_floats(o, Field::_speed_setpoint, sp);
    f.m.set_i(o, Field::_angular_space, 0);
    f.m.set_i(o, Field::_static, 1);
    f.m.set_i(o, Field::_stationary, 1);
    f.m.set_i(o, Field::_insystem_warp_transit, 1);
    f.m.set_ref(o, Field::_impulse_engine_subsystem, s);
    EXPECT_TRUE(std::signbit(r->_current_speed));
    EXPECT_EQ(r->_current_angular_velocity, (Vec3{0.1, -0.2, 0.3}));
    EXPECT_EQ(r->_current_angular_velocity_state, 1);
    EXPECT_EQ(r->_target_angular_velocity_setpoint, (Vec3{1.0, 2.0, 3.0}));
    EXPECT_EQ(r->_target_angular_velocity_setpoint_state, 1);
    EXPECT_EQ(r->_drift_velocity, (Vec3{4.0, 5.0, 6.0}));
    EXPECT_EQ(r->_drift_velocity_state, 1);
    EXPECT_EQ(r->_angular_velocity, (Vec3{7.0, 8.0, 9.0}));
    EXPECT_EQ(r->_angular_velocity_state, 1);
    EXPECT_TRUE(same_bits(r->_speed_setpoint, sp));
    EXPECT_TRUE(same_bits(f.m.get_floats(o, Field::_speed_setpoint), sp));
    EXPECT_EQ(r->_angular_space, 0);
    EXPECT_EQ(r->_angular_space_set, 1);  // any set_i is a write
    EXPECT_EQ(r->_static, 1);
    EXPECT_EQ(r->_stationary, 1);
    EXPECT_EQ(r->_insystem_warp_transit, 1);
    EXPECT_EQ(r->_impulse_engine_subsystem, s);
    EXPECT_EQ(f.m.get_ref(o, Field::_impulse_engine_subsystem), s);
    // The ref checks its target kind and reads a freed IES as none.
    EXPECT_THROW(f.m.set_ref(o, Field::_impulse_engine_subsystem, o),
                 std::invalid_argument);
    f.m.unregister_row(s);
    EXPECT_EQ(f.m.get_ref(o, Field::_impulse_engine_subsystem), -1);

    int64_t ies = f.m.register_row(Kind::Subsystem);
    f.m.set_f(ies, Field::_power_percentage_wanted, 1.25);
    f.m.set_f(ies, Field::_max_speed, 6.3);
    f.m.set_f(ies, Field::_max_accel, 1.7);
    f.m.set_f(ies, Field::_max_angular_velocity, 0.31);
    f.m.set_f(ies, Field::_max_angular_accel, 0.11);
    const SubsystemRow* q = f.m.subsystem(ies);
    EXPECT_EQ(q->powered()._power_percentage_wanted, 1.25);
    EXPECT_EQ(q->impulse()._max_speed, 6.3);
    EXPECT_EQ(q->impulse()._max_accel, 1.7);
    EXPECT_EQ(q->impulse()._max_angular_velocity, 0.31);
    EXPECT_EQ(q->impulse()._max_angular_accel, 0.11);

    // Typed and kinded: an Object field on a Subsystem row, a scalar setter
    // on the setpoint list, and the other way round, all throw.
    EXPECT_THROW(f.m.set_f(ies, Field::_current_speed, 1.0),
                 std::invalid_argument);
    EXPECT_THROW(f.m.set_f(o, Field::_max_speed, 1.0), std::invalid_argument);
    EXPECT_THROW(f.m.set_f(o, Field::_speed_setpoint, 1.0),
                 std::invalid_argument);
    EXPECT_THROW(f.m.set_floats(o, Field::_current_speed, {1.0}),
                 std::invalid_argument);
    EXPECT_STREQ(field_name(Field::_impulse_engine_subsystem),
                 "_impulse_engine_subsystem");
    EXPECT_EQ(field_kind(Field::_max_speed), Kind::Subsystem);
    EXPECT_EQ(field_type(Field::_speed_setpoint), FieldType::FloatList);
    EXPECT_EQ(field_type(Field::_drift_velocity), FieldType::Vec3);

    // A cleared row reads its defaults again.
    f.m.clear();
    int64_t o2 = f.m.register_row(Kind::Object);
    EXPECT_EQ(f.m.object(o2)->_angular_space, 1);
    EXPECT_EQ(f.m.object(o2)->_angular_space_set, 0);
    EXPECT_EQ(f.m.object(o2)->_static, 0);
    EXPECT_TRUE(f.m.object(o2)->_speed_setpoint.empty());
}

// A point-or-none vector: 0 doubles is None (state 0), 3 a TGPoint3 (1), 4
// a value the mirror cannot hold (2, the vector zero). get_fv reads back what
// was set; the state is read-only except through set_fv.
TEST(Mirror, PointOrNoneState) {
    Fixture f;
    int64_t o = f.m.register_row(Kind::Object);
    const ObjectRow* r = f.m.object(o);
    for (Field v : {Field::_current_angular_velocity, Field::_drift_velocity,
                    Field::_target_angular_velocity_setpoint,
                    Field::_angular_velocity}) {
        EXPECT_TRUE(f.m.get_fv(o, v).empty());
        f.m.set_fv(o, v, {1.0, -0.0, 2.0});
        EXPECT_TRUE(same_bits(f.m.get_fv(o, v), {1.0, -0.0, 2.0}));
        f.m.set_fv(o, v, {0.0, 0.0, 0.0, 0.0});
        EXPECT_EQ(f.m.get_fv(o, v), (std::vector<double>{0, 0, 0, 0}));
        f.m.set_fv(o, v, {});
        EXPECT_TRUE(f.m.get_fv(o, v).empty());
        EXPECT_THROW(f.m.set_fv(o, v, {1.0, 2.0}), std::invalid_argument);
    }
    f.m.set_fv(o, Field::_drift_velocity, {3.0, 4.0, 5.0});
    EXPECT_EQ(r->_drift_velocity_state, 1);
    EXPECT_EQ(f.m.get_i(o, Field::_drift_velocity_state), 1);
    f.m.set_fv(o, Field::_drift_velocity, {9.0, 9.0, 9.0, 9.0});
    EXPECT_EQ(r->_drift_velocity_state, 2);
    EXPECT_EQ(r->_drift_velocity, (Vec3{0, 0, 0}));
    f.m.set_fv(o, Field::_drift_velocity, {});
    EXPECT_EQ(r->_drift_velocity_state, 0);
    EXPECT_EQ(r->_drift_velocity, (Vec3{0, 0, 0}));
    // The other vectors are untouched by it.
    EXPECT_EQ(r->_angular_velocity_state, 0);
    // The state is written only with its vector.
    EXPECT_THROW(f.m.set_i(o, Field::_drift_velocity_state, 1),
                 std::invalid_argument);
    // A non-nullable vector still takes exactly 3 doubles.
    EXPECT_THROW(f.m.set_fv(o, Field::_velocity, {1.0, 2.0, 3.0, 4.0}),
                 std::invalid_argument);
    EXPECT_THROW(f.m.set_fv(o, Field::_velocity, {}), std::invalid_argument);
}

// _velocity keeps its Vec3 for every kernel; _velocity_state beside it is 0
// until a push, 1 after any 3-double set_fv (a TGPoint3 is what every
// native writer stores), and Python sets 2 for a non-TGPoint3 value.
TEST(Mirror, VelocityState) {
    Fixture f;
    int64_t o = f.m.register_row(Kind::Object, 3, 4, 77);
    EXPECT_EQ(f.m.get_i(o, Field::_velocity_state), 0);
    f.m.set_fv(o, Field::_velocity, {1.0, 2.0, 3.0});
    EXPECT_EQ(f.m.get_i(o, Field::_velocity_state), 1);
    f.m.set_i(o, Field::_velocity_state, 2);
    EXPECT_EQ(f.m.get_i(o, Field::_velocity_state), 2);
    EXPECT_EQ(f.m.get_fv(o, Field::_velocity),
              (std::vector<double>{1.0, 2.0, 3.0}));
    f.m.set_fv(o, Field::_velocity, {4.0, 5.0, 6.0});
    EXPECT_EQ(f.m.get_i(o, Field::_velocity_state), 1);
}

// Articulation inputs (native App layer Stage 3c, Task 11): the rig store by
// interned leaf, an Object row's leaf and severed parts, the player handle
// re-checked at read, and clear() forgetting all of it.
TEST(Mirror, ArticulationInputs) {
    Fixture f;
    EXPECT_EQ(art_state_by_name("cruise"), 0);
    EXPECT_EQ(art_state_by_name("warp"), 3);
    EXPECT_EQ(art_state_by_name("green"), -1);
    EXPECT_STREQ(art_state_name(2), "red");
    EXPECT_THROW(art_state_name(4), std::invalid_argument);

    EXPECT_EQ(f.m.rig("birdofprey"), nullptr);
    RigPart wing;
    wing.name = "left wing";
    wing.transition_seconds = 2.0;
    wing.poses[1].t[0] = 0.5;
    f.m.set_rig("birdofprey", {wing});
    const Rig* rig = f.m.rig("birdofprey");
    ASSERT_NE(rig, nullptr);
    ASSERT_EQ(rig->size(), 1u);
    EXPECT_EQ((*rig)[0].name, "left wing");
    EXPECT_EQ((*rig)[0].poses[1].t[0], 0.5);
    EXPECT_EQ((*rig)[0].poses[0].r[4], 1.0);  // unset: identity
    const int32_t id = f.m.leaf_id("birdofprey");
    EXPECT_EQ(f.m.rig(id), rig);
    EXPECT_EQ(*f.m.leaf_name(id), "birdofprey");
    EXPECT_EQ(f.m.leaf_name(id + 1), nullptr);
    f.m.set_rig("birdofprey", {});           // empty: no rig
    EXPECT_EQ(f.m.rig("birdofprey"), nullptr);

    int64_t o = f.m.register_row(Kind::Object, 3, 4, 77);
    EXPECT_EQ(f.m.object(o)->art_leaf, -1);
    const std::string leaf = "galaxy";
    f.m.set_art_leaf(o, &leaf);
    EXPECT_EQ(*f.m.leaf_name(f.m.object(o)->art_leaf), "galaxy");
    f.m.set_art_leaf(o, nullptr);
    EXPECT_EQ(f.m.object(o)->art_leaf, -1);
    f.m.set_art_detached(o, {"b", "a", "b"});
    EXPECT_EQ(f.m.object(o)->art_detached,
              (std::vector<std::string>{"a", "b"}));
    int64_t s = f.m.register_row(Kind::Subsystem);
    EXPECT_THROW(f.m.set_art_leaf(s, &leaf), std::invalid_argument);

    EXPECT_EQ(f.m.player(), -1);
    f.m.set_global_i(Global::player_handle, o);
    EXPECT_EQ(f.m.player(), o);
    f.m.unregister_row(o);
    EXPECT_EQ(f.m.player(), -1);             // a freed row is no player
    EXPECT_EQ(f.m.globals().art_dev_override, -1);

    f.m.set_rig("birdofprey", {wing});
    f.m.clear();
    EXPECT_EQ(f.m.rig("birdofprey"), nullptr);
    EXPECT_EQ(f.m.leaf_name(0), nullptr);
    EXPECT_EQ(f.m.globals().player_handle, -1);
}

// Native App layer Stage 5c Task 1 (spec R1, plan P4/P5; our design): AI
// nodes and conditions get rows of their own kinds. An AiNode row records
// its handler kind and stock-class bits (ain_kind / ain_isa); a Condition
// row has no field yet.
TEST(Mirror, AiNodeAndConditionRecordsRegisterFreeAndOutliveClear) {
    Fixture f;
    const int64_t n = f.m.register_row(Kind::AiNode);
    const int64_t c = f.m.register_row(Kind::Condition);
    EXPECT_EQ(Mirror::kind_of(n), Kind::AiNode);
    EXPECT_EQ(Mirror::kind_of(c), Kind::Condition);
    EXPECT_TRUE(f.m.valid(n));
    EXPECT_TRUE(f.m.valid(c));
    f.m.set_i(n, Field::ain_kind, 7);
    f.m.set_i(n, Field::ain_isa, (1 << 5) | (1 << 6));
    EXPECT_EQ(f.m.get_i(n, Field::ain_kind), 7);
    EXPECT_EQ(f.m.get_i(n, Field::ain_isa), (1 << 5) | (1 << 6));
    ASSERT_NE(f.m.ai_node(n), nullptr);
    EXPECT_EQ(f.m.ai_node(n)->ain_kind, 7);
    EXPECT_NE(f.m.condition(c), nullptr);
    // Each typed reader answers its own kind only.
    EXPECT_EQ(f.m.ai_node(c), nullptr);
    EXPECT_EQ(f.m.condition(n), nullptr);
    // An AiNode field is rejected on a Condition row, and on an Object row.
    const int64_t o = f.m.register_row(Kind::Object, -1, -1, 3);
    EXPECT_THROW(f.m.set_i(c, Field::ain_kind, 1), std::invalid_argument);
    EXPECT_THROW(f.m.set_i(o, Field::ain_kind, 1), std::invalid_argument);
    // Unregistered: the handle is stale at once.
    f.m.unregister_row(n);
    EXPECT_FALSE(f.m.valid(n));
    EXPECT_EQ(f.m.ai_node(n), nullptr);
    EXPECT_THROW(f.m.get_i(n, Field::ain_kind), std::invalid_argument);
    EXPECT_THROW(f.m.unregister_row(n), std::invalid_argument);
    const int64_t n2 = f.m.register_row(Kind::AiNode);   // reuses the index
    EXPECT_EQ(n2 & 0xFFFFFFFF, n & 0xFFFFFFFF);
    EXPECT_NE(n2, n);
    EXPECT_EQ(f.m.get_i(n2, Field::ain_kind), 0);       // a fresh row
    // clear() keeps both tables (C runtime phase 2 Task 17: an AI node's and
    // a condition's record is a native object its shadow owns, freed with
    // it, as a property template's: ClearKeepsPropertyRecords); the Object
    // row goes.
    f.m.set_i(n2, Field::ain_status, 2);
    f.m.clear();
    EXPECT_FALSE(f.m.valid(o));
    ASSERT_TRUE(f.m.valid(n2));
    EXPECT_TRUE(f.m.valid(c));
    EXPECT_EQ(f.m.ai_node(n2)->ain_status, 2);
    EXPECT_NE(f.m.condition(c), nullptr);
    f.m.unregister_row(n2);
    f.m.unregister_row(c);
    EXPECT_FALSE(f.m.valid(n2));
    EXPECT_EQ(f.m.ai_node_mut(n2), nullptr);
    EXPECT_EQ(f.m.condition_mut(c), nullptr);
}

// Stage 5c Task 2: an AiNode row owns the walk's scheduling scalars; each
// reads back what was written, the due time as a double, and none of them
// is on a Condition row.
TEST(Mirror, AiNodeOwnsTheSchedulingScalars) {
    Fixture f;
    const int64_t n = f.m.register_row(Kind::AiNode);
    const int64_t c = f.m.register_row(Kind::Condition);
    EXPECT_EQ(f.m.get_i(n, Field::ain_loops_remaining), 1);  // the default
    const Field ints[] = {Field::ain_status, Field::ain_has_focus,
                          Field::ain_got_focus_called, Field::ain_is_active_in_tree,
                          Field::ain_last_preprocess_status, Field::ain_current_index,
                          Field::ain_loops_remaining};
    // Every field written first, then every one read: each has its own slot.
    int64_t v = 2;
    for (Field fld : ints) {
        f.m.set_i(n, fld, v++);
        EXPECT_THROW(f.m.set_i(c, fld, v), std::invalid_argument);
    }
    v = 2;
    for (Field fld : ints) EXPECT_EQ(f.m.get_i(n, fld), v++);
    f.m.set_f(n, Field::ain_next_update_time, 1.5);
    EXPECT_EQ(f.m.get_f(n, Field::ain_next_update_time), 1.5);
    EXPECT_EQ(f.m.ai_node(n)->ain_next_update_time, 1.5);
    EXPECT_THROW(f.m.set_i(n, Field::ain_next_update_time, 1), std::invalid_argument);
}

// Stage 5c Task 3: the node's mirrored links and flags. Each reference
// field takes only a handle of its own target kind (or -1 / -2), each list
// field only handles of its entry kind (or -2); a reference to a since-freed
// row reads -1; a Condition row carries the status and its exact flag; an
// Object row carries the AI root.
TEST(Mirror, AiNodeMirrorsItsLinksAndFlags) {
    Fixture f;
    const int64_t n = f.m.register_row(Kind::AiNode);
    const int64_t child = f.m.register_row(Kind::AiNode);
    const int64_t c = f.m.register_row(Kind::Condition);
    const int64_t o = f.m.register_row(Kind::Object, -1, -1, 4);
    // The defaults an instance whose __init__ never ran reads.
    EXPECT_EQ(f.m.get_ref(n, Field::ain_ship), -1);
    EXPECT_EQ(f.m.get_ref(n, Field::ain_contained), -1);
    EXPECT_EQ(f.m.get_i(n, Field::ain_pre_method_id), -1);
    EXPECT_EQ(f.m.get_ref(o, Field::ai_root), -1);
    // References: target kinds.
    f.m.set_ref(n, Field::ain_ship, o);
    f.m.set_ref(n, Field::ain_contained, child);
    f.m.set_ref(n, Field::ain_current_child, kRefUnrepresentable);
    EXPECT_EQ(f.m.get_ref(n, Field::ain_ship), o);
    EXPECT_EQ(f.m.ai_node(n)->ain_contained, child);
    EXPECT_EQ(f.m.get_ref(n, Field::ain_current_child), kRefUnrepresentable);
    EXPECT_THROW(f.m.set_ref(n, Field::ain_ship, child), std::invalid_argument);
    EXPECT_THROW(f.m.set_ref(n, Field::ain_contained, o), std::invalid_argument);
    f.m.set_ref(o, Field::ai_root, n);
    EXPECT_EQ(f.m.object(o)->ai_root, n);
    EXPECT_THROW(f.m.set_ref(o, Field::ai_root, c), std::invalid_argument);
    // Lists: entry kinds; priorities are plain ints.
    f.m.set_ids(n, Field::ain_ais, {child, kRefUnrepresentable});
    f.m.set_ids(n, Field::ain_ais_priority, {3, 0});
    f.m.set_ids(n, Field::ain_conditions, {c});
    EXPECT_EQ(f.m.get_ids(n, Field::ain_ais),
              (std::vector<int64_t>{child, kRefUnrepresentable}));
    EXPECT_EQ(f.m.get_ids(n, Field::ain_ais_priority),
              (std::vector<int64_t>{3, 0}));
    EXPECT_EQ(f.m.ai_node(n)->ain_conditions, (std::vector<int64_t>{c}));
    EXPECT_THROW(f.m.set_ids(n, Field::ain_ais, {o}), std::invalid_argument);
    EXPECT_THROW(f.m.set_ids(n, Field::ain_ais, {-1}), std::invalid_argument);
    EXPECT_THROW(f.m.set_ids(n, Field::ain_conditions, {child}),
                 std::invalid_argument);
    // Scalars: each has its own slot.
    const Field ints[] = {Field::ain_interruptable, Field::ain_skip_dormant,
                          Field::ain_activated, Field::ain_activation_failed,
                          Field::ain_ais_version,
                          Field::ain_pre_inst_set, Field::ain_pre_inst_addr,
                          Field::ain_pre_inst_damage_event, Field::ain_pre_method_set,
                          Field::ain_pre_method_truth, Field::ain_pre_method_id,
                          Field::ain_eval_fn_set, Field::ain_eval_fn_addr};
    int64_t v = 11;
    for (Field fld : ints) {
        f.m.set_i(n, fld, v++);
        EXPECT_THROW(f.m.set_i(c, fld, v), std::invalid_argument);
    }
    v = 11;
    for (Field fld : ints) EXPECT_EQ(f.m.get_i(n, fld), v++);
    // The condition's status, not on a node.
    f.m.set_i(c, Field::cond_status, -3);
    EXPECT_EQ(f.m.condition(c)->cond_status, -3);
    EXPECT_THROW(f.m.set_i(n, Field::cond_status, 1), std::invalid_argument);
    // A reference to a freed row reads -1.
    f.m.unregister_row(child);
    EXPECT_EQ(f.m.get_ref(n, Field::ain_contained), -1);
}

// Stage 5c Task 4 (spec R8, R14): the EvalFunc memo, the arity cache and
// the SelectTarget latch are plain AiNode slots; the memo key is a list of
// any int64s (statuses, not handles).
TEST(Mirror, AiNodeHoldsItsMemosAndTheLatch) {
    Fixture f;
    const int64_t n = f.m.register_row(Kind::AiNode);
    const int64_t c = f.m.register_row(Kind::Condition);
    const AiNodeRow* r = f.m.ai_node(n);
    EXPECT_EQ(r->ain_memo_set, 0);
    EXPECT_EQ(r->ain_arity_set, 0);
    EXPECT_EQ(r->ain_select_latched, 0);
    EXPECT_TRUE(r->ain_memo_key.empty());
    f.m.set_ids(n, Field::ain_memo_key, {-1, -2, 7, INT64_MIN});
    EXPECT_EQ(f.m.get_ids(n, Field::ain_memo_key),
              (std::vector<int64_t>{-1, -2, 7, INT64_MIN}));
    EXPECT_THROW(f.m.set_ids(c, Field::ain_memo_key, {1}), std::invalid_argument);
    const Field ints[] = {Field::ain_memo_set,       Field::ain_memo_fn_addr,
                          Field::ain_memo_status,    Field::ain_arity_set,
                          Field::ain_arity_inst_addr, Field::ain_arity_method_id,
                          Field::ain_arity,          Field::ain_select_latched};
    int64_t v = 21;
    for (Field fld : ints) {
        f.m.set_i(n, fld, v++);
        EXPECT_THROW(f.m.set_i(c, fld, v), std::invalid_argument);
    }
    v = 21;
    for (Field fld : ints) EXPECT_EQ(f.m.get_i(n, fld), v++);
    r = f.m.ai_node(n);
    EXPECT_EQ(r->ain_memo_fn_addr, 22);
    EXPECT_EQ(r->ain_select_latched, 28);
}

// Stage 5c Task 8 (spec R10): a root's two lists are AiNode handle lists
// with a set flag each (0 until first written).
TEST(Mirror, AiNodeHoldsARootsLists) {
    Fixture f;
    const int64_t n = f.m.register_row(Kind::AiNode);
    const int64_t child = f.m.register_row(Kind::AiNode);
    const int64_t c = f.m.register_row(Kind::Condition);
    const AiNodeRow* r = f.m.ai_node(n);
    EXPECT_EQ(r->ain_focused_set, 0);
    EXPECT_EQ(r->ain_active_set, 0);
    EXPECT_TRUE(r->ain_focused.empty() && r->ain_active.empty());
    f.m.set_ids(n, Field::ain_focused, {child});
    f.m.set_i(n, Field::ain_focused_set, 1);
    f.m.set_ids(n, Field::ain_active, {n, child});
    f.m.set_i(n, Field::ain_active_set, 1);
    r = f.m.ai_node(n);
    EXPECT_EQ(r->ain_focused, std::vector<int64_t>{child});
    EXPECT_EQ(r->ain_active, (std::vector<int64_t>{n, child}));
    EXPECT_EQ(f.m.get_i(n, Field::ain_active_set), 1);
    // Members are AiNode handles only.
    EXPECT_THROW(f.m.set_ids(n, Field::ain_active, {c}), std::invalid_argument);
    EXPECT_THROW(f.m.set_ids(c, Field::ain_focused, {child}), std::invalid_argument);
}

// THE HANDLE LAYOUT (C runtime phase 2 Task 5; mirror.h): the kind is 7
// bits at 56 (bit 63 the sign), the generation 24 bits at 32. Condition, 7,
// keeps its handles positive and decodable; Torpedo and Chunk are named but
// have no table, so they are refused.
TEST(Mirror, HandleLayoutHasRoomForNewKinds) {
    Fixture f;
    static_assert(static_cast<int>(Kind::Condition) == 7);
    static_assert(static_cast<int>(Kind::Torpedo) == 8);
    static_assert(static_cast<int>(Kind::Chunk) == 9);
    static_assert(kHandleKindShift == 56);
    static_assert(static_cast<int>(Kind::kCount) <= kHandleKindLimit);
    static_assert(kHandleKindLimit >= 16);
    const int64_t c = f.m.register_row(Kind::Condition);
    EXPECT_GT(c, 0);
    EXPECT_EQ(c >> 56, 7);
    EXPECT_EQ(handle_kind(c), 7);
    EXPECT_TRUE(handle_is_kind(c, 7));
    EXPECT_FALSE(handle_is_kind(-1, 0x7F));
    EXPECT_EQ(Mirror::kind_of(c), Kind::Condition);
    EXPECT_THROW(f.m.register_row(Kind::Torpedo), std::invalid_argument);
    EXPECT_THROW(f.m.register_row(Kind::Chunk), std::invalid_argument);
    // A handle of a table-less kind is no row, and decodes as a bad kind.
    const int64_t torp = static_cast<int64_t>(Kind::Torpedo) << kHandleKindShift;
    EXPECT_FALSE(f.m.valid(torp));
    EXPECT_THROW(Mirror::kind_of(torp), std::invalid_argument);
}

// Stage 9+10 Task A1 (spec 2026-11-19-native-app-stage9-10 §4.2 A1): the
// Object row's presentation fields, their names, types and defaults (-1 no
// instance, 0 not deleted, 0 not eligible), and that each is a plain
// writable int on an Object row only.
TEST(Mirror, ObjectRowPresentationFields) {
    Fixture f;
    const Field fields[] = {Field::obj_iid, Field::obj_deleted,
                            Field::obj_eligible};
    const char* names[] = {"obj_iid", "obj_deleted", "obj_eligible"};
    for (int i = 0; i < 3; ++i) {
        EXPECT_STREQ(field_name(fields[i]), names[i]);
        EXPECT_EQ(field_kind(fields[i]), Kind::Object);
        EXPECT_EQ(field_type(fields[i]), FieldType::I);
    }
    const int64_t o = f.m.register_row(Kind::Object);
    EXPECT_EQ(f.m.get_i(o, Field::obj_iid), -1);
    EXPECT_EQ(f.m.get_i(o, Field::obj_deleted), 0);
    EXPECT_EQ(f.m.get_i(o, Field::obj_eligible), 0);
    const int64_t packed = (int64_t{7} << 32) | 3;
    f.m.set_i(o, Field::obj_iid, packed);
    f.m.set_i(o, Field::obj_deleted, 1);
    f.m.set_i(o, Field::obj_eligible, 1);
    EXPECT_EQ(f.m.get_i(o, Field::obj_iid), packed);
    EXPECT_EQ(f.m.get_i(o, Field::obj_deleted), 1);
    EXPECT_EQ(f.m.get_i(o, Field::obj_eligible), 1);
    const int64_t s = f.m.register_row(Kind::Subsystem);
    EXPECT_THROW(f.m.set_i(s, Field::obj_iid, 1), std::invalid_argument);
    // A freed row's slot comes back with the defaults.
    f.m.unregister_row(o);
    const int64_t o2 = f.m.register_row(Kind::Object);
    EXPECT_EQ(f.m.get_i(o2, Field::obj_iid), -1);
    EXPECT_EQ(f.m.get_i(o2, Field::obj_deleted), 0);
    EXPECT_EQ(f.m.get_i(o2, Field::obj_eligible), 0);
}

// Stage 9+10 Task A2 (spec 2026-11-19-native-app-stage9-10 §4.2 A2): the
// AiNode and Condition fields the AI edges read, their names, kinds, types
// and defaults (a hook 2: not decided, ask Python; every flag 0, NONE;
// nothing set), each a plain writable int on its own kind only, and a freed
// slot coming back with the defaults.
TEST(Mirror, AiAndConditionEdgeFields) {
    Fixture f;
    struct Spec {
        Field field;
        const char* name;
        Kind kind;
        int64_t initial;
    };
    const Spec specs[] = {
        {Field::ain_hook, "ain_hook", Kind::AiNode, 2},
        {Field::ain_script_inst_set, "ain_script_inst_set", Kind::AiNode, 0},
        {Field::ain_script_inst_addr, "ain_script_inst_addr", Kind::AiNode, 0},
        {Field::ain_focus_got, "ain_focus_got", Kind::AiNode, 0},
        {Field::ain_focus_lost, "ain_focus_lost", Kind::AiNode, 0},
        {Field::ain_done_fired, "ain_done_fired", Kind::AiNode, 0},
        {Field::ain_done_fired_set, "ain_done_fired_set", Kind::AiNode, 0},
        {Field::ain_memo_verdict_fn_addr, "ain_memo_verdict_fn_addr", Kind::AiNode, 0},
        {Field::ain_memo_verdict, "ain_memo_verdict", Kind::AiNode, 0},
        {Field::cond_hook, "cond_hook", Kind::Condition, 2},
        {Field::cond_active, "cond_active", Kind::Condition, 0},
        {Field::cond_inst_set, "cond_inst_set", Kind::Condition, 0},
        {Field::cond_inst_addr, "cond_inst_addr", Kind::Condition, 0},
        {Field::cond_inst_activate, "cond_inst_activate", Kind::Condition, 0},
        {Field::cond_inst_deactivate, "cond_inst_deactivate", Kind::Condition, 0},
    };
    int64_t n = f.m.register_row(Kind::AiNode);
    int64_t c = f.m.register_row(Kind::Condition);
    int64_t v = 101;
    for (const Spec& s : specs) {
        EXPECT_STREQ(field_name(s.field), s.name);
        EXPECT_EQ(field_kind(s.field), s.kind);
        EXPECT_EQ(field_type(s.field), FieldType::I);
        const int64_t own = s.kind == Kind::AiNode ? n : c;
        const int64_t other = s.kind == Kind::AiNode ? c : n;
        EXPECT_EQ(f.m.get_i(own, s.field), s.initial) << s.name;
        f.m.set_i(own, s.field, v);
        EXPECT_EQ(f.m.get_i(own, s.field), v) << s.name;
        EXPECT_THROW(f.m.set_i(other, s.field, 1), std::invalid_argument) << s.name;
        ++v;
    }
    f.m.unregister_row(n);
    f.m.unregister_row(c);
    n = f.m.register_row(Kind::AiNode);
    c = f.m.register_row(Kind::Condition);
    for (const Spec& s : specs) {
        const int64_t own = s.kind == Kind::AiNode ? n : c;
        EXPECT_EQ(f.m.get_i(own, s.field), s.initial) << s.name;
    }
}

// Native App layer Stage 9+10 Task B3 (spec §5.2 B-memo; our design): the
// EvalFunc memo verdict is stored by the function's address, for the node's
// own kept EvalFunc only. A write of ain_eval_fn_addr (the EvalFunc
// rebound) to another address drops it (address and verdict), since the
// old function may then die and its address be reused; the same address
// (the same function written again) keeps it.
TEST(Mirror, RebindingTheEvalFuncDropsTheVerdict) {
    Fixture f;
    const int64_t n = f.m.register_row(Kind::AiNode);
    const AiNodeRow* r = f.m.ai_node(n);
    f.m.set_i(n, Field::ain_eval_fn_addr, 4096);
    f.m.set_i(n, Field::ain_memo_verdict_fn_addr, 4096);
    f.m.set_i(n, Field::ain_memo_verdict, 1);
    f.m.set_i(n, Field::ain_eval_fn_addr, 4096);       // the same function
    EXPECT_EQ(r->ain_memo_verdict_fn_addr, 4096);
    EXPECT_EQ(r->ain_memo_verdict, 1);
    f.m.set_i(n, Field::ain_eval_fn_addr, 8192);       // another one
    EXPECT_EQ(r->ain_memo_verdict_fn_addr, 0);
    EXPECT_EQ(r->ain_memo_verdict, 0);
    f.m.set_i(n, Field::ain_eval_fn_addr, 4096);       // a reused address
    EXPECT_EQ(r->ain_memo_verdict_fn_addr, 0);
    // None (address 0) drops it too.
    f.m.set_i(n, Field::ain_memo_verdict_fn_addr, 4096);
    f.m.set_i(n, Field::ain_memo_verdict, 0);
    f.m.set_i(n, Field::ain_eval_fn_addr, 0);
    EXPECT_EQ(r->ain_memo_verdict_fn_addr, 0);
    EXPECT_EQ(f.m.get_i(n, Field::ain_eval_fn_addr), 0);
}
