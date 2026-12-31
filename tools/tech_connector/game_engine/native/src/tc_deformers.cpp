#include "tc_runtime_core.h"
#include "tc_deformers.h"

#include <algorithm>
#include <array>
#include <charconv>
#include <cmath>
#include <limits>
#include <numbers>
#include <stdexcept>
#include <string_view>

namespace tc::runtime {

// Each column maps one rest-space normal axis through the ordered stack.
// Hard edges and UV seams may share a position but retain distinct normals.
struct MeshNormalFrame {
    using Matrix = std::array<WorldVector3,3>;
    std::vector<Matrix> columns;
};

namespace deformers {
namespace {

using Kind = MeshDeformerStack::Kind;

double number(const std::string& value) {
    double result{};
    const auto end = value.data() + value.size();
    const auto parsed = std::from_chars(value.data(), end, result);
    if (parsed.ec != std::errc{} || parsed.ptr != end || !std::isfinite(result))
        throw std::runtime_error("Invalid mesh deformer parameter.");
    return result;
}

void update_bounds(CookedCollisionAsset& surface) {
    auto& low = surface.bounds_min;
    auto& high = surface.bounds_max;
    low = high = surface.vertices.front();
    for (const auto& p : surface.vertices) {
        constexpr double limit = std::numeric_limits<float>::max() / 4.;
        if (!(std::abs(p.x) < limit && std::abs(p.y) < limit && std::abs(p.z) < limit))
            throw std::runtime_error("Mesh deformation exceeds render bounds.");
        low.x = std::min(low.x, p.x);
        low.y = std::min(low.y, p.y);
        low.z = std::min(low.z, p.z);
        high.x = std::max(high.x, p.x);
        high.y = std::max(high.y, p.y);
        high.z = std::max(high.z, p.z);
    }
}

void apply_stage(CookedCollisionAsset& surface, MeshNormalFrame& normals,
                 const MeshDeformerStack::Stage& stage,
                 const double seconds) {
    constexpr auto coords = std::array{
        &WorldVector3::x, &WorldVector3::y, &WorldVector3::z
    };
    const auto axis = coords[stage.axis];
    const auto u = coords[(stage.axis + 1) % 3];
    const auto v = coords[(stage.axis + 2) % 3];
    const auto& low = surface.bounds_min;
    const auto& high = surface.bounds_max;
    const double length = high.*axis - low.*axis;
    if (!(length > 0.))
        throw std::runtime_error("Mesh has no extent on the deformer axis.");
    const double center_u = (low.*u + high.*u) * .5;
    const double center_v = (low.*v + high.*v) * .5;
    double amount = stage.amount;
    if (stage.period > 0.)
        amount *= std::sin(2. * std::numbers::pi *
            (std::fmod(seconds,stage.period)/stage.period + std::fmod(stage.phase,360.)/360.));
    if (stage.kind == Kind::melt) {
        // Both legs run from rest-space vertices so rewinding the shape never
        // accumulates errors. The final sample uses the exact identity transform.
        const auto ease = [](double progress) {
            const double t = std::clamp(progress, 0., 1.);
            return t*t*(3. - 2.*t);
        };
        if (stage.duration > 0.) amount *= ease(seconds / stage.duration);
        if (stage.return_duration > 0.)
            amount *= ease((stage.end_time() - seconds) / stage.return_duration);
    }
    if (amount == 0.) return;
    const double angle = amount * (std::numbers::pi / 180.);
    if (stage.kind == Kind::bend && std::abs(angle) * (high.*u - center_u) >= length)
        throw std::runtime_error("Bend radius would invert the mesh cross-section.");
    std::size_t point = 0;
    for (auto& p : surface.vertices) {
        auto& matrix = normals.columns[point++];
        const double distance = p.*axis - low.*axis;
        const double t = distance / length;
        const double x = p.*u - center_u, z = p.*v - center_v;
        if (stage.kind == Kind::melt) {
            if (t < stage.threshold) continue;
            // Compress toward the lower end without folding over the pinned solid.
            // h is height in the softened region and q is height after settling,
            // normalized by the remaining height. dY'/dY = stretch^2 > 0.
            const double soft_length = length * (1. - stage.threshold);
            const double h = (t-stage.threshold)/(1. - stage.threshold);
            const double inverse = 1. / (1. - amount + amount*h);
            const double stretch = (1.-amount)*inverse;
            const double q = h*inverse;
            double pool, slope;
            if (stage.threshold == 0.) {
                // Free base. Expand outwards on the floor, with a flat tangent at both ends.
                pool = (1. - q)*(1. - q)*(1. + 2.*q);
                slope = -6.*q*(1. - q);
            } else {
                // Fixed base. A smooth shoulder peaks one third above the solid boundary.
                const double bulge = 6.75*q*(1.-q)*(1.-q);
                pool = bulge*bulge;
                slope = 13.5*bulge*(1.-q)*(1.-3.*q);
            }
            const double radial = 1. + amount*stage.spread*pool;
            const double derivative = amount*stage.spread*slope*stretch*inverse/soft_length;
            p.*axis -= soft_length*h*(1.-stretch);
            p.*u = center_u+x*radial;
            p.*v = center_v+z*radial;
            // Inverse transpose of the deformation Jacobian, up to a common
            // positive scale. Preserve each normal independently at hard seams.
            for (auto& n : matrix) {
                n.*axis = radial*(n.*axis) - derivative*(x*(n.*u) + z*(n.*v));
                n.*u *= stretch*stretch;
                n.*v *= stretch*stretch;
            }
        } else if (stage.kind == Kind::taper) {
            p.*u += x * amount * t;
            p.*v += z * amount * t;
            for (auto& n : matrix)
                n.*axis = (1.+amount*t)*(n.*axis) - (amount / length)*(x*(n.*u) + z*(n.*v));
        } else {
            const double theta = angle * t;
            const double s = std::sin(theta), c = std::cos(theta);
            if (stage.kind == Kind::twist) {
                p.*u = center_u + x*c - z*s;
                p.*v = center_v + x*s + z*c;
                for (auto& n : matrix) {
                    const double nx = n.*u, nz = n.*v;
                    n.*axis += angle / length * (z*nx - x*nz);
                    n.*u = c*nx - s*nz;
                    n.*v = s*nx + c*nz;
                }
            } else {
                const double stretch = 1. - x * angle / length;
                for (auto& n : matrix) {
                    const double nx = n.*u, ny = n.*axis;
                    n.*u = stretch * nx * c + ny * s;
                    n.*axis = ny * c - stretch * nx * s;
                    n.*v *= stretch;
                }
                if (theta == 0.) continue;
                // Arc length along the neutral centerline equals undeformed height.
                const double half_sine = std::sin(.5 * theta);
                p.*axis = low.*axis + distance * (s / theta) - x*s;
                p.*u = center_u + x*c + distance * (2.*half_sine*half_sine / theta);
            }
        }
    }
    update_bounds(surface);
}

} // namespace

void attach(World& world, std::uint32_t entity, const std::vector<std::string>& record) {
    if (!world.colliders.contains(entity) || record.size() < 7)
        throw std::runtime_error("Mesh deformer record needs a collider and complete stages.");
    auto& collider = world.colliders.at(entity);
    const auto& center = collider.center_offset;
    const auto render = world.renderables.find(entity);
    if (collider.mesh_deformers || collider.terrain_wave || collider.trigger ||
        center.x != 0. || center.y != 0. || center.z != 0. || collider.shape != ColliderShape::triangle_mesh ||
        !collider.cooked || collider.cooked->shape != ColliderShape::triangle_mesh ||
        collider.cooked->vertices.empty() || collider.cooked->triangles.empty() ||
        (render != world.renderables.end() && !render->second.skin_binding.empty()))
        throw std::runtime_error("Mesh deformers require a centered, solid, unskinned triangle mesh.");
    auto stack = std::make_shared<MeshDeformerStack>();
    stack->rest = collider.cooked;
    for (std::size_t i = 2; i < record.size();) {
        Kind kind;
        if (record[i] == "bend") kind = Kind::bend;
        else if (record[i] == "twist") kind = Kind::twist;
        else if (record[i] == "taper") kind = Kind::taper;
        else if (record[i] == "melt") kind = Kind::melt;
        else throw std::runtime_error("Unsupported native mesh deformer.");
        std::size_t fields = kind == Kind::melt ? 6 : 5;
        if (record.size() - i < fields) throw std::runtime_error("Incomplete mesh deformer stage.");
        const auto axis = std::string_view("xyz").find(record[i+1]);
        if (record[i+1].size() != 1 || axis >= 3) throw std::runtime_error("Invalid mesh deformer axis.");
        MeshDeformerStack::Stage stage{kind,axis,number(record[i+2])};
        if (kind == Kind::melt) {
            stage.threshold = number(record[i+3]);
            stage.spread = number(record[i+4]);
            stage.duration = number(record[i+5]);
            if (stage.amount < 0. || stage.amount >= 1. || stage.threshold < 0. || stage.threshold >= 1. ||
                stage.spread < 0. || stage.duration < 0.)
                throw std::runtime_error("Invalid melt height, threshold, spread or duration.");
            if (i+fields < record.size() && record[i+fields] == "reform") {
                if (record.size()-i < fields+3) throw std::runtime_error("Incomplete melt return timing.");
                stage.hold = number(record[i+fields+1]);
                stage.return_duration = number(record[i+fields+2]);
                if (stage.hold < 0. || stage.return_duration <= 0. || !std::isfinite(stage.end_time()))
                    throw std::runtime_error("Invalid melt hold or return duration.");
                fields += 3;
            }
        } else {
            stage.period = number(record[i+3]);
            stage.phase = number(record[i+4]);
            if (stage.period < 0. || (stage.period == 0. && stage.phase != 0.) ||
                (kind == Kind::taper && (stage.amount <= -1. || (stage.period > 0. && stage.amount >= 1.))))
                throw std::runtime_error("Invalid mesh deformer period, phase or scale.");
        }
        stack->stages.push_back(stage);
        stack->animated |= stage.animating_at(0.);
        i += fields;
    }
    collider.mesh_deformers = std::move(stack);
}

void evaluate(Collider& collider, double delta_seconds, bool restart) {
    if (!collider.mesh_deformers || (!restart && !collider.mesh_deformers->animated)) return;
    const auto& stack = *collider.mesh_deformers;
    const double seconds = restart ? 0. : collider.terrain_seconds + delta_seconds;
    // Holding the shape changes only the clock. Keep the existing geometry,
    // contact index and GPU upload unless another stage in this stack moves.
    if (!restart && stack.normals &&
        std::none_of(stack.stages.begin(), stack.stages.end(), [&](const auto& stage) {
            return stage.animating_at(collider.terrain_seconds) &&
                   (stage.period > 0. || collider.terrain_seconds < stage.duration ||
                    seconds > stage.duration + stage.hold);
        })) {
        collider.terrain_seconds = seconds;
        return;
    }
    auto surface = std::make_shared<CookedCollisionAsset>(*stack.rest);
    auto normals = std::make_shared<MeshNormalFrame>();
    normals->columns.resize(surface->vertices.size(), {{{1.,0.,0.},{0.,1.,0.},{0.,0.,1.}}});
    for (const auto& stage : stack.stages)
        apply_stage(*surface, *normals, stage, seconds);
    auto evaluated = std::make_shared<MeshDeformerStack>(stack);
    evaluated->normals = std::move(normals);
    // Once one-shot stages have settled, retain immutable triangles and GPU
    // buffers until restart. Periodic stages in the same stack must keep running.
    evaluated->animated = std::any_of(stack.stages.begin(), stack.stages.end(), [seconds](const auto& stage) {
        return stage.animating_at(seconds);
    });
    const auto& low = surface->bounds_min;
    const auto& high = surface->bounds_max;
    collider.half_extents = {
        std::max(std::abs(low.x), std::abs(high.x)),
        std::max(std::abs(low.y), std::abs(high.y)),
        std::max(std::abs(low.z), std::abs(high.z))
    };
    collider.cooked = std::move(surface);
    collider.mesh_deformers = std::move(evaluated);
    collider.terrain_seconds = seconds;
    ++collider.terrain_revision;
}

WorldVector3 surface_normal(const Collider& collider, std::size_t index, WorldVector3 rest_normal) {
    const auto& m = collider.mesh_deformers->normals->columns.at(index);
    return {
        rest_normal.x*m[0].x + rest_normal.y*m[1].x + rest_normal.z*m[2].x,
        rest_normal.x*m[0].y + rest_normal.y*m[1].y + rest_normal.z*m[2].y,
        rest_normal.x*m[0].z + rest_normal.y*m[1].z + rest_normal.z*m[2].z
    };
}
} // namespace deformers
} // namespace tc::runtime
