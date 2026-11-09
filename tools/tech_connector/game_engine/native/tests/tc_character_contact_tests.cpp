#include "tc_runtime_core.h"

#include <cassert>
#include <cmath>
#include <iostream>

namespace {

using tc::runtime::Collider;
using tc::runtime::ColliderShape;
using tc::runtime::AnimationClip;
using tc::runtime::PhysicsSweepHit;
using tc::runtime::PhysicalAnimationBinding;
using tc::runtime::RagdollPhase;
using tc::runtime::RigidBody;
using tc::runtime::Runtime;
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

}  // namespace

int main() {
    sweep_stops_before_a_thin_wall();
    diagonal_motion_slides_along_the_wall();
    overlaps_are_deterministic_and_filter_layers();
    penetration_is_reported_and_resolved();
    invalid_queries_fail_closed();
    ragdoll_lifecycle_locks_aligns_and_recovers();
    std::cout << "TC_CHARACTER_CONTACT_TESTS_OK\n";
    return 0;
}
