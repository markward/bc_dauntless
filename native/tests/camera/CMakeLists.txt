add_executable(camera_tests
    framing_test.cc
    finishing_test.cc
    cruise_shots_test.cc
    combat_shots_test.cc
    event_shots_test.cc
    director_test.cc
)
target_link_libraries(camera_tests
    PRIVATE
        dauntless_camera
        GTest::gtest_main
)
# Prefixed so `ctest -R camera_` runs exactly the camera library's cases.
gtest_discover_tests(camera_tests TEST_PREFIX "camera_")
