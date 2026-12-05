# The cinematic camera: pure framing/shot maths, no GL and no Python.
# (spec docs/superpowers/specs/2026-12-04-cinematic-director-design.md)
set(DAUNTLESS_CAMERA_SOURCES
    src/framing.cc
    src/spring_body.cc
    src/finishing.cc
    src/shots/cruise_shots.cc
    src/shots/combat_shots.cc
    src/shots/event_shots.cc
    src/cinematic_director.cc
)

add_library(dauntless_camera STATIC ${DAUNTLESS_CAMERA_SOURCES})
target_include_directories(dauntless_camera PUBLIC include)
target_compile_features(dauntless_camera PUBLIC cxx_std_20)
