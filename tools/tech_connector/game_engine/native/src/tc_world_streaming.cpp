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
    return tick(sources, data_layers, 1.0 / 60.0);
}

StreamingFrameReceipt WorldStreamingRuntime::tick(
    const std::vector<StreamingSource>& sources,
    const std::unordered_map<std::string, StreamingDataLayerState>& data_layers,
    double delta_seconds) {
    ++frame_;
    struct Forecast { const StreamingSource* source; double x, z; };
    std::vector<Forecast> forecasts;
    forecasts.reserve(sources.size());
    for (const auto& source : sources) {
        if (!std::isfinite(source.x) || !std::isfinite(source.z) ||
            !std::isfinite(source.velocity_x) || !std::isfinite(source.velocity_z) ||
            !std::isfinite(source.loading_range) || source.loading_range < 0.0) continue;
        // Crossing the complete loading radius in one sample is a discontinuity.
        // Load the landing zone before resuming ordinary predictive streaming.
        const double travel = std::hypot(source.velocity_x, source.velocity_z) * delta_seconds;
        const double lead = travel >= 0.0 && travel <= source.loading_range ? settings_.preload_seconds : 0.0;
        forecasts.push_back({&source, source.x + source.velocity_x * lead, source.z + source.velocity_z * lead});
    }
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
        for (const auto& forecast : forecasts) {
            const auto& source = *forecast.source;
            double distance = distance_to_bounds(forecast.x, forecast.z, cell.bounds);
            if (distance > source.loading_range) {
                // Retain current coverage when there is room beyond the predicted set.
                if ((forecast.x == source.x && forecast.z == source.z) ||
                    distance_to_bounds(source.x, source.z, cell.bounds) > source.loading_range) continue;
                distance = source.loading_range;
            }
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

    std::vector<const RankedCell*> selected;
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
        selected.push_back(&candidate);
        selected_memory += cell.memory_mb;
    }
    std::unordered_set<std::string> selected_set;
    selected_set.reserve(selected.size());
    for (const auto* candidate : selected) selected_set.insert(candidate->id);
    StreamingFrameReceipt receipt;
    receipt.frame = frame_;
    receipt.memory_budget_mb = settings_.memory_budget_mb;
    receipt.cell_budget = settings_.maximum_loaded_cells;
    receipt.dropped_requests = dropped;
    std::size_t resident_count = 0;
    double resident_memory = 0.0;
    std::vector<StreamingCell*> retained;
    const auto evict = [&](StreamingCell& cell) {
        cell.resident = false;
        --resident_count;
        resident_memory -= cell.memory_mb;
        receipt.unloaded.push_back(cell.id);
    };
    for (auto& [id, cell] : cells_) {
        if (!cell.resident) continue;
        ++resident_count;
        resident_memory += cell.memory_mb;
        if (selected_set.contains(id)) continue;
        const auto age = static_cast<std::int64_t>(frame_) - cell.last_required_frame;
        if (age > static_cast<std::int64_t>(settings_.unload_hysteresis_frames)) {
            evict(cell);
        } else {
            retained.push_back(&cell);
        }
    }
    std::sort(retained.begin(), retained.end(), [](const StreamingCell* a, const StreamingCell* b) {
        if (a->last_required_frame != b->last_required_frame) return a->last_required_frame < b->last_required_frame;
        return a->id < b->id;
    });
    auto next_evict = retained.begin();
    while ((resident_count > settings_.maximum_loaded_cells || resident_memory > settings_.memory_budget_mb)
           && next_evict != retained.end()) {
        evict(**next_evict++);
    }
    std::size_t requests_remaining = settings_.maximum_requests_per_frame;
    for (const auto* candidate : selected) {
        const auto& id = candidate->id;
        auto& cell = cells_.at(id);
        if (cell.resident || requests_remaining == 0) continue;
        const auto fits = [&] {
            return resident_count < settings_.maximum_loaded_cells &&
                   resident_memory + cell.memory_mb <= settings_.memory_budget_mb;
        };
        // Hysteresis is a retention preference, never a budget exemption.
        while (!fits() && next_evict != retained.end()) evict(**next_evict++);
        if (fits()) {
            cell.resident = true;
            ++resident_count;
            resident_memory += cell.memory_mb;
            receipt.loaded.push_back(id);
            receipt.load_priorities[id] = candidate->priority;
            --requests_remaining;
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
    for (const auto* candidate : selected)
        if (!cells_.at(candidate->id).resident) receipt.queued.push_back(candidate->id);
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
