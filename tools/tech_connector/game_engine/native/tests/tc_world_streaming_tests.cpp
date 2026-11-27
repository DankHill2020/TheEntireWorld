#include "tc_world_streaming.h"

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
    replay_is_deterministic();
    data_layers_gate_loading_without_changing_source_ranking();
    std::cout << "TC_WORLD_STREAMING_TESTS_OK\n";
    return 0;
}
