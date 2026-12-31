#include "tc_runtime_core.h"
#include "tc_gamepad_input.h"

#include <cassert>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <tuple>

namespace {

using tc::runtime::Collider;
using tc::runtime::ColliderShape;
using tc::runtime::Camera;
using tc::runtime::AnimationClip;
using tc::runtime::BehaviorNode;
using tc::runtime::BehaviorTree;
using tc::runtime::EnvironmentQuery;
using tc::runtime::EnvironmentQueryGenerator;
using tc::runtime::EnvironmentQueryTest;
using tc::runtime::PhysicsRayHit;
using tc::runtime::PhysicsSweepHit;
using tc::runtime::PhysicalAnimationBinding;
using tc::runtime::RagdollPhase;
using tc::runtime::RigidBody;
using tc::runtime::Runtime;
using tc::runtime::NavigationAgentProfile;
using tc::runtime::Skeleton;
using tc::runtime::SkeletonJoint;
using tc::runtime::WorldVector3;

tc::runtime::EntityId add_wall(Runtime& runtime, const char* name, WorldVector3 position,
                               WorldVector3 half_extents, std::uint32_t layer = 1U) {
    auto& world = runtime.world();
    const auto entity = world.create_entity(name);
    world.transforms[entity].position = position;
    Collider collider{};
    collider.shape = ColliderShape::box;
    collider.half_extents = half_extents;
    collider.layer = layer;
    world.colliders[entity] = collider;
    return entity;
}

bool near(double first, double second, double tolerance = 1.0e-3) {
    return std::fabs(first - second) <= tolerance;
}

void default_input_bindings_cover_every_native_template_action() {
    Runtime runtime;
    const auto& bindings = runtime.world().input_bindings;
    for (const char* action : {
             "move_right", "move_left", "move_forward", "move_backward", "jump",
             "crouch", "crawl", "walk", "sprint", "melee", "reload", "flashlight",
             "interact", "dodge", "dash", "drop_through", "handbrake", "headlights",
             "reset_vehicle", "guard",
         }) {
        assert(bindings.contains(action));
        assert(bindings.at(action) >= 0 && bindings.at(action) < 256);
    }
}

void packaged_assets_resolve_from_the_package_root_without_breaking_manifest_relative_paths() {
    const auto suffix = std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
    const auto package = std::filesystem::temp_directory_path() / ("tc_asset_resolution_" + suffix);
    const auto content = package / "Content";
    const auto assets = content / "Assets";
    std::filesystem::create_directories(assets);
    const auto mesh = assets / "mesh.obj";
    std::ofstream(mesh) << "v 0 0 0\n";
    const auto local = content / "local.obj";
    std::ofstream(local) << "v 0 0 0\n";
    const auto manifest = content / "main.tcruntime";
    std::ofstream stream(manifest);
    stream << "TCRUNTIME\t1\n"
           << "ASSET\tpackage_mesh\tmesh\tContent/Assets/mesh.obj\thash\n"
           << "ASSET\tlocal_mesh\tmesh\tlocal.obj\thash\n";
    stream.close();

    Runtime runtime;
    std::string error;
    assert(runtime.load_manifest(manifest, error));
    assert(std::filesystem::equivalent(runtime.world().assets.at("package_mesh").source, mesh));
    assert(std::filesystem::equivalent(runtime.world().assets.at("local_mesh").source, local));
    std::error_code cleanup_error;
    std::filesystem::remove_all(package, cleanup_error);
}

void packaged_streaming_cells_drive_entity_residency_and_emit_receipts() {
    const auto suffix = std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
    const auto root = std::filesystem::temp_directory_path() / ("tc_streaming_manifest_" + suffix);
    std::filesystem::create_directories(root);
    const auto payload = root / "near_mesh.bin";
    std::ofstream(payload,std::ios::binary).write(std::string(1U<<20U,'x').data(),1U<<20U);
    const auto manifest = root / "streaming.tcruntime";
    std::ofstream stream(manifest);
    stream << "TCRUNTIME\t1\n"
           << "ASSET\tnear_mesh\tmesh\tnear_mesh.bin\thash\n"
           << "ASSET\tbuiltin_material\tmaterial\tbuiltin:default_pbr\thash\n"
           << "ENTITY\tCamera\n"
           << "TRANSFORM\tCamera\t0\t2\t0\t0\t0\t0\t1\t1\t1\n"
           << "CAMERA\tCamera\t58\t0.05\t5000\t1\t0\t0\t1\n"
           << "ENTITY\tNearActor\n"
           << "TRANSFORM\tNearActor\t0\t0\t0\t0\t0\t0\t1\t1\t1\n"
           << "RENDER\tNearActor\tnear_mesh\tbuiltin_material\t0.2\t0.3\t0.4\t0\t0.5\t1\n"
           << "COLLIDER\tNearActor\t0.5\t0.5\t0.5\t0\n"
           << "ENTITY\tNearHLOD\n"
           << "TRANSFORM\tNearHLOD\t0\t0\t0\t0\t0\t0\t1\t1\t1\n"
           << "ENTITY\tFarActor\n"
           << "TRANSFORM\tFarActor\t100\t0\t0\t0\t0\t0\t1\t1\t1\n"
           << "COLLIDER\tFarActor\t0.5\t0.5\t0.5\t0\n"
           << "STREAMSETTINGS\t1\t8\t1\t0\t0\t5\n"
           << "STREAMDATALAYER\tGameplay\tloaded\n"
           << "STREAMSOURCE\tCamera\t5\t7\n"
           << "STREAMCELL\tNearCell\t-1\t-1\t1\t1\t4\tNearActor\n"
           << "STREAMCELLLAYER\tNearCell\tGameplay\n"
           << "STREAMHLOD\tNearCell\tNearHLOD\n"
           << "STREAMCELL\tFarCell\t99\t-1\t101\t1\t4\tFarActor\n";
    stream.close();

    Runtime runtime;
    std::string error;
    assert(runtime.load_manifest(manifest, error));
    assert(runtime.world().streaming_sources.size()==1U);
    assert(runtime.world().streaming_sources.front().priority==7);
    runtime.tick(1.0F / 60.0F);
    const auto near = runtime.world().find_entity("NearActor");
    const auto near_hlod = runtime.world().find_entity("NearHLOD");
    const auto far = runtime.world().find_entity("FarActor");
    assert(!runtime.world().entity_resident(near));
    assert(runtime.world().entity_render_resident(near_hlod));
    assert(runtime.profile().streaming_io_pending==1U);
    for(int frame=0;frame<120&&!runtime.world().entity_resident(near);++frame){
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
        runtime.tick(1.0F/60.0F);
    }
    assert(runtime.world().entity_resident(near));
    assert(runtime.profile().streaming_io_completed==1U);
    assert(runtime.profile().streaming_io_bytes==(1U<<20U));
    assert(!runtime.world().entity_active(near));
    assert(!runtime.world().entity_render_resident(near_hlod));
    assert(!runtime.world().entity_resident(far));
    assert(runtime.profile().streaming_resident_cells == 1U);
    assert(runtime.profile().streaming_loaded_cells == 1U);
    assert(std::find(runtime.world().events.begin(),runtime.world().events.end(),
                     "StreamingCellLoaded:NearCell")!=runtime.world().events.end());
    PhysicsRayHit hit{};
    assert(!runtime.raycast({-5.0,0.0,0.0},{1.0,0.0,0.0},20.0,hit));
    runtime.world().tick.push_back({"activate_gameplay","world.set_data_layer_state",{"Gameplay","activated"}});
    runtime.tick(1.0F / 60.0F);
    runtime.world().tick.clear();
    assert(!runtime.world().entity_active(near));
    runtime.tick(1.0F / 60.0F);
    assert(runtime.world().entity_active(near));
    assert(std::find(runtime.world().events.begin(),runtime.world().events.end(),
                     "StreamingCellActivated:NearCell")!=runtime.world().events.end());
    assert(runtime.raycast({-5.0,0.0,0.0},{1.0,0.0,0.0},20.0,hit));
    assert(hit.entity==near);
    assert(!runtime.raycast({90.0,0.0,0.0},{1.0,0.0,0.0},20.0,hit));

    const auto camera = runtime.world().find_entity("Camera");
    runtime.world().transforms.at(camera).position.x = 100.0;
    runtime.tick(1.0F / 60.0F);
    assert(!runtime.world().entity_resident(near));
    assert(runtime.world().entity_render_resident(near_hlod));
    assert(runtime.world().entity_resident(far));
    assert(runtime.profile().streaming_loaded_cells == 1U);
    assert(runtime.profile().streaming_unloaded_cells == 1U);
    assert(!runtime.raycast({-5.0,0.0,0.0},{1.0,0.0,0.0},20.0,hit));
    assert(runtime.raycast({90.0,0.0,0.0},{1.0,0.0,0.0},20.0,hit));
    assert(hit.entity==far);
    assert(runtime.set_data_layer_state("Gameplay",tc::runtime::StreamingDataLayerState::unloaded));
    runtime.tick(1.0F / 60.0F);
    assert(!runtime.world().entity_render_resident(near_hlod));
    std::error_code cleanup_error;
    std::filesystem::remove_all(root,cleanup_error);
}

void packaged_streaming_rejects_gameplay_hlod_proxies() {
    const auto suffix = std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
    const auto root = std::filesystem::temp_directory_path() / ("tc_invalid_hlod_" + suffix);
    std::filesystem::create_directories(root);
    const auto manifest = root / "invalid_hlod.tcruntime";
    std::ofstream stream(manifest);
    stream << "TCRUNTIME\t1\n"
           << "ENTITY\tDetailed\n"
           << "TRANSFORM\tDetailed\t0\t0\t0\t0\t0\t0\t1\t1\t1\n"
           << "ENTITY\tProxy\n"
           << "TRANSFORM\tProxy\t0\t0\t0\t0\t0\t0\t1\t1\t1\n"
           << "COLLIDER\tProxy\t1\t1\t1\t0\n"
           << "STREAMCELL\tCell\t-1\t-1\t1\t1\t4\tDetailed\n"
           << "STREAMHLOD\tCell\tProxy\n";
    stream.close();
    Runtime runtime;
    std::string error;
    assert(!runtime.load_manifest(manifest,error));
    assert(error.find("HLOD entities must be render-only")!=std::string::npos);
    assert(runtime.world().entities().empty());
    std::error_code cleanup_error;
    std::filesystem::remove_all(root,cleanup_error);
}

void asynchronous_streaming_failure_stays_nonresident_and_reports_diagnostics() {
    const auto suffix = std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
    const auto root = std::filesystem::temp_directory_path() / ("tc_streaming_failure_" + suffix);
    std::filesystem::create_directories(root);
    const auto manifest = root / "missing_asset.tcruntime";
    std::ofstream stream(manifest);
    stream << "TCRUNTIME\t1\n"
           << "ASSET\tmissing_mesh\tmesh\tmissing_mesh.bin\thash\n"
           << "ASSET\tbuiltin_material\tmaterial\tbuiltin:default_pbr\thash\n"
           << "ENTITY\tCamera\nTRANSFORM\tCamera\t0\t0\t0\t0\t0\t0\t1\t1\t1\nCAMERA\tCamera\t58\t0.05\t100\t1\t0\t0\t1\n"
           << "ENTITY\tDetailed\nTRANSFORM\tDetailed\t0\t0\t0\t0\t0\t0\t1\t1\t1\n"
           << "RENDER\tDetailed\tmissing_mesh\tbuiltin_material\t1\t1\t1\t0\t0.5\t1\n"
           << "STREAMSETTINGS\t1\t8\t1\t0\t0\t5\nSTREAMCELL\tCell\t-1\t-1\t1\t1\t4\tDetailed\n";
    stream.close();
    Runtime runtime;
    std::string error;
    assert(runtime.load_manifest(manifest,error));
    const auto detailed=runtime.world().find_entity("Detailed");
    runtime.tick(1.0F/60.0F);
    for(int frame=0;frame<120&&runtime.profile().streaming_io_failed==0U;++frame){
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
        runtime.tick(1.0F/60.0F);
    }
    assert(runtime.profile().streaming_io_failed==1U);
    assert(!runtime.world().entity_resident(detailed));
    assert(std::any_of(runtime.world().events.begin(),runtime.world().events.end(),[](const std::string& event){return event.rfind("StreamingCellLoadFailed:Cell:",0)==0;}));
    std::error_code cleanup_error;
    std::filesystem::remove_all(root,cleanup_error);
}

void asynchronous_streaming_cancels_obsolete_cell_reads() {
    const auto suffix = std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
    const auto root = std::filesystem::temp_directory_path() / ("tc_streaming_cancel_" + suffix);
    std::filesystem::create_directories(root);
    std::ofstream(root/"payload.bin",std::ios::binary).write(std::string(1U<<20U,'x').data(),1U<<20U);
    const auto manifest=root/"cancel.tcruntime";
    std::ofstream stream(manifest);
    stream << "TCRUNTIME\t1\nASSET\tpayload\tmesh\tpayload.bin\thash\nASSET\tmaterial\tmaterial\tbuiltin:default_pbr\thash\n"
           << "ENTITY\tCamera\nTRANSFORM\tCamera\t0\t0\t0\t0\t0\t0\t1\t1\t1\nCAMERA\tCamera\t58\t0.05\t100\t1\t0\t0\t1\n"
           << "ENTITY\tDetailed\nTRANSFORM\tDetailed\t0\t0\t0\t0\t0\t0\t1\t1\t1\nRENDER\tDetailed\tpayload\tmaterial\t1\t1\t1\t0\t0.5\t1\n"
           << "STREAMSETTINGS\t1\t8\t1\t0\t0\t5\nSTREAMCELL\tCell\t-1\t-1\t1\t1\t4\tDetailed\n";
    stream.close();
    Runtime runtime;
    std::string error;
    assert(runtime.load_manifest(manifest,error));
    runtime.tick(1.0F/60.0F);
    assert(runtime.profile().streaming_io_pending==1U);
    runtime.world().transforms.at(runtime.world().find_entity("Camera")).position.x=100.0;
    runtime.tick(1.0F/60.0F);
    bool saw_cancelled=runtime.profile().streaming_io_cancelled>0U;
    for(int frame=0;frame<120&&runtime.profile().streaming_io_pending>0U;++frame){
        std::this_thread::sleep_for(std::chrono::milliseconds(1));runtime.tick(1.0F/60.0F);
        saw_cancelled=saw_cancelled||runtime.profile().streaming_io_cancelled>0U;
    }
    assert(saw_cancelled);
    assert(!runtime.world().entity_resident(runtime.world().find_entity("Detailed")));
    assert(std::find(runtime.world().events.begin(),runtime.world().events.end(),"StreamingCellLoadCancelled:Cell")!=runtime.world().events.end());
    std::error_code cleanup_error;
    std::filesystem::remove_all(root,cleanup_error);
}

void sweep_stops_before_a_thin_wall() {
    Runtime runtime;
    const auto wall = add_wall(runtime, "ThinWall", {2.0, 1.0, 0.0}, {0.025, 2.0, 2.0});
    PhysicsSweepHit hit{};
    assert(runtime.sweep_capsule({0.0, 1.0, 0.0}, {4.0, 0.0, 0.0}, 0.4, 0.6, hit));
    assert(hit.entity == wall);
    assert(!hit.start_penetrating);
    assert(hit.fraction > 0.35 && hit.fraction < 0.45);
    assert(hit.normal.x < -0.99);
    const auto move = runtime.move_capsule({0.0, 1.0, 0.0}, {4.0, 0.0, 0.0}, 0.4, 0.6);
    assert(move.position.x < 1.58);
    assert(!move.hits.empty());
}

void diagonal_motion_slides_along_the_wall() {
    Runtime runtime;
    add_wall(runtime, "LongWall", {2.0, 1.0, 0.0}, {0.05, 2.0, 20.0});
    const auto move = runtime.move_capsule(
        {0.0, 1.0, 0.0}, {4.0, 0.0, 3.0}, 0.4, 0.6, 0.01, 4);
    assert(move.position.x < 1.57);
    assert(move.position.z > 2.8);
    assert(move.remaining_delta.x == 0.0 && move.remaining_delta.z == 0.0);
}

void overlaps_are_deterministic_and_filter_layers() {
    Runtime runtime;
    const auto first = add_wall(runtime, "First", {0.0, 1.0, 0.0}, {0.2, 0.2, 0.2}, 1U);
    const auto second = add_wall(runtime, "Second", {0.1, 1.0, 0.0}, {0.2, 0.2, 0.2}, 2U);
    const auto all = runtime.overlap_capsule({0.0, 1.0, 0.0}, 0.4, 0.6);
    assert(all.size() == 2U && all[0] == first && all[1] == second);
    const auto layer_two = runtime.overlap_capsule({0.0, 1.0, 0.0}, 0.4, 0.6, 2U);
    assert(layer_two.size() == 1U && layer_two.front() == second);
}

void transform_scale_and_center_offsets_affect_every_primitive_query() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.floor_enabled = false;

    const auto box = world.create_entity("ScaledBox");
    world.transforms[box].position = {5.0, 1.0, 0.0};
    world.transforms[box].scale = {4.0F, 2.0F, 2.0F};
    world.colliders[box] = Collider{};
    const auto box_hits = runtime.overlap_capsule({3.2, 1.0, 0.0}, 0.25, 0.25);
    assert(std::find(box_hits.begin(), box_hits.end(), box) != box_hits.end());
    PhysicsRayHit ray_hit{};
    assert(runtime.raycast({0.0, 1.0, 0.0}, {1.0, 0.0, 0.0}, 10.0, ray_hit));
    assert(ray_hit.entity == box);
    assert(near(ray_hit.distance, 3.0));

    const auto offset_box = world.create_entity("ScaledOffsetBox");
    world.transforms[offset_box].position = {0.0, 1.0, 5.0};
    world.transforms[offset_box].scale = {2.0F, 1.0F, 1.0F};
    Collider offset_collider{};
    offset_collider.half_extents = {0.25, 0.5, 0.5};
    offset_collider.center_offset = {1.0, 0.0, 0.0};
    world.colliders[offset_box] = offset_collider;
    const auto offset_hits = runtime.overlap_capsule({2.35, 1.0, 5.0}, 0.2, 0.2);
    assert(std::find(offset_hits.begin(), offset_hits.end(), offset_box) != offset_hits.end());

    const auto sphere = world.create_entity("ScaledSphere");
    world.transforms[sphere].position = {0.0, 1.0, 10.0};
    world.transforms[sphere].scale = {3.0F, 1.0F, 1.0F};
    Collider sphere_collider{};
    sphere_collider.shape = ColliderShape::sphere;
    sphere_collider.radius = 0.5;
    world.colliders[sphere] = sphere_collider;
    const auto sphere_hits = runtime.overlap_capsule({1.6, 1.0, 10.0}, 0.2, 0.2);
    assert(std::find(sphere_hits.begin(), sphere_hits.end(), sphere) != sphere_hits.end());

    const auto capsule = world.create_entity("ScaledCapsule");
    world.transforms[capsule].position = {5.0, 1.0, 10.0};
    world.transforms[capsule].scale = {1.0F, 3.0F, 1.0F};
    Collider capsule_collider{};
    capsule_collider.shape = ColliderShape::capsule;
    capsule_collider.radius = 0.25;
    capsule_collider.half_height = 0.5;
    world.colliders[capsule] = capsule_collider;
    const auto capsule_hits = runtime.overlap_capsule({5.0, 2.7, 10.0}, 0.2, 0.2);
    assert(std::find(capsule_hits.begin(), capsule_hits.end(), capsule) != capsule_hits.end());

    // Upright controllers keep their metre dimensions even on an imported rig.
    world.transforms[capsule].scale = {0.01F, 0.01F, 0.01F};
    world.colliders.at(capsule).world_up = true;
    world.colliders.at(capsule).center_offset = {0.0, 0.75, 0.0};
    const auto shoulders = runtime.overlap_capsule({5, 2.32, 10}, 0.08, 0.08);
    assert(std::find(shoulders.begin(), shoulders.end(), capsule) != shoulders.end());
    const auto overhead = runtime.overlap_capsule({5, 2.8, 10}, 0.08, 0.08);
    assert(std::find(overhead.begin(), overhead.end(), capsule) == overhead.end());
}

void scaled_level_geometry_supports_dynamic_bodies_without_the_fallback_floor() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.floor_enabled = false;
    const auto ground = world.create_entity("ScaledGround");
    world.transforms[ground].position = {0.0, -0.5, 0.0};
    world.transforms[ground].scale = {96.0F, 1.0F, 96.0F};
    world.colliders[ground] = Collider{};
    const auto body = world.create_entity("FallingBody");
    world.transforms[body].position = {20.0, 3.0, 20.0};
    world.colliders[body] = Collider{};
    world.rigid_bodies[body] = RigidBody{};

    for (int frame = 0; frame < 180; ++frame) runtime.tick(1.0F / 120.0F);
    assert(world.transforms.at(body).position.y >= 0.49);
    assert(world.transforms.at(body).position.y < 0.7);
    assert(std::abs(world.rigid_bodies.at(body).velocity.y) < 0.2);
}

void clock_bindings_roll_over_after_rounding_and_keep_countdowns_playable() {
    Runtime runtime;
    auto& world = runtime.world();
    const auto bind = [&](const std::string& key, double seconds, int precision) {
        auto& widget = world.ui_widgets.emplace_back();
        widget.binding = key;
        widget.binding_precision = precision;
        widget.binding_value_format = "clock";
        world.variables[key] = seconds;
    };
    bind("timer", 299.8, 0);
    bind("Player.match_remaining", 240.01, 0);
    bind("lap", 59.9998, 3);
    bind("lap2", 59.994, 2);
    bind("Player2.match_remaining", 0.0, 0);
    bind("Player3.match_remaining", 0.123, 2);
    bind("elapsed", 240.01, 0);
    runtime.tick(1.0F / 60.0F);
    assert(world.ui_widgets[0].text == "5:00");
    assert(world.ui_widgets[1].text == "4:01");
    assert(world.ui_widgets[2].text == "1:00.000");
    assert(world.ui_widgets[3].text == "0:59.99");
    assert(world.ui_widgets[4].text == "0:00");
    assert(world.ui_widgets[5].text == "0:00.12");
    assert(world.ui_widgets[6].text == "4:00");
}

void jump_grace_and_buffer_are_optional_assists() {
    for (const auto& coyote : {"0", "0.1"}) {
        for (const auto& buffer : {"0", "0.12"}) {
            Runtime runtime;
            auto& world = runtime.world();
            const auto player = world.create_entity("Player");
            world.simulation_settings.floor_enabled = true;
            world.transforms[player].position.y = 0.5;
            world.colliders[player] = Collider{};
            world.rigid_bodies[player] = RigidBody{};
            world.tick = {{"jump", "character.jump", {"Player", "6.5", coyote, buffer}}};
            runtime.set_jump_pressed(true);
            runtime.tick(1.0F / 120.0F);
            const double takeoff = world.rigid_bodies.at(player).velocity.y;
            assert(takeoff > 6.0);
            runtime.set_jump_pressed(false);
            runtime.tick(1.0F / 120.0F);
            runtime.set_jump_pressed(true);
            runtime.tick(1.0F / 120.0F);
            assert(world.rigid_bodies.at(player).velocity.y < takeoff - 0.1);
        }
    }
}

void diagonal_motion_uses_the_blended_capture_speed_for_playback() {
    Runtime runtime;
    auto& world = runtime.world();
    const auto player = world.create_entity("Player");
    world.simulation_settings.floor_enabled = true;
    world.transforms[player].position.y = 0.5;
    world.colliders[player] = Collider{};
    world.rigid_bodies[player] = RigidBody{};
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.skeletons["rig"].id = "rig";
    world.skeletons["rig"].joints.emplace_back();
    const tc::runtime::Matrix4 identity{1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1};
    for (const auto name : {"forward", "lateral"}) {
        auto& clip = world.animation_clips[name];
        clip.id = name;
        clip.skeleton_id = "rig";
        clip.end_frame = 25.0;
        clip.reference_speed = clip.id == "forward" ? 2.0 : 1.0;
        clip.pose_frames = {{identity}, {identity}};
    }
    std::vector<std::string> args(29, "forward");
    args[0] = "Player";
    args[4] = "lateral";
    args[13] = "0.15";
    args[14] = "3.4";
    world.tick = {
        {"move", "character.move", {"Player", "5.5", "30", "38", "0.35", "free_3d"}},
        {"locomotion", "animation.locomotion", args},
    };
    runtime.set_input_axis(1.0F, 1.0F);
    for (int frame = 0; frame < 60; ++frame) runtime.tick(1.0F / 60.0F);
    assert(near(runtime.directional_blend_weight(), 0.5));
    const auto& velocity = world.rigid_bodies.at(player).velocity;
    assert(near(std::hypot(velocity.x, velocity.z), 1.5));
    assert(near(runtime.animation_playback_speed(), 1.0));

    // With no input, the remaining forward travel is still forward, including
    // when local forward corresponds to X in a side view.
    runtime.set_input_axis(0, 0);
    world.rigid_bodies.at(player).velocity = {0, 0, 2};
    runtime.tick(1.0F / 60.0F);
    assert(runtime.active_animation_id() == "forward");
    world.tick[1].arguments.resize(47, "forward");
    world.tick[1].arguments[46] = "face_travel";
    world.rigid_bodies.at(player).velocity = {-2, 0, 0};
    runtime.tick(1.0F / 60.0F);
    assert(runtime.active_animation_id() == "forward");
}


void imported_feet_follow_a_support_using_the_rendered_skin_sections() {
    using tc::runtime::Matrix4;
    const auto nonce = std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
    const auto directory = std::filesystem::temp_directory_path() / ("tc_sole_" + nonce);
    if(!std::filesystem::create_directory(directory))throw std::runtime_error("Could not create a fresh skin test directory");
    enum class Pose { standing, duplicate_ankle, high_pelvis, soft_surface };
    for (const auto pose : {Pose::standing, Pose::duplicate_ankle, Pose::high_pelvis, Pose::soft_surface}) {
        const bool duplicate_ankle = pose == Pose::duplicate_ankle;
        Runtime runtime;
        auto& world = runtime.world();
        world.simulation_settings.floor_enabled = false;
        world.simulation_settings.gravity_meters_per_second_squared = {};
        const auto deck = add_wall(runtime, "Deck", {0, -.25, 0}, {.5, .5, .5});
        world.transforms[deck].scale = {4, .5f, 4};
        world.rigid_bodies[deck].kinematic = true;
        const auto actor = world.create_entity("Walker");
        world.transforms[actor].rotation = {-90, 26, 0};
        world.transforms[actor].scale = {.01f, .01f, .01f};
        auto& collider = world.colliders[actor];
        collider.shape = ColliderShape::capsule;
        collider.half_extents = {.25, .9, .25};
        collider.radius = .25;
        collider.half_height = .65;
        collider.world_up = true;
        collider.center_offset.y = .9;
        world.rigid_bodies[actor] = RigidBody{};
        auto& rig = world.skeletons["rig"];
        rig.id = "rig";
        const auto joint = [&](std::string name, int parent, double x, double y, double z) {
            const Matrix4 matrix{.01,0,0,0, 0,.01,0,0, 0,0,.01,0, x,y,z,1};
            const std::string id = "j" + std::to_string(rig.joints.size());
            SkeletonJoint bone{id, "group|ns:" + name, parent, matrix, matrix, matrix};
            bone.local = bone.rest_local = tc::runtime::sampled_joint_local(bone,rig);
            rig.joint_indices.emplace(id,rig.joints.size());
            rig.joints.push_back(bone);
            return id;
        };
        joint("Pelvis",-1,0,0,90);
        // Each shoe has a different skin, one as an attached section. Mesh
        // and joint coordinates use distinct unit conversions, as in FBX.
        for(int side=0;side<2;++side) {
            const float x=side==0?12.0F:-12.0F;
            const std::string prefix=side==0?"Left":"Right";
            joint(prefix+"UpLeg",0,x,0,90);
            joint(prefix+"Leg",1+3*side,x,-10,49);
            const auto ankle=joint(prefix+"Foot",2+3*side,x,0,8);
            const auto blob=[&](std::string key,const auto& data){
                const auto name=prefix+key;
                const auto path=directory/name;
                std::ofstream stream(path,std::ios::binary);
                stream.write(reinterpret_cast<const char*>(data.data()),
                             static_cast<std::streamsize>(data.size()*sizeof(data[0])));
                assert(stream.good());
                world.assets[name].source=path;
                return name;
            };
            auto& skin=world.skin_bindings[prefix];
            skin.id=prefix;skin.skeleton_id=rig.id;skin.vertex_count=4;skin.maximum_influences=1;
            skin.joint_ids={ankle};
            skin.inverse_bind_asset=blob("inverse",std::array<float,16>{
                100,0,0,0, 0,100,0,0, 0,0,100,0, -100*x,0,-800,1});
            skin.rest_positions_asset=blob("vertices",std::array<float,12>{
                x-3,-6,0,x+3,-6,0,x-3,6,0,x+3,6,0});
            skin.influence_offsets_asset=blob("offsets",std::array<unsigned,5>{0,1,2,3,4});
            skin.joint_indices_asset=blob("indices",std::array<unsigned,4>{0,0,0,0});
            skin.weights_asset=blob("weights",std::array<float,4>{1,1,1,1});
            const auto section=side==0?actor:world.create_entity("OtherShoe");
            if(section!=actor){
                world.transforms[section]=world.transforms.at(actor);
                world.attachments[section].parent=actor;
            }
            world.renderables[section].skin_binding=skin.id;
        }
        if(duplicate_ankle)joint("LeftFoot",0,77,0,7);
        auto& clip=world.animation_clips["wait"];
        clip.id="wait";clip.skeleton_id=rig.id;clip.end_frame=25;
        std::vector<Matrix4> rest;
        for(const auto& bone:rig.joints)rest.push_back(bone.world);
        // Retargeting a stride onto shorter legs can put the first ankle
        // beyond reach. Raise the pose 5 cm without altering lengths or binds.
        if (pose == Pose::high_pelvis)
            for (auto& matrix : rest) matrix[14] += 5.0;
        clip.pose_frames={rest,rest};
        std::vector<std::string> args(29,"wait");
        args[0]="Walker";args[13]="0.15";args[14]="3.4";
        world.tick={
            {"move","character.move",{"Walker","5","30","38","1","free_3d","0.25","0.25","45"}},
            {"locomotion","animation.locomotion",args},
        };
        if (pose == Pose::soft_surface || duplicate_ankle) {
            world.ground_surfaces[deck] = {tc::runtime::GroundKind::snow, .8, .025, .9, 30., .8, {.6, .7, .8}};
            runtime.tick(0.f);
            assert(world.ground_tracks.empty());
        }
        runtime.tick(1.0F/60.0F);
        const auto initial=runtime.foot_contacts();
        if (pose != Pose::soft_surface) assert(world.ground_tracks.empty());
        if(duplicate_ankle){
            assert(initial.empty());
            assert(near(rig.joints.at(3).world[14],8));
            continue;
        }
        assert(initial.size()==2);
        if (pose == Pose::soft_surface) {
            // Distinct shoe meshes with centimetre bind matrices and a rotated root.
            // The patch spans the four actual vertices, with its plane on the deck.
            assert(world.ground_tracks.size() == 2);
            for (std::size_t side = 0; side < 2; ++side) {
                const auto& foot = initial[side];
                const auto& mark = world.ground_tracks[side];
                assert(foot.planted && foot.minimum_gap >= 0. && foot.minimum_gap < .002);
                assert(mark.source == actor && mark.receiver == deck && !mark.transfer);
                assert(mark.kind == tc::runtime::GroundKind::snow);
                assert(mark.shape == (side == 0 ? tc::runtime::TrackShape::left_foot : tc::runtime::TrackShape::right_foot));
                assert(near(mark.center.x, foot.sole_center.x) && near(mark.center.z, foot.sole_center.z));
                assert(near(mark.center.y, 0.) && near(mark.normal.y, 1.));
                assert(near(mark.width, .06) && near(mark.length, .12));
                const double yaw = world.transforms.at(actor).rotation.y * .017453292519943295;
                assert(near(mark.forward.x, std::sin(yaw)) && near(mark.forward.z, std::cos(yaw)));
            }
            const auto first = world.ground_tracks.front();
            runtime.tick(0.f);
            for (int i = 0; i < 6; ++i) runtime.tick(1.f/60.f);
            assert(world.ground_tracks.size() == 2 && world.ground_track_sequence == 2);
            world.transforms[deck].position.x += .02;
            runtime.tick(1.f/60.f);
            assert(near(world.ground_tracks.front().center.x, first.center.x + .02));
            world.rigid_bodies.at(actor).velocity.y = 5.;
            runtime.tick(1.f/60.f);
            assert(!runtime.foot_contacts().empty() && !runtime.foot_contacts().front().planted);
            assert(world.ground_track_sequence == 2);
            // Both boots retain snow on the way to a dry landing even
            // after the final marked surface leaves the scene.
            world.ground_surfaces.erase(deck);
            world.transforms.at(actor).position.z += .3;
            world.rigid_bodies.at(actor).velocity.y = -5.;
            for (int i = 0; i < 20; ++i) runtime.tick(1.f/60.f);
            assert(world.ground_tracks.size() == 4 && world.ground_track_sequence == 4);
            for (std::size_t i = 2; i < 4; ++i) {
                const auto& transfer = world.ground_tracks[i];
                assert(transfer.kind == tc::runtime::GroundKind::snow && transfer.transfer);
                assert(transfer.depth_m == 0. && transfer.opacity > 0. && transfer.opacity < first.opacity);
                assert(transfer.center.z > first.center.z + .15);
            }
            // Teleporting invalidates both old contacts and their residue.
            world.transforms.at(actor).position = {1.5, 0., 0.};
            world.rigid_bodies.at(actor).velocity = {};
            for (int i = 0; i < 20; ++i) runtime.tick(1.f/60.f);
            assert(runtime.foot_contacts().size() == 2 && runtime.foot_contacts().front().planted);
            assert(world.ground_track_sequence == 4);
            continue;
        }
        if (pose == Pose::high_pelvis) {
            // The needed drop fits one tick at 2.4 m/s. A smoothed partial
            // drop used to turn this first contact into a false release.
            for (const auto& foot : initial) {
                assert(foot.planted && foot.pelvis_drop > .02 && foot.pelvis_drop <= .04001);
                assert(near(foot.minimum_gap, .003));
            }
            runtime.tick(1.0F/60.0F);
            assert(runtime.foot_contacts().size() == 2);
            for (std::size_t side = 0; side < 2; ++side) {
                const auto& foot = runtime.foot_contacts()[side];
                assert(foot.planted && foot.plant_serial == initial[side].plant_serial);
                assert(near(rig.joints[3 + 3*side].world[14]*.01 - .08, .003));
            }
            continue;
        }
        world.transforms[deck].position.x+=.02;
        world.transforms[deck].rotation.y=7;
        world.transforms[actor].position.x-=.01;
        runtime.tick(1.0F/60.0F);
        assert(runtime.foot_contacts().size()==2);
        for(std::size_t side=0;side<2;++side){
            const auto& sample=runtime.foot_contacts()[side];
            assert(initial[side].planted&&sample.planted);
            assert(sample.actor_id==actor&&sample.support_id==deck&&!sample.support_static);
            assert(sample.support_local_center&&initial[side].support_local_center);
            assert(sample.sole_vertices==4&&near(sample.minimum_gap,.003));
            assert(near(sample.support_local_center->x,initial[side].support_local_center->x));
            assert(near(sample.support_local_center->z,initial[side].support_local_center->z));
            // Independently inspect the actual post-IK ankle instead of only its diagnostics.
            const auto& ankle=rig.joints[3+3*side].world;
            assert(near(ankle[14]*.01-.08,.003));
            assert(near(ankle[10],.01,1.e-7));
        }
        // The capsule can clear a crate while the toe overlaps its side.
        // A vertical ground ray alone would still report a perfect plant.
        collider.radius=.08;collider.half_height=.82;
        const auto wall=add_wall(runtime,"Barrier",{.23,.5,0},{.08,.5,.5});
        const auto prior_x=runtime.foot_contacts().front().sole_center.x;
        runtime.tick(1.0F/60.0F);
        assert(runtime.foot_contacts().size()==2);
        const auto& checked=runtime.foot_contacts().front();
        assert(checked.maximum_penetration<1e-4);
        assert(checked.sole_center.x<prior_x-.005);
        world.colliders.erase(wall);

        // Traverse a moving deck while both feet remain planted, then
        // leave it. Preserve vertical motion and fade the horizontal offset.
        for(int tick=0;tick<8;++tick){
            world.transforms[deck].position.x+=.02;
            runtime.tick(1.0F/60.0F);
        }
        assert(runtime.foot_contacts().size()==2);
        const auto departure=runtime.foot_contacts().front().sole_center;
        world.rigid_bodies.at(actor).velocity.y=5;
        runtime.tick(1.0F/60.0F);
        assert(runtime.foot_contacts().size()==2);
        const auto& airborne=runtime.foot_contacts().front();
        assert(!airborne.planted);
        assert(airborne.sole_center.y>departure.y+.055);
        assert(std::abs(airborne.sole_center.x-departure.x)<.11);
        // An outgoing airborne pose still has raised feet during the
        // blend. A hard reposition on a different part of the platform
        // must reset the anchors, then let vertical support resume early.
        const auto serial=initial.front().plant_serial;
        auto standing=clip;
        standing.id="standing";
        for(auto& frame:clip.pose_frames){
            for(const auto i:{2U,5U}){
                frame[i][13]=-29;
                frame[i][14]=59;
                frame[i+1][14]=28;
            }
        }
        // Descent should extend a tucked leg in time for touchdown without
        // grounding the character or dragging the platform under the actor.
        for(int frame=0;frame<6;++frame)runtime.tick(1.0F/60.0F);
        assert(world.transforms.at(actor).position.y>.45);
        world.rigid_bodies.at(actor).velocity.y=-5;
        for(int frame=0;frame<7;++frame){
            runtime.tick(1.0F/60.0F);
            if(world.transforms.at(actor).position.y>.1){
                for(const auto& sole:runtime.foot_contacts())assert(!sole.planted&&sole.minimum_gap>.09);
            }
        }
        assert(std::abs(world.transforms.at(actor).position.y)<.001);
        assert(runtime.foot_contacts().size()==2);
        for(const auto& sole:runtime.foot_contacts()){
            assert(sole.minimum_gap<.015&&sole.minimum_gap>=-.001);
        }
        world.animation_clips.emplace(standing.id,standing);
        for(auto& arg:world.tick[1].arguments)if(arg=="wait")arg="standing";
        world.transforms[actor].position={1.5,0,0};
        world.rigid_bodies.at(actor).velocity={};
        for(int frame=0;frame<4;++frame)runtime.tick(1.0F/60.0F);
        assert(runtime.foot_contacts().size()==2);
        for(const auto& sole:runtime.foot_contacts()){
            assert(sole.sole_center.x>1.2);
            assert(sole.minimum_gap<.01&&sole.minimum_gap>=-.001);
        }
        for(int frame=0;frame<30;++frame)runtime.tick(1.0F/60.0F);
        assert(runtime.foot_contacts().size()==2);
        assert(runtime.foot_contacts().front().planted);
        assert(runtime.foot_contacts().front().plant_serial>serial);
    }
    std::filesystem::remove_all(directory);
}

void moving_across_a_ramp_keeps_the_authored_level_speed() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.floor_enabled = false;
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto ramp = add_wall(runtime, "Ramp", {0.0, -0.25, 0.0}, {4.0, 0.25, 4.0});
    world.transforms[ramp].rotation.z = 30.0F;
    const auto player = world.create_entity("Player");
    world.transforms[player].position.y = 0.55;
    world.colliders[player] = Collider{};
    world.colliders[player].shape = ColliderShape::sphere;
    world.colliders[player].radius = 0.5;
    world.rigid_bodies[player] = RigidBody{};
    world.tick = {{"move", "character.move", {"Player", "5", "1000", "38", "1", "free_3d", "0.25", "0.25", "45"}}};
    runtime.tick(1.0F / 60.0F);
    runtime.set_input_axis(0.0F, 1.0F);
    runtime.tick(1.0F / 60.0F);
    assert(near(world.rigid_bodies.at(player).velocity.z, 2.2));
    runtime.set_input_axis(-1.0F, 0.0F);
    runtime.tick(1.0F / 60.0F);
    assert(near(world.rigid_bodies.at(player).velocity.x, -2.2 * std::sqrt(0.75)));
}

void character_ground_support_uses_walkable_normals_and_downward_sweep() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.floor_enabled = false;
    world.simulation_settings.gravity_meters_per_second_squared = {};
    add_wall(runtime, "Platform", {0.0, -0.25, 0.0}, {3.0, 0.25, 3.0});
    const auto player = world.create_entity("Player");
    world.transforms[player].position = {0.0, 1.0, 0.0};
    Collider capsule{};
    capsule.shape = ColliderShape::capsule;
    capsule.radius = 0.35;
    capsule.half_height = 0.65;
    capsule.half_extents = {0.35, 1.0, 0.35};
    world.colliders[player] = capsule;
    world.rigid_bodies[player] = RigidBody{};
    world.tick = {
        {"move", "character.move", {"Player", "5.5", "30", "38", "0.35", "free_3d", "0.25", "0.25", "45"}},
        {"jump", "character.jump", {"Player", "6.5", "0.1", "0.12"}},
    };
    runtime.tick(1.0F / 60.0F);
    runtime.set_jump_pressed(true);
    runtime.tick(1.0F / 60.0F);
    assert(world.rigid_bodies.at(player).velocity.y > 6.0);

    // Inside stair range but still airborne. Ground assist must not
    // teleport a descending capsule to the platform or erase its momentum.
    world.transforms[player].position.y = 1.22;
    world.rigid_bodies[player].velocity.y = -3.0;
    runtime.set_jump_pressed(false);
    runtime.tick(1.0F / 60.0F);
    assert(world.transforms.at(player).position.y > 1.15);
    assert(world.transforms.at(player).position.y < 1.19);
    assert(world.rigid_bodies.at(player).velocity.y < -2.9);

    Runtime wall_runtime;
    auto& wall_world = wall_runtime.world();
    wall_world.simulation_settings.floor_enabled = false;
    wall_world.simulation_settings.gravity_meters_per_second_squared = {};
    add_wall(wall_runtime, "Wall", {0.4, 1.0, 0.0}, {0.1, 2.0, 2.0});
    const auto airborne = wall_world.create_entity("AirbornePlayer");
    wall_world.transforms[airborne].position = {0.0, 1.0, 0.0};
    wall_world.colliders[airborne] = capsule;
    wall_world.rigid_bodies[airborne] = RigidBody{};
    wall_world.tick = {
        {"move", "character.move", {"AirbornePlayer", "5.5", "30", "38", "0.35", "free_3d", "0.25", "0.25", "45"}},
        {"jump", "character.jump", {"AirbornePlayer", "6.5", "0.1", "0.12"}},
    };
    wall_runtime.tick(1.0F / 60.0F);
    wall_runtime.set_jump_pressed(true);
    wall_runtime.tick(1.0F / 60.0F);
    assert(wall_world.rigid_bodies.at(airborne).velocity.y == 0.0);
}

void held_movement_interrupts_long_landing_pose_without_foot_slide() {
    Runtime runtime;
    auto& world = runtime.world();
    const auto player = world.create_entity("Player");
    world.transforms[player].position = {0.0, 4.0, 0.0};
    world.rigid_bodies[player] = RigidBody{};
    world.rigid_bodies[player].gravity_scale = 0.0F;
    world.colliders[player] = Collider{};
    std::vector<std::string> args{
        "Player", "idle", "walk", "run", "air", "land", "0.15", "3.4",
    };
    for (const auto& name : args) {
        if (name == "Player" || name == "0.15" || name == "3.4") continue;
        AnimationClip clip{};
        clip.id = name;
        clip.end_frame = name == "land" ? 240.0 : 30.0;
        clip.frame_rate = 24.0;
        clip.reference_speed = name == "walk" ? 2.0 : (name == "run" ? 5.0 : 0.0);
        world.animation_clips[name] = clip;
    }
    world.tick = {
        {"move", "character.move", {"Player", "5.5", "30", "38", "0.35", "free_3d", "0.25", "0.25", "45"}},
        {"locomotion", "animation.locomotion", args},
    };
    world.simulation_settings.floor_enabled = false;
    world.rigid_bodies[player].velocity.y = -2.0;
    runtime.set_input_axis(0.0F, 1.0F);
    runtime.tick(1.0F / 60.0F);
    assert(runtime.active_animation_id() == "air");

    world.simulation_settings.floor_enabled = true;
    world.transforms[player].position.y = 0.5;
    world.rigid_bodies[player].velocity = {};
    runtime.tick(1.0F / 60.0F);
    assert(runtime.active_animation_id() == "land");
    for (int frame = 0; frame < 6; ++frame) runtime.tick(1.0F / 60.0F);
    assert(runtime.active_animation_id() == "walk" || runtime.active_animation_id() == "run");
    assert(world.rigid_bodies[player].velocity.z > 0.1);
}

void trigger_overlaps_emit_stable_begin_end_lifecycle() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.simulation_settings.floor_enabled = false;
    const auto trigger = world.create_entity("CheckpointTrigger");
    world.transforms[trigger].position = {0.0, 1.0, 0.0};
    Collider trigger_collider{};
    trigger_collider.trigger = true;
    trigger_collider.layer = 4U;
    trigger_collider.mask = 2U;
    trigger_collider.half_extents = {2.0, 2.0, 2.0};
    world.colliders[trigger] = trigger_collider;
    const auto actor = world.create_entity("Runner");
    world.transforms[actor].position = {0.0, 1.0, 0.0};
    Collider actor_collider{};
    actor_collider.layer = 2U;
    actor_collider.mask = 4U;
    world.colliders[actor] = actor_collider;
    const auto ignored = world.create_entity("IgnoredLayer");
    world.transforms[ignored].position = {0.0, 1.0, 0.0};
    Collider ignored_collider{};
    ignored_collider.layer = 8U;
    world.colliders[ignored] = ignored_collider;

    runtime.tick(0.02F);
    assert(world.variables.at("CheckpointTrigger.overlap_count") == 1.0);
    assert(world.variables.at("CheckpointTrigger.overlapping") == 1.0);
    assert(world.variables.at("CheckpointTrigger.overlap_revision") == 1.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "TriggerBeginOverlap:CheckpointTrigger:Runner") != world.events.end());
    const auto first_event_count = world.events.size();
    runtime.tick(0.02F);
    assert(world.events.size() == first_event_count);
    assert(world.variables.at("CheckpointTrigger.overlap_revision") == 1.0);

    world.transforms[actor].position = {10.0, 1.0, 0.0};
    runtime.tick(0.02F);
    assert(world.variables.at("CheckpointTrigger.overlap_count") == 0.0);
    assert(world.variables.at("CheckpointTrigger.overlapping") == 0.0);
    assert(world.variables.at("CheckpointTrigger.overlap_revision") == 2.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "TriggerEndOverlap:CheckpointTrigger:Runner") != world.events.end());
}

void reset_volume_restores_spawn_transform_and_motion_state() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.simulation_settings.floor_enabled = false;
    const auto player = world.create_entity("Player");
    world.roles[player] = "player";
    world.transforms[player].position = {2.0, 1.0, -3.0};
    world.colliders[player] = Collider{};
    world.rigid_bodies[player] = RigidBody{};
    const auto volume = world.create_entity("KillVolume");
    world.roles[volume] = "reset_volume";
    world.transforms[volume].position = {0.0, -8.0, 0.0};
    Collider reset_collider{};
    reset_collider.trigger = true;
    reset_collider.half_extents = {20.0, 1.0, 20.0};
    world.colliders[volume] = reset_collider;
    runtime.begin_play();

    world.transforms[player].position = {0.0, -8.0, 0.0};
    world.rigid_bodies[player].velocity = {4.0, -8.0, 2.0};
    world.rigid_bodies[player].angular_velocity = {1.0, 2.0, 3.0};
    runtime.tick(0.0F);
    assert(near(world.transforms.at(player).position.x, 2.0));
    assert(near(world.transforms.at(player).position.y, 1.0));
    assert(near(world.transforms.at(player).position.z, -3.0));
    assert(near(world.rigid_bodies.at(player).velocity.x, 0.0));
    assert(near(world.rigid_bodies.at(player).velocity.y, 0.0));
    assert(near(world.rigid_bodies.at(player).angular_velocity.z, 0.0));
    assert(std::find(world.events.begin(), world.events.end(),
                     "TriggerBeginOverlap:KillVolume:Player") != world.events.end());
    assert(std::find(world.events.begin(), world.events.end(),
                     "CharacterReset:Player") != world.events.end());
}

void penetration_is_reported_and_resolved() {
    Runtime runtime;
    add_wall(runtime, "Overlap", {0.0, 1.0, 0.0}, {0.2, 2.0, 2.0});
    PhysicsSweepHit hit{};
    assert(runtime.sweep_capsule({0.0, 1.0, 0.0}, {1.0, 0.0, 0.0}, 0.4, 0.6, hit));
    assert(hit.start_penetrating && hit.penetration > 0.0);
    const auto move = runtime.move_capsule(
        {0.0, 1.0, 0.0}, {0.0, 0.0, 0.01}, 0.4, 0.6, 0.01, 8);
    assert(move.started_penetrating);
    assert(runtime.overlap_capsule(move.position, 0.4, 0.6).empty());
}

void invalid_queries_fail_closed() {
    Runtime runtime;
    PhysicsSweepHit hit{};
    bool rejected = false;
    try {
        static_cast<void>(runtime.sweep_capsule(
            {0.0, 0.0, 0.0}, {1.0, 0.0, 0.0}, -1.0, 0.5, hit));
    } catch (const std::invalid_argument&) {
        rejected = true;
    }
    assert(rejected);
    assert(near(runtime.world().simulation_settings.fixed_timestep_seconds, 1.0 / 120.0));
}

void a_side_hit_rotates_the_segment_about_its_joint() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.floor_enabled = false;
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto owner = add_wall(runtime, "Controller", {0,3,0}, {.2,.2,.2});
    const auto upper = add_wall(runtime, "Arm", {0,3,0}, {.05,.05,.05});
    const auto lower = add_wall(runtime, "Elbow", {0,4,0}, {.05,.05,.05});
    world.rigid_bodies[owner].kinematic = true;
    world.rigid_bodies[upper] = RigidBody{};
    world.rigid_bodies[lower] = RigidBody{};
    const tc::runtime::Matrix4 origin{1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1};
    auto tip = origin;
    tip[13] = 1;
    auto& rig = world.skeletons["arm"];
    rig.id = "arm";
    rig.joints = {{"upper","upper",-1,origin,origin,origin}, {"lower","lower",0,tip,tip,tip}};
    rig.joint_indices = {{"upper",0},{"lower",1}};
    for (const auto id : {upper, lower}) {
        PhysicalAnimationBinding binding{"arm", id == upper ? "upper" : "lower", id};
        binding.character_root = owner;
        world.physical_animation_bindings.push_back(binding);
    }
    auto& joint = world.physics_joints["elbow"];
    joint.id = "elbow";
    joint.type = tc::runtime::PhysicsJointType::cone_twist;
    joint.first = upper;
    joint.second = lower;
    joint.first_anchor = {0,1,0};
    joint.enabled = true;
    runtime.begin_play();
    runtime.tick(.02F);
    assert(runtime.enter_ragdoll("arm", owner, 0, 0));
    world.rigid_bodies.at(lower).velocity.x = 3;
    runtime.tick(.03F);
    const auto& pivot = world.transforms.at(upper);
    const auto& endpoint = world.transforms.at(lower);
    assert(pivot.rotation.z < -0.1);
    const double angle = pivot.rotation.z * 0.017453292519943295;
    assert(std::abs(pivot.position.x - std::sin(angle) - endpoint.position.x) < .001);
}

void dynamic_ragdoll_follows_pose_until_release_and_ignores_only_its_owner() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.floor_enabled = false;
    const auto owner = add_wall(runtime, "Controller", {2, 3, 0}, {.5, .5, .5});
    const auto hip = add_wall(runtime, "Pelvis", {0, -5, 0}, {.2, .2, .2}, 2U);
    world.rigid_bodies[owner].kinematic = true;
    world.rigid_bodies[hip] = RigidBody{};
    const tc::runtime::Matrix4 bind{1,0,0,0, 0,1,0,0, 0,0,1,0, .1,0,0,1};
    auto& rig = world.skeletons["model"];
    rig.id = "model";
    rig.joints = {{"hip", "hip", -1, bind, bind, bind}};
    rig.joint_indices = {{"hip", 0}};
    PhysicalAnimationBinding binding{"model", "hip", hip};
    binding.character_root = owner;
    world.physical_animation_bindings.push_back(binding);
    runtime.begin_play();
    runtime.tick(.05F);
    assert(near(world.transforms.at(hip).position.x, 2.1));
    assert(near(world.transforms.at(hip).position.y, 3));
    PhysicsRayHit ray{};
    PhysicsSweepHit sweep{};
    assert(runtime.raycast({2.1, 4, 0}, {0, -1, 0}, 2, ray, 2U) && ray.entity == hip);
    assert(!runtime.raycast({2.1, 4, 0}, {0, -1, 0}, 2, ray, 2U, owner));
    assert(runtime.sweep_capsule({2.1, 4, 0}, {0, -2, 0}, .05, .05, sweep, 2U));
    assert(!runtime.sweep_capsule({2.1, 4, 0}, {0, -2, 0}, .05, .05, sweep, 2U, owner));
    assert(runtime.overlap_capsule({2.1, 3, 0}, .05, .05, 2U).size() == 1);
    assert(runtime.overlap_capsule({2.1, 3, 0}, .05, .05, 2U, owner).empty());
    world.transforms.at(owner).position.x += 1;
    runtime.tick(.05F);
    assert(near(world.transforms.at(hip).position.x, 3.1));
    assert(!world.rigid_bodies.at(hip).kinematic);
    assert(runtime.enter_ragdoll("model", owner, 0, 0));
    auto& small_body = world.rigid_bodies.at(hip);
    small_body.mass = .01;
    small_body.velocity.z = .25;
    small_body.inertia_diagonal.y = .001;
    small_body.angular_velocity.y = 1;
    runtime.tick(.05F);
    assert(small_body.velocity.z > 0 && small_body.velocity.z < .25);
    assert(small_body.angular_velocity.y > 0 && small_body.angular_velocity.y < 1);
    assert(near(world.transforms.at(hip).position.x, 3.1));
    assert(world.transforms.at(hip).position.y < 3);
    add_wall(runtime, "Other", {3.35, 3, 0}, {.2, .2, .2});
    runtime.tick(.05F);
    assert(world.transforms.at(hip).position.x < 3.09);
    assert(world.destroy_entity(owner));
    assert(!world.colliders.contains(hip) && !world.rigid_bodies.contains(hip));
    assert(world.find_entity("Pelvis") == 0 && world.find_entity("Other") != 0);
}

void shared_ragdoll_preserves_other_actors_and_recovers_without_a_pop() {
    using tc::runtime::Matrix4;
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.simulation_settings.floor_enabled = false;
    const auto first = world.create_entity("First");
    const auto second = world.create_entity("Second");
    const auto body = world.create_entity("PelvisBody");
    world.roles[first] = "player";
    for (auto actor : {first, second, body}) world.rigid_bodies[actor] = RigidBody{};
    world.rigid_bodies[body].kinematic = true;
    world.transforms[body].position = {11, 1, 0};
    world.transforms[body].rotation.z = 180;
    world.transforms[second].position = {9, 0, 0};
    world.transforms[second].scale = {.01F,.01F,.01F};
    const Matrix4 pelvis{1,0,0,0, 0,1,0,0, 0,0,1,0, 0,100,0,1};
    const Matrix4 hand{1,0,0,0, 0,1,0,0, 0,0,1,0, 50,0,0,1};
    auto& rig = world.skeletons["rig"];
    rig.id = "rig";
    rig.joints = {{"base", "base", -1, pelvis, pelvis, pelvis},
                  {"hand", "hand", 0, hand, hand, hand}};
    rig.joint_indices = {{"base",0},{"hand",1}};
    for (const auto name : {"idle", "rise"}) {
        auto& clip = world.animation_clips[name];
        clip.id = name;
        clip.skeleton_id = "rig";
        clip.end_frame = 31.0;
    }
    PhysicalAnimationBinding binding{"rig", "base", body};
    binding.character_root = second;
    world.physical_animation_bindings.push_back(binding);
    world.begin_play = {{"second", "animation.play", {"idle","restart","Second"}},
                        {"first", "animation.play", {"idle","restart","First"}}};
    world.tick = {{"move", "animation.locomotion", {"Second","idle","idle","idle","idle","idle",".1","3"}}};
    runtime.begin_play();
    const auto pose = [&](auto id) -> const Skeleton& {
        for (const auto& actor : runtime.character_playback())
            if (actor.actor_id == id) return world.skeletons.at(actor.skeleton_id);
        throw std::runtime_error("missing ragdoll pose");
    };
    runtime.tick(.01F);
    assert(near(pose(second).joints.front().world[12], 0));
    assert(!runtime.enter_ragdoll("rig", first));
    assert(runtime.enter_ragdoll("rig", second, .1, 0));
    runtime.tick(.05F);
    const auto& hip = pose(second).joints.front().world;
    const auto& child = pose(second).joints.back().world;
    assert(near(hip[12], 100)); // Halfway to a goal two metres away.
    assert(near(std::hypot(hip[0], hip[1]), 1)); // 180 degree blend retains scale.
    assert(near(std::abs(child[13]-hip[13]), 50)); // Hand follows rotated parent.
    assert(near(pose(first).joints.front().world[12], 0));
    assert(!runtime.ragdoll_diagnostic("rig", first));
    assert(!runtime.recover_ragdoll(first, "rig"));
    assert(!runtime.recover_ragdoll(second, "rig", .1, .1, "missing", "rise"));
    assert(runtime.recover_ragdoll(second, "rig", .1, .1, "rise", "rise"));
    runtime.tick(.05F);
    assert(near(runtime.ragdoll_diagnostic("rig", second)->effective_physics_blend, .5));
    runtime.tick(.05F);
    runtime.tick(.05F);
    assert(near(runtime.ragdoll_diagnostic("rig", second)->effective_physics_blend, .25));
    for (const auto& actor : runtime.character_playback())
        assert(actor.clip == (actor.actor_id == first ? "idle" : "rise"));
    runtime.tick(.05F);
    assert(!runtime.ragdoll_diagnostic("rig", second)->movement_locked);
    assert(near(world.transforms.at(second).position.x, 11));
    assert(near(world.transforms.at(second).position.y, 0));
    assert(near(pose(second).joints.front().world[12], 0));
    assert(runtime.enter_ragdoll("rig", second, 0, 0));
    runtime.begin_play();
    assert(!runtime.ragdoll_diagnostic("rig", second));
    assert(runtime.enter_ragdoll("rig", second, 0, 0));
    world.tick.clear();
    world.destroy_entity(body);
    runtime.tick(.05F);
    assert(world.physical_animation_bindings.empty());
    assert(!runtime.ragdoll_diagnostic("rig", second));
    const auto replacement = world.create_entity("Replacement");
    world.rigid_bodies[replacement] = RigidBody{};
    binding.body = replacement;
    world.physical_animation_bindings.push_back(binding);
    assert(runtime.enter_ragdoll("rig", second, 0, 0));
    world.destroy_entity(second);
    runtime.tick(.05F);
    assert(world.physical_animation_bindings.empty());
    assert(runtime.character_playback().size() == 1);
    assert(near(pose(first).joints.front().world[12], 0));
    assert(!runtime.ragdoll_diagnostic("rig", second));
}

void ragdoll_lifecycle_locks_aligns_and_recovers() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto root = world.create_entity("Player");
    world.transforms[root].position = {0.0, 1.0, 0.0};
    world.rigid_bodies[root] = RigidBody{};
    Collider root_collider{};
    root_collider.shape = ColliderShape::capsule;
    root_collider.radius = 0.4;
    root_collider.half_height = 0.6;
    root_collider.half_extents = {0.4, 1.0, 0.4};
    world.colliders[root] = root_collider;

    const auto pelvis_body = world.create_entity("PelvisBody");
    world.transforms[pelvis_body].position = {3.0, 0.8, 2.0};
    world.transforms[pelvis_body].rotation.x = 90.0F;
    world.rigid_bodies[pelvis_body] = RigidBody{};
    Skeleton skeleton{};
    skeleton.id = "HeroSkeleton";
    SkeletonJoint pelvis{};
    pelvis.id = "pelvis";
    pelvis.rest_local = {1.0, 0.0, 0.0, 0.0,
                         0.0, 1.0, 0.0, 0.0,
                         0.0, 0.0, 1.0, 0.0,
                         3.0, 0.8, 2.0, 1.0};
    pelvis.local = pelvis.rest_local;
    pelvis.world = pelvis.rest_local;
    skeleton.joint_indices[pelvis.id] = 0U;
    skeleton.joints.push_back(pelvis);
    world.skeletons.emplace(skeleton.id, skeleton);
    AnimationClip face_up_clip{};
    face_up_clip.id = "get_up_face_up";
    face_up_clip.skeleton_id = skeleton.id;
    world.animation_clips.emplace(face_up_clip.id, face_up_clip);
    AnimationClip face_down_clip{};
    face_down_clip.id = "get_up_face_down";
    face_down_clip.skeleton_id = skeleton.id;
    world.animation_clips.emplace(face_down_clip.id, face_down_clip);
    PhysicalAnimationBinding binding{};
    binding.skeleton_id = skeleton.id;
    binding.joint_id = pelvis.id;
    binding.body = pelvis_body;
    world.physical_animation_bindings.push_back(binding);
    world.tick = {{"move", "character.move", {"Player", "5", "100", "100", "0.3", "free_3d"}}};
    runtime.set_input_axis(1.0F, 0.0F);

    assert(runtime.enter_ragdoll(skeleton.id, root, 0.1, 0.0));
    runtime.tick(0.05F);
    const auto* diagnostic = runtime.ragdoll_diagnostic(skeleton.id);
    assert(diagnostic != nullptr && diagnostic->phase == RagdollPhase::entering);
    assert(diagnostic->movement_locked && diagnostic->phase_alpha > 0.45 && diagnostic->phase_alpha < 0.55);
    assert(near(world.rigid_bodies.at(root).velocity.x, 0.0));
    runtime.tick(0.06F);
    assert(runtime.ragdoll_diagnostic(skeleton.id)->phase == RagdollPhase::ragdoll);

    assert(runtime.recover_ragdoll(
        skeleton.id, 0.1, 0.1, face_up_clip.id, face_down_clip.id));
    diagnostic = runtime.ragdoll_diagnostic(skeleton.id);
    assert(diagnostic->face_up && diagnostic->get_up_variant == "face_up");
    assert(diagnostic->selected_get_up_clip == face_up_clip.id);
    assert(!near(world.transforms.at(root).position.x, world.transforms.at(pelvis_body).position.x));
    runtime.tick(0.11F);
    assert(runtime.ragdoll_diagnostic(skeleton.id)->phase == RagdollPhase::getting_up);
    assert(near(world.transforms.at(root).position.x, world.transforms.at(pelvis_body).position.x));
    assert(near(world.transforms.at(root).position.z, world.transforms.at(pelvis_body).position.z));
    assert(runtime.active_animation_id() == face_up_clip.id);
    runtime.tick(0.11F);
    diagnostic = runtime.ragdoll_diagnostic(skeleton.id);
    assert(diagnostic->phase == RagdollPhase::active && !diagnostic->movement_locked);
    runtime.tick(0.05F);
    assert(world.rigid_bodies.at(root).velocity.x > 0.0);

    world.transforms[pelvis_body].rotation.x = -90.0F;
    assert(runtime.enter_ragdoll(skeleton.id, root, 0.0, 0.0));
    assert(runtime.recover_ragdoll(
        skeleton.id, 0.0, 0.0, face_up_clip.id, face_down_clip.id));
    assert(runtime.ragdoll_diagnostic(skeleton.id)->get_up_variant == "face_down");
    assert(runtime.ragdoll_diagnostic(skeleton.id)->selected_get_up_clip == face_down_clip.id);
}

void aligned_surfaces_follow_the_parent_through_vertical_yaw() {
    Runtime runtime;
    auto& world = runtime.world();
    const auto parent = world.create_entity("Performer");
    const auto surface = world.create_entity("Garment");
    const auto detail = world.create_entity("Badge");
    const auto fixed = world.create_entity("WorldAligned");
    world.transforms[parent].position = {2.0, 4.0, -3.0};
    world.transforms[surface] = {};
    world.transforms[detail] = {};
    world.transforms[fixed] = {};
    world.attachments[surface] = {parent};
    world.attachments[detail] = {surface};
    world.attachments[fixed] = {parent, {}, {4.0F, 7.0F, 8.0F}, false};
    runtime.begin_play();
    for (const float yaw : {90.0F, -90.0F, 125.0F, 0.0F}) {
        world.transforms[parent].rotation = {-90.0F, yaw, 0.0F};
        runtime.tick(1.0F / 60.0F);
        for (const auto entity : {surface, detail}) {
            const auto& pose = world.transforms.at(entity);
            assert(near(pose.rotation.x, -90.0) && near(pose.rotation.y, yaw) && near(pose.rotation.z, 0.0));
            assert(near(pose.position.x, 2.0) && near(pose.position.y, 4.0) && near(pose.position.z, -3.0));
        }
        const auto rotation = world.transforms.at(fixed).rotation;
        assert(near(rotation.x, 4.0) && near(rotation.y, 7.0) && near(rotation.z, 8.0));
    }
}

void vehicle_drive_accelerates_steers_and_handbrakes() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto vehicle = world.create_entity("PlayerVehicle");
    world.roles[vehicle] = "player_vehicle";
    world.rigid_bodies[vehicle] = RigidBody{};
    Collider collider{};
    collider.shape = ColliderShape::box;
    collider.half_extents = {0.95, 0.55, 2.1};
    world.colliders[vehicle] = collider;
    const auto left_headlight = world.create_entity("VehicleHeadlightLeft");
    world.roles[left_headlight] = "vehicle_headlight";
    world.lights[left_headlight].type = tc::runtime::LightType::spot;
    world.lights[left_headlight].enabled = false;
    world.attachments[left_headlight] = {vehicle, {-0.62, 0.72, 1.9}};
    const auto right_headlight = world.create_entity("VehicleHeadlightRight");
    world.roles[right_headlight] = "vehicle_headlight";
    world.lights[right_headlight].type = tc::runtime::LightType::spot;
    world.lights[right_headlight].enabled = false;
    world.attachments[right_headlight] = {vehicle, {0.62, 0.72, 1.9}};
    world.tick = {{"drive", "vehicle.drive", {
        "PlayerVehicle", "32", "14", "22", "85", "1.2", "40",
    }}};
    const auto checkpoint_one = world.create_entity("Checkpoint1");
    world.roles[checkpoint_one] = "race_checkpoint";
    world.transforms[checkpoint_one].position = {100.0, 0.0, 10.0};
    Collider checkpoint_collider{};
    checkpoint_collider.trigger = true;
    checkpoint_collider.layer = 4U;
    checkpoint_collider.mask = 1U;
    checkpoint_collider.half_extents = {3.0, 2.0, 0.6};
    world.colliders[checkpoint_one] = checkpoint_collider;
    const auto checkpoint_two = world.create_entity("Checkpoint2");
    world.roles[checkpoint_two] = "race_checkpoint";
    world.transforms[checkpoint_two].position = {100.0, 0.0, 20.0};
    world.colliders[checkpoint_two] = checkpoint_collider;
    world.tick.push_back({"trial", "race.time_trial", {"PlayerVehicle", "2.5"}});
    runtime.begin_play();

    runtime.set_vehicle_controls(1.0F, 0.0F, 0.0F);
    for (int frame = 0; frame < 60; ++frame) runtime.tick(1.0F / 60.0F);
    const double straight_speed = world.variables.at("PlayerVehicle.speed");
    assert(straight_speed > 10.0 && world.transforms.at(vehicle).position.z > 4.0);
    assert(world.variables.at("PlayerVehicle.throttle") == 1.0);
    runtime.set_vehicle_controls(0.0F, 1.0F, 0.0F);
    for (int frame = 0; frame < 12; ++frame) runtime.tick(1.0F / 60.0F);
    assert(world.variables.at("PlayerVehicle.brake") == 1.0);
    assert(world.variables.at("PlayerVehicle.speed") < straight_speed);

    runtime.set_vehicle_controls(0.7F, 0.0F, 0.7F);
    for (int frame = 0; frame < 30; ++frame) runtime.tick(1.0F / 60.0F);
    assert(world.transforms.at(vehicle).rotation.y > 1.0F);
    assert(std::fabs(world.rigid_bodies.at(vehicle).velocity.x) > 0.1);
    assert(world.variables.at("PlayerVehicle.speed_kph") > 0.0);

    const double before_handbrake = std::fabs(world.variables.at("PlayerVehicle.speed"));
    runtime.set_vehicle_controls(0.0F, 0.0F, 0.0F);
    runtime.set_jump_pressed(true);
    for (int frame = 0; frame < 20; ++frame) runtime.tick(1.0F / 60.0F);
    assert(std::fabs(world.variables.at("PlayerVehicle.speed")) < before_handbrake * 0.35);

    runtime.set_jump_pressed(false);
    runtime.set_vehicle_actions(false, true, false);
    runtime.tick(1.0F / 60.0F);
    assert(world.variables.at("PlayerVehicle.headlights") == 1.0);
    assert(world.variables.at("PlayerVehicle.headlight_count") == 2.0);
    assert(world.lights.at(left_headlight).enabled);
    assert(world.lights.at(right_headlight).enabled);
    assert(std::hypot(
        world.transforms.at(left_headlight).position.x - world.transforms.at(vehicle).position.x,
        world.transforms.at(left_headlight).position.z - world.transforms.at(vehicle).position.z) > 1.0);
    runtime.tick(1.0F / 60.0F);
    assert(world.variables.at("PlayerVehicle.headlights") == 1.0);
    runtime.set_vehicle_actions(false, false, false);
    runtime.tick(1.0F / 60.0F);
    runtime.set_vehicle_actions(false, true, false);
    runtime.tick(1.0F / 60.0F);
    assert(world.variables.at("PlayerVehicle.headlights") == 0.0);
    assert(!world.lights.at(left_headlight).enabled);
    assert(!world.lights.at(right_headlight).enabled);

    runtime.set_vehicle_actions(false, false, true);
    runtime.tick(1.0F / 60.0F);
    assert(near(world.transforms.at(vehicle).position.x, 0.0));
    assert(near(world.transforms.at(vehicle).position.z, 0.0));
    assert(near(world.rigid_bodies.at(vehicle).velocity.x, 0.0));
    assert(near(world.rigid_bodies.at(vehicle).velocity.z, 0.0));

    runtime.set_vehicle_actions(false, false, false);
    world.transforms.at(vehicle).position = world.transforms.at(checkpoint_one).position;
    runtime.tick(1.0F / 60.0F);
    runtime.tick(1.0F / 60.0F);
    assert(world.variables.at("PlayerVehicle.time_trial.checkpoint") == 1.0);
    world.transforms.at(vehicle).position = world.transforms.at(checkpoint_two).position;
    runtime.tick(1.0F / 60.0F);
    runtime.tick(1.0F / 60.0F);
    assert(world.variables.at("PlayerVehicle.time_trial.checkpoint") == 0.0);
    assert(world.variables.at("PlayerVehicle.time_trial.best_time") > 0.0);
    assert(std::find(world.events.begin(), world.events.end(), "RaceLapComplete:PlayerVehicle") != world.events.end());
}

void vehicle_suspension_probes_four_wheels_and_responds_to_uneven_ground() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    add_wall(runtime, "Ground", {0.0, -0.5, 0.0}, {20.0, 0.5, 20.0});
    add_wall(runtime, "LeftRidge", {-0.8, 0.1, 0.0}, {0.45, 0.1, 4.0});
    const auto vehicle = world.create_entity("OffroadVehicle");
    world.transforms[vehicle].position = {0.0, 0.6, 0.0};
    RigidBody body{};
    body.mass = 1500.0;
    world.rigid_bodies[vehicle] = body;
    Collider collider{};
    collider.shape = ColliderShape::box;
    collider.half_extents = {0.95, 0.55, 2.1};
    world.colliders[vehicle] = collider;
    world.tick = {{"suspension", "vehicle.suspension", {
        "OffroadVehicle", "0.34", "0.32", "0.18", "38000", "5200", "9000",
    }}};

    runtime.tick(1.0F / 60.0F);
    assert(world.variables.at("OffroadVehicle.grounded_wheels") == 4.0);
    assert(world.variables.at("OffroadVehicle.suspension_compression") > 0.0);
    assert(world.rigid_bodies.at(vehicle).velocity.y > 0.0);
    assert(std::fabs(world.rigid_bodies.at(vehicle).angular_velocity.z) > 1.0e-6);
}

void airborne_vehicle_yaws_about_its_center_of_mass() {
    for (double metres : {1., .01}) {
        Runtime runtime;
        auto& world = runtime.world();
        world.simulation_settings.meters_per_world_unit = metres;
        world.simulation_settings.floor_enabled = false;
        world.simulation_settings.gravity_meters_per_second_squared = {};
        const auto id = world.create_entity("Chassis");
        auto& pose = world.transforms[id];
        pose.position = {4., 8., 3.};
        auto& body = world.rigid_bodies[id];
        body.angular_damping = 0.f;
        auto& rig = world.vehicle_rigs[id];
        rig.center_of_mass_offset = {.15, -.3, -.65};
        for (double side : {-1., 1.}) {
            auto& wheel = rig.wheels.emplace_back();
            wheel.wheel_id = side < 0. ? "left" : "right";
            wheel.mount_position = {side * .7, 0., -1.};
        }
        runtime.begin_play();
        body.angular_velocity.y = 1.;
        for (int i = 0; i < 30; ++i) runtime.tick(1.f / 60.f);
        const auto yaw = pose.rotation.y * std::acos(-1.) / 180.;
        assert(near(yaw, .5));
        const auto& c = rig.center_of_mass_offset;
        assert(near((pose.position.x - 4.) * metres + c.x * std::cos(yaw) + c.z * std::sin(yaw), c.x, 1.e-6));
        assert(near((pose.position.z - 3.) * metres + c.z * std::cos(yaw) - c.x * std::sin(yaw), c.z, 1.e-6));
        assert(near(pose.position.y, 8.));
    }
}

void authored_vehicle_uses_contact_for_motion_and_animates_every_binding() {
    const auto suffix = std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
    const auto path = std::filesystem::temp_directory_path() / ("tc_wheels_" + suffix + ".tcruntime");
    Runtime runtime;
    std::string error;
    for (int count : {4, 6}) {
        std::ofstream file(path);
        file << "TCRUNTIME\t2\n"
             << "TRANSFORM\tSlab\t0\t-0.5\t0\t0\t0\t0\t1\t1\t1\n"
             << "COLLIDER\tSlab\t100\t0.5\t100\t0\n"
             << "GROUNDRESPONSE\tSlab\tmud\t1\t.02\t.7\t50\t2\t.15\t.07\t.05\n"
             << "TRANSFORM\tCab\t0\t0.62\t0\t0\t90\t0\t1\t1\t1\n"
             << "RIGID\tCab\t0\t0\t0\t1\t0\t1\n"
             << "COLLIDER\tCab\t0.6\t0.2\t1.8\t0\n"
             << "VEHICLERIG\tCab\t1\t1200\t32\t6500\t0.01\t0.3\t5000\t0\t-0.3\t0\n"
             << "GRAPH\ttick\tdrive\tvehicle.drive\tunit\t1\tCab\t27\t8\t8\t70\t1\t7\n"
             << "GRAPH\ttick\told\tvehicle.suspension\tunit\t2\tCab\t0.5\t0.5\t0.4\t50000\t0\t0\n";
        for (int i = 0; i < count; ++i)
            file << "VEHICLEWHEEL\tCab\tcorner" << i << '\t' << ((i % 2) ? .8 : -.8)
                 << "\t0\t" << (i < 2 ? 1.4 : i < 4 ? -1.4 : 0.)
                 << "\t0.34\t0.32\t0.18\t32000\t4200\t" << (i < 2 ? 1 : 0) << '\t' << (i < 2 ? 0 : 1)
                 << "\t1500\t" << (i < 2 ? "front" : i < 4 ? "rear" : "middle")
                 << "\tworld_static\tvisual" << i << '\n';
        for (int i = count - 1; i >= 0; --i)
            file << "TRANSFORM\tvisual" << i << "\t0\t0\t0\t0\t0\t0\t0.2\t0.68\t0.68\n"
                 << "RENDER\tvisual" << i << "\tmesh\tmat\t0.2\t0.3\t0.4\t0\t0.5\t1\n";
        file.close();
        assert(runtime.load_manifest(path, error));
        runtime.begin_play();
        auto& world = runtime.world();
        const auto id = world.find_entity("Cab");
        const auto& wheels = world.vehicle_rigs.at(id).wheels;
        assert(wheels.size() == static_cast<std::size_t>(count));
        assert(world.rigid_bodies.at(id).mass == 1200.);
        assert(world.transforms.at(id).use_physics_rotation);
        assert(!world.transforms.at(world.find_entity("Slab")).use_physics_rotation);
        assert(near(wheels.front().mount_world.x, 1.4) && near(wheels.front().mount_world.z, .8));
        assert(near(world.transforms.at(world.find_entity("visual0")).position.y, .34));
        assert(world.variables.at("Cab.grounded_wheels") == count);
        // Idle beyond the sleep delay, then apply gentle throttle below the
        // per-step sleep threshold. Even a heavy vehicle must pull away.
        for (int i = 0; i < 120; ++i) runtime.tick(1.f / 60.f);
        runtime.set_vehicle_controls(.25f, 0.f, 0.f);
        for (int i = 0; i < 18; ++i) runtime.tick(1.f / 60.f);
        assert(world.rigid_bodies.at(id).velocity.x > .2 && wheels.front().spin_angle > .05);
        runtime.set_vehicle_controls(1.f, 0.f, 0.f);
        for (int i = 0; i < 45; ++i) runtime.tick(1.f / 60.f);
        assert(world.transforms.at(id).position.x > 1.);
        assert(world.variables.at("Cab.grounded_wheels") == count);
        for (const auto& wheel : wheels) {
            const auto& mesh = world.transforms.at(world.find_entity(wheel.mesh_binding));
            assert(mesh.use_physics_rotation);
            assert(near(mesh.position.y, .34) && near(mesh.position.x, wheel.center_world.x));
            assert(near(mesh.scale.y, .68) && std::abs(mesh.rotation.x) > .01);
            assert(wheel.spin_angle > 1. && wheel.suspension_force > 0.);
            assert((wheel.drive_force > 0.) == wheel.driven);
        }
        runtime.set_vehicle_controls(.7f, 0.f, .5f);
        for (int i = 0; i < 20; ++i) runtime.tick(1.f / 60.f);
        assert(wheels[1].steering_angle > wheels[0].steering_angle && wheels[0].steering_angle > 0.);
        assert(wheels[2].steering_angle == 0. && world.rigid_bodies.at(id).angular_velocity.y > .01);
        runtime.set_vehicle_actions(false, false, true);
        runtime.tick(1.f / 60.f);
        assert(near(wheels.back().spin_angle, 0.) && near(world.transforms.at(id).position.x, 0.));
        runtime.set_vehicle_actions(false, false, false);
        runtime.set_vehicle_controls(0.f, 1.f, 0.f);
        for (int i = 0; i < 20; ++i) runtime.tick(1.f / 60.f);
        assert(near(world.transforms.at(id).position.x, 0.));
        runtime.set_vehicle_controls(-1.f, 0.f, 0.f);
        for (int i = 0; i < 20; ++i) runtime.tick(1.f / 60.f);
        assert(world.transforms.at(id).position.x < -.1 && wheels[0].spin_angle < 0.);
        auto& body = world.rigid_bodies.at(id);
        body.velocity = body.angular_velocity = {};
        body.gravity_scale = 0;
        world.transforms.at(id).position = {0., 2., 0.};
        runtime.set_vehicle_controls(1.f, 0.f, 1.f);
        runtime.tick(1.f / 60.f);
        assert(world.variables.at("Cab.grounded_wheels") == 0.);
        assert(near(body.velocity.x, 0.) && near(body.velocity.z, 0.) && near(body.angular_velocity.y, 0.));
        assert(!wheels[0].grounded && near(wheels[0].suspension_length, .50));
        const auto save = std::filesystem::path(path.string() + ".save");
        const double spin = wheels[0].spin_angle;
        assert(runtime.save(save, error));
        runtime.tick(1.f / 30.f);
        assert(!near(wheels[0].spin_angle, spin));
        const auto last_stamp = world.ground_track_sequence;
        assert(!world.ground_tracks.empty() && last_stamp >= wheels.size());
        assert(runtime.load_save(save, error));
        assert(world.ground_tracks.empty() && world.ground_track_sequence == last_stamp);
        const auto& restored = runtime.world().vehicle_rigs.at(id).wheels;
        assert(!restored.front().trail.touching && !restored.front().trail.remaining_m);
        assert(near(restored[0].spin_angle, spin) && near(restored[0].suspension_length, .50));
        std::filesystem::remove(save);
        std::ofstream(path, std::ios::app)
            << "VEHICLEDRIVE\tCab\t850\t5400\t1900\t6200\t.18\t3.6\t3.2\t.9\t1.35\t1\t11\t8\t0\t.9"
               "\t2\t3.6\t2.05\t3\t850\t145\t4000\t250\t6200\t175\n"
            << "VEHICLEABS\tCab\t.18\t.1\t2\t16\t5\n"
            << "VEHICLETCS\tCab\t.18\t.1\t2\t8\t2\n"
            << (count == 4 ? "VEHICLESPLIT\tCab\t.25\trear\t1\t.4\n"
                           : "VEHICLELOCKS\tCab\t.25\t1\trear\t.6\t.4\t1\tmiddle\t.4\t.3\t0\n");
        assert(runtime.load_manifest(path, error));
        runtime.begin_play();
        auto& rig = runtime.world().vehicle_rigs.at(runtime.world().find_entity("Cab"));
        assert(rig.drivetrain && rig.drivetrain->torque_curve.size() == 3);
        assert(rig.abs && rig.torque_split && rig.driven_axles.size() == (count == 4 ? 1U : 2U));
        assert(rig.driven_axles[0].count == 2);
        rig.wheels[0].abs_pressure = .43;
        assert(rig.traction_control && rig.torque_split->center_locked == (count == 6));
        assert(rig.torque_split->axles[0].locked == (count == 6));
        rig.gearbox = {2, 2830., .14};
        rig.gearbox.traction_multiplier = .37;
        assert(runtime.save(save, error));
        rig.gearbox = {};
        rig.wheels[0].abs_pressure = 1.;
        assert(runtime.load_save(save, error));
        auto& saved_rig = runtime.world().vehicle_rigs.at(runtime.world().find_entity("Cab"));
        assert(near(saved_rig.wheels[0].abs_pressure, .43));
        const auto& box = runtime.world().vehicle_rigs.at(runtime.world().find_entity("Cab")).gearbox;
        assert(box.gear == 2 && near(box.rpm, 2830.) && near(box.shift_remaining, .14));
        assert(near(box.traction_multiplier, .37));
        std::filesystem::remove(save);
        std::ofstream(path, std::ios::app)
            << "VEHICLEWHEEL\tCab\tcorner0\t0\t0\t0\t.3\t.2\t.1\t5000\t400\t1\t1\t10\trear\tall\t\n";
        assert(!runtime.load_manifest(path, error));
        assert(error.find("duplicate vehicle wheel") != std::string::npos && runtime.world().vehicle_rigs.empty());
    }
    std::filesystem::remove(path);
}

tc::runtime::VehicleWheel loaded_wheel_on(tc::runtime::EntityId receiver) {
    tc::runtime::VehicleWheel wheel{};
    wheel.force_ground = receiver;
    wheel.grounded = true;
    wheel.suspension_force = 3500.;
    wheel.contact_normal = {0., 1., 0.};
    wheel.tire_forward = {0., 0., 1.};
    wheel.footprint.width = .2;
    wheel.footprint.length = .12;
    return wheel;
}

void tire_marks_follow_the_deck_and_record_slip_in_both_directions() {
    Runtime runtime;
    auto& world = runtime.world();
    const auto deck = add_wall(runtime, "Snow deck", {0., -.25, 0.}, {10., .25, 10.});
    world.ground_surfaces[deck] = {tc::runtime::GroundKind::snow, .5, .02, .9, 4., 0., {.7, .8, .9}};
    const auto vehicle = world.create_entity("Vehicle");
    auto wheel = loaded_wheel_on(deck);
    const auto record = [&] { world.record_wheel_track(vehicle, wheel, 1. / 60.); };
    const auto& marks = world.ground_tracks;
    wheel.contact_point.z = .2;
    for (int i = 0; i < 60; ++i) record();
    assert(marks.size() == 1);
    assert(marks.front().shape == tc::runtime::TrackShape::tire);
    assert(marks.front().source == vehicle && marks.front().receiver == deck);
    assert(near(marks.front().width, .2) && near(marks.front().depth_m, .02));

    // The deck moves underneath the stationary local contact. The tire does not roll.
    world.transforms.at(deck).position.x = 1.25;
    world.transforms.at(deck).rotation.y = 90.;
    world.refresh_ground_tracks(0.);
    assert(near(marks.front().center.x, 1.45) && near(marks.front().center.z, 0.));
    assert(near(marks.front().forward.x, 1.));
    wheel.contact_point = {1.45, 0., 0.};
    wheel.tire_forward = {1., 0., 0.};
    record();
    assert(marks.size() == 1);

    wheel.contact_point.x += .2;
    wheel.longitudinal = 12.;
    wheel.tire.slip_ratio = -.6;
    record();
    assert(marks.size() == 2 && near(marks.back().slip, .6));
    const auto outbound = marks.back();
    wheel.contact_point.x -= .2;
    wheel.longitudinal = -12.;
    wheel.tire.slip_ratio = .1;
    wheel.tire.slip_angle = std::asin(.8);
    record();
    assert(marks.size() == 3 && near(marks.back().slip, .8));
    assert(near(marks.back().center.x, 1.55) && near(marks.back().forward.x, 1.));
    assert(near(marks.back().tread_phase, outbound.tread_phase));

    wheel.grounded = false;
    wheel.contact_point.x += 1.;
    record();
    wheel.grounded = true;
    wheel.suspension_force = 0.;
    record();
    assert(marks.size() == 3);
    wheel.suspension_force = 3500.;
    record();
    assert(marks.size() == 4 && near(marks.back().center.x, wheel.contact_point.x));
    assert(marks.back().length < .15);
    wheel.contact_point.x += 5.;
    record();
    assert(marks.size() == 5 && near(marks.back().center.x, wheel.contact_point.x));
    assert(marks.back().length < .15);
}

void paint_transfers_per_tire_and_fades_by_distance_and_age() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.meters_per_world_unit = .01;
    const auto paint = add_wall(runtime, "Paint", {0., -25., -100.}, {100., 25., 100.});
    const auto road = add_wall(runtime, "Road", {0., -25., 500.}, {100., 25., 500.});
    world.ground_surfaces[paint] = {tc::runtime::GroundKind::wet_paint, .8, .01, .9, 4., .46, {.2, .6, .4}};
    const auto vehicle = world.create_entity("Vehicle");
    auto wheel = loaded_wheel_on(paint);
    const auto record = [&] { world.record_wheel_track(vehicle, wheel, 1. / 60.); };
    const auto& marks = world.ground_tracks;
    wheel.contact_point.z = -10.;
    record();
    assert(marks.size() == 1 && !marks.front().transfer && near(marks.front().width, 20.));
    wheel.force_ground = road;
    wheel.contact_point.z = 10.;
    record();
    assert(marks.size() == 2 && marks.back().transfer && marks.back().receiver == road);
    assert(marks.back().kind == tc::runtime::GroundKind::wet_paint && near(marks.back().depth_m, 0.));
    assert(near(marks.back().color.y, .6) && marks.back().opacity < marks.front().opacity);
    auto clean = loaded_wheel_on(road);
    clean.contact_point = wheel.contact_point;
    world.record_wheel_track(vehicle, clean, 1. / 60.);
    assert(marks.size() == 2);
    for (int step = 0; step < 3; ++step) {
        wheel.contact_point.z += 20.;
        record();
    }
    assert(marks.size() == 4 && marks[1].opacity > marks[2].opacity && marks[2].opacity > marks[3].opacity);
    assert(near(wheel.trail.remaining_m, 0.));
    world.refresh_ground_tracks(3.5);
    assert(marks.size() == 4 && near(marks.front().opacity, .45));
    world.refresh_ground_tracks(.5);
    assert(marks.empty());
}

void tire_tracks_evict_the_oldest_marks_first() {
    Runtime runtime;
    auto& world = runtime.world();
    const auto road = add_wall(runtime, "Dirt", {0., -.25, 0.}, {5., .25, 1000.});
    world.ground_surfaces[road] = {tc::runtime::GroundKind::dirt, .8, .01, .9, 40., 0., {.3, .2, .1}};
    auto wheel = loaded_wheel_on(road);
    const auto vehicle = world.create_entity("Vehicle");
    wheel.longitudinal = 12.;
    constexpr auto capacity = tc::runtime::maximum_ground_tracks;
    for (std::size_t i = 0; i < capacity + 9; ++i) {
        wheel.contact_point.z = .2 * static_cast<double>(i);
        world.record_wheel_track(vehicle, wheel, 1. / 60.);
    }
    assert(world.ground_tracks.size() == capacity);
    assert(world.ground_tracks.front().sequence == 10);
    assert(world.ground_tracks.back().sequence == capacity + 9);
}

void pressurized_tires_can_ride_a_narrow_ledge() {
    const auto suffix = std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
    const auto path = std::filesystem::temp_directory_path() / ("tc_tread_" + suffix + ".tcruntime");
    Runtime runtime;
    std::string error;
    for (double edge : {1., .78, .70}) {
        std::ofstream file(path);
        file << "TCRUNTIME\t2\n"
             << "TRANSFORM\tRoad\t0\t-0.5\t0\t0\t0\t0\t1\t1\t1\n"
             << "COLLIDER\tRoad\t" << edge << "\t0.5\t100\t0\n"
             << "TRANSFORM\tCar\t0\t0.62\t0\t0\t0\t0\t1\t1\t1\n"
             << "RIGID\tCar\t0\t0\t0\t1\t0\t1\n"
             << "COLLIDER\tCar\t0.6\t0.2\t1.8\t0\n"
             << "VEHICLERIG\tCar\t1\t1200\t32\t6500\t0.01\t0.3\t5000\t0\t-0.3\t0\n";
        for (int i = 0; i < 4; ++i)
            file << "VEHICLEWHEEL\tCar\tw" << i << '\t' << (i % 2 ? .8 : -.8)
                 << "\t0\t" << (i < 2 ? 1.4 : -1.4)
                 << "\t.34\t.32\t.18\t32000\t4200\t0\t1\t1500\t" << (i < 2 ? "front" : "rear")
                 << "\tworld_static\t\t200000\t.2\t200\t200\n";
        file.close();
        assert(runtime.load_manifest(path, error));
        runtime.begin_play();
        runtime.tick(1.f / 60.f);
        const auto& rig = runtime.world().vehicle_rigs.at(runtime.world().find_entity("Car"));
        for (const auto& wheel : rig.wheels) {
            const int hits = edge == 1. ? 5 : edge == .78 ? 1 : 0;
            assert(wheel.force_patch_hits == hits && wheel.patch_hits == hits);
            assert(wheel.grounded == (hits > 0));
            assert((wheel.footprint.area > 0.) == (hits > 0));
            assert((wheel.suspension_force > 0.) == (hits > 0));
            if (hits == 1) assert(near(std::abs(wheel.contact_point.x), .8 - .2 * .85 * .25));
        }
    }
    std::filesystem::remove(path);
}

void mechanical_vehicles_follow_wishbone_arcs_and_keep_links_closed() {
    const auto suffix = std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
    const auto path = std::filesystem::temp_directory_path() / ("tc_mechanical_" + suffix + ".tcruntime");
    Runtime runtime;
    std::string error;
    for (int count : {4, 6}) {
        std::ofstream file(path);
        file << "TCRUNTIME\t2\n"
             << "TRANSFORM\tFloor\t0\t-0.5\t0\t0\t0\t0\t1\t1\t1\n"
             << "COLLIDER\tFloor\t100\t0.5\t100\t0\n"
             << "TRANSFORM\tBody\t0\t0.54\t0\t0\t0\t0\t1\t1\t1\n"
             << "RIGID\tBody\t0\t0\t0\t1\t0\t1\n"
             << "COLLIDER\tBody\t0.6\t0.2\t1.8\t0\n"
             << "VEHICLERIG\tBody\t1\t1200\t32\t6500\t0.01\t0.3\t5000\t0\t-0.3\t0\n"
             << "VEHICLELINKAGE\tBody\t.48\t.30\t.16\t.03\t.62\t.025\t23\t47\t.07840801821985524\n"
             << "GRAPH\ttick\tdrive\tvehicle.drive\tunit\t1\tBody\t27\t8\t8\t70\t1\t7\n";
        for (int i = 0; i < count; ++i) {
            file << "VEHICLEWHEEL\tBody\tw" << i << '\t' << ((i % 2) ? .8 : -.8)
                 << "\t0\t" << (i < 2 ? 1.4 : i < 4 ? -1.4 : 0.)
                 << "\t0.34\t0.32\t0.18\t32000\t4200\t" << (i < 2 ? 1 : 0)
                 << "\t1\t1500\taxle" << i / 2 << "\tworld_static\t\n";
            for (const auto* role : {"upper_arm", "lower_arm", "halfshaft", "tie_rod"}) {
                if (i >= 2 && std::string(role) == "tie_rod") continue;
                const auto name = role + std::to_string(i);
                file << "VEHICLELINK\tBody\tw" << i << '\t' << role << '\t' << name << '\n'
                     << "TRANSFORM\t" << name << "\t0\t0\t0\t0\t0\t0\t1\t.02\t.03\n"
                     << "RENDER\t" << name << "\tmesh\tmat\t0.2\t0.3\t0.4\t0\t0.5\t1\n";
            }
        }
        file.close();
        assert(runtime.load_manifest(path, error));
        runtime.begin_play();
        auto& world = runtime.world();
        const auto id = world.find_entity("Body");
        const auto& wheels = world.vehicle_rigs.at(id).wheels;
        assert(wheels.size() == static_cast<std::size_t>(count));
        // Contact at 12 cm bump. The chassis pivot and hub are 48 cm apart
        // in the transverse plane. A vertical-only hub would stretch each arm.
        const double x = .32 + std::sqrt(.48*.48 - .12*.12);
        for (const auto& wheel : wheels) {
            assert(near(std::abs(wheel.center_world.x), x, 1.e-7));
            assert(near(wheel.contact_point.x, wheel.center_world.x, 1.e-7));
            assert(near(wheel.suspension_length, .20));
            for (const auto& link : wheel.links) {
                const auto& mesh = world.transforms.at(link.mesh_entity);
                assert(mesh.use_physics_rotation && near(mesh.scale.y, .02) && near(mesh.scale.z, .03));
                if (link.kind == tc::runtime::VehicleLink::halfshaft) {
                    assert(near(mesh.scale.x, std::hypot(x - .18, .12), 1.e-6));
                    assert(near(std::abs(mesh.position.x), .5 * (x + .18)));
                } else assert(near(mesh.scale.x, .48, 1.e-6));
            }
        }
        runtime.set_vehicle_controls(.3f, 0.f, 1.f);
        runtime.tick(1.f / 60.f);
        assert(wheels[0].steering_angle > .48 && wheels[1].steering_angle > wheels[0].steering_angle);
        assert(near(wheels[0].rack_offset, wheels[1].rack_offset) && wheels[1].rack_offset < -.078);
        assert(near(wheels[2].rack_offset, 0.) && near(wheels[2].steering_angle, 0.));
        assert(near(world.transforms.at(world.find_entity("tie_rod1")).scale.x, .48, 1.e-6));
        // Re-sample on a bank. The measured hit must still be under the hub.
        world.transforms.at(world.find_entity("Floor")).rotation.z = 2.5f;
        runtime.begin_play();
        assert(wheels[1].compression > wheels[0].compression);
        // The previous turn also rolled the chassis. Check the full tire
        // radius along its local up axis, not the world-space vertical.
        const auto angles = world.transforms.at(id).rotation;
        constexpr double rad = 0.017453292519943295;
        const double rx = angles.x * rad, ry = angles.y * rad, rz = angles.z * rad;
        const WorldVector3 up{
            std::cos(rz)*std::sin(ry)*std::sin(rx) - std::sin(rz)*std::cos(rx),
            std::sin(rz)*std::sin(ry)*std::sin(rx) + std::cos(rz)*std::cos(rx),
            std::cos(ry)*std::sin(rx)};
        for (const auto& wheel : wheels) {
            assert(wheel.grounded);
            const auto& point = wheel.contact_point;
            assert(near(wheel.center_world.x, point.x + up.x * wheel.radius, 1.e-6));
            assert(near(wheel.center_world.y, point.y + up.y * wheel.radius, 1.e-6));
            assert(near(wheel.center_world.z, point.z + up.z * wheel.radius, 1.e-6));
            assert(near((point.y + .5)*std::cos(2.5*rad) - point.x*std::sin(2.5*rad), .5, 1.e-6));
        }
        std::ofstream(path, std::ios::app) << "VEHICLELINK\tBody\tw0\tlower_arm\textra\n";
        assert(!runtime.load_manifest(path, error));
        assert(error.find("Duplicate mechanical link") != std::string::npos);
    }
    std::filesystem::remove(path);
}

void driving_course_requires_contact_and_handbrake_overrides_acceleration() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto car = world.create_entity("Van");
    const auto finish = world.create_entity("Depot");
    world.roles[car] = "player_vehicle";
    world.rigid_bodies[car] = RigidBody{};
    world.colliders[car] = Collider{};
    world.transforms[finish].position = {6.0, 0.0, 12.0};
    world.colliders[finish] = Collider{};
    world.colliders[finish].trigger = true;
    world.tick = {{"drive", "vehicle.drive", {"Van", "24", "10", "14", "60", "0", "35", "Depot"}}};
    runtime.begin_play();

    runtime.set_vehicle_controls(1.0F, 0.0F, 0.0F);
    for (int frame = 0; frame < 30; ++frame) runtime.tick(1.0F / 60.0F);
    assert(world.variables.at("Van.speed") > 4.0);
    runtime.set_vehicle_actions(true, false, false);
    for (int frame = 0; frame < 30; ++frame) runtime.tick(1.0F / 60.0F);
    assert(near(world.variables.at("Van.speed"), 0.0));
    world.transforms[car].position = {0.0, 0.0, 12.0};
    for (int frame = 0; frame < 2; ++frame) runtime.tick(1.0F / 60.0F);
    assert(world.variables.at("Van.reached_course_end") == 0.0);
    world.transforms[car].position = world.transforms.at(finish).position;
    for (int frame = 0; frame < 3; ++frame) runtime.tick(1.0F / 60.0F);
    assert(world.variables.at("Van.reached_course_end") == 1.0);
    assert(std::count(world.events.begin(), world.events.end(), "VehicleCourseComplete:Van") == 1);
    runtime.set_vehicle_actions(false, false, true);
    runtime.tick(1.0F / 60.0F);
    assert(world.variables.at("Van.reached_course_end") == 0.0);
    assert(near(world.transforms.at(car).position.z, 0.0));
}

void placement_requires_a_supporting_plane_and_restores_authored_pose() {
    Runtime runtime;
    auto& world = runtime.world();
    const auto observer = world.create_entity("Observer");
    const auto statue = world.create_entity("Figurine");
    world.roles[observer] = "ar_session";
    world.roles[statue] = "ar_placeable";
    world.transforms[statue].position = {1.5, 0.5, 0.0};
    world.colliders[statue] = Collider{};
    world.colliders[statue].half_extents = {0.5, 0.25, 0.5};
    world.tick = {
        {"place", "ar.place", {"Observer", "Figurine", "1.25", "4"}},
        {"reset", "ar.reset_session", {"Observer", "Figurine"}},
    };
    runtime.begin_play();
    runtime.set_ar_actions(true, false);
    runtime.tick(1.0F / 60.0F);
    assert(world.variables.at("Observer.surface_detected") == 0.0);
    assert(!world.variables.contains("Figurine.placed"));
    assert(near(world.transforms.at(statue).position.x, 1.5));
    runtime.set_ar_actions(false, false);
    const auto surface = world.create_entity("Shelf");
    world.transforms[surface].position = {0.0, 0.4, 1.25};
    world.colliders[surface] = Collider{};
    world.colliders[surface].half_extents = {1.0, 0.1, 1.0};
    world.colliders[surface].layer = 4U;
    runtime.tick(1.0F / 60.0F);
    runtime.set_ar_actions(true, false);
    runtime.tick(1.0F / 60.0F);
    assert(world.variables.at("Observer.surface_detected") == 1.0);
    assert(world.variables.at("Figurine.placed") == 1.0);
    assert(near(world.transforms.at(statue).position.y, 0.75));
    assert(near(world.transforms.at(statue).position.z, 1.25));
    runtime.set_ar_actions(false, true);
    runtime.tick(1.0F / 60.0F);
    assert(world.variables.at("Figurine.placed") == 0.0);
    assert(near(world.transforms.at(statue).position.x, 1.5));
}

void capsule_sweeps_ignore_only_the_bearers_held_prop() {
    Runtime runtime;
    auto& world = runtime.world();
    const auto origin = world.create_entity("Rig");
    world.roles[origin] = "xr_origin";
    const auto prop = add_wall(runtime, "Parcel", {0.0, 1.0, 0.8}, {0.2, 0.2, 0.2});
    world.roles[prop] = "grabbable";
    const auto wall = add_wall(runtime, "Stop", {0.0, 1.0, 3.5}, {2.0, 1.0, 0.1});
    world.tick = {{"grab", "xr.grab", {"Rig", "1.75"}}};
    runtime.begin_play();
    const auto first_obstacle = [&](tc::runtime::EntityId bearer) {
        PhysicsSweepHit hit{};
        const bool blocked = runtime.sweep_capsule({0.0, 1.0, 0.0}, {0.0, 0.0, 5.0},
                                                  0.3, 0.6, hit, 0xFFFFFFFFU, bearer, true);
        assert(blocked);
        return hit.entity;
    };
    assert(first_obstacle(origin) == prop);
    runtime.set_xr_actions(false, true);
    runtime.tick(1.0F / 60.0F);
    assert(first_obstacle(origin) == wall);
    assert(first_obstacle(0U) == prop);
    runtime.set_xr_actions(false, false);
    runtime.tick(1.0F / 60.0F);
    assert(first_obstacle(origin) == prop);
}

void xr_fallback_teleports_and_grabs_nearby_objects() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto origin = world.create_entity("XROrigin");
    world.roles[origin] = "xr_origin";
    world.rigid_bodies[origin] = RigidBody{};
    Collider capsule{};
    capsule.shape = ColliderShape::capsule;
    capsule.radius = 0.3;
    capsule.half_height = 0.6;
    world.colliders[origin] = capsule;
    const auto cube = world.create_entity("GrabCube");
    world.roles[cube] = "grabbable";
    world.transforms[cube].position = {0.5, 0.0, 0.5};
    world.rigid_bodies[cube] = RigidBody{};
    world.tick = {
        {"teleport", "xr.teleport", {"XROrigin", "4"}},
        {"grab", "xr.grab", {"XROrigin", "6"}},
    };

    runtime.set_xr_actions(true, false);
    runtime.tick(1.0F / 60.0F);
    assert(world.transforms.at(origin).position.z > 3.9);
    assert(std::find(world.events.begin(), world.events.end(), "XRTeleport:XROrigin") != world.events.end());
    runtime.set_xr_actions(false, false);
    runtime.tick(1.0F / 60.0F);

    runtime.set_xr_actions(false, true);
    runtime.tick(1.0F / 60.0F);
    assert(near(world.transforms.at(cube).position.z, world.transforms.at(origin).position.z + 1.0));
    assert(std::find(world.events.begin(), world.events.end(), "XRGrab:GrabCube") != world.events.end());
    runtime.set_xr_actions(false, false);
    runtime.tick(1.0F / 60.0F);
    assert(std::find(world.events.begin(), world.events.end(), "XRRelease:GrabCube") != world.events.end());
}

void ar_fallback_places_objects_and_resets_session_state() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto session = world.create_entity("ARSession");
    const auto placeable = world.create_entity("PlaceableObject");
    world.tick = {
        {"place", "ar.place", {"ARSession", "PlaceableObject", "2"}},
        {"reset", "ar.reset_session", {"ARSession"}},
    };
    runtime.set_ar_actions(true, false);
    runtime.tick(1.0F / 60.0F);
    assert(near(world.transforms.at(placeable).position.z, 2.0));
    assert(world.variables.at("ARSession.placements") == 1.0);
    assert(std::find(world.events.begin(), world.events.end(), "ARPlace:PlaceableObject") != world.events.end());
    runtime.set_ar_actions(false, false);
    runtime.tick(1.0F / 60.0F);
    runtime.set_ar_actions(false, true);
    runtime.tick(1.0F / 60.0F);
    assert(world.variables.at("ARSession.placements") == 0.0);
    assert(std::find(world.events.begin(), world.events.end(), "ARSessionReset:ARSession") != world.events.end());
    assert(session != 0U);
}

void arena_hitscan_consumes_ammo_reloads_and_defeats_enemies() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto player = world.create_entity("Player");
    const auto enemy = world.create_entity("ArenaEnemy");
    world.roles[enemy] = "enemy";
    world.transforms[enemy].position = {0.0, 1.2, 10.0};
    Collider target{};
    target.shape = ColliderShape::box;
    target.half_extents = {1.0, 1.0, 1.0};
    world.colliders[enemy] = target;
    world.tick = {{"fire", "combat.fire_hitscan", {"Player", "40", "120", "10", "0.01"}}};

    runtime.set_combat_actions(true, false);
    for (int shot = 0; shot < 3; ++shot) runtime.tick(0.02F);
    assert(world.find_entity("ArenaEnemy") == 0U);
    assert(world.variables.at("Player.score") == 100.0);
    assert(world.variables.at("Player.ammo") == 7.0);
    assert(std::find(world.events.begin(), world.events.end(), "EnemyDefeated:ArenaEnemy") != world.events.end());

    runtime.set_combat_actions(false, true);
    runtime.tick(0.02F);
    assert(world.variables.at("Player.ammo") == 10.0);
    assert(std::find(world.events.begin(), world.events.end(), "WeaponReloaded:Player") != world.events.end());
    assert(player != 0U);
}

void arena_weapon_state_uses_reserve_ammo_and_timed_reload() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.create_entity("Player");
    const auto camera = world.create_entity("RuntimeCamera");
    world.cameras[camera] = Camera{};
    world.cameras[camera].field_of_view_degrees = 58.0F;
    world.tick = {
        {"weapon", "combat.weapon_state", {
            "Player", "3", "6", "0.5", "1", "RuntimeCamera", "58", "42", "72", "1.25", "0.18",
        }},
        {"fire", "combat.fire_projectile", {"Player", "10", "20", "1", "3", "0.01"}},
    };

    runtime.set_combat_actions(false, false, true);
    runtime.tick(0.1F);
    assert(near(world.cameras.at(camera).field_of_view_degrees, 50.8, 1.0e-4));
    assert(world.variables.at("Player.aiming") == 1.0);
    assert(world.variables.at("Player.aim_alpha") > 0.4);
    assert(world.variables.at("Player.spread_degrees") < 1.0);
    assert(std::find(world.events.begin(), world.events.end(), "WeaponAimStarted:Player") != world.events.end());
    runtime.set_combat_actions(false, false, false);
    runtime.tick(0.3F);
    assert(near(world.cameras.at(camera).field_of_view_degrees, 58.0, 1.0e-4));
    assert(std::find(world.events.begin(), world.events.end(), "WeaponAimEnded:Player") != world.events.end());

    runtime.set_combat_actions(true, false);
    for (int shot = 0; shot < 3; ++shot) runtime.tick(0.02F);
    assert(world.variables.at("Player.ammo") == 0.0);
    assert(world.variables.at("Player.reserve_ammo") == 6.0);

    runtime.set_combat_actions(false, true);
    runtime.tick(0.1F);
    assert(world.variables.at("Player.reloading") == 1.0);
    assert(world.variables.at("Player.ammo") == 0.0);
    assert(std::find(world.events.begin(), world.events.end(), "WeaponReloadStarted:Player") != world.events.end());

    runtime.set_combat_actions(false, false);
    runtime.tick(0.25F);
    assert(world.variables.at("Player.ammo") == 0.0);
    assert(world.variables.at("Player.reload_progress") > 0.4);
    runtime.tick(0.25F);
    assert(world.variables.at("Player.reloading") == 0.0);
    assert(world.variables.at("Player.ammo") == 3.0);
    assert(world.variables.at("Player.reserve_ammo") == 3.0);
    assert(std::find(world.events.begin(), world.events.end(), "WeaponReloaded:Player") != world.events.end());

    runtime.set_combat_actions(true, false);
    runtime.tick(0.02F);
    assert(world.variables.at("Player.ammo") == 2.0);
}

void arena_interactions_collect_weapons_launch_players_and_drive_enemy_ai() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto player = world.create_entity("Player");
    world.rigid_bodies[player] = RigidBody{};
    const auto pickup = world.create_entity("RiflePickup");
    world.roles[pickup] = "weapon_pickup";
    world.transforms[pickup].position = {0.5, 0.0, 0.0};
    const auto pad = world.create_entity("JumpPad");
    world.roles[pad] = "jump_pad";
    world.transforms[pad].position = {0.0, 0.0, 0.5};
    const auto enemy = world.create_entity("ArenaEnemy");
    world.roles[enemy] = "enemy";
    world.transforms[enemy].position = {0.0, 0.0, 8.0};
    world.rigid_bodies[enemy] = RigidBody{};
    world.tick = {
        {"interactions", "gameplay.proximity_interactions", {"Player", "1.5", "2", "12", "30"}},
        {"enemy_ai", "ai.chase", {"Player", "2.4", "1.8"}},
    };

    runtime.tick(0.1F);
    assert(world.find_entity("RiflePickup") == 0U);
    assert(world.variables.at("Player.ammo") == 30.0);
    assert(world.rigid_bodies.at(player).velocity.y > 11.0);
    assert(world.rigid_bodies.at(enemy).velocity.z < -2.3);
    assert(std::find(world.events.begin(), world.events.end(), "JumpPadLaunch:JumpPad") != world.events.end());
}

void arena_weapon_switch_preserves_each_magazine_and_applies_slot_ballistics() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.create_entity("Player");
    const auto launcher_pickup = world.create_entity("HeavyLauncherPickup");
    world.roles[launcher_pickup] = "weapon_pickup";
    world.transforms[launcher_pickup].position = {5.0, 0.0, 0.0};
    world.tick = {
        {"inventory", "combat.weapon_inventory", {
            "Player", "starter_rifle", "30", "120", "heavy_launcher", "6", "18", "80", "22", "0.75", "0",
        }},
        {"pickup", "combat.weapon_pickup", {"Player", "HeavyLauncherPickup", "heavy_launcher", "1.5"}},
        {"weapon", "combat.weapon_state", {"Player", "30", "120", "0.5", "1"}},
        {"fire", "combat.fire_projectile", {"Player", "34", "42", "3", "30", "0.12"}},
    };

    runtime.set_combat_actions(true, false);
    runtime.tick(0.02F);
    runtime.set_combat_actions(false, false);
    assert(world.variables.at("Player.ammo") == 29.0);
    runtime.set_combat_weapon_switch(1);
    runtime.tick(0.02F);
    assert(world.variables.at("Player.weapon_index") == 0.0);
    assert(world.variables.at("Player.weapon_count") == 1.0);
    assert(world.variables.at("Player.ammo") == 29.0);

    world.transforms.at(launcher_pickup).position = {};
    runtime.tick(0.02F);
    assert(world.variables.at("Player.weapon_index") == 1.0);
    assert(world.variables.at("Player.weapon_number") == 2.0);
    assert(world.variables.at("Player.weapon_count") == 2.0);
    assert(world.variables.at("Player.ammo") == 6.0);
    assert(world.variables.at("Player.reserve_ammo") == 18.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "WeaponAcquired:Player:heavy_launcher") != world.events.end());
    assert(world.find_entity("HeavyLauncherPickup") == 0U);

    runtime.set_combat_actions(true, false);
    runtime.tick(0.02F);
    runtime.set_combat_actions(false, false);
    assert(world.variables.at("Player.ammo") == 5.0);
    assert(std::any_of(world.roles.begin(), world.roles.end(), [&](const auto& row) {
        if (row.second != "projectile" || !world.rigid_bodies.contains(row.first)) return false;
        const auto& velocity = world.rigid_bodies.at(row.first).velocity;
        return near(std::hypot(velocity.x, velocity.z), 22.0, 0.1);
    }));

    runtime.set_combat_weapon_switch(-1);
    runtime.tick(0.02F);
    assert(world.variables.at("Player.weapon_index") == 0.0);
    assert(world.variables.at("Player.ammo") == 29.0);
}

void arena_projectiles_spawn_travel_collide_damage_and_cleanup(bool custom_appearance=false) {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.create_entity("Player");
    const auto enemy = world.create_entity("ProjectileEnemy");
    world.roles[enemy] = "enemy";
    world.transforms[enemy].position = {0.0, 1.2, 5.0};
    Collider target{};
    target.shape = ColliderShape::box;
    target.half_extents = {0.75, 0.75, 0.75};
    world.colliders[enemy] = target;
    world.tick = {
        {"projectile", "combat.fire_projectile", {
            "Player", "120", "42", "3", "10", "0.12",
        }},
        {"respawn", "ai.respawn_enemy", {"ProjectileEnemy", "0", "1.2", "5", "100", "0.06"}},
    };
    if (custom_appearance) {
        auto& skin = world.renderables[enemy];
        skin.mesh_asset = "patrol_mesh";
        skin.material_asset = "uniform";
        skin.roughness = 0.61F;
    }
    runtime.begin_play();

    runtime.set_combat_actions(true, false);
    runtime.tick(0.02F);
    runtime.set_combat_actions(false, false);
    assert(world.variables.at("Player.ammo") == 9.0);
    assert(std::any_of(world.roles.begin(), world.roles.end(), [](const auto& row) {
        return row.second == "projectile";
    }));
    for (int frame = 0; frame < 12 && world.find_entity("ProjectileEnemy") != 0U; ++frame)
        runtime.tick(0.02F);
    assert(world.find_entity("ProjectileEnemy") == 0U);
    assert(world.variables.at("Player.score") == 100.0);
    assert(!std::any_of(world.roles.begin(), world.roles.end(), [](const auto& row) {
        return row.second == "projectile";
    }));
    assert(std::find_if(world.events.begin(), world.events.end(), [](const std::string& event) {
        return event.rfind("ProjectileSpawned:", 0) == 0;
    }) != world.events.end());
    for (int frame = 0; frame < 4 && world.find_entity("ProjectileEnemy") == 0U; ++frame)
        runtime.tick(0.02F);
    const auto respawned_enemy = world.find_entity("ProjectileEnemy");
    assert(respawned_enemy != 0U);
    assert(world.roles.at(respawned_enemy) == "enemy");
    assert(world.colliders.contains(respawned_enemy));
    assert(world.rigid_bodies.contains(respawned_enemy));
    assert(world.renderables.contains(respawned_enemy));
    const auto& surface = world.renderables.at(respawned_enemy);
    assert(surface.mesh_asset == (custom_appearance ? "patrol_mesh" : "builtin:cube"));
    if (custom_appearance) {
        assert(surface.material_asset == "uniform");
        assert(surface.roughness == 0.61F);
    }
    assert(near(world.transforms.at(respawned_enemy).scale.y, 1.8));
    assert(world.variables.at("ProjectileEnemy.health") == 100.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "EnemyRespawned:ProjectileEnemy") != world.events.end());
}

void arena_match_ends_by_score_and_restarts_cleanly() {
    Runtime runtime;
    auto& world = runtime.world();
    world.create_entity("Player");
    world.tick = {{"match", "gameplay.arena_match", {"Player", "10", "200", "0.1"}}};

    runtime.tick(0.04F);
    assert(near(world.variables.at("Player.match_remaining"), 9.96, 1.0e-5));
    assert(world.variables.at("Player.match_over") == 0.0);
    world.variables["Player.score"] = 200.0;
    runtime.tick(0.02F);
    assert(world.variables.at("Player.match_over") == 1.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "MatchEnded:Player:score_limit") != world.events.end());

    runtime.tick(0.04F);
    assert(world.variables.at("Player.match_over") == 1.0);
    assert(world.variables.at("Player.match_restart_remaining") > 0.05);
    runtime.tick(0.07F);
    assert(world.variables.at("Player.match_over") == 0.0);
    assert(world.variables.at("Player.score") == 0.0);
    assert(world.variables.at("Player.match_remaining") == 10.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "MatchRestarted:Player") != world.events.end());
}

void arena_player_damage_death_respawn_and_protection_execute_natively() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto player = world.create_entity("Player");
    world.rigid_bodies[player] = RigidBody{};
    const auto enemy = world.create_entity("ArenaEnemy");
    world.roles[enemy] = "enemy";
    world.transforms[enemy].position = {0.0, 0.0, 1.0};
    world.colliders[enemy] = Collider{};
    const auto unsafe_spawn = world.create_entity("UnsafeSpawn");
    world.roles[unsafe_spawn] = "player_spawn";
    world.transforms[unsafe_spawn].position = {0.0, 0.0, 1.2};
    const auto safe_spawn = world.create_entity("SafeSpawn");
    world.roles[safe_spawn] = "player_spawn";
    world.transforms[safe_spawn].position = {4.0, 0.0, 1.0};
    const auto exposed_spawn = world.create_entity("ExposedFarSpawn");
    world.roles[exposed_spawn] = "player_spawn";
    world.transforms[exposed_spawn].position = {-8.0, 0.0, 1.0};
    const auto cover = world.create_entity("SpawnCover");
    world.transforms[cover].position = {2.0, 0.8, 1.0};
    Collider cover_collider{};
    cover_collider.half_extents = {0.3, 1.5, 1.5};
    world.colliders[cover] = cover_collider;
    const auto blocked_spawn = world.create_entity("BlockedSpawn");
    world.roles[blocked_spawn] = "player_spawn";
    world.transforms[blocked_spawn].position = {20.0, 0.0, 1.0};
    const auto blockage = world.create_entity("SpawnBlockage");
    world.transforms[blockage].position = world.transforms[blocked_spawn].position;
    world.colliders[blockage] = Collider{};
    world.tick = {
        {"attack", "ai.melee_attack", {"Player", "1.8", "60", "0.01"}},
        {"respawn", "gameplay.player_respawn", {"Player", "100", "0.05", "0.1", "4", "2", "-3"}},
    };

    runtime.tick(0.02F);
    assert(world.variables.at("Player.health") == 40.0);
    runtime.tick(0.02F);
    assert(world.variables.at("Player.health") == 0.0);
    assert(world.variables.at("Player.alive") == 0.0);
    assert(world.variables.at("Player.deaths") == 1.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "PlayerDefeated:Player") != world.events.end());
    runtime.tick(0.02F);
    runtime.tick(0.02F);
    const auto health_after_respawn = world.variables.at("Player.health");
    assert(health_after_respawn == 100.0);
    assert(world.variables.at("Player.alive") == 1.0);
    assert(world.variables.at("Player.respawn_invulnerability") > 0.09);
    assert(near(world.transforms.at(player).position.x, 4.0));
    assert(near(world.transforms.at(player).position.z, 1.0));
    assert(world.variables.at("Player.spawn_safety_distance") >= 4.0);
    assert(world.variables.at("Player.spawn_visible_enemies") == 0.0);
    assert(world.variables.at("Player.spawn_blocked_candidates") >= 2.0);
    runtime.tick(0.02F);
    assert(world.variables.at("Player.health") == health_after_respawn);
    assert(std::find(world.events.begin(), world.events.end(),
                     "PlayerRespawned:Player") != world.events.end());
    assert(std::find(world.events.begin(), world.events.end(),
                     "PlayerSpawnSelected:Player:SafeSpawn") != world.events.end());
}

void arena_ranged_enemy_respects_cover_cooldown_and_spawn_protection() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto player = world.create_entity("Player");
    world.colliders[player] = Collider{};
    const auto attacker = world.create_entity("RangedEnemy");
    world.roles[attacker] = "enemy";
    world.transforms[attacker].position = {0.0, 0.0, 8.0};
    world.colliders[attacker] = Collider{};
    const auto cover = world.create_entity("Cover");
    world.transforms[cover].position = {0.0, 1.2, 4.0};
    Collider cover_collider{};
    cover_collider.half_extents = {1.0, 2.0, 0.25};
    world.colliders[cover] = cover_collider;
    world.tick = {
        {"projectiles", "combat.fire_projectile", {"Player", "34", "42", "3", "30", "0.12"}},
        {"ranged", "ai.ranged_attack", {"RangedEnemy", "Player", "30", "14", "1.25", "18"}},
    };

    runtime.tick(0.02F);
    assert(world.variables.at("RangedEnemy.has_line_of_sight") == 0.0);
    assert(!world.variables.contains("Player.health"));
    world.transforms[cover].position.x = 6.0;
    runtime.tick(0.02F);
    assert(world.variables.at("RangedEnemy.has_line_of_sight") == 1.0);
    assert(!world.variables.contains("Player.health"));
    assert(world.variables.at("RangedEnemy.ranged_cooldown") > 1.2);
    assert(std::find(world.events.begin(), world.events.end(),
                     "EnemyRangedAttack:RangedEnemy:Player") != world.events.end());
    assert(std::find_if(world.events.begin(), world.events.end(), [](const std::string& event) {
        return event.rfind("EnemyProjectileSpawned:", 0) == 0;
    }) != world.events.end());
    for (int frame = 0; frame < 30 && !world.variables.contains("Player.health"); ++frame)
        runtime.tick(0.02F);
    assert(world.variables.at("Player.health") == 86.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "EnemyProjectileHit:RangedEnemy:Player") != world.events.end());
    world.variables["Player.respawn_invulnerability"] = 2.0;
    runtime.tick(2.0F);
    assert(world.variables.at("Player.health") == 86.0);
}

void arena_ranged_enemy_leads_moving_targets() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto player = world.create_entity("Player");
    world.rigid_bodies[player] = RigidBody{};
    world.rigid_bodies[player].velocity = {3.0, 0.0, 0.0};
    const auto attacker = world.create_entity("RangedEnemy");
    world.roles[attacker] = "enemy";
    world.transforms[attacker].position = {0.0, 0.0, 10.0};
    world.tick = {{"ranged", "ai.ranged_attack", {
        "RangedEnemy", "Player", "30", "14", "1.25", "18",
    }}};

    runtime.tick(0.02F);
    assert(world.variables.at("RangedEnemy.lead_seconds") > 0.5);
    const auto projectile = std::find_if(world.roles.begin(), world.roles.end(), [](const auto& row) {
        return row.second == "enemy_projectile";
    });
    assert(projectile != world.roles.end());
    assert(world.rigid_bodies.at(projectile->first).velocity.x > 2.5);
    assert(world.rigid_bodies.at(projectile->first).velocity.z < -17.0);
}

void arena_ranged_enemy_advances_holds_and_retreats_to_preserve_range() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.create_entity("Player");
    const auto attacker = world.create_entity("RangedEnemy");
    world.roles[attacker] = "enemy";
    world.rigid_bodies[attacker] = RigidBody{};
    world.tick = {{"spacing", "ai.keep_range", {
        "RangedEnemy", "Player", "6", "8", "3",
    }}};

    world.transforms[attacker].position = {0.0, 0.0, 10.0};
    runtime.tick(0.02F);
    assert(world.variables.at("RangedEnemy.range_state") == 1.0);
    assert(world.rigid_bodies.at(attacker).velocity.z < -2.9);

    world.transforms[attacker].position = {0.0, 0.0, 7.0};
    runtime.tick(0.02F);
    assert(world.variables.at("RangedEnemy.range_state") == 0.0);
    assert(std::abs(world.rigid_bodies.at(attacker).velocity.z) < 1.0e-6);

    world.transforms[attacker].position = {0.0, 0.0, 3.0};
    runtime.tick(0.02F);
    assert(world.variables.at("RangedEnemy.range_state") == -1.0);
    assert(world.rigid_bodies.at(attacker).velocity.z > 2.9);

    const auto obstacle = world.create_entity("RangeObstacle");
    world.transforms[obstacle].position = {0.0, 0.5, 9.2};
    Collider obstacle_collider{};
    obstacle_collider.half_extents = {0.4, 0.75, 0.3};
    world.colliders[obstacle] = obstacle_collider;
    world.transforms[attacker].position = {0.0, 0.0, 10.0};
    runtime.tick(0.02F);
    assert(world.variables.at("RangedEnemy.range_state") == 2.0);
    assert(world.variables.at("RangedEnemy.avoidance_active") == 1.0);
    assert(world.rigid_bodies.at(attacker).velocity.x > 2.9);
    assert(std::abs(world.rigid_bodies.at(attacker).velocity.z) < 1.0e-6);
}

void arena_ranged_enemy_perception_detects_remembers_and_loses_targets() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto player = world.create_entity("Player");
    world.colliders[player] = Collider{};
    const auto attacker = world.create_entity("RangedEnemy");
    world.roles[attacker] = "enemy";
    world.transforms[attacker].position = {0.0, 0.0, 10.0};
    world.rigid_bodies[attacker] = RigidBody{};
    world.colliders[attacker] = Collider{};
    world.tick = {
        {"perception", "ai.perception", {"RangedEnemy", "Player", "30", "0.5"}},
        {"spacing", "ai.keep_range", {"RangedEnemy", "Player", "6", "8", "3"}},
        {"ranged", "ai.ranged_attack", {"RangedEnemy", "Player", "30", "14", "0.1", "18"}},
    };

    runtime.tick(0.02F);
    assert(world.variables.at("RangedEnemy.target_visible") == 1.0);
    assert(world.variables.at("RangedEnemy.target_known") == 1.0);
    assert(world.variables.at("RangedEnemy.perception_state") == 2.0);
    assert(world.variables.at("RangedEnemy.perception_memory") > 0.49);
    assert(std::find(world.events.begin(), world.events.end(),
                     "TargetDetected:RangedEnemy:Player") != world.events.end());

    const auto cover = world.create_entity("PerceptionCover");
    world.transforms[cover].position = {0.0, 0.8, 5.0};
    Collider cover_collider{};
    cover_collider.half_extents = {1.0, 2.0, 0.25};
    world.colliders[cover] = cover_collider;
    runtime.tick(0.1F);
    assert(world.variables.at("RangedEnemy.target_visible") == 0.0);
    assert(world.variables.at("RangedEnemy.target_known") == 1.0);
    assert(world.variables.at("RangedEnemy.perception_state") == 1.0);
    assert(world.variables.at("RangedEnemy.perception_memory") > 0.39);

    runtime.tick(0.5F);
    assert(world.variables.at("RangedEnemy.target_visible") == 0.0);
    assert(world.variables.at("RangedEnemy.target_known") == 0.0);
    assert(world.variables.at("RangedEnemy.perception_state") == 0.0);
    assert(world.variables.at("RangedEnemy.perception_memory") == 0.0);
    assert(world.variables.at("RangedEnemy.range_state") == 3.0);
    assert(std::abs(world.rigid_bodies.at(attacker).velocity.x) < 1.0e-6);
    assert(std::abs(world.rigid_bodies.at(attacker).velocity.z) < 1.0e-6);
    assert(std::find(world.events.begin(), world.events.end(),
                     "TargetLost:RangedEnemy:Player") != world.events.end());
    const auto attacks_after_loss = std::count(
        world.events.begin(), world.events.end(), "EnemyRangedAttack:RangedEnemy:Player");
    runtime.tick(0.2F);
    assert(std::count(world.events.begin(), world.events.end(),
                      "EnemyRangedAttack:RangedEnemy:Player") == attacks_after_loss);
}

void ai_perception_respects_fov_hearing_and_last_known_position() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto player = world.create_entity("Player");
    world.rigid_bodies[player] = RigidBody{};
    world.colliders[player] = Collider{};
    const auto observer = world.create_entity("Observer");
    world.transforms[observer].position = {0.0, 0.0, 10.0};
    world.rigid_bodies[observer] = RigidBody{};
    world.tick = {
        {"perception", "ai.perception", {"Observer", "Player", "30", "0.5", "90", "6", "0.75"}},
        {"spacing", "ai.keep_range", {"Observer", "Player", "6", "8", "3"}},
    };

    runtime.tick(0.02F);
    assert(world.variables.at("Observer.target_visible") == 0.0);
    assert(world.variables.at("Observer.target_heard") == 0.0);
    assert(world.variables.at("Observer.target_known") == 0.0);

    world.transforms[observer].rotation.y = 180.0F;
    runtime.tick(0.02F);
    assert(world.variables.at("Observer.target_visible") == 1.0);
    assert(world.variables.at("Observer.perception_stimulus") == 2.0);

    const auto cover = world.create_entity("HearingCover");
    world.transforms[cover].position = {0.0, 0.8, 7.5};
    Collider cover_collider{};
    cover_collider.half_extents = {1.0, 2.0, 0.25};
    world.colliders[cover] = cover_collider;
    world.transforms[player].position = {0.0, 0.0, 5.0};
    world.rigid_bodies[player].velocity.x = 1.0;
    runtime.tick(0.02F);
    assert(world.variables.at("Observer.target_visible") == 0.0);
    assert(world.variables.at("Observer.target_heard") == 1.0);
    assert(world.variables.at("Observer.perception_stimulus") == 1.0);
    assert(near(world.variables.at("Observer.last_known_target_z"), 5.0));

    world.transforms[observer].rotation.y = 0.0F;
    world.transforms[player].position = {0.0, 0.0, -20.0};
    world.rigid_bodies[player].velocity = {};
    runtime.tick(0.1F);
    assert(world.variables.at("Observer.target_visible") == 0.0);
    assert(world.variables.at("Observer.target_heard") == 0.0);
    assert(world.variables.at("Observer.target_known") == 1.0);
    assert(near(world.variables.at("Observer.last_known_target_z"), 5.0));
    assert(world.rigid_bodies.at(observer).velocity.z > 2.9);
}

void ai_navigation_routes_replans_and_stops_at_target() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.navigation_settings = {true, -2.0, -5.0, 12.0, 5.0, 0.5, 0.35};
    const auto actor = world.create_entity("Navigator");
    world.roles[actor] = "enemy";
    world.rigid_bodies[actor] = RigidBody{};
    NavigationAgentProfile profile{};
    profile.radius = 0.35;
    world.navigation_agents[actor] = profile;
    const auto target = world.create_entity("Target");
    world.transforms[target].position = {10.0, 0.0, 0.0};
    const auto obstacle = world.create_entity("NavigationCover");
    world.transforms[obstacle].position = {5.0, 0.0, 0.0};
    world.colliders[obstacle] = Collider{};
    world.colliders[obstacle].half_extents = {1.0, 1.0, 2.0};
    world.navigation_obstacles.insert(obstacle);
    world.tick = {{"navigate", "ai.navigate_to", {
        "Navigator", "Target", "3", "0.5", "0.75",
    }}};

    runtime.tick(0.02F);
    assert(world.variables.at("Navigator.navigation_path_active") == 1.0);
    assert(world.variables.at("Navigator.navigation_remaining_waypoints") >= 1.0);
    assert(world.variables.at("Navigator.navigation_raw_waypoints") > 1.0);
    assert(std::abs(world.rigid_bodies.at(actor).velocity.z) > 0.1);
    assert(std::find(world.events.begin(), world.events.end(),
                     "AINavigationPathSet:Navigator:Target") != world.events.end());

    world.transforms[target].position = {10.0, 0.0, 3.0};
    runtime.tick(0.02F);
    assert(world.variables.at("Navigator.navigation_replans") == 1.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "AINavigationPathReplanned:Navigator:Target") != world.events.end());

    world.transforms[actor].position = {10.0, 0.0, 2.75};
    world.rigid_bodies[actor].velocity = {2.0, 0.0, 2.0};
    runtime.tick(0.02F);
    assert(world.variables.at("Navigator.navigation_arrived") == 1.0);
    assert(world.variables.at("Navigator.navigation_path_active") == 0.0);
    assert(std::abs(world.rigid_bodies.at(actor).velocity.x) < 1.0e-6);
    assert(std::abs(world.rigid_bodies.at(actor).velocity.z) < 1.0e-6);
}

void ai_patrol_advances_waits_and_loops_waypoints() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto actor = world.create_entity("Patroller");
    world.rigid_bodies[actor] = RigidBody{};
    world.tick = {{"patrol", "ai.patrol", {
        "Patroller", "2", "0.2", "0.1", "1",
        "0", "0", "0", "2", "0", "0",
    }}};

    runtime.tick(0.02F);
    assert(world.variables.at("Patroller.patrol_index") == 0.0);
    assert(world.variables.at("Patroller.patrol_state") == 2.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "PatrolWaypointReached:Patroller:0") != world.events.end());
    runtime.tick(0.05F);
    assert(world.variables.at("Patroller.patrol_wait_seconds") > 0.04);
    runtime.tick(0.06F);
    runtime.tick(0.02F);
    assert(world.variables.at("Patroller.patrol_index") == 1.0);
    assert(world.variables.at("Patroller.patrol_state") == 1.0);
    assert(world.rigid_bodies.at(actor).velocity.x > 1.9);

    world.transforms[actor].position = {2.0, 0.0, 0.0};
    runtime.tick(0.02F);
    assert(std::find(world.events.begin(), world.events.end(),
                     "PatrolLooped:Patroller") != world.events.end());
}

void ai_guard_patrols_chases_investigates_and_resumes_patrol() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto guard = world.create_entity("Guard");
    world.rigid_bodies[guard] = RigidBody{};
    const auto target = world.create_entity("Target");
    world.transforms[target].position = {4.0, 0.0, 0.0};
    BehaviorTree tree{"GuardDecision", "Guard", "root", {}};
    tree.nodes.emplace("root", BehaviorNode{"root", "selector", 0.0, 0.0,
        {"chase", "investigate", "patrol"}, {}});
    tree.nodes.emplace("chase", BehaviorNode{"chase", "action", 3.0, 100.0, {},
        {{"Guard.target_visible", "greater", 0.5}}});
    tree.nodes.emplace("investigate", BehaviorNode{"investigate", "action", 2.0, 50.0, {}, {
        {"Guard.has_last_known_target", "greater", 0.5},
        {"Guard.investigation_arrived", "less", 0.5},
    }});
    tree.nodes.emplace("patrol", BehaviorNode{"patrol", "action", 1.0, 10.0, {}, {}});
    world.behavior_trees.emplace(tree.id, std::move(tree));
    world.tick = {
        {"decision", "ai.evaluate_behavior", {"GuardDecision"}},
        {"guard", "ai.guard_behavior", {
            "Guard", "Target", "2", "0.5", "0.25", "0",
            "-2", "0", "0", "2", "0", "0",
        }},
    };

    runtime.tick(0.02F);
    assert(world.variables.at("Guard.behavior_action") == 1.0);
    assert(world.variables.at("Guard.behavior_state") == 1.0);
    assert(world.rigid_bodies.at(guard).velocity.x < -1.9);

    world.variables["Guard.target_visible"] = 1.0;
    runtime.tick(0.02F);
    assert(world.variables.at("Guard.behavior_action") == 3.0);
    assert(world.variables.at("Guard.behavior_state") == 3.0);
    assert(world.rigid_bodies.at(guard).velocity.x > 1.9);

    world.variables["Guard.target_visible"] = 0.0;
    world.variables["Guard.last_known_target_x"] = 4.0;
    world.variables["Guard.last_known_target_y"] = 0.0;
    world.variables["Guard.last_known_target_z"] = 0.0;
    world.variables["Guard.has_last_known_target"] = 1.0;
    runtime.tick(0.02F);
    assert(world.variables.at("Guard.behavior_action") == 2.0);
    assert(world.variables.at("Guard.behavior_state") == 2.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "InvestigationStarted:Guard") != world.events.end());

    world.transforms[guard].position = {3.75, 0.0, 0.0};
    runtime.tick(0.02F);
    assert(world.variables.at("Guard.investigation_arrived") == 1.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "InvestigationCompleted:Guard") != world.events.end());
    runtime.tick(0.02F);
    assert(world.variables.at("Guard.behavior_action") == 1.0);
    assert(world.variables.at("Guard.behavior_state") == 1.0);
}

void ai_utility_behavior_selects_highest_scoring_passing_action() {
    Runtime runtime;
    auto& world = runtime.world();
    world.create_entity("UtilityAgent");
    BehaviorTree tree{"UtilityDecision", "UtilityAgent", "root", {}};
    tree.nodes.emplace("root", BehaviorNode{"root", "utility_selector", 0.0, 0.0,
        {"safe", "urgent", "blocked"}, {}});
    tree.nodes.emplace("safe", BehaviorNode{"safe", "action", 1.0, 10.0, {}, {}});
    tree.nodes.emplace("urgent", BehaviorNode{"urgent", "action", 2.0, 25.0, {},
        {{"UtilityAgent.alert", "greater_equal", 1.0}}});
    tree.nodes.emplace("blocked", BehaviorNode{"blocked", "action", 3.0, 100.0, {},
        {{"UtilityAgent.blocked", "equal", 1.0}}});
    world.behavior_trees.emplace(tree.id, std::move(tree));
    world.tick = {{"decision", "ai.evaluate_behavior", {"UtilityDecision"}}};

    runtime.tick(0.02F);
    assert(world.variables.at("UtilityAgent.behavior_action") == 1.0);
    assert(world.variables.at("UtilityAgent.behavior_score") == 10.0);
    world.variables["UtilityAgent.alert"] = 1.0;
    runtime.tick(0.02F);
    assert(world.variables.at("UtilityAgent.behavior_action") == 2.0);
    assert(world.variables.at("UtilityAgent.behavior_score") == 25.0);
    assert(world.variables.at("UtilityAgent.behavior_nodes_visited") == 4.0);
    assert(world.variables.at("UtilityAgent.behavior_decision_revision") == 2.0);
}

void ai_environment_query_selects_reachable_cover_deterministically() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.navigation_settings = {true, -20.0, -20.0, 20.0, 20.0, 0.5, 0.45};
    const auto actor = world.create_entity("QueryAgent");
    world.transforms[actor].position = {-6.0, 0.0, 8.0};
    const auto target = world.create_entity("QueryTarget");
    world.transforms[target].position = {0.0, 0.0, 0.0};
    const auto cover = world.create_entity("QueryCover");
    world.transforms[cover].position = {3.5, 0.0, 3.0};
    Collider cover_collider{};
    cover_collider.half_extents = {1.0, 1.0, 1.5};
    world.colliders[cover] = cover_collider;
    world.navigation_obstacles.insert(cover);
    EnvironmentQuery query{"CoverQuery", "QueryAgent", "QueryTarget", "best", {}, {}};
    query.generators.push_back(EnvironmentQueryGenerator{
        "navigation_obstacle_edges", 30.0, 16U, 0.75,
    });
    query.tests.push_back(EnvironmentQueryTest{"reachable", "", 15.0, 0.0, true});
    query.tests.push_back(EnvironmentQueryTest{"cover", "QueryTarget", 100.0, 0.0, true});
    query.tests.push_back(EnvironmentQueryTest{"distance", "QueryAgent", 10.0, 8.0, false});
    world.environment_queries.emplace(query.id, std::move(query));
    world.tick = {
        {"query", "ai.evaluate_environment_query", {"CoverQuery"}},
        {"move", "ai.move_to_environment_query", {"CoverQuery", "3.2", "0.75", "0.75"}},
    };

    runtime.tick(0.02F);
    assert(world.variables.at("QueryAgent.query_found") == 1.0);
    assert(world.variables.at("QueryAgent.query_candidates") == 16.0);
    assert(world.variables.at("QueryAgent.query_passing") >= 1.0);
    assert(world.variables.at("QueryAgent.query_score") > 115.0);
    assert(world.variables.at("QueryAgent.query_revision") == 1.0);
    assert(world.variables.at("QueryAgent.query_move_active") == 1.0);
    assert(world.variables.at("QueryAgent.query_move_failed") == 0.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "EnvironmentQuerySelected:QueryAgent:CoverQuery") != world.events.end());
    const double selected_x = world.variables.at("QueryAgent.query_result_x");
    const double selected_z = world.variables.at("QueryAgent.query_result_z");
    runtime.tick(0.02F);
    assert(near(world.variables.at("QueryAgent.query_result_x"), selected_x));
    assert(near(world.variables.at("QueryAgent.query_result_z"), selected_z));
    assert(world.variables.at("QueryAgent.query_revision") == 1.0);
}

void twin_stick_aim_is_independent_and_drives_projectile_heading() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.create_entity("Player");
    const auto enemy = world.create_entity("RightEnemy");
    world.roles[enemy] = "enemy";
    world.transforms[enemy].position = {5.0, 1.2, 0.0};
    Collider target{};
    target.shape = ColliderShape::box;
    target.half_extents = {0.75, 0.75, 0.75};
    world.colliders[enemy] = target;
    world.tick = {
        {"aim", "character.aim", {"Player"}},
        {"fire", "combat.fire_projectile", {"Player", "120", "24", "3", "24", "0.16"}},
    };
    runtime.set_input_axis(0.0F, 1.0F);
    runtime.set_aim_axis(1.0F, 0.0F);
    runtime.set_combat_actions(true, false);
    runtime.tick(0.02F);
    runtime.set_combat_actions(false, false);
    assert(near(world.transforms.at(world.find_entity("Player")).rotation.y, 90.0));
    for (int frame = 0; frame < 16 && world.find_entity("RightEnemy") != 0U; ++frame)
        runtime.tick(0.02F);
    assert(world.find_entity("RightEnemy") == 0U);
    assert(world.variables.at("Player.aim_x") > 0.99);
    assert(world.variables.at("Player.aim_y") < 0.01);
}

void survival_horror_stamina_flashlight_and_doors_execute_natively() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto player = world.create_entity("Player");
    const auto flashlight = world.create_entity("PlayerFlashlight");
    tc::runtime::DirectionalLight light{};
    light.intensity = 4.0F;
    world.lights[flashlight] = light;
    const auto door = world.create_entity("AutomaticDoor");
    world.roles[door] = "automatic_door";
    world.transforms[door].position = {0.0, 1.5, 2.0};
    world.tick = {
        {"stamina", "survival.stamina", {"Player", "100", "24", "18", "20"}},
        {"flashlight", "light.toggle", {"PlayerFlashlight"}},
        {"doors", "interaction.automatic_doors", {"Player", "2.5", "3", "5"}},
    };

    runtime.set_input_axis(0.0F, 1.0F);
    runtime.set_gait_pressed(false, true);
    for (int second = 0; second < 5; ++second) runtime.tick(1.0F);
    assert(world.variables.at("Player.stamina") == 0.0);
    assert(world.variables.at("Player.sprint_allowed") == 0.0);
    runtime.set_gait_pressed(false, false);
    runtime.tick(2.0F);
    assert(world.variables.at("Player.stamina") >= 20.0);
    assert(world.variables.at("Player.sprint_allowed") == 1.0);

    runtime.set_interaction_actions(true, false);
    runtime.tick(0.1F);
    assert(!world.lights.at(flashlight).enabled);
    runtime.tick(0.1F);
    assert(!world.lights.at(flashlight).enabled);
    runtime.set_interaction_actions(false, false);
    runtime.tick(0.1F);
    runtime.set_interaction_actions(true, false);
    runtime.tick(0.1F);
    assert(world.lights.at(flashlight).enabled);
    assert(world.lights.at(flashlight).intensity == 4.0F);

    assert(world.transforms.at(door).position.y > 1.5);
    world.transforms.at(player).position.z = 10.0;
    const double open_y = world.transforms.at(door).position.y;
    runtime.set_interaction_actions(false, false);
    runtime.tick(0.5F);
    assert(world.transforms.at(door).position.y < open_y);
}

void third_person_combat_locks_combos_dodges_and_exchanges_damage() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto player = world.create_entity("Player");
    world.rigid_bodies[player] = RigidBody{};
    const auto enemy = world.create_entity("CombatEnemy");
    world.roles[enemy] = "enemy";
    world.transforms[enemy].position = {0.0, 0.0, 1.5};
    world.rigid_bodies[enemy] = RigidBody{};
    world.tick = {
        {"lock", "combat.target_lock", {"Player", "18"}},
        {"combo", "combat.melee_combo", {"Player", "38", "2.4", "0.8"}},
        {"dodge", "combat.dodge", {"Player", "11", "0.65"}},
        {"attack", "ai.melee_attack", {"Player", "1.8", "12", "1"}},
    };

    runtime.set_combat_mobility_actions(true, false);
    runtime.tick(0.1F);
    assert(world.variables.at("Player.target_locked") == 1.0);
    assert(world.variables.at("Player.health") == 88.0);
    runtime.set_combat_mobility_actions(false, false);
    runtime.tick(0.1F);

    for (int strike = 1; strike <= 3; ++strike) {
        runtime.set_combat_actions(true, false);
        runtime.tick(0.1F);
        assert(world.variables.at("Player.combo_count") == strike);
        runtime.set_combat_actions(false, false);
        runtime.tick(0.1F);
    }
    assert(world.find_entity("CombatEnemy") == 0U);
    assert(world.variables.at("Player.score") == 100.0);

    runtime.set_input_axis(1.0F, 0.0F);
    runtime.set_combat_mobility_actions(false, true);
    runtime.tick(0.1F);
    assert(world.rigid_bodies.at(player).velocity.x > 10.0);
    assert(world.variables.at("Player.dodge_cooldown") > 0.5);
    assert(std::find(world.events.begin(), world.events.end(), "CombatDodge:Player") != world.events.end());
}

void unsupported_checkpoint_formats_survive_write_and_recovery() {
    const auto folder = std::filesystem::temp_directory_path() /
        ("tc_future_save_" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()));
    assert(std::filesystem::create_directory(folder));
    const auto slot = folder / "slot", pending = folder / "slot.tmp", backup = folder / "slot.bak";
    const auto write = [](const auto& path, const std::string& bytes) {
        std::ofstream stream(path, std::ios::binary);
        stream << bytes;
        assert(stream.good());
    };
    const auto read = [](const auto& path) {
        std::ifstream stream(path, std::ios::binary);
        return std::string(std::istreambuf_iterator<char>(stream), std::istreambuf_iterator<char>());
    };
    Runtime runtime;
    auto& world = runtime.world();
    std::string error;
    world.variables["progress"] = 7;
    assert(runtime.save(slot, error));
    const auto good = read(slot);
    world.variables["progress"] = 21;
    const std::string torn = "TCSAVE\t3\nBODY\tHero";
    for (const std::string unknown : {
             "TCSAVE\t4\nVAR\tprogress\t42\n",
             "TCSAVE\t3\nQUESTSTATE\tHero\t2\nCHECKSUM\t4b32de7b37a9b722\n",
             "TCSAVE\t2\nFUTURE\tHero\t42\n"}) {
        for (const auto* protected_path : {&slot, &pending, &backup}) {
            write(slot, protected_path == &slot ? unknown : torn);
            write(pending, protected_path == &pending ? unknown : good);
            write(backup, protected_path == &backup ? unknown : good);
            const auto a = read(slot), b = read(pending), c = read(backup);
            assert(!runtime.save(slot, error) && error.starts_with("Unsupported save game"));
            assert(!runtime.load_save(slot, error) && error.starts_with("Unsupported save game"));
            assert(world.variables.at("progress") == 21);
            assert(read(slot) == a && read(pending) == b && read(backup) == c);
        }
    }
    // Read a supported primary even when an unfamiliar sidecar prevents rotation.
    write(slot, good);
    assert(runtime.load_save(slot, error) && world.variables.at("progress") == 7);
    assert(!runtime.save(slot, error));
    write(slot, torn);
    write(pending, torn);
    write(backup, good);
    assert(runtime.load_save(slot, error) && error == "Recovered previous TC save game from backup");
    std::filesystem::remove(slot);
    std::filesystem::remove(pending);
    std::filesystem::remove(backup);
    std::filesystem::remove(folder);
}

void interaction_and_inventory_survive_checkpoint_replacement() {
    const auto folder = std::filesystem::temp_directory_path() /
        ("tc_checkpoint_" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()));
    assert(std::filesystem::create_directory(folder));
    const auto scene = folder / "test.tcruntime", slot = folder / "slot", backup = folder / "slot.bak";
    std::ofstream(scene, std::ios::binary)
        << "TCRUNTIME\t1\nSCENEID\t0123456789abcdefabcde123\n"
           "ENTITY\tHero\nENTITY\tBlade\n"
           "GRAPH\tinteract\taward\tvariable.add\tscene\t1\tawards\t1\n"
           "GRAPH\tinteract\tflag\tentity.spawn\tscene\t2\tFlag\t2\t3\t4\n"
           "GRAPH\ttick\tpick\tgameplay.item_pickup\tscene\t3\tHero\tBlade\tshort%25sword\tsword\t1\t1.5\t1\n"
           "GRAPH\ttick\tuse\tcombat.equipped_item\tscene\t4\tHero\t42\t2.6\t68\t16\t4\t0.72\n";
    std::string error;
    Runtime runtime;
    assert(runtime.load_manifest(scene, error));
    runtime.begin_play();
    runtime.tick(0.016F);
    auto& world = runtime.world();
    assert(!world.variables.contains("awards") && world.find_entity("Blade"));
    assert(runtime.save(slot, error));
    runtime.set_interaction_actions(false, true);
    runtime.tick(0.016F);
    runtime.tick(0.016F);
    assert(world.variables.at("awards") == 1.0 && !world.find_entity("Blade"));
    assert(world.variables.at("Hero.inventory.short%sword") == 1.0);
    assert(runtime.save(slot, error));
    assert(runtime.load_save(backup, error));
    assert(world.find_entity("Blade") && !world.find_entity("Flag"));
    assert(!world.variables.contains("awards") && !world.variables.contains("Hero.inventory_count"));
    runtime.set_interaction_actions(false, false);
    runtime.set_combat_actions(true, false);
    runtime.tick(0.016F);
    assert(std::find(world.events.begin(), world.events.end(), "SwordSwung:Hero") == world.events.end());

    Runtime fresh;
    assert(fresh.load_manifest(scene, error));
    fresh.begin_play();
    assert(fresh.load_save(slot, error));
    auto& loaded = fresh.world();
    assert(!loaded.find_entity("Blade") && loaded.find_entity("Flag"));
    fresh.set_interaction_actions(false, true);
    fresh.set_combat_actions(true, false);
    fresh.tick(0.016F);
    assert(loaded.variables.at("awards") == 2.0 && loaded.variables.at("Hero.inventory_count") == 1.0);
    assert(loaded.variables.at("Hero.active_quick_slot") == 1.0);
    assert(std::count(loaded.events.begin(), loaded.events.end(), "SwordSwung:Hero") == 1);
    assert(fresh.save(slot, error));
    loaded.scene_id = "ffffffffffffffffffffffff";
    assert(!fresh.save(slot, error) && !fresh.load_save(slot, error));
    std::filesystem::remove(slot);
    std::filesystem::remove(backup);
    std::filesystem::remove(scene);
    std::filesystem::remove(folder);
}

void shared_items_pick_up_equip_block_swing_and_throw_natively() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.simulation_settings.floor_enabled = false;
    const auto player = world.create_entity("Player");
    world.rigid_bodies[player] = RigidBody{};
    const auto enemy = world.create_entity("Enemy");
    world.roles[enemy] = "enemy";
    world.transforms[enemy].position = {0.0, 0.0, 1.5};
    world.rigid_bodies[enemy] = RigidBody{};
    world.variables["Enemy.health"] = 100.0;

    world.variables["Player.health"] = 75.0;
    world.roles[world.create_entity("HealthPickup")] = "health_pickup";
    world.roles[world.create_entity("AmmoPickup")] = "ammo_pickup";
    const auto sword = world.create_entity("SwordPickup");
    world.roles[sword] = "item_pickup";
    world.transforms[sword].position = {0.5, 0.0, 0.0};
    world.tick = {
        {"heal", "gameplay.item_pickup", {"Player", "HealthPickup", "medkit", "health", "25", "1.65", "0"}},
        {"ammo", "gameplay.item_pickup", {"Player", "AmmoPickup", "ammo", "ammo", "12", "1.65", "0"}},
        {"sword_pickup", "gameplay.item_pickup", {"Player", "SwordPickup", "sword", "sword", "1", "1.65", "1"}},
        {"items", "combat.equipped_item", {"Player", "42", "2.6", "68", "16", "4", "0.72"}},
    };
    runtime.set_interaction_actions(false, true);
    runtime.tick(0.1F);
    assert(world.find_entity("SwordPickup") == 0U);
    assert(world.variables.at("Player.health") == 100.0);
    assert(world.variables.at("Player.reserve_ammo") == 12.0);
    assert(world.variables.at("Player.inventory_count") == 1.0);
    assert(world.variables.at("Player.inventory.sword") == 1.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "ItemEquipped:Player:sword") != world.events.end());
    runtime.set_interaction_actions(false, false);
    runtime.set_combat_actions(true, false);
    runtime.tick(0.1F);
    assert(world.variables.at("Enemy.health") == 58.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "SwordHit:Enemy") != world.events.end());
    runtime.set_combat_actions(false, false);
    runtime.tick(0.5F);

    const auto shield = world.create_entity("ShieldPickup");
    world.roles[shield] = "item_pickup";
    world.transforms[shield].position = {0.5, 0.0, 0.0};
    world.tick = {
        {"shield_pickup", "gameplay.item_pickup", {"Player", "ShieldPickup", "shield", "shield", "1", "1.65", "0"}},
        {"items", "combat.equipped_item", {"Player", "42", "2.6", "68", "16", "4", "0.72"}},
        {"enemy_attack", "ai.melee_attack", {"Player", "1.8", "10", "0"}},
    };
    runtime.set_interaction_actions(false, true);
    runtime.set_strategy_actions(true);
    runtime.tick(0.1F);
    assert(world.find_entity("ShieldPickup") == 0U);
    assert(world.variables.at("Player.shielding") == 1.0);
    assert(near(world.variables.at("Player.health"), 97.2));

    const auto grenade = world.create_entity("GrenadePickup");
    world.roles[grenade] = "item_pickup";
    world.transforms[grenade].position = {0.5, 0.0, 0.0};
    world.tick = {
        {"grenade_pickup", "gameplay.item_pickup", {"Player", "GrenadePickup", "grenade", "throwable", "3", "1.65", "1"}},
        {"items", "combat.equipped_item", {"Player", "42", "2.6", "68", "16", "4", "0.72"}},
    };
    runtime.set_strategy_actions(false);
    runtime.set_interaction_actions(false, false);
    runtime.tick(0.1F);
    runtime.set_interaction_actions(false, true);
    runtime.tick(0.1F);
    assert(world.variables.at("Player.inventory.grenade") == 3.0);
    runtime.set_interaction_actions(false, false);
    runtime.set_combat_actions(true, false);
    runtime.tick(0.1F);
    assert(world.variables.at("Player.inventory.grenade") == 2.0);
    assert(world.variables.at("Player.inventory_count") == 4.0);
    assert(std::any_of(world.roles.begin(), world.roles.end(), [](const auto& row) {
        return row.second == "throwable_projectile";
    }));
    assert(std::find(world.events.begin(), world.events.end(),
                     "ItemThrown:Player:grenade") != world.events.end());

    runtime.set_combat_actions(false, false);
    runtime.tick(0.7F);
    const auto gun = world.create_entity("PistolPickup");
    world.roles[gun] = "item_pickup";
    world.transforms[gun].position = {0.5, 0.0, 0.0};
    world.tick = {
        {"gun_pickup", "gameplay.item_pickup", {"Player", "PistolPickup", "pistol", "gun", "1", "1.65", "1", "6"}},
        {"items", "combat.equipped_item", {"Player", "42", "2.6", "68", "16", "4", "0.72", "34", "42", "6", "0.18"}},
    };
    runtime.set_interaction_actions(false, true);
    runtime.tick(0.1F);
    runtime.set_interaction_actions(false, false);
    assert(world.variables.at("Player.quick_item_count") == 3.0);
    runtime.set_combat_weapon_switch(-1);
    runtime.tick(0.1F);
    assert(world.variables.at("Player.active_quick_slot") == 2.0);
    runtime.set_combat_weapon_switch(1);
    runtime.tick(0.1F);
    assert(world.variables.at("Player.active_quick_slot") == 3.0);
    runtime.set_combat_actions(true, false);
    runtime.tick(0.1F);
    assert(world.variables.at("Player.inventory.pistol.ammo") == 5.0);
    assert(std::any_of(world.roles.begin(), world.roles.end(), [](const auto& row) {
        return row.second == "item_projectile";
    }));
    assert(std::find(world.events.begin(), world.events.end(),
                     "GunFired:Player:pistol") != world.events.end());
}

void floor_jump_at_a_wall_never_reverses_motion() {
    for (const bool reversed : {false, true}) {
        Runtime runtime;
        auto& world = runtime.world();
        world.simulation_settings.floor_enabled = false;
        add_wall(runtime, "Platform", {0.0, -0.25, 0.0}, {3.0, 0.25, 3.0});
        add_wall(runtime, "Wall", {0.48, 1.0, 0.0}, {0.1, 2.0, 2.0});
        const auto player = world.create_entity("Player");
        world.transforms[player].position = {0.0, 1.0, 0.0};
        auto& capsule = world.colliders[player];
        capsule.shape = ColliderShape::capsule;
        capsule.radius = 0.35;
        capsule.half_height = 0.65;
        capsule.half_extents = {0.35, 1.0, 0.35};
        world.rigid_bodies[player] = RigidBody{};
        world.tick = {
            {"jump", "character.jump", {"Player", "6.5", "0.1", "0.12"}},
            {"rebound", "character.wall_jump", {"Player", "7.5", "7.5", "0.2"}},
        };
        if (reversed) std::reverse(world.tick.begin(), world.tick.end());
        runtime.set_input_axis(1.0F, 0.0F);
        runtime.set_jump_pressed(true);
        runtime.tick(1.0F / 60.0F);
        assert(std::count(world.events.begin(), world.events.end(), "CharacterJump:Player") == 1);
        assert(std::count(world.events.begin(), world.events.end(), "CharacterWallJump:Player") == 0);
        assert(world.rigid_bodies.at(player).velocity.x > -0.01);
        runtime.set_jump_pressed(false);
        for (int frame = 0; frame < 8; ++frame) runtime.tick(1.0F / 60.0F);
        runtime.set_jump_pressed(true);
        runtime.tick(1.0F / 60.0F);
        assert(std::count(world.events.begin(), world.events.end(), "CharacterWallJump:Player") == 1);
        assert(world.rigid_bodies.at(player).velocity.x < -7.0);
    }
}

void third_person_platforming_dashes_and_wall_jumps() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto player = world.create_entity("Player");
    world.rigid_bodies[player] = RigidBody{};
    world.colliders[player] = Collider{};
    const auto wall = world.create_entity("Wall");
    world.transforms[wall].position = {0.9, 0.0, 0.0};
    world.colliders[wall] = Collider{};
    world.tick = {
        {"dash", "character.dash", {"Player", "14", "0.55"}},
        {"wall_jump", "character.wall_jump", {"Player", "7.5", "7.5", "0.2"}},
    };

    runtime.set_input_axis(0.0F, 1.0F);
    runtime.set_platforming_actions(true);
    runtime.tick(0.1F);
    assert(world.rigid_bodies.at(player).velocity.z > 13.0);
    assert(world.variables.at("Player.dash_cooldown") > 0.5);
    assert(std::find(world.events.begin(), world.events.end(), "CharacterDash:Player") != world.events.end());

    runtime.set_platforming_actions(false);
    runtime.set_jump_pressed(true);
    runtime.tick(0.1F);
    assert(world.rigid_bodies.at(player).velocity.x < -7.0);
    assert(world.rigid_bodies.at(player).velocity.y > 7.0);
    assert(world.variables.at("Player.wall_jump_available") == 1.0);
    assert(std::find(world.events.begin(), world.events.end(), "CharacterWallJump:Player") != world.events.end());
}

void dropping_through_a_ledge_releases_terrain_support_but_keeps_the_ground() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.floor_enabled = false;
    const auto ground = add_wall(runtime, "Ground", {0, -0.25, 0}, {3, 0.25, 3});
    const auto ledge = add_wall(runtime, "Ledge", {0, 2.25, 0}, {1.4, 0.15, 1});
    world.colliders.at(ground).layer = world.colliders.at(ledge).layer = 2U;
    world.roles[ledge] = "drop_through_platform";
    const auto player = world.create_entity("Player");
    world.transforms[player].position = {0.0, 2.4, 0.0};
    auto& capsule = world.colliders[player];
    capsule.shape = ColliderShape::capsule;
    capsule.radius = 0.35;
    capsule.half_height = 0.55;
    capsule.world_up = true;
    capsule.center_offset = {0, 0.9, 0};
    capsule.half_extents = {0.35, 0.9, 0.35};
    world.rigid_bodies[player] = RigidBody{};
    world.tick = {
        {"move", "character.move", {"Player", "7.4", "30", "38", "0.35", "plane_2d", "0.12", "0.3", "45"}},
        {"drop", "platform.drop_through", {"Player", "0.35"}},
    };
    for (int frame = 0; frame < 20; ++frame) runtime.tick(1.0F / 60.0F);
    assert(std::abs(world.transforms.at(player).position.y - 2.4) < 0.01);
    runtime.set_platforming_actions(false, true);
    runtime.tick(1.0F / 60.0F);
    assert((world.colliders.at(player).mask & 2U) != 0U);
    runtime.set_platforming_actions(false, false);
    for (int frame = 0; frame < 75; ++frame) runtime.tick(1.0F / 60.0F);
    assert(std::abs(world.transforms.at(player).position.y) < 0.01);
}

void side_scroller_collects_pickups_and_drops_through_platforms() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto player = world.create_entity("Player");
    world.rigid_bodies[player] = RigidBody{};
    world.colliders[player] = Collider{};
    const std::uint32_t original_mask = world.colliders.at(player).mask;
    const auto pickup = world.create_entity("Coin");
    world.roles[pickup] = "pickup";
    world.transforms[pickup].position = {0.5, 0.0, 0.0};
    const auto interaction_switch = world.create_entity("InteractionSwitch");
    world.roles[interaction_switch] = "interactable";
    world.transforms[interaction_switch].position = {1.0, 0.0, 0.0};
    world.tick = {
        {"pickups", "gameplay.collect_pickups", {"Player", "1.5"}},
        {"drop", "platform.drop_through", {"Player", "0.35"}},
        {"interact", "gameplay.interact_nearby", {"Player", "2.5"}},
    };

    runtime.set_platforming_actions(false, true);
    runtime.tick(0.1F);
    assert(world.find_entity("Coin") == 0U);
    assert(world.variables.at("Player.pickups_collected") == 1.0);
    assert((world.colliders.at(player).mask & 2U) == 0U);
    assert(world.variables.at("Player.drop_through_seconds") > 0.3);
    assert(std::find(world.events.begin(), world.events.end(), "PickupCollected:Coin") != world.events.end());
    assert(std::find(world.events.begin(), world.events.end(), "PlatformDropThrough:Player") != world.events.end());

    runtime.set_interaction_actions(false, true);
    runtime.tick(0.1F);
    assert(world.variables.at("InteractionSwitch.active") == 1.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "InteractionActivated:InteractionSwitch") != world.events.end());

    runtime.set_platforming_actions(false, false);
    runtime.tick(0.4F);
    assert(world.colliders.at(player).mask == original_mask);
    assert(world.variables.at("Player.drop_through_seconds") == 0.0);
}

void side_scroller_projects_before_normalizing_input() {
    const auto drive = [](const char* mode, float x, float z) {
        Runtime runtime;
        auto& world = runtime.world();
        world.simulation_settings.floor_enabled = false;
        world.simulation_settings.gravity_meters_per_second_squared = {};
        const auto player = world.create_entity("Player");
        world.rigid_bodies[player] = RigidBody{};
        world.rigid_bodies.at(player).linear_damping = 0.0F;
        world.tick = {{"move", "character.move",
                       {"Player", "2", "120", "120", "1", mode, "0.25", "0.25", "45"}}};
        runtime.set_input_axis(x, z);
        runtime.tick(1.0F / 30.0F);
        return world.rigid_bodies.at(player).velocity;
    };
    for (const float direction : {-1.0F, 1.0F}) {
        const auto axial = drive("plane_2d", direction, 0.0F);
        const auto diagonal = drive("plane_2d", direction, 1.0F);
        assert(near(axial.x, 2.0 * direction));
        assert(near(diagonal.x, axial.x));
        assert(near(diagonal.z, 0.0));
    }
    const auto perpendicular_only = drive("plane_2d", 0.0F, 1.0F);
    assert(near(perpendicular_only.x, 0.0) && near(perpendicular_only.z, 0.0));
    const auto radial = drive("free_3d", 1.0F, 1.0F);
    assert(near(radial.x, std::sqrt(2.0)) && near(radial.z, std::sqrt(2.0)));
}

void top_down_click_move_sets_and_follows_a_cursor_destination() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto player = world.create_entity("Player");
    world.rigid_bodies[player] = RigidBody{};
    world.navigation_settings = {true, -2.0, -5.0, 12.0, 5.0, 0.5, 0.35};
    const auto obstacle = world.create_entity("NavigationBlocker");
    world.transforms[obstacle].position = {5.0, 0.0, 0.0};
    world.colliders[obstacle] = Collider{};
    world.colliders[obstacle].half_extents = {1.0, 1.0, 2.0};
    world.navigation_obstacles.insert(obstacle);
    world.tick = {{"move", "navigation.click_move", {"Player", "7.4", "0.25", "10"}}};

    runtime.set_aim_axis(1.0F, 0.0F);
    runtime.set_combat_actions(true, false);
    runtime.tick(0.1F);
    assert(std::find(world.events.begin(), world.events.end(), "NavigationTargetSet:Player") != world.events.end());
    assert(std::any_of(world.events.begin(), world.events.end(), [](const std::string& event) {
        return event.rfind("NavigationPathSet:Player:", 0) == 0;
    }));
    runtime.set_combat_actions(false, false);
    double maximum_detour = 0.0;
    for (int frame = 0; frame < 80; ++frame) {
        runtime.tick(0.1F);
        maximum_detour = std::max(maximum_detour, std::abs(world.transforms.at(player).position.z));
    }
    assert(maximum_detour > 2.25);
    assert(world.transforms.at(player).position.x > 9.0);
    assert(std::find(world.events.begin(), world.events.end(), "NavigationArrived:Player") != world.events.end());
}

void top_down_replans_when_an_obstacle_moves_into_the_active_route() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto player = world.create_entity("Player");
    world.rigid_bodies[player] = RigidBody{};
    world.navigation_settings = {true, -2.0, -5.0, 12.0, 5.0, 0.5, 0.35};
    const auto obstacle = world.create_entity("MovingBlocker");
    world.transforms[obstacle].position = {50.0, 0.0, 0.0};
    world.colliders[obstacle] = Collider{};
    world.colliders[obstacle].half_extents = {1.0, 1.0, 2.0};
    world.navigation_obstacles.insert(obstacle);
    world.tick = {{"move", "navigation.click_move", {"Player", "7.4", "0.25", "10"}}};

    runtime.set_aim_axis(1.0F, 0.0F);
    runtime.set_combat_actions(true, false);
    runtime.tick(0.1F);
    runtime.set_combat_actions(false, false);
    const double initial_navigation_revision =
        world.variables.at("Player.navigation_revision");
    world.transforms.at(obstacle).position = {5.0, 0.0, 0.0};
    runtime.tick(0.1F);
    assert(world.variables.at("Player.navigation_revision") > initial_navigation_revision);
    assert(world.variables.at("Player.navigation_rebuilt_tiles") >= 1.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "NavigationPathReplanned:Player") != world.events.end());
    double maximum_detour = 0.0;
    for (int frame = 0; frame < 89; ++frame) {
        runtime.tick(0.1F);
        maximum_detour = std::max(maximum_detour, std::abs(world.transforms.at(player).position.z));
    }
    assert(std::find(world.events.begin(), world.events.end(),
                     "NavigationPathReplanned:Player") != world.events.end());
    assert(std::count_if(
        world.events.begin(), world.events.end(), [](const std::string& event) {
            return event.rfind("NavigationTilesRebuilt:Player:", 0) == 0;
        }) >= 2);
    assert(maximum_detour > 2.25);
    assert(world.transforms.at(player).position.x > 9.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "NavigationArrived:Player") != world.events.end());
}

void top_down_rebuilds_navigation_when_rotated_geometry_changes_inside_the_same_bounds() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto player = world.create_entity("Player");
    world.rigid_bodies[player] = RigidBody{};
    world.navigation_settings = {true, -2.0, -6.0, 12.0, 6.0, 0.5, 0.35};
    const auto obstacle = world.create_entity("RotatingBlocker");
    world.transforms[obstacle].position = {5.0, 0.0, 0.0};
    world.transforms[obstacle].rotation = {0.0, 45.0, 0.0};
    world.transforms[obstacle].scale = {1.0, 1.0, 2.0};
    world.colliders[obstacle] = Collider{};
    world.colliders[obstacle].half_extents = {3.0, 1.0, 0.5};
    world.navigation_obstacles.insert(obstacle);
    world.tick = {{"move", "navigation.click_move", {"Player", "7.4", "0.25", "10"}}};

    runtime.set_aim_axis(1.0F, 0.0F);
    runtime.set_combat_actions(true, false);
    runtime.tick(0.1F);
    runtime.set_combat_actions(false, false);
    const double initial_navigation_revision =
        world.variables.at("Player.navigation_revision");
    const auto initial_tile_events = std::count_if(
        world.events.begin(), world.events.end(), [](const std::string& event) {
            return event.rfind("NavigationTilesRebuilt:Player:", 0) == 0;
        });

    // +45 and -45 degrees have the same axis-aligned bounds. The navigation
    // cache must still rebuild because the occupied cells inside those bounds differ.
    world.transforms.at(obstacle).rotation.y = -45.0;
    runtime.tick(0.1F);

    assert(world.variables.at("Player.navigation_revision") > initial_navigation_revision);
    assert(world.variables.at("Player.navigation_rebuilt_tiles") >= 1.0);
    assert(std::count_if(
        world.events.begin(), world.events.end(), [](const std::string& event) {
            return event.rfind("NavigationTilesRebuilt:Player:", 0) == 0;
        }) == initial_tile_events + 1);
    assert(std::find(world.events.begin(), world.events.end(),
                     "NavigationPathReplanned:Player") != world.events.end());
}

void top_down_round_primitive_footprints_do_not_block_their_aabb_corners() {
    const auto run = [](Collider obstacle_collider) {
        Runtime runtime;
        auto& world = runtime.world();
        world.simulation_settings.gravity_meters_per_second_squared = {};
        const auto player = world.create_entity("Player");
        world.rigid_bodies[player] = RigidBody{};
        world.navigation_settings = {true, -2.0, -2.0, 12.0, 12.0, 0.5, 0.35};
        const auto obstacle = world.create_entity("RoundBlocker");
        // The route from (0, 0) to (6, 8) passes 1.68 units from this center.
        // A radius-1 primitive plus the 0.35 agent remains clear, while its
        // old expanded AABB falsely covered the route at the diagonal corner.
        world.transforms[obstacle].position = {1.656, 0.0, 5.008};
        world.colliders[obstacle] = obstacle_collider;
        world.navigation_obstacles.insert(obstacle);
        world.tick = {{"move", "navigation.click_move", {"Player", "7.4", "0.2", "10"}}};

        runtime.set_aim_axis(0.6F, 0.8F);
        runtime.set_combat_actions(true, false);
        runtime.tick(0.1F);
        runtime.set_combat_actions(false, false);
        assert(!runtime.navigation_point_blocked(player, {3.0, 0.0, 4.0}));
        assert(runtime.navigation_point_blocked(player, world.transforms.at(obstacle).position));
        assert(world.variables.at("Player.navigation_waypoints") <= 2.0);
        assert(world.variables.at("Player.navigation_corridor_reduction") > 9.0);
        for (int frame = 0; frame < 25; ++frame) runtime.tick(0.1F);
        assert(near(world.transforms.at(player).position.x, 6.0, 0.25));
        assert(near(world.transforms.at(player).position.z, 8.0, 0.25));
        assert(std::find(world.events.begin(), world.events.end(),
                         "NavigationArrived:Player") != world.events.end());
    };

    Collider sphere;
    sphere.shape = tc::runtime::ColliderShape::sphere;
    sphere.radius = 1.0;
    sphere.half_extents = {1.0, 1.0, 1.0};
    run(sphere);

    Collider upright_capsule;
    upright_capsule.shape = tc::runtime::ColliderShape::capsule;
    upright_capsule.radius = 1.0;
    upright_capsule.half_height = 2.0;
    upright_capsule.half_extents = {1.0, 3.0, 1.0};
    run(upright_capsule);

    Runtime tilted_box_runtime;
    auto& tilted_world = tilted_box_runtime.world();
    tilted_world.navigation_settings = {true, -4.0, -4.0, 4.0, 4.0, 0.5, 0.35};
    const auto tilted_actor = tilted_world.create_entity("TiltedActor");
    const auto tilted_obstacle = tilted_world.create_entity("TiltedBox");
    tilted_world.transforms[tilted_obstacle].rotation = {45.0, 45.0, 0.0};
    tilted_world.colliders[tilted_obstacle] = Collider{};
    tilted_world.colliders[tilted_obstacle].half_extents = {0.25, 2.0, 0.25};
    tilted_world.navigation_obstacles.insert(tilted_obstacle);
    assert(tilted_box_runtime.navigation_point_blocked(tilted_actor, {0.0, 0.0, 0.0}));
    assert(!tilted_box_runtime.navigation_point_blocked(tilted_actor, {1.2, 0.0, -1.2}));
    WorldVector3 projected{};
    assert(tilted_box_runtime.project_navigation_point(
        tilted_actor, {0.0, 0.0, 0.0}, 3.0, projected));
    assert(!tilted_box_runtime.navigation_point_blocked(tilted_actor, projected));
    assert(std::hypot(projected.x, projected.z) <= 3.0);
    tilted_world.tick = {{"project", "navigation.project_point", {
        "TiltedActor", "0", "0", "0", "3", "Projection",
    }}};
    tilted_box_runtime.tick(0.01F);
    assert(tilted_world.variables.at("Projection.success") == 1.0);
    assert(!tilted_box_runtime.navigation_point_blocked(tilted_actor, {
        tilted_world.variables.at("Projection.x"), tilted_world.variables.at("Projection.y"),
        tilted_world.variables.at("Projection.z"),
    }));
}

void top_down_cursor_projection_preserves_pointer_magnitude() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto player = world.create_entity("Player");
    world.rigid_bodies[player] = RigidBody{};
    world.tick = {{"move", "navigation.click_move", {"Player", "5", "0.1", "10"}}};

    runtime.set_aim_axis(0.25F, 0.0F);
    runtime.set_combat_actions(true, false);
    runtime.tick(0.1F);
    runtime.set_combat_actions(false, false);
    for (int frame = 0; frame < 12; ++frame) runtime.tick(0.1F);
    assert(near(world.transforms.at(player).position.x, 2.5, 0.15));
    assert(std::abs(world.transforms.at(player).position.z) < 0.01);
    assert(std::find(world.events.begin(), world.events.end(),
                     "NavigationArrived:Player") != world.events.end());
}

void top_down_path_corridor_string_pulls_open_routes_without_losing_destination() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto player = world.create_entity("Player");
    world.rigid_bodies[player] = RigidBody{};
    world.navigation_settings = {true, -2.0, -2.0, 12.0, 12.0, 0.5, 0.35};
    world.tick = {{"move", "navigation.click_move", {"Player", "7.4", "0.2", "10"}}};

    runtime.set_aim_axis(0.6F, 0.8F);
    runtime.set_combat_actions(true, false);
    runtime.tick(0.1F);
    runtime.set_combat_actions(false, false);
    assert(world.variables.at("Player.navigation_raw_waypoints") > 10.0);
    assert(world.variables.at("Player.navigation_waypoints") == 1.0);
    assert(world.variables.at("Player.navigation_corridor_reduction") > 9.0);
    assert(std::count_if(
        world.events.begin(), world.events.end(), [](const std::string& event) {
            return event.rfind("NavigationPathOptimized:Player:", 0) == 0;
        }) == 1);
    for (int frame = 0; frame < 25; ++frame) runtime.tick(0.1F);
    assert(near(world.transforms.at(player).position.x, 6.0, 0.25));
    assert(near(world.transforms.at(player).position.z, 8.0, 0.25));
    assert(std::find(world.events.begin(), world.events.end(),
                     "NavigationArrived:Player") != world.events.end());
}

void top_down_navigation_cost_area_changes_route_choice() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto player = world.create_entity("Player");
    world.rigid_bodies[player] = RigidBody{};
    world.navigation_settings = {true, -2.0, -5.0, 12.0, 5.0, 0.5, 0.35};
    world.navigation_areas.push_back({"Danger", 3.0, -1.0, 7.0, 1.0, 12.0, 5});
    world.tick = {{"move", "navigation.click_move", {"Player", "7.4", "0.25", "10"}}};

    runtime.set_aim_axis(1.0F, 0.0F);
    runtime.set_combat_actions(true, false);
    runtime.tick(0.1F);
    runtime.set_combat_actions(false, false);
    double maximum_detour = 0.0;
    for (int frame = 0; frame < 80; ++frame) {
        runtime.tick(0.1F);
        maximum_detour = std::max(maximum_detour, std::abs(world.transforms.at(player).position.z));
    }
    assert(maximum_detour > 1.0);
    assert(world.transforms.at(player).position.x > 9.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "NavigationArrived:Player") != world.events.end());
}

void top_down_off_mesh_link_shortcuts_cost_area_and_honors_direction() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    const auto player = world.create_entity("Player");
    world.rigid_bodies[player] = RigidBody{};
    world.navigation_settings = {true, -2.0, -5.0, 12.0, 5.0, 0.5, 0.35};
    world.navigation_areas.push_back({"Danger", 3.0, -1.0, 7.0, 1.0, 12.0, 5});
    world.navigation_links.push_back({
        "OneWayBridge", {2.5, 0.0, 0.25}, {7.5, 0.0, 0.25}, 0.5, false,
    });
    world.tick = {{"move", "navigation.click_move", {"Player", "7.4", "0.25", "10"}}};

    runtime.set_aim_axis(1.0F, 0.0F);
    runtime.set_combat_actions(true, false);
    runtime.tick(0.1F);
    runtime.set_combat_actions(false, false);
    double forward_detour = 0.0;
    for (int frame = 0; frame < 80; ++frame) {
        runtime.tick(0.1F);
        forward_detour = std::max(forward_detour, std::abs(world.transforms.at(player).position.z));
    }
    assert(forward_detour < 0.75);
    assert(world.transforms.at(player).position.x > 9.0);

    runtime.set_aim_axis(-1.0F, 0.0F);
    runtime.set_combat_actions(true, false);
    runtime.tick(0.1F);
    runtime.set_combat_actions(false, false);
    double reverse_detour = 0.0;
    for (int frame = 0; frame < 80; ++frame) {
        runtime.tick(0.1F);
        reverse_detour = std::max(reverse_detour, std::abs(world.transforms.at(player).position.z));
    }
    assert(reverse_detour > 1.0);
    assert(world.transforms.at(player).position.x < 1.0);
}

void top_down_smart_links_execute_teleport_and_jump_actions_once() {
    {
        Runtime runtime;
        auto& world = runtime.world();
        world.simulation_settings.gravity_meters_per_second_squared = {};
        const auto player = world.create_entity("Player");
        world.rigid_bodies[player] = RigidBody{};
        world.navigation_settings = {true, -2.0, -3.0, 12.0, 3.0, 0.5, 0.35};
        world.navigation_links.push_back({
            "Blink", {1.5, 0.0, 0.25}, {8.5, 0.0, 0.25}, 0.01, false, "teleport", 0.0,
        });
        world.tick = {{"move", "navigation.click_move", {"Player", "5", "0.2", "10"}}};
        runtime.set_aim_axis(1.0F, 0.0F);
        runtime.set_combat_actions(true, false);
        runtime.tick(0.1F);
        runtime.set_combat_actions(false, false);
        double largest_step = 0.0;
        double previous_x = world.transforms.at(player).position.x;
        for (int frame = 0; frame < 40; ++frame) {
            runtime.tick(0.1F);
            const double current_x = world.transforms.at(player).position.x;
            largest_step = std::max(largest_step, std::abs(current_x - previous_x));
            previous_x = current_x;
        }
        assert(largest_step > 6.0);
        assert(std::count(world.events.begin(), world.events.end(),
                          "NavigationLinkStarted:Player:Blink:teleport") == 1);
        assert(std::count(world.events.begin(), world.events.end(),
                          "NavigationLinkCompleted:Player:Blink") == 1);
        assert(world.transforms.at(player).position.x > 9.0);
    }
    {
        Runtime runtime;
        auto& world = runtime.world();
        const auto player = world.create_entity("Player");
        world.rigid_bodies[player] = RigidBody{};
        world.navigation_settings = {true, -2.0, -3.0, 8.0, 3.0, 0.5, 0.35};
        world.navigation_links.push_back({
            "JumpGap", {1.5, 0.0, 0.25}, {4.5, 0.0, 0.25}, 0.01, false, "jump", 7.0,
        });
        world.tick = {{"move", "navigation.click_move", {"Player", "4", "0.2", "6"}}};
        runtime.set_aim_axis(1.0F, 0.0F);
        runtime.set_combat_actions(true, false);
        runtime.tick(0.1F);
        runtime.set_combat_actions(false, false);
        double maximum_height = 0.0;
        for (int frame = 0; frame < 50; ++frame) {
            runtime.tick(0.1F);
            maximum_height = std::max(maximum_height, world.transforms.at(player).position.y);
        }
        assert(maximum_height > 0.5);
        assert(std::count(world.events.begin(), world.events.end(),
                          "NavigationLinkStarted:Player:JumpGap:jump") == 1);
        assert(std::count(world.events.begin(), world.events.end(),
                          "NavigationLinkCompleted:Player:JumpGap") == 1);
    }
}

void top_down_navigation_agent_filters_control_areas_costs_and_link_modes() {
    const auto run = [](NavigationAgentProfile profile) {
        Runtime runtime;
        auto& world = runtime.world();
        world.simulation_settings.gravity_meters_per_second_squared = {};
        const auto player = world.create_entity("Player");
        world.rigid_bodies[player] = RigidBody{};
        world.navigation_settings = {true, -2.0, -5.0, 12.0, 5.0, 0.5, 0.35};
        world.navigation_areas.push_back({"Hazard", 3.0, -1.0, 7.0, 1.0, 12.0, 5});
        world.navigation_links.push_back({
            "Blink", {2.5, 0.0, 0.25}, {7.5, 0.0, 0.25}, 0.01, false,
            "teleport", 0.0,
        });
        world.navigation_agents[player] = std::move(profile);
        world.tick = {{"move", "navigation.click_move", {"Player", "7.4", "0.25", "10"}}};
        runtime.set_aim_axis(1.0F, 0.0F);
        runtime.set_combat_actions(true, false);
        runtime.tick(0.1F);
        runtime.set_combat_actions(false, false);
        double maximum_detour = 0.0;
        for (int frame = 0; frame < 90; ++frame) {
            runtime.tick(0.1F);
            maximum_detour = std::max(
                maximum_detour, std::abs(world.transforms.at(player).position.z));
        }
        return std::pair{maximum_detour, world.events};
    };

    NavigationAgentProfile walker;
    walker.allow_teleport_links = false;
    walker.excluded_areas.insert("Hazard");
    const auto [walker_detour, walker_events] = run(std::move(walker));
    assert(walker_detour > 1.0);
    assert(std::find(walker_events.begin(), walker_events.end(),
                     "NavigationLinkStarted:Player:Blink:teleport") == walker_events.end());

    NavigationAgentProfile teleporter;
    teleporter.area_costs["Hazard"] = 0.1;
    const auto [teleporter_detour, teleporter_events] = run(std::move(teleporter));
    assert(teleporter_detour < 0.75);
    assert(std::count(teleporter_events.begin(), teleporter_events.end(),
                      "NavigationLinkStarted:Player:Blink:teleport") == 1);
}

void top_down_climb_and_vault_links_run_timed_motion_and_restore_physics() {
    const auto run = [](const char* mode, double end_height, double arc_height) {
        Runtime runtime;
        auto& world = runtime.world();
        world.simulation_settings.gravity_meters_per_second_squared = {};
        const auto player = world.create_entity("Player");
        world.rigid_bodies[player] = RigidBody{};
        world.navigation_settings = {true, -2.0, -3.0, 9.0, 3.0, 0.5, 0.35};
        world.navigation_links.push_back({
            std::string(mode) + "Link", {1.5, 0.0, 0.25}, {4.5, end_height, 0.25},
            0.01, false, mode, 0.0, 0.8, arc_height,
        });
        world.tick = {{"move", "navigation.click_move", {"Player", "4", "0.2", "6"}}};
        runtime.set_aim_axis(1.0F, 0.0F);
        runtime.set_combat_actions(true, false);
        runtime.tick(0.1F);
        runtime.set_combat_actions(false, false);
        double maximum_height = 0.0;
        double maximum_progress = 0.0;
        bool observed_kinematic = false;
        for (int frame = 0; frame < 60; ++frame) {
            runtime.tick(0.1F);
            maximum_height = std::max(maximum_height, world.transforms.at(player).position.y);
            maximum_progress = std::max(
                maximum_progress, world.variables["Player.navigation_link_progress"]);
            observed_kinematic = observed_kinematic || world.rigid_bodies.at(player).kinematic;
        }
        return std::tuple{
            maximum_height, maximum_progress, observed_kinematic,
            world.rigid_bodies.at(player).kinematic, world.events,
        };
    };

    const auto [climb_height, climb_progress, climb_was_kinematic,
                climb_is_kinematic, climb_events] = run("climb", 3.0, 0.0);
    assert(climb_height >= 2.9);
    assert(climb_progress == 1.0);
    assert(climb_was_kinematic);
    assert(!climb_is_kinematic);
    assert(std::count(climb_events.begin(), climb_events.end(),
                      "NavigationLinkStarted:Player:climbLink:climb") == 1);
    assert(std::count(climb_events.begin(), climb_events.end(),
                      "NavigationLinkCompleted:Player:climbLink") == 1);

    const auto [vault_height, vault_progress, vault_was_kinematic,
                vault_is_kinematic, vault_events] = run("vault", 0.0, 1.5);
    assert(vault_height > 1.4);
    assert(vault_progress == 1.0);
    assert(vault_was_kinematic);
    assert(!vault_is_kinematic);
    assert(std::count(vault_events.begin(), vault_events.end(),
                      "NavigationLinkStarted:Player:vaultLink:vault") == 1);
    assert(std::count(vault_events.begin(), vault_events.end(),
                      "NavigationLinkCompleted:Player:vaultLink") == 1);
}

void strategy_selects_commands_and_zooms_natively() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.create_entity("Player");
    const auto unit = world.create_entity("StrategyUnit");
    world.roles[unit] = "strategy_unit";
    world.transforms[unit].position = {3.0, 0.0, 3.0};
    world.rigid_bodies[unit] = RigidBody{};
    const auto second_unit = world.create_entity("StrategyUnit2");
    world.roles[second_unit] = "strategy_unit";
    world.transforms[second_unit].position = {4.5, 0.0, 3.0};
    world.rigid_bodies[second_unit] = RigidBody{};
    const auto camera = world.create_entity("PlayerCamera");
    world.transforms[camera].position.y = 12.0;
    world.tick = {
        {"select", "strategy.select_units", {"Player", "2", "4.242640687"}},
        {"command", "strategy.command_move", {"6", "0.2", "5"}},
        {"zoom", "strategy.camera_zoom", {"PlayerCamera", "8", "28", "2"}},
    };

    runtime.set_aim_axis(0.70710678F, 0.70710678F);
    runtime.set_combat_actions(true, false);
    runtime.tick(0.1F);
    assert(world.variables.at("StrategyUnit.selected") == 1.0);
    assert(world.variables.at("StrategyUnit2.selected") == 1.0);
    assert(world.variables.at("Player.selected_unit_count") == 2.0);
    runtime.set_combat_actions(false, false);
    runtime.tick(0.1F);

    runtime.set_aim_axis(1.0F, 0.0F);
    runtime.set_strategy_actions(true, 1.0F);
    runtime.tick(0.1F);
    assert(world.rigid_bodies.at(unit).velocity.x > 5.5);
    assert(world.rigid_bodies.at(second_unit).velocity.x > 5.5);
    assert(world.variables.at("PlayerCamera.zoom_height") == 10.0);
    assert(std::find(world.events.begin(), world.events.end(), "StrategyUnitSelected:StrategyUnit") != world.events.end());
    assert(std::find(world.events.begin(), world.events.end(), "StrategyUnitSelected:StrategyUnit2") != world.events.end());
    assert(std::find(world.events.begin(), world.events.end(), "StrategySelectionChanged:2") != world.events.end());
    assert(std::find(world.events.begin(), world.events.end(), "StrategyMoveCommand:StrategyUnit") != world.events.end());
    assert(std::find(world.events.begin(), world.events.end(), "StrategyMoveCommand:StrategyUnit2") != world.events.end());
    runtime.set_strategy_actions(false, 0.0F);
    for (int frame = 0; frame < 20; ++frame) runtime.tick(0.1F);
    assert(std::abs(world.transforms.at(unit).position.x -
                    world.transforms.at(second_unit).position.x) > 1.0);
}

void strategy_drag_marquee_selects_the_bounded_unit_group() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.create_entity("Player");
    for (int index = 0; index < 3; ++index) {
        const auto unit = world.create_entity("MarqueeUnit" + std::to_string(index + 1));
        world.roles[unit] = "strategy_unit";
        const double coordinate = 2.0 + static_cast<double>(index) * 2.0;
        world.transforms[unit].position = {coordinate, 0.0, coordinate};
    }
    const auto outside = world.create_entity("OutsideUnit");
    world.roles[outside] = "strategy_unit";
    world.transforms[outside].position = {8.0, 0.0, 1.0};
    world.tick = {{"select", "strategy.select_units", {"Player", "0.5", "10"}}};

    runtime.set_aim_axis(0.2F, 0.2F);
    runtime.set_combat_actions(true, false);
    runtime.tick(0.1F);
    assert(world.variables.at("Player.selected_unit_count") == 1.0);
    runtime.set_aim_axis(0.6F, 0.6F);
    runtime.tick(0.1F);
    runtime.set_combat_actions(false, false);
    runtime.tick(0.1F);
    assert(world.variables.at("Player.selected_unit_count") == 3.0);
    assert(world.variables.at("MarqueeUnit1.selected") == 1.0);
    assert(world.variables.at("MarqueeUnit2.selected") == 1.0);
    assert(world.variables.at("MarqueeUnit3.selected") == 1.0);
    assert(world.variables.find("OutsideUnit.selected") == world.variables.end());
    assert(std::find(world.events.begin(), world.events.end(),
                     "StrategyMarqueeSelected:3") != world.events.end());
}

void strategy_units_apply_deterministic_local_separation() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.create_entity("Player");
    const auto lower = world.create_entity("LowerUnit");
    world.roles[lower] = "strategy_unit";
    world.transforms[lower].position = {3.0, 0.0, -0.2};
    world.rigid_bodies[lower] = RigidBody{};
    const auto upper = world.create_entity("UpperUnit");
    world.roles[upper] = "strategy_unit";
    world.transforms[upper].position = {3.0, 0.0, 0.2};
    world.rigid_bodies[upper] = RigidBody{};
    world.tick = {
        {"select", "strategy.select_units", {"Player", "1", "10"}},
        {"command", "strategy.command_move", {"6", "0.2", "5"}},
    };

    runtime.set_aim_axis(0.3F, 0.0F);
    runtime.set_combat_actions(true, false);
    runtime.tick(0.1F);
    runtime.set_combat_actions(false, false);
    runtime.tick(0.1F);
    assert(world.variables.at("Player.selected_unit_count") == 2.0);
    runtime.set_aim_axis(1.0F, 0.0F);
    runtime.set_strategy_actions(true, 0.0F);
    runtime.tick(0.1F);
    assert(world.variables.at("LowerUnit.avoidance_neighbors") == 1.0);
    assert(world.variables.at("UpperUnit.avoidance_neighbors") == 1.0);
    assert(world.rigid_bodies.at(lower).velocity.z < -0.1);
    assert(world.rigid_bodies.at(upper).velocity.z > 0.1);
}

void strategy_units_predict_and_avoid_future_head_on_collisions() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.create_entity("Player");
    const auto mover = world.create_entity("Mover");
    world.roles[mover] = "strategy_unit";
    world.transforms[mover].position = {0.0, 0.0, 0.0};
    world.rigid_bodies[mover] = RigidBody{};
    NavigationAgentProfile mover_profile;
    mover_profile.avoidance_horizon = 2.0;
    mover_profile.avoidance_weight = 1.0;
    mover_profile.avoidance_priority = 10;
    world.navigation_agents[mover] = mover_profile;
    const auto oncoming = world.create_entity("Oncoming");
    world.roles[oncoming] = "strategy_unit";
    world.transforms[oncoming].position = {4.0, 0.0, 0.0};
    world.rigid_bodies[oncoming] = RigidBody{};
    world.rigid_bodies[oncoming].velocity.x = -6.0;
    NavigationAgentProfile oncoming_profile;
    oncoming_profile.avoidance_priority = 90;
    world.navigation_agents[oncoming] = oncoming_profile;
    world.tick = {
        {"select", "strategy.select_units", {"Player", "0.5", "10"}},
        {"command", "strategy.command_move", {"6", "0.2", "8"}},
    };

    runtime.set_aim_axis(0.0F, 0.0F);
    runtime.set_combat_actions(true, false);
    runtime.tick(0.1F);
    runtime.set_combat_actions(false, false);
    runtime.tick(0.1F);
    assert(world.variables.at("Player.selected_unit_count") == 1.0);
    runtime.set_aim_axis(1.0F, 0.0F);
    runtime.set_strategy_actions(true, 0.0F);
    runtime.tick(0.1F);

    assert(world.variables.at("Mover.avoidance_neighbors") == 1.0);
    assert(world.variables.at("Mover.avoidance_time_to_collision") > 0.0);
    assert(world.variables.at("Mover.avoidance_time_to_collision") < 1.0);
    assert(std::abs(world.rigid_bodies.at(mover).velocity.z) > 0.25);
    assert(world.variables.at("Mover.avoidance_enabled") == 1.0);
}

void strategy_control_groups_assign_recall_and_prune_destroyed_units() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.create_entity("Player");
    const auto first = world.create_entity("GroupUnit1");
    world.roles[first] = "strategy_unit";
    world.transforms[first].position = {2.0, 0.0, 0.0};
    const auto second = world.create_entity("GroupUnit2");
    world.roles[second] = "strategy_unit";
    world.transforms[second].position = {2.4, 0.0, 0.0};
    const auto third = world.create_entity("GroupUnit3");
    world.roles[third] = "strategy_unit";
    world.transforms[third].position = {6.0, 0.0, 0.0};
    world.tick = {
        {"select", "strategy.select_units", {"Player", "0.5", "10"}},
        {"groups", "strategy.control_groups", {"Player"}},
    };

    runtime.set_aim_axis(0.22F, 0.0F);
    runtime.set_combat_actions(true, false);
    runtime.set_strategy_control_group(1, true);
    runtime.tick(0.1F);
    assert(world.variables.at("Player.control_group_1_count") == 2.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "StrategyControlGroupAssigned:1:2") != world.events.end());
    runtime.set_combat_actions(false, false);
    runtime.tick(0.1F);

    runtime.set_aim_axis(0.6F, 0.0F);
    runtime.set_combat_actions(true, false);
    runtime.tick(0.1F);
    assert(world.variables.at("Player.selected_unit_count") == 1.0);
    assert(world.variables.at("GroupUnit3.selected") == 1.0);
    runtime.set_combat_actions(false, false);
    runtime.tick(0.1F);

    runtime.set_strategy_control_group(1, false);
    runtime.tick(0.1F);
    assert(world.variables.at("Player.selected_unit_count") == 2.0);
    assert(world.variables.at("GroupUnit1.selected") == 1.0);
    assert(world.variables.at("GroupUnit2.selected") == 1.0);
    assert(world.variables.at("GroupUnit3.selected") == 0.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "StrategyControlGroupRecalled:1:2") != world.events.end());

    assert(world.destroy_entity(second));
    runtime.set_strategy_control_group(1, false);
    runtime.tick(0.1F);
    assert(world.variables.at("Player.control_group_1_count") == 1.0);
    assert(world.variables.at("Player.selected_unit_count") == 1.0);
    assert(world.variables.at("GroupUnit1.selected") == 1.0);
}

void fighting_versus_guards_attacks_throws_scores_and_frames_both_fighters() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.simulation_settings.floor_enabled = false;
    const auto player = world.create_entity("Player");
    world.transforms[player].position = {-0.7, 0.0, 0.0};
    world.rigid_bodies[player] = RigidBody{};
    const auto opponent = world.create_entity("Opponent");
    world.transforms[opponent].position = {0.7, 0.0, 0.0};
    world.rigid_bodies[opponent] = RigidBody{};
    const auto camera = world.create_entity("Camera");
    world.transforms[camera].position = {0.0, 2.4, -8.0};
    world.cameras[camera] = Camera{};
    world.ui_widgets.push_back({});
    world.ui_widgets.back().id = "health";
    world.ui_widgets.back().type = "text";
    world.ui_widgets.back().binding = "Player.health";
    world.ui_widgets.back().binding_prefix = "P1 ";
    world.ui_widgets.back().binding_precision = 0;
    world.ui_widgets.push_back({});
    world.ui_widgets.back().id = "lap";
    world.ui_widgets.back().type = "text";
    world.ui_widgets.back().binding = "Race.lap_time";
    world.ui_widgets.back().binding_prefix = "Lap ";
    world.ui_widgets.back().binding_precision = 3;
    world.ui_widgets.back().binding_value_format = "clock";
    world.variables["Race.lap_time"] = 65.125;
    world.tick = {
        {"versus", "fighting.versus", {"Player", "Opponent", "10", "1", "12", "20", "1.8", "0.05"}},
        {"camera", "camera.frame_pair", {"Camera", "Player", "Opponent", "2.4", "-13", "7", "12"}},
    };

    runtime.set_fighting_actions(false, true, false);
    runtime.tick(0.1F);
    assert(near(world.variables.at("Player.health"), 97.6));
    assert(world.ui_widgets.front().text == "P1 98");
    assert(world.ui_widgets[1].text == "Lap 1:05.125");
    assert(world.variables.at("Player.guarding") == 1.0);
    assert(near(world.variables.at("Camera.framed_separation"), 1.4, 0.2));
    assert(std::find(world.events.begin(), world.events.end(), "FightingGuard:Player") != world.events.end());

    runtime.set_fighting_actions(true, false, false);
    runtime.tick(0.1F);
    assert(world.variables.at("Opponent.health") == 88.0);
    assert(world.variables.at("Player.health") < 90.0);
    runtime.set_fighting_actions(false, false, false);
    runtime.tick(0.3F);
    runtime.set_fighting_actions(false, false, true);
    runtime.tick(0.1F);
    assert(world.variables.at("Opponent.health") == 68.0);
    assert(std::find(world.events.begin(), world.events.end(), "FightingThrow:Player:Opponent") != world.events.end());

    runtime.set_fighting_actions(false, false, false);
    world.variables["Opponent.health"] = 1.0;
    runtime.tick(0.7F);
    runtime.set_fighting_actions(true, false, false);
    runtime.tick(0.1F);
    assert(world.variables.at("Opponent.health") == 0.0);
    assert(world.variables.at("Player.rounds") == 1.0);
    assert(world.variables.at("Fighting.match_complete") == 1.0);
    assert(std::find(world.events.begin(), world.events.end(), "FightingMatchWon:Player") != world.events.end());
    assert(world.variables.at("Camera.framed_separation") > 0.0);
    assert(world.transforms.at(camera).position.z < -12.0);
}

void fighting_local_players_have_independent_controls_and_ai_fallback() {
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.simulation_settings.floor_enabled = false;
    const auto player = world.create_entity("Player");
    world.transforms[player].position = {-0.7, 0.0, 0.0};
    world.rigid_bodies[player] = RigidBody{};
    const auto opponent = world.create_entity("Opponent");
    world.transforms[opponent].position = {0.7, 0.0, 0.0};
    world.rigid_bodies[opponent] = RigidBody{};
    world.tick = {{"versus", "fighting.versus",
                   {"Player", "Opponent", "30", "2", "12", "20", "1.8", "5"}}};

    runtime.set_fighting_actions(false, true, false);
    runtime.set_fighting_opponent_controls(0.0F, false, true, false, false, true);
    runtime.tick(0.1F);
    assert(near(world.variables.at("Player.health"), 97.6));
    assert(near(world.variables.at("Opponent.health"), 100.0));
    assert(world.variables.at("Fighting.local_player_2") == 1.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "FightingGuard:Player") != world.events.end());

    runtime.set_fighting_actions(false, false, false);
    runtime.set_fighting_opponent_controls(0.75F, false, false, true, false, true);
    runtime.tick(0.3F);
    assert(world.rigid_bodies.at(opponent).velocity.x > 5.0);
    world.transforms.at(player).position = {-0.7, 0.0, 0.0};
    world.transforms.at(opponent).position = {0.7, 0.0, 0.0};
    world.rigid_bodies.at(opponent).velocity = {};
    runtime.set_fighting_actions(true, false, false);
    runtime.tick(0.1F);
    assert(near(world.variables.at("Opponent.health"), 97.6));
    assert(std::find(world.events.begin(), world.events.end(),
                     "FightingGuard:Opponent") != world.events.end());

    // Returning to inactive local controls restores the authored AI opponent.
    world.transforms.at(player).position = {-0.7, 0.0, 0.0};
    world.transforms.at(opponent).position = {0.7, 0.0, 0.0};
    world.rigid_bodies.at(opponent).velocity = {};
    runtime.set_fighting_actions(false, true, false);
    runtime.set_fighting_opponent_controls(0.0F, false, false, false, false, false);
    runtime.tick(5.0F);
    assert(world.variables.at("Fighting.local_player_2") == 0.0);
    assert(world.variables.at("Player.health") < 97.6);
}

void gamepad_routes_right_stick_triggers_and_shoulders_to_gameplay_actions() {
    tc::runtime::GamepadSnapshot snapshot{};
    snapshot.connected = true;
    snapshot.right_x = 32767;
    snapshot.right_y = 16384;
    snapshot.left_trigger = 200;
    snapshot.right_trigger = 220;
    snapshot.buttons = tc::runtime::gamepad_left_shoulder | tc::runtime::gamepad_right_shoulder |
        tc::runtime::gamepad_dpad_up | tc::runtime::gamepad_dpad_right |
        tc::runtime::gamepad_face_east | tc::runtime::gamepad_face_west |
        tc::runtime::gamepad_left_stick | tc::runtime::gamepad_right_stick;
    const auto actions = tc::runtime::map_gamepad(snapshot);
    assert(actions.connected);
    assert(actions.aim_x > 0.7F);
    assert(actions.aim_y > 0.3F);
    assert(actions.primary_action);
    assert(actions.secondary_action);
    assert(actions.right_trigger > 0.8F);
    assert(actions.left_trigger > 0.7F);
    assert(actions.dpad_up);
    assert(actions.dpad_right);
    assert(actions.face_east);
    assert(actions.face_west);
    assert(actions.left_stick_press);
    assert(actions.right_stick_press);
    assert(actions.crouch);
    assert(actions.crawl);
    assert(actions.left_shoulder);
    assert(actions.right_shoulder);

    tc::runtime::GamepadSnapshot reload_only{};
    reload_only.connected = true;
    reload_only.buttons = tc::runtime::gamepad_face_west;
    const auto reload_actions = tc::runtime::map_gamepad(reload_only);
    assert(reload_actions.face_west);
    assert(!reload_actions.crawl);
}

void detached_body_zone_hides_source_spawns_physics_and_restores_atomically() {
    Runtime runtime;
    auto& world = runtime.world();
    const auto target = world.create_entity("Enemy");
    world.roles[target] = "enemy";
    const auto source = world.create_entity("EnemyHeadZone");
    world.transforms[source].position = {1.0, 2.0, 3.0};
    tc::runtime::Renderable source_renderable{};
    source_renderable.mesh_asset = "mesh:enemy_head";
    source_renderable.material_asset = "material:enemy_skin";
    source_renderable.skin_binding = "skin:enemy_head";
    source_renderable.base_color = {0.5F, 0.25F, 0.2F};
    world.renderables[source] = source_renderable;

    world.tick.push_back({
        "detach_head", "combat.detach_body_zone",
        {"Enemy", "EnemyHeadZone", "head", "mesh:detached_head", "mesh:neck_cap",
         "skin:detached_head", "1.0", "3.0", "0.5", "20.0", "12"},
    });
    runtime.tick(1.0F / 60.0F);
    assert(!world.renderables.contains(source));
    const auto detached = world.find_entity("__tc_detached_head_1");
    const auto cap = world.find_entity("__tc_wound_cap_head_1");
    assert(detached != 0U && cap != 0U);
    assert(world.roles.at(detached) == "detached_body_part");
    assert(world.renderables.at(detached).mesh_asset == "mesh:detached_head");
    assert(world.renderables.at(detached).skin_binding == "skin:detached_head");
    assert(world.rigid_bodies.at(detached).velocity.y > 2.8);
    assert(world.variables.at("Enemy.zone_disabled.head") == 1.0);

    world.tick = {{"restore_enemy", "combat.restore_body_zones", {"Enemy"}}};
    runtime.tick(1.0F / 60.0F);
    assert(world.renderables.contains(source));
    assert(world.renderables.at(source).mesh_asset == "mesh:enemy_head");
    assert(world.find_entity("__tc_wound_cap_head_1") == 0U);
    assert(world.variables.at("Enemy.zone_disabled.head") == 0.0);
    assert(world.variables.at("Enemy.restored_body_zone_count") == 1.0);
    assert(std::find(world.events.begin(), world.events.end(),
                     "CombatDetached:Enemy:head") != world.events.end());
    assert(std::find(world.events.begin(), world.events.end(),
                     "CombatBodyZonesRestored:Enemy") != world.events.end());
}

void directional_hit_reaction_selects_severity_and_local_attack_side_once() {
    Runtime runtime;
    auto& world = runtime.world();
    const auto target = world.create_entity("Enemy");
    world.transforms[target].rotation.y = 0.0F;
    world.animation_clips["react_left_heavy"].id = "react_left_heavy";
    world.variables["Enemy.damage_stimulus_sequence"] = 1.0;
    world.variables["Enemy.damage_source_x"] = -4.0;
    world.variables["Enemy.damage_source_y"] = 0.0;
    world.variables["Enemy.damage_source_z"] = 0.0;
    world.variables["Enemy.damage_stimulus_strength"] = 32.0;
    world.variables["Enemy.staggered"] = 1.0;
    world.variables["Enemy.knocked_down"] = 0.0;
    world.tick.push_back({
        "directional_reaction", "combat.directional_hit_reaction",
        {"Enemy", "react_front_light", "react_back_light", "react_left_light", "react_right_light",
         "react_front_heavy", "react_back_heavy", "react_left_heavy", "react_right_heavy",
         "react_front_knockdown", "react_back_knockdown", "react_left_knockdown", "react_right_knockdown",
         "0.06", "0.12"},
    });
    runtime.tick(1.0F / 60.0F);
    assert(runtime.active_animation_id() == "react_left_heavy");
    assert(world.variables.at("Enemy.hit_reaction_direction") == 2.0);
    assert(world.variables.at("Enemy.hit_reaction_severity") == 1.0);
    const std::string expected = "CombatHitReaction:Enemy:left:heavy:react_left_heavy";
    assert(std::count(world.events.begin(), world.events.end(), expected) == 1);
    runtime.tick(0.2F);
    assert(std::count(world.events.begin(), world.events.end(), expected) == 1);
}

void mesh_support_uses_triangles_instead_of_the_cooked_bounds() {
    Runtime runtime;
    auto& world=runtime.world();
    const auto id=world.create_entity("Ledge");
    auto geometry=std::make_shared<tc::runtime::CookedCollisionAsset>();
    // Off-centre triangle in scaled coordinates, half the bounding box is open.
    geometry->vertices={{1,0,-2},{1,0,2},{5,0,-2}};
    geometry->triangles={{0,1,2}};
    geometry->bounds_min={1,0,-2};
    geometry->bounds_max={5,0,2};
    auto& collider=world.colliders[id];
    collider.shape=ColliderShape::triangle_mesh;
    collider.cooked=geometry;
    collider.half_extents={2,.005,2};
    world.transforms[id].position={0,2,0};
    world.transforms[id].scale={2,1,1};
    const WorldVector3 solid{8,2.45,-1.7}, hole{8,2.45,1.65};
    const auto probe=[&]() {
        PhysicsRayHit hit{};
        assert(runtime.raycast(solid,{0,-1,0},4,hit));
        assert(hit.entity==id && near(hit.distance,.45) && hit.normal.y>.99);
        assert(!runtime.raycast(hole,{0,-1,0},4,hit));
        assert(!runtime.raycast(hole,{.1,-1,0},4,hit));
        assert(!runtime.overlap_capsule(solid,.15,.35).empty());
        assert(runtime.overlap_capsule(hole,.15,.35).empty());
        PhysicsSweepHit sweep{};
        assert(runtime.sweep_capsule({8,3,-1.7},{0,-2,0},.15,.35,sweep));
        assert(!runtime.sweep_capsule({8,3,1.65},{0,-2,0},.15,.35,sweep));
    };
    probe();
    runtime.begin_play();
    probe();
    auto drop=[&](const char* name, double z) {
        const auto actor=world.create_entity(name);
        world.transforms[actor].position={8,3,z};
        auto& body=world.rigid_bodies[actor];
        body.continuous_collision=true;
        body.velocity.y=-135;
        body.restitution=0;
        auto& capsule=world.colliders[actor];
        capsule.shape=ColliderShape::capsule;
        capsule.radius=.12;
        capsule.half_height=.24;
        capsule.world_up=true;
        capsule.restitution=0;
        return actor;
    };
    const auto left=drop("Supported",-1.7), right=drop("Above gap",1.65);
    runtime.tick(1.f/60);
    assert(world.transforms.at(left).position.y>=2.3);
    assert(world.transforms.at(right).position.y<1.4);
}

void moving_crowd_goals_follow_their_support() {
    Runtime runtime;
    auto& world=runtime.world();
    world.navigation_settings={true,-9,-9,9,9,.25,.2};
    const auto deck=add_wall(runtime,"Ferry",{0,1,0},{3,.1,2});
    world.rigid_bodies[deck].kinematic=true;
    const auto actor=world.create_entity("Rider"),goal=world.create_entity("Seat");
    world.transforms[actor].position={-1,1.6,0};
    world.transforms[goal].position={1,1.6,0};
    world.navigation_agents[actor].radius=.2;
    world.tick={{"route","ai.navigate_to",{"Rider","Seat","2.5",".04",".2",".20","35",".5","1.65","Ferry"}}};
    runtime.begin_play();
    for (int i=1;i<=150;++i) {
        world.transforms[deck].position={i*.01,1+i*.006,0};
        world.transforms[deck].rotation={0,float(i)*.6f,0};
        runtime.tick(1.f/60);
        const auto* nav=runtime.crowd_navigation(actor);
        assert(nav && !nav->failed && nav->support_id==deck);
        assert(near(world.transforms[actor].position.y,1.6+i*.006));
        if (i>65) assert(nav->arrived);
    }
    const auto* nav=runtime.crowd_navigation(actor);
    assert(nav->path_plans==1 && nav->carried_distance>.9 && nav->distance_travelled<=2.001);
    assert(near(world.transforms[actor].position.x,1.5));
    assert(near(world.transforms[actor].position.z,-1,.041));
}

}  // namespace

int main() {
    mesh_support_uses_triangles_instead_of_the_cooked_bounds();
    moving_crowd_goals_follow_their_support();
    aligned_surfaces_follow_the_parent_through_vertical_yaw();
    default_input_bindings_cover_every_native_template_action();
    packaged_assets_resolve_from_the_package_root_without_breaking_manifest_relative_paths();
    packaged_streaming_cells_drive_entity_residency_and_emit_receipts();
    packaged_streaming_rejects_gameplay_hlod_proxies();
    asynchronous_streaming_failure_stays_nonresident_and_reports_diagnostics();
    asynchronous_streaming_cancels_obsolete_cell_reads();
    sweep_stops_before_a_thin_wall();
    diagonal_motion_slides_along_the_wall();
    overlaps_are_deterministic_and_filter_layers();
    transform_scale_and_center_offsets_affect_every_primitive_query();
    scaled_level_geometry_supports_dynamic_bodies_without_the_fallback_floor();
    clock_bindings_roll_over_after_rounding_and_keep_countdowns_playable();
    jump_grace_and_buffer_are_optional_assists();
    diagonal_motion_uses_the_blended_capture_speed_for_playback();
    imported_feet_follow_a_support_using_the_rendered_skin_sections();
    moving_across_a_ramp_keeps_the_authored_level_speed();
    character_ground_support_uses_walkable_normals_and_downward_sweep();
    held_movement_interrupts_long_landing_pose_without_foot_slide();
    trigger_overlaps_emit_stable_begin_end_lifecycle();
    reset_volume_restores_spawn_transform_and_motion_state();
    penetration_is_reported_and_resolved();
    invalid_queries_fail_closed();
    ragdoll_lifecycle_locks_aligns_and_recovers();
    a_side_hit_rotates_the_segment_about_its_joint();
    dynamic_ragdoll_follows_pose_until_release_and_ignores_only_its_owner();
    shared_ragdoll_preserves_other_actors_and_recovers_without_a_pop();
    vehicle_drive_accelerates_steers_and_handbrakes();
    vehicle_suspension_probes_four_wheels_and_responds_to_uneven_ground();
    airborne_vehicle_yaws_about_its_center_of_mass();
    authored_vehicle_uses_contact_for_motion_and_animates_every_binding();
    tire_marks_follow_the_deck_and_record_slip_in_both_directions();
    paint_transfers_per_tire_and_fades_by_distance_and_age();
    tire_tracks_evict_the_oldest_marks_first();
    pressurized_tires_can_ride_a_narrow_ledge();
    mechanical_vehicles_follow_wishbone_arcs_and_keep_links_closed();
    driving_course_requires_contact_and_handbrake_overrides_acceleration();
    placement_requires_a_supporting_plane_and_restores_authored_pose();
    capsule_sweeps_ignore_only_the_bearers_held_prop();
    xr_fallback_teleports_and_grabs_nearby_objects();
    ar_fallback_places_objects_and_resets_session_state();
    arena_hitscan_consumes_ammo_reloads_and_defeats_enemies();
    arena_weapon_state_uses_reserve_ammo_and_timed_reload();
    arena_weapon_switch_preserves_each_magazine_and_applies_slot_ballistics();
    arena_interactions_collect_weapons_launch_players_and_drive_enemy_ai();
    arena_projectiles_spawn_travel_collide_damage_and_cleanup();
    arena_projectiles_spawn_travel_collide_damage_and_cleanup(true);
    arena_match_ends_by_score_and_restarts_cleanly();
    arena_player_damage_death_respawn_and_protection_execute_natively();
    arena_ranged_enemy_respects_cover_cooldown_and_spawn_protection();
    arena_ranged_enemy_leads_moving_targets();
    arena_ranged_enemy_advances_holds_and_retreats_to_preserve_range();
    arena_ranged_enemy_perception_detects_remembers_and_loses_targets();
    ai_perception_respects_fov_hearing_and_last_known_position();
    ai_navigation_routes_replans_and_stops_at_target();
    ai_patrol_advances_waits_and_loops_waypoints();
    ai_guard_patrols_chases_investigates_and_resumes_patrol();
    ai_utility_behavior_selects_highest_scoring_passing_action();
    ai_environment_query_selects_reachable_cover_deterministically();
    twin_stick_aim_is_independent_and_drives_projectile_heading();
    survival_horror_stamina_flashlight_and_doors_execute_natively();
    third_person_combat_locks_combos_dodges_and_exchanges_damage();
    shared_items_pick_up_equip_block_swing_and_throw_natively();
    interaction_and_inventory_survive_checkpoint_replacement();
    unsupported_checkpoint_formats_survive_write_and_recovery();
    floor_jump_at_a_wall_never_reverses_motion();
    third_person_platforming_dashes_and_wall_jumps();
    dropping_through_a_ledge_releases_terrain_support_but_keeps_the_ground();
    side_scroller_collects_pickups_and_drops_through_platforms();
    side_scroller_projects_before_normalizing_input();
    top_down_click_move_sets_and_follows_a_cursor_destination();
    top_down_replans_when_an_obstacle_moves_into_the_active_route();
    top_down_rebuilds_navigation_when_rotated_geometry_changes_inside_the_same_bounds();
    top_down_round_primitive_footprints_do_not_block_their_aabb_corners();
    top_down_cursor_projection_preserves_pointer_magnitude();
    top_down_path_corridor_string_pulls_open_routes_without_losing_destination();
    top_down_navigation_cost_area_changes_route_choice();
    top_down_off_mesh_link_shortcuts_cost_area_and_honors_direction();
    top_down_smart_links_execute_teleport_and_jump_actions_once();
    top_down_navigation_agent_filters_control_areas_costs_and_link_modes();
    top_down_climb_and_vault_links_run_timed_motion_and_restore_physics();
    strategy_selects_commands_and_zooms_natively();
    strategy_drag_marquee_selects_the_bounded_unit_group();
    strategy_units_apply_deterministic_local_separation();
    strategy_units_predict_and_avoid_future_head_on_collisions();
    strategy_control_groups_assign_recall_and_prune_destroyed_units();
    fighting_versus_guards_attacks_throws_scores_and_frames_both_fighters();
    fighting_local_players_have_independent_controls_and_ai_fallback();
    gamepad_routes_right_stick_triggers_and_shoulders_to_gameplay_actions();
    detached_body_zone_hides_source_spawns_physics_and_restores_atomically();
    directional_hit_reaction_selects_severity_and_local_attack_side_once();
    std::cout << "TC_CHARACTER_CONTACT_TESTS_OK\n";
    return 0;
}
