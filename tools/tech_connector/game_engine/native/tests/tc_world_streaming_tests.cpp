#include "tc_world_streaming.h"
#include "tc_runtime_core.h"

#include <filesystem>
#include <fstream>

#include <cassert>
#include <iostream>
#include <string>
#include <vector>

using tc::runtime::StreamingBounds;
using tc::runtime::StreamingCell;
using tc::runtime::StreamingSettings;
using tc::runtime::StreamingSource;
using tc::runtime::WorldStreamingRuntime;

namespace {

StreamingCell cell(const char* id, double minimum_x, double maximum_x, double memory = 4.0) {
    StreamingCell result;
    result.id = id;
    result.bounds = StreamingBounds{minimum_x, -2.0, maximum_x, 2.0};
    result.memory_mb = memory;
    return result;
}

void prioritizes_sources_and_respects_cell_and_memory_budgets() {
    WorldStreamingRuntime runtime({2, 8.0, 4, 0, 0.0});
    runtime.set_cells({cell("near", 0.0, 2.0), cell("priority", 10.0, 12.0), cell("dropped", 3.0, 5.0)});
    const auto receipt = runtime.tick({
        {"player", 0.0, 0.0, 20.0, 0, 0.0, 0.0},
        {"cinematic", 11.0, 0.0, 2.0, 10, 0.0, 0.0},
    });
    assert((receipt.loaded == std::vector<std::string>{"priority", "near"}));
    assert(receipt.load_priorities.at("priority") == 10);
    assert((receipt.resident == std::vector<std::string>{"near", "priority"}));
    assert(receipt.dropped_requests == 1);
    assert(receipt.resident_memory_mb == 8.0);
}

void request_budget_queues_then_loads_in_deterministic_order() {
    WorldStreamingRuntime runtime({4, 64.0, 1, 0, 0.0});
    runtime.set_cells({cell("b", 0.0, 1.0), cell("a", 0.0, 1.0), cell("c", 0.0, 1.0)});
    const StreamingSource source{"player", 0.0, 0.0, 5.0, 0, 0.0, 0.0};
    const auto first = runtime.tick({source});
    assert((first.loaded == std::vector<std::string>{"a"}));
    assert((first.queued == std::vector<std::string>{"b", "c"}));
    const auto second = runtime.tick({source});
    assert((second.loaded == std::vector<std::string>{"b"}));
    assert((second.queued == std::vector<std::string>{"c"}));
    const auto third = runtime.tick({source});
    assert((third.loaded == std::vector<std::string>{"c"}));
    assert(third.queued.empty());
}

void predicts_motion_and_applies_unload_hysteresis() {
    WorldStreamingRuntime runtime({4, 64.0, 4, 2, 1.0});
    runtime.set_cells({cell("ahead", 9.0, 11.0)});
    auto receipt = runtime.tick({{"player", 0.0, 0.0, 1.0, 0, 10.0, 0.0}});
    assert(runtime.resident("ahead"));
    assert((receipt.loaded == std::vector<std::string>{"ahead"}));
    receipt = runtime.tick({{"player", 0.0, 0.0, 1.0, 0, 0.0, 0.0}});
    assert(runtime.resident("ahead"));
    receipt = runtime.tick({{"player", 0.0, 0.0, 1.0, 0, 0.0, 0.0}});
    assert(runtime.resident("ahead"));
    receipt = runtime.tick({{"player", 0.0, 0.0, 1.0, 0, 0.0, 0.0}});
    assert(!runtime.resident("ahead"));
    assert((receipt.unloaded == std::vector<std::string>{"ahead"}));
}

void teleport_prefers_current_support_then_resumes_prediction() {
    WorldStreamingRuntime runtime({1, 4., 1, 0, .35});
    runtime.set_cells({cell("before", 0, 10), cell("after", 100, 110),
                       cell("ahead", 111, 119), cell("beyond", 2200, 2210)});
    const auto run = [&](double x, double speed, double dt) {
        return runtime.tick({{"pawn", x, 0., 2., 0, speed, 0.}}, {}, dt).resident;
    };
    assert(run(5., 0., 1./60.) == std::vector<std::string>{"before"});
    assert(run(105., 6000., 1./60.) == std::vector<std::string>{"after"});
    assert(!runtime.cells().at("beyond").requested);
    assert(run(105., 30., 1./60.) == std::vector<std::string>{"ahead"});
    assert(run(105., 30., .1) == std::vector<std::string>{"after"});
    assert(run(5., -6000., 1./60.) == std::vector<std::string>{"before"});
}

void navigation_rebuilds_when_obstacle_layer_deactivates() {
    using namespace tc::runtime;
    const auto path = std::filesystem::temp_directory_path() / "tc_nav_cell_obstacle.tcruntime";
    std::ofstream(path) <<
        "TCRUNTIME\t1\nENTITY\tWalker\nTRANSFORM\tWalker\t-3\t0\t0\t0\t0\t0\t1\t1\t1\n"
        "ENTITY\tGoal\nTRANSFORM\tGoal\t3\t0\t0\t0\t0\t0\t1\t1\t1\n"
        "ENTITY\tWall\nTRANSFORM\tWall\t0\t0\t0\t0\t0\t0\t1\t1\t1\n"
        "STREAMSETTINGS\t1\t8\t1\t0\t0\t5\nSTREAMSOURCE\tWalker\t12\t100\n"
        "STREAMDATALAYER\tMission\tactivated\nSTREAMCELL\tDoor\t-1\t-6\t1\t6\t4\tWall\n"
        "STREAMCELLLAYER\tDoor\tMission\n";
    Runtime runtime;
    std::string error;
    const bool loaded = runtime.load_manifest(path, error);
    std::filesystem::remove(path);
    if (!loaded) throw std::runtime_error(error);
    auto& world = runtime.world();
    const auto actor = world.find_entity("Walker"), wall = world.find_entity("Wall");
    world.navigation_settings = {true, -5, -5, 5, 5, .25, .3};
    world.navigation_agents[actor].radius = .3;
    world.colliders[wall].half_extents = {.5, 1, 6};
    world.navigation_obstacles.insert(wall);
    world.tick = {{"move", "ai.navigate_to", {"Walker", "Goal", "1.5", "0.05", "0.25"}}};
    runtime.begin_play();
    const auto blocked = [&](bool expected) {
        PhysicsRayHit hit{};
        assert(world.entity_active(wall) == expected);
        assert(runtime.raycast({-3, 0, 0}, {1, 0, 0}, 6, hit) == expected);
        assert(runtime.navigation_point_blocked(actor, {}) == expected);
    };
    for (int i = 0; i < 15; ++i) runtime.tick(1.f/60);
    blocked(true);
    assert(runtime.crowd_navigation(actor)->failed);
    assert(runtime.set_data_layer_state("Mission", StreamingDataLayerState::unloaded));
    runtime.tick(1.f/60);
    blocked(false);
    assert(!world.entity_resident(wall));
    for (int i = 0; i < 320; ++i) runtime.tick(1.f/60);
    assert(runtime.crowd_navigation(actor)->arrived && runtime.crowd_navigation(actor)->path_plans == 2);
    assert(runtime.set_data_layer_state("Mission", StreamingDataLayerState::activated));
    runtime.tick(1.f/60);
    blocked(true);
}

void replay_is_deterministic() {
    const auto run = [] {
        WorldStreamingRuntime runtime({2, 8.0, 1, 1, 0.5});
        runtime.set_cells({cell("a", 0.0, 2.0), cell("b", 3.0, 5.0), cell("c", 6.0, 8.0)});
        std::vector<std::vector<std::string>> trace;
        for (int frame = 0; frame < 8; ++frame) {
            const auto receipt = runtime.tick({{"player", double(frame), 0.0, 2.5, 0, 1.0, 0.0}});
            trace.push_back(receipt.resident);
        }
        return trace;
    };
    assert(run() == run());
}

void warm_cells_are_evicted_only_when_a_hard_budget_requires_it() {
    WorldStreamingRuntime count_limited({1, 16.0, 1, 8, 0.0});
    count_limited.set_cells({cell("old", 0.0, 1.0), cell("next", 5.0, 6.0)});
    assert(count_limited.tick({{"player", 0.5, 0.0, 0.0, 0, 0.0, 0.0}}).loaded.size() == 1);
    const auto handoff = count_limited.tick({{"player", 5.5, 0.0, 0.0, 0, 0.0, 0.0}});
    assert((handoff.unloaded == std::vector<std::string>{"old"}));
    assert((handoff.resident == std::vector<std::string>{"next"}));

    WorldStreamingRuntime memory_limited({3, 6.0, 3, 8, 0.0});
    memory_limited.set_cells({cell("old", 0.0, 1.0, 4.0), cell("next", 5.0, 6.0, 4.0),
                             cell("small", 9.0, 10.0, 2.0)});
    assert(memory_limited.tick({{"player", 0.5, 0.0, 0.0, 0, 0.0, 0.0}}).loaded.size() == 1);
    const auto warm = memory_limited.tick({{"player", 9.5, 0.0, 0.0, 0, 0.0, 0.0}});
    assert((warm.resident == std::vector<std::string>{"old", "small"}));
    const auto pressure = memory_limited.tick({{"player", 5.5, 0.0, 0.0, 0, 0.0, 0.0}});
    assert((pressure.unloaded == std::vector<std::string>{"old"}));
    assert((pressure.resident == std::vector<std::string>{"next", "small"}));
    assert(pressure.resident_memory_mb == 6.0);
    memory_limited.set_settings({1, 4.0, 3, 8, 0.0});
    const auto smaller = memory_limited.tick({{"player", 5.5, 0.0, 0.0, 0, 0.0, 0.0}});
    assert((smaller.resident == std::vector<std::string>{"next"}));
    assert(smaller.resident_memory_mb == 4.0);
}

void data_layers_gate_loading_without_changing_source_ranking() {
    WorldStreamingRuntime runtime({2, 16.0, 2, 0, 0.0});
    auto layered = cell("layered", 0.0, 2.0);
    layered.data_layers = {"Gameplay"};
    runtime.set_cells({layered});
    const StreamingSource source{"player", 0.0, 0.0, 5.0, 0, 0.0, 0.0};
    auto receipt = runtime.tick({source}, {{"Gameplay", tc::runtime::StreamingDataLayerState::unloaded}});
    assert(receipt.resident.empty());
    receipt = runtime.tick({source}, {{"Gameplay", tc::runtime::StreamingDataLayerState::loaded}});
    assert((receipt.loaded == std::vector<std::string>{"layered"}));
}

}  // namespace

int main() {
    prioritizes_sources_and_respects_cell_and_memory_budgets();
    request_budget_queues_then_loads_in_deterministic_order();
    predicts_motion_and_applies_unload_hysteresis();
    teleport_prefers_current_support_then_resumes_prediction();
    navigation_rebuilds_when_obstacle_layer_deactivates();
    replay_is_deterministic();
    warm_cells_are_evicted_only_when_a_hard_budget_requires_it();
    data_layers_gate_loading_without_changing_source_ranking();
    std::cout << "TC_WORLD_STREAMING_TESTS_OK\n";
    return 0;
}
