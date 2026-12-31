#pragma once

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

namespace tc::runtime {

struct Collider;
struct CookedCollisionAsset;
struct WorldVector3;
struct MeshNormalFrame;
struct MeshDeformerStack {
    enum class Kind { bend, twist, taper, melt };
    struct Stage {
        Kind kind;
        std::size_t axis;
        double amount{}, period{}, phase{};
        double threshold{}, spread{}, duration{}, hold{}, return_duration{};

        double end_time() const { return duration + hold + return_duration; }
        bool animating_at(double seconds) const {
            return amount != 0. && (period > 0. || end_time() > seconds);
        }
    };
    std::shared_ptr<const CookedCollisionAsset> rest;
    std::vector<Stage> stages;
    std::shared_ptr<const MeshNormalFrame> normals;
    bool animated{};
};
class World;

namespace deformers {
void attach(World& world, std::uint32_t entity, const std::vector<std::string>& record);
void evaluate(Collider& collider, double delta_seconds, bool restart);
WorldVector3 surface_normal(const Collider& collider, std::size_t index, WorldVector3 rest_normal);
} // namespace deformers
} // namespace tc::runtime
