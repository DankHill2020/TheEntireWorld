#include "tc_job_system.h"
#include "tc_runtime_core.h"

#include <cassert>
#include <cstddef>
#include <iostream>
#include <stdexcept>
#include <vector>

using tc::runtime::JobSystem;
using tc::runtime::Collider;
using tc::runtime::RigidBody;
using tc::runtime::Runtime;

int main() {
    {
        JobSystem prioritized(1, 16);
        std::promise<void> release;
        std::promise<void> started;
        auto release_future=release.get_future().share();
        auto started_future=started.get_future();
        auto blocker=prioritized.submit([&started,release_future]{started.set_value();release_future.wait();});
        started_future.wait();
        std::vector<int> order;
        std::mutex order_mutex;
        auto low=prioritized.submit([&]{std::lock_guard lock(order_mutex);order.push_back(1);},-10);
        auto high=prioritized.submit([&]{std::lock_guard lock(order_mutex);order.push_back(3);},10);
        auto medium=prioritized.submit([&]{std::lock_guard lock(order_mutex);order.push_back(2);},0);
        release.set_value();
        blocker.get();low.get();high.get();medium.get();
        assert((order==std::vector<int>{3,2,1}));
    }
    JobSystem jobs(4, 32);
    std::vector<std::size_t> values(4096, 0);
    jobs.parallel_for(values.size(), 64, [&values](std::size_t begin, std::size_t end) {
        for (std::size_t index = begin; index < end; ++index) values[index] = index * index;
    });
    for (std::size_t index = 0; index < values.size(); ++index) assert(values[index] == index * index);
    const auto parallel_stats = jobs.stats();
    assert(parallel_stats.worker_count == 4);
    assert(parallel_stats.submitted == 64);
    assert(parallel_stats.completed == parallel_stats.submitted);
    assert(parallel_stats.pending == 0);
    assert(parallel_stats.peak_queued <= parallel_stats.queue_capacity);

    bool propagated = false;
    try {
        jobs.parallel_for(128, 32, [](std::size_t begin, std::size_t) {
            if (begin == 64) throw std::runtime_error("expected job failure");
        });
    } catch (const std::runtime_error&) {
        propagated = true;
    }
    assert(propagated);

    std::vector<std::size_t> recovered(32, 0);
    jobs.parallel_for(32, 8, [&recovered](std::size_t begin, std::size_t end) {
        for (std::size_t index = begin; index < end; ++index) recovered[index] = 1;
    });
    for (const auto value : recovered) assert(value == 1);

    Runtime runtime;
    runtime.configure_job_system(3, 16);
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.simulation_settings.floor_enabled = false;
    for (std::size_t index = 0; index < 96; ++index) {
        const auto entity = world.create_entity("Collider" + std::to_string(index));
        world.transforms[entity].position.x = static_cast<double>(index) * 3.0;
        world.colliders[entity] = Collider{};
        if (index == 0) world.rigid_bodies[entity] = RigidBody{};
    }
    runtime.tick(1.0F / 60.0F);
    const auto runtime_profile = runtime.profile();
    assert(runtime_profile.job_worker_count == 3);
    assert(runtime_profile.parallel_collider_count == 96);
    assert(runtime_profile.job_tasks_submitted >= 3);
    assert(runtime_profile.job_tasks_completed == runtime_profile.job_tasks_submitted);
    std::cout << "TC_JOB_SYSTEM_TESTS_OK\n";
    return 0;
}
