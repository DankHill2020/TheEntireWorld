#include "tc_runtime_core.h"

#include <algorithm>
#include <cmath>
#include <filesystem>
#include <iostream>
#include <string>
#include <vector>

int main(int argc, char** argv) {
    if (argc != 2) {
        std::cerr << "usage: tc_groom_runtime_tests <Content/main.tcruntime>\n";
        return 2;
    }
    tc::runtime::Runtime runtime;
    std::string error;
    if (!runtime.load_manifest(std::filesystem::path(argv[1]), error)) {
        std::cerr << "manifest load failed: " << error << '\n';
        return 3;
    }
    if (runtime.world().groom_simulations.size() != 4U) {
        std::cerr << "fixture must contain exactly four independently simulated Groom clusters\n";
        return 4;
    }
    const std::vector<float>* shared_sdf = nullptr;
    for (const auto& [entity, simulation] : runtime.world().groom_simulations) {
        static_cast<void>(entity);
        if (simulation.collision_sdfs.size() != 1U || !simulation.collision_sdfs[0].distances) {
            std::cerr << "each simulated Groom cluster must reference one sampled collision SDF\n";
            return 10;
        }
        if (shared_sdf == nullptr) shared_sdf = simulation.collision_sdfs[0].distances.get();
        else if (simulation.collision_sdfs[0].distances.get() != shared_sdf) {
            std::cerr << "Groom clusters duplicated an identical collision SDF in memory\n";
            return 11;
        }
    }
    if (shared_sdf == nullptr || shared_sdf->size() != 125U) {
        std::cerr << "sampled Groom collision SDF has the wrong grid size\n";
        return 12;
    }
    if (runtime.profile().groom_collision_sdf_fields != 1U
        || runtime.profile().groom_collision_sdf_bytes != 125U * sizeof(float)) {
        std::cerr << "Groom SDF memory telemetry did not report shared field storage\n";
        return 14;
    }
    runtime.begin_play();
    const auto stable_entity_count = runtime.world().entities().size();
    const auto stable_simulation_count = runtime.world().groom_simulations.size();
    const auto groom_entity = runtime.world().groom_simulations.begin()->first;
    const auto& groom_renderable = runtime.world().renderables.at(groom_entity);
    if (groom_renderable.skin_binding.empty()) {
        std::cerr << "simulated Groom has no native joint skin binding\n";
        return 7;
    }
    std::vector<tc::runtime::Matrix4> neutral_palette;
    if (!tc::runtime::build_skin_matrix_palette(
            runtime.world(), groom_renderable.skin_binding, neutral_palette, error)
        || neutral_palette.size() < 2U) {
        std::cerr << "Groom skin palette failed: " << error << '\n';
        return 8;
    }
    auto& groom_skin = runtime.world().skin_bindings.at(groom_renderable.skin_binding);
    auto& groom_skeleton = runtime.world().skeletons.at(groom_skin.skeleton_id);
    const auto animated_joint = groom_skeleton.joint_indices.at("head");
    const auto neutral_joint = groom_skeleton.joints[animated_joint].world;
    groom_skeleton.joints[animated_joint].world[12] += 0.05;
    std::vector<tc::runtime::Matrix4> animated_palette;
    if (!tc::runtime::build_skin_matrix_palette(
            runtime.world(), groom_renderable.skin_binding, animated_palette, error)
        || std::abs(animated_palette[1][12] - neutral_palette[1][12]) < 0.049) {
        std::cerr << "animated head joint did not deform the Groom skin palette\n";
        return 9;
    }
    groom_skeleton.joints[animated_joint].world = neutral_joint;
    for (auto& [entity, simulation] : runtime.world().groom_simulations) {
        static_cast<void>(entity);
        simulation.collision_spheres.clear();
        simulation.collision_radius = 0.0F;
        simulation.gravity_scale = 0.0F;
        simulation.initialized = false;
        simulation.displacement = {};
        simulation.velocity = {};
    }
    runtime.tick(1.0F / 60.0F);
    runtime.tick(1.0F / 60.0F);
    if (runtime.profile().groom_collision_corrections == 0U) {
        std::cerr << "sampled Groom SDF did not project an embedded guide tip\n";
        return 13;
    }
    for (auto& [entity, simulation] : runtime.world().groom_simulations) {
        static_cast<void>(entity);
        simulation.collision_radius = 0.08F;
        simulation.gravity_scale = 0.12F;
    }
    const auto attachment = runtime.world().attachments.find(groom_entity);
    const auto motion_entity = attachment == runtime.world().attachments.end()
        ? groom_entity : attachment->second.parent;
    auto& motion_transform = runtime.world().transforms.at(motion_entity);
    const auto initial_position = motion_transform.position;
    double maximum_ms = 0.0;
    double maximum_displacement = 0.0;
    std::uint64_t collision_corrections = 0U;
    constexpr int sustained_frames = 1200;
    for (int frame = 0; frame < sustained_frames; ++frame) {
        motion_transform.position.x = initial_position.x + std::sin(frame * 0.075) * 0.08;
        runtime.tick(1.0F / 60.0F);
        maximum_ms = std::max(maximum_ms, runtime.profile().groom_simulation_ms);
        collision_corrections += runtime.profile().groom_collision_corrections;
        const auto& displacement = runtime.world().renderables.at(groom_entity).groom_displacement;
        maximum_displacement = std::max(maximum_displacement, static_cast<double>(std::sqrt(
            displacement.x * displacement.x + displacement.y * displacement.y
            + displacement.z * displacement.z)));
    }
    if (runtime.world().entities().size() != stable_entity_count
        || runtime.world().groom_simulations.size() != stable_simulation_count
        || runtime.profile().groom_simulated_entities != stable_simulation_count
        || maximum_displacement <= 1.0e-5 || maximum_displacement > 0.181
        || maximum_ms >= 5.0 || collision_corrections == 0U) {
        std::cerr << "Groom simulation grew state or exceeded its bounds: entities="
                  << runtime.world().entities().size() << " simulations="
                  << runtime.world().groom_simulations.size() << " max_ms=" << maximum_ms
                  << " displacement=" << maximum_displacement << '\n';
        return 5;
    }
    for (int event = 0; event < 20000; ++event)
        runtime.world().events.push_back("LongSessionEvent:" + std::to_string(event));
    runtime.tick(1.0F / 60.0F);
    if (runtime.world().events.size() > 8192U || runtime.profile().event_log_pruned == 0U
        || runtime.profile().event_backlog != runtime.world().events.size()
        || runtime.profile().event_compaction_ms >= 5.0) {
        std::cerr << "runtime event backlog was not compacted for a long session\n";
        return 6;
    }
    std::cout << "frames=" << sustained_frames << " simulations=" << stable_simulation_count
              << " maximum_ms=" << maximum_ms
              << " maximum_displacement=" << maximum_displacement
              << " collision_corrections=" << collision_corrections << '\n';
    return 0;
}
