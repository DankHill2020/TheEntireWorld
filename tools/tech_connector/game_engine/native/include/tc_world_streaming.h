#ifndef TC_WORLD_STREAMING_H
#define TC_WORLD_STREAMING_H

#include <cstddef>
#include <cstdint>
#include <string>
#include <unordered_map>
#include <vector>

namespace tc::runtime {

enum class StreamingDataLayerState : std::uint8_t { unloaded = 0, loaded = 1, activated = 2 };

struct StreamingBounds {
    double minimum_x{0.0};
    double minimum_z{0.0};
    double maximum_x{0.0};
    double maximum_z{0.0};
};

struct StreamingSource {
    std::string id;
    double x{0.0};
    double z{0.0};
    double loading_range{0.0};
    int priority{0};
    double velocity_x{0.0};
    double velocity_z{0.0};
};

struct StreamingCell {
    std::string id;
    StreamingBounds bounds{};
    double memory_mb{1.0};
    std::vector<std::uint32_t> members;
    std::vector<std::string> data_layers;
    std::vector<std::string> asset_ids;
    std::string hlod_asset_id;
    bool resident{false};
    bool requested{false};
    std::int64_t last_required_frame{-1};
};

struct StreamingSettings {
    std::size_t maximum_loaded_cells{256};
    double memory_budget_mb{2048.0};
    std::size_t maximum_requests_per_frame{16};
    std::size_t unload_hysteresis_frames{8};
    double preload_seconds{0.35};
};

struct StreamingFrameReceipt {
    std::uint64_t frame{0};
    std::vector<std::string> loaded;
    std::vector<std::string> unloaded;
    std::vector<std::string> resident;
    std::vector<std::string> queued;
    std::unordered_map<std::string, int> load_priorities;
    double resident_memory_mb{0.0};
    double memory_budget_mb{0.0};
    std::size_t cell_budget{0};
    std::size_t dropped_requests{0};
};

class WorldStreamingRuntime {
public:
    explicit WorldStreamingRuntime(StreamingSettings settings = {});

    void set_settings(StreamingSettings settings);
    void set_cells(std::vector<StreamingCell> cells);
    void reset() noexcept;
    [[nodiscard]] StreamingFrameReceipt tick(const std::vector<StreamingSource>& sources);
    [[nodiscard]] StreamingFrameReceipt tick(
        const std::vector<StreamingSource>& sources,
        const std::unordered_map<std::string, StreamingDataLayerState>& data_layers);
    [[nodiscard]] StreamingFrameReceipt tick(
        const std::vector<StreamingSource>& sources,
        const std::unordered_map<std::string, StreamingDataLayerState>& data_layers,
        double delta_seconds);
    [[nodiscard]] const std::unordered_map<std::string, StreamingCell>& cells() const noexcept;
    [[nodiscard]] bool resident(const std::string& cell_id) const noexcept;
    bool invalidate(const std::string& cell_id) noexcept;
    [[nodiscard]] std::uint64_t frame() const noexcept;

private:
    StreamingSettings settings_{};
    std::unordered_map<std::string, StreamingCell> cells_;
    std::uint64_t frame_{0};
};

}  // namespace tc::runtime

#endif
