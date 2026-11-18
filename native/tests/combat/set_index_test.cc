// SetIndex (set_index.h): dict slot order, multiplicity, LEAVING, counts.
#include <gtest/gtest.h>

#include <algorithm>
#include <vector>

#include "dauntless/combat/set_index.h"

using namespace dauntless::combat;
using Keys = std::vector<IndexKey>;

namespace {
constexpr IndexKey S = 1000, S2 = 1001, CLS = 2000;
constexpr IndexKey A = 1, B = 2, C = 3, D = 4, T = 5;

SetIndex with_bucket() {
    SetIndex ix;
    ix.create_bucket(S, CLS, [](IndexKey) { return true; });
    return ix;
}
void put(SetIndex& ix, IndexKey set, const char* id, IndexKey o, bool ship = false,
         int64_t tgt = kNoTarget) {
    ix.add(set, id, o, ship, tgt);
    ix.set_bucket_membership(set, CLS, o, true);
}
}  // namespace

TEST(SetIndex, BucketFollowsDictOrder) {
    SetIndex ix = with_bucket();
    put(ix, S, "a", A);
    put(ix, S, "b", B);
    put(ix, S, "c", C);
    auto r = ix.add(S, "b", D, false, kNoTarget);
    ix.set_bucket_membership(S, CLS, D, true);
    ASSERT_TRUE(r.has_value());
    EXPECT_EQ(*r, B);
    EXPECT_EQ(ix.bucket(S, CLS), (Keys{A, D, C}));
    EXPECT_EQ(ix.remove(S, "a"), A);
    put(ix, S, "a", A);
    EXPECT_EQ(ix.bucket(S, CLS), (Keys{D, C, A}));
}

TEST(SetIndex, LeavingEntryStaysInBucketsAndCountsButNotTheContactView) {
    SetIndex ix = with_bucket();
    put(ix, S, "s", A, true, T);
    ix.mark_leaving(S, "s");
    EXPECT_EQ(ix.bucket(S, CLS), (Keys{A}));
    EXPECT_EQ(ix.targeted_by(S, T), 1);
    EXPECT_TRUE(ix.distinct_live(S, CLS).empty());
    EXPECT_TRUE(ix.sets_holding(A).empty());
    ix.mark_leaving(S, "nope");
    ix.remove(S, "s");
    EXPECT_TRUE(ix.bucket(S, CLS).empty());
    EXPECT_EQ(ix.targeted_by(S, T), 0);
    EXPECT_TRUE(ix.distinct_live(S, CLS).empty());
}

TEST(SetIndex, OverwriteOfALeavingEntryClearsLeaving) {
    SetIndex ix = with_bucket();
    put(ix, S, "x", A);
    ix.mark_leaving(S, "x");
    ix.add(S, "x", B, false, kNoTarget);
    ix.set_bucket_membership(S, CLS, B, true);
    EXPECT_EQ(ix.distinct_live(S, CLS), (Keys{B}));
}

TEST(SetIndex, CountsFollowTargetsAndMembership) {
    SetIndex ix;
    ix.add(S, "a", A, true, T);
    ix.add(S, "b", B, true, T);
    ix.add(S, "c", C, true, kNoTarget);
    EXPECT_EQ(ix.targeted_by(S, T), 2);
    ix.set_target(C, T);
    EXPECT_EQ(ix.targeted_by(S, T), 3);
    ix.set_target(A, D);
    EXPECT_EQ(ix.targeted_by(S, T), 2);
    EXPECT_EQ(ix.targeted_by(S, D), 1);
    ix.remove(S, "a");
    ix.add(S2, "a", A, true, D);
    EXPECT_EQ(ix.targeted_by(S, D), 0);
    EXPECT_EQ(ix.targeted_by(S2, D), 1);
    ix.set_target(A, T);
    EXPECT_EQ(ix.targeted_by(S2, T), 1);
    EXPECT_EQ(ix.targeted_by(S, T), 3 - 1 + 0);  // b, c
}

TEST(SetIndex, PopularitySubtractsTheRaterByMultiplicity) {
    SetIndex ix;
    ix.add(S, "r1", A, true, C);
    ix.add(S, "r2", A, true, C);
    ix.add(S, "o", B, true, C);
    EXPECT_EQ(ix.targeted_by(S, C), 3);
    EXPECT_EQ(ix.multiplicity(S, A), 2);
    EXPECT_EQ(ix.popularity(S, A, C), 1);
    EXPECT_EQ(ix.popularity(S, A, D), 0);
}

TEST(SetIndex, TargetSetOutsideAnySetIsPickedUpOnAdd) {
    // No record outside a set: set_target on an unheld ship does nothing, and
    // add's target_id (the ship's current target, from Python) is what counts.
    SetIndex ix;
    ix.set_target(A, T);
    EXPECT_EQ(ix.object_records(), 0u);
    ix.add(S, "a", A, true, D);
    EXPECT_EQ(ix.targeted_by(S, D), 1);
    EXPECT_EQ(ix.targeted_by(S, T), 0);
    ix.remove(S, "a");
    ix.set_target(A, T);
    ix.add(S, "a", A, true, kNoTarget);
    EXPECT_EQ(ix.targeted_by(S, T), 0);
    EXPECT_EQ(ix.targeted_by(S, D), 0);
}

TEST(SetIndex, AnObjectRemovedFromItsLastSetLeavesNoRecord) {
    SetIndex ix;
    ix.add(S, "a", A, true, T);
    ix.add(S, "a2", A, true, T);
    ix.add(S2, "a", A, true, T);
    EXPECT_EQ(ix.object_records(), 1u);
    ix.remove(S, "a");
    ix.remove(S, "a2");
    EXPECT_EQ(ix.object_records(), 1u);
    ix.remove(S2, "a");
    EXPECT_EQ(ix.object_records(), 0u);
    ix.add(S, "b", B);
    ix.add(S, "b", C);  // overwrite: B is held nowhere now
    EXPECT_EQ(ix.object_records(), 1u);
    ix.forget_set(S);
    EXPECT_EQ(ix.object_records(), 0u);
}

TEST(SetIndex, OverwriteChangesCounts) {
    SetIndex ix;
    ix.add(S, "x", A, true, T);
    EXPECT_EQ(ix.targeted_by(S, T), 1);
    ix.add(S, "x", B, true, D);
    EXPECT_EQ(ix.targeted_by(S, T), 0);
    EXPECT_EQ(ix.targeted_by(S, D), 1);
    ix.add(S, "x", C, false, kNoTarget);
    EXPECT_EQ(ix.targeted_by(S, D), 0);
}

TEST(SetIndex, OverwriteOfAnObjectHeldUnderTwoIdentifiers) {
    SetIndex ix = with_bucket();
    put(ix, S, "a", A, true, T);
    put(ix, S, "a2", A, true, T);
    EXPECT_EQ(ix.targeted_by(S, T), 2);
    put(ix, S, "a", B, true, D);
    EXPECT_EQ(ix.bucket(S, CLS), (Keys{B, A}));
    EXPECT_EQ(ix.multiplicity(S, A), 1);
    EXPECT_EQ(ix.targeted_by(S, T), 1);
    EXPECT_EQ(ix.targeted_by(S, D), 1);
    EXPECT_EQ(ix.sets_holding(A), (Keys{S}));
}

TEST(SetIndex, SetIsShipFlipsCounts) {
    SetIndex ix;
    ix.add(S, "a", A, true, T);
    ix.add(S, "a2", A, true, T);
    ix.add(S2, "a", A, true, T);
    ix.set_is_ship(A, false);
    EXPECT_EQ(ix.targeted_by(S, T), 0);
    EXPECT_EQ(ix.targeted_by(S2, T), 0);
    ix.set_is_ship(A, true);
    EXPECT_EQ(ix.targeted_by(S, T), 2);
    EXPECT_EQ(ix.targeted_by(S2, T), 1);
    ix.set_is_ship(B, true);  // held by no set: nothing recorded
    EXPECT_EQ(ix.object_records(), 1u);
}

TEST(SetIndex, AddWithANewTargetRecountsTheOtherSets) {
    // The facade keeps add's target equal to the last set_target; if it ever
    // differs, add applies it as set_target would, so no set drifts.
    SetIndex ix;
    ix.add(S, "a", A, true, T);
    ix.add(S2, "a", A, true, D);
    EXPECT_EQ(ix.targeted_by(S, T), 0);
    EXPECT_EQ(ix.targeted_by(S, D), 1);
    EXPECT_EQ(ix.targeted_by(S2, D), 1);
    ix.remove(S, "a");
    EXPECT_EQ(ix.targeted_by(S, D), 0);
    EXPECT_EQ(ix.targeted_by(S, T), 0);
}

TEST(SetIndex, PopularityOfNoTargetIsZero) {
    SetIndex ix;
    ix.add(S, "a", A, true, kNoTarget);
    ix.add(S, "b", B, true, kNoTarget);
    EXPECT_EQ(ix.popularity(S, A, kNoTarget), 0);
    EXPECT_EQ(ix.popularity(S, C, kNoTarget), 0);
}

TEST(SetIndex, HeldSetsIncludeLeavingEntries) {
    SetIndex ix;
    ix.add(S, "a", A);
    ix.add(S2, "a", A);
    ix.mark_leaving(S, "a");
    EXPECT_EQ(ix.sets_holding(A), (Keys{S2}));
    EXPECT_EQ(ix.held_sets(A), (Keys{S, S2}));
    EXPECT_TRUE(ix.held_sets(B).empty());
}

TEST(SetIndex, TargetingListsRatersInSequenceOrder) {
    SetIndex ix;
    ix.add(S, "c", C, true, T);
    ix.add(S, "a", A, true, T);
    ix.add(S, "b", B, true, D);
    ix.add(S, "a2", A, true, T);
    EXPECT_EQ(ix.targeting(S, T), (Keys{C, A, A}));
}

TEST(SetIndex, ForgetSetAndResetReturnEveryReference) {
    SetIndex ix = with_bucket();
    put(ix, S, "a", A);
    put(ix, S, "a2", A);
    put(ix, S, "b", B);
    ix.add(S2, "c", C, true, T);
    auto sorted = [](Keys k) { std::sort(k.begin(), k.end()); return k; };
    EXPECT_EQ(ix.entry_count(), 4u);
    EXPECT_EQ(ix.entry_count(S), 3u);
    EXPECT_EQ(ix.entry_count(S2), 1u);
    EXPECT_EQ(ix.entry_count(999), 0u);
    EXPECT_EQ(sorted(ix.forget_set(S)), (Keys{A, A, B, S}));
    EXPECT_EQ(ix.entry_count(), 1u);
    EXPECT_FALSE(ix.has_set(S));
    EXPECT_TRUE(ix.sets_holding(A).empty());
    EXPECT_EQ(ix.sets(), (Keys{S2}));
    put(ix, S, "d", D);
    EXPECT_EQ(sorted(ix.reset()), (Keys{C, D, S, S2}));
    EXPECT_TRUE(ix.sets().empty());
    EXPECT_EQ(ix.entry_count(), 0u);
    EXPECT_TRUE(ix.reset().empty());
}

TEST(SetIndex, DistinctLiveDropsDuplicates) {
    SetIndex ix = with_bucket();
    put(ix, S, "a", A);
    put(ix, S, "b", B);
    put(ix, S, "a2", A);
    EXPECT_EQ(ix.bucket(S, CLS), (Keys{A, B, A}));
    EXPECT_EQ(ix.distinct_live(S, CLS), (Keys{A, B}));
    ix.mark_leaving(S, "a");
    EXPECT_EQ(ix.distinct_live(S, CLS), (Keys{B, A}));
    EXPECT_EQ(ix.sets_holding(A), (Keys{S}));
}

TEST(SetIndex, HideContactsHidesEveryEntryButKeepsListsAndCounts) {
    SetIndex ix = with_bucket();
    put(ix, S, "a", A, true, T);
    put(ix, S, "b", B);
    ix.hide_contacts(S);
    EXPECT_TRUE(ix.distinct_live(S, CLS).empty());
    EXPECT_TRUE(ix.sets_holding(A).empty());
    EXPECT_FALSE(ix.visible(S, A));
    EXPECT_EQ(ix.bucket(S, CLS), (Keys{A, B}));
    EXPECT_EQ(ix.targeted_by(S, T), 1);
    ix.hide_contacts(S2);  // an unknown set is a no-op
}

TEST(SetIndex, AHiddenEntryOverwrittenIsVisibleAgain) {
    SetIndex ix = with_bucket();
    put(ix, S, "a", A);
    ix.hide_contacts(S);
    put(ix, S, "a", B);
    EXPECT_EQ(ix.distinct_live(S, CLS), (Keys{B}));
    EXPECT_TRUE(ix.visible(S, B));
    put(ix, S, "c", C);  // a new identifier after a hide is visible too
    EXPECT_EQ(ix.distinct_live(S, CLS), (Keys{B, C}));
}

TEST(SetIndex, AHiddenEntryRemovedChangesNoContactView) {
    SetIndex ix = with_bucket();
    put(ix, S, "a", A);
    put(ix, S, "b", B);
    ix.hide_contacts(S);
    ix.remove(S, "a");
    EXPECT_TRUE(ix.distinct_live(S, CLS).empty());
    EXPECT_EQ(ix.bucket(S, CLS), (Keys{B}));
}

TEST(SetIndex, VisibleIsAnyEntryNotLeaving) {
    SetIndex ix = with_bucket();
    put(ix, S, "a", A);
    put(ix, S, "a2", A);
    EXPECT_TRUE(ix.visible(S, A));
    ix.mark_leaving(S, "a");
    EXPECT_TRUE(ix.visible(S, A));
    ix.mark_leaving(S, "a2");
    EXPECT_FALSE(ix.visible(S, A));
    EXPECT_FALSE(ix.visible(S2, A));
}

TEST(SetIndex, AddRecordsTheObjectsOwnId) {
    SetIndex ix = with_bucket();
    ix.add(S, "a", A, true, kNoTarget, 41);
    ix.add(S, "b", B, false, kNoTarget);  // no id given
    EXPECT_EQ(ix.obj_id(A), 41);
    EXPECT_EQ(ix.obj_id(B), kNoId);
    EXPECT_EQ(ix.obj_id(C), kNoId);  // held by no set
    ix.add(S2, "a", A, true, kNoTarget, 41);
    ix.remove(S, "a");
    EXPECT_EQ(ix.obj_id(A), 41);  // still held by S2
    ix.remove(S2, "a");
    EXPECT_EQ(ix.obj_id(A), kNoId);  // the record went with the last hold
}

TEST(SetIndex, PopularityByKeyIsPopularityOfTheCandidatesId) {
    SetIndex ix = with_bucket();
    ix.add(S, "t", T, true, kNoTarget, 77);
    ix.add(S, "a", A, true, 77, 1);
    ix.add(S, "b", B, true, 77, 2);
    ix.add(S, "b2", B, true, 77, 2);
    ix.add(S, "c", C, true, kNoTarget, 3);
    EXPECT_EQ(ix.popularity_by_key(S, A, T), ix.popularity(S, A, 77));
    EXPECT_EQ(ix.popularity_by_key(S, A, T), 2);  // B twice, A skipped
    EXPECT_EQ(ix.popularity_by_key(S, B, T), 1);
    EXPECT_EQ(ix.popularity_by_key(S, C, T), 3);
    EXPECT_EQ(ix.popularity_by_key(S, A, D), 0);  // a candidate it does not hold
    EXPECT_EQ(ix.popularity_by_key(S, A, C), 0);  // nobody targets C
}

TEST(SetIndex, DropBucketForgetsOnlyThatBucket) {
    SetIndex ix = with_bucket();
    put(ix, S, "a", A);
    ix.create_bucket(S, CLS + 1, [](IndexKey) { return true; });
    EXPECT_TRUE(ix.drop_bucket(S, CLS));
    EXPECT_FALSE(ix.has_bucket(S, CLS));
    EXPECT_TRUE(ix.has_bucket(S, CLS + 1));
    EXPECT_TRUE(ix.bucket(S, CLS).empty());
    EXPECT_EQ(ix.bucket_classes(S), (Keys{CLS + 1}));
    EXPECT_FALSE(ix.drop_bucket(S, CLS));   // already gone
    EXPECT_FALSE(ix.drop_bucket(S2, CLS));  // an unknown set
    EXPECT_EQ(ix.entry_count(S), 1u);
}

TEST(SetIndex, HasDuplicatesFollowsObjectsHeldByMoreThanOneEntry) {
    SetIndex ix = with_bucket();
    EXPECT_FALSE(ix.has_duplicates(S));
    put(ix, S, "a", A);
    put(ix, S, "b", B);
    EXPECT_FALSE(ix.has_duplicates(S));
    put(ix, S, "a2", A);  // A under two identifiers
    EXPECT_TRUE(ix.has_duplicates(S));
    EXPECT_FALSE(ix.has_duplicates(S2));
    put(ix, S, "a3", A);  // three entries: still one duplicated object
    ix.remove(S, "a2");
    EXPECT_TRUE(ix.has_duplicates(S));
    ix.remove(S, "a3");
    EXPECT_FALSE(ix.has_duplicates(S));
    put(ix, S, "b2", B);
    EXPECT_TRUE(ix.has_duplicates(S));
    ix.add(S, "b2", C);  // overwrite: B is held once again
    EXPECT_FALSE(ix.has_duplicates(S));
    ix.add(S, "b", C);  // overwrite makes C held twice
    EXPECT_TRUE(ix.has_duplicates(S));
    ix.forget_set(S);
    EXPECT_FALSE(ix.has_duplicates(S));
}

// The native rosters' reads (native App layer Stage 3c, Task 7): members in
// dict slot order with multiplicity (LEAVING included: still in _objects),
// and the class flags as last pushed, gone with the object's last entry.
TEST(SetIndex, MembersAndClassFlags) {
    SetIndex ix;
    ix.add(S, "a", A, true);
    ix.add(S, "r", B, true, kNoTarget, kNoId, /*is_rock=*/true);
    ix.add(S, "c", C, false);
    ix.add(S, "a2", A, true);
    ix.add(S2, "d", D, true);
    ix.mark_leaving(S, "c");
    EXPECT_EQ(ix.members(S), (Keys{A, B, C, A}));
    EXPECT_EQ(ix.members(S2), (Keys{D}));
    EXPECT_TRUE(ix.members(CLS).empty());  // an unknown set
    ix.remove(S, "a");
    ix.add(S, "a", A, true);  // popped and re-added: the end
    EXPECT_EQ(ix.members(S), (Keys{B, C, A, A}));
    auto fb = ix.flags(B);
    ASSERT_TRUE(fb.has_value());
    EXPECT_TRUE(fb->is_ship);
    EXPECT_TRUE(fb->is_rock);
    auto fc = ix.flags(C);
    ASSERT_TRUE(fc.has_value());
    EXPECT_FALSE(fc->is_ship);
    EXPECT_FALSE(fc->is_rock);
    ix.set_is_rock(A, true);  // reclassified while held
    EXPECT_TRUE(ix.flags(A)->is_rock);
    ix.set_is_rock(A, false);
    EXPECT_FALSE(ix.flags(A)->is_rock);
    ix.remove(S2, "d");
    EXPECT_FALSE(ix.flags(D).has_value());  // no set holds it
    ix.set_is_rock(D, true);                 // nothing to change
    EXPECT_FALSE(ix.flags(D).has_value());
    ix.add(S2, "d", D, true);                // add brings the flags
    EXPECT_FALSE(ix.flags(D)->is_rock);
}

// The rosters' handles (native App layer Stage 3e, Task 7): one per object,
// shared by its entries, pushed at add and by set_handle, cleared whole, and
// gone with the object's record. The record's serial is new each time a set
// takes an object no set held, so a stale borrowed key is told apart.
TEST(SetIndex, HandlesAndRecordSerials) {
    SetIndex ix;
    ix.add(S, "a", A, true, kNoTarget, kNoId, false, 70);
    ix.add(S, "a2", A, true, kNoTarget, kNoId, false, 70);
    ix.add(S, "c", C, false);  // no handle
    ix.add(S2, "a3", A, true, kNoTarget, kNoId, false, 70);
    EXPECT_EQ(ix.handles(S), (std::vector<int64_t>{70, 70, kNoHandle}));
    EXPECT_EQ(ix.handles(S2), (std::vector<int64_t>{70}));
    EXPECT_TRUE(ix.handles(CLS).empty());  // an unknown set
    auto ra = ix.record(A);
    ASSERT_TRUE(ra.has_value());
    EXPECT_TRUE(ra->is_ship);
    EXPECT_FALSE(ra->is_rock);
    EXPECT_EQ(ra->handle, 70);
    const uint64_t serial_a = ra->serial;
    EXPECT_NE(serial_a, 0u);
    EXPECT_NE(ix.record(C)->serial, serial_a);
    ix.set_handle(C, 71);  // registered after joining
    EXPECT_EQ(ix.handles(S), (std::vector<int64_t>{70, 70, 71}));
    ix.set_handle(D, 72);  // held by no set: nothing
    EXPECT_FALSE(ix.record(D).has_value());
    ix.remove(S, "a");  // still held: same record
    EXPECT_EQ(ix.record(A)->serial, serial_a);
    ix.clear_handles();
    EXPECT_EQ(ix.handles(S), (std::vector<int64_t>{kNoHandle, kNoHandle}));
    EXPECT_EQ(ix.record(A)->handle, kNoHandle);
    ix.set_handle(A, 73);
    EXPECT_EQ(ix.handles(S2), (std::vector<int64_t>{73}));
    // The last entry goes: the record goes; a later add makes a new one.
    ix.remove(S, "a2");
    ix.remove(S2, "a3");
    EXPECT_FALSE(ix.record(A).has_value());
    ix.add(S, "a", A, true, kNoTarget, kNoId, false, 74);
    ASSERT_TRUE(ix.record(A).has_value());
    EXPECT_NE(ix.record(A)->serial, serial_a);
    EXPECT_EQ(ix.record(A)->handle, 74);
    // An overwrite by another object: the replaced one's record goes with
    // its last entry, the new one's record is made.
    const uint64_t serial_c = ix.record(C)->serial;
    ix.add(S, "c", D, true, kNoTarget, kNoId, false, 75);
    EXPECT_FALSE(ix.record(C).has_value());
    EXPECT_EQ(ix.record(D)->handle, 75);
    EXPECT_NE(ix.record(D)->serial, serial_c);
    EXPECT_EQ(ix.handles(S), (std::vector<int64_t>{75, 74}));
    // reset forgets every record, and no serial is ever handed out again:
    // a record made after it is newer than every one seen before (a
    // counter restarted at 1 would reuse serial_a's).
    const uint64_t max_seen =
        std::max({serial_a, serial_c, ix.record(A)->serial,
                  ix.record(D)->serial});
    ix.reset();
    EXPECT_FALSE(ix.record(D).has_value());
    ix.add(S, "c", C, false);
    EXPECT_GT(ix.record(C)->serial, max_seen);
}

// Stage 4c rosters (spec 2026-11-15-native-app-stage4c-rosters section 2.1):
// the planet and sun class flags (pushed at add and on reclassification, a
// class fact) and the delete-me flag (pushed at add and by SetDeleteMe), in
// the record the native rosters read, gone with the object's last entry.
TEST(SetIndex, PlanetSunAndDeleteMeFlags) {
    SetIndex ix;
    ix.add(S, "p", A, false, kNoTarget, kNoId, false, 10,
           /*is_planet=*/true, /*is_sun=*/false, /*delete_me=*/false);
    ix.add(S, "s", B, false, kNoTarget, kNoId, false, 11, true, true, false);
    ix.add(S, "c", C, true, kNoTarget, kNoId, false, 12, false, false, true);
    auto ra = ix.record(A);
    ASSERT_TRUE(ra.has_value());
    EXPECT_TRUE(ra->is_planet);
    EXPECT_FALSE(ra->is_sun);
    EXPECT_FALSE(ra->delete_me);
    EXPECT_TRUE(ix.record(B)->is_planet);
    EXPECT_TRUE(ix.record(B)->is_sun);
    EXPECT_FALSE(ix.record(C)->is_planet);
    EXPECT_TRUE(ix.record(C)->delete_me);
    EXPECT_TRUE(ix.flags(B)->is_planet);
    EXPECT_TRUE(ix.flags(B)->is_sun);
    // Pushed while held.
    ix.set_delete_me(A, true);
    EXPECT_TRUE(ix.record(A)->delete_me);
    ix.set_delete_me(C, false);
    EXPECT_FALSE(ix.record(C)->delete_me);
    ix.set_is_planet(C, true);
    ix.set_is_sun(C, true);
    EXPECT_TRUE(ix.record(C)->is_planet);
    EXPECT_TRUE(ix.record(C)->is_sun);
    // A second entry of a held object: add's flags are the current ones.
    ix.add(S2, "p2", A, false, kNoTarget, kNoId, false, 10, true, false, false);
    EXPECT_FALSE(ix.record(A)->delete_me);
    // Held by no set: nothing to change; add brings the flags.
    ix.set_delete_me(D, true);
    ix.set_is_planet(D, true);
    ix.set_is_sun(D, true);
    EXPECT_FALSE(ix.record(D).has_value());
    ix.add(S2, "d", D, true);
    EXPECT_FALSE(ix.record(D)->is_planet);
    EXPECT_FALSE(ix.record(D)->is_sun);
    EXPECT_FALSE(ix.record(D)->delete_me);
    // The record keeps its serial through a flag push.
    const uint64_t serial = ix.record(D)->serial;
    ix.set_delete_me(D, true);
    EXPECT_EQ(ix.record(D)->serial, serial);
}

// Stage 4c Task 6: the deletion pass's reads. delete_me_records() is the
// number of held objects flagged (records only: an object under two names
// counts once); flagged_idents(set) the set's flagged entries' identifiers
// in slot order, LEAVING entries included.
TEST(SetIndex, DeleteMeCountAndFlaggedIdents) {
    SetIndex ix;
    auto add = [&](IndexKey set, const char* id, IndexKey o, bool del) {
        ix.add(set, id, o, false, kNoTarget, kNoId, false, kNoHandle, false,
               false, del);
    };
    EXPECT_EQ(ix.delete_me_records(), 0u);
    add(S, "a", A, false);
    add(S, "b", B, true);
    add(S, "c", C, false);
    EXPECT_EQ(ix.delete_me_records(), 1u);
    ix.set_delete_me(A, true);
    ix.set_delete_me(A, true);  // idempotent
    EXPECT_EQ(ix.delete_me_records(), 2u);
    add(S, "a2", A, true);      // a second name: still one record
    add(S2, "x", A, true);
    EXPECT_EQ(ix.delete_me_records(), 2u);
    EXPECT_EQ(ix.flagged_idents(S), (std::vector<std::string>{"a", "b", "a2"}));
    // An overwrite keeps the slot; a re-add goes last; LEAVING is included.
    add(S, "c", D, true);
    ix.remove(S, "a");
    add(S, "a", A, true);
    ix.hide_contacts(S);
    EXPECT_EQ(ix.flagged_idents(S),
              (std::vector<std::string>{"b", "c", "a2", "a"}));
    EXPECT_EQ(ix.delete_me_records(), 3u);  // A, B, D (C is gone)
    // A later add's flag is the object's (unflags every entry of it).
    add(S2, "y", A, false);
    EXPECT_EQ(ix.flagged_idents(S), (std::vector<std::string>{"b", "c"}));
    EXPECT_EQ(ix.delete_me_records(), 2u);
    // An add that overwrites the object's own only entry.
    add(S2, "d", D, false);
    ix.remove(S, "c");
    EXPECT_EQ(ix.delete_me_records(), 1u);
    add(S2, "d", D, true);       // its only entry, overwritten by itself
    EXPECT_EQ(ix.delete_me_records(), 2u);
    // The last removal erases the record and its flag.
    ix.remove(S, "b");
    EXPECT_EQ(ix.delete_me_records(), 1u);
    ix.set_delete_me(B, true);   // held by no set: nothing
    EXPECT_EQ(ix.delete_me_records(), 1u);
    // forget_set and reset.
    ix.forget_set(S2);
    EXPECT_EQ(ix.delete_me_records(), 0u);
    add(S, "t", T, true);
    EXPECT_EQ(ix.delete_me_records(), 1u);
    ix.reset();
    EXPECT_EQ(ix.delete_me_records(), 0u);
    EXPECT_TRUE(ix.flagged_idents(S).empty());  // an unknown set
}

// Stage 7d (spec 2026-11-18-native-app-stage7d-set-membership section 2.2):
// the torpedo flag, decided at the door (`add`) and re-pushed on
// reclassification (set_is_torpedo), like the planet / sun flags: the
// `_non_torpedo` rebuild reads it, and the add door reads a replaced
// object's flag BEFORE the core add (the add may erase its record).
TEST(SetIndex, TorpedoFlag) {
    SetIndex ix;
    auto add = [&](IndexKey set, const char* id, IndexKey o, bool torp) {
        ix.add(set, id, o, false, kNoTarget, kNoId, false, kNoHandle, false,
               false, false, torp);
    };
    add(S, "t", T, true);
    add(S, "a", A, false);
    EXPECT_TRUE(ix.torpedo(T));
    EXPECT_FALSE(ix.torpedo(A));
    EXPECT_FALSE(ix.torpedo(B));  // held by no set
    // Pushed while held; a no-op for an object no set holds.
    ix.set_is_torpedo(A, true);
    EXPECT_TRUE(ix.torpedo(A));
    ix.set_is_torpedo(A, false);
    ix.set_is_torpedo(B, true);
    EXPECT_FALSE(ix.torpedo(B));
    // A later add's flag is the object's, shared by every entry of it.
    add(S2, "t2", T, false);
    EXPECT_FALSE(ix.torpedo(T));
    add(S2, "t2", T, true);
    EXPECT_TRUE(ix.torpedo(T));
    // An overwrite of the object's last entry erases its record and flag.
    ix.remove(S2, "t2");
    EXPECT_TRUE(ix.torpedo(T));
    add(S, "t", A, false);
    EXPECT_FALSE(ix.torpedo(T));
    EXPECT_FALSE(ix.record(T).has_value());
    // The default add is not a torpedo.
    ix.add(S, "d", D);
    EXPECT_FALSE(ix.torpedo(D));
}

// holds(set, obj): any entry of obj in set, LEAVING included (the removal
// door's "still a member under another name" test, which the `values()`
// scan answered); object_at(set, ident): the entry's object; bucket_holds:
// the contact test of an entry's object.
TEST(SetIndex, HoldsObjectAtAndBucketHolds) {
    SetIndex ix = with_bucket();
    EXPECT_FALSE(ix.holds(S, A));
    EXPECT_FALSE(ix.holds(S2, A));  // an unknown set
    put(ix, S, "a", A);
    ix.add(S, "a2", A);
    ix.add(S, "b", B);
    EXPECT_TRUE(ix.holds(S, A));
    EXPECT_TRUE(ix.bucket_holds(S, CLS, A));
    EXPECT_FALSE(ix.bucket_holds(S, CLS, B));     // B: not in the bucket
    EXPECT_FALSE(ix.bucket_holds(S, CLS + 1, A));  // no such bucket
    EXPECT_FALSE(ix.bucket_holds(S2, CLS, A));     // an unknown set
    EXPECT_EQ(ix.object_at(S, "a2"), A);
    EXPECT_EQ(ix.object_at(S, "b"), B);
    EXPECT_FALSE(ix.object_at(S, "z").has_value());
    EXPECT_FALSE(ix.object_at(S2, "a").has_value());
    ix.hide_contacts(S);
    EXPECT_TRUE(ix.holds(S, A));   // LEAVING entries count
    EXPECT_FALSE(ix.visible(S, A));
    ix.remove(S, "a");
    EXPECT_TRUE(ix.holds(S, A));   // still held under "a2"
    ix.remove(S, "a2");
    EXPECT_FALSE(ix.holds(S, A));
    EXPECT_TRUE(ix.holds(S, B));
}

// by_id / next_after_id (Stage 7d Task 4): SetClass.GetNextObject with an
// exact int. The entry after the FIRST entry (slot order) whose object's own
// id matches, wrapping to the first entry; LEAVING entries included; kNoId
// never matches.
namespace {
void add_id(SetIndex& ix, IndexKey set, const char* ident, IndexKey o, int64_t id) {
    ix.add(set, ident, o, false, kNoTarget, id);
}
}  // namespace

TEST(SetIndex, NextAfterIdFollowsSlotOrderAndWraps) {
    SetIndex ix;
    EXPECT_FALSE(ix.next_after_id(S, 10).has_value());  // an unknown set
    add_id(ix, S, "a", A, 10);
    EXPECT_EQ(ix.next_after_id(S, 10), A);  // one entry: wraps to itself
    add_id(ix, S, "b", B, 20);
    add_id(ix, S, "c", C, 30);
    EXPECT_EQ(ix.next_after_id(S, 10), B);
    EXPECT_EQ(ix.next_after_id(S, 20), C);
    EXPECT_EQ(ix.next_after_id(S, 30), A);  // wrap
    EXPECT_FALSE(ix.next_after_id(S, 99).has_value());
    EXPECT_FALSE(ix.next_after_id(S, kNoId).has_value());
    EXPECT_FALSE(ix.next_after_id(S2, 10).has_value());
}

TEST(SetIndex, NextAfterIdIsTheEntryAfterTheFirstMatch) {
    SetIndex ix;
    add_id(ix, S, "a", A, 10);
    add_id(ix, S, "b", B, 20);
    add_id(ix, S, "a2", A, 10);
    add_id(ix, S, "c", C, 30);
    EXPECT_EQ(ix.next_after_id(S, 10), B);  // the first of A's two entries
    ix.remove(S, "a");
    EXPECT_EQ(ix.next_after_id(S, 10), C);  // now "a2" is the first
    ix.remove(S, "a2");
    EXPECT_FALSE(ix.next_after_id(S, 10).has_value());
    EXPECT_EQ(ix.next_after_id(S, 20), C);
}

TEST(SetIndex, NextAfterIdIncludesLeavingEntries) {
    SetIndex ix;
    add_id(ix, S, "a", A, 10);
    add_id(ix, S, "b", B, 20);
    ix.mark_leaving(S, "b");
    EXPECT_EQ(ix.next_after_id(S, 10), B);
    EXPECT_EQ(ix.next_after_id(S, 20), A);
    ix.hide_contacts(S);
    EXPECT_EQ(ix.next_after_id(S, 10), B);
    EXPECT_EQ(ix.next_after_id(S, 20), A);
}

TEST(SetIndex, NextAfterIdFollowsOverwritePopAndReAdd) {
    SetIndex ix;
    add_id(ix, S, "a", A, 10);
    add_id(ix, S, "b", B, 20);
    add_id(ix, S, "c", C, 30);
    add_id(ix, S, "b", D, 40);  // an overwrite keeps the slot
    EXPECT_FALSE(ix.next_after_id(S, 20).has_value());
    EXPECT_EQ(ix.next_after_id(S, 10), D);
    EXPECT_EQ(ix.next_after_id(S, 40), C);
    ix.remove(S, "a");  // pop then re-add: to the end
    add_id(ix, S, "a", A, 10);
    EXPECT_EQ(ix.next_after_id(S, 30), A);
    EXPECT_EQ(ix.next_after_id(S, 10), D);  // wraps to "b"
}

TEST(SetIndex, NextAfterIdNeverMatchesNoIdButReturnsAnIdLessNext) {
    SetIndex ix;
    add_id(ix, S, "a", A, 10);
    add_id(ix, S, "e", B, kNoId);  // an id-less member
    add_id(ix, S, "c", C, 30);
    EXPECT_EQ(ix.next_after_id(S, 10), B);  // returned as the next entry
    EXPECT_FALSE(ix.next_after_id(S, kNoId).has_value());
    EXPECT_EQ(ix.next_after_id(S, 30), A);
}

TEST(SetIndex, NextAfterIdForgetSetAndReset) {
    SetIndex ix;
    add_id(ix, S, "a", A, 10);
    add_id(ix, S2, "a", A, 10);
    ix.forget_set(S);
    EXPECT_FALSE(ix.next_after_id(S, 10).has_value());
    EXPECT_EQ(ix.next_after_id(S2, 10), A);
    add_id(ix, S, "a", A, 10);  // a forgotten set starts again
    EXPECT_EQ(ix.next_after_id(S, 10), A);
    ix.reset();
    EXPECT_FALSE(ix.next_after_id(S, 10).has_value());
    EXPECT_FALSE(ix.next_after_id(S2, 10).has_value());
}

// The record's id is the object's (one per object, the last add's): an add
// that records another id re-keys every entry of the object in every set.
TEST(SetIndex, NextAfterIdFollowsTheObjectsRecordedId) {
    SetIndex ix;
    add_id(ix, S, "a", A, 10);
    add_id(ix, S, "b", B, 20);
    add_id(ix, S2, "a", A, 10);
    add_id(ix, S2, "c", C, 30);
    add_id(ix, S2, "a2", A, 11);
    EXPECT_FALSE(ix.next_after_id(S, 10).has_value());
    EXPECT_FALSE(ix.next_after_id(S2, 10).has_value());
    EXPECT_EQ(ix.next_after_id(S, 11), B);
    EXPECT_EQ(ix.next_after_id(S2, 11), C);  // "a" is still A's first entry
    EXPECT_EQ(ix.obj_id(A), 11);
    add_id(ix, S, "a", A, kNoId);  // an overwrite to no id
    EXPECT_FALSE(ix.next_after_id(S, 11).has_value());
    EXPECT_FALSE(ix.next_after_id(S2, 11).has_value());
    EXPECT_EQ(ix.next_after_id(S2, 30), A);  // still a member, just id-less
}
