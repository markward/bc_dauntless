# Host-side logic that the pybind module calls, tested from C++ where the
# process-global developer gate (dauntless::set_developer_mode) can be set
# without exposing any setter to Python.
add_executable(host_tests
    bridge_highlight_test.cc
    model_identity_maps_test.cc
    combat_effect_queue_test.cc
    timer_table_test.cc
    time_slice_table_test.cc
    proximity_pass_core_test.cc
    presentation_rng_test.cc
    vfx_tables_test.cc
    particle_core_test.cc
    death_walk_test.cc
    countdown_walks_test.cc
    damage_queues_test.cc
    effect_drain_test.cc
    gil_guard_test.cc
    render_reconcile_test.cc
    method_table_link_test.cc
    frame_packet_test.cc
    render_frame_isolation_test.cc
    render_mirror_test.cc
    publish_hand_over_test.cc
    packet_checksum_test.cc
)
target_link_libraries(host_tests
    PRIVATE
        dauntless_host_core
        GTest::gtest_main
        # gil_guard.h's PyGILState_Check (the Debug GIL guard, also reached
        # through the effect queue's guarded entries): the executable
        # provides libpython, as the `dauntless` host does. Python is never
        # initialised here (gil_guard_test.cc).
        Python3::Python
)
# model_build.h (assets' private header): the identity-maps test builds a
# model through the real loader.
target_include_directories(host_tests PRIVATE ${CMAKE_SOURCE_DIR}/native/src/assets/src)
target_compile_definitions(host_tests PRIVATE
    DAUNTLESS_RENDER_FRAME_CC="${CMAKE_SOURCE_DIR}/native/src/host/render_frame.cc")
gtest_discover_tests(host_tests)

# The draw's translation unit names no host global (render-thread spec 6.3;
# the merge gate runs tests/unit/test_render_frame_isolation.py, the same rule).
add_test(NAME RenderFrameIsolation.NoHostGlobals
         COMMAND ${CMAKE_COMMAND}
                 -DSRC=${CMAKE_SOURCE_DIR}/native/src/host/render_frame.cc
                 -P ${CMAKE_CURRENT_SOURCE_DIR}/check_render_frame_isolation.cmake)
