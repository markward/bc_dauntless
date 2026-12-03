# RenderFrameIsolation.NoHostGlobals (render-thread spec 6.3; the merge gate
# runs the same pattern as tests/unit/test_render_frame_isolation.py):
# the draw's translation unit sees only the frame packet and the render-owned
# objects, never the host's main-side state. Any line of render_frame.cc that
# names host_globals.h, g_world or g_settings fails the test.
#   cmake -DSRC=<path to native/src/host/render_frame.cc> -P <this file>
if(NOT DEFINED SRC)
    message(FATAL_ERROR "check_render_frame_isolation: pass -DSRC=<render_frame.cc>")
endif()
if(NOT EXISTS "${SRC}")
    message(FATAL_ERROR "check_render_frame_isolation: ${SRC} does not exist")
endif()
file(STRINGS "${SRC}" lines)
set(line_no 0)
set(hits "")
foreach(line IN LISTS lines)
    math(EXPR line_no "${line_no} + 1")
    if(line MATCHES "host_globals\\.h|g_world|g_settings")
        string(APPEND hits "\n  ${line_no}: ${line}")
    endif()
endforeach()
if(hits)
    message(FATAL_ERROR "render_frame.cc reads host state:${hits}")
endif()
message(STATUS "render_frame.cc: no host globals")
