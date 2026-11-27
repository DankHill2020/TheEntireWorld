#ifndef TC_JOB_SYSTEM_H
#define TC_JOB_SYSTEM_H

#include <algorithm>
#include <atomic>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <deque>
#include <exception>
#include <functional>
#include <future>
#include <mutex>
#include <thread>
#include <vector>

namespace tc::runtime {

struct JobSystemStats {
    std::size_t worker_count{0};
    std::uint64_t submitted{0};
    std::uint64_t completed{0};
    std::size_t pending{0};
    std::size_t active{0};
    std::size_t peak_queued{0};
    std::size_t queue_capacity{0};
};

class JobSystem {
public:
    explicit JobSystem(std::size_t worker_count = 0, std::size_t queue_capacity = 1024);
    ~JobSystem();

    JobSystem(const JobSystem&) = delete;
    JobSystem& operator=(const JobSystem&) = delete;
    JobSystem(JobSystem&&) = delete;
    JobSystem& operator=(JobSystem&&) = delete;

    std::future<void> submit(std::function<void()> job, int priority = 0);

    template <typename Function>
    void parallel_for(std::size_t count, std::size_t minimum_grain, Function&& function) {
        if (count == 0) return;
        const std::size_t grain = std::max<std::size_t>(1, minimum_grain);
        const std::size_t chunks = (count + grain - 1) / grain;
        if (chunks <= 1 || worker_count_ == 0) {
            function(0, count);
            return;
        }
        std::vector<std::future<void>> futures;
        futures.reserve(chunks);
        for (std::size_t begin = 0; begin < count; begin += grain) {
            const std::size_t end = std::min(count, begin + grain);
            futures.push_back(submit([begin, end, &function]() { function(begin, end); }));
        }
        std::exception_ptr failure;
        for (auto& future : futures) {
            try {
                future.get();
            } catch (...) {
                if (!failure) failure = std::current_exception();
            }
        }
        if (failure) std::rethrow_exception(failure);
    }

    [[nodiscard]] JobSystemStats stats() const;
    [[nodiscard]] std::size_t worker_count() const noexcept { return worker_count_; }

private:
    void ensure_started();
    void worker_loop();

    const std::size_t worker_count_;
    const std::size_t queue_capacity_;
    mutable std::mutex mutex_;
    std::condition_variable available_;
    std::condition_variable space_;
    struct QueuedJob {
        int priority{0};
        std::uint64_t sequence{0};
        std::packaged_task<void()> task;
    };
    std::deque<QueuedJob> queue_;
    std::vector<std::thread> workers_;
    bool started_{false};
    bool stopping_{false};
    std::atomic<std::uint64_t> submitted_{0};
    std::atomic<std::uint64_t> completed_{0};
    std::atomic<std::size_t> active_{0};
    std::atomic<std::size_t> peak_queued_{0};
    std::uint64_t next_sequence_{0};
};

}  // namespace tc::runtime

#endif
