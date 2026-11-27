#include "tc_world_streaming.h"

#include <algorithm>
#include <cmath>
#include <limits>
#include <tuple>
#include <unordered_set>
#include <utility>

namespace tc::runtime {
namespace {

StreamingSettings normalized(StreamingSettings settings) {
    settings.maximum_loaded_cells = std::max<std::size_t>(1, settings.maximum_loaded_cells);
    settings.memory_budget_mb = std::isfinite(settings.memory_budget_mb)
        ? std::max(1.0, settings.memory_budget_mb) : 2048.0;
    settings.maximum_requests_per_frame = std::max<std::size_t>(1, settings.maximum_requests_per_frame);
    settings.preload_seconds = std::isfinite(settings.preload_seconds)
        ? std::max(0.0, settings.preload_seconds) : 0.35;
    return settings;
}

double distance_to_bounds(double x, double z, const StreamingBounds& bounds) {
    const double minimum_x = std::min(bounds.minimum_x, bounds.maximum_x);
    const double maximum_x = std::max(bounds.minimum_x, bounds.maximum_x);
    const double minimum_z = std::min(bounds.minimum_z, bounds.maximum_z);
    const double maximum_z = std::max(bounds.minimum_z, bounds.maximum_z);
    const double nearest_x = std::clamp(x, minimum_x, maximum_x);
    const double nearest_z = std::clamp(z, minimum_z, maximum_z);
    return std::hypot(x - nearest_x, z - nearest_z);
}

}  // namespace

WorldStreamingRuntime::WorldStreamingRuntime(StreamingSettings settings)
    : settings_(normalized(settings)) {}

void WorldStreamingRuntime::set_settings(StreamingSettings settings) {
    settings_ = normalized(settings);
}

void WorldStreamingRuntime::set_cells(std::vector<StreamingCell> cells) {
    cells_.clear();
    for (auto& cell : cells) {
        if (cell.id.empty()) continue;
        if (!std::isfinite(cell.memory_mb) || cell.memory_mb <= 0.0) cell.memory_mb = 1.0;
        cell.requested = false;
        cell.last_required_frame = -1;
        cells_.insert_or_assign(cell.id, std::move(cell));
    }
    frame_ = 0;
}

void WorldStreamingRuntime::reset() noexcept {
    frame_ = 0;
    for (auto& [unused, cell] : cells_) {
        static_cast<void>(unused);
        cell.resident = false;
        cell.requested = false;
        cell.last_required_frame = -1;
    }
}

StreamingFrameReceipt WorldStreamingRuntime::tick(const std::vector<StreamingSource>& sources) {
    return tick(sources, {});
}

StreamingFrameReceipt WorldStreamingRuntime::tick(
    const std::vector<StreamingSource>& sources,
    const std::unordered_map<std::string, StreamingDataLayerState>& data_layers) {
    ++frame_;
    struct RankedCell { int priority; double distance; std::string id; };
    std::vector<RankedCell> ranked;
    ranked.reserve(cells_.size());
    for (auto& [unused, cell] : cells_) {
        static_cast<void>(unused);
        const bool layers_loaded = std::all_of(
            cell.data_layers.begin(), cell.data_layers.end(), [&data_layers](const std::string& layer) {
                const auto found = data_layers.find(layer);
                return found != data_layers.end() && found->second != StreamingDataLayerState::unloaded;
            });
        if (!layers_loaded) {
            cell.requested = false;
            continue;
        }
        bool found = false;
        int best_priority = std::numeric_limits<int>::min();
        double best_distance = std::numeric_limits<double>::infinity();
        for (const auto& source : sources) {
            if (!std::isfinite(source.x) || !std::isfinite(source.z) ||
                !std::isfinite(source.velocity_x) || !std::isfinite(source.velocity_z) ||
                !std::isfinite(source.loading_range) || source.loading_range < 0.0) continue;
            const double predicted_x = source.x + source.velocity_x * settings_.preload_seconds;
            const double predicted_z = source.z + source.velocity_z * settings_.preload_seconds;
            const double distance = distance_to_bounds(predicted_x, predicted_z, cell.bounds);
            if (distance > source.loading_range) continue;
            if (!found || source.priority > best_priority ||
                (source.priority == best_priority && distance < best_distance)) {
                found = true;
                best_priority = source.priority;
                best_distance = distance;
            }
        }
        cell.requested = found;
        if (found) {
            cell.last_required_frame = static_cast<std::int64_t>(frame_);
            ranked.push_back({best_priority, best_distance, cell.id});
        }
    }
    std::sort(ranked.begin(), ranked.end(), [](const RankedCell& left, const RankedCell& right) {
        if (left.priority != right.priority) return left.priority > right.priority;
        if (left.distance != right.distance) return left.distance < right.distance;
        return left.id < right.id;
    });

    std::vector<std::string> selected;
    selected.reserve(std::min(ranked.size(), settings_.maximum_loaded_cells));
    double selected_memory = 0.0;
    std::size_t dropped = 0;
    for (const auto& candidate : ranked) {
        const auto& cell = cells_.at(candidate.id);
        if (selected.size() >= settings_.maximum_loaded_cells ||
            selected_memory + cell.memory_mb > settings_.memory_budget_mb) {
            ++dropped;
            continue;
        }
        selected.push_back(candidate.id);
        selected_memory += cell.memory_mb;
    }
    const std::unordered_set<std::string> selected_set(selected.begin(), selected.end());
    StreamingFrameReceipt receipt;
    receipt.frame = frame_;
    receipt.memory_budget_mb = settings_.memory_budget_mb;
    receipt.cell_budget = settings_.maximum_loaded_cells;
    receipt.dropped_requests = dropped;
    std::size_t requests_remaining = settings_.maximum_requests_per_frame;
    for (const auto& id : selected) {
        auto& cell = cells_.at(id);
        if (!cell.resident && requests_remaining > 0) {
            cell.resident = true;
            receipt.loaded.push_back(id);
            const auto ranking=std::find_if(ranked.begin(),ranked.end(),[&id](const RankedCell& candidate){return candidate.id==id;});
            receipt.load_priorities[id]=ranking==ranked.end()?0:ranking->priority;
            --requests_remaining;
        }
    }
    for (auto& [id, cell] : cells_) {
        if (!cell.resident || selected_set.contains(id)) continue;
        const auto age = static_cast<std::int64_t>(frame_) - cell.last_required_frame;
        if (age > static_cast<std::int64_t>(settings_.unload_hysteresis_frames)) {
            cell.resident = false;
            receipt.unloaded.push_back(id);
        }
    }
    std::sort(receipt.unloaded.begin(), receipt.unloaded.end());
    for (const auto& [id, cell] : cells_) {
        if (cell.resident) {
            receipt.resident.push_back(id);
            receipt.resident_memory_mb += cell.memory_mb;
        }
    }
    std::sort(receipt.resident.begin(), receipt.resident.end());
    for (const auto& id : selected) if (!cells_.at(id).resident) receipt.queued.push_back(id);
    return receipt;
}

const std::unordered_map<std::string, StreamingCell>& WorldStreamingRuntime::cells() const noexcept {
    return cells_;
}

bool WorldStreamingRuntime::resident(const std::string& cell_id) const noexcept {
    const auto found = cells_.find(cell_id);
    return found != cells_.end() && found->second.resident;
}

bool WorldStreamingRuntime::invalidate(const std::string& cell_id) noexcept {
    const auto found=cells_.find(cell_id);
    if(found==cells_.end())return false;
    found->second.resident=false;
    found->second.requested=false;
    return true;
}

std::uint64_t WorldStreamingRuntime::frame() const noexcept { return frame_; }

}  // namespace tc::runtime
