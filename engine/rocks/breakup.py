"""Deterministic breakup plan for a rock (rock-class spec §2).

Pure: name + radius (+ generation) in, pieces out. Seeded by the parent's
name so the same rock always breaks the same way. One remnant takes 30% of
the parent's volume; up to 12 small rocks of at most 1.5 GU take what they
can of the other 70%; whatever is left is dust. The remnant and every small
rock >= kMajorMinRadiusGU are majors, smaller ones are chunks; then the
generation cap. A chunk is a debris minor in the dead rock's free cloud
(death.debris_specs, minor-rocks spec §4), so there is no per-death cap here:
the cloud's own max_debris_per_death (minor_dials) bounds it.
"""
from dataclasses import dataclass

import _dauntless_host as _h

# THE PLAN's constants: their home is C (native/src/host/rocks_native.h; C
# runtime phase 2 Task 12), bound here by name.
_K = _h.ROCK_BREAKUP
kMajorMinRadiusGU = _K["kMajorMinRadiusGU"]
kChunkMinRadiusGU = _K["kChunkMinRadiusGU"]
# Remnant + capped small rocks after live test 2026-10-01 (third: the
# size-mix split scaled every piece from the parent, so a big rock still threw
# out big pieces). Fractions are of the parent's VOLUME. The remnant is
# exactly kRemnantFrac. Small rocks draw radii uniform in
# [kSmallRadiusMinGU, kSmallRadiusMaxGU], clamped to the remnant's radius,
# and accumulate (r/R)^3 while the total stays <= kSmallVolumeFrac; a draw
# that would overflow is skipped. Stops at kSmallMaxCount pieces or after
# kSmallMaxDraws draws. When the remnant itself is below kSmallRadiusMinGU,
# the range becomes [kTinySmallRadiusMinFrac, kTinySmallRadiusMaxFrac] x the
# remnant's radius, so small rocks stay smaller than it. Replaces the
# retired kLarge*/kMedium*/kSmallCount*/kSmallFrac*/kVolumeTotalMax.
kRemnantFrac = _K["kRemnantFrac"]
kSmallMaxCount = _K["kSmallMaxCount"]
kSmallRadiusMinGU = _K["kSmallRadiusMinGU"]
kSmallRadiusMaxGU = _K["kSmallRadiusMaxGU"]
kSmallVolumeFrac = _K["kSmallVolumeFrac"]
kSmallMaxDraws = _K["kSmallMaxDraws"]
kTinySmallRadiusMinFrac = _K["kTinySmallRadiusMinFrac"]
kTinySmallRadiusMaxFrac = _K["kTinySmallRadiusMaxFrac"]
# Tuned after live test 2026-10-01 (unbounded generations read as a lagging
# cascade): a rock whose generation (its record's, rocks_native.h THE ROCK
# MEMBERS) is already >= kMaxMajorGeneration
# breaks into chunks and dust only -- its would-be majors become chunks.
# The old per-death chunk cap retired with rock chunks: debris minors are
# capped by minor_dials max_debris_per_death instead.
kMaxMajorGeneration = _K["kMaxMajorGeneration"]
# Large remnants listed as targets obstructed E1M2 (Mark's rule, live tests
# 2026-10-01): only the remnant may be targetable, and only when its
# BUILT radius is at least this; it then copies the parent's flag. Every
# other piece is untargetable. Scannable/hailable always copy.
kTargetableMinRadiusGU = 2.0
# 0.8 since the size-mix split (was 0.4): with several large majors, 0.4
# left sibling pairs overlapping past kGhostMaxTime. Tune by feel.
kSeparationSpeedGU = _K["kSeparationSpeedGU"]
# Every major (the remnant and each small rock >= kMajorMinRadiusGU) takes a
# spread direction: the best of kSpreadCandidates seeded unit vectors, the one
# farthest from the majors already placed. Random directions nearly always
# gave one near-parallel pair that never separated (scenario A, 2026-10-01).
# Chunk-sized pieces stay random.
kSpreadCandidates = _K["kSpreadCandidates"]
kTumbleRate = 0.5
# A breakup group (parent, major pieces, killer) ignores collisions
# pair by pair until that pair's contact spheres are kGhostSeparationMarginGU
# clear: pieces are born overlapping, and a grind contact would chain
# breakups. Pieces drift apart over 1-8 s (2026-10-01 cascade probe), so the
# old fixed 1 s window (kPieceGhostTime, retired) let still-overlapping
# siblings grind every frame. kGhostMaxTime is the safety cap: a pair that
# never separates is unmasked after it regardless.
kGhostSeparationMarginGU = 0.25
kGhostMaxTime = 10.0


@dataclass(frozen=True)
class PieceSpec:
    radius_gu: float
    offset: tuple
    v_ratio: float
    tier: str
    rank: str                # "remnant" or "small"


#: THE PLAN (rocks_native.h; the deleted Python plan's answers are recorded
#: test vectors, tests/fixtures/rock_plan_vectors.json.gz):
#: `plan(parent_name, parent_radius_gu, generation=0)` -> [PieceSpec], seeded by crc32(parent_name) in a private
#: C generator (CPython's random.Random for that seed). `generation` is the
#: PARENT's generation (its record's; 0 for a mission rock). Plan order: the remnant
#: first, then the small rocks.
plan = _h.rock_breakup_plan
