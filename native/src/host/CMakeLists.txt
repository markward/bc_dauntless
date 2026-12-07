# native/src/host/CMakeLists.txt — renderer host binary + pybind11 module.

# Shared source — both targets compile this file. The PYBIND11_MODULE macro
# generates PyInit__dauntless_host, used by both consumers.
set(HOST_BINDINGS_SOURCES
    host_bindings.cc
    host_globals.cc
    frame_prepare.cc
    publish.cc
    render_frame.cc
    render_thread.cc
    geometry_type_bindings.cc
    damage_bindings.cc
    host_bindings_shared.cc
    compute_release.cc
    proximity_query_bindings.cc
    field_strength_bindings.cc
    set_index_bindings.cc
    ai_memo_bindings.cc
    preprocessor_entry_bindings.cc
    fire_script_bindings.cc
    k1_session_bindings.cc
    kernel_bindings.cc
    transform_bindings.cc
    torpedo_scan_bindings.cc
    mirror_store_bindings.cc
    articulation_bindings.cc
    motion_bindings.cc
    subsystem_stage_bindings.cc
    k0_charging_bindings.cc
    roster_bindings.cc
    collision_bindings.cc
    defensive_cloak_bindings.cc
    warp_state_bindings.cc
    environment_bindings.cc
    sensor_kernel_bindings.cc
    combat_geometry_bindings.cc
    k1_fire_control_bindings.cc
    k2_beam_bindings.cc
    render_feed_bindings.cc
    cinematic_bindings.cc
    k3_torpedo_bindings.cc
    effect_queue_bindings.cc
    step_scan_bindings.cc
    k4_eligibility_bindings.cc
    compute_release_bindings.cc
    aitree.cc
    method_getters.cc
    method_table.cc
    getters_store.cc
    getters_owned.cc
    getters_rows.cc
    getters_relpos.cc
    getters_rosters.cc
    event_bus.cc
    timer_bindings.cc
    time_slice_bindings.cc
    frame_dump.cc
    combat_write_apply.cc
    native_base.cc
    properties_native.cc
    objects_native.cc
    nebula_sensor.cc
    articulation_native.cc
    ship_motion_native.cc
    travel_native.cc
    subsystems_native.cc
    subsystem_deliveries.cc
    death_native.cc
    dev_log.cc
    ai_teardown_native.cc
    breakup_native.cc
    rocks_native.cc
    radiation_chunk.cc
    sensor_queries.cc
    sensor_contacts_native.cc
    perception_native.cc
    promotion_native.cc
    shuttle_native.cc
    weapons_native.cc
    watcher_native.cc
    torpedoes_native.cc
    ammo_native.cc
    ships_native.cc
    object_ids.cc
    set_members.cc
    refusals.cc
    tick_queues.cc
    proximity_pass.cc
    ai_native_objects.cc
    condition_edges.cc
    focus_edges.cc
    evalfunc_verdict.cc
    ai_mutators.cc
    ai_ids.cc
    presentation_rng.cc
    game_rng.cc
    vfx_bindings.cc
    particle_records.cc
    death_walk.cc
    countdown_walks.cc
    damage_queues.cc
    k2_present.cc
    effect_drain.cc
    hit_present.cc
    instance_id_type.cc
    store_offmain.cc
    offmain_queue.cc
    collision_doors.cc
    combat_drain.cc
    row_register.cc
    kernel_session.cc
    kernel_drivers.cc
    render_feeds.cc
    launch_cache.cc
    step_drivers.cc
    part_slots.cc
    set_frames.cc
    mirror_globals.cc
    class_facts.cc
    frames_rows.cc
    debris_chunks.cc
    rock_ghosts.cc
    collision_stops.cc
    render_roster.cc
    hide_mask.cc
    render_reconcile.cc
    audio_attach.cc
    contacts_refresh.cc
    subsystem_match.cc
)

# The host sources that replace Python arithmetic bit for bit: no
# multiply-add may be contracted (-ffp-contract=off; aitree.cc also has the
# clang pragma in the source), so their float maths rounds as Python's does.
#   aitree.cc            the AI tree engine (bit-identical to the Python
#                        driver it replaces)
#   method_getters.cc,   the C method getters (native App layer Stage 4a-4d;
#   getters_*.cc         Stage 4b's replace Python float arithmetic), split
#                        into these units in Stage 4d Task 6
#   event_bus.cc         the event bus in C (Stage 4d; no float arithmetic
#                        today, built alike: our design, spec 4d R8)
#   time_slice_*.cc      the TimeSlice scheduler (Stage 8b): the core's
#                        sums and compares, and the doubles its bindings
#                        pass through
#   tick_queues.cc       the per-tick deferred queues (Stage 8d; no float
#                        arithmetic, built alike)
#   proximity_pass.cc    the proximity pass loop (Stage 8c; no float
#                        arithmetic: listed for the Debug -O2, as it runs
#                        every tick; spec 2026-11-18 section 9)
#   render_roster.cc     the render roster (Stage 11+12 D1; no float
#                        arithmetic: listed for the Debug -O2, as the
#                        render feeds walk it every frame)
#   hide_mask.cc         the hide mask (Stage 11+12 D2; no float
#                        arithmetic: listed for the Debug -O2, as it walks
#                        the roster every frame)
#   frames_rows.cc       the host frame rule over Set objects (final
#                        review W-6): the anchor difference and the SIM
#                        pose read the reconcile and the audio pump share,
#                        every frame (the deleted Python's `b - a`)
#   render_reconcile.cc  the native reconcile diff (Stage 11+12 D3): the
#                        view offset's additions and the draw-distance
#                        compare (render_scope.within_draw_distance), the
#                        deleted Python's arithmetic
#   audio_attach.cc      the attached-source pump (Stage 11+12 E1): the
#                        frame shift's additions, the velocity and the
#                        discontinuity guard (attached_sources.pump), the
#                        deleted Python's arithmetic
#   properties_native.cc the property templates (C runtime phase 2 Task 7):
#                        WeaponProperty.SetOrientation's Right = Forward x
#                        Up, the deleted Python's products and differences
#   objects_native.cc    the ObjectClass family (C runtime phase 2 Task 8):
#                        AlignToVectors, RandomOrientation, LineCollides and
#                        GetRandomPointOnModel, the deleted Python's maths
#   articulation_native.cc  articulation (C runtime phase 2 Task 16): the
#                        part_pose maths, the swing spreads, the box
#                        distances, the deleted Python's arithmetic
#   nebula_sensor.cc     a ship's nebula sensor scale (C runtime phase 2
#                        Task 16): `base * clamp01(density)`, the deleted
#                        Python's product
#   ship_motion_native.cc  the ship motion API and the helm law (C runtime
#                        phase 2 Task 14): SetImpulse's scaling, the ETA,
#                        TurnToward*'s lengths, the helm's key rates and
#                        throttle, the deleted Python's arithmetic (the law
#                        itself is native/src/combat motion_step.cc's)
#   travel_native.cc     in-system travel (C runtime phase 2 Task 15): the
#                        flight's steps, InSystemWarp's gate, the dash's
#                        turns, the deleted Python's arithmetic (the planner
#                        itself is native/src/combat warp_path.cc's)
#   subsystems_native.cc the subsystem family (C runtime phase 2 Task 9):
#                        the condition percentages, the power rescale, the
#                        shield ramp and the conduit capacities, the deleted
#                        Python's arithmetic
#   ships_native.cc      the ship family (C runtime phase 2 Task 13):
#                        SetupProperties' CloakStrength scaling, the
#                        deleted Python's arithmetic
#   death_native.cc      the death and damage bodies (C runtime phase 2
#                        Task 12 slice 3): the cascade's plan and blast
#                        rolls, the splash distances and weights, the
#                        deleted Python's arithmetic
#   breakup_native.cc    the breakup and the severance (C runtime phase 2
#                        Task 12 slice 3d): the unit scalings, the bounds
#                        test and the part totals, the deleted Python's
#                        arithmetic
#   rocks_native.cc      a rock is a flag (C runtime phase 2 Task 12 slice
#                        4): the breakup plan's radii and spread distances
#                        (CPython 3.11's math.dist), the debris offsets and
#                        the inward strip, the deleted Python's arithmetic
#   promotion_native.cc  rock promotion (C runtime phase 2 T19b S6): the
#                        distances (CPython 3.11's math.dist), the demote
#                        cap's min, the anchor sums, the tumble angle and
#                        spin, the rate limit's compare: the deleted
#                        Python's arithmetic
#   shuttle_native.cc    the Tau Ceti shuttle service (C runtime phase 2
#                        T19b S7a): the ring's cos / sin, the lane and
#                        approach sums, the cross products, the orbit
#                        bands' math.dist, min and max, _distance's
#                        float_pow (pow of |x|, ** 0.5), _radial's dots and
#                        _turned's sums and atan2: the deleted Python's
#                        arithmetic
#   weapons_native.cc    the weapon family (C runtime phase 2 Task 11): the
#                        dwell sums, the charge percentages, CanHit's
#                        distance and aim, the deleted Python's arithmetic
#   contacts_refresh.cc  the contact distances (Stage 11+12 E2): the
#                        squared distance, its pow(x, 0.5) and the radius
#                        subtraction, perception.refresh_distances' deleted
#                        arithmetic
#   presentation_rng.cc  the presentation generator P (Stage 9+10 D1): its
#                        test-only script maps a value with
#                        hit_present_corpus.ScriptedP's arithmetic, which a
#                        contracted uniform / gauss would not round alike
#   game_rng.cc          the one game generator (C runtime phase 2 Task 4):
#                        CPython's uniform / gauss formulas, which must
#                        round as Python's (GetRandomNumber's own sequence
#                        is bit-identical to random.Random's)
#   vfx_tables.cc,       the VFX tables (Stage 9+10 D2): their ageing, the
#   vfx_bindings.cc      camera shake and the explosion-light envelope
#                        replace Python float arithmetic
#   particle_records.cc  the particle controllers (Stage 9+10 D3): the
#                        age's += dt, the stop rules and the keys' products
#                        (particle_core.h compiles here)
#   death_walk.cc        the ship death walk (Stage 9+10 C1): the throes'
#                        -= dt, the cascade's += dt and its compares
#                        (death_walk_core.h compiles here)
#   countdown_walks.cc   the lifetime, subsystem cascade and rock death
#                        countdowns (Stage 9+10 C2): their -= dt and > 0.0
#                        (countdown_walks_core.h compiles here)
#   damage_queues.cc     the damage-system queues (Stage 9+10 C3): the
#                        wounds' and entries' += dt, the budget's compare
#                        and the record laying's geometry, each the deleted
#                        Python's (damage_queues_core.h compiles here)
#   k2_present.cc        K2's resting contacts presented (Stage 9+10 E1):
#                        the tick's damage slice, the deleted Python's
#   effect_drain.cc      the combat effect drain (Stage 9+10 D4; no float
#                        arithmetic: listed for the Debug -O2, as it runs
#                        every tick; effect_drain_core.h compiles here)
#   hit_present.cc       HIT_PRESENT delivered natively (Stage 9+10 D5): the
#                        shield fraction, spark counts, decal radius and
#                        intensity, the wear and its body-frame merge, the
#                        throttles' compares, the VIEW shift: the deleted
#                        Python's arithmetic
#   debris_chunks.cc     the debris chunks' tick (Stage 11+12 C2): the
#                        integration, MakeRotation / MultMatrix, the mesh
#                        origin, the frame shift, the matrix and the mask
#                        release's compare: the deleted Python's arithmetic
#   rock_ghosts.cc       the rock ghost pairs (Stage 11+12 C3): the
#                        countdown's -= dt, the frame shift and the
#                        separation compare: the deleted Python's arithmetic
#   collision_stops.cc   the collision walk's stops (Stage 11+12 C4): the
#                        hull trace's origin, distance and frame shifts and
#                        the hit point's translation back: the deleted
#                        Python's arithmetic
# They run on every AI tick, getter call or event dispatch, so on non-MSVC
# builds they are also optimised in Debug (Mark runs Debug; our design), as
# native/src/combat does. MSVC gets /fp:precise, its default: whether that
# forbids FMA contraction depends on the toolset version, so on Windows this
# is an assumption [platform, unverified]. MSVC Debug builds leave them
# unoptimised: MSVC rejects /O2 beside the Debug /RTC1, and stripping that
# directory-wide (native/src/combat's fix) would strip it from
# host_bindings.cc too.
#
# ONE list: a host source that must be exact goes here, never into a
# per-file set_source_files_properties (which would replace these flags).
# tests/tools/test_exact_fp_sources.py fails if a getters_*.cc,
# method_getters.cc, event_bus.cc, aitree.cc, timer_table.cc,
# timer_bindings.cc or time_slice_*.cc is missing from it.
set(DAUNTLESS_HOST_EXACT_FP_SOURCES
    aitree.cc
    method_getters.cc
    getters_store.cc
    getters_owned.cc
    getters_rows.cc
    getters_relpos.cc
    getters_rosters.cc
    event_bus.cc
    timer_table.cc
    timer_bindings.cc
    time_slice_table.cc
    time_slice_bindings.cc
    tick_queues.cc
    proximity_pass.cc
    presentation_rng.cc
    game_rng.cc
    vfx_tables.cc
    vfx_bindings.cc
    particle_records.cc
    death_walk.cc
    countdown_walks.cc
    damage_queues.cc
    k2_present.cc
    effect_drain.cc
    hit_present.cc
    debris_chunks.cc
    rock_ghosts.cc
    collision_stops.cc
    render_roster.cc
    hide_mask.cc
    frames_rows.cc
    render_reconcile.cc
    audio_attach.cc
    contacts_refresh.cc
    subsystem_match.cc
    properties_native.cc
    objects_native.cc
    nebula_sensor.cc
    articulation_native.cc
    ship_motion_native.cc
    travel_native.cc
    subsystems_native.cc
    radiation_chunk.cc
    sensor_queries.cc
    sensor_contacts_native.cc
    perception_native.cc
    weapons_native.cc
    watcher_native.cc
    ships_native.cc
    death_native.cc
    breakup_native.cc
    rocks_native.cc
    promotion_native.cc
    shuttle_native.cc
    row_register.cc
    kernel_session.cc
    kernel_drivers.cc
    render_feeds.cc
    launch_cache.cc
    step_drivers.cc
    part_slots.cc
    set_frames.cc
    mirror_globals.cc
    class_facts.cc
    combat_drain.cc
    collision_doors.cc
)
foreach(_exact_src IN LISTS DAUNTLESS_HOST_EXACT_FP_SOURCES)
    if(MSVC)
        set_source_files_properties(${_exact_src} PROPERTIES COMPILE_OPTIONS "/fp:precise")
    else()
        set_source_files_properties(${_exact_src} PROPERTIES
            COMPILE_OPTIONS "-ffp-contract=off;$<$<CONFIG:Debug>:-O2>")
    endif()
endforeach()

# Host logic with C++ tests (native/tests/host): the developer gate and the
# bindings' testable bodies. Linked by both host targets and host_tests, so
# the gate is set from C++ in tests and never exposed to Python.
add_library(dauntless_host_core STATIC
    developer_mode.cc
    bridge_highlight.cc
    model_identity_maps.cc
    combat_effect_queue.cc
    timer_table.cc
    time_slice_table.cc
    vfx_tables.cc
)
target_compile_features(dauntless_host_core PUBLIC cxx_std_20)
target_include_directories(dauntless_host_core PUBLIC ${CMAKE_CURRENT_SOURCE_DIR})
target_link_libraries(dauntless_host_core PUBLIC renderer assets dauntless_combat)
# gil_guard.h (the Debug GIL guard at the effect queue's entries) needs
# <Python.h>: headers only, as dauntless_audio (never the embed libpython in
# a static lib the _dauntless_host module pulls in). The consumers provide
# Python: the `dauntless` executable and host_tests link Python3::Python,
# the module resolves it at load.
target_link_libraries(dauntless_host_core PRIVATE pybind11::headers Python3::Module)
set_target_properties(dauntless_host_core PROPERTIES POSITION_INDEPENDENT_CODE ON)

# Python extension module (.so / .pyd / .dylib) for pytest.
pybind11_add_module(_dauntless_host MODULE ${HOST_BINDINGS_SOURCES})
target_compile_features(_dauntless_host PRIVATE cxx_std_20)
target_link_libraries(_dauntless_host PRIVATE dauntless_host_core renderer scenegraph assets dauntless_audio dauntless_transforms dauntless_combat dauntless_camera platform)
set_target_properties(_dauntless_host PROPERTIES
    LIBRARY_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/python"
)

# Host executable. Statically links the same bindings translation unit, then
# host_main registers the init function via PyImport_AppendInittab before
# Py_InitializeEx. Output lands directly at ${CMAKE_BINARY_DIR}/dauntless so
# the run command is `./build/dauntless` from the project root.
add_executable(dauntless
    host_main.cc
    ${HOST_BINDINGS_SOURCES}
)

target_link_libraries(dauntless
    PRIVATE
        Python3::Python
        pybind11::embed
        dauntless_host_core
        renderer
        scenegraph
        assets
        dauntless_audio
        dauntless_transforms
        dauntless_combat
        dauntless_camera
        platform
)

if(DAUNTLESS_ENABLE_CEF)
    target_link_libraries(_dauntless_host PRIVATE ui_cef)
    target_link_libraries(dauntless       PRIVATE ui_cef)
    target_compile_definitions(_dauntless_host PRIVATE DAUNTLESS_ENABLE_CEF=1)
    target_compile_definitions(dauntless       PRIVATE DAUNTLESS_ENABLE_CEF=1)
endif()

target_compile_features(dauntless PRIVATE cxx_std_20)
target_include_directories(dauntless PRIVATE .)

# /bigobj: host_bindings.cc is past MSVC's object-file section limit.
#
# A COFF object may hold 65,279 sections, and cl emits several per function.
# host_bindings.cc is ~15k lines of pybind11 lambdas -- each one a function,
# each template instantiation more -- and it crossed the limit when the
# native combat and motion kernels added their bindings. The build then dies
# with "fatal error C1128: number of sections exceeded object file format
# limit: compile with /bigobj", which names the fix but not where to put it.
#
# Windows-only by nature: the limit is a COFF property, so ELF and Mach-O
# never hit it and this never surfaces on macOS or Linux. pybind11 recommends
# /bigobj for exactly this reason.
#
# On both targets, because both compile HOST_BINDINGS_SOURCES -- the exe
# statically links the same translation unit the module builds. Target-wide
# rather than per-source: the cost is a larger .obj and nothing at runtime,
# and the next file to grow should not have to rediscover this error.
if(MSVC)
    target_compile_options(_dauntless_host PRIVATE /bigobj)
    target_compile_options(dauntless       PRIVATE /bigobj)
endif()

set_target_properties(dauntless PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}"
)

# Application icon. Compiled into the binary as a Windows resource, so both
# the dev build and the packaged copy carry it -- scripts/package.py copies
# the exe and flips its subsystem, and a resource survives that untouched
# where a post-hoc icon injection would be one more thing to get right.
#
# The .ico is GENERATED from native/assets/icons/dauntless_icon.svg by
# tools/gen_app_icon.py; never hand-edit it.
if(WIN32)
    set(DAUNTLESS_ICON_PATH
        "${CMAKE_SOURCE_DIR}/native/assets/icons/dauntless.ico")
    if(EXISTS "${DAUNTLESS_ICON_PATH}")
        # Forward slashes are fine inside an RC string literal; backslashes
        # would need escaping and silently break the path if they were not.
        configure_file(dauntless.rc.in
                       "${CMAKE_CURRENT_BINARY_DIR}/dauntless.rc" @ONLY)
        target_sources(dauntless PRIVATE
                       "${CMAKE_CURRENT_BINARY_DIR}/dauntless.rc")
    else()
        message(WARNING
            "dauntless: no icon at ${DAUNTLESS_ICON_PATH} -- building without "
            "one. Regenerate it with tools/gen_app_icon.py --write.")
    endif()
endif()

# Block parsers in libnif.a self-register via static initializers. Without
# force-load, the linker drops object files that aren't otherwise referenced
# and the registrations never run — the NIF parser then walks files and fails
# with "no NiNode root in NIF file" because no block types are recognized.
# Mirrors the pattern in native/tests/{,assets/}CMakeLists.txt for the test
# targets.
if(APPLE)
    target_link_options(_dauntless_host PRIVATE
        "LINKER:-force_load,$<TARGET_FILE:nif>")
    target_link_options(dauntless PRIVATE
        "LINKER:-force_load,$<TARGET_FILE:nif>")
elseif(UNIX)
    target_link_options(_dauntless_host PRIVATE
        "LINKER:--whole-archive"
        "$<TARGET_FILE:nif>"
        "LINKER:--no-whole-archive")
    target_link_options(dauntless PRIVATE
        "LINKER:--whole-archive"
        "$<TARGET_FILE:nif>"
        "LINKER:--no-whole-archive")
elseif(MSVC)
    # /WHOLEARCHIVE is the MSVC spelling. Without this arm the Windows build
    # links clean and then fails at runtime on the first model load -- the
    # exact "no NiNode root in NIF file" the comment above describes.
    target_link_options(_dauntless_host PRIVATE
        "/WHOLEARCHIVE:$<TARGET_FILE:nif>")
    target_link_options(dauntless PRIVATE
        "/WHOLEARCHIVE:$<TARGET_FILE:nif>")
endif()

if(DAUNTLESS_ENABLE_CEF)
    if(APPLE)
        # CefScopedLibraryLoader::LoadInMain() resolves the framework at
        # <exec-dir>/Frameworks/Chromium Embedded Framework.framework.
        # Create that path via symlink for fast incremental rebuilds.
        add_custom_command(TARGET dauntless POST_BUILD
            COMMAND ${CMAKE_COMMAND} -E make_directory
                "${CMAKE_BINARY_DIR}/Frameworks"
            COMMAND ${CMAKE_COMMAND} -E create_symlink
                "${CEF_ROOT}/Release/Chromium Embedded Framework.framework"
                "${CMAKE_BINARY_DIR}/Frameworks/Chromium Embedded Framework.framework"
            COMMENT "Symlinking CEF framework into build/Frameworks/"
            VERBATIM
        )
    elseif(WIN32)
        # Windows: CEF splits its runtime in two. Release/ holds the binaries
        # (libcef.dll et al) and Resources/ holds the data CEF loads at
        # startup -- resources.pak, icudtl.dat, locales/. Copying only
        # Release/ produces an executable that links and launches and then
        # fails inside CefInitialize looking for its .pak files.
        add_custom_command(TARGET dauntless POST_BUILD
            COMMAND ${CMAKE_COMMAND} -E copy_directory
                "${CEF_ROOT}/Release"
                "${CMAKE_BINARY_DIR}"
            COMMAND ${CMAKE_COMMAND} -E copy_directory
                "${CEF_ROOT}/Resources"
                "${CMAKE_BINARY_DIR}"
            COMMENT "Copying CEF runtime DLLs and resources alongside dauntless.exe"
            VERBATIM
        )
    elseif(UNIX)
        # Linux: same split as Windows -- libcef.so in Release/, the .pak and
        # locale data in Resources/. Copying only Release/ is wrong on this
        # platform for the same reason.
        #
        # Both targets link libcef.so, so both copy it: a
        # `--target _dauntless_host` build must be importable without the
        # full build having run. The rpath points each at build/, where the
        # copy lands (the extension itself sits one level down, in python/).
        foreach(_cef_consumer dauntless _dauntless_host)
            add_custom_command(TARGET ${_cef_consumer} POST_BUILD
                COMMAND ${CMAKE_COMMAND} -E copy_directory
                    "${CEF_ROOT}/Release"
                    "${CMAKE_BINARY_DIR}"
                COMMAND ${CMAKE_COMMAND} -E copy_directory
                    "${CEF_ROOT}/Resources"
                    "${CMAKE_BINARY_DIR}"
                COMMENT "Copying CEF runtime files into the build tree"
                VERBATIM
            )
        endforeach()
        set_target_properties(dauntless PROPERTIES
            BUILD_RPATH "$ORIGIN")
        set_target_properties(_dauntless_host PROPERTIES
            BUILD_RPATH "$ORIGIN/..")
    endif()
endif()
