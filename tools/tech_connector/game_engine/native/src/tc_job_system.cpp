#include "tc_job_system.h"

#include <stdexcept>

namespace tc::runtime {
namespace {

std::size_t default_worker_count() {
    const auto hardware = static_cast<std::size_t>(std::thread::hardware_concurrency());
    if (hardware <= 2) return 1;
    return std::min<std::size_t>(8, hardware - 1);
}

}  // namespace

JobSystem::JobSystem(std::size_t worker_count, std::size_t queue_capacity)
    : worker_count_(worker_count == 0 ? default_worker_count() : worker_count),
      queue_capacity_(std::max<std::size_t>(1, queue_capacity)) {}

JobSystem::~JobSystem() {
    {
        std::lock_guard lock(mutex_);
        stopping_ = true;
    }
    available_.notify_all();
    space_.notify_all();
    for (auto& worker : workers_) if (worker.joinable()) worker.join();
}

void JobSystem::ensure_started() {
    std::lock_guard lock(mutex_);
    if (started_) return;
    if (stopping_) throw std::runtime_error("Cannot start a stopped job system.");
    started_ = true;
    workers_.reserve(worker_count_);
    for (std::size_t index = 0; index < worker_count_; ++index) {
        static_cast<void>(index);
        workers_.emplace_back([this]() { worker_loop(); });
    }
}

std::future<void> JobSystem::submit(std::function<void()> job, int priority) {
    if (!job) throw std::invalid_argument("Cannot submit an empty engine job.");
    ensure_started();
    std::packaged_task<void()> task(std::move(job));
    auto future = task.get_future();
    {
        std::unique_lock lock(mutex_);
        space_.wait(lock, [this]() { return stopping_ || queue_.size() < queue_capacity_; });
        if (stopping_) throw std::runtime_error("Cannot submit to a stopped job system.");
        QueuedJob queued_job{priority,next_sequence_++,std::move(task)};
        const auto position=std::find_if(queue_.begin(),queue_.end(),[priority](const QueuedJob& existing){return existing.priority<priority;});
        queue_.insert(position,std::move(queued_job));
        submitted_.fetch_add(1, std::memory_order_relaxed);
        const auto queued = queue_.size();
        auto previous = peak_queued_.load(std::memory_order_relaxed);
        while (queued > previous && !peak_queued_.compare_exchange_weak(
            previous, queued, std::memory_order_relaxed)) {}
    }
    available_.notify_one();
    return future;
}

void JobSystem::worker_loop() {
    while (true) {
        std::packaged_task<void()> task;
        {
            std::unique_lock lock(mutex_);
            available_.wait(lock, [this]() { return stopping_ || !queue_.empty(); });
            if (stopping_ && queue_.empty()) return;
            task = std::move(queue_.front().task);
            queue_.pop_front();
            active_.fetch_add(1, std::memory_order_relaxed);
        }
        space_.notify_one();
        task();
        active_.fetch_sub(1, std::memory_order_relaxed);
        completed_.fetch_add(1, std::memory_order_relaxed);
    }
}

JobSystemStats JobSystem::stats() const {
    std::lock_guard lock(mutex_);
    return {
        worker_count_, submitted_.load(std::memory_order_relaxed),
        completed_.load(std::memory_order_relaxed), queue_.size(),
        active_.load(std::memory_order_relaxed), peak_queued_.load(std::memory_order_relaxed),
        queue_capacity_,
    };
}

}  // namespace tc::runtime
