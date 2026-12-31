#include "tc_runtime_core.h"
#include "tc_material_field.h"
#include "tc_crowd_transit.h"
#include "tc_vehicle_rig.h"
#include "tc_drivetrain.h"
#include <tuple>
#include "tc_force_tree.h"
#include "tc_spatial_index.h"

#include <algorithm>
#include <numbers>
#include <bit>
#include <charconv>
#include <chrono>
#include <cctype>
#include <cmath>
#include <cstdint>
#include <fstream>
#include <functional>
#include <iomanip>
#include <limits>
#include <locale>
#include <queue>
#include <sstream>
#include <stdexcept>
#include <unordered_set>

#if defined(_WIN32)
#define NOMINMAX
#include <windows.h>
#endif

namespace tc::runtime {
namespace {

std::filesystem::path save_sidecar_path(std::filesystem::path path, const char* suffix) {
    path += suffix;
    return path;
}

std::string path_utf8(const std::filesystem::path& path) {
#if defined(_WIN32)
    const auto text = path.u8string();
    return std::string(text.begin(), text.end());
#else
    return path.string();
#endif
}

std::filesystem::path path_from_utf8(const std::string& text) {
#if defined(_WIN32)
    return std::filesystem::path(std::u8string(text.begin(), text.end()));
#else
    return std::filesystem::path(text);
#endif
}

Matrix4 multiply_matrix(const Matrix4& left,const Matrix4& right){
    Matrix4 result{};for(int row=0;row<4;++row)for(int column=0;column<4;++column)for(int inner=0;inner<4;++inner)result[row*4+column]+=left[row*4+inner]*right[inner*4+column];return result;
}

double sample_animation_curve(const AnimationCurve& curve,double frame){
    if(curve.keys.empty())return 0.0;if(frame<=curve.keys.front().frame)return curve.keys.front().value;if(frame>=curve.keys.back().frame)return curve.keys.back().value;
    for(std::size_t index=1;index<curve.keys.size();++index){const auto& first=curve.keys[index-1];const auto& second=curve.keys[index];if(frame>second.frame)continue;if(first.interpolation=="constant"||first.interpolation=="stepped")return first.value;const double alpha=(frame-first.frame)/std::max(1.0e-12,second.frame-first.frame);return first.value*(1.0-alpha)+second.value*alpha;}return curve.keys.back().value;
}

double sample_morph_animation_keys(const std::vector<MorphAnimationKey>& keys,double frame){
    if(keys.empty())return 0.0;
    if(frame<=keys.front().frame)return keys.front().value;
    if(frame>=keys.back().frame)return keys.back().value;
    for(std::size_t index=1;index<keys.size();++index){
        const auto& first=keys[index-1];const auto& second=keys[index];
        if(frame>second.frame)continue;
        const double alpha=(frame-first.frame)/std::max(1.0e-12,second.frame-first.frame);
        return first.value*(1.0-alpha)+second.value*alpha;
    }
    return keys.back().value;
}

std::string normalized_attribute(std::string value){value.erase(std::remove_if(value.begin(),value.end(),[](unsigned char character){return character=='_'||character=='.'||character==' ';}),value.end());std::transform(value.begin(),value.end(),value.begin(),[](unsigned char character){return static_cast<char>(std::tolower(character));});return value;}

Matrix4 rotation_matrix(double x_degrees,double y_degrees,double z_degrees){
    constexpr double radians=3.14159265358979323846/180.0;const double x=x_degrees*radians,y=y_degrees*radians,z=z_degrees*radians;const double cx=std::cos(x),sx=std::sin(x),cy=std::cos(y),sy=std::sin(y),cz=std::cos(z),sz=std::sin(z);
    const Matrix4 rx{1,0,0,0,0,cx,sx,0,0,-sx,cx,0,0,0,0,1};const Matrix4 ry{cy,0,-sy,0,0,1,0,0,sy,0,cy,0,0,0,0,1};const Matrix4 rz{cz,sz,0,0,-sz,cz,0,0,0,0,1,0,0,0,0,1};return multiply_matrix(multiply_matrix(rx,ry),rz);
}

using Clock = std::chrono::steady_clock;

double dot(const WorldVector3& first, const WorldVector3& second);
WorldVector3 normalize(const WorldVector3& value, WorldVector3 fallback);
WorldVector3 rotate_local_vector(WorldVector3 value, const TcGraphVector3& rotation_degrees);
std::array<WorldVector3, 3> box_basis(const Transform& transform);
std::pair<Transform, Collider> effective_primitive_collider(
    const Transform& source_transform, const Collider& source_collider);

struct NavigationQueueNode {
    double score{};
    std::size_t cell{};
    bool operator<(const NavigationQueueNode& other) const noexcept { return score > other.score; }
};

const NavigationAgentProfile* navigation_agent_profile(const World& world, EntityId actor) {
    const auto profile = world.navigation_agents.find(actor);
    return profile == world.navigation_agents.end() ? nullptr : &profile->second;
}

double navigation_agent_radius(const World& world, EntityId actor) {
    const auto* profile = navigation_agent_profile(world, actor);
    return profile != nullptr && profile->radius >= 0.0
        ? profile->radius : world.navigation_settings.agent_radius;
}

struct NavigationObstacleFootprint {
    enum class Kind { aabb, polygon, circle, capsule };
    WorldVector3 center{};
    WorldVector3 world_extents{};
    std::array<WorldVector3, 8> vertices{};
    std::size_t vertex_count{};
    WorldVector3 segment_start{};
    WorldVector3 segment_end{};
    double radius{};
    Kind kind{Kind::aabb};
};

double navigation_cross_2d(
    const WorldVector3& origin, const WorldVector3& first, const WorldVector3& second) {
    return (first.x - origin.x) * (second.z - origin.z) -
        (first.z - origin.z) * (second.x - origin.x);
}

std::size_t navigation_convex_hull(
    std::array<WorldVector3, 8> points, std::array<WorldVector3, 8>& result) {
    std::sort(points.begin(), points.end(), [](const WorldVector3& first, const WorldVector3& second) {
        return first.x < second.x || (first.x == second.x && first.z < second.z);
    });
    const auto unique_end = std::unique(points.begin(), points.end(), [](const WorldVector3& first,
                                                                        const WorldVector3& second) {
        return std::abs(first.x - second.x) <= 1.0e-9 &&
            std::abs(first.z - second.z) <= 1.0e-9;
    });
    const std::size_t count = static_cast<std::size_t>(unique_end - points.begin());
    if (count < 3U) return 0U;
    std::array<WorldVector3, 16> hull{};
    std::size_t hull_count = 0U;
    for (std::size_t index = 0U; index < count; ++index) {
        while (hull_count >= 2U && navigation_cross_2d(
            hull[hull_count - 2U], hull[hull_count - 1U], points[index]) <= 1.0e-9)
            --hull_count;
        hull[hull_count++] = points[index];
    }
    const std::size_t lower_count = hull_count;
    for (std::size_t index = count - 1U; index-- > 0U;) {
        while (hull_count > lower_count && navigation_cross_2d(
            hull[hull_count - 2U], hull[hull_count - 1U], points[index]) <= 1.0e-9)
            --hull_count;
        hull[hull_count++] = points[index];
    }
    if (hull_count > 1U) --hull_count;
    const std::size_t result_count = std::min(result.size(), hull_count);
    std::copy_n(hull.begin(), result_count, result.begin());
    return result_count;
}

NavigationObstacleFootprint navigation_obstacle_footprint(
    const Transform& transform, const Collider& collider) {
    NavigationObstacleFootprint result;
    result.center = collider_world_center(transform, collider);
    result.world_extents = collider_world_half_extents(transform, collider);
    const auto [effective_transform, effective] = effective_primitive_collider(transform, collider);
    if (effective.shape == ColliderShape::sphere) {
        result.kind = NavigationObstacleFootprint::Kind::circle;
        result.radius = effective.radius;
        return result;
    }
    if (effective.shape == ColliderShape::capsule) {
        const WorldVector3 axis = effective.world_up ? WorldVector3{0.0, 1.0, 0.0} :
            normalize(rotate_local_vector({0.0, 1.0, 0.0}, effective_transform.rotation),
                      {0.0, 1.0, 0.0});
        result.kind = NavigationObstacleFootprint::Kind::capsule;
        result.radius = effective.radius;
        result.segment_start = {
            result.center.x - axis.x * effective.half_height, 0.0,
            result.center.z - axis.z * effective.half_height,
        };
        result.segment_end = {
            result.center.x + axis.x * effective.half_height, 0.0,
            result.center.z + axis.z * effective.half_height,
        };
        return result;
    }
    if (effective.shape != ColliderShape::box) return result;
    const auto basis = box_basis(effective_transform);
    std::array<WorldVector3, 8> corners{};
    std::size_t corner = 0U;
    for (const double x_sign : {-1.0, 1.0})
        for (const double y_sign : {-1.0, 1.0})
            for (const double z_sign : {-1.0, 1.0}) {
                corners[corner++] = {
                    result.center.x + basis[0].x * effective.half_extents.x * x_sign +
                        basis[1].x * effective.half_extents.y * y_sign +
                        basis[2].x * effective.half_extents.z * z_sign,
                    0.0,
                    result.center.z + basis[0].z * effective.half_extents.x * x_sign +
                        basis[1].z * effective.half_extents.y * y_sign +
                        basis[2].z * effective.half_extents.z * z_sign,
                };
            }
    result.vertex_count = navigation_convex_hull(corners, result.vertices);
    if (result.vertex_count >= 3U) result.kind = NavigationObstacleFootprint::Kind::polygon;
    return result;
}

double navigation_point_segment_distance_2d(
    const WorldVector3& point, const WorldVector3& start, const WorldVector3& end) {
    const double direction_x = end.x - start.x;
    const double direction_z = end.z - start.z;
    const double denominator = direction_x * direction_x + direction_z * direction_z;
    const double alpha = denominator > 1.0e-12 ? std::clamp(
        ((point.x - start.x) * direction_x + (point.z - start.z) * direction_z) /
            denominator, 0.0, 1.0) : 0.0;
    return std::hypot(point.x - (start.x + direction_x * alpha),
                      point.z - (start.z + direction_z * alpha));
}

bool navigation_point_inside_polygon(
    const WorldVector3& point, const NavigationObstacleFootprint& footprint,
    double expansion) {
    bool inside = false;
    double edge_distance = std::numeric_limits<double>::infinity();
    for (std::size_t index = 0U, previous = footprint.vertex_count - 1U;
         index < footprint.vertex_count; previous = index++) {
        const auto& first = footprint.vertices[previous];
        const auto& second = footprint.vertices[index];
        if ((first.z > point.z) != (second.z > point.z) &&
            point.x < (second.x - first.x) * (point.z - first.z) /
                (second.z - first.z) + first.x)
            inside = !inside;
        edge_distance = std::min(
            edge_distance, navigation_point_segment_distance_2d(point, first, second));
    }
    return inside || edge_distance <= expansion;
}

const NavigationArea* navigation_area_at(const World& world, const WorldVector3& point) {
    const NavigationArea* selected = nullptr;
    for (const auto& area : world.navigation_areas) {
        if (point.x < area.minimum_x || point.x > area.maximum_x ||
            point.z < area.minimum_z || point.z > area.maximum_z) continue;
        if (selected == nullptr || area.priority > selected->priority ||
            (area.priority == selected->priority && area.name < selected->name))
            selected = &area;
    }
    return selected;
}

bool navigation_area_excluded(const World& world, EntityId actor, const WorldVector3& point) {
    const auto* profile = navigation_agent_profile(world, actor);
    const auto* area = navigation_area_at(world, point);
    return profile != nullptr && area != nullptr && profile->excluded_areas.contains(area->name);
}

bool navigation_link_allowed(
    const World& world, EntityId actor, const NavigationLink& link) {
    const auto* profile = navigation_agent_profile(world, actor);
    if (profile == nullptr) return true;
    if (link.traversal_mode == "jump") return profile->allow_jump_links;
    if (link.traversal_mode == "teleport") return profile->allow_teleport_links;
    if (link.traversal_mode == "climb") return profile->allow_climb_links;
    if (link.traversal_mode == "vault") return profile->allow_vault_links;
    return profile->allow_walk_links;
}

bool intersects_navigation_obstacle(
    const NavigationObstacleFootprint& obstacle, const WorldVector3& point, double radius) {
    const double dx = std::abs(point.x - obstacle.center.x);
    const double dz = std::abs(point.z - obstacle.center.z);
    using Kind = NavigationObstacleFootprint::Kind;
    if (obstacle.kind == Kind::circle)
        return dx * dx + dz * dz <= (obstacle.radius + radius) * (obstacle.radius + radius);
    if (obstacle.kind == Kind::capsule)
        return navigation_point_segment_distance_2d(
            point, obstacle.segment_start, obstacle.segment_end) <= obstacle.radius + radius;
    if (dx > obstacle.world_extents.x + radius || dz > obstacle.world_extents.z + radius)
        return false;
    return obstacle.kind == Kind::aabb || navigation_point_inside_polygon(point, obstacle, radius);
}

bool active_navigation_obstacle(const World& world, EntityId obstacle) {
    return world.transforms.contains(obstacle) && world.colliders.contains(obstacle) &&
           world.entity_active(obstacle);
}

bool navigation_point_is_blocked(
    const World& world, EntityId actor, const WorldVector3& point) {
    const auto& settings = world.navigation_settings;
    if (!settings.enabled) return false;
    if (point.x < settings.minimum_x || point.x > settings.maximum_x ||
        point.z < settings.minimum_z || point.z > settings.maximum_z) return true;
    for (const auto obstacle : world.navigation_obstacles) {
        if (obstacle == actor || !active_navigation_obstacle(world, obstacle)) continue;
        const auto footprint = navigation_obstacle_footprint(
            world.transforms.at(obstacle), world.colliders.at(obstacle));
        if (intersects_navigation_obstacle(footprint, point, navigation_agent_radius(world, actor)))
            return true;
    }
    return navigation_area_excluded(world, actor, point);
}

double navigation_traversal_cost(
    const World& world, EntityId actor, const WorldVector3& point) {
    const auto* selected = navigation_area_at(world, point);
    if (selected == nullptr) return 1.0;
    const auto* profile = navigation_agent_profile(world, actor);
    if (profile != nullptr) {
        const auto override_cost = profile->area_costs.find(selected->name);
        if (override_cost != profile->area_costs.end()) return override_cost->second;
    }
    return selected->traversal_cost;
}

enum class NavigationLinkTraversalState { none, active, completed };

NavigationLinkTraversalState advance_navigation_link_traversal(
    World& world, EntityId actor, NavigationWaypoint& waypoint, RigidBody& body,
    double delta_seconds) {
    if (waypoint.link_name.empty()) return NavigationLinkTraversalState::none;
    if (!waypoint.traversal_started) {
        waypoint.traversal_started = true;
        waypoint.traversal_start = world.transforms.at(actor).position;
        waypoint.traversal_original_kinematic = body.kinematic;
        world.events.push_back(
            "NavigationLinkStarted:" + world.name(actor) + ":" + waypoint.link_name + ":" +
            waypoint.traversal_mode);
        if (waypoint.traversal_mode == "teleport") {
            world.transforms.at(actor).position = waypoint.point;
            body.velocity = {};
            body.sleeping = false;
            return NavigationLinkTraversalState::completed;
        }
        if (waypoint.traversal_mode == "jump") {
            body.velocity.y = std::max(body.velocity.y, waypoint.traversal_impulse);
            body.sleeping = false;
        }
        if (waypoint.traversal_mode == "climb" || waypoint.traversal_mode == "vault") {
            body.kinematic = true;
            body.velocity = {};
            body.angular_velocity = {};
            body.sleeping = false;
        }
    }
    if (waypoint.traversal_mode != "climb" && waypoint.traversal_mode != "vault")
        return NavigationLinkTraversalState::none;
    waypoint.traversal_elapsed += std::max(0.0, delta_seconds);
    const double duration = std::max(0.05, waypoint.traversal_duration);
    const double alpha = std::clamp(waypoint.traversal_elapsed / duration, 0.0, 1.0);
    const double eased = alpha * alpha * (3.0 - 2.0 * alpha);
    auto position = waypoint.traversal_start;
    position.x += (waypoint.point.x - waypoint.traversal_start.x) * eased;
    position.y += (waypoint.point.y - waypoint.traversal_start.y) * eased;
    position.z += (waypoint.point.z - waypoint.traversal_start.z) * eased;
    if (waypoint.traversal_mode == "vault")
        position.y += std::sin(alpha * 3.14159265358979323846) * waypoint.traversal_height;
    world.transforms.at(actor).position = position;
    world.variables[world.name(actor) + ".navigation_link_progress"] = alpha;
    if (alpha < 1.0) return NavigationLinkTraversalState::active;
    body.kinematic = waypoint.traversal_original_kinematic;
    body.velocity = {};
    body.sleeping = false;
    return NavigationLinkTraversalState::completed;
}

void cancel_navigation_link_traversal(
    World& world, EntityId actor, const std::vector<NavigationWaypoint>& path, RigidBody& body) {
    if (path.empty()) return;
    const auto& waypoint = path.front();
    if (!waypoint.traversal_started ||
        (waypoint.traversal_mode != "climb" && waypoint.traversal_mode != "vault")) return;
    body.kinematic = waypoint.traversal_original_kinematic;
    body.velocity = {};
    body.sleeping = false;
    world.variables[world.name(actor) + ".navigation_link_progress"] = 0.0;
    world.events.push_back(
        "NavigationLinkCancelled:" + world.name(actor) + ":" + waypoint.link_name);
}

std::size_t update_navigation_grid_cache(
    World& world, EntityId actor, NavigationGridCache& cache,
    std::size_t columns, std::size_t rows,
    const std::vector<NavigationObstacleFootprint>* shared_obstacles = nullptr) {
    const auto& settings = world.navigation_settings;
    // Leave clearance for the line between adjacent cell centers. Crowd
    // layers contain only geometry. Each route applies its own area filters.
    const double agent_radius = navigation_agent_radius(world, actor) +
        (shared_obstacles ? 0.5 * settings.cell_size : 0.0);
    const std::size_t tile_size = std::clamp<std::size_t>(
        settings.tile_size_cells, 4U, 128U);
    const bool topology_changed = !cache.initialized || cache.columns != columns ||
        cache.rows != rows || cache.minimum_x != settings.minimum_x ||
        cache.minimum_z != settings.minimum_z || cache.maximum_x != settings.maximum_x ||
        cache.maximum_z != settings.maximum_z || cache.cell_size != settings.cell_size ||
        cache.agent_radius != agent_radius || cache.tile_size_cells != tile_size;
    const auto cell_coordinates = [&](double x, double z) {
        const auto cell_x = static_cast<std::size_t>(std::clamp(
            std::floor((x - settings.minimum_x) / settings.cell_size), 0.0,
            static_cast<double>(columns - 1U)));
        const auto cell_z = static_cast<std::size_t>(std::clamp(
            std::floor((z - settings.minimum_z) / settings.cell_size), 0.0,
            static_cast<double>(rows - 1U)));
        return std::pair{cell_x, cell_z};
    };
    std::unordered_map<EntityId, std::array<std::size_t, 4>> current_obstacles;
    std::unordered_map<EntityId, std::array<double, 18>> current_geometry;
    for (const auto obstacle : world.navigation_obstacles) {
        if (obstacle == actor || !active_navigation_obstacle(world, obstacle)) continue;
        const auto& transform = world.transforms.at(obstacle);
        const auto& collider = world.colliders.at(obstacle);
        const auto footprint = navigation_obstacle_footprint(transform, collider);
        const double extent_x = footprint.world_extents.x + agent_radius;
        const double extent_z = footprint.world_extents.z + agent_radius;
        const double center_x = footprint.center.x;
        const double center_z = footprint.center.z;
        if (center_x + extent_x < settings.minimum_x || center_x - extent_x > settings.maximum_x ||
            center_z + extent_z < settings.minimum_z || center_z - extent_z > settings.maximum_z)
            continue;
        const auto minimum = cell_coordinates(center_x - extent_x, center_z - extent_z);
        const auto maximum = cell_coordinates(center_x + extent_x, center_z + extent_z);
        current_obstacles[obstacle] = {
            minimum.first, minimum.second, maximum.first, maximum.second,
        };
        current_geometry[obstacle] = {
            transform.position.x, transform.position.y, transform.position.z,
            transform.rotation.x, transform.rotation.y, transform.rotation.z,
            transform.scale.x, transform.scale.y, transform.scale.z,
            collider.center_offset.x, collider.center_offset.y, collider.center_offset.z,
            collider.half_extents.x, collider.half_extents.y, collider.half_extents.z,
            collider.radius, collider.half_height, static_cast<double>(collider.shape),
        };
    }
    const std::size_t tile_columns = (columns + tile_size - 1U) / tile_size;
    const std::size_t tile_rows = (rows + tile_size - 1U) / tile_size;
    std::unordered_set<std::size_t> dirty_tiles;
    const auto dirty_stamp = [&](const std::array<std::size_t, 4>& stamp) {
        for (std::size_t tile_z = stamp[1] / tile_size;
             tile_z <= stamp[3] / tile_size; ++tile_z)
            for (std::size_t tile_x = stamp[0] / tile_size;
                 tile_x <= stamp[2] / tile_size; ++tile_x)
                dirty_tiles.insert(tile_z * tile_columns + tile_x);
    };
    if (topology_changed) {
        for (std::size_t tile = 0U; tile < tile_columns * tile_rows; ++tile)
            dirty_tiles.insert(tile);
        cache.blocked.assign(columns * rows, 0U);
    } else {
        for (const auto& [obstacle, old_stamp] : cache.obstacle_cells) {
            const auto current = current_obstacles.find(obstacle);
            const auto old_geometry = cache.obstacle_geometry.find(obstacle);
            const auto new_geometry = current_geometry.find(obstacle);
            if (current == current_obstacles.end() || current->second != old_stamp ||
                old_geometry == cache.obstacle_geometry.end() ||
                new_geometry == current_geometry.end() ||
                old_geometry->second != new_geometry->second) {
                dirty_stamp(old_stamp);
                if (current != current_obstacles.end()) dirty_stamp(current->second);
            }
        }
        for (const auto& [obstacle, current_stamp] : current_obstacles)
            if (!cache.obstacle_cells.contains(obstacle)) dirty_stamp(current_stamp);
    }
    cache.initialized = true;
    cache.minimum_x = settings.minimum_x;
    cache.minimum_z = settings.minimum_z;
    cache.maximum_x = settings.maximum_x;
    cache.maximum_z = settings.maximum_z;
    cache.cell_size = settings.cell_size;
    cache.agent_radius = agent_radius;
    cache.columns = columns;
    cache.rows = rows;
    cache.tile_size_cells = tile_size;
    cache.obstacle_cells = std::move(current_obstacles);
    cache.obstacle_geometry = std::move(current_geometry);
    for (const auto tile : dirty_tiles) {
        const std::size_t tile_x = tile % tile_columns;
        const std::size_t tile_z = tile / tile_columns;
        const std::size_t minimum_x = tile_x * tile_size;
        const std::size_t minimum_z = tile_z * tile_size;
        const std::size_t maximum_x = std::min(columns, minimum_x + tile_size);
        const std::size_t maximum_z = std::min(rows, minimum_z + tile_size);
        for (std::size_t z = minimum_z; z < maximum_z; ++z)
            std::fill(
                cache.blocked.begin() + static_cast<std::ptrdiff_t>(z * columns + minimum_x),
                cache.blocked.begin() + static_cast<std::ptrdiff_t>(z * columns + maximum_x),
                static_cast<std::uint8_t>(0U));
        for (std::size_t z = minimum_z; z < maximum_z; ++z) {
            for (std::size_t x = minimum_x; x < maximum_x; ++x) {
                const WorldVector3 point{
                    settings.minimum_x + (static_cast<double>(x) + 0.5) * settings.cell_size,
                    world.transforms.at(actor).position.y,
                    settings.minimum_z + (static_cast<double>(z) + 0.5) * settings.cell_size,
                };
                cache.blocked[z * columns + x] = shared_obstacles
                    ? std::any_of(shared_obstacles->begin(), shared_obstacles->end(),
                        [&](const auto& shape) { return intersects_navigation_obstacle(shape, point, agent_radius); })
                    : navigation_point_is_blocked(world, actor, point);
            }
        }
    }
    cache.last_rebuilt_tiles = dirty_tiles.size();
    if (!dirty_tiles.empty()) {
        ++cache.revision;
        const auto prefix = world.name(actor) + ".";
        world.variables[prefix + "navigation_revision"] = static_cast<double>(cache.revision);
        world.variables[prefix + "navigation_rebuilt_tiles"] =
            static_cast<double>(dirty_tiles.size());
        world.events.push_back(
            "NavigationTilesRebuilt:" + world.name(actor) + ":" +
            std::to_string(dirty_tiles.size()) + ":" + std::to_string(cache.revision));
    }
    return dirty_tiles.size();
}

std::size_t refresh_navigation_grid_cache(
    World& world, EntityId actor, NavigationGridCache& cache) {
    const auto& settings = world.navigation_settings;
    if (!settings.enabled || settings.cell_size <= 0.0) return 0U;
    const auto columns = static_cast<std::size_t>(std::ceil(
        (settings.maximum_x - settings.minimum_x) / settings.cell_size));
    const auto rows = static_cast<std::size_t>(std::ceil(
        (settings.maximum_z - settings.minimum_z) / settings.cell_size));
    if (columns == 0U || rows == 0U || columns > 262144U ||
        rows > 262144U || columns * rows > 262144U) return 0U;
    return update_navigation_grid_cache(world, actor, cache, columns, rows);
}

WorldVector3 subtract(const WorldVector3&, const WorldVector3&);
WorldVector3 add(const WorldVector3&, const WorldVector3&);
WorldVector3 scale(const WorldVector3&, double);

// A height field is derived from the actual static support faces. Gaps
// are absent samples. The implicit physics safety floor is never walkable.
// One cell may be visited on different floors in the same search. Reuse
// the directed surface transitions across walkers with the same geometry
// and movement limits. Exact starts and goals belong to individual routes.
struct CrowdExits {
    static constexpr std::size_t invalid = std::numeric_limits<std::size_t>::max();
    static constexpr std::size_t unknown = invalid - 1;
    struct Layer {
        std::size_t cell, next_in_cell;
        double height;
        std::array<std::size_t,8> neighbors;
        bool checked{}, supported{};
    };
    std::vector<std::size_t> heads;
    std::vector<Layer> layers;
    void clear() {
        heads.clear();
        layers.clear();
    }
    std::size_t locate(std::size_t cell, double height) {
        for (auto id = heads[cell]; id != invalid; id = layers[id].next_in_cell)
            if (std::abs(layers[id].height - height) < 1.e-5) return id;
        const auto id = layers.size();
        layers.push_back({cell, heads[cell], height, {}});
        layers.back().neighbors.fill(unknown);
        heads[cell] = id;
        return id;
    }
};

struct CrowdGround {
    const CrowdFloor* face{};
    double height{};
};

struct CrowdTerrain {
    const WalkSurfaceIndex* floors{};
    double slope_cos{}, step{}, edge{};
    CrowdExits* exits{};
    double ground_offset{}, agent_height{1.8};

    CrowdGround sample(const WorldVector3& point) const {
        CrowdGround ground;
        // Follow the current elevation under a bridge. Close steps and
        // overlapping ramp/floor pairs still use the higher walking face.
        const double reach = point.y - ground_offset +
            std::min(agent_height-1.e-6,std::max(step + .05, agent_height * .5));
        double ceiling = std::numeric_limits<double>::infinity();
        floors->visit(point.x, point.z, [&](const CrowdFloor& face) {
            double y;
            if (face.triangle && (point.x < face.min_x || point.x > face.max_x ||
                                  point.z < face.min_z || point.z > face.max_z)) return;
            if (!face.supports(point.x, point.z, y)) return;
            if (floors->layered && y > reach)
                ceiling = std::min(ceiling, y - face.thickness);
            else if (!ground.face || y > ground.height + 1.e-7 ||
                     (std::abs(y - ground.height) <= 1.e-7 && face.normal.y > ground.face->normal.y))
                ground = {&face, y};
        });
        if (ground.face && (ground.face->normal.y + 1.e-7 < slope_cos ||
                            ceiling < ground.height + agent_height - 1.e-6)) return {};
        return ground;
    }

    static double elevation(const CrowdFloor& face, const WorldVector3& point) {
        return face.top.y - ((point.x - face.top.x) * face.normal.x +
                             (point.z - face.top.z) * face.normal.z) / face.normal.y;
    }

    // A radius probe or a single grid edge may cross several small
    // triangles. Test the open intervals between all clipped edges, so
    // neither a thin crack nor an intervening steep face is skipped.
    bool crosses_faces(const WorldVector3& a, CrowdGround start,
                       const WorldVector3& b, CrowdGround end) const {
        // Typical seams need only two cuts. Keep long, finely tessellated
        // crossings exact without allocating in each ordinary foot probe.
        std::array<double,16> local;
        std::vector<double> extra;
        std::size_t count = 0;
        const auto append = [&](double t) {
            if (count < local.size()) local[count] = t;
            else {
                if (extra.empty()) extra.assign(local.begin(),local.end());
                extra.push_back(t);
            }
            ++count;
        };
        floors->visit_bounds(std::min(a.x,b.x), std::min(a.z,b.z),
                             std::max(a.x,b.x), std::max(a.z,b.z), [&](const CrowdFloor& face) {
            double lo = 0, hi = 1;
            if (!face.span(a,b,lo,hi)) return;
            if (lo > 0 && lo < 1) append(lo);
            if (hi > 0 && hi < 1) append(hi);
        });
        if (!count && start.face == end.face) return true;
        append(1.);
        auto* cuts = extra.empty() ? local.data() : extra.data();
        std::sort(cuts, cuts + count);
        const auto delta = subtract(b,a);
        const auto at = [&](double t) { return add(a, scale(delta,t)); };
        auto face = start.face;
        double previous = 0;
        for (std::size_t i=0; i<count; ++i) {
            const double cut = cuts[i];
            if (cut <= previous + 1.e-8) continue;
            auto mid = at(.5 * (previous + cut));
            mid.y = elevation(*face, mid) + ground_offset;
            const auto next = sample(mid);
            if (!next.face) return false;
            const auto seam = at(previous);
            if (std::abs(elevation(*face,seam) - elevation(*next.face,seam)) > step + 1.e-5)
                return false;
            face = next.face;
            previous = cut;
        }
        return std::abs(elevation(*face,b) - end.height) <= step + 1.e-5;
    }

    bool connected(const WorldVector3& a, CrowdGround start,
                   const WorldVector3& b, CrowdGround end) const {
        if (!start.face || !end.face) return false;
        if (!floors->layered) {
            if (start.face == end.face) return true;
            // The two convex faces usually meet along a single seam.
            double lo = 0, last = 1, first = 0, hi = 1;
            if (start.face->span(a,b,lo,last) && end.face->span(a,b,first,hi) &&
                first <= last + 1.e-7) {
                const auto seam = add(a, scale(subtract(b,a), end.height > start.height ? first : last));
                return std::abs(elevation(*start.face,seam) - elevation(*end.face,seam)) <= step + 1.e-5;
            }
        }
        return crosses_faces(a,start,b,end);
    }

    bool supports(WorldVector3 point, CrowdGround ground) const {
        if (!ground.face) return false;
        point.y = ground.height + ground_offset;
        for (const auto& offset : {WorldVector3{edge,0,0}, {-edge,0,0}, {0,0,edge}, {0,0,-edge}}) {
            const auto probe = add(point, offset);
            if (!connected(point, ground, probe, sample(probe))) return false;
        }
        return true;
    }

    CrowdGround follow(const WorldVector3& a, const WorldVector3& b,
                       std::size_t destination = CrowdExits::invalid) const {
        const int count = std::max(1, static_cast<int>(std::ceil(std::hypot(b.x-a.x,b.z-a.z) /
            std::max(0.05, edge))));
        auto from = a;
        auto ground = sample(a);
        for (int i = 1; i <= count; ++i) {
            auto to = add(a, scale(subtract(b,a), double(i)/count));
            to.y = ground.height + ground_offset;
            const auto next = sample(to);
            if (!connected(from,ground,to,next)) return {};
            if (i == count && destination != CrowdExits::invalid) {
                const auto node = exits->locate(destination,next.height);
                auto& layer = exits->layers[node];
                if (!layer.checked) {
                    layer.supported = supports(to,next);
                    layer.checked = true;
                }
                if (!layer.supported) return {};
            } else if (!supports(to,next)) return {};
            ground = next;
            from = to;
        }
        return ground;
    }
    bool advance(const WorldVector3& a, const WorldVector3& b) const {
        return follow(a,b).face != nullptr;
    }
    bool walkable(const WorldVector3& a, const WorldVector3& b) const {
        const auto end = follow(a,b);
        return end.face && std::abs(end.height + ground_offset - b.y) <= .05;
    }
};

std::vector<NavigationWaypoint> plan_navigation_path(
    World& world, EntityId actor, const WorldVector3& requested_destination,
    NavigationGridCache& navigation_cache, bool grid_ready = false,
    const CrowdTerrain* terrain = nullptr) {
    const auto& settings = world.navigation_settings;
    if (!settings.enabled || !world.transforms.contains(actor)) {
        NavigationWaypoint waypoint;
        waypoint.point = requested_destination;
        return {std::move(waypoint)};
    }
    const std::size_t columns = static_cast<std::size_t>(std::ceil(
        (settings.maximum_x - settings.minimum_x) / settings.cell_size));
    const std::size_t rows = static_cast<std::size_t>(std::ceil(
        (settings.maximum_z - settings.minimum_z) / settings.cell_size));
    if (columns == 0U || rows == 0U || columns * rows > 262144U) return {};
    const auto cell_index = [columns](std::size_t x, std::size_t z) { return z * columns + x; };
    const auto cell_coordinates = [&](const WorldVector3& point) {
        const auto x = static_cast<std::size_t>(std::clamp(
            std::floor((point.x - settings.minimum_x) / settings.cell_size), 0.0,
            static_cast<double>(columns - 1U)));
        const auto z = static_cast<std::size_t>(std::clamp(
            std::floor((point.z - settings.minimum_z) / settings.cell_size), 0.0,
            static_cast<double>(rows - 1U)));
        return std::pair{x, z};
    };
    const auto cell_center = [&](std::size_t cell, double y) {
        const auto x = cell % columns;
        const auto z = cell / columns;
        return WorldVector3{
            settings.minimum_x + (static_cast<double>(x) + 0.5) * settings.cell_size, y,
            settings.minimum_z + (static_cast<double>(z) + 0.5) * settings.cell_size,
        };
    };
    if (!grid_ready) update_navigation_grid_cache(world, actor, navigation_cache, columns, rows);
    std::vector<std::uint8_t> blocked = navigation_cache.blocked;
    const auto start_coordinates = cell_coordinates(world.transforms.at(actor).position);
    const auto requested_coordinates = cell_coordinates(requested_destination);
    const auto& origin = world.transforms.at(actor).position;
    const auto start_cell = cell_index(start_coordinates.first, start_coordinates.second);
    const auto goal_cell = cell_index(requested_coordinates.first, requested_coordinates.second);
    if (grid_ready && start_cell == goal_cell && (!terrain || terrain->walkable(origin, requested_destination)))
        return {NavigationWaypoint{requested_destination}};
    blocked[start_cell] = 0U;
    if (const auto* profile = navigation_agent_profile(world, actor);
        profile != nullptr && !profile->excluded_areas.empty()) {
        for (std::size_t cell = 0; cell < blocked.size(); ++cell) {
            if (navigation_area_excluded(
                    world, actor, cell_center(cell, world.transforms.at(actor).position.y)))
                blocked[cell] = 1U;
        }
        blocked[start_cell] = 0U;
    }
    // Reserve two private endpoint states before the shared surface
    // nodes. Non-terrain paths retain their original grid cell indices.
    const std::size_t start = terrain ? 0 : start_cell;
    std::size_t goal = terrain ? 1 : goal_cell;
    auto* graph = terrain ? terrain->exits : nullptr;
    if (graph && graph->heads.empty()) graph->heads.assign(blocked.size(), CrowdExits::invalid);
    const auto grid_cell = [&](std::size_t id) {
        if (!graph) return id;
        if (id == start) return start_cell;
        if (id == goal) return goal_cell;
        return graph->layers[id-2].cell;
    };
    const auto position = [&](std::size_t id) {
        if (!graph) return cell_center(id, origin.y);
        if (id == start) return origin;
        if (id == goal) return requested_destination;
        const auto& layer = graph->layers[id-2];
        return cell_center(layer.cell, layer.height + terrain->ground_offset);
    };
    const auto neighbor = [&](std::size_t id, std::size_t cell, int dx, int dz) {
        if (!graph) return cell;
        const auto from = position(id);
        if (cell == goal_cell && terrain->walkable(from,requested_destination)) return goal;
        const int direction = (dz + 1) * 3 + dx + 1;
        const int slot = direction > 4 ? direction - 1 : direction;
        if (id != start) {
            const auto cached = graph->layers[id-2].neighbors[slot];
            if (cached != CrowdExits::unknown) return cached;
        }
        const auto ground = terrain->follow(from,cell_center(cell,from.y),cell);
        const auto next = ground.face ? graph->locate(cell,ground.height) + 2 : CrowdExits::invalid;
        if (id != start) graph->layers[id-2].neighbors[slot] = next;
        return next;
    };
    if (terrain && blocked[goal_cell]) return {};
    if (!terrain && blocked[goal]) {
        std::queue<std::size_t> pending;
        std::vector<std::uint8_t> visited(blocked.size(), 0U);
        pending.push(goal); visited[goal] = 1U;
        bool found = false;
        while (!pending.empty() && !found) {
            const auto cell = pending.front(); pending.pop();
            const auto x = cell % columns; const auto z = cell / columns;
            for (const auto& [dx, dz] : {std::pair{-1, 0}, {1, 0}, {0, -1}, {0, 1}}) {
                const auto nx = static_cast<long long>(x) + dx;
                const auto nz = static_cast<long long>(z) + dz;
                if (nx < 0 || nz < 0 || nx >= static_cast<long long>(columns) || nz >= static_cast<long long>(rows)) continue;
                const auto next = cell_index(static_cast<std::size_t>(nx), static_cast<std::size_t>(nz));
                if (visited[next]) continue;
                visited[next] = 1U;
                if (!blocked[next]) { goal = next; found = true; break; }
                pending.push(next);
            }
        }
        if (!found) return {};
    }
    const double infinity = std::numeric_limits<double>::infinity();
    const auto state_count = graph ? graph->layers.size() + 2 : blocked.size();
    std::vector<double> costs(state_count, infinity);
    std::vector<std::size_t> previous(state_count, CrowdExits::invalid);
    std::vector<std::size_t> previous_link(state_count, CrowdExits::invalid);
    std::priority_queue<NavigationQueueNode> open;
    costs[start] = 0.0;
    open.push({0.0, start});
    const auto heuristic_for = [&](std::size_t cell) {
        if (!world.navigation_links.empty()) return 0.0;
        cell = grid_cell(cell);
        const auto target = grid_cell(goal);
        const double remaining_x = std::abs(
            static_cast<double>(cell % columns) - static_cast<double>(target % columns));
        const double remaining_z = std::abs(
            static_cast<double>(cell / columns) - static_cast<double>(target / columns));
        return std::max(remaining_x, remaining_z) +
            0.4142135623730951 * std::min(remaining_x, remaining_z);
    };
    while (!open.empty()) {
        const auto current = open.top().cell; open.pop();
        if (current == goal) break;
        const auto x = grid_cell(current) % columns; const auto z = grid_cell(current) / columns;
        for (int dz = -1; dz <= 1; ++dz) for (int dx = -1; dx <= 1; ++dx) {
            if (dx == 0 && dz == 0) continue;
            const auto nx = static_cast<long long>(x) + dx;
            const auto nz = static_cast<long long>(z) + dz;
            if (nx < 0 || nz < 0 || nx >= static_cast<long long>(columns) || nz >= static_cast<long long>(rows)) continue;
            const auto cell = cell_index(static_cast<std::size_t>(nx), static_cast<std::size_t>(nz));
            if (blocked[cell]) continue;
            if (dx != 0 && dz != 0 &&
                (blocked[cell_index(static_cast<std::size_t>(nx), z)] ||
                 blocked[cell_index(x, static_cast<std::size_t>(nz))])) continue;

            const auto next = neighbor(current,cell,dx,dz);
            if (next == CrowdExits::invalid) continue;
            if (next >= costs.size()) {
                costs.resize(next+1, infinity);
                previous.resize(next+1, CrowdExits::invalid);
                previous_link.resize(next+1, CrowdExits::invalid);
            }
            const double step = dx != 0 && dz != 0 ? 1.4142135623730951 : 1.0;
            const double candidate = costs[current] + step * navigation_traversal_cost(world, actor, position(next));
            if (candidate >= costs[next]) continue;
            costs[next] = candidate; previous[next] = current;
            previous_link[next] = std::numeric_limits<std::size_t>::max();
            open.push({candidate + heuristic_for(next), next});
        }
        for (std::size_t link_index = 0; link_index < world.navigation_links.size(); ++link_index) {
            const auto& link = world.navigation_links[link_index];
            if (!navigation_link_allowed(world, actor, link)) continue;
            const auto start_point = cell_coordinates(link.start);
            const auto end_point = cell_coordinates(link.end);
            const auto link_start = cell_index(start_point.first, start_point.second);
            const auto link_end = cell_index(end_point.first, end_point.second);
            std::size_t next = std::numeric_limits<std::size_t>::max();
            if (current == link_start) next = link_end;
            else if (link.bidirectional && current == link_end) next = link_start;
            if (next == std::numeric_limits<std::size_t>::max() || blocked[next]) continue;
            const double candidate = costs[current] + link.traversal_cost *
                navigation_traversal_cost(
                    world, actor, cell_center(next, world.transforms.at(actor).position.y));
            if (candidate >= costs[next]) continue;
            costs[next] = candidate;
            previous[next] = current;
            previous_link[next] = link_index;
            open.push({candidate + heuristic_for(next), next});
        }
    }
    if (goal != start && previous[goal] == std::numeric_limits<std::size_t>::max()) return {};
    std::vector<std::size_t> cells;
    for (auto current = goal; current != start; current = previous[current]) cells.push_back(current);
    std::reverse(cells.begin(), cells.end());
    const auto visible_corridor_cost = [&](std::size_t from, std::size_t to) {
        if (terrain && !terrain->walkable(position(from),position(to))) return std::pair{false, infinity};
        from = grid_cell(from);
        to = grid_cell(to);
        long long x = static_cast<long long>(from % columns);
        long long z = static_cast<long long>(from / columns);
        const long long target_x = static_cast<long long>(to % columns);
        const long long target_z = static_cast<long long>(to / columns);
        const long long difference_x = std::abs(target_x - x);
        const long long difference_z = std::abs(target_z - z);
        const long long step_x = x < target_x ? 1LL : -1LL;
        const long long step_z = z < target_z ? 1LL : -1LL;
        long long error = difference_x - difference_z;
        double traversal_cost = 0.0;
        while (x != target_x || z != target_z) {
            const long long previous_x = x;
            const long long previous_z = z;
            const long long doubled_error = error * 2LL;
            if (doubled_error > -difference_z) {
                error -= difference_z;
                x += step_x;
            }
            if (doubled_error < difference_x) {
                error += difference_x;
                z += step_z;
            }
            const auto next = cell_index(
                static_cast<std::size_t>(x), static_cast<std::size_t>(z));
            if (blocked[next]) return std::pair{false, infinity};
            const bool diagonal = x != previous_x && z != previous_z;
            if (diagonal &&
                (blocked[cell_index(static_cast<std::size_t>(x),
                                    static_cast<std::size_t>(previous_z))] ||
                 blocked[cell_index(static_cast<std::size_t>(previous_x),
                                    static_cast<std::size_t>(z))]))
                return std::pair{false, infinity};
            traversal_cost += (diagonal ? 1.4142135623730951 : 1.0) *
                navigation_traversal_cost(
                    world, actor, cell_center(next, world.transforms.at(actor).position.y));
        }
        return std::pair{true, traversal_cost};
    };
    std::vector<std::size_t> corridor_indices;
    corridor_indices.reserve(cells.size());
    std::size_t cursor = 0U;
    std::size_t anchor_cell = start;
    while (cursor < cells.size()) {
        std::size_t link_position = cursor;
        while (link_position < cells.size() &&
               previous_link[cells[link_position]] == std::numeric_limits<std::size_t>::max())
            ++link_position;
        if (link_position > cursor) {
            const std::size_t regular_end = link_position - 1U;
            while (cursor <= regular_end) {
                std::size_t selected = cursor;
                for (std::size_t candidate = regular_end + 1U; candidate-- > cursor;) {
                    const auto [visible, direct_cost] =
                        visible_corridor_cost(anchor_cell, cells[candidate]);
                    const double authored_cost = costs[cells[candidate]] - costs[anchor_cell];
                    if (visible && direct_cost <= authored_cost + 1.0e-6) {
                        selected = candidate;
                        break;
                    }
                }
                corridor_indices.push_back(selected);
                anchor_cell = cells[selected];
                cursor = selected + 1U;
            }
        }
        if (link_position < cells.size()) {
            corridor_indices.push_back(link_position);
            anchor_cell = cells[link_position];
            cursor = link_position + 1U;
        }
    }
    std::vector<NavigationWaypoint> path;
    path.reserve(corridor_indices.size());
    for (const auto corridor_index : corridor_indices) {
        const auto cell = cells[corridor_index];
        NavigationWaypoint waypoint;
        waypoint.point = position(cell);
        const auto link_index = previous_link[cell];
        if (link_index != std::numeric_limits<std::size_t>::max()) {
            const auto& link = world.navigation_links[link_index];
            waypoint.link_name = link.name;
            waypoint.traversal_mode = link.traversal_mode;
            waypoint.traversal_impulse = link.traversal_impulse;
            waypoint.traversal_duration = link.traversal_duration;
            waypoint.traversal_height = link.traversal_height;
            const auto link_end_coordinates = cell_coordinates(link.end);
            const auto link_end_cell = cell_index(
                link_end_coordinates.first, link_end_coordinates.second);
            waypoint.point.y = cell == link_end_cell ? link.end.y : link.start.y;
        }
        path.push_back(std::move(waypoint));
    }
    if (!path.empty() && path.back().link_name.empty() &&
        grid_cell(goal) == goal_cell)
        path.back().point = requested_destination;
    const auto actor_prefix = world.name(actor) + ".";
    world.variables[actor_prefix + "navigation_raw_waypoints"] =
        static_cast<double>(cells.size());
    world.variables[actor_prefix + "navigation_waypoints"] =
        static_cast<double>(path.size());
    world.variables[actor_prefix + "navigation_corridor_reduction"] =
        static_cast<double>(cells.size() - path.size());
    if (path.size() < cells.size())
        world.events.push_back(
            "NavigationPathOptimized:" + world.name(actor) + ":" +
            std::to_string(cells.size()) + ":" + std::to_string(path.size()));
    return path;
}

struct BehaviorEvaluation {
    bool success{false};
    double action{0.0};
    double score{0.0};
    std::size_t visited{0U};
};

BehaviorEvaluation evaluate_behavior_tree(const World& world, const BehaviorTree& tree) {
    std::unordered_set<std::string> visiting;
    std::function<BehaviorEvaluation(const std::string&)> visit =
        [&](const std::string& node_id) -> BehaviorEvaluation {
        const auto found = tree.nodes.find(node_id);
        if (found == tree.nodes.end() || !visiting.insert(node_id).second) return {};
        const auto& node = found->second;
        BehaviorEvaluation result;
        result.visited = 1U;
        const auto compare = [](double actual, const BehaviorCondition& condition) {
            if (condition.comparison == "not_equal") return std::abs(actual - condition.value) > 1.0e-9;
            if (condition.comparison == "greater") return actual > condition.value;
            if (condition.comparison == "greater_equal") return actual >= condition.value;
            if (condition.comparison == "less") return actual < condition.value;
            if (condition.comparison == "less_equal") return actual <= condition.value;
            return std::abs(actual - condition.value) <= 1.0e-9;
        };
        for (const auto& condition : node.conditions) {
            const auto value = world.variables.find(condition.variable);
            if (!compare(value == world.variables.end() ? 0.0 : value->second, condition)) {
                visiting.erase(node_id);
                return result;
            }
        }
        if (node.kind == "action") {
            result = {true, node.action, node.utility, 1U};
        } else if (node.kind == "selector") {
            for (const auto& child : node.children) {
                auto child_result = visit(child);
                result.visited += child_result.visited;
                if (child_result.success) {
                    result.success = true;
                    result.action = child_result.action;
                    result.score = node.utility + child_result.score;
                    break;
                }
            }
        } else if (node.kind == "sequence") {
            result.success = true;
            result.score = node.utility;
            for (const auto& child : node.children) {
                auto child_result = visit(child);
                result.visited += child_result.visited;
                if (!child_result.success) {
                    result.success = false;
                    result.action = 0.0;
                    break;
                }
                result.score += child_result.score;
                if (child_result.action != 0.0) result.action = child_result.action;
            }
        } else if (node.kind == "utility_selector") {
            bool selected = false;
            for (const auto& child : node.children) {
                auto child_result = visit(child);
                result.visited += child_result.visited;
                if (!child_result.success) continue;
                child_result.score += node.utility;
                if (!selected || child_result.score > result.score + 1.0e-9 ||
                    (std::abs(child_result.score - result.score) <= 1.0e-9 &&
                     child_result.action < result.action)) {
                    result.success = true;
                    result.action = child_result.action;
                    result.score = child_result.score;
                    selected = true;
                }
            }
        }
        visiting.erase(node_id);
        return result;
    };
    return visit(tree.root);
}

std::vector<std::string> fields(const std::string& line) {
    std::vector<std::string> result;
    std::size_t start = 0;
    while (start <= line.size()) {
        const auto end = line.find('\t', start);
        result.push_back(line.substr(start, end == std::string::npos ? end : end - start));
        if (end == std::string::npos) {
            break;
        }
        start = end + 1;
    }
    return result;
}

std::string decode(const std::string& value) {
    std::string result;
    result.reserve(value.size());
    for (std::size_t index = 0; index < value.size(); ++index) {
        if (value[index] == '%' && index + 2 < value.size() &&
            std::isxdigit(static_cast<unsigned char>(value[index + 1])) != 0 &&
            std::isxdigit(static_cast<unsigned char>(value[index + 2])) != 0) {
            const auto hex = value.substr(index + 1, 2);
            unsigned int code = 0;
            std::istringstream(hex) >> std::hex >> code;
            result.push_back(static_cast<char>(code));
            index += 2;
        } else {
            result.push_back(value[index]);
        }
    }
    return result;
}

std::string encode(const std::string& value) {
    std::ostringstream result;
    result << std::uppercase << std::hex;
    for (const unsigned char character : value) {
        if (character == '%' || character == '\t' || character == '\n' || character == '\r') {
            result << '%' << std::setw(2) << std::setfill('0') << static_cast<unsigned int>(character);
        } else {
            result << static_cast<char>(character);
        }
    }
    return result.str();
}

float number(const std::vector<std::string>& row, std::size_t index, float fallback = 0.0F) {
    if (index >= row.size()) {
        return fallback;
    }
    const float value = std::stof(row[index]);
    if (!std::isfinite(value)) {
        throw std::runtime_error("Runtime manifest contains a non-finite number");
    }
    return value;
}

double real_number(const std::vector<std::string>& row, std::size_t index, double fallback = 0.0) {
    if (index >= row.size()) return fallback;
    const double value = std::stod(row[index]);
    if (!std::isfinite(value)) throw std::runtime_error("Runtime manifest contains a non-finite number");
    return value;
}

std::shared_ptr<const SurfaceDetail> read_surface_detail(const std::vector<std::string>& row) {
    const bool extended=row[0]=="SURFACE_V2" || row[0]=="LAYER_SURFACE_V2";
    const std::size_t controls=extended?32:28;
    if (row.size()!=controls+2 || row[1].empty())
        throw std::runtime_error(row[0]+" requires a target and "+std::to_string(controls)+" numeric controls.");
    auto control=[&](std::size_t index,const char* name,double minimum=0,double maximum=1,bool integer=false) {
        const auto& str=row[index];
        const char* end=str.data()+str.size();
        double value{};
        const auto result=std::from_chars(str.data(),end,value);
        if(result.ec!=std::errc{} || result.ptr!=end || !std::isfinite(value) ||
           value<minimum || value>maximum || (integer && value!=std::floor(value)))
            throw std::runtime_error("Invalid "+row[0]+" "+name+" on "+decode(row[1]));
        return static_cast<float>(value);
    };
    const float angle=control(5,"angle",-360,360);
    const float radians=angle*std::numbers::pi_v<float>/180.0F;
    const float seed=control(29,"seed");
    return std::make_shared<SurfaceDetail>(SurfaceDetail{
        control(2,"pattern",extended?9:0,extended?14:8,true),control(3,"scale",0.1,4096),control(4,"detail"),angle,
        {control(6,"accent.r"),control(7,"accent.g"),control(8,"accent.b")},control(9,"variation"),
        control(10,"wear"),control(11,"wetness"),control(12,"fuzz"),control(13,"pile"),
        control(14,"thread_width"),control(15,"compression"),control(16,"thickness"),control(17,"scatter"),
        control(18,"toon"),control(19,"bands",2,12,true),control(20,"softness"),control(21,"rim"),
        {control(22,"shadow.r"),control(23,"shadow.g"),control(24,"shadow.b")},control(25,"halftone"),
        control(26,"ink"),control(27,"highlight"),control(28,"freckles"),seed,
        std::cos(radians),std::sin(radians),37.7F*seed,113.1F*seed,
        extended?control(30,"speed",-4,4):0.0F,extended?control(31,"intensity",0,16):1.0F,
        extended?control(32,"width"):.35F,extended?control(33,"phase"):0.0F
    });
}

static std::uint16_t normalized_volume_sample(float sample) {
    if (!(sample>=0.F && sample<=1.F))
        throw std::runtime_error("Volume samples must be finite and normalized to [0,1].");
    return static_cast<std::uint16_t>(sample*65535.F+.5F);
}

std::shared_ptr<const ScientificVolume> read_scientific_volume(
    const std::filesystem::path& manifest, const std::vector<std::string>& row) {
    if (row.size()<9 || row[1].empty())
        throw std::runtime_error("SCIENTIFIC_VOLUME requires path, center XYZ, size XYZ and extinction.");
    auto field = std::make_shared<ScientificVolume>();
    auto scalar = [&](std::size_t index) {
        const auto& text=row[index];
        const char* end=text.data()+text.size();
        double value{};
        const auto result=std::from_chars(text.data(), end, value);
        if (result.ec!=std::errc{} || result.ptr!=end || !std::isfinite(value) ||
            std::abs(value)>std::numeric_limits<float>::max())
            throw std::runtime_error("Invalid SCIENTIFIC_VOLUME transform or extinction.");
        return value;
    };
    field->center={scalar(2),scalar(3),scalar(4)};
    field->size={scalar(5),scalar(6),scalar(7)};
    field->extinction=static_cast<float>(scalar(8));
    if (field->size.x<1.e-9 || field->size.y<1.e-9 || field->size.z<1.e-9 || field->extinction<=0)
        throw std::runtime_error("SCIENTIFIC_VOLUME requires positive world dimensions and extinction.");

    if (row.size()>9) {
        if (row.size()<11 || row[9]!="TRANSFER_V1" || (row[10]!="0" && row[10]!="1") ||
            (row.size()-11)%8 || (row.size()-11)/8>ScientificVolume::max_layers)
            throw std::runtime_error("Malformed volume transfer stack.");
        field->visible=row[10]=="1";
        const auto unit=[&](std::size_t i){return float(MaterialAnimation::scalar(row[i],0.,1.));};
        for (std::size_t i=11;i<row.size();i+=8) {
            if (row[i]!="0" && row[i]!="1") throw std::runtime_error("Unknown volume transfer channel.");
            field->transfer_layers.push_back({row[i]=="1",unit(i+1),unit(i+2),
                {unit(i+3),unit(i+4),unit(i+5)},unit(i+6),float(MaterialAnimation::scalar(row[i+7],0.,16.))});
        }
    }
    const std::string value=decode(row[1]);
    if (value.find('\0')!=std::string::npos) throw std::runtime_error("Invalid volume path.");
    auto source=path_from_utf8(value);
    if (source.is_relative()) source=manifest.parent_path()/source;
    std::ifstream input(source, std::ios::binary|std::ios::ate);
    if (!input) throw std::runtime_error("Cannot open scientific volume: "+path_utf8(source));
    const std::streamoff bytes=input.tellg();
    input.seekg(0);
    std::array<char,8> magic{};
    if (!input.read(magic.data(),8)) throw std::runtime_error("Truncated volume.");
    const bool sequence=magic==std::array<char,8>{'T','C','V','O','L','2',0,0};
    if (!sequence && magic!=std::array<char,8>{'T','C','V','O','L','1',0,0})
        throw std::runtime_error("Invalid TCVOL1 header.");
    auto little = [](std::uint32_t word) {
        if constexpr (std::endian::native==std::endian::big) return std::byteswap(word);
        else return word;
    };
    std::size_t count=1;
    for (auto& axis : field->dimensions) {
        if (!input.read(reinterpret_cast<char*>(&axis),4) || (axis=little(axis))<1 || axis>2048)
            throw std::runtime_error("TCVOL1 axis must contain 1 to 2048 cells.");
        count*=axis;
        if (count>16'777'216) throw std::runtime_error("TCVOL1 grid exceeds the 16 Mi-voxel budget.");
    }
    const auto plane=static_cast<std::streamoff>(count)*4;
    std::uint32_t frames=1;
    if (sequence) {
        if (!input.read(reinterpret_cast<char*>(&frames),4) || (frames=little(frames))<2 ||
            frames>16'777'216/count || bytes!=24+(4+plane*2)*frames)
            throw std::runtime_error("Invalid TCVOL2 sample count or payload length.");
        field->times.resize(frames);
        for (std::size_t i=0;i<frames;++i) {
            std::uint32_t word{};
            if (!input.read(reinterpret_cast<char*>(&word),4)) throw std::runtime_error("Missing volume timestamp.");
            const float at=std::bit_cast<float>(little(word));
            if (!std::isfinite(at) || (i==0 ? at!=0.f : at<=field->times[i-1]))
                throw std::runtime_error("Volume sample times must increase from zero.");
            field->times[i]=at;
        }
    } else if (bytes!=20+plane && bytes!=20+plane*2) {
        throw std::runtime_error("TCVOL1 requires one complete density field and optional temperature field.");
    }
    field->channels=bytes==20+plane ? 1U : 2U;
    if (field->channels==1 && std::any_of(field->transfer_layers.begin(),field->transfer_layers.end(),
                                          [](const auto& layer){return layer.heat;}))
        throw std::runtime_error("Volume transfer needs a temperature field.");
    field->samples.resize(count*field->channels*frames);
    // Bound scratch space even for the largest grid. Abort before publishing
    // if a sample is invalid or the payload changed length during the read.
    std::array<std::uint32_t,4096> words;
    for (std::size_t frame=0; frame<frames; ++frame) for (unsigned c=0; c<field->channels; ++c) {
        for (std::size_t first=0; first<count; first+=words.size()) {
            const auto amount=std::min(words.size(),count-first);
            if (!input.read(reinterpret_cast<char*>(words.data()),static_cast<std::streamsize>(amount*4)))
                throw std::runtime_error("Truncated TCVOL1 field.");
            for (std::size_t i=0; i<amount; ++i) {
                const float sample=std::bit_cast<float>(little(words[i]));
                field->samples[(frame*count+first+i)*field->channels+c]=normalized_volume_sample(sample);
            }
        }
    }
    if (input.peek()!=std::char_traits<char>::eof()) throw std::runtime_error("TCVOL1 data changed during loading.");
    return field;
}

bool flag(const std::vector<std::string>& row, std::size_t index, bool fallback = false) {
    return index < row.size() ? row[index] == "1" || row[index] == "true" : fallback;
}

float argument_number(const GraphInstruction& instruction, std::size_t index, float fallback = 0.0F) {
    if (index >= instruction.arguments.size()) {
        return fallback;
    }
    return std::stof(instruction.arguments[index]);
}

double argument_real(const GraphInstruction& instruction, std::size_t index, double fallback = 0.0) {
    if (index >= instruction.arguments.size()) return fallback;
    return std::stod(instruction.arguments[index]);
}

double milliseconds(Clock::time_point start, Clock::time_point end) {
    return std::chrono::duration<double, std::milli>(end - start).count();
}

std::uint64_t mixed_bits(std::uint64_t value) {
    value += 0x9E3779B97F4A7C15ULL;
    value = (value ^ (value >> 30U)) * 0xBF58476D1CE4E5B9ULL;
    value = (value ^ (value >> 27U)) * 0x94D049BB133111EBULL;
    return value ^ (value >> 31U);
}

double unit_random(std::uint64_t value) {
    return (static_cast<double>(mixed_bits(value) >> 11U) + 0.5) / 9007199254740992.0;
}

double normal_random(std::uint64_t first, std::uint64_t second) {
    const double u1 = std::max(1.0e-15, unit_random(first));
    const double u2 = unit_random(second);
    return std::sqrt(-2.0 * std::log(u1)) * std::cos(6.283185307179586 * u2);
}

std::shared_ptr<CookedCollisionAsset> load_cooked_collision_asset(const std::filesystem::path& path) {
    std::ifstream stream(path, std::ios::binary);
    if (!stream) throw std::runtime_error("Could not open cooked collision asset: " + path_utf8(path));
    std::array<char, 8> magic{};
    std::uint32_t version = 0, kind = 0, vertex_count = 0, triangle_count = 0, child_count = 0;
    std::array<float, 6> bounds{};
    stream.read(magic.data(), static_cast<std::streamsize>(magic.size()));
    stream.read(reinterpret_cast<char*>(&version), sizeof(version));
    stream.read(reinterpret_cast<char*>(&kind), sizeof(kind));
    stream.read(reinterpret_cast<char*>(&vertex_count), sizeof(vertex_count));
    stream.read(reinterpret_cast<char*>(&triangle_count), sizeof(triangle_count));
    stream.read(reinterpret_cast<char*>(&child_count), sizeof(child_count));
    stream.read(reinterpret_cast<char*>(bounds.data()), static_cast<std::streamsize>(bounds.size() * sizeof(float)));
    const std::array<char, 8> expected{'T','C','C','O','L','0','1','\0'};
    if (!stream || magic != expected || version != 1U || kind < 1U || kind > 3U ||
        vertex_count > 10000000U || triangle_count > 20000000U || child_count > 65535U)
        throw std::runtime_error("Unsupported or corrupt cooked collision asset: " + path_utf8(path));
    auto result = std::make_shared<CookedCollisionAsset>();
    result->shape = kind == 1U ? ColliderShape::convex_hull : kind == 2U ? ColliderShape::triangle_mesh : ColliderShape::compound;
    result->bounds_min = {bounds[0], bounds[1], bounds[2]};
    result->bounds_max = {bounds[3], bounds[4], bounds[5]};
    result->vertices.resize(vertex_count);
    for (auto& vertex : result->vertices) {
        std::array<float, 3> value{};
        stream.read(reinterpret_cast<char*>(value.data()), static_cast<std::streamsize>(sizeof(value)));
        vertex = {value[0], value[1], value[2]};
    }
    result->triangles.resize(triangle_count);
    for (auto& triangle : result->triangles)
        stream.read(reinterpret_cast<char*>(triangle.data()), static_cast<std::streamsize>(sizeof(triangle)));
    result->children.resize(child_count);
    for (auto& child : result->children) {
        std::uint32_t shape = 0;
        std::array<float, 12> values{};
        stream.read(reinterpret_cast<char*>(&shape), sizeof(shape));
        stream.read(reinterpret_cast<char*>(values.data()), static_cast<std::streamsize>(sizeof(values)));
        if (shape < 1U || shape > 3U) throw std::runtime_error("Cooked collision asset has an invalid compound child.");
        child.shape = shape == 1U ? ColliderShape::box : shape == 2U ? ColliderShape::sphere : ColliderShape::capsule;
        child.translation = {values[0], values[1], values[2]};
        child.rotation = {values[3], values[4], values[5], values[6]};
        child.half_extents = {values[7], values[8], values[9]};
        child.radius = values[10]; child.half_height = values[11];
    }
    if (!stream) throw std::runtime_error("Cooked collision asset is truncated: " + path_utf8(path));
    return result;
}

struct ContactManifold {
    WorldVector3 normal{};
    WorldVector3 point{};
    double penetration{0.0};
    bool hit{false};
};

double dot(const WorldVector3& first, const WorldVector3& second) {
    return first.x * second.x + first.y * second.y + first.z * second.z;
}

WorldVector3 subtract(const WorldVector3& first, const WorldVector3& second) {
    return {first.x - second.x, first.y - second.y, first.z - second.z};
}

WorldVector3 add(const WorldVector3& first, const WorldVector3& second) {
    return {first.x + second.x, first.y + second.y, first.z + second.z};
}

WorldVector3 scale(const WorldVector3& value, double amount) {
    return {value.x * amount, value.y * amount, value.z * amount};
}

double vector_length(const WorldVector3& value) { return std::sqrt(dot(value, value)); }

WorldVector3 normalize(const WorldVector3& value, WorldVector3 fallback = {0.0, 1.0, 0.0}) {
    const double length = vector_length(value);
    return length > 1.0e-12 ? scale(value, 1.0 / length) : fallback;
}

WorldVector3 rotate_local_vector(WorldVector3 value, const TcGraphVector3& rotation_degrees) {
    constexpr double radians = 3.14159265358979323846 / 180.0;
    const double x = static_cast<double>(rotation_degrees.x) * radians;
    const double y = static_cast<double>(rotation_degrees.y) * radians;
    const double z = static_cast<double>(rotation_degrees.z) * radians;
    const double cx = std::cos(x), sx = std::sin(x);
    const double cy = std::cos(y), sy = std::sin(y);
    const double cz = std::cos(z), sz = std::sin(z);
    value = {value.x, value.y * cx - value.z * sx, value.y * sx + value.z * cx};
    value = {value.x * cy + value.z * sy, value.y, -value.x * sy + value.z * cy};
    return {value.x * cz - value.y * sz, value.x * sz + value.y * cz, value.z};
}

struct Quaternion { double x{0.0}; double y{0.0}; double z{0.0}; double w{1.0}; };

Quaternion normalized_quaternion(Quaternion value) {
    const double length = std::sqrt(value.x * value.x + value.y * value.y + value.z * value.z + value.w * value.w);
    if (length <= 1.0e-12) return {};
    return {value.x / length, value.y / length, value.z / length, value.w / length};
}

Matrix4 interpolate_pose_matrix(const Matrix4& first, const Matrix4& second, double alpha) {
    Matrix4 result{};
    for (std::size_t part = 0; part < 16; ++part)
        result[part] = first[part] * (1.0 - alpha) + second[part] * alpha;
    // Imported pose caches contain affine world transforms. Interpolating their
    // rotation entries directly shrinks the bones between sampled frames.
    const auto rotation = [](const Matrix4& matrix, Quaternion& quaternion,
                             std::array<double, 3>& scales) {
        double row[3][3]{};
        for (std::size_t axis = 0; axis < 3; ++axis) {
            double squared = 0.0;
            for (std::size_t component = 0; component < 3; ++component)
                squared += matrix[axis * 4 + component] * matrix[axis * 4 + component];
            scales[axis] = std::sqrt(squared);
            if (!std::isfinite(scales[axis]) || scales[axis] < 1.0e-8) return false;
            for (std::size_t component = 0; component < 3; ++component)
                row[axis][component] = matrix[axis * 4 + component] / scales[axis];
        }
        for (std::size_t axis = 0; axis < 3; ++axis)
            for (std::size_t other = axis + 1; other < 3; ++other)
                if (std::fabs(row[axis][0] * row[other][0] +
                              row[axis][1] * row[other][1] +
                              row[axis][2] * row[other][2]) > 1.0e-3) return false;
        const double determinant =
            row[0][0] * (row[1][1] * row[2][2] - row[1][2] * row[2][1]) -
            row[0][1] * (row[1][0] * row[2][2] - row[1][2] * row[2][0]) +
            row[0][2] * (row[1][0] * row[2][1] - row[1][1] * row[2][0]);
        if (determinant < 0.999 || determinant > 1.001) return false;
        // The cache is row-vector oriented, so transpose its rotation before
        // converting to a conventional quaternion.
        const double m00 = row[0][0], m01 = row[1][0], m02 = row[2][0];
        const double m10 = row[0][1], m11 = row[1][1], m12 = row[2][1];
        const double m20 = row[0][2], m21 = row[1][2], m22 = row[2][2];
        const double trace = m00 + m11 + m22;
        if (trace > 0.0) {
            const double s = std::sqrt(trace + 1.0) * 2.0;
            quaternion = {(m21 - m12) / s, (m02 - m20) / s,
                          (m10 - m01) / s, s * 0.25};
        } else if (m00 > m11 && m00 > m22) {
            const double s = std::sqrt(1.0 + m00 - m11 - m22) * 2.0;
            quaternion = {s * 0.25, (m01 + m10) / s,
                          (m02 + m20) / s, (m21 - m12) / s};
        } else if (m11 > m22) {
            const double s = std::sqrt(1.0 + m11 - m00 - m22) * 2.0;
            quaternion = {(m01 + m10) / s, s * 0.25,
                          (m12 + m21) / s, (m02 - m20) / s};
        } else {
            const double s = std::sqrt(1.0 + m22 - m00 - m11) * 2.0;
            quaternion = {(m02 + m20) / s, (m12 + m21) / s,
                          s * 0.25, (m10 - m01) / s};
        }
        quaternion = normalized_quaternion(quaternion);
        return true;
    };
    Quaternion a{}, b{};
    std::array<double, 3> first_scales{}, second_scales{};
    if (!rotation(first, a, first_scales) || !rotation(second, b, second_scales))
        return result;  // Preserve authored shear or reflection without guessing.
    if (a.x * b.x + a.y * b.y + a.z * b.z + a.w * b.w < 0.0)
        b = {-b.x, -b.y, -b.z, -b.w};
    const Quaternion q = normalized_quaternion({a.x * (1.0 - alpha) + b.x * alpha,
                                                 a.y * (1.0 - alpha) + b.y * alpha,
                                                 a.z * (1.0 - alpha) + b.z * alpha,
                                                 a.w * (1.0 - alpha) + b.w * alpha});
    const double x = q.x, y = q.y, z = q.z, w = q.w;
    const double rows[3][3] = {
        {1.0 - 2.0 * (y * y + z * z), 2.0 * (x * y + w * z), 2.0 * (x * z - w * y)},
        {2.0 * (x * y - w * z), 1.0 - 2.0 * (x * x + z * z), 2.0 * (y * z + w * x)},
        {2.0 * (x * z + w * y), 2.0 * (y * z - w * x), 1.0 - 2.0 * (x * x + y * y)},
    };
    for (std::size_t axis = 0; axis < 3; ++axis) {
        const double scale = first_scales[axis] * (1.0 - alpha) + second_scales[axis] * alpha;
        for (std::size_t component = 0; component < 3; ++component)
            result[axis * 4 + component] = rows[axis][component] * scale;
    }
    return result;
}

Quaternion multiply_quaternion(const Quaternion& first, const Quaternion& second) {
    return {
        first.w * second.x + first.x * second.w + first.y * second.z - first.z * second.y,
        first.w * second.y - first.x * second.z + first.y * second.w + first.z * second.x,
        first.w * second.z + first.x * second.y - first.y * second.x + first.z * second.w,
        first.w * second.w - first.x * second.x - first.y * second.y - first.z * second.z,
    };
}

Quaternion conjugate_quaternion(const Quaternion& value) { return {-value.x, -value.y, -value.z, value.w}; }

WorldVector3 rotate_quaternion_vector(const WorldVector3& value, const Quaternion& orientation) {
    const WorldVector3 twice_cross{
        2.0 * (orientation.y * value.z - orientation.z * value.y),
        2.0 * (orientation.z * value.x - orientation.x * value.z),
        2.0 * (orientation.x * value.y - orientation.y * value.x),
    };
    return {
        value.x + orientation.w * twice_cross.x + orientation.y * twice_cross.z - orientation.z * twice_cross.y,
        value.y + orientation.w * twice_cross.y + orientation.z * twice_cross.x - orientation.x * twice_cross.z,
        value.z + orientation.w * twice_cross.z + orientation.x * twice_cross.y - orientation.y * twice_cross.x,
    };
}

Quaternion euler_quaternion(const TcGraphVector3& degrees) {
    constexpr double radians = 3.14159265358979323846 / 360.0;
    const double cx = std::cos(degrees.x * radians), sx = std::sin(degrees.x * radians);
    const double cy = std::cos(degrees.y * radians), sy = std::sin(degrees.y * radians);
    const double cz = std::cos(degrees.z * radians), sz = std::sin(degrees.z * radians);
    return normalized_quaternion({
        sx * cy * cz - cx * sy * sz, cx * sy * cz + sx * cy * sz,
        cx * cy * sz - sx * sy * cz, cx * cy * cz + sx * sy * sz,
    });
}

TcGraphVector3 quaternion_euler(Quaternion value) {
    value = normalized_quaternion(value);
    constexpr double degrees = 57.29577951308232;
    const double sin_x = 2.0 * (value.w * value.x + value.y * value.z);
    const double cos_x = 1.0 - 2.0 * (value.x * value.x + value.y * value.y);
    const double sin_y = std::clamp(2.0 * (value.w * value.y - value.z * value.x), -1.0, 1.0);
    const double sin_z = 2.0 * (value.w * value.z + value.x * value.y);
    const double cos_z = 1.0 - 2.0 * (value.y * value.y + value.z * value.z);
    return {static_cast<float>(std::atan2(sin_x, cos_x) * degrees),
            static_cast<float>(std::asin(sin_y) * degrees),
            static_cast<float>(std::atan2(sin_z, cos_z) * degrees)};
}

void update_entity_attachments(World& world) {
    std::unordered_set<EntityId> pending;
    for (const auto& [child, attachment] : world.attachments) {
        static_cast<void>(attachment);
        pending.insert(child);
    }
    for (std::size_t pass = 0U; !pending.empty() && pass <= world.attachments.size(); ++pass) {
        bool progressed = false;
        for (auto child = pending.begin(); child != pending.end();) {
            const auto& attachment = world.attachments.at(*child);
            if (pending.contains(attachment.parent)) {
                ++child;
                continue;
            }
            if (!world.transforms.contains(*child) || !world.transforms.contains(attachment.parent))
                throw std::runtime_error("runtime attachment references an entity without a transform");
            auto& child_transform = world.transforms.at(*child);
            const auto& parent_transform = world.transforms.at(attachment.parent);
            child_transform.position = add(
                parent_transform.position,
                rotate_local_vector(attachment.local_position, parent_transform.rotation));
            const auto& offset = attachment.local_rotation;
            if (!attachment.inherit_rotation) {
                child_transform.rotation = offset;
            } else if (offset.x == 0.0F && offset.y == 0.0F && offset.z == 0.0F) {
                // An aligned surface shares the parent's exact orientation. An
                // Euler round trip can lose pitch at +/-90 degrees of yaw.
                child_transform.rotation = parent_transform.rotation;
            } else {
                child_transform.rotation = quaternion_euler(multiply_quaternion(
                    euler_quaternion(parent_transform.rotation), euler_quaternion(offset)));
            }
            child = pending.erase(child);
            progressed = true;
        }
        if (!progressed && !pending.empty())
            throw std::runtime_error("runtime attachment hierarchy contains a cycle");
    }
}

Quaternion rotation_vector_quaternion(const WorldVector3& degrees) {
    const double angle_degrees = vector_length(degrees);
    if (angle_degrees <= 1.0e-12) return {};
    constexpr double half_radians = 3.14159265358979323846 / 360.0;
    const WorldVector3 axis = scale(degrees, 1.0 / angle_degrees);
    const double half_angle = angle_degrees * half_radians;
    if (angle_degrees <= 0.5) {
        const double squared = half_angle * half_angle;
        const double sine = half_angle * (1.0 - squared / 6.0);
        return normalized_quaternion({
            axis.x * sine, axis.y * sine, axis.z * sine, 1.0 - squared * 0.5,
        });
    }
    const double sine = std::sin(half_angle);
    return {axis.x * sine, axis.y * sine, axis.z * sine, std::cos(half_angle)};
}

WorldVector3 quaternion_rotation_error(Quaternion current, Quaternion rest) {
    Quaternion error = normalized_quaternion(multiply_quaternion(current, conjugate_quaternion(rest)));
    if (error.w < 0.0) error = {-error.x, -error.y, -error.z, -error.w};
    constexpr double degrees = 57.29577951308232;
    const double sine_squared = error.x * error.x + error.y * error.y + error.z * error.z;
    if (sine_squared <= 1.0e-16) return {};
    if (error.w >= 0.9995) {
        constexpr double small_angle_scale = 2.0 * degrees;
        return {error.x * small_angle_scale, error.y * small_angle_scale, error.z * small_angle_scale};
    }
    const double sine = std::sqrt(sine_squared);
    const double angle = 2.0 * std::atan2(sine, std::clamp(error.w, -1.0, 1.0));
    const double error_scale = angle * degrees / sine;
    return {error.x * error_scale, error.y * error_scale, error.z * error_scale};
}

WorldVector3 cross(const WorldVector3& first, const WorldVector3& second) {
    return {first.y * second.z - first.z * second.y, first.z * second.x - first.x * second.z,
            first.x * second.y - first.y * second.x};
}

std::array<WorldVector3, 3> box_basis(const Transform& transform) {
    return {normalize(rotate_local_vector({1.0, 0.0, 0.0}, transform.rotation), {1.0, 0.0, 0.0}),
            normalize(rotate_local_vector({0.0, 1.0, 0.0}, transform.rotation), {0.0, 1.0, 0.0}),
            normalize(rotate_local_vector({0.0, 0.0, 1.0}, transform.rotation), {0.0, 0.0, 1.0})};
}

double projected_box_radius(const Collider& box, const std::array<WorldVector3, 3>& basis, const WorldVector3& axis) {
    return box.half_extents.x * std::fabs(dot(basis[0], axis)) +
           box.half_extents.y * std::fabs(dot(basis[1], axis)) +
           box.half_extents.z * std::fabs(dot(basis[2], axis));
}

ContactManifold box_manifold_with_basis(
    const Transform& first_transform, const Collider& first, const std::array<WorldVector3, 3>& first_basis,
    const Transform& second_transform, const Collider& second, const std::array<WorldVector3, 3>& second_basis) {
    const WorldVector3 delta = subtract(second_transform.position, first_transform.position);
    std::array<WorldVector3, 15> axes{};
    std::size_t axis_count = 0;
    for (const WorldVector3 axis : first_basis) axes[axis_count++] = axis;
    for (const WorldVector3 axis : second_basis) axes[axis_count++] = axis;
    for (const auto& first_axis : first_basis) for (const auto& second_axis : second_basis) {
        const WorldVector3 candidate = cross(first_axis, second_axis);
        const double length_squared = dot(candidate, candidate);
        if (length_squared > 1.0e-16) axes[axis_count++] = scale(candidate, 1.0 / std::sqrt(length_squared));
    }
    double minimum_overlap = std::numeric_limits<double>::max();
    WorldVector3 minimum_axis{1.0, 0.0, 0.0};
    for (std::size_t index = 0; index < axis_count; ++index) {
        const WorldVector3 axis = axes[index];
        const double overlap = projected_box_radius(first, first_basis, axis) + projected_box_radius(second, second_basis, axis) -
                               std::fabs(dot(delta, axis));
        if (overlap <= 0.0) return {};
        if (overlap < minimum_overlap) {
            minimum_overlap = overlap;
            minimum_axis = dot(delta, axis) < 0.0 ? scale(axis, -1.0) : axis;
        }
    }
    return {minimum_axis, scale(add(first_transform.position, second_transform.position), 0.5), minimum_overlap, true};
}

ContactManifold box_manifold(const Transform& first_transform, const Collider& first,
                             const Transform& second_transform, const Collider& second) {
    return box_manifold_with_basis(
        first_transform, first, box_basis(first_transform),
        second_transform, second, box_basis(second_transform));
}

ContactManifold sphere_manifold(const WorldVector3& first_position, const Collider& first,
                                const WorldVector3& second_position, const Collider& second) {
    const WorldVector3 delta = subtract(second_position, first_position);
    const double distance = vector_length(delta);
    const double radius = first.radius + second.radius;
    if (distance >= radius) return {};
    const WorldVector3 normal = normalize(delta, {1.0, 0.0, 0.0});
    return {normal, add(first_position, scale(normal, first.radius)), radius - distance, true};
}

WorldVector3 closest_point_on_box(const WorldVector3& point, const Transform& box_transform, const Collider& box) {
    const auto basis = box_basis(box_transform);
    const WorldVector3 delta = subtract(point, box_transform.position);
    WorldVector3 closest = box_transform.position;
    const double extents[3] = {box.half_extents.x, box.half_extents.y, box.half_extents.z};
    for (int axis = 0; axis < 3; ++axis)
        closest = add(closest, scale(basis[axis], std::clamp(dot(delta, basis[axis]), -extents[axis], extents[axis])));
    return closest;
}

// A segment that enters a box has no closest-point direction. Resolve
// along the face requiring the least travel to clear both end caps, even
// when that face is far from the box's center (e.g. a broad floor).
ContactManifold embedded_segment_contact(const WorldVector3& start, const WorldVector3& end,
                                         double radius, const Transform& box_transform, const Collider& box) {
    const auto basis = box_basis(box_transform);
    const double extents[3] = {box.half_extents.x, box.half_extents.y, box.half_extents.z};
    const auto a = subtract(start, box_transform.position);
    const auto b = subtract(end, box_transform.position);
    ContactManifold contact{};
    contact.penetration = std::numeric_limits<double>::max();
    for (int i = 0; i < 3; ++i) {
        const auto first = dot(a, basis[i]);
        const auto last = dot(b, basis[i]);
        const double side = first + last >= 0 ? 1.0 : -1.0;
        const double depth = extents[i] - std::min(side*first, side*last);
        if (depth + radius >= contact.penetration) continue;
        const auto normal = scale(basis[i], -side);
        const auto& deepest = side*first < side*last ? start : end;
        contact = {normal, subtract(deepest, scale(normal,depth)), radius + depth, true};
    }
    return contact;
}

ContactManifold sphere_box_manifold(const Transform& sphere_transform, const Collider& sphere,
                                    const Transform& box_transform, const Collider& box) {
    const WorldVector3 closest = closest_point_on_box(sphere_transform.position, box_transform, box);
    const WorldVector3 sphere_position = sphere_transform.position;
    const WorldVector3 sphere_to_box = subtract(closest, sphere_position);
    const double distance = vector_length(sphere_to_box);
    if (distance >= sphere.radius) return {};
    if (distance < 1.0e-9)
        return embedded_segment_contact(sphere_position, sphere_position, sphere.radius, box_transform, box);
    const auto normal = scale(sphere_to_box, 1.0 / distance);
    return {normal, closest, sphere.radius - distance, true};
}

std::pair<WorldVector3, WorldVector3> capsule_segment(const Transform& transform, const Collider& capsule) {
    const WorldVector3 axis = capsule.world_up?WorldVector3{0.0,1.0,0.0}:
        normalize(rotate_local_vector({0.0, 1.0, 0.0}, transform.rotation));
    const WorldVector3 center=add(transform.position,capsule.world_up?capsule.center_offset:
        rotate_local_vector(capsule.center_offset,transform.rotation));
    return {subtract(center, scale(axis, capsule.half_height)), add(center, scale(axis, capsule.half_height))};
}

WorldVector3 closest_point_on_segment(const WorldVector3& point, const WorldVector3& start, const WorldVector3& end) {
    const WorldVector3 direction = subtract(end, start);
    const double denominator = dot(direction, direction);
    return add(start, scale(direction, denominator > 1.0e-12 ? std::clamp(dot(subtract(point, start), direction) / denominator, 0.0, 1.0) : 0.0));
}

ContactManifold sphere_capsule_manifold(const Transform& sphere_transform, const Collider& sphere,
                                        const Transform& capsule_transform, const Collider& capsule) {
    const auto [start, end] = capsule_segment(capsule_transform, capsule);
    const WorldVector3 closest = closest_point_on_segment(sphere_transform.position, start, end);
    const WorldVector3 delta = subtract(closest, sphere_transform.position);
    const double distance = vector_length(delta), radius = sphere.radius + capsule.radius;
    if (distance >= radius) return {};
    const WorldVector3 normal = normalize(delta, normalize(subtract(capsule_transform.position, sphere_transform.position), {1.0, 0.0, 0.0}));
    return {normal, add(sphere_transform.position, scale(normal, sphere.radius)), radius - distance, true};
}

std::pair<WorldVector3,WorldVector3> closest_segment_pair(
    WorldVector3 first_start, WorldVector3 first_end, WorldVector3 second_start, WorldVector3 second_end) {
    const WorldVector3 first_direction = subtract(first_end, first_start), second_direction = subtract(second_end, second_start);
    const WorldVector3 offset = subtract(first_start, second_start);
    const double a = dot(first_direction, first_direction), e = dot(second_direction, second_direction);
    const double b = dot(first_direction, second_direction), c = dot(first_direction, offset), f = dot(second_direction, offset);
    const double denominator = a * e - b * b;
    double first_t = denominator > 1.0e-12 ? std::clamp((b * f - c * e) / denominator, 0.0, 1.0) : 0.0;
    double second_t = e > 1.0e-12 ? std::clamp((b * first_t + f) / e, 0.0, 1.0) : 0.0;
    first_t = a > 1.0e-12 ? std::clamp((b * second_t - c) / a, 0.0, 1.0) : 0.0;
    const WorldVector3 first_point = add(first_start, scale(first_direction, first_t));
    const WorldVector3 second_point = add(second_start, scale(second_direction, second_t));
    return {first_point,second_point};
}

ContactManifold capsule_capsule_manifold(const Transform& first_transform, const Collider& first,
                                         const Transform& second_transform, const Collider& second) {
    const auto [first_start, first_end] = capsule_segment(first_transform, first);
    const auto [second_start, second_end] = capsule_segment(second_transform, second);
    const auto [first_point,second_point]=closest_segment_pair(first_start,first_end,second_start,second_end);
    const WorldVector3 delta = subtract(second_point, first_point);
    const double distance = vector_length(delta), radius = first.radius + second.radius;
    if (distance >= radius) return {};
    const WorldVector3 normal = normalize(delta, normalize(subtract(second_transform.position, first_transform.position), {1.0, 0.0, 0.0}));
    return {normal, add(first_point, scale(normal, first.radius)), radius - distance, true};
}

ContactManifold capsule_box_manifold(const Transform& capsule_transform, const Collider& capsule,
                                     const Transform& box_transform, const Collider& box) {
    const auto [start, end] = capsule_segment(capsule_transform, capsule);
    const WorldVector3 direction = subtract(end, start);
    const auto basis = box_basis(box_transform);
    const double extents[3] = {box.half_extents.x, box.half_extents.y, box.half_extents.z};
    const auto closest_on_box = [&](const WorldVector3& point) {
        const WorldVector3 delta = subtract(point, box_transform.position);
        WorldVector3 closest = box_transform.position;
        for (int axis = 0; axis < 3; ++axis) {
            closest = add(closest, scale(
                basis[axis], std::clamp(dot(delta, basis[axis]), -extents[axis], extents[axis])));
        }
        return closest;
    };
    double low = 0.0, high = 1.0;
    const auto distance_squared = [&](double value) {
        const WorldVector3 point = add(start, scale(direction, value));
        const WorldVector3 closest = closest_on_box(point);
        return dot(subtract(closest, point), subtract(closest, point));
    };
    for (int iteration = 0; iteration < 10 && capsule.half_height > 0; ++iteration) {
        const double first = (2.0 * low + high) / 3.0, second = (low + 2.0 * high) / 3.0;
        if (distance_squared(first) < distance_squared(second)) high = second; else low = first;
    }
    const WorldVector3 capsule_point = add(start, scale(direction, 0.5 * (low + high)));
    const WorldVector3 box_point = closest_on_box(capsule_point);
    const WorldVector3 delta = subtract(box_point, capsule_point);
    const double distance = vector_length(delta);
    if (distance >= capsule.radius) return {};
    if (distance < 1.0e-9)
        return embedded_segment_contact(start, end, capsule.radius, box_transform, box);
    const auto normal = scale(delta, 1.0 / distance);
    return {normal, box_point, capsule.radius - distance, true};
}

WorldVector3 cooked_world_vertex(const Transform& transform, const WorldVector3& vertex) {
    const WorldVector3 scaled{vertex.x * transform.scale.x, vertex.y * transform.scale.y, vertex.z * transform.scale.z};
    return add(transform.position, rotate_local_vector(scaled, transform.rotation));
}

WorldVector3 closest_point_on_triangle(const WorldVector3& point, const WorldVector3& a,
                                       const WorldVector3& b, const WorldVector3& c) {
    const WorldVector3 ab = subtract(b, a), ac = subtract(c, a), ap = subtract(point, a);
    const double d1 = dot(ab, ap), d2 = dot(ac, ap);
    if (d1 <= 0.0 && d2 <= 0.0) return a;
    const WorldVector3 bp = subtract(point, b);
    const double d3 = dot(ab, bp), d4 = dot(ac, bp);
    if (d3 >= 0.0 && d4 <= d3) return b;
    const double vc = d1 * d4 - d3 * d2;
    if (vc <= 0.0 && d1 >= 0.0 && d3 <= 0.0) return add(a, scale(ab, d1 / (d1 - d3)));
    const WorldVector3 cp = subtract(point, c);
    const double d5 = dot(ab, cp), d6 = dot(ac, cp);
    if (d6 >= 0.0 && d5 <= d6) return c;
    const double vb = d5 * d2 - d1 * d6;
    if (vb <= 0.0 && d2 >= 0.0 && d6 <= 0.0) return add(a, scale(ac, d2 / (d2 - d6)));
    const double va = d3 * d6 - d5 * d4;
    if (va <= 0.0 && (d4 - d3) >= 0.0 && (d5 - d6) >= 0.0)
        return add(b, scale(subtract(c, b), (d4 - d3) / ((d4 - d3) + (d5 - d6))));
    const double inverse = 1.0 / (va + vb + vc);
    return add(a, add(scale(ab, vb * inverse), scale(ac, vc * inverse)));
}

// Test the real mesh surface in the collider frame. A bounding box can span
// a large empty gap between islands or the air under a bridge.
ContactManifold rounded_mesh_manifold(const Transform& pose, const Collider& shape,
                                      const Transform& transform, const Collider& terrain) {
    const auto& mesh=*terrain.cooked;
    auto frame=transform;
    frame.position=collider_world_center(transform,terrain);
    const auto axes=box_basis(frame);
    const auto local=[&](const WorldVector3& v) {
        const auto d=subtract(v,frame.position);
        return WorldVector3{dot(d,axes[0]),dot(d,axes[1]),dot(d,axes[2])};
    };
    const auto [first,last]=shape.shape==ColliderShape::capsule ? capsule_segment(pose,shape) :
        std::pair{pose.position,pose.position};
    const auto start=local(first),end=local(last),direction=subtract(end,start);
    const auto center=scale(add(start,end),.5);
    const auto vertex=[&](std::size_t i) {
        const auto& v=mesh.vertices[i];
        return WorldVector3{v.x*frame.scale.x,v.y*frame.scale.y,v.z*frame.scale.z};
    };
    const double r=shape.radius;
    const WorldVector3 bounds{std::abs(direction.x)*.5+r,std::abs(direction.y)*.5+r,std::abs(direction.z)*.5+r};
    const bool segment=dot(direction,direction)>1.e-15;
    double best=r*r;
    WorldVector3 normal{},point{};
    for (const auto& indices : mesh.triangles) {
        const auto a=vertex(indices[0]), b=vertex(indices[1]), c=vertex(indices[2]);
        const auto outside=[](double v,double h,double x,double y,double z) {
            return (x<v-h && y<v-h && z<v-h) || (x>v+h && y>v+h && z>v+h);
        };
        if (outside(center.x,bounds.x,a.x,b.x,c.x) || outside(center.z,bounds.z,a.z,b.z,c.z) ||
            outside(center.y,bounds.y,a.y,b.y,c.y)) continue;
        const auto face=cross(subtract(b,a),subtract(c,a));
        if (dot(face,face)<1.e-24) continue;
        const auto measure=[&](WorldVector3 on_axis, WorldVector3 on_triangle) {
            const auto offset=subtract(on_triangle,on_axis);
            const double squared=dot(offset,offset);
            if (squared>=best) return;
            best=squared;
            point=on_triangle;
            normal=squared>1.e-18 ? scale(offset,1/std::sqrt(squared)) :
                scale(normalize(face,{0,1,0}),dot(face,subtract(a,center))>0 ? 1.0 : -1.0);
        };
        measure(start,closest_point_on_triangle(start,a,b,c));
        if (!segment) continue;
        measure(end,closest_point_on_triangle(end,a,b,c));
        const double denom=dot(face,direction);
        if (std::abs(denom)>1.e-15) {
            const double t=dot(face,subtract(a,start))/denom;
            if (t>0 && t<1) {
                const auto p=add(start,scale(direction,t));
                measure(p,closest_point_on_triangle(p,a,b,c));
            }
        }
        const auto edge=[&](const WorldVector3& p,const WorldVector3& q) {
            const auto [ax,tri]=closest_segment_pair(start,end,p,q);
            measure(ax,tri);
        };
        edge(a,b); edge(b,c); edge(c,a);
    }
    if (best>=r*r) return {};
    return {rotate_local_vector(normal,frame.rotation),
            add(frame.position,rotate_local_vector(point,frame.rotation)),r-std::sqrt(best),true};
}

ContactManifold sphere_cooked_manifold(const Transform& sphere_transform, const Collider& sphere,
                                       const Transform& cooked_transform, const Collider& cooked) {
    if (!cooked.cooked || cooked.cooked->triangles.empty()) return sphere_box_manifold(sphere_transform, sphere, cooked_transform, cooked);
    double best_squared = std::numeric_limits<double>::max();
    WorldVector3 best{};
    for (const auto& triangle : cooked.cooked->triangles) {
        const WorldVector3 a = cooked_world_vertex(cooked_transform, cooked.cooked->vertices[triangle[0]]);
        const WorldVector3 b = cooked_world_vertex(cooked_transform, cooked.cooked->vertices[triangle[1]]);
        const WorldVector3 c = cooked_world_vertex(cooked_transform, cooked.cooked->vertices[triangle[2]]);
        const WorldVector3 closest = closest_point_on_triangle(sphere_transform.position, a, b, c);
        const double distance_squared = dot(subtract(closest, sphere_transform.position), subtract(closest, sphere_transform.position));
        if (distance_squared < best_squared) { best_squared = distance_squared; best = closest; }
    }
    if (best_squared >= sphere.radius * sphere.radius) return {};
    const double distance = std::sqrt(std::max(0.0, best_squared));
    return {normalize(subtract(best, sphere_transform.position), {0.0, 1.0, 0.0}), best, sphere.radius - distance, true};
}

}  // namespace

bool CrowdFloor::span(const WorldVector3& a, const WorldVector3& b, double& lo, double& hi) const {
    lo=0; hi=1;
    auto coordinates = [&](const WorldVector3& p, const WorldVector3& axis) {
        const double dx=p.x-top.x, dz=p.z-top.z;
        const double dy=-(dx*normal.x+dz*normal.z)/normal.y;
        return dx*axis.x+dz*axis.z+dy*axis.y;
    };
    // Clip t in [0,1] against each projected half plane.
    const auto clip = [&](double start, double end, double limit) {
        if (start<=limit && end<=limit) return true;
        if (start>limit && end>limit) return false;
        const double t=(limit-start)/(end-start);
        if (start>limit) lo=std::max(lo,t);
        else hi=std::min(hi,t);
        return lo<=hi;
    };
    const double u=coordinates(a,along), v=coordinates(a,across);
    const double s=coordinates(b,along), t=coordinates(b,across);
    if (triangle) return clip(-u,-s,1.e-7) && clip(-v,-t,1.e-7) && clip(u+v,s+t,1.0000001);
    return clip(-u,-s,half_x+1.e-6) && clip(u,s,half_x+1.e-6) &&
           clip(-v,-t,half_z+1.e-6) && clip(v,t,half_z+1.e-6);
}

void WalkSurfaceIndex::clear() {
    faces.clear();
    decks.clear();
    sources.clear();
    bins.clear();
    grid_width=grid_depth=0;
    large.clear();
    layered=false;
}

void WalkSurfaceIndex::add_mesh(EntityId id, const Transform& transform, const Collider& collider) {
    if (!collider.cooked || collider.shape!=ColliderShape::triangle_mesh) return;
    const auto& mesh=*collider.cooked;
    auto& source=sources[id];
    source={collider.cooked,transform,collider.center_offset,collider.terrain_wave,faces.size(),0};
    auto frame=transform;
    frame.position=collider_world_center(transform,collider);
    std::vector<WorldVector3> transformed;
    const bool rotated=frame.rotation.x!=0 || frame.rotation.y!=0 || frame.rotation.z!=0;
    if (rotated || frame.position.x!=0 || frame.position.y!=0 || frame.position.z!=0 ||
        frame.scale.x!=1 || frame.scale.y!=1 || frame.scale.z!=1) {
        transformed.reserve(mesh.vertices.size());
        for (const auto& p:mesh.vertices) {
            if (rotated) transformed.push_back(cooked_world_vertex(frame,p));
            else transformed.push_back({frame.position.x+p.x*frame.scale.x,
                                        frame.position.y+p.y*frame.scale.y,
                                        frame.position.z+p.z*frame.scale.z});
        }
    }
    const auto& vertices=transformed.empty() ? mesh.vertices : transformed;
    if (faces.empty()) faces.reserve(mesh.triangles.size());
    for (const auto& tri:mesh.triangles) {
        const auto& a=vertices.at(tri[0]);
        const auto& b=vertices.at(tri[1]);
        const auto& c=vertices.at(tri[2]);
        const auto u=subtract(b,a), v=subtract(c,a);
        const auto raw=cross(u,v);
        const double size=vector_length(raw);
        // A vertical wall or a degenerate projection cannot support a walker.
        if (size<=1.e-14 || std::abs(raw.y)<=1.e-7*size) continue;
        const double det=-raw.y;
        auto& face=faces.emplace_back();
        face.entity=id;
        face.triangle=true;
        face.source_triangle=static_cast<std::uint32_t>(&tri-mesh.triangles.data());
        face.top=a;
        face.normal=scale(raw,(raw.y<0 ? -1.0 : 1.0)/size);
        face.along={v.z/det,0,-v.x/det};
        face.across={-u.z/det,0,u.x/det};
        face.min_x=std::min(a.x,std::min(b.x,c.x))-1.e-6;
        face.max_x=std::max(a.x,std::max(b.x,c.x))+1.e-6;
        face.min_z=std::min(a.z,std::min(b.z,c.z))-1.e-6;
        face.max_z=std::max(a.z,std::max(b.z,c.z))+1.e-6;
    }
    source.count=faces.size()-source.first_face;
}

void WalkSurfaceIndex::build() {
    bins.clear();
    large.clear();
    layered=false;
    // Estimate a typical edge from projected area. A few very wide faces
    // must not turn a dense terrain query back into a full scan.
    double total_area=0;
    double x_min=std::numeric_limits<double>::max(), z_min=x_min, x_max=-x_min, z_max=-x_min;
    std::size_t count=0;
    for (const auto& f : faces) if (f.triangle) {
        x_min=std::min(x_min,f.min_x); x_max=std::max(x_max,f.max_x);
        z_min=std::min(z_min,f.min_z); z_max=std::max(z_max,f.max_z);
        total_area+=std::min(4.0,(f.max_x-f.min_x)*(f.max_z-f.min_z));
        ++count;
    }
    inverse_cell=count ? 1.0/std::clamp(std::sqrt(total_area/count),.125,2.0) : .5;
    grid_width=grid_depth=0;
    if (count>8 && count==faces.size()) {
        grid_x=cell(x_min); grid_z=cell(z_min);
        const int width=cell(x_max)-grid_x+1, depth=cell(z_max)-grid_z+1;
        // Bound memory by the number of actual faces, even on enormous worlds.
        if (double(width)*depth<=count) {
            grid_width=width;
            grid_depth=depth;
        }
    }
    grid.resize(std::size_t(grid_width)*grid_depth);
    for (auto& bin : grid) bin.clear();
    for (std::size_t i=0;i<faces.size();++i) {
        auto& f=faces[i];
        if (!f.triangle) {
            const double w=std::abs(f.along.x)*f.half_x+std::abs(f.across.x)*f.half_z+1.e-6;
            const double d=std::abs(f.along.z)*f.half_x+std::abs(f.across.z)*f.half_z+1.e-6;
            f.min_x=f.top.x-w; f.max_x=f.top.x+w;
            f.min_z=f.top.z-d; f.max_z=f.top.z+d;
        }
        if (!layered) {
            if (f.triangle || i>32) layered=true;
            else for (std::size_t j=0;j<i;++j) {
                const auto& g=faces[j];
                if (f.min_x < g.max_x-1.e-5 && f.max_x > g.min_x+1.e-5 &&
                    f.min_z < g.max_z-1.e-5 && f.max_z > g.min_z+1.e-5) {
                    layered=true;
                    break;
                }
            }
        }
        if (faces.size()<=8) continue;
        const int x0=cell(f.min_x), x1=cell(f.max_x), z0=cell(f.min_z), z1=cell(f.max_z);
        if ((double(x1)-x0+1)*(double(z1)-z0+1)>256) {
            large.push_back(i);
            continue;
        }
        for (int x=x0;x<=x1;++x) for (int z=z0;z<=z1;++z) {
            auto& bin=grid_width ? grid[grid_index(x,z)] : bins[key(x,z)];
            bin.push_back(i);
        }
    }
}

bool WalkSurfaceIndex::matches(EntityId id, const Transform& t, const Collider& c) const {
    const auto it=sources.find(id);
    return it!=sources.end() && it->second.asset==c.cooked && same_frame(id,t,c);
}

bool WalkSurfaceIndex::same_frame(EntityId id, const Transform& t, const Collider& c) const {
    const auto it=sources.find(id);
    if (it==sources.end()) return false;
    const auto same=[](const auto& a,const auto& b){return a.x==b.x && a.y==b.y && a.z==b.z;};
    const auto& last=it->second.transform;
    return same(last.position,t.position) && same(last.scale,t.scale) && same(last.rotation,t.rotation) &&
           same(it->second.offset,c.center_offset);
}

// Local Y motion leaves the XZ bins, barycentric coordinates and floor
// overlap classification unchanged unless the object pitches or rolls.
bool WalkSurfaceIndex::refit_wave(MeshState& state, const Collider& collider) {
    const auto& t=state.transform;
    const auto& mesh=*collider.cooked;
    if (t.rotation.x!=0 || t.rotation.z!=0 || state.count!=mesh.triangles.size()) return false;
    const double base=collider_world_center(t,collider).y;
    for (std::size_t i=0;i<state.count;++i) {
        auto& face=faces[state.first_face+i];
        const auto& tri=mesh.triangles[i];
        const double a=mesh.vertices[tri[0]].y;
        const double u=(mesh.vertices[tri[1]].y-a)*t.scale.y;
        const double v=(mesh.vertices[tri[2]].y-a)*t.scale.y;
        face.top.y=base+a*t.scale.y;
        face.normal=normalize({-u*face.along.x-v*face.across.x,1.0,-u*face.along.z-v*face.across.z});
        if (!(face.normal.y>1.e-7)) return false;
    }
    state.asset=collider.cooked;
    return true;
}

bool WalkSurfaceIndex::refit_terrain(const WalkSurfaceIndex& terrain) {
    // Crowd surfaces include boxes and can omit entire obstructed meshes.
    for (std::size_t i=0;i<faces.size();) {
        if (!faces[i].triangle) { ++i; continue; }
        const auto found=terrain.sources.find(faces[i].entity);
        if (found==terrain.sources.end()) return false;
        const auto& source=found->second;
        if (!source.count || source.count>faces.size()-i ||
            faces[i+source.count-1].entity!=found->first) return false;
        if (source.wave) {
            for (std::size_t j=0;j<source.count;++j) {
                const auto& from=terrain.faces[source.first_face+j];
                auto& to=faces[i+j];
                to.top.y=from.top.y;
                to.normal=from.normal;
            }
        }
        i+=source.count;
    }
    return true;
}

bool WalkSurfaceIndex::refresh_meshes(const World& world, bool* motion_only, bool water_only) {
    if (motion_only) *motion_only=false;
    const auto enabled=[&](EntityId id,const Collider& c) {
        return c.shape==ColliderShape::triangle_mesh && c.cooked && !c.trigger && bool(c.water)==water_only &&
               world.transforms.contains(id) && world.entity_active(id);
    };
    std::size_t count=0;
    bool changed=false, structural=false;
    for (const auto& [id,c]:world.colliders) if (enabled(id,c)) {
        ++count;
        const auto& t=world.transforms.at(id);
        if (matches(id,t,c)) continue;
        changed=true;
        // Refit geometry on every wave tick, but do not invalidate an
        // otherwise valid route unless the support itself changed.
        if (!c.terrain_wave || !same_frame(id,t,c) || sources.at(id).wave!=c.terrain_wave ||
            !refit_wave(sources.at(id),c)) {
            structural=true;
            break;
        }
    }
    if (!changed && count==sources.size()) return false;
    if (!structural && count==sources.size()) {
        if (motion_only) *motion_only=true;
        return true;
    }
    clear();
    for (const auto& [id,c]:world.colliders)
        if (enabled(id,c)) add_mesh(id,world.transforms.at(id),c);
    build();
    return true;
}

void Runtime::refresh_terrain_meshes() {
    bool motion_only{};
    if (terrain_meshes_.refresh_meshes(world_, &motion_only)) {
        terrain_mesh_motion_ |= motion_only;
        terrain_meshes_changed_ |= !motion_only;
    }
}

WorldVector3 collider_world_center(const Transform& transform, const Collider& collider) {
    // Upright character capsules are authored in world units. A visual root
    // can carry a centimetre conversion, independent of the movement sweep.
    if (collider.world_up && collider.shape == ColliderShape::capsule)
        return add(transform.position, collider.center_offset);
    const WorldVector3 absolute_scale{
        std::abs(static_cast<double>(transform.scale.x)),
        std::abs(static_cast<double>(transform.scale.y)),
        std::abs(static_cast<double>(transform.scale.z)),
    };
    const WorldVector3 scaled_offset{
        collider.center_offset.x * absolute_scale.x,
        collider.center_offset.y * absolute_scale.y,
        collider.center_offset.z * absolute_scale.z,
    };
    return add(transform.position, collider.world_up ? scaled_offset :
        rotate_local_vector(scaled_offset, transform.rotation));
}

namespace {

std::pair<Transform, Collider> effective_primitive_collider(
    const Transform& source_transform, const Collider& source_collider) {
    Transform transform = source_transform;
    Collider collider = source_collider;
    if (collider.shape != ColliderShape::box && collider.shape != ColliderShape::sphere &&
        collider.shape != ColliderShape::capsule)
        return {transform, collider};
    const WorldVector3 absolute_scale{
        std::abs(static_cast<double>(transform.scale.x)),
        std::abs(static_cast<double>(transform.scale.y)),
        std::abs(static_cast<double>(transform.scale.z)),
    };
    transform.position = collider_world_center(transform, collider);
    transform.scale = {1.0F, 1.0F, 1.0F};
    collider.center_offset = {};
    if (collider.shape == ColliderShape::box) {
        collider.half_extents = {
            collider.half_extents.x * absolute_scale.x,
            collider.half_extents.y * absolute_scale.y,
            collider.half_extents.z * absolute_scale.z,
        };
    } else if (collider.shape == ColliderShape::sphere) {
        collider.radius *= std::max({absolute_scale.x, absolute_scale.y, absolute_scale.z});
    } else if (!collider.world_up) {
        collider.radius *= std::max(absolute_scale.x, absolute_scale.z);
        collider.half_height *= absolute_scale.y;
    }
    return {transform, collider};
}

ContactManifold collider_manifold(const Transform& first_transform, const Collider& first,
                                  const Transform& second_transform, const Collider& second) {
    if (first.shape == ColliderShape::compound && first.cooked) {
        ContactManifold best{};
        for (const auto& source : first.cooked->children) {
            Transform child_transform = first_transform;
            const WorldVector3 scaled_translation{
                source.translation.x * first_transform.scale.x,
                source.translation.y * first_transform.scale.y,
                source.translation.z * first_transform.scale.z,
            };
            child_transform.position = add(first_transform.position,
                rotate_local_vector(scaled_translation, first_transform.rotation));
            const Quaternion parent_rotation = euler_quaternion(first_transform.rotation);
            const Quaternion child_rotation{source.rotation[0], source.rotation[1], source.rotation[2], source.rotation[3]};
            child_transform.rotation = quaternion_euler(multiply_quaternion(parent_rotation, child_rotation));
            Collider child;
            child.shape = source.shape; child.half_extents = source.half_extents;
            child.radius = source.radius; child.half_height = source.half_height;
            const ContactManifold candidate = collider_manifold(child_transform, child, second_transform, second);
            if (candidate.hit && (!best.hit || candidate.penetration > best.penetration)) best = candidate;
        }
        return best;
    }
    if (second.shape == ColliderShape::compound && second.cooked) {
        ContactManifold result = collider_manifold(second_transform, second, first_transform, first);
        result.normal = scale(result.normal, -1.0);
        return result;
    }
    const auto [effective_first_transform, effective_first] =
        effective_primitive_collider(first_transform, first);
    const auto [effective_second_transform, effective_second] =
        effective_primitive_collider(second_transform, second);
    const auto rounded=[](const Collider& c) {
        return c.shape==ColliderShape::capsule || c.shape==ColliderShape::sphere;
    };
    if (rounded(effective_first) && second.shape==ColliderShape::triangle_mesh && second.cooked)
        return rounded_mesh_manifold(effective_first_transform,effective_first,second_transform,second);
    if (rounded(effective_second) && first.shape==ColliderShape::triangle_mesh && first.cooked) {
        auto result=rounded_mesh_manifold(effective_second_transform,effective_second,first_transform,first);
        result.normal=scale(result.normal,-1.0);
        return result;
    }
    const auto cooked_shape = [](ColliderShape shape) {
        return shape == ColliderShape::convex_hull || shape == ColliderShape::triangle_mesh;
    };
    if (effective_first.shape == ColliderShape::sphere && cooked_shape(effective_second.shape))
        return sphere_cooked_manifold(effective_first_transform, effective_first,
                                      effective_second_transform, effective_second);
    if (cooked_shape(effective_first.shape) && effective_second.shape == ColliderShape::sphere) {
        ContactManifold result = sphere_cooked_manifold(
            effective_second_transform, effective_second, effective_first_transform, effective_first);
        result.normal = scale(result.normal, -1.0);
        return result;
    }
    if (effective_first.shape == ColliderShape::sphere && effective_second.shape == ColliderShape::sphere)
        return sphere_manifold(effective_first_transform.position, effective_first,
                               effective_second_transform.position, effective_second);
    if (effective_first.shape == ColliderShape::capsule && effective_second.shape == ColliderShape::capsule)
        return capsule_capsule_manifold(effective_first_transform, effective_first,
                                        effective_second_transform, effective_second);
    if (effective_first.shape == ColliderShape::sphere && effective_second.shape == ColliderShape::capsule)
        return sphere_capsule_manifold(effective_first_transform, effective_first,
                                       effective_second_transform, effective_second);
    if (effective_first.shape == ColliderShape::capsule && effective_second.shape == ColliderShape::sphere) {
        ContactManifold result = sphere_capsule_manifold(
            effective_second_transform, effective_second, effective_first_transform, effective_first);
        result.normal = scale(result.normal, -1.0);
        return result;
    }
    if (effective_first.shape == ColliderShape::capsule && effective_second.shape == ColliderShape::box)
        return capsule_box_manifold(effective_first_transform, effective_first,
                                    effective_second_transform, effective_second);
    if (effective_first.shape == ColliderShape::box && effective_second.shape == ColliderShape::capsule) {
        ContactManifold result = capsule_box_manifold(
            effective_second_transform, effective_second, effective_first_transform, effective_first);
        result.normal = scale(result.normal, -1.0);
        return result;
    }
    if (effective_first.shape == ColliderShape::sphere && effective_second.shape == ColliderShape::box)
        return sphere_box_manifold(effective_first_transform, effective_first,
                                   effective_second_transform, effective_second);
    if (effective_first.shape == ColliderShape::box && effective_second.shape == ColliderShape::sphere) {
        ContactManifold result = sphere_box_manifold(
            effective_second_transform, effective_second, effective_first_transform, effective_first);
        result.normal = scale(result.normal, -1.0);
        return result;
    }
    return box_manifold(effective_first_transform, effective_first,
                        effective_second_transform, effective_second);
}

// Translational CCD between primitives uses their scaled shapes and rotated
// offsets. The transforms are read-only: a sensor crossing is never a response.
ContactManifold sweep_primitives(const Transform& first_end, const Collider& first, WorldVector3 first_motion,
                                 const Transform& second_end, const Collider& second, WorldVector3 second_motion,
                                 double& time) {
    auto [a, shape_a] = effective_primitive_collider(first_end, first);
    auto [b, shape_b] = effective_primitive_collider(second_end, second);
    const auto start_a = subtract(a.position, first_motion);
    const auto start_b = subtract(b.position, second_motion);
    const auto motion = subtract(first_motion, second_motion);
    const double distance = vector_length(motion);
    if (distance <= 1.e-12) return {};
    constexpr double tolerance = 1.e-7;
    time = 0.;
    if (shape_a.shape == ColliderShape::box && shape_b.shape == ColliderShape::box) {
        // Intersect the entry and exit intervals of all separating axes.
        const auto basis_a = box_basis(a), basis_b = box_basis(b);
        const auto initial = subtract(start_b, start_a);
        WorldVector3 normal{};
        double leave = 1.;
        const auto interval = [&](WorldVector3 axis) {
            const double length = vector_length(axis);
            if (length < 1.e-8) return true;
            axis = scale(axis, 1. / length);
            const double radius = projected_box_radius(shape_a, basis_a, axis) +
                                  projected_box_radius(shape_b, basis_b, axis);
            const double separation = dot(initial, axis), closing = dot(motion, axis);
            if (std::abs(closing) < 1.e-12) return std::abs(separation) <= radius;
            const double entry = (separation - std::copysign(radius, closing)) / closing;
            if (entry >= time) {
                time = entry;
                normal = closing < 0. ? scale(axis, -1.) : axis;
            }
            leave = std::min(leave, (separation + std::copysign(radius, closing)) / closing);
            return time <= leave;
        };
        for (const auto axis : basis_a) if (!interval(axis)) return {};
        for (const auto axis : basis_b) if (!interval(axis)) return {};
        for (const auto x : basis_a) for (const auto y : basis_b) if (!interval(cross(x, y))) return {};
        if (dot(normal, normal) == 0.) return {}; // Initially overlapping and leaving.
        a.position = add(start_a, scale(first_motion, time));
        b.position = add(start_b, scale(second_motion, time));
        const auto point = closest_point_on_box(closest_point_on_box(a.position, b, shape_b), a, shape_a);
        return {normal, point, tolerance, true};
    }

    // Expanding one rounded shape by the remaining travel exposes the true
    // separation through the existing narrow phase. Advance to its support plane.
    auto& round = shape_a.shape == ColliderShape::box ? shape_b : shape_a;
    const double radius = round.radius;
    for (int iteration = 0; iteration < 32 && time <= 1.; ++iteration) {
        a.position = add(start_a, scale(first_motion, time));
        b.position = add(start_b, scale(second_motion, time));
        const double extra = distance * (1. - time) + tolerance;
        round.radius = radius + extra;
        const auto probe = collider_manifold(a, shape_a, b, shape_b);
        if (!probe.hit) break;
        const double closing = dot(motion, probe.normal);
        if (closing <= 1.e-12) break;
        const double gap = extra - probe.penetration;
        if (gap <= tolerance) {
            if (time == 0. && gap < -tolerance) break;
            round.radius = radius + 2. * tolerance;
            auto hit = collider_manifold(a, shape_a, b, shape_b);
            if (hit.hit) hit.penetration = tolerance;
            return hit;
        }
        time += gap / closing;
    }
    return {};
}

}  // namespace

static WorldVector3 collider_bounds_center(const Transform& transform,const Collider& collider) {
    auto frame=transform;
    frame.position=collider_world_center(transform,collider);
    if (collider.shape!=ColliderShape::triangle_mesh || !collider.cooked) return frame.position;
    return cooked_world_vertex(frame,scale(add(collider.cooked->bounds_min,collider.cooked->bounds_max),.5));
}

WorldVector3 collider_world_half_extents(const Transform& transform, const Collider& collider) {
    if (collider.shape != ColliderShape::box && collider.shape != ColliderShape::sphere &&
        collider.shape != ColliderShape::capsule) {
        Collider bounds = collider;
        bounds.half_extents = {
            collider.half_extents.x * std::abs(static_cast<double>(transform.scale.x)),
            collider.half_extents.y * std::abs(static_cast<double>(transform.scale.y)),
            collider.half_extents.z * std::abs(static_cast<double>(transform.scale.z)),
        };
        const auto basis = box_basis(transform);
        return {projected_box_radius(bounds, basis, {1.0, 0.0, 0.0}),
                projected_box_radius(bounds, basis, {0.0, 1.0, 0.0}),
                projected_box_radius(bounds, basis, {0.0, 0.0, 1.0})};
    }
    const auto [effective_transform, effective] = effective_primitive_collider(transform, collider);
    if (effective.shape == ColliderShape::sphere)
        return {effective.radius, effective.radius, effective.radius};
    if (effective.shape == ColliderShape::capsule) {
        const WorldVector3 axis = effective.world_up?WorldVector3{0.0,1.0,0.0}:
            normalize(rotate_local_vector({0.0, 1.0, 0.0}, effective_transform.rotation));
        return {effective.radius + std::fabs(axis.x) * effective.half_height,
                effective.radius + std::fabs(axis.y) * effective.half_height,
                effective.radius + std::fabs(axis.z) * effective.half_height};
    }
    const auto basis = box_basis(effective_transform);
    return {projected_box_radius(effective, basis, {1.0, 0.0, 0.0}),
            projected_box_radius(effective, basis, {0.0, 1.0, 0.0}),
            projected_box_radius(effective, basis, {0.0, 0.0, 1.0})};
}

namespace {

PhysicsJointType physics_joint_type(const std::string& value) {
    if (value == "ball") return PhysicsJointType::ball;
    if (value == "hinge") return PhysicsJointType::hinge;
    if (value == "slider") return PhysicsJointType::slider;
    if (value == "distance") return PhysicsJointType::distance;
    if (value == "spring") return PhysicsJointType::spring;
    if (value == "cone_twist") return PhysicsJointType::cone_twist;
    if (value == "six_dof") return PhysicsJointType::six_dof;
    return PhysicsJointType::fixed;
}

}  // namespace

CharacterSurfaceLodParameters resolve_character_surface_lod(
    const Renderable& material, double camera_distance_m) {
    CharacterSurfaceLodParameters result{
        material.character_surface_quality, material.character_surface_fallback,
        material.shading_model, material.subsurface_weight, material.transmission,
        material.iris_parallax, material.caustic_strength,
        material.micro_normal_strength, material.detail_normal_strength,
        material.wrinkle_forehead_weight, material.wrinkle_eye_weight,
        material.wrinkle_mouth_weight,
    };
    if (result.quality.empty() || !std::isfinite(camera_distance_m) || camera_distance_m < 0.0)
        return result;
    const auto base_quality = result.quality;
    if (base_quality != "mobile") {
        if (camera_distance_m > 20.0 && base_quality != "low") result.quality = "low";
        else if (camera_distance_m > 8.0 && (base_quality == "cinematic" || base_quality == "high"))
            result.quality = "medium";
        else if (camera_distance_m > 3.0 && base_quality == "cinematic") result.quality = "high";
    }
    if (result.quality == "medium" || result.quality == "mobile") {
        result.fallback = "single_lobe_subsurface";
        result.micro_normal_strength *= 0.5F;
        result.detail_normal_strength *= 0.5F;
        result.iris_parallax *= 0.5F;
        result.caustic_strength = 0.0F;
        if (material.surface_role == "eye_cornea" || material.surface_role == "tearline" ||
            material.surface_role == "saliva") {
            result.shading_model = "clear_coat";
            result.transmission = 0.0F;
        }
        if (material.surface_role == "hair" || material.surface_role == "eyelashes" ||
            material.surface_role == "eyebrows") result.shading_model = "pbr";
    } else if (result.quality == "low") {
        result.fallback = "pbr_baked_scatter";
        result.shading_model = "pbr";
        result.subsurface_weight = 0.0F;
        result.transmission = 0.0F;
        result.iris_parallax = 0.0F;
        result.caustic_strength = 0.0F;
        result.micro_normal_strength = 0.0F;
        result.detail_normal_strength = 0.0F;
        result.wrinkle_forehead_weight = 0.0F;
        result.wrinkle_eye_weight = 0.0F;
        result.wrinkle_mouth_weight = 0.0F;
    }
    return result;
}

int resolve_facial_lod_level(double camera_distance_m, bool distance_available) noexcept {
    if (!distance_available || !std::isfinite(camera_distance_m) || camera_distance_m <= 4.0) return 0;
    if (camera_distance_m <= 10.0) return 1;
    if (camera_distance_m <= 20.0) return 2;
    return 3;
}

std::filesystem::path save_io_path(const std::filesystem::path& path) {
#if defined(_WIN32)
    // A user-scoped save can exceed MAX_PATH after adding .tmp/.bak.
    const auto absolute = std::filesystem::absolute(path).lexically_normal().native();
    if (absolute.rfind(L"\\\\?\\", 0) == 0) return absolute;
    if (absolute.rfind(L"\\\\", 0) == 0) return L"\\\\?\\UNC\\" + absolute.substr(2);
    return L"\\\\?\\" + absolute;
#else
    return path;
#endif
}

EntityId World::create_entity(std::string stable_name) {
    if (stable_name.empty()) {
        stable_name = "Entity" + std::to_string(next_entity_);
    }
    if (const auto found = ids_by_name_.find(stable_name); found != ids_by_name_.end()) {
        return found->second;
    }
    const EntityId entity = next_entity_++;
    entities_.push_back(entity);
    names_[entity] = stable_name;
    ids_by_name_[stable_name] = entity;
    transforms.emplace(entity, Transform{});
    return entity;
}

void World::index_character_colliders() {
    for (std::size_t i = 0; i < physical_animation_bindings.size(); ++i) {
        const auto& binding = physical_animation_bindings[i];
        if (!binding.character_root) continue;
        if (auto it = colliders.find(binding.body); it != colliders.end())
            it->second.physical_binding = i + 1;
    }
}

bool World::belongs_to_character(const Collider& collider, EntityId body, EntityId actor) const noexcept {
    if (!actor || !collider.physical_binding || collider.physical_binding > physical_animation_bindings.size())
        return false;
    const auto& binding = physical_animation_bindings[collider.physical_binding - 1];
    return binding.body == body && binding.character_root == actor;
}

WorldVector3 World::ground_local_point(EntityId receiver, WorldVector3 point) const {
    const auto& pose = transforms.at(receiver);
    return rotate_quaternion_vector(subtract(point, pose.position), conjugate_quaternion(euler_quaternion(pose.rotation)));
}

WorldVector3 World::ground_world_point(EntityId receiver, WorldVector3 point) const {
    const auto& pose = transforms.at(receiver);
    return add(pose.position, rotate_quaternion_vector(point, euler_quaternion(pose.rotation)));
}

void World::stamp_track(GroundTrack mark) {
    if (mark.opacity <= 0. || mark.width <= 0. || mark.length <= 0. || !transforms.contains(mark.receiver)) return;
    const auto& pose = transforms.at(mark.receiver);
    const auto inverse = conjugate_quaternion(euler_quaternion(pose.rotation));
    mark.normal = normalize(mark.normal, {0,1,0});
    mark.forward = normalize(subtract(mark.forward, scale(mark.normal, dot(mark.forward, mark.normal))), {});
    if (dot(mark.forward, mark.forward) < .5) return;
    mark.local_center = rotate_quaternion_vector(subtract(mark.center, pose.position), inverse);
    mark.local_normal = rotate_quaternion_vector(mark.normal, inverse);
    mark.local_forward = rotate_quaternion_vector(mark.forward, inverse);
    mark.initial_opacity = mark.opacity;
    mark.sequence = ++ground_track_sequence;
    if (ground_tracks.size() >= maximum_ground_tracks) ground_tracks.pop_front();
    ground_tracks.push_back(mark);
}

void World::refresh_ground_tracks(double seconds) {
    // A batch typically shares the same receiver. Reuse its rigid frame.
    EntityId previous{};
    Quaternion rotation{};
    WorldVector3 origin{};
    bool expired = false;
    for (auto& mark : ground_tracks) {
        mark.age += seconds;
        if (mark.age >= mark.lifetime) {
            expired = true;
            continue;
        }
        if (mark.receiver != previous) {
            const auto pose = transforms.find(mark.receiver);
            if (pose == transforms.end()) {
                mark.age = mark.lifetime;
                expired = true;
                continue;
            }
            previous = mark.receiver;
            rotation = euler_quaternion(pose->second.rotation);
            origin = pose->second.position;
        }
        mark.center = add(origin, rotate_quaternion_vector(mark.local_center, rotation));
        mark.forward = rotate_quaternion_vector(mark.local_forward, rotation);
        mark.normal = rotate_quaternion_vector(mark.local_normal, rotation);
        const double fade = std::min(1., 4. * (1. - mark.age / mark.lifetime));
        mark.opacity = mark.initial_opacity * fade * fade * (3. - 2. * fade);
    }
    if (expired) std::erase_if(ground_tracks, [](const GroundTrack& mark) { return mark.age >= mark.lifetime; });
}

bool World::destroy_entity(EntityId entity) {
    const auto found = names_.find(entity);
    if (found == names_.end()) {
        return false;
    }
    ids_by_name_.erase(found->second);
    names_.erase(found);
    std::erase(entities_, entity);
    transforms.erase(entity);
    material_animations.erase(entity);
    layered_renderables.erase(entity);
    renderables.erase(entity);
    rigid_bodies.erase(entity);
    vehicle_rigs.erase(entity);
    ground_surfaces.erase(entity);
    std::erase_if(ground_tracks, [entity](const GroundTrack& mark) {
        return mark.receiver == entity || mark.source == entity;
    });
    for (auto& [_, rig] : vehicle_rigs)
        for (auto& wheel : rig.wheels) {
            if (wheel.mesh_entity == entity) wheel.mesh_entity = 0;
            for (auto& link : wheel.links)
                if (link.mesh_entity == entity) link.mesh_entity = 0;
        }
    fracture::forget(*this, entity);
    colliders.erase(entity);
    water_ripples.erase(entity);
    navigation_agents.erase(entity);
    navigation_obstacles.erase(entity);
    particles.erase(entity);
    cameras.erase(entity);
    lights.erase(entity);
    attachments.erase(entity);
    groom_simulations.erase(entity);
    std::erase_if(attachments, [entity](const auto& item) {
        return item.second.parent == entity;
    });
    reflection_probes.erase(entity);
    roles.erase(entity);
    streaming_cell_by_entity.erase(entity);
    streaming_hlod_cell_by_entity.erase(entity);
    std::erase_if(streaming_sources, [entity](const auto& source) { return source.entity == entity; });
    std::vector<EntityId> owned_bodies;
    const auto removed = std::erase_if(physical_animation_bindings, [&](const auto& binding) {
        if (binding.character_root == entity && binding.body != entity) owned_bodies.push_back(binding.body);
        return binding.character_root == entity || binding.body == entity;
    });
    std::erase_if(physics_joints, [entity](const auto& item) {
        return item.second.first == entity || item.second.second == entity;
    });
    // Remove the detached physics proxies after releasing the binding
    // iteration. Otherwise invisible capsules survive actor despawn.
    for (const auto body : owned_bodies) destroy_entity(body);
    if (removed) index_character_colliders();
    return true;
}

EntityId World::find_entity(const std::string& stable_name) const {
    const auto found = ids_by_name_.find(stable_name);
    return found == ids_by_name_.end() ? 0U : found->second;
}

const std::vector<EntityId>& World::entities() const noexcept { return entities_; }

bool World::entity_resident(EntityId entity) const noexcept {
    const auto membership = streaming_cell_by_entity.find(entity);
    if (membership == streaming_cell_by_entity.end()) return true;
    const auto residency = streaming_cell_residency.find(membership->second);
    return residency != streaming_cell_residency.end() && residency->second;
}

bool World::entity_render_resident(EntityId entity) const noexcept {
    const auto hlod = streaming_hlod_cell_by_entity.find(entity);
    if (hlod == streaming_hlod_cell_by_entity.end()) return entity_resident(entity);
    const auto residency = streaming_cell_residency.find(hlod->second);
    const auto layers_loaded = streaming_cell_layers_loaded.find(hlod->second);
    return residency != streaming_cell_residency.end() && !residency->second &&
        layers_loaded != streaming_cell_layers_loaded.end() && layers_loaded->second;
}

bool World::entity_active(EntityId entity) const noexcept {
    if (streaming_hlod_cell_by_entity.contains(entity)) return false;
    const auto membership = streaming_cell_by_entity.find(entity);
    if (membership == streaming_cell_by_entity.end()) return true;
    const auto active = streaming_cell_activation.find(membership->second);
    return active != streaming_cell_activation.end() && active->second;
}

std::vector<UiRect> layout_ui_widgets(const World& world, float viewport_width, float viewport_height,
                                      float ui_scale) {
    const float scale = std::isfinite(ui_scale) && ui_scale > 0.0F ? ui_scale : 1.0F;
    const float width = std::max(1.0F, viewport_width / scale);
    const float height = std::max(1.0F, viewport_height / scale);
    std::vector<UiRect> rects(world.ui_widgets.size());
    std::vector<std::uint8_t> state(world.ui_widgets.size(), 0);
    std::unordered_map<std::string, std::size_t> indices;
    for (std::size_t index = 0; index < world.ui_widgets.size(); ++index)
        indices.emplace(world.ui_widgets[index].id, index);
    std::function<UiRect(std::size_t)> place = [&](std::size_t index) -> UiRect {
        if (state[index] == 2) return rects[index];
        const auto& widget = world.ui_widgets[index];
        if (state[index] == 1 || !widget.responsive_layout) {
            const float sx = width / std::max(1.0F, world.ui_canvas_width);
            const float sy = height / std::max(1.0F, world.ui_canvas_height);
            rects[index] = {widget.x * sx, widget.y * sy, widget.width * sx, widget.height * sy,
                            width >= widget.min_viewport_width};
            state[index] = 2;
            return rects[index];
        }
        state[index] = 1;
        UiRect parent{world.ui_safe_left, world.ui_safe_top,
                      std::max(1.0F, width - world.ui_safe_left - world.ui_safe_right),
                      std::max(1.0F, height - world.ui_safe_top - world.ui_safe_bottom)};
        if (const auto found = indices.find(widget.parent_id);
            !widget.parent_id.empty() && found != indices.end() && found->second != index)
            parent = place(found->second);
        rects[index] = {
            parent.x + widget.anchor_x * parent.width + widget.offset_x - widget.pivot_x * widget.layout_width,
            parent.y + widget.anchor_y * parent.height + widget.offset_y - widget.pivot_y * widget.layout_height,
            widget.layout_width, widget.layout_height,
            parent.visible && width >= widget.min_viewport_width,
        };
        state[index] = 2;
        return rects[index];
    };
    for (std::size_t index = 0; index < world.ui_widgets.size(); ++index) place(index);
    for (auto& rect : rects) {
        rect.x *= scale;
        rect.y *= scale;
        rect.width *= scale;
        rect.height *= scale;
    }
    return rects;
}

const std::string& World::name(EntityId entity) const {
    static const std::string empty;
    const auto found = names_.find(entity);
    return found == names_.end() ? empty : found->second;
}

std::string stable_asset_id(const std::string& type, const std::string& canonical_path) {
    std::uint64_t hash = 1469598103934665603ULL;
    std::string normalized_type = type;
    std::transform(normalized_type.begin(), normalized_type.end(), normalized_type.begin(),
                   [](unsigned char value) { return static_cast<char>(std::tolower(value)); });
    std::string normalized_path = canonical_path;
    std::replace(normalized_path.begin(), normalized_path.end(), '\\', '/');
    if (normalized_path.size() > 1 && normalized_path[1] == ':') {
        std::transform(normalized_path.begin(), normalized_path.end(), normalized_path.begin(),
                       [](unsigned char value) { return static_cast<char>(std::tolower(value)); });
    }
    const std::string key = normalized_type + '\0' + normalized_path;
    for (const unsigned char byte : key) {
        hash ^= byte;
        hash *= 1099511628211ULL;
    }
    std::ostringstream stream;
    stream << "tc.asset." << std::hex << std::setfill('0') << std::setw(16) << hash;
    return stream.str();
}

Runtime::Runtime() : job_system_(std::make_unique<JobSystem>()) {}
Runtime::~Runtime() = default;

void Runtime::configure_job_system(std::size_t worker_count, std::size_t queue_capacity) {
    job_system_ = std::make_unique<JobSystem>(worker_count, queue_capacity);
}

bool Runtime::load_manifest(const std::filesystem::path& path, std::string& error) {
    try {
        std::ifstream stream(path, std::ios::binary);
        if (!stream) {
            error = "Could not open runtime manifest: " + path_utf8(path);
            return false;
        }
        world_ = World{};
        scene_manifest_.clear();
        scene_entities_.clear();
        graph_spawn_names_.clear();
        fx_ = {};
        impact_events_.clear();
        presentation_event_cursors_.clear();
        profile_ = RuntimeProfile{};
        debug_trace_.clear();
        debug_trace_start_index_ = 0;
        input_axis_ = {};
        planar_input_x_ = 0.0F;
        aim_axis_ = {0.0F, 1.0F};
        cursor_axis_ = {0.0F, 1.0F};
        jump_pressed_ = false;
        crouch_pressed_ = false;
        crawl_pressed_ = false;
        walk_pressed_ = false;
        sprint_pressed_ = false;
        melee_pressed_ = false;
        melee_was_pressed_ = false;
        fighting_attack_pressed_ = false;
        fighting_attack_was_pressed_ = false;
        fighting_guard_pressed_ = false;
        fighting_throw_pressed_ = false;
        fighting_throw_was_pressed_ = false;
        fighting_opponent_move_x_ = 0.0F;
        fighting_opponent_jump_pressed_ = false;
        fighting_opponent_jump_was_pressed_ = false;
        fighting_opponent_attack_pressed_ = false;
        fighting_opponent_attack_was_pressed_ = false;
        fighting_opponent_guard_pressed_ = false;
        fighting_opponent_throw_pressed_ = false;
        fighting_opponent_throw_was_pressed_ = false;
        fighting_opponent_controls_active_ = false;
        vehicle_throttle_ = 0.0F;
        vehicle_brake_ = 0.0F;
        vehicle_steering_ = 0.0F;
        vehicle_controls_explicit_ = false;
        vehicle_handbrake_pressed_ = false;
        vehicle_headlights_pressed_ = false;
        vehicle_headlights_was_pressed_ = false;
        vehicle_reset_pressed_ = false;
        vehicle_reset_was_pressed_ = false;
        xr_teleport_pressed_ = false;
        xr_teleport_was_pressed_ = false;
        xr_grab_pressed_ = false;
        xr_grab_was_pressed_ = false;
        ar_place_pressed_ = false;
        ar_place_was_pressed_ = false;
        ar_reset_pressed_ = false;
        ar_reset_was_pressed_ = false;
        primary_action_pressed_ = false;
        primary_action_was_pressed_ = false;
        reload_pressed_ = false;
        reload_was_pressed_ = false;
        combat_aim_pressed_ = false;
        flashlight_pressed_ = false;
        flashlight_was_pressed_ = false;
        interact_pressed_ = false;
        interact_was_pressed_ = false;
        sprint_allowed_ = true;
        target_lock_pressed_ = false;
        target_lock_was_pressed_ = false;
        dodge_pressed_ = false;
        dodge_was_pressed_ = false;
        dash_pressed_ = false;
        dash_was_pressed_ = false;
        drop_through_pressed_ = false;
        drop_through_was_pressed_ = false;
        secondary_action_pressed_ = false;
        secondary_action_was_pressed_ = false;
        strategy_zoom_delta_ = 0.0F;
        jump_was_pressed_ = false;
        character_ground_grace_seconds_.clear();
        terrain_characters_.clear();foot_contacts_.clear();
        terrain_meshes_.clear(); crowd_surfaces_.clear(); crowd_floor_geometry_.clear();
        water_surfaces_.clear(); water_contacts_.clear(); water_active_=false;
        terrain_meshes_changed_ = terrain_mesh_motion_ = false;
        character_jump_buffer_seconds_.clear();
        character_was_grounded_.clear();
        character_land_seconds_.clear();
        character_landing_grace_seconds_.clear();
        character_jump_start_seconds_.clear();
        character_melee_seconds_.clear();
        character_locomotion_grace_seconds_.clear();
        character_locomotion_moving_.clear();
        motion_frames_.clear();motion_frame_indices_by_family_.clear();motion_frame_index_by_clip_.clear();motion_intents_.clear();motion_match_searches_=0;
        camera_orbit_yaw_degrees_=0.0;camera_orbit_pitch_degrees_=0.0;
        character_standing_capsules_.clear();character_standing_capsule_offsets_.clear();character_effective_stance_.clear();character_base_yaw_degrees_.clear();
        vehicle_suspension_lengths_.clear();
        xr_grabbed_entities_.clear();
        combat_fire_cooldown_seconds_.clear();
        combat_magazine_ammo_.clear();
        combat_reserve_ammo_.clear();
        combat_reserve_capacity_.clear();
        combat_reload_seconds_.clear();
        combat_reload_duration_seconds_.clear();
        combat_managed_weapons_.clear();
        combat_spread_degrees_.clear();
        combat_shot_sequences_.clear();
        combat_was_aiming_.clear();
        combat_weapon_slots_.clear();
        combat_weapon_magazines_.clear();
        combat_weapon_reserves_.clear();
        combat_active_weapon_indices_.clear();
        combat_weapon_switch_direction_ = 0;
        combat_projectiles_.clear();
        combat_melee_sweep_cooldown_seconds_.clear();
        combat_hit_reaction_cooldown_seconds_.clear();
        combat_hit_reaction_sequence_.clear();
        surface_marks_.clear();
        surface_mark_sequence_ = 0U;
        detached_body_parts_.clear();
        combat_hidden_zone_renderables_.clear();
        combat_hidden_zone_owners_.clear();
        combat_hidden_zone_ids_.clear();
        combat_wound_caps_.clear();
        detached_body_part_sequence_ = 0U;
        combat_processed_hit_ids_.clear();
        combat_zone_damage_.clear();
        combat_severed_zones_.clear();
        combat_projectile_sequence_ = 0;
        gameplay_item_counts_.clear();
        gameplay_item_kind_counts_.clear();
        gameplay_equipped_items_.clear();
        gameplay_equipped_item_kinds_.clear();
        gameplay_quick_item_order_.clear();
        gameplay_item_kinds_.clear();
        gameplay_active_quick_item_indices_.clear();
        gameplay_item_action_cooldowns_.clear();
        gameplay_throwables_.clear();
        enemy_respawn_elapsed_seconds_.clear();
        enemy_spawn_appearance_.clear();
        arena_match_elapsed_seconds_.clear();
        spatial_match_ = {};
        arena_match_restart_elapsed_seconds_.clear();
        arena_match_over_.clear();
        player_respawn_dead_.clear();
        player_respawn_elapsed_seconds_.clear();
        player_respawn_invulnerability_seconds_.clear();
        survival_stamina_exhausted_.clear();
        automatic_door_closed_positions_.clear();
        combat_locked_targets_.clear();
        combat_combo_counts_.clear();
        combat_combo_seconds_.clear();
        combat_dodge_cooldowns_.clear();
        combat_ai_attack_cooldowns_.clear();
        combat_ai_ranged_cooldowns_.clear();
        ai_perception_memory_seconds_.clear();
        ai_perception_known_.clear();
        fighting_start_positions_.clear();
        fighting_attack_cooldowns_.clear();
        fighting_hitstun_seconds_.clear();
        fighting_hitstop_seconds_.clear();
        platform_dash_cooldowns_.clear();
        platform_wall_jump_cooldowns_.clear();
        platform_drop_through_seconds_.clear();
        platform_original_collision_masks_.clear();
        navigation_destinations_.clear();
        navigation_paths_.clear();
        navigation_grid_caches_.clear();
        crowd_routes_.clear();
        crowd_grids_.clear();
        collect_crowd_goals_ = false;
        ai_patrol_indices_.clear();
        ai_patrol_wait_seconds_.clear();
        ai_investigation_goals_.clear();
        ai_behavior_actions_.clear();
        strategy_camera_heights_.clear();
        strategy_selected_units_.clear();
        strategy_selection_anchors_.clear();
        for (auto& group : strategy_control_groups_) group.clear();
        strategy_control_group_pressed_ = 0;
        strategy_control_group_assign_ = false;
        broadphase_pairs_ = 0;
        collision_contacts_ = 0;
        solver_islands_ = 0;
        physics_contacts_.clear();
        physics_joint_diagnostics_.clear();
        simulation_step_index_ = 0;
        previous_streaming_sources_.clear();
        ragdoll_states_.clear();
        streaming_load_jobs_.clear();
        preview_motion_ = {}; character_motion_.clear(); primary_character_ = 0;
        std::string line;
        if (!std::getline(stream, line)) {
            error = "TC runtime manifest is empty";
            return false;
        }
        if (!line.empty() && line.back() == '\r') line.pop_back();
        const bool supports_graph_guards = line == "TCRUNTIME\t2";
        if (line != "TCRUNTIME\t1" && !supports_graph_guards) {
            error = "Unsupported or invalid TC runtime manifest";
            return false;
        }
        std::size_t line_number = 1;
        bool scene_id_seen = false;
        std::unordered_map<std::string, std::shared_ptr<const std::vector<float>>> groom_sdf_cache;
        struct LayerCode { std::shared_ptr<const std::string> bytes; bool animated, volume, compiled_mask; };
        std::vector<LayerCode> layer_programs;
        while (std::getline(stream, line)) {
            ++line_number;
            if (!line.empty() && line.back() == '\r') line.pop_back();
            if (line.empty() || line[0] == '#') {
                continue;
            }
            const auto row = fields(line);
            if (row.empty()) {
                continue;
            }
            const std::string& type = row[0];
            if (type=="SCIENTIFIC_VOLUME") {
                if (world_.scientific_volume) throw std::runtime_error("Duplicate SCIENTIFIC_VOLUME.");
                world_.scientific_volume=read_scientific_volume(path,row);
                continue;
            }
            if (type.starts_with("FX_")) {
                auto record = row;
                for (auto& field : record) field = decode(field);
                fx_.load(record);
                continue;
            }
            if (type == "ASSET" && row.size() >= 5) {
                const auto source_text=decode(row[3]);
                const bool builtin=source_text.rfind("builtin:",0)==0;
                std::filesystem::path source=path_from_utf8(source_text);
                if(source.is_relative()){
                    const auto manifest_relative=path.parent_path()/source;
                    const auto package_relative=path.parent_path().parent_path()/source;
                    std::error_code manifest_error,package_error;
                    const bool manifest_exists=std::filesystem::exists(manifest_relative,manifest_error);
                    const bool package_exists=std::filesystem::exists(package_relative,package_error);
                    source=!manifest_error&&manifest_exists?manifest_relative:
                        (!package_error&&package_exists?package_relative:manifest_relative);
                }
                world_.assets[row[1]] = AssetRecord{row[1], row[2],std::move(source), row[4],builtin};
            } else if (type == "ENTITY" && row.size() >= 2) {
                world_.create_entity(decode(row[1]));
            } else if (type == "ROLE" && row.size() >= 3) {
                const auto id = world_.create_entity(decode(row[1]));
                world_.roles[id] = decode(row[2]);
            } else if (type == "BEHAVIORTREE" && row.size() == 4) {
                BehaviorTree tree;
                tree.id = decode(row[1]);
                tree.actor = decode(row[2]);
                tree.root = decode(row[3]);
                if (tree.id.empty() || tree.actor.empty() || tree.root.empty() ||
                    world_.find_entity(tree.actor) == 0U || world_.behavior_trees.size() >= 128U ||
                    !world_.behavior_trees.emplace(tree.id, std::move(tree)).second)
                    throw std::runtime_error("invalid or duplicate behavior tree");
            } else if (type == "BEHAVIORNODE" && row.size() >= 6) {
                const auto tree = world_.behavior_trees.find(decode(row[1]));
                if (tree == world_.behavior_trees.end() || tree->second.nodes.size() >= 256U)
                    throw std::runtime_error("behavior node references an invalid tree");
                BehaviorNode node;
                node.id = decode(row[2]);
                node.kind = row[3];
                node.action = real_number(row, 4, 0.0);
                node.utility = real_number(row, 5, 0.0);
                for (std::size_t index = 6U; index < row.size(); ++index)
                    node.children.push_back(decode(row[index]));
                if (node.id.empty() ||
                    (node.kind != "selector" && node.kind != "sequence" &&
                     node.kind != "utility_selector" && node.kind != "action") ||
                    !tree->second.nodes.emplace(node.id, std::move(node)).second)
                    throw std::runtime_error("invalid or duplicate behavior node");
            } else if (type == "BEHAVIORCOND" && row.size() == 6) {
                const auto tree = world_.behavior_trees.find(decode(row[1]));
                if (tree == world_.behavior_trees.end())
                    throw std::runtime_error("behavior condition references an invalid tree");
                const auto node = tree->second.nodes.find(decode(row[2]));
                if (node == tree->second.nodes.end() || node->second.conditions.size() >= 32U)
                    throw std::runtime_error("behavior condition references an invalid node");
                BehaviorCondition condition{decode(row[3]), row[4], real_number(row, 5, 0.0)};
                if (condition.variable.empty() ||
                    (condition.comparison != "equal" && condition.comparison != "not_equal" &&
                     condition.comparison != "greater" && condition.comparison != "greater_equal" &&
                     condition.comparison != "less" && condition.comparison != "less_equal"))
                    throw std::runtime_error("invalid behavior condition");
                node->second.conditions.push_back(std::move(condition));
            } else if (type == "EQS" && row.size() == 5) {
                EnvironmentQuery query;
                query.id = decode(row[1]);
                query.actor = decode(row[2]);
                query.target = decode(row[3]);
                query.result_mode = row[4];
                if (query.id.empty() || world_.find_entity(query.actor) == 0U ||
                    (!query.target.empty() && world_.find_entity(query.target) == 0U) ||
                    (query.result_mode != "best" && query.result_mode != "all") ||
                    world_.environment_queries.size() >= 128U ||
                    !world_.environment_queries.emplace(query.id, std::move(query)).second)
                    throw std::runtime_error("invalid or duplicate environment query");
            } else if (type == "EQSGEN" && row.size() == 6) {
                const auto query = world_.environment_queries.find(decode(row[1]));
                if (query == world_.environment_queries.end() || query->second.generators.size() >= 16U)
                    throw std::runtime_error("environment query generator references an invalid query");
                EnvironmentQueryGenerator generator;
                generator.kind = row[2];
                generator.radius = real_number(row, 3, 12.0);
                std::size_t count_characters = 0U;
                generator.count = std::stoull(row[4], &count_characters);
                generator.offset = real_number(row, 5, 0.75);
                if ((generator.kind != "navigation_obstacle_edges" && generator.kind != "circle") ||
                    generator.radius <= 0.0 || generator.radius > 1000.0 || generator.count < 1U ||
                    generator.count > 256U || count_characters != row[4].size() ||
                    generator.offset < 0.0 || generator.offset > 100.0)
                    throw std::runtime_error("invalid environment query generator");
                query->second.generators.push_back(std::move(generator));
            } else if (type == "EQSTEST" && row.size() == 7) {
                const auto query = world_.environment_queries.find(decode(row[1]));
                if (query == world_.environment_queries.end() || query->second.tests.size() >= 32U)
                    throw std::runtime_error("environment query test references an invalid query");
                EnvironmentQueryTest test;
                test.kind = row[2];
                test.reference = decode(row[3]);
                test.weight = real_number(row, 4, 1.0);
                test.ideal = real_number(row, 5, 0.0);
                test.require = flag(row, 6, false);
                if ((test.kind != "cover" && test.kind != "distance" && test.kind != "reachable") ||
                    (!test.reference.empty() && world_.find_entity(test.reference) == 0U))
                    throw std::runtime_error("invalid environment query test");
                query->second.tests.push_back(std::move(test));
            } else if (type == "NAVIGATION" && row.size() >= 7) {
                if (row.size() > 8U)
                    throw std::runtime_error("navigation settings have unexpected fields");
                auto& navigation = world_.navigation_settings;
                navigation.enabled = true;
                navigation.minimum_x = real_number(row, 1);
                navigation.minimum_z = real_number(row, 2);
                navigation.maximum_x = real_number(row, 3);
                navigation.maximum_z = real_number(row, 4);
                navigation.cell_size = real_number(row, 5, 0.5);
                navigation.agent_radius = real_number(row, 6, 0.35);
                if (row.size() >= 8) {
                    std::size_t tile_characters = 0U;
                    navigation.tile_size_cells = std::stoull(row[7], &tile_characters);
                    if (tile_characters != row[7].size())
                        throw std::runtime_error("invalid navigation tile size");
                }
                if (navigation.maximum_x <= navigation.minimum_x ||
                    navigation.maximum_z <= navigation.minimum_z ||
                    navigation.cell_size < 0.1 || navigation.cell_size > 10.0 ||
                    navigation.agent_radius < 0.0 || navigation.agent_radius > 10.0 ||
                    navigation.tile_size_cells < 4U || navigation.tile_size_cells > 128U)
                    throw std::runtime_error("invalid navigation settings");
                const double column_count = std::ceil(
                    (navigation.maximum_x - navigation.minimum_x) / navigation.cell_size);
                const double row_count = std::ceil(
                    (navigation.maximum_z - navigation.minimum_z) / navigation.cell_size);
                if (!std::isfinite(column_count) || !std::isfinite(row_count) ||
                    column_count < 1.0 || row_count < 1.0 ||
                    column_count > 262144.0 || row_count > 262144.0)
                    throw std::runtime_error("navigation grid exceeds safety limit");
                const auto columns = static_cast<std::size_t>(column_count);
                const auto rows = static_cast<std::size_t>(row_count);
                if (columns * rows > 262144U)
                    throw std::runtime_error("navigation grid exceeds safety limit");
            } else if (type == "NAVAREA" && row.size() >= 8) {
                if (!world_.navigation_settings.enabled)
                    throw std::runtime_error("navigation area requires navigation settings");
                NavigationArea area;
                area.name = decode(row[1]);
                area.minimum_x = real_number(row, 2);
                area.minimum_z = real_number(row, 3);
                area.maximum_x = real_number(row, 4);
                area.maximum_z = real_number(row, 5);
                area.traversal_cost = real_number(row, 6, 1.0);
                std::size_t priority_characters = 0U;
                area.priority = std::stoi(row[7], &priority_characters);
                if (area.name.empty() || area.maximum_x <= area.minimum_x ||
                    area.maximum_z <= area.minimum_z || area.traversal_cost < 1.0 ||
                    area.traversal_cost > 1000.0 || area.priority < -10000 ||
                    area.priority > 10000 || priority_characters != row[7].size())
                    throw std::runtime_error("invalid navigation area: " + area.name);
                const auto& navigation = world_.navigation_settings;
                if (area.maximum_x <= navigation.minimum_x || area.minimum_x >= navigation.maximum_x ||
                    area.maximum_z <= navigation.minimum_z || area.minimum_z >= navigation.maximum_z)
                    throw std::runtime_error("navigation area does not intersect navigation bounds: " + area.name);
                if (std::any_of(
                        world_.navigation_areas.begin(), world_.navigation_areas.end(),
                        [&](const NavigationArea& existing) { return existing.name == area.name; }))
                    throw std::runtime_error("duplicate navigation area: " + area.name);
                if (world_.navigation_areas.size() >= 256U)
                    throw std::runtime_error("navigation area count exceeds safety limit");
                world_.navigation_areas.push_back(std::move(area));
            } else if (type == "NAVLINK" && row.size() >= 8) {
                if (!world_.navigation_settings.enabled)
                    throw std::runtime_error("navigation link requires navigation settings");
                if (row.size() > 14U)
                    throw std::runtime_error("navigation link has unexpected fields");
                NavigationLink link;
                link.name = decode(row[1]);
                link.start = {real_number(row, 2), 0.0, real_number(row, 3)};
                link.end = {real_number(row, 4), 0.0, real_number(row, 5)};
                link.traversal_cost = real_number(row, 6, 1.0);
                link.bidirectional = flag(row, 7, true);
                if (row.size() >= 9) link.traversal_mode = row[8];
                if (row.size() >= 10) link.traversal_impulse = real_number(row, 9, 0.0);
                if (row.size() >= 11) link.start.y = real_number(row, 10, 0.0);
                if (row.size() >= 12) link.end.y = real_number(row, 11, 0.0);
                if (row.size() >= 13) link.traversal_duration = real_number(row, 12, 0.0);
                if (row.size() >= 14) link.traversal_height = real_number(row, 13, 0.0);
                const auto& navigation = world_.navigation_settings;
                const auto in_bounds = [&](const WorldVector3& point) {
                    return point.x >= navigation.minimum_x && point.x <= navigation.maximum_x &&
                        point.z >= navigation.minimum_z && point.z <= navigation.maximum_z;
                };
                if (link.name.empty() || !in_bounds(link.start) || !in_bounds(link.end) ||
                    std::hypot(link.end.x - link.start.x, link.end.z - link.start.z) < 1.0e-6 ||
                    link.traversal_cost < 0.01 || link.traversal_cost > 1000.0 ||
                    (link.traversal_mode != "walk" && link.traversal_mode != "jump" &&
                     link.traversal_mode != "teleport" && link.traversal_mode != "climb" &&
                     link.traversal_mode != "vault") || link.traversal_impulse < 0.0 ||
                    link.traversal_impulse > 100.0 ||
                    link.traversal_duration < 0.0 || link.traversal_duration > 60.0 ||
                    link.traversal_height < 0.0 || link.traversal_height > 100.0 ||
                    (link.traversal_mode == "jump" && link.traversal_impulse <= 0.0) ||
                    ((link.traversal_mode == "climb" || link.traversal_mode == "vault") &&
                     link.traversal_duration <= 0.0) ||
                    (link.traversal_mode == "vault" && link.traversal_height <= 0.0))
                    throw std::runtime_error("invalid navigation link: " + link.name);
                if (std::any_of(
                        world_.navigation_links.begin(), world_.navigation_links.end(),
                        [&](const NavigationLink& existing) { return existing.name == link.name; }))
                    throw std::runtime_error("duplicate navigation link: " + link.name);
                if (world_.navigation_links.size() >= 256U)
                    throw std::runtime_error("navigation link count exceeds safety limit");
                world_.navigation_links.push_back(std::move(link));
            } else if (type == "NAVAGENT" && row.size() >= 8) {
                if (!world_.navigation_settings.enabled)
                    throw std::runtime_error("navigation agent requires navigation settings");
                const auto name = decode(row[1]);
                const auto id = world_.find_entity(name);
                if (id == 0U || !world_.transforms.contains(id))
                    throw std::runtime_error("navigation agent is incomplete: " + name);
                NavigationAgentProfile profile;
                profile.radius = real_number(row, 2, world_.navigation_settings.agent_radius);
                profile.allow_walk_links = flag(row, 3, true);
                profile.allow_jump_links = flag(row, 4, true);
                profile.allow_teleport_links = flag(row, 5, true);
                std::size_t count_characters = 0U;
                const auto excluded_count = std::stoull(row[6], &count_characters);
                if (count_characters != row[6].size() || excluded_count > 256U ||
                    profile.radius < 0.0 || profile.radius > 10.0 ||
                    row.size() < 8U + excluded_count)
                    throw std::runtime_error("invalid navigation agent: " + name);
                std::size_t cursor = 7U;
                for (std::size_t index = 0U; index < excluded_count; ++index) {
                    const auto area_name = decode(row[cursor++]);
                    if (area_name.empty() || !std::any_of(
                            world_.navigation_areas.begin(), world_.navigation_areas.end(),
                            [&](const NavigationArea& area) { return area.name == area_name; }) ||
                        !profile.excluded_areas.insert(area_name).second)
                        throw std::runtime_error("invalid navigation agent excluded area: " + name);
                }
                count_characters = 0U;
                const auto cost_count = std::stoull(row[cursor++], &count_characters);
                if (count_characters != row[cursor - 1U].size() || cost_count > 256U ||
                    (row.size() != cursor + cost_count * 2U &&
                     row.size() != cursor + cost_count * 2U + 2U &&
                     row.size() != cursor + cost_count * 2U + 7U))
                    throw std::runtime_error("invalid navigation agent area costs: " + name);
                for (std::size_t index = 0U; index < cost_count; ++index) {
                    const auto area_name = decode(row[cursor++]);
                    const auto cost = real_number(row, cursor++, 0.0);
                    if (cost < 0.01 || cost > 1000.0 || !std::any_of(
                            world_.navigation_areas.begin(), world_.navigation_areas.end(),
                            [&](const NavigationArea& area) { return area.name == area_name; }) ||
                        !profile.area_costs.emplace(area_name, cost).second)
                        throw std::runtime_error("invalid navigation agent area cost: " + name);
                }
                if (row.size() == cursor + 2U || row.size() == cursor + 7U) {
                    profile.allow_climb_links = flag(row, cursor, true);
                    profile.allow_vault_links = flag(row, cursor + 1U, true);
                }
                if (row.size() == cursor + 7U) {
                    profile.avoidance_enabled = flag(row, cursor + 2U, true);
                    profile.avoidance_horizon = real_number(row, cursor + 3U, 1.5);
                    profile.avoidance_weight = real_number(row, cursor + 4U, 1.0);
                    count_characters = 0U;
                    profile.avoidance_priority = std::stoi(row[cursor + 5U], &count_characters);
                    profile.avoidance_radius_multiplier = real_number(row, cursor + 6U, 1.0);
                    if (count_characters != row[cursor + 5U].size() ||
                        profile.avoidance_horizon < 0.1 || profile.avoidance_horizon > 10.0 ||
                        profile.avoidance_weight < 0.0 || profile.avoidance_weight > 5.0 ||
                        profile.avoidance_priority < 0 || profile.avoidance_priority > 100 ||
                        profile.avoidance_radius_multiplier < 0.1 ||
                        profile.avoidance_radius_multiplier > 5.0)
                        throw std::runtime_error("invalid navigation agent avoidance settings: " + name);
                }
                if (!world_.navigation_agents.emplace(id, std::move(profile)).second)
                    throw std::runtime_error("duplicate navigation agent: " + name);
            } else if (type == "NAVOBSTACLE" && row.size() >= 2) {
                const auto name = decode(row[1]);
                const auto id = world_.find_entity(name);
                if (id == 0U || !world_.transforms.contains(id) || !world_.colliders.contains(id))
                    throw std::runtime_error("navigation obstacle is incomplete: " + name);
                if (!world_.navigation_obstacles.insert(id).second)
                    throw std::runtime_error("duplicate navigation obstacle: " + name);
            } else if (type == "TRANSFORM" && row.size() >= 11) {
                const auto id = world_.create_entity(decode(row[1]));
                world_.transforms[id] = Transform{
                    {real_number(row, 2), real_number(row, 3), real_number(row, 4)},
                    {number(row, 5), number(row, 6), number(row, 7)},
                    {number(row, 8, 1.0F), number(row, 9, 1.0F), number(row, 10, 1.0F)},
                };
            } else if ((type == "RENDER" && row.size() >= 10) || type=="LAYER_RENDER_V1") {
                const bool coating=type=="LAYER_RENDER_V1";
                if (coating && row.size()<56) throw std::runtime_error("Incomplete material layer.");
                const auto id=coating ? world_.find_entity(decode(row[1])) : world_.create_entity(decode(row[1]));
                if (coating && !world_.renderables.contains(id))
                    throw std::runtime_error("Missing layer base material.");
                auto& owner=world_.renderables[id];
                if (!coating && (owner.surface_detail || owner.material_layers || world_.material_animations.contains(id)))
                    throw std::runtime_error("Duplicate RENDER would discard attached surface detail.");
                if (coating) {
                    if (!owner.material_layers) owner.material_layers=std::make_shared<MaterialLayerStack>();
                    auto& layer=owner.material_layers->layers.emplace_back();
                    layer.mask=read_mask(row,52,row.size()-52);
                    world_.layered_renderables.insert(id);
                }
                auto& renderable=coating ? last_layer(owner).material : owner;
                renderable=Renderable{
                    row[2], row[3], "", "", "", "", "", "", "", "", "",
                    {number(row, 4), number(row, 5), number(row, 6)},
                    number(row, 7), number(row, 8, 0.45F), flag(row, 9, true),
                };
                if (row.size() >= 15) {
                    renderable.base_color_texture = row[10];
                    renderable.normal_texture = row[11];
                    renderable.roughness_texture = row[12];
                    renderable.metallic_texture = row[13];
                    renderable.emission_texture = row[14];
                }
                if(row.size()>=16)renderable.skin_binding=decode(row[15]);
                if (row.size() >= 25) {
                    renderable.shading_model = decode(row[16]);
                    renderable.subsurface_weight = std::clamp(number(row, 17), 0.0F, 1.0F);
                    renderable.subsurface_color = {
                        number(row, 18, 1.0F), number(row, 19, 0.61F), number(row, 20, 0.53F),
                    };
                    renderable.clear_coat = std::clamp(number(row, 21), 0.0F, 1.0F);
                    renderable.clear_coat_roughness = std::clamp(number(row, 22, 0.1F), 0.02F, 1.0F);
                    renderable.sheen = std::clamp(number(row, 23), 0.0F, 1.0F);
                    renderable.anisotropy = std::clamp(number(row, 24), -1.0F, 1.0F);
                    if (row.size() >= 33) {
                        renderable.transmission = std::clamp(number(row, 25), 0.0F, 1.0F);
                        renderable.ior = std::clamp(number(row, 26, 1.5F), 1.0F, 2.5F);
                        renderable.pupil_radius = std::clamp(number(row, 27, 0.34F), 0.02F, 0.9F);
                        renderable.limbus_strength = std::clamp(number(row, 28), 0.0F, 1.0F);
                        renderable.iris_parallax = std::clamp(number(row, 29), 0.0F, 1.0F);
                        renderable.caustic_strength = std::clamp(number(row, 30), 0.0F, 1.0F);
                        renderable.micro_normal_strength = std::clamp(number(row, 31), 0.0F, 1.0F);
                        renderable.detail_normal_strength = std::clamp(number(row, 32), 0.0F, 1.0F);
                    }
                    renderable.authored_subsurface_weight = renderable.subsurface_weight;
                    renderable.authored_micro_normal_strength = renderable.micro_normal_strength;
                    renderable.authored_detail_normal_strength = renderable.detail_normal_strength;
                    renderable.authored_caustic_strength = renderable.caustic_strength;
                    renderable.authored_clear_coat_roughness = renderable.clear_coat_roughness;
                    if (row.size() >= 34) renderable.surface_role = decode(row[33]);
                    if (row.size() >= 35) renderable.maximum_draw_distance = std::max(0.0F, number(row, 34));
                    if (row.size() >= 36) renderable.hide_inside_camera_owner = flag(row, 35, false);
                    if (row.size() >= 39) {
                        renderable.wrinkle_forehead_texture = row[36];
                        renderable.wrinkle_eye_texture = row[37];
                        renderable.wrinkle_mouth_texture = row[38];
                    }
                    if (row.size() >= 42) {
                        renderable.pupil_min_radius = std::clamp(number(row, 39, 0.16F), 0.02F, 0.9F);
                        renderable.pupil_max_radius = std::clamp(number(row, 40, 0.58F), renderable.pupil_min_radius, 0.9F);
                        renderable.pupil_adaptation_speed = std::clamp(number(row, 41, 2.5F), 0.01F, 20.0F);
                        renderable.pupil_radius = std::clamp(
                            renderable.pupil_radius, renderable.pupil_min_radius, renderable.pupil_max_radius);
                        renderable.authored_pupil_radius = renderable.pupil_radius;
                    }
                    if (row.size() >= 45) {
                        renderable.skin_primary_specular = std::clamp(number(row, 42, 0.0F), 0.0F, 1.0F);
                        renderable.skin_secondary_specular = std::clamp(number(row, 43, 0.0F), 0.0F, 1.0F);
                        renderable.skin_secondary_roughness = std::clamp(number(row, 44, 0.24F), 0.02F, 1.0F);
                    }
                    if (row.size() >= 48) {
                        renderable.character_surface_quality = decode(row[45]);
                        renderable.character_surface_fallback = decode(row[46]);
                        renderable.character_texture_limit = static_cast<std::uint32_t>(
                            std::max(0.0F, number(row, 47)));
                    }
                    if (row.size() >= 49)
                        renderable.minimum_draw_distance = std::max(0.0F, number(row, 48));
                }
                if (row.size()>=52) {
                    auto channel=[&](std::size_t i){return float(MaterialAnimation::scalar(row[i],0.,10000.));};
                    renderable.emissive_radiance={channel(49),channel(50),channel(51)};
                }
            } else if (type=="LAYER_SHADER_V1" || type=="LAYER_KERNEL_V1") {
                if(row.size()!=5 || (row[2]!="0" && row[2]!="1") || (row[3]!="0" && row[3]!="1"))
                    throw std::runtime_error("Malformed material shader record.");
                auto& layer=last_layer(world_.renderables.at(world_.find_entity(decode(row[1]))));
                const auto& hex=row[4];
                if(layer.custom_shader || hex.size()<64 || hex.size()>2097152 ||
                   hex.size()%2 || !hex.starts_with("44584243"))
                    throw std::runtime_error("Invalid or repeated material shader binary.");
                auto binary=std::make_shared<std::string>(hex.size()/2,'\0');
                for (std::size_t i=0;i<hex.size();i+=2) {
                    unsigned byte{};
                    const auto* pair=hex.data()+i;
                    const auto result=std::from_chars(pair,pair+2,byte,16);
                    if(result.ec!=std::errc{} || result.ptr!=pair+2)
                        throw std::runtime_error("Invalid material shader byte.");
                    (*binary)[i/2]=static_cast<char>(byte);
                }
                layer.custom_shader=std::move(binary);
                layer.custom_animated=row[2]=="1";
                layer.custom_volume=row[3]=="1";
                layer.compiled_mask=type=="LAYER_KERNEL_V1";
                layer_programs.push_back({layer.custom_shader,layer.custom_animated,layer.custom_volume,layer.compiled_mask});
            } else if (type=="LAYER_SHADER_REF_V1") {
                if(row.size()!=3) throw std::runtime_error("Malformed shader reference.");
                auto& layer=last_layer(world_.renderables.at(world_.find_entity(decode(row[1]))));
                std::size_t index{};
                const auto* end=row[2].data()+row[2].size();
                const auto parsed=std::from_chars(row[2].data(),end,index);
                if(layer.custom_shader || parsed.ec!=std::errc{} || parsed.ptr!=end || index>=layer_programs.size())
                    throw std::runtime_error("Unknown or repeated shader reference.");
                const auto& program=layer_programs[index];
                layer.custom_shader=program.bytes;
                layer.custom_animated=program.animated;
                layer.custom_volume=program.volume;
                layer.compiled_mask=program.compiled_mask;
            } else if ((type=="LAYER_MASK_KEYS_V1" || type=="LAYER_MASK_KEYS_V2") && row.size()>=8) {
                auto& layer=last_layer(world_.renderables.at(world_.find_entity(decode(row[1]))));
                if (layer.field_side) throw std::runtime_error("Mask inputs must precede the field source.");
                if (!layer.mask_motion) layer.mask_motion=std::make_shared<MaterialAnimation>();
                layer.mask_motion->add(row,layer.material,true);
                sample_mask_inputs(layer.mask,*layer.mask_motion,0.);
            } else if (type=="LAYER_STATE_V1" && row.size()>=2) {
                auto& owner=world_.renderables.at(world_.find_entity(decode(row[1])));
                read_field(last_layer(owner),row);
            } else if (type.starts_with("SURFACE_V") || type.starts_with("LAYER_SURFACE_V")) {
                if (type!="SURFACE_V1" && type!="SURFACE_V2" && type!="LAYER_SURFACE_V1" && type!="LAYER_SURFACE_V2")
                    throw std::runtime_error("Unsupported surface detail version: "+type);
                const auto detail=read_surface_detail(row);
                const auto name=decode(row[1]);
                const auto item=world_.renderables.find(world_.find_entity(name));
                if(item==world_.renderables.end()) throw std::runtime_error(type+" requires an earlier RENDER: "+name);
                auto& target=type.starts_with("LAYER_") ? last_layer(item->second).material : item->second;
                if(target.surface_detail) throw std::runtime_error("Duplicate "+type+": "+name);
                target.surface_detail=detail;
            } else if (type.starts_with("MATERIAL_KEYS_V") || type.starts_with("LAYER_MATERIAL_KEYS_V")) {
                if ((type!="MATERIAL_KEYS_V1" && type!="LAYER_MATERIAL_KEYS_V1" &&
                     type!="MATERIAL_KEYS_V2" && type!="LAYER_MATERIAL_KEYS_V2") || row.size()<8)
                    throw std::runtime_error("Unsupported material key record.");
                const auto id=world_.find_entity(decode(row[1]));
                auto item=world_.renderables.find(id);
                if(item==world_.renderables.end()) throw std::runtime_error("Material keys require an earlier RENDER.");
                auto* layer=type.starts_with("LAYER_") ? &last_layer(item->second) : nullptr;
                auto& target=layer ? layer->material : item->second;
                auto& clip=layer ? layer->motion : world_.material_animations[id];
                if (!clip) clip=std::make_shared<MaterialAnimation>();
                clip->add(row,target);
                clip->apply(target,0.);
            } else if (type.starts_with("LAYER_")) {
                throw std::runtime_error("Unsupported material layer record: "+type);
            } else if (type == "GROOMSIM" && row.size() >= 9) {
                const auto name = decode(row[1]);
                const auto id = world_.find_entity(name);
                if (id == 0U || !world_.renderables.contains(id))
                    throw std::runtime_error("Groom simulation needs a renderable entity: " + name);
                GroomSimulation simulation;
                simulation.solver = decode(row[2]);
                simulation.bend_stiffness = std::clamp(number(row, 3, 0.12F), 0.0F, 1.0F);
                simulation.damping = std::clamp(number(row, 4, 0.12F), 0.0F, 1.0F);
                simulation.gravity_scale = std::clamp(number(row, 5, 0.12F), 0.0F, 2.0F);
                simulation.maximum_displacement = std::clamp(number(row, 6, 0.18F), 0.001F, 2.0F);
                simulation.collision_radius = std::clamp(number(row, 7, 0.08F), 0.0F, 1.0F);
                simulation.enabled = flag(row, 8, true);
                if (row.size() >= 12) simulation.representative_tip = {
                    real_number(row, 9), real_number(row, 10), real_number(row, 11),
                };
                if (simulation.solver != "angular_spring" && simulation.solver != "position_based")
                    throw std::runtime_error("unsupported Groom simulation solver: " + simulation.solver);
                if (!world_.groom_simulations.emplace(id, std::move(simulation)).second)
                    throw std::runtime_error("duplicate Groom simulation: " + name);
            } else if (type == "GROOMCOLLIDER" && row.size() == 7) {
                const auto name = decode(row[1]);
                const auto id = world_.find_entity(name);
                const auto simulation = world_.groom_simulations.find(id);
                if (id == 0U || simulation == world_.groom_simulations.end()
                    || simulation->second.collision_spheres.size() >= 16U)
                    throw std::runtime_error("invalid Groom collision sphere: " + name);
                GroomCollisionSphere sphere;
                sphere.joint_id = decode(row[2]);
                sphere.local_center = {
                    real_number(row, 3), real_number(row, 4), real_number(row, 5),
                };
                sphere.radius = real_number(row, 6, 0.08);
                if (sphere.radius < 0.001 || sphere.radius > 2.0)
                    throw std::runtime_error("invalid Groom collision radius: " + name);
                simulation->second.collision_spheres.push_back(std::move(sphere));
            } else if (type == "GROOMSDF" && row.size() == 13) {
                const auto name = decode(row[1]);
                const auto id = world_.find_entity(name);
                const auto simulation = world_.groom_simulations.find(id);
                if (id == 0U || simulation == world_.groom_simulations.end()
                    || simulation->second.collision_sdfs.size() >= 4U)
                    throw std::runtime_error("invalid Groom collision SDF: " + name);
                GroomCollisionSdf sdf;
                sdf.joint_id = decode(row[2]);
                sdf.local_center = {
                    real_number(row, 4), real_number(row, 5), real_number(row, 6),
                };
                sdf.half_extents = {
                    real_number(row, 7), real_number(row, 8), real_number(row, 9),
                };
                const std::array<double, 3> parsed_extents{
                    sdf.half_extents.x, sdf.half_extents.y, sdf.half_extents.z,
                };
                const std::array<double, 3> parsed_center{
                    sdf.local_center.x, sdf.local_center.y, sdf.local_center.z,
                };
                for (std::size_t axis = 0; axis < 3U; ++axis) {
                    const double parsed = real_number(row, 10U + axis);
                    if (!std::isfinite(parsed) || !std::isfinite(parsed_center[axis])
                        || !std::isfinite(parsed_extents[axis])
                        || parsed < 2.0 || parsed > 32.0 || std::floor(parsed) != parsed
                        || parsed_extents[axis] < 0.001 || parsed_extents[axis] > 10.0)
                        throw std::runtime_error("invalid Groom collision SDF dimensions: " + name);
                    sdf.dimensions[axis] = static_cast<std::uint32_t>(parsed);
                }
                const std::size_t sample_count = static_cast<std::size_t>(sdf.dimensions[0])
                    * static_cast<std::size_t>(sdf.dimensions[1])
                    * static_cast<std::size_t>(sdf.dimensions[2]);
                if (sample_count > 32768U)
                    throw std::runtime_error("Groom collision SDF exceeds sample budget: " + name);
                std::filesystem::path source = path_from_utf8(decode(row[3]));
                if (source.is_relative()) {
                    const auto manifest_relative = path.parent_path() / source;
                    const auto package_relative = path.parent_path().parent_path() / source;
                    std::error_code manifest_error;
                    source = std::filesystem::exists(manifest_relative, manifest_error)
                        ? manifest_relative : package_relative;
                }
                source = std::filesystem::absolute(source).lexically_normal();
                const auto cache_key = path_utf8(source) + "#" + std::to_string(sample_count);
                const auto cached = groom_sdf_cache.find(cache_key);
                if (cached != groom_sdf_cache.end()) {
                    sdf.distances = cached->second;
                } else {
                    std::error_code size_error;
                    const auto byte_count = std::filesystem::file_size(source, size_error);
                    if (size_error || byte_count != sample_count * sizeof(float))
                        throw std::runtime_error("invalid Groom collision SDF payload: " + path_utf8(source));
                    std::ifstream sdf_stream(source, std::ios::binary);
                    auto samples = std::make_shared<std::vector<float>>(sample_count);
                    if (!sdf_stream.read(reinterpret_cast<char*>(samples->data()),
                                         static_cast<std::streamsize>(byte_count)))
                        throw std::runtime_error("could not read Groom collision SDF: " + path_utf8(source));
                    for (const float distance : *samples) {
                        if (!std::isfinite(distance) || std::abs(distance) > 10.0F)
                            throw std::runtime_error("invalid Groom collision SDF sample: " + path_utf8(source));
                    }
                    sdf.distances = samples;
                    groom_sdf_cache.emplace(cache_key, std::move(samples));
                }
                simulation->second.collision_sdfs.push_back(std::move(sdf));
            } else if (type == "RIGID" && row.size() >= 8) {
                const auto id = world_.create_entity(decode(row[1]));
                RigidBody body;
                body.velocity = {real_number(row, 2), real_number(row, 3), real_number(row, 4)};
                body.mass = real_number(row, 5, 1.0);
                body.restitution = number(row, 6, 0.2F);
                body.dynamic = flag(row, 7, true);
                world_.rigid_bodies[id] = body;
                if (row.size() >= 16) {
                    auto& extended_body = world_.rigid_bodies[id];
                    extended_body.angular_velocity = {real_number(row, 8), real_number(row, 9), real_number(row, 10)};
                    extended_body.linear_damping = number(row, 11, 0.01F);
                    extended_body.angular_damping = number(row, 12, 0.05F);
                    extended_body.gravity_scale = number(row, 13, 1.0F);
                    extended_body.kinematic = flag(row, 14);
                    extended_body.continuous_collision = flag(row, 15);
                }
                if (row.size() >= 21) {
                    auto& extended_body = world_.rigid_bodies[id];
                    extended_body.inertia_diagonal = {
                        std::max(1.0e-9, real_number(row, 16, 1.0)),
                        std::max(1.0e-9, real_number(row, 17, 1.0)),
                        std::max(1.0e-9, real_number(row, 18, 1.0)),
                    };
                    extended_body.allow_sleep = flag(row, 19, true);
                    extended_body.sleeping = flag(row, 20);
                }
            } else if (type == "VEHICLERIG" || type == "VEHICLEWHEEL" ||
                       type == "VEHICLELINKAGE" || type == "VEHICLEDRIVE" || type == "VEHICLELINK" ||
                       type == "VEHICLEABS" || type == "VEHICLETCS" || type == "VEHICLESPLIT" || type == "VEHICLELOCKS") {
                const bool chassis = type == "VEHICLERIG";
                const std::size_t fields = chassis ? 12U : type == "VEHICLELINKAGE" ? (row.size() == 11 ? 11U : 14U) :
                                           type == "VEHICLEDRIVE" ? std::max<std::size_t>(23, row.size()) :
                                           (type == "VEHICLEABS" || type == "VEHICLETCS") ? 7U :
                                           type == "VEHICLELOCKS" ? std::max<std::size_t>(8, row.size()) :
                                           type == "VEHICLESPLIT" ? std::max<std::size_t>(6, row.size()) :
                                           type == "VEHICLELINK" ? 5U : row.size() == 21 ? 21U : row.size() == 18 ? 18U : 17U;
                if (row.size() != fields || (chassis && row[2] != "1"))
                    throw std::runtime_error("Invalid " + type + " record or unsupported rig version");
                const auto name = decode(row[1]);
                const auto id = world_.find_entity(name);
                if (!id || !world_.rigid_bodies.contains(id))
                    throw std::runtime_error("Vehicle record references missing rigid body: " + name);
                const auto scalar = [&](std::size_t column) {
                    std::size_t consumed = 0;
                    const double value = std::stod(row[column], &consumed);
                    if (consumed != row[column].size() || !std::isfinite(value))
                        throw std::runtime_error("Invalid number in " + type + " for " + name);
                    return value;
                };
                if (chassis) {
                    auto [entry, inserted] = world_.vehicle_rigs.try_emplace(id);
                    if (!inserted) throw std::runtime_error("Duplicate vehicle rig: " + name);
                    auto& rig = entry->second;
                    rig.mass = scalar(3);
                    rig.maximum_steer_angle = scalar(4);
                    rig.engine_force = scalar(5);
                    rig.rolling_resistance = scalar(6);
                    rig.aerodynamic_drag = scalar(7);
                    rig.anti_roll_stiffness = scalar(8);
                    rig.center_of_mass_offset = {scalar(9), scalar(10), scalar(11)};
                } else if (!world_.vehicle_rigs.contains(id)) {
                    throw std::runtime_error("Vehicle assembly requires a preceding rig: " + name);
                } else if (type == "VEHICLEABS") {
                    auto& rig = world_.vehicle_rigs.at(id);
                    if (rig.abs) throw std::runtime_error("Duplicate vehicle ABS: " + name);
                    rig.abs = AbsSettings{scalar(2), scalar(3), scalar(4), scalar(5), scalar(6)};
                } else if (type == "VEHICLETCS") {
                    auto& rig = world_.vehicle_rigs.at(id);
                    if (rig.traction_control) throw std::runtime_error("Duplicate vehicle traction control: " + name);
                    rig.traction_control = TractionControlSettings{scalar(2), scalar(3), scalar(4), scalar(5), scalar(6)};
                } else if (type == "VEHICLESPLIT" || type == "VEHICLELOCKS") {
                    auto& rig = world_.vehicle_rigs.at(id);
                    const bool has_locks = type == "VEHICLELOCKS";
                    const auto locked = [&](std::size_t i) {
                        if (row[i] != "0" && row[i] != "1") throw std::runtime_error("Invalid lock flag: " + name);
                        return row[i] == "1";
                    };
                    const std::size_t stride = has_locks ? 4 : 3;
                    if (rig.torque_split || row.size() % stride)
                        throw std::runtime_error("Duplicate or invalid differential layout: " + name);
                    auto& split = rig.torque_split.emplace();
                    split.center_lock = scalar(2);
                    split.center_locked = has_locks && locked(3);
                    for (std::size_t i = stride; i < row.size(); i += stride)
                        split.axles.push_back({decode(row[i]), scalar(i + 1), scalar(i + 2), has_locks && locked(i + 3)});
                } else if (type == "VEHICLEDRIVE") {
                    auto& rig = world_.vehicle_rigs.at(id);
                    if (rig.drivetrain) throw std::runtime_error("Duplicate vehicle drivetrain: " + name);
                    DrivetrainSettings drive{scalar(2), scalar(3), scalar(4), scalar(5), scalar(6),
                        scalar(7), scalar(8), scalar(9), scalar(10), scalar(11), scalar(12), scalar(13),
                        scalar(14), scalar(15), {}, {}};
                    const double ratios = scalar(16);
                    if (ratios < 1. || ratios > row.size() - 22 || std::floor(ratios) != ratios)
                        throw std::runtime_error("Invalid forward gear count: " + name);
                    const auto end = 17 + static_cast<std::size_t>(ratios);
                    for (std::size_t i = 17; i < end; ++i) drive.forward_gears.push_back(scalar(i));
                    if (2. * scalar(end) != row.size() - end - 1 || (row.size() - end - 1) % 2)
                        throw std::runtime_error("Invalid torque curve count: " + name);
                    for (std::size_t i = end + 1; i < row.size(); i += 2)
                        drive.torque_curve.emplace_back(scalar(i), scalar(i + 1));
                    drivetrain::validate(drive);
                    rig.drivetrain = std::move(drive);
                } else if (type == "VEHICLELINKAGE") {
                    auto& rig = world_.vehicle_rigs.at(id);
                    if (rig.linkage) throw std::runtime_error("Duplicate vehicle linkage: " + name);
                    rig.linkage = VehicleLinkage{scalar(2), scalar(3), scalar(4), scalar(5), scalar(6),
                                                 scalar(7), scalar(8), scalar(9), scalar(10)};
                    if (row.size() == 14) {
                        rig.linkage->upper_arm_length = scalar(11);
                        rig.linkage->static_camber = scalar(12);
                        rig.linkage->caster = scalar(13);
                        if (rig.linkage->upper_arm_length <= 0.)
                            throw std::runtime_error("Invalid upper control arm length: " + name);
                    }
                } else if (type == "VEHICLELINK") {
                    vehicle::add_link(world_.vehicle_rigs.at(id), decode(row[2]), row[3], decode(row[4]));
                } else {
                    for (auto index : {11, 12})
                        if (row[index] != "0" && row[index] != "1")
                            throw std::runtime_error("Invalid wheel steering or drive flag: " + name);
                    auto& wheel = world_.vehicle_rigs.at(id).wheels.emplace_back();
                    wheel.wheel_id = decode(row[2]);
                    wheel.mount_position = {scalar(3), scalar(4), scalar(5)};
                    wheel.radius = scalar(6);
                    wheel.suspension_rest_length = scalar(7);
                    wheel.suspension_travel = scalar(8);
                    wheel.spring_stiffness = scalar(9);
                    wheel.spring_damping = scalar(10);
                    wheel.steerable = flag(row, 11);
                    wheel.driven = flag(row, 12);
                    wheel.brake_torque = scalar(13);
                    wheel.axle = decode(row[14]);
                    wheel.collision_mask = decode(row[15]);
                    wheel.mesh_binding = decode(row[16]);
                    wheel.radial_stiffness = row.size() >= 18 ? scalar(17) : 0.;
                    if (row.size() == 21) {
                        wheel.tire_width = scalar(18);
                        wheel.pressure_kpa = scalar(19);
                        wheel.reference_pressure_kpa = scalar(20);
                        if (wheel.tire_width <= 0. || wheel.radial_stiffness <= 0. ||
                            wheel.pressure_kpa < 1. || wheel.pressure_kpa > 3000. ||
                            wheel.reference_pressure_kpa < 1. || wheel.reference_pressure_kpa > 3000.)
                            throw std::runtime_error("Invalid pressure tire dimensions or inflation: " + name);
                    }
                    if (wheel.radial_stiffness < 0.) throw std::runtime_error("Invalid tire stiffness: " + name);
                    wheel.force_radius = wheel.radius;
                }
            } else if (type == "SHUTTLE") {
                if (row.size()!=7) throw std::runtime_error("Expected shuttle offset, travel and dwell");
                auto& body = world_.rigid_bodies.at(world_.create_entity(decode(row[1])));
                if (body.shuttle) throw std::runtime_error("Duplicate shuttle");
                body.shuttle = ShuttleMotion{{real_number(row,2),real_number(row,3),real_number(row,4)},
                                             real_number(row,5),real_number(row,6)};
            } else if (type == "FRACTUREPIECE") {
                auto decoded = row;
                for (auto& field : decoded) field = decode(field);
                fracture::add_piece(world_, decoded);
            } else if (type == "GROUNDRESPONSE") {
                if (row.size() != 11) throw std::runtime_error("Expected ground response profile and eight values");
                const auto id = world_.find_entity(decode(row[1]));
                static const std::map<std::string, GroundKind> kinds{
                    {"mud", GroundKind::mud}, {"dirt", GroundKind::dirt}, {"snow", GroundKind::snow},
                    {"ice", GroundKind::ice}, {"wet_paint", GroundKind::wet_paint}, {"sand", GroundKind::sand}};
                const auto kind = kinds.find(row[2]);
                if (!id || kind == kinds.end() || world_.ground_surfaces.contains(id))
                    throw std::runtime_error("Unknown or duplicate ground response for " + decode(row[1]));
                const auto value = [&](std::size_t i, double lo, double hi) {
                    std::size_t end = 0;
                    const double x = std::stod(row[i], &end);
                    if (end != row[i].size() || !std::isfinite(x) || x < lo || x > hi)
                        throw std::runtime_error("Invalid ground response for " + decode(row[1]));
                    return x;
                };
                world_.ground_surfaces[id] = {kind->second, value(3, .01, 2.), value(4, 0., .15),
                    value(5, 0., 1.), value(6, .1, 600.), value(7, 0., 50.),
                    {value(8, 0., 1.), value(9, 0., 1.), value(10, 0., 1.)}};
            } else if (type == "COLLIDER" && row.size() >= 6) {
                const auto id = world_.create_entity(decode(row[1]));
                Collider parsed_collider;
                parsed_collider.half_extents = {
                    real_number(row, 2, 0.5), real_number(row, 3, 0.5),
                    real_number(row, 4, 0.5),
                };
                parsed_collider.trigger = flag(row, 5);
                world_.colliders[id] = std::move(parsed_collider);
                if (row.size() >= 13) {
                    auto& collider = world_.colliders[id];
                    const auto shape = decode(row[6]);
                    collider.shape = shape == "sphere" ? ColliderShape::sphere : shape == "capsule" ? ColliderShape::capsule :
                        shape == "convex_hull" ? ColliderShape::convex_hull : shape == "triangle_mesh" ? ColliderShape::triangle_mesh :
                        shape == "compound" ? ColliderShape::compound : ColliderShape::box;
                    collider.radius = std::max(0.0, real_number(row, 7, 0.5));
                    collider.half_height = std::max(0.0, real_number(row, 8, 0.5));
                    collider.layer = static_cast<std::uint32_t>(std::stoull(row[9]));
                    collider.mask = static_cast<std::uint32_t>(std::stoull(row[10]));
                    collider.friction = std::clamp(number(row, 11, 0.5F), 0.0F, 1.0F);
                    collider.restitution = std::clamp(number(row, 12, 0.2F), 0.0F, 1.0F);
                    collider.world_up = row.size()>=15 && flag(row,14);
                    if(row.size()>=18)collider.center_offset={real_number(row,15),real_number(row,16),real_number(row,17)};
                    if (collider.shape == ColliderShape::sphere) collider.half_extents = {collider.radius, collider.radius, collider.radius};
                    if (collider.shape == ColliderShape::capsule) collider.half_extents = {collider.radius, collider.radius + collider.half_height, collider.radius};
                    if (row.size() >= 14 && !row[13].empty()) {
                        collider.collision_asset = row[13];
                        const auto asset = world_.assets.find(collider.collision_asset);
                        if (asset == world_.assets.end()) {
                            std::string available;
                            for (const auto& [asset_id, unused] : world_.assets) {
                                static_cast<void>(unused);
                                available += (available.empty() ? "" : ", ") + asset_id;
                            }
                            throw std::runtime_error("collider references an unknown collision asset: " + collider.collision_asset + "; available: " + available);
                        }
                        if (asset->second.type != "collision")
                            throw std::runtime_error("collider asset is not collision data: " + collider.collision_asset + " (" + asset->second.type + ")");
                        collider.cooked = load_cooked_collision_asset(asset->second.source);
                        collider.shape = collider.cooked->shape;
                        collider.half_extents = {
                            (collider.cooked->bounds_max.x - collider.cooked->bounds_min.x) * 0.5,
                            (collider.cooked->bounds_max.y - collider.cooked->bounds_min.y) * 0.5,
                            (collider.cooked->bounds_max.z - collider.cooked->bounds_min.z) * 0.5,
                        };
                    }
                    if (row.size()>18) {
                        if ((row.size()!=24 && row.size()!=25) || !collider.cooked || collider.shape!=ColliderShape::triangle_mesh ||
                            collider.trigger || vector_length(collider.center_offset)>0.0)
                            throw std::runtime_error("Terrain waves require a cooked, centered, non-trigger triangle mesh.");
                        TerrainWave wave{real_number(row,18),real_number(row,19),real_number(row,20),
                                         real_number(row,21),real_number(row,22),real_number(row,23),collider.cooked};
                        const double length=std::hypot(wave.direction_x,wave.direction_z);
                        if (wave.amplitude<=0 || wave.wavelength<=0 || wave.period<=0 ||
                            !std::isfinite(length) || length<=0)
                            throw std::runtime_error("Terrain waves require positive amplitude, wavelength and period and a direction.");
                        wave.surface_grid=row.size()==25 && flag(row,24);
                        if (wave.surface_grid &&
                            (wave.rest->bounds_max.x<=wave.rest->bounds_min.x ||
                             wave.rest->bounds_max.z<=wave.rest->bounds_min.z))
                            throw std::runtime_error("Wave grids need positive local width and depth.");
                        wave.direction_x/=length;
                        wave.direction_z/=length;
                        collider.terrain_wave=std::make_shared<TerrainWave>(std::move(wave));
                    }
                }
            } else if (type == "WATER_V1") {
                if (row.size()!=9) throw std::runtime_error("WATER_V1 needs a wave sheet and seven water controls.");
                const auto id=world_.find_entity(decode(row[1]));
                auto entry=world_.colliders.find(id);
                if (entry==world_.colliders.end() || !entry->second.terrain_wave || entry->second.water)
                    throw std::runtime_error("Water needs one preceding wave collider on "+decode(row[1]));
                auto value=[&](std::size_t i,double low,double high){
                    const auto& text=row[i];
                    double v{};
                    const auto end=text.data()+text.size();
                    const auto parsed=std::from_chars(text.data(),end,v);
                    if (parsed.ec!=std::errc{} || parsed.ptr!=end || !(v>=low && v<=high))
                        throw std::runtime_error("Invalid water control on "+decode(row[1]));
                    return v;
                };
                entry->second.water=std::make_shared<WaterSettings>(WaterSettings{
                    value(2,0,50000),value(3,0,1.e5),value(4,0,10),value(5,0,100),
                    value(6,-1000,1000),value(7,-1000,1000),value(8,0,1)});
            } else if (type == "MESHDEFORMERS") {
                if (row.size() < 7) throw std::runtime_error("Incomplete mesh deformer record.");
                deformers::attach(world_, world_.find_entity(decode(row[1])), row);
            } else if (type == "PHYSICSJOINT" && row.size() >= 26) {
                PhysicsJoint joint;
                joint.id = decode(row[1]);
                joint.type = physics_joint_type(row[2]);
                joint.first = world_.find_entity(decode(row[3]));
                joint.second = world_.find_entity(decode(row[4]));
                if (joint.id.empty() || joint.first == 0U || joint.second == 0U || joint.first == joint.second)
                    throw std::runtime_error("physics joint references invalid entities: " + joint.id);
                joint.first_anchor = {real_number(row, 5), real_number(row, 6), real_number(row, 7)};
                joint.second_anchor = {real_number(row, 8), real_number(row, 9), real_number(row, 10)};
                joint.axis = normalize({real_number(row, 11, 1.0), real_number(row, 12), real_number(row, 13)}, {1.0, 0.0, 0.0});
                joint.minimum_limit = real_number(row, 14);
                joint.maximum_limit = real_number(row, 15);
                joint.stiffness = std::clamp(real_number(row, 16, 1.0), 0.0, 1.0);
                joint.damping = std::max(0.0, real_number(row, 17, 0.1));
                joint.motor_target_velocity = real_number(row, 18);
                joint.motor_maximum_force = std::max(0.0, real_number(row, 19));
                joint.break_force = std::max(0.0, real_number(row, 20));
                joint.break_torque = std::max(0.0, real_number(row, 21));
                joint.limits_enabled = flag(row, 22);
                joint.motor_enabled = flag(row, 23);
                joint.collision_enabled = flag(row, 24);
                joint.enabled = flag(row, 25, true);
                const auto& first_transform = world_.transforms.at(joint.first);
                const auto& second_transform = world_.transforms.at(joint.second);
                joint.rest_distance = vector_length(subtract(
                    add(second_transform.position, rotate_local_vector(joint.second_anchor, second_transform.rotation)),
                    add(first_transform.position, rotate_local_vector(joint.first_anchor, first_transform.rotation))));
                joint.rest_rotation = {
                    static_cast<double>(second_transform.rotation.x - first_transform.rotation.x),
                    static_cast<double>(second_transform.rotation.y - first_transform.rotation.y),
                    static_cast<double>(second_transform.rotation.z - first_transform.rotation.z),
                };
                const Quaternion first_orientation = euler_quaternion(first_transform.rotation);
                const Quaternion second_orientation = euler_quaternion(second_transform.rotation);
                const Quaternion rest_orientation = normalized_quaternion(
                    multiply_quaternion(conjugate_quaternion(first_orientation), second_orientation));
                joint.rest_orientation = {rest_orientation.x, rest_orientation.y, rest_orientation.z, rest_orientation.w};
                if (world_.physics_joints.contains(joint.id)) throw std::runtime_error("duplicate physics joint: " + joint.id);
                world_.physics_joints[joint.id] = std::move(joint);
            } else if (type == "JOINT6DOF" && row.size() >= 38) {
                const std::string joint_id = decode(row[1]);
                auto found = world_.physics_joints.find(joint_id);
                if (found == world_.physics_joints.end() || found->second.type != PhysicsJointType::six_dof)
                    throw std::runtime_error("six-DOF settings reference an unknown six-DOF joint: " + joint_id);
                const auto vector_at = [&row](std::size_t index) {
                    return WorldVector3{real_number(row, index), real_number(row, index + 1), real_number(row, index + 2)};
                };
                auto& joint = found->second;
                joint.linear_lower_limit = vector_at(2); joint.linear_upper_limit = vector_at(5);
                joint.angular_lower_limit = vector_at(8); joint.angular_upper_limit = vector_at(11);
                joint.linear_spring_stiffness = vector_at(14); joint.linear_spring_damping = vector_at(17);
                joint.angular_spring_stiffness = vector_at(20); joint.angular_spring_damping = vector_at(23);
                joint.linear_drive_velocity = vector_at(26); joint.angular_drive_velocity = vector_at(29);
                joint.linear_drive_maximum_force = vector_at(32); joint.angular_drive_maximum_force = vector_at(35);
                joint.extended_six_dof = true;
            } else if (type == "PARTICLE" && row.size() >= 10) {
                const auto id = world_.create_entity(decode(row[1]));
                world_.particles[id] = ParticlePhysics{
                    real_number(row, 2, 1.0e-9), real_number(row, 3), real_number(row, 4),
                    real_number(row, 5, 1.0e-9), real_number(row, 6, 1000.0),
                    real_number(row, 7, 0.001), real_number(row, 8, 2000.0), flag(row, 9, true),
                };
            } else if (type == "CAMERA" && row.size() >= 6) {
                const auto id = world_.create_entity(decode(row[1]));
                world_.cameras[id] = Camera{number(row, 2, 55.0F), number(row, 3, 0.05F), number(row, 4, 5000.0F), flag(row, 5, true)};
                if (row.size() >= 9) world_.cameras[id].look_at = {real_number(row, 6), real_number(row, 7, 1.0), real_number(row, 8)};
            } else if (type == "LIGHT" && (row.size() == 11 || row.size() == 16)) {
                const auto id = world_.create_entity(decode(row[1]));
                DirectionalLight light;
                light.direction = {number(row, 2), number(row, 3), number(row, 4)};
                light.color = {
                    number(row, 5, 1.0F), number(row, 6, 1.0F), number(row, 7, 1.0F),
                };
                light.intensity = number(row, 8, 4.0F);
                light.casts_shadow = flag(row, 9, true);
                light.angular_radius_degrees = number(row, 10, 0.266F);
                if (row.size() == 16) {
                    if (row[11] == "point") light.type = LightType::point;
                    else if (row[11] == "spot") light.type = LightType::spot;
                    else if (row[11] != "directional")
                        throw std::runtime_error("invalid light type: " + row[11]);
                    light.range = number(row, 12, 10.0F);
                    light.inner_cone_degrees = number(row, 13, 24.0F);
                    light.outer_cone_degrees = number(row, 14, 36.0F);
                    light.enabled = flag(row, 15, true);
                }
                if (light.intensity < 0.0F || light.intensity > 100000.0F ||
                    light.range < 0.01F || light.range > 100000.0F ||
                    light.inner_cone_degrees < 0.0F ||
                    light.inner_cone_degrees > light.outer_cone_degrees ||
                    light.outer_cone_degrees > 179.0F ||
                    ((light.type == LightType::directional || light.type == LightType::spot) &&
                     std::hypot(light.direction.x, light.direction.y, light.direction.z) < 1.0e-6F))
                    throw std::runtime_error("invalid light settings: " + decode(row[1]));
                world_.lights[id] = light;
            } else if (type == "ATTACH" && row.size() == 10) {
                const auto child_name = decode(row[1]);
                const auto parent_name = decode(row[2]);
                const auto child = world_.find_entity(child_name);
                const auto parent = world_.find_entity(parent_name);
                if (child == 0U || parent == 0U || child == parent ||
                    !world_.transforms.contains(child) || !world_.transforms.contains(parent))
                    throw std::runtime_error("invalid runtime attachment: " + child_name);
                EntityAttachment attachment;
                attachment.parent = parent;
                attachment.local_position = {
                    real_number(row, 3), real_number(row, 4), real_number(row, 5),
                };
                attachment.local_rotation = {
                    number(row, 6), number(row, 7), number(row, 8),
                };
                attachment.inherit_rotation = flag(row, 9, true);
                if (!world_.attachments.emplace(child, attachment).second)
                    throw std::runtime_error("duplicate runtime attachment: " + child_name);
            } else if (type == "PROBE" && row.size() >= 8) {
                const auto id = world_.create_entity(decode(row[1]));
                world_.reflection_probes[id] = ReflectionProbe{
                    row[2],
                    {number(row, 3, 5.0F), number(row, 4, 5.0F), number(row, 5, 5.0F)},
                    number(row, 6, 1.0F), static_cast<int>(number(row, 7)),
                };
            } else if (type == "HUD" && row.size() >= 2) {
                world_.hud_text = decode(row[1]);
            } else if (type == "UICANVAS" && row.size() >= 3) {
                world_.ui_canvas_width = std::max(1.0F, number(row, 1, 1920.0F));
                world_.ui_canvas_height = std::max(1.0F, number(row, 2, 1080.0F));
            } else if (type == "UISAFEAREA" && row.size() >= 5) {
                world_.ui_safe_left = std::max(0.0F, number(row, 1));
                world_.ui_safe_top = std::max(0.0F, number(row, 2));
                world_.ui_safe_right = std::max(0.0F, number(row, 3));
                world_.ui_safe_bottom = std::max(0.0F, number(row, 4));
            } else if (type == "UIWIDGET" && row.size() >= 10) {
                if (row.size() > 11 && row.size() < 20)
                    throw std::invalid_argument("Incomplete responsive UI widget: " + decode(row[1]));
                world_.ui_widgets.emplace_back();
                auto& widget = world_.ui_widgets.back();
                widget.id = decode(row[1]); widget.type = decode(row[2]);
                widget.x = number(row, 3); widget.y = number(row, 4);
                widget.width = number(row, 5); widget.height = number(row, 6);
                widget.text = decode(row[7]); widget.accessible_name = decode(row[8]);
                widget.on_activate = decode(row[9]);
                if (row.size() >= 11) widget.image_asset_id = decode(row[10]);
                if (row.size() >= 20) {
                    widget.parent_id = decode(row[11]);
                    widget.anchor_x = number(row, 12); widget.anchor_y = number(row, 13);
                    widget.pivot_x = number(row, 14); widget.pivot_y = number(row, 15);
                    widget.offset_x = number(row, 16); widget.offset_y = number(row, 17);
                    widget.layout_width = number(row, 18); widget.layout_height = number(row, 19);
                    if (row.size() >= 21) widget.min_viewport_width = std::max(0.0F, number(row, 20));
                    if (row.size() >= 25) {
                        widget.binding = decode(row[21]);
                        widget.binding_prefix = decode(row[22]);
                        widget.binding_suffix = decode(row[23]);
                        widget.binding_precision = std::clamp(static_cast<int>(number(row, 24)), 0, 6);
                        if (row.size() >= 27) {
                            widget.secondary_binding = decode(row[25]);
                            widget.binding_separator = decode(row[26]);
                        }
                        if (row.size() >= 28) widget.binding_value_format = decode(row[27]);
                    }
                    widget.responsive_layout = true;
                }
            } else if (type == "INPUTBIND" && row.size() >= 3) {
                const int key = static_cast<int>(number(row, 2));
                if ((key >= 32 && key <= 90) || key == 8 || key == 16 || key == 17 || key == 18)
                    world_.input_bindings[row[1]] = key;
            } else if (type == "GAMEPADBIND" && row.size() == 3) {
                if (!set_gamepad_binding(world_.gamepad_bindings, row[1], gamepad_button_mask(row[2]))) {
                    throw std::invalid_argument("Invalid gamepad binding: " + row[1] + "=" + row[2]);
                }
            } else if (type == "SCENEID" && row.size() == 2) {
                if (scene_id_seen) throw std::invalid_argument("Duplicate scene identity.");
                if (row[1].size() != 24 || !std::all_of(row[1].begin(), row[1].end(), [](unsigned char ch) {
                    return std::isxdigit(ch) != 0;
                })) throw std::invalid_argument("Invalid scene identity.");
                world_.scene_id = row[1];
                std::transform(world_.scene_id.begin(), world_.scene_id.end(), world_.scene_id.begin(),
                               [](unsigned char ch) { return static_cast<char>(std::tolower(ch)); });
                scene_id_seen = true;
            } else if (type == "SAVE" && row.size() >= 2) {
                world_.save_slot = decode(row[1]);
            } else if (type == "RENDERSETTINGS" && row.size() >= 6) {
                world_.render_settings = RenderSettings{
                    decode(row[1]), decode(row[2]), number(row, 3, 1.0F), number(row, 4, 1.0F), number(row, 5, 0.2F),
                    row.size() > 6 ? row[6] : "", number(row, 7, 1.0F), flag(row, 8),
                    number(row, 9, 0.5F), number(row, 10, 1.0F), number(row, 11, 16.6667F),
                    row.size() > 12 ? decode(row[12]) : "physically_based",
                    row.size() > 13 ? decode(row[13]) : "probe",
                    {number(row, 14, 0.08F), number(row, 15, 0.18F), number(row, 16, 0.42F)},
                    {number(row, 17, 0.025F), number(row, 18, 0.035F), number(row, 19, 0.045F)},
                    number(row, 20, 1.0F), number(row, 21, 4.0F), number(row, 22, 0.15F),
                    flag(row, 23), number(row, 24, 0.35F), number(row, 25, 12.0F),
                    static_cast<int>(number(row, 26, 8.0F)),
                    flag(row, 27, true), number(row, 28, 1.0F), number(row, 29, 1.0F),
                    number(row, 30, 4.0F),
                    std::max(1, static_cast<int>(number(row, 31, 1920.0F))),
                    std::max(1, static_cast<int>(number(row, 32, 1080.0F))),
                    row.size() > 33 ? decode(row[33]) : "linear",
                    flag(row, 34), flag(row, 35, true),
                    number(row, 36, 0.14F), number(row, 37, 1.05F),
                    number(row, 38, 1.05F), number(row, 39, 1.04F),
                    number(row, 40, 0.07F),
                    flag(row, 41, true), number(row, 42, 0.42F),
                    number(row, 43, 0.72F), number(row, 44, 1.35F),
                    number(row, 45, 0.018F),
                    {number(row, 46, 0.47F), number(row, 47, 0.50F), number(row, 48, 0.60F)},
                    row.size() > 49 ? decode(row[49]) : "classic",
                    static_cast<int>(number(row, 50, 0.0F)),
                    row.size() > 51 && row[51] == "ordered",
                    number(row, 52, 0.0F), flag(row, 53),
                    flag(row, 54), number(row, 55, 1.0F), number(row, 56, 0.0F),
                    flag(row, 57, true), number(row, 58, 0.0F), row.size() > 59 ? row[59] : "clear",
                    number(row, 60, 0.7F), number(row, 61, 1.5F), number(row, 62, 0.0F),
                    flag(row, 63), flag(row, 64),
                    flag(row, 65), number(row, 66, 0.0F), number(row, 67, 0.0F),
                };
                const auto& sky = world_.render_settings;
                const auto in_range=[](float v,float low,float high){return std::isfinite(v)&&v>=low&&v<=high;};
                if ((row.size()>65 && row.size()<68) || (row.size()>=68 && row[65]!="0" && row[65]!="1") ||
                    !in_range(sky.initial_snow_cover,0,1) || !in_range(sky.snow_accumulation_seconds,0,86400))
                    throw std::runtime_error("Invalid shelter or snow settings in RENDERSETTINGS.");
                if (row.size()==64 || (row.size()>=65 &&
                    ((row[63]!="0" && row[63]!="1") || (row[64]!="0" && row[64]!="1"))))
                    throw std::runtime_error("Invalid screen-space lighting flags in RENDERSETTINGS.");
                if ((row.size()>54 && row.size()<63) ||
                    (sky.weather!="clear" && sky.weather!="rain" && sky.weather!="mist" && sky.weather!="snow") ||
                    !in_range(sky.distance_fog,0,0.25F) || !in_range(sky.skybox_rotation,-360,360) ||
                    !in_range(sky.reflection_strength,0,4) || !in_range(sky.weather_intensity,0,1) ||
                    !in_range(sky.wind_speed,-12,12) || !in_range(sky.surface_wetness,0,1))
                    throw std::runtime_error("Invalid sky, weather or reflection settings in RENDERSETTINGS.");
            } else if (type == "SIMULATION" && row.size() >= 12) {
                world_.simulation_settings = SimulationSettings{
                    decode(row[1]), real_number(row, 2, 1.0), real_number(row, 3, 1.0),
                    {real_number(row, 4), real_number(row, 5, -9.80665), real_number(row, 6)},
                    real_number(row, 7, 1.0 / 120.0), static_cast<int>(real_number(row, 8, 8.0)),
                    real_number(row, 9, 10000.0), real_number(row, 10, 1.0), flag(row, 11, true),
                    real_number(row, 12, 293.15), real_number(row, 13, 0.001),
                    real_number(row, 14, 1.0), static_cast<std::uint64_t>(real_number(row, 15, 1.0)),
                    real_number(row, 16, 0.6),
                };
                if (row.size() >= 18) world_.simulation_settings.joint_solver_iterations =
                    std::clamp(static_cast<int>(real_number(row, 17, 12.0)), 1, 64);
                if (row.size() >= 21) {
                    world_.simulation_settings.sleep_linear_threshold = std::max(0.0, real_number(row, 18, 0.05));
                    world_.simulation_settings.sleep_angular_threshold = std::max(0.0, real_number(row, 19, 0.05));
                    world_.simulation_settings.sleep_delay_seconds = std::max(0.0, real_number(row, 20, 0.5));
                }
                if (row.size() >= 23) {
                    world_.simulation_settings.contact_solver_iterations =
                        std::clamp(static_cast<int>(real_number(row, 21, 4.0)), 1, 16);
                    world_.simulation_settings.shock_propagation_factor =
                        std::clamp(real_number(row, 22, 0.35), 0.0, 1.0);
                }
            } else if (type == "GRAPH_GUARDED" || (type == "GRAPH" && row.size() >= 7)) {
                if (row.size() < 7 || (row[1] != "begin" && row[1] != "tick" && row[1] != "interact") ||
                    (type == "GRAPH_GUARDED" && !supports_graph_guards))
                    throw std::runtime_error("invalid runtime graph row");
                GraphInstruction instruction;
                instruction.node_id = decode(row[2]);
                instruction.operation = row[3];
                instruction.source_file = decode(row[4]);
                instruction.source_line = std::stoi(row[5]);
                std::size_t index = 6;
                if (type == "GRAPH_GUARDED") {
                    std::size_t count_length = 0;
                    const auto count = std::stoul(row[index], &count_length);
                    if (count_length != row[index].size() || count == 0 || count > 8)
                        throw std::runtime_error("invalid guard count: " + instruction.node_id);
                    ++index;
                    if (row.size() <= index + count * 3)
                        throw std::runtime_error("invalid guard count: " + instruction.node_id);
                    for (std::size_t guard = 0; guard < count; ++guard) {
                        auto variable = decode(row[index++]);
                        auto comparison = row[index++];
                        std::size_t parsed = 0;
                        const auto value = std::stod(row[index], &parsed);
                        if (variable.empty() || parsed != row[index].size() || !std::isfinite(value) ||
                            (comparison != "eq" && comparison != "ne" && comparison != "lt" &&
                             comparison != "le" && comparison != "gt" && comparison != "ge"))
                            throw std::runtime_error("invalid graph guard: " + instruction.node_id);
                        ++index;
                        instruction.guards.push_back({std::move(variable), std::move(comparison), value});
                    }
                }
                for (; index < row.size(); ++index) {
                    instruction.arguments.push_back(decode(row[index]));
                }
                auto& phase = row[1] == "begin" ? world_.begin_play :
                              row[1] == "interact" ? world_.on_interact : world_.tick;
                phase.push_back(std::move(instruction));
            } else if(type=="SKELETON"&&row.size()>=3){Skeleton skeleton;skeleton.id=decode(row[1]);skeleton.declared_joint_count=static_cast<std::size_t>(std::stoull(row[2]));if(world_.skeletons.contains(skeleton.id))throw std::runtime_error("duplicate skeleton: "+skeleton.id);world_.skeletons.emplace(skeleton.id,std::move(skeleton));
            } else if(type=="JOINT"&&row.size()>=21){const std::string skeleton_id=decode(row[1]);auto found=world_.skeletons.find(skeleton_id);if(found==world_.skeletons.end())throw std::runtime_error("joint references unknown skeleton: "+skeleton_id);SkeletonJoint joint;joint.id=decode(row[2]);if(found->second.joint_indices.contains(joint.id))throw std::runtime_error("duplicate skeleton joint: "+joint.id);const std::string parent_id=decode(row[3]);joint.name=decode(row[4]);for(std::size_t index=0;index<16;++index)joint.rest_local[index]=real_number(row,5+index);joint.local=joint.rest_local;joint.world=joint.rest_local;if(!parent_id.empty()){const auto parent=found->second.joint_indices.find(parent_id);if(parent==found->second.joint_indices.end())throw std::runtime_error("joint parent must precede child: "+parent_id);joint.parent_index=static_cast<int>(parent->second);}found->second.joint_indices[joint.id]=found->second.joints.size();found->second.joints.push_back(std::move(joint));
            } else if(type=="FOOTMAP"){
                if (row.size() != 8) throw std::runtime_error("Foot mapping needs a skeleton and six joints");
                const auto id = decode(row[1]);
                const auto found = world_.skeletons.find(id);
                if (found == world_.skeletons.end()) throw std::runtime_error("Unknown foot mapping skeleton: " + id);
                auto& rig = found->second;
                if (rig.foot_lock_chains) throw std::runtime_error("Duplicate foot mapping: " + id);
                Skeleton::LegChains chains{};
                for (std::size_t i = 0; i < 6; ++i) {
                    const auto name = decode(row[i + 2]);
                    const auto joint = rig.joint_indices.find(name);
                    if (joint == rig.joint_indices.end()) throw std::runtime_error("Unknown foot mapping joint: " + name);
                    chains[i / 3][i % 3] = joint->second;
                }
                if (!rig.valid_leg_chains(chains))
                    throw std::runtime_error("Foot mapping needs two separate thigh-knee-ankle chains under one parent: " + id);
                rig.foot_lock_chains = chains;
            } else if(type=="ANIMATION"&&row.size()>=8){AnimationClip clip;clip.id=decode(row[1]);clip.name=decode(row[2]);clip.skeleton_id=decode(row[3]);clip.start_frame=real_number(row,4,1.0);clip.end_frame=real_number(row,5,clip.start_frame);clip.frame_rate=real_number(row,6,24.0);clip.looping=flag(row,7,true);clip.reference_speed=std::max(0.0,real_number(row,8,0.0));clip.direction_degrees=real_number(row,9,0.0);clip.stance_fraction=std::clamp(real_number(row,10,0.5),0.05,0.95);if(!world_.skeletons.contains(clip.skeleton_id))throw std::runtime_error("animation references unknown skeleton: "+clip.skeleton_id);if(preview_motion_.active_animation_id_.empty())preview_motion_.active_animation_id_=clip.id;world_.animation_clips[clip.id]=std::move(clip);
            } else if(type=="ANIMPOSE"&&row.size()>=5){
                const std::string clip_id=decode(row[1]);auto clip=world_.animation_clips.find(clip_id);
                if(clip==world_.animation_clips.end())throw std::runtime_error("pose cache references unknown animation: "+clip_id);
                const auto asset=world_.assets.find(row[2]);
                if(asset==world_.assets.end())throw std::runtime_error("pose cache asset not found: "+row[2]);
                const std::size_t frame_count=static_cast<std::size_t>(std::stoull(row[3]));
                const std::size_t joint_count=static_cast<std::size_t>(std::stoull(row[4]));
                auto& skeleton=world_.skeletons.at(clip->second.skeleton_id);
                if(frame_count==0U||frame_count>10000U||joint_count==0U||joint_count>skeleton.joints.size()||
                   row.size()!=5U+joint_count||frame_count*joint_count>1000000U)
                    throw std::runtime_error("invalid pose cache dimensions: "+clip_id);
                const std::uint64_t expected=static_cast<std::uint64_t>(frame_count)*joint_count*16U*sizeof(float);
                if(std::filesystem::file_size(asset->second.source)!=expected)
                    throw std::runtime_error("pose cache byte count mismatch: "+clip_id);
                std::ifstream poses(asset->second.source,std::ios::binary);
                if(!poses)throw std::runtime_error("pose cache could not be opened: "+clip_id);
                std::vector<std::size_t> indices;
                for(std::size_t joint=0;joint<joint_count;++joint){
                    const auto found=skeleton.joint_indices.find(decode(row[5+joint]));
                    if(found==skeleton.joint_indices.end())throw std::runtime_error("pose cache joint not found: "+clip_id);
                    indices.push_back(found->second);
                }
                clip->second.pose_frames.resize(frame_count);
                for(auto& frame:clip->second.pose_frames){
                    frame.resize(skeleton.joints.size());
                    for(std::size_t joint=0;joint<skeleton.joints.size();++joint){
                        frame[joint]=skeleton.joints[joint].parent_index>=0
                            ? multiply_matrix(skeleton.joints[joint].rest_local,frame[static_cast<std::size_t>(skeleton.joints[joint].parent_index)])
                            : skeleton.joints[joint].rest_local;
                    }
                    for(std::size_t joint=0;joint<joint_count;++joint){
                        float values[16]{};
                        poses.read(reinterpret_cast<char*>(values),sizeof(values));
                        if(!poses)throw std::runtime_error("pose cache is truncated: "+clip_id);
                        for(std::size_t part=0;part<16;++part){
                            if(!std::isfinite(values[part]))throw std::runtime_error("pose cache has non-finite matrix: "+clip_id);
                            frame[indices[joint]][part]=values[part];
                        }
                    }
                }
            } else if(type=="MOTIONFRAME"&&row.size()==19){
                MotionFrame feature;feature.clip_id=decode(row[1]);feature.frame=static_cast<std::size_t>(std::stoull(row[2]));feature.family=decode(row[3]);
                const auto clip=world_.animation_clips.find(feature.clip_id);
                const std::size_t clip_frame_count=clip==world_.animation_clips.end()?0U:
                    (!clip->second.pose_frames.empty()?clip->second.pose_frames.size():
                     static_cast<std::size_t>(std::max(1.0,std::floor(clip->second.end_frame-clip->second.start_frame+1.0))));
                if(clip==world_.animation_clips.end()||feature.frame>=clip_frame_count||
                   (feature.family!="stand"&&feature.family!="crouch"&&feature.family!="crawl"&&feature.family!="start"&&feature.family!="air"&&feature.family!="land")||
                   motion_frames_.size()>=1000000U)throw std::runtime_error("invalid motion-search frame: "+feature.clip_id);
                feature.velocity_x=real_number(row,4);feature.velocity_z=real_number(row,5);feature.pelvis_height=real_number(row,6);
                for(std::size_t joint=0;joint<4;++joint){const std::size_t part=7+joint*3;feature.joints[joint]={real_number(row,part),real_number(row,part+1),real_number(row,part+2)};}
                const auto motion_index=motion_frames_.size();
                motion_frames_.push_back(std::move(feature));
                const auto& stored=motion_frames_.back();
                motion_frame_indices_by_family_[stored.family].push_back(motion_index);
                auto& clip_frames=motion_frame_index_by_clip_[stored.clip_id];
                if(clip_frames.size()<clip_frame_count)
                    clip_frames.resize(clip_frame_count,std::numeric_limits<std::size_t>::max());
                if(clip_frames[stored.frame]==std::numeric_limits<std::size_t>::max())
                    clip_frames[stored.frame]=motion_index;
            } else if(type=="ANIMEVENT"&&row.size()>=4){
                const auto found=world_.animation_clips.find(decode(row[1]));
                if(found==world_.animation_clips.end())throw std::runtime_error("event references unknown animation");
                const double frame=real_number(row,2);
                if(frame<found->second.start_frame||frame>found->second.end_frame)throw std::runtime_error("animation event outside clip");
                found->second.events.push_back({frame,decode(row[3])});
            } else if(type=="ANIMCURVE"&&row.size()>=10){const std::string clip_id=decode(row[1]);auto found=world_.animation_clips.find(clip_id);if(found==world_.animation_clips.end())throw std::runtime_error("curve references unknown animation: "+clip_id);AnimationCurve curve;curve.joint_id=decode(row[2]);curve.attribute=decode(row[3]);curve.layer_weight=real_number(row,4,1.0);curve.additive=flag(row,5);const std::size_t count=static_cast<std::size_t>(std::stoull(row[6]));if(count>1000000U||row.size()<7+count*3)throw std::runtime_error("invalid animation key count");for(std::size_t index=0;index<count;++index)curve.keys.push_back({real_number(row,7+index*3),real_number(row,8+index*3),decode(row[9+index*3])});found->second.curves.push_back(std::move(curve));
            } else if(type=="SKIN"&&row.size()>=13){SkinBinding skin;skin.id=decode(row[1]);if(world_.skin_bindings.contains(skin.id))throw std::runtime_error("duplicate skin binding: "+skin.id);skin.mesh_id=decode(row[2]);skin.skeleton_id=decode(row[3]);skin.deformation_mode=decode(row[4]);skin.vertex_count=static_cast<std::size_t>(std::stoull(row[5]));skin.maximum_influences=static_cast<std::size_t>(std::stoull(row[6]));const std::size_t joint_count=static_cast<std::size_t>(std::stoull(row[7]));if(joint_count==0||joint_count>65535U||row.size()<8+joint_count+5)throw std::runtime_error("invalid skin joint map: "+skin.id);for(std::size_t index=0;index<joint_count;++index)skin.joint_ids.push_back(decode(row[8+index]));const std::size_t asset_start=8+joint_count;skin.inverse_bind_asset=row[asset_start];skin.rest_positions_asset=row[asset_start+1];skin.influence_offsets_asset=row[asset_start+2];skin.joint_indices_asset=row[asset_start+3];skin.weights_asset=row[asset_start+4];if(skin.vertex_count==0||skin.vertex_count>10000000U||skin.maximum_influences>32U)throw std::runtime_error("invalid skin binding dimensions: "+skin.id);world_.skin_bindings[skin.id]=std::move(skin);
            } else if(type=="MORPHTARGET"&&row.size()>=10){
                MorphTarget target;
                target.deformer_id=decode(row[1]);target.id=decode(row[2]);target.mesh_id=decode(row[3]);
                target.vertex_count=static_cast<std::size_t>(std::stoull(row[4]));
                target.weight=real_number(row,5);target.minimum=real_number(row,6,-1.0);target.maximum=real_number(row,7,1.0);
                const std::size_t frame_count=static_cast<std::size_t>(std::stoull(row[8]));
                if(target.id.empty()||target.mesh_id.empty()||target.vertex_count==0||target.vertex_count>10000000U||target.minimum>target.maximum||frame_count==0||frame_count>256U)
                    throw std::runtime_error("invalid morph target: "+target.id);
                std::size_t cursor=9,total_deltas=0;
                for(std::size_t frame_index=0;frame_index<frame_count;++frame_index){
                    if(row.size()<cursor+2)throw std::runtime_error("truncated morph frame: "+target.id);
                    MorphFrame frame;frame.weight=real_number(row,cursor++);
                    const std::size_t delta_count=static_cast<std::size_t>(std::stoull(row[cursor++]));
                    if(std::abs(frame.weight)<1.0e-12||delta_count>target.vertex_count||total_deltas+delta_count>10000000U||row.size()<cursor+delta_count*4U)
                        throw std::runtime_error("invalid morph frame: "+target.id);
                    for(std::size_t delta_index=0;delta_index<delta_count;++delta_index){
                        MorphDelta delta;delta.vertex=static_cast<std::uint32_t>(std::stoull(row[cursor++]));
                        delta.offset={number(row,cursor),number(row,cursor+1),number(row,cursor+2)};cursor+=3;
                        if(delta.vertex>=target.vertex_count)throw std::runtime_error("morph delta index outside mesh: "+target.id);
                        frame.deltas.push_back(delta);
                    }
                    total_deltas+=delta_count;target.frames.push_back(std::move(frame));
                }
                if(cursor<row.size()){
                    const std::size_t key_count=static_cast<std::size_t>(std::stoull(row[cursor++]));
                    if(key_count>4096U||row.size()!=cursor+key_count*2U)
                        throw std::runtime_error("invalid morph animation keys: "+target.id);
                    for(std::size_t key_index=0;key_index<key_count;++key_index){
                        MorphAnimationKey key{real_number(row,cursor),real_number(row,cursor+1)};cursor+=2;
                        if(!target.animation_keys.empty()&&key.frame<=target.animation_keys.back().frame)
                            throw std::runtime_error("morph animation keys must be strictly ordered: "+target.id);
                        target.animation_keys.push_back(key);
                    }
                }
                target.weight=std::clamp(target.weight,target.minimum,target.maximum);
                std::sort(target.frames.begin(),target.frames.end(),[](const MorphFrame& first,const MorphFrame& second){return first.weight<second.weight;});
                world_.morph_targets.push_back(std::move(target));
            } else if(type=="FACSCONTROL"&&row.size()>=10){FacialControl control;control.rig_id=decode(row[1]);control.deformer_id=decode(row[2]);control.id=decode(row[3]);control.minimum=real_number(row,4);control.maximum=real_number(row,5,1.0);const std::size_t output_count=static_cast<std::size_t>(std::stoull(row[6]));if(control.rig_id.empty()||control.deformer_id.empty()||control.id.empty()||control.minimum>=control.maximum||output_count==0||output_count>64U||row.size()<7+output_count*3U)throw std::runtime_error("invalid FACS control: "+control.id);for(std::size_t output_index=0;output_index<output_count;++output_index){const std::size_t start=7+output_index*3U;FacialControlOutput output{decode(row[start]),real_number(row,start+1,1.0),decode(row[start+2])};if(output.target_id.empty()||(output.combine!="add"&&output.combine!="max"&&output.combine!="replace"))throw std::runtime_error("invalid FACS output: "+control.id);control.outputs.push_back(std::move(output));}world_.facial_controls.push_back(std::move(control));
            } else if(type=="FACSJOINTDRIVER"&&row.size()>=15){FacialJointDriver driver;driver.rig_id=decode(row[1]);driver.control_id=decode(row[2]);driver.joint_id=decode(row[3]);driver.translation={static_cast<float>(real_number(row,4)),static_cast<float>(real_number(row,5)),static_cast<float>(real_number(row,6))};driver.rotation={static_cast<float>(real_number(row,7)),static_cast<float>(real_number(row,8)),static_cast<float>(real_number(row,9))};driver.scale={static_cast<float>(real_number(row,10)),static_cast<float>(real_number(row,11)),static_cast<float>(real_number(row,12))};driver.weight=real_number(row,13,1.0);driver.curve=decode(row[14]);driver.lod_tier=row.size()>15?std::clamp(static_cast<int>(real_number(row,15,2.0)),0,2):2;if(driver.rig_id.empty()||driver.control_id.empty()||driver.joint_id.empty()||!std::isfinite(driver.weight)||(driver.curve!="linear"&&driver.curve!="smoothstep"&&driver.curve!="ease_in"&&driver.curve!="ease_out"))throw std::runtime_error("invalid facial joint driver: "+driver.control_id);world_.facial_joint_drivers.push_back(std::move(driver));
            } else if(type=="ORALCAVITY"&&row.size()>=8){OralCavityProfile profile;profile.rig_id=decode(row[1]);profile.width_m=real_number(row,2,0.065);profile.height_m=real_number(row,3,0.028);profile.depth_m=real_number(row,4,0.085);profile.minimum_clearance_m=real_number(row,5,0.0015);const std::size_t joint_count=static_cast<std::size_t>(std::stoull(row[6]));if(profile.rig_id.empty()||joint_count==0U||joint_count>32U||row.size()!=7U+joint_count||profile.width_m<=0.0||profile.height_m<=0.0||profile.depth_m<=0.0||profile.minimum_clearance_m<0.0||profile.minimum_clearance_m*2.0>=std::min({profile.width_m,profile.height_m,profile.depth_m}))throw std::runtime_error("invalid oral cavity profile: "+profile.rig_id);for(std::size_t joint_index=0;joint_index<joint_count;++joint_index){const auto joint_id=decode(row[7U+joint_index]);if(joint_id.empty())throw std::runtime_error("invalid oral cavity tongue joint: "+profile.rig_id);profile.tongue_joint_ids.push_back(joint_id);}world_.oral_cavity_profiles.push_back(std::move(profile));
            } else if(type=="PHYSANIM"&&row.size()>=9){
                PhysicalAnimationBinding binding;
                binding.skeleton_id=decode(row[1]);
                binding.joint_id=decode(row[2]);
                binding.body=world_.find_entity(decode(row[3]));
                binding.pose_drive_strength=std::clamp(real_number(row,4,0.8),0.0,1.0);
                binding.damping=std::max(0.0,real_number(row,5,0.5));
                binding.maximum_force=std::max(0.0,real_number(row,6,10000.0));
                binding.physics_blend=std::clamp(real_number(row,7,1.0),0.0,1.0);
                binding.muscle_strength=std::clamp(real_number(row,8,1.0),0.0,1.0);
                binding.ragdoll_weight=std::clamp(real_number(row,9,1.0),0.0,1.0);
                if(binding.body==0U||!world_.rigid_bodies.contains(binding.body))
                    throw std::runtime_error("physical animation references invalid rigid body");
                const auto skeleton=world_.skeletons.find(binding.skeleton_id);
                if(skeleton==world_.skeletons.end()||!skeleton->second.joint_indices.contains(binding.joint_id))
                    throw std::runtime_error("physical animation references invalid skeleton joint: "+binding.joint_id);
                if(row.size()>10 && !row[10].empty()){
                    binding.character_root=world_.find_entity(decode(row[10]));
                    if(!binding.character_root||binding.character_root==binding.body||
                       !world_.rigid_bodies.contains(binding.character_root))
                        throw std::runtime_error("physical animation requires a distinct character body: "+decode(row[10]));
                }
                for(const auto& prior:world_.physical_animation_bindings){
                    if(!binding.character_root&&!prior.character_root)continue;
                    if(prior.body==binding.body || (prior.character_root==binding.character_root &&
                       prior.skeleton_id==binding.skeleton_id && prior.joint_id==binding.joint_id))
                        throw std::runtime_error("physical animation cannot share a body or double-bind an actor joint");
                }
                world_.physical_animation_bindings.push_back(std::move(binding));
            } else if(type=="STREAMSETTINGS"&&row.size()>=7){
                world_.streaming_settings.maximum_loaded_cells=static_cast<std::size_t>(std::max(1.0F,number(row,1,256.0F)));
                world_.streaming_settings.memory_budget_mb=std::max(1.0,real_number(row,2,2048.0));
                world_.streaming_settings.maximum_requests_per_frame=static_cast<std::size_t>(std::max(1.0F,number(row,3,16.0F)));
                world_.streaming_settings.unload_hysteresis_frames=static_cast<std::size_t>(std::max(0.0F,number(row,4,8.0F)));
                world_.streaming_settings.preload_seconds=std::max(0.0,real_number(row,5,0.35));
                world_.streaming_loading_range=std::max(0.0,real_number(row,6,100.0));
            } else if(type=="STREAMSOURCE"&&row.size()>=4){
                const auto entity=world_.find_entity(decode(row[1]));
                if(entity==0U||!world_.transforms.contains(entity))throw std::runtime_error("streaming source references unknown entity: "+decode(row[1]));
                const auto duplicate=std::find_if(world_.streaming_sources.begin(),world_.streaming_sources.end(),[entity](const auto& source){return source.entity==entity;});
                if(duplicate!=world_.streaming_sources.end())throw std::runtime_error("duplicate streaming source: "+decode(row[1]));
                world_.streaming_sources.push_back({entity,std::max(0.0,real_number(row,2,world_.streaming_loading_range)),static_cast<int>(real_number(row,3,0.0))});
            } else if(type=="STREAMDATALAYER"&&row.size()>=3){
                const auto id=decode(row[1]);
                const auto state=decode(row[2]);
                if(id.empty()||world_.streaming_data_layers.contains(id))throw std::runtime_error("duplicate or empty streaming data layer: "+id);
                if(state!="unloaded"&&state!="loaded"&&state!="activated")throw std::runtime_error("invalid streaming data-layer state: "+state);
                world_.streaming_data_layers[id]=state=="activated"?StreamingDataLayerState::activated:state=="loaded"?StreamingDataLayerState::loaded:StreamingDataLayerState::unloaded;
            } else if(type=="STREAMCELL"&&row.size()>=7){
                StreamingCell cell;cell.id=decode(row[1]);
                if(cell.id.empty()||world_.streaming_cell_residency.contains(cell.id))throw std::runtime_error("duplicate or empty streaming cell");
                cell.bounds={real_number(row,2),real_number(row,3),real_number(row,4),real_number(row,5)};
                cell.memory_mb=std::max(0.001,real_number(row,6,1.0));
                for(std::size_t index=7;index<row.size();++index){const auto entity=world_.find_entity(decode(row[index]));if(entity==0U)throw std::runtime_error("streaming cell references unknown entity: "+decode(row[index]));if(world_.streaming_cell_by_entity.contains(entity))throw std::runtime_error("entity belongs to multiple streaming cells: "+decode(row[index]));cell.members.push_back(entity);world_.streaming_cell_by_entity[entity]=cell.id;}
                world_.streaming_cell_residency[cell.id]=false;world_.streaming_cell_activation[cell.id]=false;world_.streaming_cell_layers_loaded[cell.id]=true;world_.streaming_cells.push_back(std::move(cell));
            } else if(type=="STREAMCELLLAYER"&&row.size()>=3){
                const auto cell_id=decode(row[1]);
                const auto cell=std::find_if(world_.streaming_cells.begin(),world_.streaming_cells.end(),[&cell_id](const auto& candidate){return candidate.id==cell_id;});
                if(cell==world_.streaming_cells.end())throw std::runtime_error("data-layer assignment references unknown streaming cell: "+cell_id);
                for(std::size_t index=2;index<row.size();++index){const auto layer=decode(row[index]);if(!world_.streaming_data_layers.contains(layer))throw std::runtime_error("streaming cell references unknown data layer: "+layer);if(std::find(cell->data_layers.begin(),cell->data_layers.end(),layer)!=cell->data_layers.end())throw std::runtime_error("duplicate streaming cell data layer: "+layer);cell->data_layers.push_back(layer);}
            } else if(type=="STREAMHLOD"&&row.size()>=3){
                const auto cell_id=decode(row[1]);
                if(!world_.streaming_cell_residency.contains(cell_id))throw std::runtime_error("HLOD references unknown streaming cell: "+cell_id);
                const auto entity=world_.find_entity(decode(row[2]));
                if(entity==0U)throw std::runtime_error("HLOD references unknown entity: "+decode(row[2]));
                if(world_.streaming_cell_by_entity.contains(entity)||world_.streaming_hlod_cell_by_entity.contains(entity))throw std::runtime_error("HLOD entity has conflicting streaming membership: "+decode(row[2]));
                world_.streaming_hlod_cell_by_entity[entity]=cell_id;
            } else {
                throw std::runtime_error("Invalid runtime record at line " +
                    std::to_string(line_number) + ": " + type);
            }
        }
        for (const auto& [child, attachment] : world_.attachments) {
            static_cast<void>(attachment);
            std::unordered_set<EntityId> visited;
            EntityId current = child;
            while (world_.attachments.contains(current)) {
                if (!visited.insert(current).second)
                    throw std::runtime_error(
                        "runtime attachment hierarchy contains a cycle: " + world_.name(child));
                if (visited.size() > 128U)
                    throw std::runtime_error("runtime attachment hierarchy exceeds 128 levels");
                current = world_.attachments.at(current).parent;
            }
        }
        std::unordered_map<std::string, std::size_t> ui_indices;
        for (std::size_t index = 0; index < world_.ui_widgets.size(); ++index) {
            const auto& id = world_.ui_widgets[index].id;
            if (id.empty() || !ui_indices.emplace(id, index).second)
                throw std::runtime_error("UI widget IDs must be nonempty and unique: " + id);
        }
        std::vector<std::uint8_t> ui_visit(world_.ui_widgets.size(), 0);
        std::vector<std::size_t> ui_depth(world_.ui_widgets.size(), 0);
        for (std::size_t index = 0; index < world_.ui_widgets.size(); ++index) {
            std::vector<std::size_t> chain;
            std::size_t current = index;
            while (ui_visit[current] == 0) {
                ui_visit[current] = 1;
                chain.push_back(current);
                const auto& parent = world_.ui_widgets[current].parent_id;
                if (parent.empty()) break;
                const auto found = ui_indices.find(parent);
                if (found == ui_indices.end())
                    throw std::runtime_error("UI widget references missing parent: " + parent);
                current = found->second;
            }
            if (ui_visit[current] == 1 && !chain.empty() &&
                !world_.ui_widgets[chain.back()].parent_id.empty())
                throw std::runtime_error("UI widget parent cycle: " + world_.ui_widgets[current].id);
            std::size_t depth = ui_visit[current] == 2 ? ui_depth[current] : 0;
            for (auto visited = chain.rbegin(); visited != chain.rend(); ++visited) {
                if (world_.ui_widgets[*visited].parent_id.empty()) depth = 0;
                if (++depth > 128)
                    throw std::runtime_error("UI widget parent depth exceeds 128");
                ui_depth[*visited] = depth;
                ui_visit[*visited] = 2;
            }
        }
        if (!valid_gamepad_bindings(world_.gamepad_bindings))
            throw std::runtime_error("Invalid gamepad binding combination.");
        for(const auto& [id,skeleton]:world_.skeletons)if(skeleton.joints.size()!=skeleton.declared_joint_count)throw std::runtime_error("skeleton joint count mismatch: "+id);
        // JOINT records store local rest transforms. A skeleton with no active
        // animation still needs parent-composed world matrices for skinning.
        for(auto& [id,skeleton]:world_.skeletons){
            static_cast<void>(id);
            for(auto& joint:skeleton.joints){
                joint.world=joint.parent_index>=0?
                    multiply_matrix(joint.local,skeleton.joints[static_cast<std::size_t>(joint.parent_index)].world):
                    joint.local;
            }
        }
        for(const auto& [id,skin]:world_.skin_bindings){const auto skeleton=world_.skeletons.find(skin.skeleton_id);if(skeleton==world_.skeletons.end())throw std::runtime_error("skin references unknown skeleton: "+id);for(const auto& joint_id:skin.joint_ids)if(!skeleton->second.joint_indices.contains(joint_id))throw std::runtime_error("skin references unknown joint: "+joint_id);for(const auto* asset:{&skin.inverse_bind_asset,&skin.rest_positions_asset,&skin.influence_offsets_asset,&skin.joint_indices_asset,&skin.weights_asset})if(!world_.assets.contains(*asset))throw std::runtime_error("skin references unknown asset: "+*asset);}
        for (const auto& [entity, simulation] : world_.groom_simulations) {
            const auto renderable = world_.renderables.find(entity);
            const SkinBinding* skin = nullptr;
            const Skeleton* skeleton = nullptr;
            if (renderable != world_.renderables.end()) {
                const auto found_skin = world_.skin_bindings.find(renderable->second.skin_binding);
                if (found_skin != world_.skin_bindings.end()) {
                    skin = &found_skin->second;
                    const auto found_skeleton = world_.skeletons.find(skin->skeleton_id);
                    if (found_skeleton != world_.skeletons.end()) skeleton = &found_skeleton->second;
                }
            }
            for (const auto& sphere : simulation.collision_spheres) {
                if (!sphere.joint_id.empty() && (skin == nullptr || skeleton == nullptr
                    || !skeleton->joint_indices.contains(sphere.joint_id)))
                    throw std::runtime_error(
                        "Groom collider references unknown joint: " + sphere.joint_id);
            }
            for (const auto& sdf : simulation.collision_sdfs) {
                if (!sdf.joint_id.empty() && (skin == nullptr || skeleton == nullptr
                    || !skeleton->joint_indices.contains(sdf.joint_id)))
                    throw std::runtime_error(
                        "Groom SDF references unknown joint: " + sdf.joint_id);
            }
        }
        profile_.groom_collision_sdf_fields = groom_sdf_cache.size();
        profile_.groom_collision_sdf_bytes = 0U;
        for (const auto& [key, field] : groom_sdf_cache) {
            static_cast<void>(key);
            if (field) profile_.groom_collision_sdf_bytes += field->size() * sizeof(float);
        }
        for(const auto& [entity,cell]:world_.streaming_hlod_cell_by_entity){
            static_cast<void>(cell);
            if(world_.rigid_bodies.contains(entity)||world_.colliders.contains(entity)||world_.particles.contains(entity)||world_.cameras.contains(entity)||world_.lights.contains(entity)||world_.roles.contains(entity))
                throw std::runtime_error("HLOD entities must be render-only: "+world_.name(entity));
        }
        for(auto& cell:world_.streaming_cells){
            const auto append_asset=[&cell](const std::string& id){if(!id.empty()&&std::find(cell.asset_ids.begin(),cell.asset_ids.end(),id)==cell.asset_ids.end())cell.asset_ids.push_back(id);};
            for(const auto entity:cell.members){
                if(const auto renderable=world_.renderables.find(entity);renderable!=world_.renderables.end()){
                    append_asset(renderable->second.mesh_asset);append_asset(renderable->second.material_asset);
                    append_asset(renderable->second.base_color_texture);append_asset(renderable->second.normal_texture);
                    append_asset(renderable->second.roughness_texture);append_asset(renderable->second.metallic_texture);append_asset(renderable->second.emission_texture);
                    if(const auto skin=world_.skin_bindings.find(renderable->second.skin_binding);skin!=world_.skin_bindings.end()){
                        append_asset(skin->second.inverse_bind_asset);append_asset(skin->second.rest_positions_asset);append_asset(skin->second.influence_offsets_asset);append_asset(skin->second.joint_indices_asset);append_asset(skin->second.weights_asset);
                    }
                }
                if(const auto collider=world_.colliders.find(entity);collider!=world_.colliders.end())append_asset(collider->second.collision_asset);
            }
            std::sort(cell.asset_ids.begin(),cell.asset_ids.end());
        }
        for (const auto& [tree_id, tree] : world_.behavior_trees) {
            if (!tree.nodes.contains(tree.root))
                throw std::runtime_error("behavior tree root is missing: " + tree_id);
            for (const auto& [node_id, node] : tree.nodes)
                for (const auto& child : node.children)
                    if (!tree.nodes.contains(child))
                        throw std::runtime_error(
                            "behavior node references missing child: " + node_id + ":" + child);
        }
        for (const auto& [query_id, query] : world_.environment_queries)
            if (query.generators.empty())
                throw std::runtime_error("environment query has no generators: " + query_id);
        streaming_runtime_.set_settings(world_.streaming_settings);
        streaming_runtime_.set_cells(world_.streaming_cells);
        fracture::finish(world_);
        world_.index_character_colliders();
        for (const auto& [entity, shape]:world_.colliders)
            if (shape.water) world_.validate_water_surface(entity);
        for (const auto& [entity, _] : world_.ground_surfaces) {
            if (!world_.transforms.contains(entity) || !world_.colliders.contains(entity)
                || world_.colliders.at(entity).trigger)
                throw std::runtime_error("Ground response requires a solid collider on " + world_.name(entity));
        }
        for (const auto id:world_.layered_renderables) {
            for (const auto& layer:world_.renderables.at(id).material_layers->layers) {
                const auto& volume=world_.scientific_volume;
                for (const auto& op:layer.mask) {
                    if (op[0]==27 || op[0]==28) world_.materials_sample_volume=true;
                    if (op[0]==28 && volume && volume->channels<2)
                        throw std::runtime_error("Heat mask requires a temperature field on "+world_.name(id));
                }
                world_.materials_sample_volume|=layer.custom_volume;
                if (world_.materials_sample_volume && !volume)
                    throw std::runtime_error("Missing SCIENTIFIC_VOLUME for "+world_.name(id));
                const bool reads_field=std::any_of(layer.mask.begin(),layer.mask.end(),
                                                  [](const auto& op){return op[0]==26;});
                std::unordered_set<int> assigned, expected;
                if (layer.mask_motion) for (const auto& track:layer.mask_motion->tracks)
                    assigned.insert(track.mask_id);
                const auto inputs=[&](const MaskProgram& program){
                    for (const auto& op:program) if (op[0]==0 && op[2]>0) expected.insert(static_cast<int>(op[2]));
                };
                inputs(layer.mask);
                if (layer.state) inputs(layer.state->source);
                if (expected!=assigned) throw std::runtime_error("Missing or unused animated mask inputs.");
                if (reads_field!=(layer.field_side!=0))
                    throw std::runtime_error("Mask and field bindings differ on "+world_.name(id));
            }
        }
        fx_.validate(world_);
        vehicle::bind(world_);
        update_vehicle_wheels(0.);
        update_entity_attachments(world_);
        scene_manifest_ = std::filesystem::absolute(path);
        for (const auto id : world_.entities()) scene_entities_.insert(world_.name(id));
        error.clear();
        return true;
    } catch (const std::exception& exception) {
        error = exception.what();
        // Parsing may already have created entities, assets, or graph nodes.
        // A failed load must not leave that partial scene runnable.
        world_ = World{};
        fx_ = {};
        impact_events_.clear();
        presentation_event_cursors_.clear();
        motion_frames_.clear();
        motion_frame_indices_by_family_.clear();
        motion_frame_index_by_clip_.clear();
        preview_motion_ = {}; character_motion_.clear(); primary_character_ = 0;
        streaming_runtime_.set_settings(StreamingSettings{});
        streaming_runtime_.set_cells({});
        return false;
    }
}

void World::set_live_volume(std::span<const float> density, std::span<const float> heat) {
    if (!scientific_volume) throw std::runtime_error("Place a volume in this level before publishing solver data.");
    const auto& d=scientific_volume->dimensions;
    if (std::any_of(d.begin(),d.end(),[](auto n){return !n || n>2048;}))
        throw std::runtime_error("Invalid live volume dimensions.");
    const auto cells=std::size_t(d[0])*d[1]*d[2];
    if (cells>16'777'216 || density.size()!=cells || heat.size()!=cells)
        throw std::runtime_error("Both simulation planes must match the baked volume dimensions.");
    // Publish only after validating the last value. An invalid tick cannot
    // corrupt the last good frame or a snapshot held by another world.
    auto next=std::make_shared<LiveVolumeFrame>();
    next->dimensions=d;
    next->samples.resize(2*cells);
    for (std::size_t i=0;i<cells;++i) {
        next->samples[i*2]=normalized_volume_sample(density[i]);
        next->samples[i*2+1]=normalized_volume_sample(heat[i]);
    }
    live_volume=std::move(next);
}

bool World::has_animated_materials() const noexcept {
    const auto playing=[this](const std::shared_ptr<MaterialAnimation>& clip){
        return clip && clip->playing(environment_seconds);
    };
    for (const auto& [id,clip]:material_animations)
        if (renderables.contains(id) && playing(clip)) return true;
    for (const auto id:layered_renderables) {
        const auto actor=renderables.find(id);
        if (actor==renderables.end() || !actor->second.material_layers) continue;
        for (const auto& layer:actor->second.material_layers->layers)
            if (playing(layer.motion) || playing(layer.mask_motion)) return true;
    }
    return false;
}

void World::advance_environment(double elapsed) {
    if (!std::isfinite(elapsed) || elapsed<=0) return;
    environment_seconds+=elapsed;
    if (!material_animations.empty()) sample_materials(*this);
    if (!layered_renderables.empty()) advance_layers(*this,elapsed);
    const auto& s=render_settings;
    if (s.weather=="snow" && s.snow_accumulation_seconds>0)
        accumulated_snow=std::min(1.0, accumulated_snow+elapsed*s.weather_intensity/s.snow_accumulation_seconds);
}

const Runtime::CharacterMotion& Runtime::primary_motion() const noexcept {
    const auto it = character_motion_.find(primary_character_);
    return it == character_motion_.end() ? preview_motion_ : it->second;
}

std::vector<Runtime::Playback> Runtime::character_playback() const {
    std::vector<Playback> current;
    current.reserve(character_motion_.size());
    for (const auto& [id, motion] : character_motion_) {
        current.push_back({id, motion.active_animation_id_, motion.skeleton_id_,
                           motion.animation_time_seconds_, motion.animation_playback_speed_,
                           motion.animation_playing_, motion.markers_});
        if (const auto ground = terrain_characters_.find(id);
            ground != terrain_characters_.end() && motion.locomotion_entity_ == id) {
            current.back().terrain_controller = true;
            current.back().grounded = ground->second.grounded;
            current.back().soles_fitted = motion.foot_placement_.initialized;
        }
    }
    return current;
}

Runtime::CharacterMotion& Runtime::motion_for_actor(EntityId actor, const std::string& clip_id) {
    const auto clip = world_.animation_clips.find(clip_id);
    if (clip == world_.animation_clips.end())
        throw std::runtime_error("animation clip not found: " + clip_id);
    const auto& rig = clip->second.skeleton_id;
    if (auto it = character_motion_.find(actor); it != character_motion_.end()) {
        if (it->second.rig_id_ != rig)
            throw std::runtime_error("animation clip uses a different rig for " + world_.name(actor));
        return it->second;
    }
    if (!actor || !world_.transforms.contains(actor))
        throw std::runtime_error("animation requires a live actor");
    const auto source = world_.skeletons.find(rig);
    // A logic-only controller can select clip metadata without a renderable rig.
    if (source == world_.skeletons.end() && !rig.empty())
        throw std::runtime_error("animation rig not found: " + rig);
    const auto owns_surface = [&](EntityId child) {
        // Walk attachment links once at bind time. Do not capture a nested actor's rig.
        for (std::size_t depth = 0; depth <= world_.attachments.size(); ++depth) {
            if (child == actor) return true;
            if (character_motion_.contains(child)) break;
            const auto it = world_.attachments.find(child);
            if (it == world_.attachments.end()) break;
            child = it->second.parent;
        }
        return false;
    };
    if (const auto render = world_.renderables.find(actor); render != world_.renderables.end()) {
        const auto skin = world_.skin_bindings.find(render->second.skin_binding);
        if (skin != world_.skin_bindings.end() && skin->second.skeleton_id != rig)
            throw std::runtime_error("animation does not match skin on " + world_.name(actor));
    }
    CharacterMotion channel;
    channel.actor_id_ = actor;
    channel.active_animation_id_ = clip_id;
    channel.skeleton_id_ = channel.rig_id_ = rig;
    const bool shared = !rig.empty() && std::any_of(character_motion_.begin(), character_motion_.end(),
        [&](const auto& entry) { return entry.second.skeleton_id_ == rig; });
    if (shared) {
        // Reuse immutable mesh assets and clips. The renderer looks up the pose
        // by skin binding, so every attached surface needs its owner's binding.
        const auto suffix = "#pose:" + std::to_string(actor);
        channel.skeleton_id_ += suffix;
        if (world_.skeletons.contains(channel.skeleton_id_))
            throw std::runtime_error("duplicate pose id: " + channel.skeleton_id_);
        std::vector<EntityId> surfaces;
        for (const auto& [id, material] : world_.renderables) {
            const auto skin = world_.skin_bindings.find(material.skin_binding);
            if (skin == world_.skin_bindings.end() || skin->second.skeleton_id != rig || !owns_surface(id)) continue;
            if (world_.skin_bindings.contains(material.skin_binding + suffix))
                throw std::runtime_error("duplicate skin instance on " + world_.name(id));
            surfaces.push_back(id);
        }
        auto pose = source->second;
        pose.id = channel.skeleton_id_;
        world_.skeletons.emplace(channel.skeleton_id_, std::move(pose));
        for (const auto id : surfaces) {
            auto& binding = world_.renderables.at(id).skin_binding;
            const std::string local = binding + suffix;
            if (!world_.skin_bindings.contains(local)) {
                auto skin = world_.skin_bindings.at(binding);
                skin.id = local;
                skin.skeleton_id = channel.skeleton_id_;
                world_.skin_bindings.emplace(local, std::move(skin));
                channel.surface_sources_.emplace(local, binding);
            }
            binding = local;
        }
    }
    reset_facial_pose(channel);
    if (!primary_character_) primary_character_ = actor;
    return character_motion_.emplace(actor, std::move(channel)).first->second;
}

Runtime::CharacterMotion& Runtime::playback_target(const std::vector<std::string>& args,
                                                    std::size_t slot, const std::string& clip) {
    const bool explicit_actor = slot < args.size() && !args[slot].empty();
    const EntityId actor = explicit_actor ? world_.find_entity(args[slot]) : primary_character_;
    if (!explicit_actor && !actor) return preview_motion_;
    if (!clip.empty()) return motion_for_actor(actor, clip);
    const auto it = character_motion_.find(actor);
    if (it == character_motion_.end()) throw std::runtime_error("animation target has no active playback");
    return it->second;
}

void Runtime::prepare_character_motion() {
    release_missing_characters();
    // Resolve controllers before begin-play so ordering the graph differently
    // cannot change which character receives unaddressed legacy commands.
    std::map<EntityId, std::string> actors;
    for (const auto& node : world_.tick) {
        if (node.operation != "animation.locomotion" || node.arguments.size() < 8 || !node.guards.empty()) continue;
        const auto id = world_.find_entity(node.arguments[0]);
        if (id && world_.animation_clips.contains(node.arguments[1])) actors.emplace(id, node.arguments[1]);
    }
    for (const auto& node : world_.begin_play) {
        if (node.operation != "animation.play" || node.arguments.size() < 3 || !node.guards.empty()) continue;
        const auto id = world_.find_entity(node.arguments[2]);
        if (id && world_.animation_clips.contains(node.arguments[0])) actors.emplace(id, node.arguments[0]);
    }
    for (const auto& [id, clip] : actors) {
        if (const auto role = world_.roles.find(id); role != world_.roles.end() && role->second == "player") {
            motion_for_actor(id, clip);
            primary_character_ = id;
            break;
        }
    }
    for (const auto& [id, clip] : actors) motion_for_actor(id, clip);
    for (auto& [id, channel] : character_motion_) {
        auto surface_sources = std::move(channel.surface_sources_);
        auto skeleton = std::move(channel.skeleton_id_);
        auto rig = std::move(channel.rig_id_);
        auto clip = actors.contains(id) ? actors.at(id) : channel.active_animation_id_;
        channel = {};
        channel.actor_id_ = id;
        channel.surface_sources_ = std::move(surface_sources);
        channel.skeleton_id_ = std::move(skeleton);
        channel.rig_id_ = std::move(rig);
        channel.active_animation_id_ = std::move(clip);
        reset_facial_pose(channel);
    }
    foot_contacts_.clear();
}

void Runtime::release_missing_characters() {
    for (auto it = character_motion_.begin(); it != character_motion_.end();) {
        if (world_.transforms.contains(it->first)) { ++it; continue; }
        const auto& channel = it->second;
        world_.facial_poses.erase(channel.skeleton_id_);
        if (channel.skeleton_id_ != channel.rig_id_) {
            for (auto& [id, material] : world_.renderables) {
                const auto source = channel.surface_sources_.find(material.skin_binding);
                if (source != channel.surface_sources_.end()) material.skin_binding = source->second;
            }
            for (const auto& surface : channel.surface_sources_) world_.skin_bindings.erase(surface.first);
            world_.skeletons.erase(channel.skeleton_id_);
        }
        it = character_motion_.erase(it);
    }
    if (!character_motion_.contains(primary_character_))
        primary_character_ = character_motion_.empty() ? 0U : character_motion_.begin()->first;
}

void Runtime::prepare_terrain_controllers() {
    // Classify footwear while loading, outside the first input/render tick.
    // Reuse fitted geometry only when the bone source, import basis and full
    // set of contributing body surfaces agree. Never share live locks.
    using Fit = std::tuple<std::string, std::array<float, 5>, std::set<std::string>>;
    std::map<Fit, const SoleGeometry*> fitted;
    std::map<Fit, std::shared_ptr<const FallContacts>> falls;
    for (const auto& node : world_.tick) {
        const bool falling = node.operation == "character.ragdoll";
        const bool walker = node.operation == "ai.navigate_to";
        if (falling ? node.arguments.size() < 2 :
            ((!walker && node.operation != "character.move") || node.arguments.size() < 8 || !node.guards.empty())) continue;
        const auto id = world_.find_entity(node.arguments.front());
        const auto it = character_motion_.find(id);
        if (it == character_motion_.end() || (!walker && !world_.colliders.contains(id))) continue;
        if (!falling && (node.arguments[6].starts_with("@") || node.arguments[7].starts_with("@"))) continue;
        if (!falling && !walker && node.arguments[6] == "0" && node.arguments[7] == "0") continue;
        auto& motion = it->second;
        const auto& root = world_.transforms.at(id);
        Fit key{motion.rig_id_, std::array<float, 5>{root.scale.x, root.scale.y, root.scale.z, root.rotation.x, root.rotation.z}, std::set<std::string>{}};
        for (const auto& [entity, render] : world_.renderables) {
            if (entity != id) {
                const auto part = world_.attachments.find(entity);
                if (part == world_.attachments.end() || part->second.parent != id) continue;
                const auto& link = part->second;
                if (!link.inherit_rotation || vector_length(link.local_position) > 1.e-6 ||
                    link.local_rotation.x || link.local_rotation.y || link.local_rotation.z) continue;
            }
            const auto skin = world_.skin_bindings.find(render.skin_binding);
            if (skin == world_.skin_bindings.end() || skin->second.skeleton_id != motion.skeleton_id_) continue;
            const auto original = motion.surface_sources_.find(render.skin_binding);
            std::get<2>(key).insert(original == motion.surface_sources_.end() ? render.skin_binding : original->second);
        }
        if (falling) {
            if (const auto found = falls.find(key); found != falls.end()) motion.fall_contacts_ = found->second;
            else {
                prepare_fall_contacts(motion);
                falls.emplace(std::move(key),motion.fall_contacts_);
            }
            continue;
        }
        auto& feet = motion.foot_placement_;
        if (const auto cached = fitted.find(key); cached != fitted.end()) {
            static_cast<SoleGeometry&>(feet) = *cached->second;
            feet.skeleton_id = motion.skeleton_id_;
        } else {
            prepare_foot_contacts(motion);
            if (feet.initialized) fitted.emplace(std::move(key), &feet);
        }
    }
}

// Publish a complete snapshot before any graph, sweep or foot query.
// The same indexed vertices are submitted to the GPU for all render passes.
static void sample_terrain_wave(const World& world, EntityId id, Collider& collider, double seconds) {
    constexpr double tau=6.283185307179586;
    const auto& wave=*collider.terrain_wave;
    if (!wave.rest || wave.rest->vertices.empty() || wave.period<=0 || wave.wavelength<=0)
        throw std::runtime_error("Invalid wave on "+world.name(id));
    const double shift=tau*(wave.phase/360.0 - std::fmod(seconds,wave.period)/wave.period);
    const double frequency=tau/wave.wavelength;
    auto surface=std::make_shared<CookedCollisionAsset>(*wave.rest);
    double low=std::numeric_limits<double>::max(), high=-low;
    for (auto& point:surface->vertices) {
        point.y+=wave.amplitude*std::sin(frequency*(point.x*wave.direction_x+point.z*wave.direction_z)+shift);
        if (!std::isfinite(point.y)) throw std::runtime_error("Terrain wave coordinates overflow on "+world.name(id));
        low=std::min(low,point.y);
        high=std::max(high,point.y);
    }
    surface->bounds_min.y=low;
    surface->bounds_max.y=high;
    if (collider.water && !world.water_ripples.empty()) world.apply_water_ripples(id,seconds,*surface);
    collider.half_extents.y=(surface->bounds_max.y-surface->bounds_min.y)*.5;
    collider.cooked=std::move(surface);
    collider.terrain_seconds=seconds;
    ++collider.terrain_revision;
}

bool World::sample_preview_wave(EntityId id) {
    const auto entry=colliders.find(id);
    if (entry==colliders.end() || !entry->second.terrain_wave || entry->second.mesh_deformers ||
        !renderables.contains(id) || !entity_render_resident(id)) return false;
    sample_terrain_wave(*this,id,entry->second,environment_seconds);
    return true;
}

static bool update_terrain_waves(World& world, double dt, bool restart) {
    bool water=false;
    for (auto& [id,collider] : world.colliders) {
        if (collider.water) {
            if (restart) world.validate_water_surface(id);
            water=true;
        }
        if (collider.mesh_deformers) {
            if (restart || (dt > 0. && world.entity_active(id))) deformers::evaluate(collider, dt, restart);
            continue;
        }
        if (!collider.terrain_wave || (!restart && (dt<=0 || !world.entity_active(id)))) continue;
        sample_terrain_wave(world,id,collider,restart ? 0.0 : collider.terrain_seconds+dt);
    }
    return water;
}

void Runtime::preview_effects(double dt) {
    if (!std::isfinite(dt) || dt < 0.) throw std::invalid_argument("Invalid effect preview interval.");
    if (dt == 0.) fx_.restart(world_);
    else fx_.advance(world_, dt);
}

void Runtime::begin_play() {
    if (scene_entities_.empty())
        for (const auto id : world_.entities()) scene_entities_.insert(world_.name(id));
    for (const auto* phase : {&world_.begin_play, &world_.tick, &world_.on_interact})
        for (const auto& node : *phase)
            if (node.operation == "entity.spawn" && !node.arguments.empty() &&
                !scene_entities_.contains(node.arguments[0])) graph_spawn_names_.insert(node.arguments[0]);
    fx_.restart(world_);
    impact_events_.clear();
    presentation_event_cursors_.clear();
    world_.ground_tracks.clear();
    world_.ground_track_sequence = 0;
    world_.water_ripples.clear();
    water_surfaces_.clear();
    water_contacts_.clear();
    water_active_=update_terrain_waves(world_,0.0,true);
    world_.index_character_colliders();
    crowd_routes_.clear();
    crowd_grids_.clear();
    initial_decks_.clear();
    shuttles_.clear();
    for (auto& [id,body] : world_.rigid_bodies) {
        if (body.kinematic && world_.transforms.contains(id)) initial_decks_[id]=world_.transforms.at(id);
        if (!body.shuttle) continue;
        auto& trip = *body.shuttle;
        const auto extent = vector_length(trip.offset);
        if (!initial_decks_.contains(id) || !world_.colliders.contains(id) ||
            world_.colliders.at(id).shape != ColliderShape::box || world_.colliders.at(id).trigger ||
            world_.navigation_obstacles.contains(id) || !std::isfinite(extent) || extent<=0. ||
            !std::isfinite(trip.travel_seconds+trip.dwell_seconds) ||
            !(trip.travel_seconds>0. && trip.dwell_seconds>0.))
            throw std::runtime_error("Invalid kinematic shuttle or docking schedule: " + world_.name(id));
        trip.elapsed = 0;
        shuttles_.push_back(id);
        transit::advance(world_,id,initial_decks_.at(id),0.);
    }
    refresh_terrain_meshes();
    for (const auto& [id, profile] : world_.navigation_agents) {
        if (profile.avoidance_enabled && !world_.rigid_bodies.contains(id) && world_.transforms.contains(id)) {
            world_.variables.try_emplace(world_.name(id) + ".navigation_arrived", 0.0);
            world_.variables.try_emplace(world_.name(id) + ".navigation_resting", 0.0);
        }
    }
    ragdoll_states_.clear();
    world_.environment_seconds=0.0;
    if (!world_.material_animations.empty()) sample_materials(world_);
    if (!world_.layered_renderables.empty()) advance_layers(world_,0.,true);
    world_.accumulated_snow=0.0;
    // Remember only respawnable surface definitions. IDs and transient hit
    // state expire on destruction, but the authored appearance survives.
    enemy_spawn_appearance_.clear();
    for (const auto& node : world_.tick) {
        if (node.operation != "ai.respawn_enemy" || node.arguments.empty()) continue;
        const auto& name = node.arguments.front();
        const auto actor = world_.find_entity(name);
        if (const auto surface = world_.renderables.find(actor); surface != world_.renderables.end())
            enemy_spawn_appearance_.try_emplace(name, surface->second);
    }
    spawn_transforms_.clear();
    trigger_overlaps_.clear();
    xr_grabbed_entities_.clear();
    for (const auto& [id, role] : world_.roles)
        if ((role == "player" || role == "player_vehicle" || role == "xr_origin" ||
             role == "grabbable" || role == "ar_placeable") && world_.transforms.contains(id))
            spawn_transforms_[id] = world_.transforms.at(id);
    vehicle::bind(world_);
    for (auto& [id, rig] : world_.vehicle_rigs) {
        spawn_transforms_.try_emplace(id, world_.transforms.at(id));
        vehicle::reset(rig);
    }
    update_vehicle_wheels(0.);
    prepare_character_motion();
    preview_motion_.animation_time_seconds_ = 0.0;
    preview_motion_.morph_animation_time_seconds_ = 0.0;
    execute(world_.begin_play, 0.0F);
    if (character_motion_.empty()) {
        preview_motion_.previous_animation_id_.clear();
        evaluate_animation(preview_motion_, 0.0);
    }
    for (auto& [id, motion] : character_motion_) {
        motion.previous_animation_id_.clear();
        evaluate_animation(motion, 0.0);
    }
    apply_facial_joint_drives();
    prepare_terrain_controllers();
}

void Runtime::set_input_axis(float x, float y) noexcept {
    // Side scrollers project before normalization so the discarded axis
    // cannot reduce horizontal speed. Other consumers still use radial input.
    planar_input_x_ = std::isfinite(x) ? std::clamp(x, -1.0F, 1.0F) : 0.0F;
    input_axis_.x = planar_input_x_;
    input_axis_.y = std::isfinite(y) ? std::clamp(y, -1.0F, 1.0F) : 0.0F;
    const float length = std::sqrt(input_axis_.x * input_axis_.x + input_axis_.y * input_axis_.y);
    if (length > 1.0F) {
        input_axis_.x /= length;
        input_axis_.y /= length;
    }
}

void Runtime::set_jump_pressed(bool pressed) noexcept { jump_pressed_ = pressed; }
void Runtime::set_stance_pressed(bool crouch, bool crawl) noexcept {
    crouch_pressed_ = crouch;
    crawl_pressed_ = crawl;
}
void Runtime::set_gait_pressed(bool walk, bool sprint) noexcept {
    walk_pressed_ = walk;
    sprint_pressed_ = sprint;
}
void Runtime::set_melee_pressed(bool pressed) noexcept { melee_pressed_ = pressed; }
void Runtime::set_fighting_actions(bool attack, bool guard, bool throw_action) noexcept {
    fighting_attack_pressed_ = attack;
    fighting_guard_pressed_ = guard;
    fighting_throw_pressed_ = throw_action;
}
void Runtime::set_fighting_opponent_controls(float move_x, bool jump, bool attack, bool guard,
                                             bool throw_action, bool active) noexcept {
    fighting_opponent_move_x_ = std::isfinite(move_x) ? std::clamp(move_x, -1.0F, 1.0F) : 0.0F;
    fighting_opponent_jump_pressed_ = jump;
    fighting_opponent_attack_pressed_ = attack;
    fighting_opponent_guard_pressed_ = guard;
    fighting_opponent_throw_pressed_ = throw_action;
    fighting_opponent_controls_active_ = active;
}
void Runtime::set_vehicle_controls(float throttle, float brake, float steering) noexcept {
    vehicle_throttle_ = std::isfinite(throttle) ? std::clamp(throttle, -1.0F, 1.0F) : 0.0F;
    vehicle_brake_ = std::isfinite(brake) ? std::clamp(brake, 0.0F, 1.0F) : 0.0F;
    vehicle_steering_ = std::isfinite(steering) ? std::clamp(steering, -1.0F, 1.0F) : 0.0F;
    vehicle_controls_explicit_ = true;
}
void Runtime::set_vehicle_actions(bool handbrake, bool headlights, bool reset) noexcept {
    vehicle_handbrake_pressed_ = handbrake;
    vehicle_headlights_pressed_ = headlights;
    vehicle_reset_pressed_ = reset;
}
void Runtime::set_xr_actions(bool teleport, bool grab) noexcept {
    xr_teleport_pressed_ = teleport;
    xr_grab_pressed_ = grab;
}
void Runtime::set_ar_actions(bool place, bool reset) noexcept {
    ar_place_pressed_ = place;
    ar_reset_pressed_ = reset;
}
void Runtime::set_combat_actions(bool primary, bool reload, bool aim) noexcept {
    primary_action_pressed_ = primary;
    reload_pressed_ = reload;
    combat_aim_pressed_ = aim;
}
void Runtime::set_combat_weapon_switch(int direction) noexcept {
    combat_weapon_switch_direction_ = direction > 0 ? 1 : (direction < 0 ? -1 : 0);
}
void Runtime::set_aim_axis(float x, float y) noexcept {
    cursor_axis_.x = std::isfinite(x) ? std::clamp(x, -1.0F, 1.0F) : 0.0F;
    cursor_axis_.y = std::isfinite(y) ? std::clamp(y, -1.0F, 1.0F) : 0.0F;
    aim_axis_ = cursor_axis_;
    const float length = std::hypot(aim_axis_.x, aim_axis_.y);
    if (length > 1.0e-5F) { aim_axis_.x /= length; aim_axis_.y /= length; }
}
void Runtime::set_interaction_actions(bool flashlight, bool interact) noexcept {
    flashlight_pressed_ = flashlight;
    interact_pressed_ = interact;
}
void Runtime::set_combat_mobility_actions(bool target_lock, bool dodge) noexcept {
    target_lock_pressed_ = target_lock;
    dodge_pressed_ = dodge;
}
void Runtime::set_platforming_actions(bool dash, bool drop_through) noexcept {
    dash_pressed_ = dash;
    drop_through_pressed_ = drop_through;
}
void Runtime::set_strategy_actions(bool secondary, float zoom_delta) noexcept {
    secondary_action_pressed_ = secondary;
    strategy_zoom_delta_ = std::isfinite(zoom_delta) ? zoom_delta : 0.0F;
}
void Runtime::set_strategy_control_group(int group, bool assign) noexcept {
    strategy_control_group_pressed_ = group >= 1 && group <= 9 ? group : 0;
    strategy_control_group_assign_ = strategy_control_group_pressed_ != 0 && assign;
}

void Runtime::set_camera_orbit(float yaw_degrees, float pitch_degrees) noexcept {
    if(std::isfinite(yaw_degrees))camera_orbit_yaw_degrees_=std::remainder(static_cast<double>(yaw_degrees),360.0);
    if(std::isfinite(pitch_degrees))camera_orbit_pitch_degrees_=std::clamp(static_cast<double>(pitch_degrees),-60.0,60.0);
}

bool Runtime::set_data_layer_state(const std::string& id, StreamingDataLayerState state) {
    const auto found=world_.streaming_data_layers.find(id);
    if(found==world_.streaming_data_layers.end())return false;
    found->second=state;
    world_.events.push_back("StreamingDataLayerStateChanged:"+id);
    return true;
}

void Runtime::update_world_streaming(double delta_seconds) {
    const auto started=Clock::now();
    profile_.streaming_loaded_cells=profile_.streaming_unloaded_cells=0;
    profile_.streaming_queued_cells=profile_.streaming_dropped_requests=0;
    profile_.streaming_resident_cells=0;
    profile_.streaming_resident_memory_mb=0.0;
    profile_.streaming_io_completed=profile_.streaming_io_failed=profile_.streaming_io_cancelled=0;
    profile_.streaming_io_bytes=0;
    if(world_.streaming_cells.empty()){
        profile_.streaming_ms=0.0;
        return;
    }
    std::vector<StreamingSource> sources;
    const auto append_source=[&](EntityId entity,double loading_range,int priority){
        if(entity==0U||!world_.transforms.contains(entity))return;
        const auto& position=world_.transforms.at(entity).position;
        WorldVector3 velocity{};
        const auto previous=previous_streaming_sources_.find(entity);
        if(previous!=previous_streaming_sources_.end()&&delta_seconds>1.0e-9){
            velocity.x=(position.x-previous->second.x)/delta_seconds;
            velocity.z=(position.z-previous->second.z)/delta_seconds;
        }
        sources.push_back({world_.name(entity),position.x,position.z,loading_range,priority,velocity.x,velocity.z});
        previous_streaming_sources_[entity]=position;
    };
    if(!world_.streaming_sources.empty()){
        for(const auto& source:world_.streaming_sources)
            append_source(source.entity,source.loading_range,source.priority);
    }else{
        EntityId source_entity=0U;
        for(const auto& [entity,camera]:world_.cameras){
            if(camera.active&&world_.transforms.contains(entity)){source_entity=entity;break;}
        }
        if(source_entity==0U){
            for(const auto& [entity,role]:world_.roles){
                if((role=="player"||role=="player_vehicle")&&world_.transforms.contains(entity)){source_entity=entity;break;}
            }
        }
        append_source(source_entity,world_.streaming_loading_range,0);
    }
    const auto receipt=streaming_runtime_.tick(sources,world_.streaming_data_layers,delta_seconds);
    for(const auto& id:receipt.loaded){
        const auto& cell=streaming_runtime_.cells().at(id);
        std::vector<std::filesystem::path> paths;
        for(const auto& asset_id:cell.asset_ids){
            const auto asset=world_.assets.find(asset_id);
            if(asset!=world_.assets.end()&&!asset->second.builtin)
                paths.push_back(asset->second.source);
        }
        if(paths.empty()){
            world_.streaming_cell_residency[id]=true;
            world_.events.push_back("StreamingCellLoaded:"+id);
            ++profile_.streaming_loaded_cells;
        }else{
            world_.streaming_cell_residency[id]=false;
            auto bytes=std::make_shared<std::uint64_t>(0U);
            auto cancelled=std::make_shared<std::atomic_bool>(false);
            auto future=job_system_->submit([paths=std::move(paths),bytes,cancelled]{
                std::array<char,65536> buffer{};
                for(const auto& path:paths){
                    if(cancelled->load(std::memory_order_relaxed))return;
                    std::ifstream stream(path,std::ios::binary);
                    if(!stream)throw std::runtime_error("Could not prefetch streaming asset: "+path.string());
                    while(stream&&!cancelled->load(std::memory_order_relaxed)){stream.read(buffer.data(),static_cast<std::streamsize>(buffer.size()));*bytes+=static_cast<std::uint64_t>(stream.gcount());}
                    if(cancelled->load(std::memory_order_relaxed))return;
                    if(!stream.eof())throw std::runtime_error("Streaming asset prefetch failed: "+path.string());
                }
            },receipt.load_priorities.contains(id)?receipt.load_priorities.at(id):0);
            streaming_load_jobs_.insert_or_assign(id,PendingStreamingLoad{std::move(future),bytes,cancelled,receipt.frame});
            world_.events.push_back("StreamingCellLoadStarted:"+id);
        }
    }
    for(const auto& id:receipt.unloaded){
        world_.streaming_cell_residency[id]=false;
        if(const auto pending=streaming_load_jobs_.find(id);pending!=streaming_load_jobs_.end())pending->second.cancelled->store(true,std::memory_order_relaxed);
        world_.events.push_back("StreamingCellUnloaded:"+id);
    }
    for(auto iterator=streaming_load_jobs_.begin();iterator!=streaming_load_jobs_.end();){
        auto& [id,load]=*iterator;
        if(load.submitted_frame>=receipt.frame||load.future.wait_for(std::chrono::seconds(0))!=std::future_status::ready){++iterator;continue;}
        const bool still_requested=streaming_runtime_.resident(id);
        try{
            load.future.get();
            if(load.cancelled->load(std::memory_order_relaxed)||!still_requested){++profile_.streaming_io_cancelled;world_.events.push_back("StreamingCellLoadCancelled:"+id);iterator=streaming_load_jobs_.erase(iterator);continue;}
            profile_.streaming_io_bytes+=*load.bytes;++profile_.streaming_io_completed;
            if(still_requested){world_.streaming_cell_residency[id]=true;world_.events.push_back("StreamingCellLoaded:"+id);++profile_.streaming_loaded_cells;}
        }catch(const std::exception& exception){
            ++profile_.streaming_io_failed;world_.streaming_cell_residency[id]=false;
            world_.events.push_back("StreamingCellLoadFailed:"+id+":"+exception.what());
            streaming_runtime_.invalidate(id);
        }
        iterator=streaming_load_jobs_.erase(iterator);
    }
    for(const auto& [id,cell]:streaming_runtime_.cells()){
        if(!cell.resident)world_.streaming_cell_residency[id]=false;
        const bool layers_loaded=std::all_of(cell.data_layers.begin(),cell.data_layers.end(),[this](const std::string& layer){const auto found=world_.streaming_data_layers.find(layer);return found!=world_.streaming_data_layers.end()&&found->second!=StreamingDataLayerState::unloaded;});
        world_.streaming_cell_layers_loaded[id]=layers_loaded;
        const bool active=world_.streaming_cell_residency[id]&&std::all_of(cell.data_layers.begin(),cell.data_layers.end(),[this](const std::string& layer){const auto found=world_.streaming_data_layers.find(layer);return found!=world_.streaming_data_layers.end()&&found->second==StreamingDataLayerState::activated;});
        const bool was_active=world_.streaming_cell_activation[id];
        world_.streaming_cell_activation[id]=active;
        if(active&&!was_active)world_.events.push_back("StreamingCellActivated:"+id);
        if(!active&&was_active)world_.events.push_back("StreamingCellDeactivated:"+id);
    }
    profile_.streaming_unloaded_cells=receipt.unloaded.size();
    for(const auto& [id,resident]:world_.streaming_cell_residency)if(resident){++profile_.streaming_resident_cells;profile_.streaming_resident_memory_mb+=streaming_runtime_.cells().at(id).memory_mb;}
    profile_.streaming_queued_cells=receipt.queued.size();
    profile_.streaming_dropped_requests=receipt.dropped_requests;
    profile_.streaming_io_pending=streaming_load_jobs_.size();
    profile_.streaming_ms=milliseconds(started,Clock::now());
}

void Runtime::spawn_surface_mark(const WorldVector3& point, const WorldVector3& normal,
                                 const TcGraphVector3& color, double size,
                                 double lifetime_seconds, std::size_t maximum_marks) {
    maximum_marks = std::max<std::size_t>(1U, maximum_marks);
    while (surface_marks_.size() >= maximum_marks) {
        world_.destroy_entity(surface_marks_.front().entity);
        surface_marks_.erase(surface_marks_.begin());
    }
    const auto entity = world_.create_entity(
        "__tc_surface_mark_" + std::to_string(++surface_mark_sequence_));
    const auto unit_normal = normalize(normal, {0.0, 1.0, 0.0});
    auto& transform = world_.transforms.at(entity);
    transform.position = add(point, scale(unit_normal, 0.006));
    const float mark_size = static_cast<float>(std::clamp(size, 0.01, 3.0));
    const float thickness = std::max(0.002F, mark_size * 0.025F);
    if (std::fabs(unit_normal.x) >= std::fabs(unit_normal.y) &&
        std::fabs(unit_normal.x) >= std::fabs(unit_normal.z))
        transform.scale = {thickness, mark_size, mark_size};
    else if (std::fabs(unit_normal.z) >= std::fabs(unit_normal.y))
        transform.scale = {mark_size, mark_size, thickness};
    else
        transform.scale = {mark_size, thickness, mark_size};
    Renderable renderable{};
    renderable.mesh_asset = "builtin:cube";
    renderable.material_asset = "builtin:default_pbr";
    renderable.base_color = color;
    renderable.roughness = 0.88F;
    renderable.metallic = 0.0F;
    renderable.casts_shadow = false;
    world_.renderables[entity] = std::move(renderable);
    surface_marks_.push_back({entity, std::clamp(lifetime_seconds, 0.05, 300.0)});
}

void Runtime::publish_damage_stimulus(EntityId attacker, EntityId target, double damage,
                                      const WorldVector3& hit_point) {
    if (target == 0U) return;
    const std::string target_name = world_.name(target);
    const WorldVector3 source = attacker != 0U && world_.transforms.contains(attacker)
        ? world_.transforms.at(attacker).position : hit_point;
    world_.variables[target_name + ".damage_stimulus_sequence"] += 1.0;
    world_.variables[target_name + ".damage_source_entity"] = static_cast<double>(attacker);
    world_.variables[target_name + ".damage_source_x"] = source.x;
    world_.variables[target_name + ".damage_source_y"] = source.y;
    world_.variables[target_name + ".damage_source_z"] = source.z;
    world_.variables[target_name + ".damage_hit_x"] = hit_point.x;
    world_.variables[target_name + ".damage_hit_y"] = hit_point.y;
    world_.variables[target_name + ".damage_hit_z"] = hit_point.z;
    world_.variables[target_name + ".damage_stimulus_strength"] = std::max(0.0, damage);
}

std::size_t Runtime::restore_combat_body_zones(EntityId target, const std::string& target_name) {
    std::vector<EntityId> restored;
    for (const auto& [source, owner] : combat_hidden_zone_owners_) {
        if (owner != target) continue;
        if (world_.transforms.contains(source))
            world_.renderables[source] = combat_hidden_zone_renderables_.at(source);
        if (const auto cap = combat_wound_caps_.find(source); cap != combat_wound_caps_.end())
            world_.destroy_entity(cap->second);
        const auto zone = combat_hidden_zone_ids_.find(source);
        if (zone != combat_hidden_zone_ids_.end())
            world_.variables[target_name + ".zone_disabled." + zone->second] = 0.0;
        restored.push_back(source);
    }
    for (const auto source : restored) {
        combat_hidden_zone_renderables_.erase(source);
        combat_hidden_zone_owners_.erase(source);
        combat_hidden_zone_ids_.erase(source);
        combat_wound_caps_.erase(source);
    }
    world_.variables[target_name + ".restored_body_zone_count"] =
        static_cast<double>(restored.size());
    return restored.size();
}

void Runtime::tick(float delta_seconds) {
    const auto run_phase=[](const char* name,auto&& operation){
        try{operation();}
        catch(const std::exception& exception){throw std::runtime_error(std::string("Runtime ")+name+" phase failed: "+exception.what());}
        catch(...){throw std::runtime_error(std::string("Runtime ")+name+" phase failed with an unknown exception.");}
    };
    const auto frame_start = Clock::now();
    const auto graph_start = Clock::now();
    profile_.character_sweep_queries = 0;
    profile_.character_sweep_hits = 0;
    world_.index_character_colliders();
    update_world_streaming(delta_seconds);
    for (auto& mark : surface_marks_) {
        mark.remaining_seconds -= std::max(0.0F, delta_seconds);
        if (mark.remaining_seconds <= 0.0) world_.destroy_entity(mark.entity);
    }
    std::erase_if(surface_marks_, [](const auto& mark) {
        return mark.remaining_seconds <= 0.0;
    });
    for (const auto& [source, cap] : combat_wound_caps_) {
        if (world_.transforms.contains(source) && world_.transforms.contains(cap))
            world_.transforms.at(cap) = world_.transforms.at(source);
    }
    for (auto& part : detached_body_parts_) {
        part.remaining_seconds -= std::max(0.0F, delta_seconds);
        if (part.remaining_seconds <= 0.0) world_.destroy_entity(part.entity);
    }
    std::erase_if(detached_body_parts_, [](const auto& part) {
        return part.remaining_seconds <= 0.0;
    });
    release_missing_characters();
    for (auto& [id, motion] : character_motion_) {
        motion.locomotion_entity_ = 0;
        motion.markers_.clear();
    }
    run_phase("graph",[&]{
        water_active_=update_terrain_waves(world_,delta_seconds,false);
        // Read simultaneous goals before moving anyone, so graph iteration
        // order doesn't decide which character can pass through a gap.
        for (auto& [_, route] : crowd_routes_) route.requested = false;
        collect_crowd_goals_ = world_.navigation_settings.enabled &&
            !world_.navigation_agents.empty() && world_.navigation_links.empty();
        for (const auto id : shuttles_)
            transit::advance(world_,id,initial_decks_.at(id),std::max(0.f,delta_seconds));
        for (auto& [_, rig] : world_.vehicle_rigs)
            rig.throttle = rig.steering = rig.brake = rig.handbrake = 0.;
        if (interact_pressed_ && !interact_was_pressed_ && !world_.on_interact.empty())
            execute(world_.on_interact, delta_seconds);
        execute(world_.tick, delta_seconds);
        collect_crowd_goals_ = false;
        refresh_terrain_meshes();
        if (!crowd_routes_.empty()) advance_crowd(std::max(0.0F, delta_seconds));
    });
    run_phase("eye adaptation", [&] {
        double scene_luminance = 0.0;
        for (const auto& [entity, light] : world_.lights) {
            (void)entity;
            if (!light.enabled) continue;
            const double color_luminance = 0.2126 * light.color.x + 0.7152 * light.color.y + 0.0722 * light.color.z;
            scene_luminance += std::max(0.0F, light.intensity) * std::max(0.0, color_luminance);
        }
        const double bright_response = scene_luminance / (scene_luminance + 2.0);
        const float seconds = std::max(0.0F, delta_seconds);
        for (auto& [entity, renderable] : world_.renderables) {
            (void)entity;
            if (renderable.surface_role != "eye_iris") continue;
            const float target = static_cast<float>(
                renderable.pupil_max_radius
                + (renderable.pupil_min_radius - renderable.pupil_max_radius) * bright_response);
            const float alpha = 1.0F - std::exp(-renderable.pupil_adaptation_speed * seconds);
            renderable.pupil_radius += (target - renderable.pupil_radius) * alpha;
            renderable.pupil_radius = std::clamp(
                renderable.pupil_radius, renderable.pupil_min_radius, renderable.pupil_max_radius);
        }
    });
    run_phase("ragdoll",[&]{update_ragdoll_lifecycle(std::max(0.0F, delta_seconds));});
    bool deferred = false;
    run_phase("animation", [&] {
        release_missing_characters();
        // Only the controllers with active physical consumers need a
        // pre-simulation pose. A ragdoll in a crowd must not double every
        // other character's animation work.
        std::unordered_set<std::string> driven;
        for(const auto& binding:world_.physical_animation_bindings)
            if(!binding.character_root) driven.insert(binding.skeleton_id);
        if (character_motion_.empty()) evaluate_animation(preview_motion_, delta_seconds);
        for (auto& [id, motion] : character_motion_) {
            const auto clip = world_.animation_clips.find(motion.active_animation_id_);
            // Bodyless walkers finish moving in the graph phase, before
            // physics runs. A second stride measurement here would see zero.
            motion.match_travel_ = motion.locomotion_entity_ && !crowd_routes_.contains(id) &&
                                   clip != world_.animation_clips.end() &&
                                   clip->second.reference_speed > 0.0 && !ragdoll_locks_character(id);
            if (motion.match_travel_) {
                deferred = true;
                motion.step_start_ = world_.transforms.at(id).position;
            }
            // Only physics and groom simulation can consume a pre-simulation
            // pose. Otherwise sample the distance-driven clip once, after travel.
            if (!motion.match_travel_ || driven.contains(motion.skeleton_id_) ||
                !world_.groom_simulations.empty())
                evaluate_animation(motion, motion.match_travel_ ? 0.0 : delta_seconds);
        }
        apply_stand_up_poses();
        if (!deferred || !driven.empty() || !world_.groom_simulations.empty())
            apply_facial_joint_drives();
    });
    run_phase("physical animation",[&]{apply_physical_animation_drives(delta_seconds);});
    const auto graph_end = Clock::now();
    const double step_seconds=static_cast<double>(delta_seconds) * std::max(0.0, world_.simulation_settings.time_scale);
    run_phase("simulation",[&]{simulate(step_seconds);});
    world_.advance_environment(step_seconds);
    if (spatial_match_.active) run_phase("spatial match", [&]{ update_spatial_match(delta_seconds); });
    run_phase("trigger overlaps",[&]{update_trigger_overlaps();});
    for (const auto& [volume_id, role] : world_.roles) {
        if (role != "reset_volume" || !world_.transforms.contains(volume_id) || !world_.colliders.contains(volume_id)) continue;
        for (const auto& [player_id, spawn] : spawn_transforms_) {
            const auto pawn_role = world_.roles.find(player_id);
            if (pawn_role == world_.roles.end() ||
                (pawn_role->second != "player" && pawn_role->second != "player_vehicle")) continue;
            if (!world_.transforms.contains(player_id) || !world_.colliders.contains(player_id)) continue;
            if (!trigger_overlaps_.contains({volume_id, player_id})) continue;
            world_.transforms.at(player_id) = spawn;
            if (auto body = world_.rigid_bodies.find(player_id); body != world_.rigid_bodies.end()) {
                body->second.velocity = {};
                body->second.angular_velocity = {};
                body->second.sleeping = false;
            }
            if (auto rig = world_.vehicle_rigs.find(player_id); rig != world_.vehicle_rigs.end())
                vehicle::reset(rig->second);
            character_was_grounded_[player_id] = true;
            character_jump_start_seconds_[player_id] = 0.0;
            character_land_seconds_[player_id] = 0.0;
            character_landing_grace_seconds_[player_id] = 0.0;
            character_melee_seconds_[player_id] = 0.0;
            if (auto found = character_motion_.find(player_id); found != character_motion_.end()) {
                auto& motion = found->second;
                // A respawn ends the lock, but the boot's fitted vertices are
                // still valid. Never reread the skin assets during a reset.
                auto& feet = motion.foot_placement_;
                auto serials = feet.plant_serial;
                SoleGeometry soles = std::move(feet);
                feet = {};
                static_cast<SoleGeometry&>(feet) = std::move(soles);
                feet.plant_serial = serials;
                motion.match_travel_ = false;
                motion.previous_animation_id_.clear();
                motion.animation_time_seconds_ = 0.0;
                motion.animation_blend_elapsed_seconds_ = motion.animation_blend_duration_seconds_ = 0.0;
                if (!motion.idle_clip_.empty()) motion.active_animation_id_ = motion.idle_clip_;
                evaluate_animation(motion, 0.0);
            }
            world_.events.push_back("CharacterReset:" + world_.name(player_id));
        }
    }
    run_phase("attachments", [&]{
        if (!world_.ground_tracks.empty()) world_.refresh_ground_tracks(std::max(0.f, delta_seconds));
        // Sample at the corrected pose so wheel renderers and their children
        // never lag a substep behind the chassis.
        update_vehicle_wheels(0.);
        update_entity_attachments(world_);
    });
    run_phase("Groom simulation", [&] {
        const auto groom_started = Clock::now();
        profile_.groom_simulated_entities = 0U;
        profile_.groom_collision_corrections = 0U;
        const double frame_seconds = std::clamp(static_cast<double>(delta_seconds), 0.0, 0.1);
        for (auto& [entity, simulation] : world_.groom_simulations) {
            auto transform = world_.transforms.find(entity);
            auto renderable = world_.renderables.find(entity);
            if (transform == world_.transforms.end() || renderable == world_.renderables.end()) continue;
            if (!simulation.enabled || frame_seconds <= 0.0) {
                renderable->second.groom_previous_displacement = renderable->second.groom_displacement;
                renderable->second.groom_displacement = {};
                continue;
            }
            ++profile_.groom_simulated_entities;
            const auto position = transform->second.position;
            if (!simulation.initialized) {
                simulation.previous_position = position;
                simulation.initialized = true;
                renderable->second.groom_displacement = {};
                continue;
            }
            const auto parent_velocity = scale(
                add(position, scale(simulation.previous_position, -1.0)), 1.0 / frame_seconds);
            const auto parent_acceleration = scale(
                add(parent_velocity, scale(simulation.previous_velocity, -1.0)), 1.0 / frame_seconds);
            simulation.previous_position = position;
            simulation.previous_velocity = parent_velocity;

            const double response = simulation.solver == "position_based" ? 0.012 : 0.009;
            WorldVector3 target{
                std::clamp(-parent_acceleration.x * response, -0.3, 0.3),
                std::clamp(-parent_acceleration.y * response - 0.035 * simulation.gravity_scale, -0.3, 0.3),
                std::clamp(-parent_acceleration.z * response, -0.3, 0.3),
            };
            const int substeps = std::clamp(static_cast<int>(std::ceil(frame_seconds / (1.0 / 120.0))), 1, 12);
            const double step = frame_seconds / static_cast<double>(substeps);
            const double frequency = 5.0 + 23.0 * simulation.bend_stiffness;
            const double damping = 3.0 + 22.0 * simulation.damping;
            for (int substep = 0; substep < substeps; ++substep) {
                const auto spring = scale(add(target, scale(simulation.displacement, -1.0)), frequency * frequency);
                simulation.velocity = add(simulation.velocity, scale(spring, step));
                simulation.velocity = scale(simulation.velocity, std::exp(-damping * step));
                simulation.displacement = add(simulation.displacement, scale(simulation.velocity, step));
            }
            const auto skin = world_.skin_bindings.find(renderable->second.skin_binding);
            const Skeleton* skeleton = nullptr;
            if (skin != world_.skin_bindings.end()) {
                const auto found = world_.skeletons.find(skin->second.skeleton_id);
                if (found != world_.skeletons.end()) skeleton = &found->second;
            }
            const WorldVector3 scaled_tip{
                simulation.representative_tip.x * transform->second.scale.x,
                simulation.representative_tip.y * transform->second.scale.y,
                simulation.representative_tip.z * transform->second.scale.z,
            };
            const auto base_tip = add(
                transform->second.position,
                rotate_local_vector(scaled_tip, transform->second.rotation));
            const auto collision_tip = [&simulation, &base_tip]() {
                return add(base_tip, simulation.displacement);
            };
            const auto reject_inward_velocity = [&simulation](const WorldVector3& normal) {
                const double inward_velocity = simulation.velocity.x * normal.x
                    + simulation.velocity.y * normal.y + simulation.velocity.z * normal.z;
                if (inward_velocity < 0.0)
                    simulation.velocity = add(
                        simulation.velocity, scale(normal, -inward_velocity));
            };
            for (const auto& sphere : simulation.collision_spheres) {
                WorldVector3 center = add(
                    transform->second.position,
                    rotate_local_vector({
                        sphere.local_center.x * transform->second.scale.x,
                        sphere.local_center.y * transform->second.scale.y,
                        sphere.local_center.z * transform->second.scale.z,
                    }, transform->second.rotation));
                if (!sphere.joint_id.empty() && skeleton != nullptr) {
                    const auto joint = skeleton->joint_indices.find(sphere.joint_id);
                    if (joint != skeleton->joint_indices.end()) {
                        const auto& matrix = skeleton->joints[joint->second].world;
                        center = {
                            sphere.local_center.x * matrix[0] + sphere.local_center.y * matrix[4]
                                + sphere.local_center.z * matrix[8] + matrix[12],
                            sphere.local_center.x * matrix[1] + sphere.local_center.y * matrix[5]
                                + sphere.local_center.z * matrix[9] + matrix[13],
                            sphere.local_center.x * matrix[2] + sphere.local_center.y * matrix[6]
                                + sphere.local_center.z * matrix[10] + matrix[14],
                        };
                    }
                }
                const auto tip = collision_tip();
                auto separation = add(tip, scale(center, -1.0));
                double distance = std::sqrt(
                    separation.x * separation.x + separation.y * separation.y
                    + separation.z * separation.z);
                if (distance >= sphere.radius) continue;
                if (distance < 1.0e-8) {
                    separation = {0.0, 1.0, 0.0};
                    distance = 0.0;
                } else {
                    separation = scale(separation, 1.0 / distance);
                }
                simulation.displacement = add(
                    simulation.displacement, scale(separation, sphere.radius - distance));
                reject_inward_velocity(separation);
                ++profile_.groom_collision_corrections;
            }
            for (const auto& sdf : simulation.collision_sdfs) {
                if (!sdf.distances || sdf.distances->empty()) continue;
                const Matrix4* joint_matrix = nullptr;
                if (!sdf.joint_id.empty() && skeleton != nullptr) {
                    const auto joint = skeleton->joint_indices.find(sdf.joint_id);
                    if (joint != skeleton->joint_indices.end())
                        joint_matrix = &skeleton->joints[joint->second].world;
                }
                const auto tip = collision_tip();
                WorldVector3 local_tip{};
                if (joint_matrix != nullptr) {
                    const auto& matrix = *joint_matrix;
                    const WorldVector3 delta{
                        tip.x - matrix[12], tip.y - matrix[13], tip.z - matrix[14],
                    };
                    local_tip = {
                        delta.x * matrix[0] + delta.y * matrix[1] + delta.z * matrix[2],
                        delta.x * matrix[4] + delta.y * matrix[5] + delta.z * matrix[6],
                        delta.x * matrix[8] + delta.y * matrix[9] + delta.z * matrix[10],
                    };
                } else {
                    const auto basis_x = rotate_local_vector({1.0, 0.0, 0.0}, transform->second.rotation);
                    const auto basis_y = rotate_local_vector({0.0, 1.0, 0.0}, transform->second.rotation);
                    const auto basis_z = rotate_local_vector({0.0, 0.0, 1.0}, transform->second.rotation);
                    const auto delta = add(tip, scale(transform->second.position, -1.0));
                    local_tip = {
                        (delta.x * basis_x.x + delta.y * basis_x.y + delta.z * basis_x.z)
                            / std::max(1.0e-8F, std::abs(transform->second.scale.x)),
                        (delta.x * basis_y.x + delta.y * basis_y.y + delta.z * basis_y.z)
                            / std::max(1.0e-8F, std::abs(transform->second.scale.y)),
                        (delta.x * basis_z.x + delta.y * basis_z.y + delta.z * basis_z.z)
                            / std::max(1.0e-8F, std::abs(transform->second.scale.z)),
                    };
                }
                local_tip = add(local_tip, scale(sdf.local_center, -1.0));
                if (std::abs(local_tip.x) > sdf.half_extents.x
                    || std::abs(local_tip.y) > sdf.half_extents.y
                    || std::abs(local_tip.z) > sdf.half_extents.z)
                    continue;
                const auto sample = [&sdf](WorldVector3 point) {
                    const auto& dimensions = sdf.dimensions;
                    const auto grid_axis = [](double value, double extent, std::uint32_t count) {
                        return std::clamp(
                            (value / extent * 0.5 + 0.5) * static_cast<double>(count - 1U),
                            0.0, static_cast<double>(count - 1U));
                    };
                    const double gx = grid_axis(point.x, sdf.half_extents.x, dimensions[0]);
                    const double gy = grid_axis(point.y, sdf.half_extents.y, dimensions[1]);
                    const double gz = grid_axis(point.z, sdf.half_extents.z, dimensions[2]);
                    const auto x0 = static_cast<std::uint32_t>(std::floor(gx));
                    const auto y0 = static_cast<std::uint32_t>(std::floor(gy));
                    const auto z0 = static_cast<std::uint32_t>(std::floor(gz));
                    const auto x1 = std::min(x0 + 1U, dimensions[0] - 1U);
                    const auto y1 = std::min(y0 + 1U, dimensions[1] - 1U);
                    const auto z1 = std::min(z0 + 1U, dimensions[2] - 1U);
                    const double tx = gx - x0, ty = gy - y0, tz = gz - z0;
                    const auto at = [&sdf, &dimensions](std::uint32_t x, std::uint32_t y, std::uint32_t z) {
                        const std::size_t index = static_cast<std::size_t>(x)
                            + static_cast<std::size_t>(dimensions[0]) * (
                                static_cast<std::size_t>(y)
                                + static_cast<std::size_t>(dimensions[1]) * z);
                        return static_cast<double>((*sdf.distances)[index]);
                    };
                    const auto mix = [](double a, double b, double t) { return a + (b - a) * t; };
                    const double z0_value = mix(
                        mix(at(x0, y0, z0), at(x1, y0, z0), tx),
                        mix(at(x0, y1, z0), at(x1, y1, z0), tx), ty);
                    const double z1_value = mix(
                        mix(at(x0, y0, z1), at(x1, y0, z1), tx),
                        mix(at(x0, y1, z1), at(x1, y1, z1), tx), ty);
                    return mix(z0_value, z1_value, tz);
                };
                const double signed_distance = sample(local_tip);
                if (signed_distance >= 0.0) continue;
                const WorldVector3 spacing{
                    2.0 * sdf.half_extents.x / static_cast<double>(sdf.dimensions[0] - 1U),
                    2.0 * sdf.half_extents.y / static_cast<double>(sdf.dimensions[1] - 1U),
                    2.0 * sdf.half_extents.z / static_cast<double>(sdf.dimensions[2] - 1U),
                };
                const auto bounded = [&sdf](WorldVector3 point) {
                    point.x = std::clamp(point.x, -sdf.half_extents.x, sdf.half_extents.x);
                    point.y = std::clamp(point.y, -sdf.half_extents.y, sdf.half_extents.y);
                    point.z = std::clamp(point.z, -sdf.half_extents.z, sdf.half_extents.z);
                    return point;
                };
                WorldVector3 local_normal{
                    sample(bounded(add(local_tip, {spacing.x, 0.0, 0.0})))
                        - sample(bounded(add(local_tip, {-spacing.x, 0.0, 0.0}))),
                    sample(bounded(add(local_tip, {0.0, spacing.y, 0.0})))
                        - sample(bounded(add(local_tip, {0.0, -spacing.y, 0.0}))),
                    sample(bounded(add(local_tip, {0.0, 0.0, spacing.z})))
                        - sample(bounded(add(local_tip, {0.0, 0.0, -spacing.z}))),
                };
                const double normal_length = std::sqrt(
                    local_normal.x * local_normal.x + local_normal.y * local_normal.y
                    + local_normal.z * local_normal.z);
                if (normal_length <= 1.0e-10) local_normal = {0.0, 1.0, 0.0};
                else local_normal = scale(local_normal, 1.0 / normal_length);
                WorldVector3 world_normal{};
                if (joint_matrix != nullptr) {
                    const auto& matrix = *joint_matrix;
                    world_normal = {
                        local_normal.x * matrix[0] + local_normal.y * matrix[4] + local_normal.z * matrix[8],
                        local_normal.x * matrix[1] + local_normal.y * matrix[5] + local_normal.z * matrix[9],
                        local_normal.x * matrix[2] + local_normal.y * matrix[6] + local_normal.z * matrix[10],
                    };
                } else {
                    world_normal = rotate_local_vector(local_normal, transform->second.rotation);
                }
                const double world_normal_length = std::sqrt(
                    world_normal.x * world_normal.x + world_normal.y * world_normal.y
                    + world_normal.z * world_normal.z);
                if (world_normal_length <= 1.0e-10) world_normal = {0.0, 1.0, 0.0};
                else world_normal = scale(world_normal, 1.0 / world_normal_length);
                simulation.displacement = add(
                    simulation.displacement, scale(world_normal, -signed_distance));
                reject_inward_velocity(world_normal);
                ++profile_.groom_collision_corrections;
            }
            // A bounded root-shell constraint prevents secondary motion from
            // folding ribbons through the attachment surface. It is a cheap,
            // deterministic collision guard, not a claim of mesh/SDF hair collision.
            if (simulation.displacement.y < -simulation.collision_radius) {
                simulation.displacement.y = -simulation.collision_radius;
                simulation.velocity.y = std::max(0.0, simulation.velocity.y);
                ++profile_.groom_collision_corrections;
            }
            const double length = std::sqrt(
                simulation.displacement.x * simulation.displacement.x
                + simulation.displacement.y * simulation.displacement.y
                + simulation.displacement.z * simulation.displacement.z);
            if (length > simulation.maximum_displacement) {
                simulation.displacement = scale(simulation.displacement, simulation.maximum_displacement / length);
                simulation.velocity = scale(simulation.velocity, 0.25);
                ++profile_.groom_collision_corrections;
            }
            renderable->second.groom_previous_displacement = renderable->second.groom_displacement;
            renderable->second.groom_displacement = {
                static_cast<float>(simulation.displacement.x),
                static_cast<float>(simulation.displacement.y),
                static_cast<float>(simulation.displacement.z),
            };
        }
        profile_.groom_simulation_ms = milliseconds(groom_started, Clock::now());
    });
    double deferred_animation_ms=0.0;
    if (deferred) {
        const auto animation_start = Clock::now();
        run_phase("deferred animation", [&] {
            for (auto& [id, motion] : character_motion_) {
                if (!motion.match_travel_ || !world_.transforms.contains(id)) continue;
                const auto& finish = world_.transforms.at(id);
                const auto travel = subtract(finish.position, motion.step_start_);
                const double speed = delta_seconds > 0.0F
                    ? distance_along_ground(id, travel.x, travel.z) / delta_seconds : 0.0;
                const auto terrain = terrain_characters_.find(id);
                const bool supported = terrain != terrain_characters_.end();
                const double stride = supported ? terrain->second.stride_scale : 1.0;
                const auto& clip = world_.animation_clips.at(motion.active_animation_id_);
                motion.animation_playback_speed_ = std::clamp(
                    speed / (blended_gait_speed(motion, clip) * stride), 0.0, supported ? 6.0 : 3.0);
                if (speed > 1.0e-6 && !motion.locomotion_heading_joint_.empty())
                    motion.locomotion_heading_degrees_ = finish.rotation.y;
                evaluate_animation(motion, delta_seconds);
            }
            apply_facial_joint_drives();
        });
        deferred_animation_ms = milliseconds(animation_start, Clock::now());
    }
    for (auto& widget : world_.ui_widgets) {
        if (widget.binding.empty()) continue;
        const auto value = world_.variables.find(widget.binding);
        if (value == world_.variables.end()) continue;
        std::ostringstream text;
        text.imbue(std::locale::classic());
        text << widget.binding_prefix;
        if (widget.binding_value_format == "clock") {
            // Round the entire clock first, so 59.9998 at millisecond precision
            // carries into the next minute rather than displaying 0:60.000.
            const bool countdown = widget.binding_precision == 0 &&
                ((spatial_match_.player != 0U && widget.binding == "game.time") ||
                 widget.binding.ends_with(".match_remaining"));
            const double units = widget.binding_precision > 0 ? std::pow(10.0, widget.binding_precision) : 1.0;
            const double elapsed = std::max(0.0, value->second);
            const double ticks = countdown ? std::ceil(elapsed) : std::round(elapsed * units);
            const auto minutes = static_cast<long long>(ticks / (60.0 * units));
            const double remainder = (ticks - static_cast<double>(minutes) * 60.0 * units) / units;
            text << minutes << ':' << std::setw(2 + (widget.binding_precision > 0 ? widget.binding_precision + 1 : 0))
                 << std::setfill('0') << std::fixed << std::setprecision(widget.binding_precision) << remainder;
        } else {
            text << std::fixed << std::setprecision(widget.binding_precision) << value->second;
        }
        if (!widget.secondary_binding.empty()) {
            const auto secondary = world_.variables.find(widget.secondary_binding);
            if (secondary != world_.variables.end()) text << widget.binding_separator << secondary->second;
        }
        text << widget.binding_suffix;
        widget.text = text.str();
    }
    jump_was_pressed_ = jump_pressed_;
    melee_was_pressed_ = melee_pressed_;
    fighting_attack_was_pressed_ = fighting_attack_pressed_;
    fighting_throw_was_pressed_ = fighting_throw_pressed_;
    fighting_opponent_jump_was_pressed_ = fighting_opponent_jump_pressed_;
    fighting_opponent_attack_was_pressed_ = fighting_opponent_attack_pressed_;
    fighting_opponent_throw_was_pressed_ = fighting_opponent_throw_pressed_;
    vehicle_headlights_was_pressed_ = vehicle_headlights_pressed_;
    vehicle_reset_was_pressed_ = vehicle_reset_pressed_;
    xr_teleport_was_pressed_ = xr_teleport_pressed_;
    xr_grab_was_pressed_ = xr_grab_pressed_;
    ar_place_was_pressed_ = ar_place_pressed_;
    ar_reset_was_pressed_ = ar_reset_pressed_;
    reload_was_pressed_ = reload_pressed_;
    flashlight_was_pressed_ = flashlight_pressed_;
    interact_was_pressed_ = interact_pressed_;
    primary_action_was_pressed_ = primary_action_pressed_;
    target_lock_was_pressed_ = target_lock_pressed_;
    dodge_was_pressed_ = dodge_pressed_;
    dash_was_pressed_ = dash_pressed_;
    drop_through_was_pressed_ = drop_through_pressed_;
    secondary_action_was_pressed_ = secondary_action_pressed_;
    combat_weapon_switch_direction_ = 0;
    strategy_zoom_delta_ = 0.0F;
    run_phase("physical pose blend", [&] {
        blend_physical_animation_pose();
        if (!ragdoll_states_.empty()) {
            support_recovering_limbs();
            support_fallen_skin();
        }
    });
    const auto foot_start=Clock::now();
    run_phase("foot placement", [&] {
        foot_contacts_.clear();
        for (auto& [id, motion] : character_motion_) {
            if (!motion.locomotion_entity_ || !world_.transforms.contains(id)) continue;
            if (ragdoll_locks_character(id)) {
                const auto* state = ragdoll_diagnostic(motion.skeleton_id_,id);
                if (!state || !state->procedural_get_up || state->phase != RagdollPhase::getting_up ||
                    state->phase_alpha < .70) continue;
            }
            const auto first = foot_contacts_.size();
            // Grounding rebuilds the pelvis subtree from local channels. Include
            // evaluated facial joints in that rebuild without accumulating deltas
            // in the source animation when the same frame is evaluated again.
            const auto face = world_.facial_poses.find(motion.skeleton_id_);
            if (face != world_.facial_poses.end() && !face->second.joint_overrides.empty()) {
                auto& rig = world_.skeletons.at(motion.skeleton_id_);
                auto& overrides = face->second.joint_overrides;
                for (auto& [index, local] : overrides) std::swap(rig.joints[index].local, local);
                place_locomotion_feet(delta_seconds, motion);
                for (auto& [index, local] : overrides) std::swap(rig.joints[index].local, local);
            } else {
                place_locomotion_feet(delta_seconds, motion);
            }
            for (auto i = first; i < foot_contacts_.size(); ++i) foot_contacts_[i].actor_id = id;
        }
    });
    profile_.foot_placement_ms=milliseconds(foot_start,Clock::now());
    const auto physics_end = Clock::now();
    profile_.frame_ms = milliseconds(frame_start, physics_end);
    profile_.graph_ms = milliseconds(graph_start, graph_end)+deferred_animation_ms+profile_.foot_placement_ms;
    profile_.physics_ms = std::max(0.0,milliseconds(graph_end, physics_end)-deferred_animation_ms-profile_.foot_placement_ms);
    profile_.physics_integration_ms = std::max(
        0.0, profile_.physics_ms - profile_.physics_joint_ms - profile_.physics_collision_ms);
    profile_.maximum_joint_position_error = 0.0;
    for (const auto& diagnostic : physics_joint_diagnostics_) {
        profile_.maximum_joint_position_error = std::max(
            profile_.maximum_joint_position_error, diagnostic.position_error);
    }
    profile_.entities = world_.entities().size();
    profile_.draw_calls = world_.renderables.size();
    profile_.broadphase_pairs = broadphase_pairs_;
    profile_.collision_contacts = collision_contacts_;
    profile_.solver_islands = solver_islands_;
    profile_.sleeping_bodies = static_cast<std::size_t>(std::count_if(
        world_.rigid_bodies.begin(), world_.rigid_bodies.end(),
        [](const auto& item) { return item.second.sleeping; }));
    // Events are a live delivery/backlog channel, not an unbounded session
    // transcript. Preserve a generous recent window and keep every internal
    // consumer cursor aligned when compacting it.
    fx_.advance(world_, delta_seconds);
    constexpr std::size_t maximum_event_backlog = 8192U;
    constexpr std::size_t event_compaction_count = 4096U;
    const auto event_compaction_started = Clock::now();
    if (world_.events.size() > maximum_event_backlog) {
        const std::size_t prune_count = std::min(
            world_.events.size(),
            ((world_.events.size() - maximum_event_backlog + event_compaction_count - 1U)
             / event_compaction_count) * event_compaction_count);
        world_.events.erase(world_.events.begin(), world_.events.begin() + prune_count);
        for (auto& [node, cursor] : presentation_event_cursors_) {
            static_cast<void>(node);
            cursor = cursor > prune_count ? cursor - prune_count : 0U;
        }
        if (!impact_events_.empty()) {
            decltype(impact_events_) remaining;
            for (auto& [index, event] : impact_events_)
                if (index >= prune_count) remaining.emplace(index - prune_count, std::move(event));
            impact_events_.swap(remaining);
        }
        event_log_pruned_total_ += prune_count;
    }
    profile_.event_backlog = world_.events.size();
    profile_.event_log_pruned = event_log_pruned_total_;
    profile_.event_compaction_ms = milliseconds(event_compaction_started, Clock::now());
    profile_.frame_ms = milliseconds(frame_start, Clock::now());
}

// Pose caches store row-vector world transforms. Recover the local transform
// after sampling and crossfading, so a later hierarchy pass (e.g. a jaw drive)
// starts with the same animation. A rotation transpose alone loses rig scale.
static Matrix4 relative_pose(const Matrix4& pose, const Matrix4& parent, const Matrix4& fallback) {
    const WorldVector3 x{parent[0], parent[1], parent[2]};
    const WorldVector3 y{parent[4], parent[5], parent[6]};
    const WorldVector3 z{parent[8], parent[9], parent[10]};
    const auto yz = cross(y, z);
    const double determinant = dot(x, yz);
    const double volume = std::sqrt(dot(x, x) * dot(y, y) * dot(z, z));
    // A collapsed parent has no unique inverse. Never reuse the last frame's
    // local channels or divide by zero. Compare relative to the imported scale.
    if (std::abs(determinant) <= 64.0 * std::numeric_limits<double>::epsilon() * volume)
        return fallback;
    const auto zx = cross(z, x);
    const auto xy = cross(x, y);
    const double reciprocal = 1.0 / determinant;
    Matrix4 local{};
    for (std::size_t i = 0; i < 16; i += 4) {
        WorldVector3 row{pose[i], pose[i + 1], pose[i + 2]};
        if (i == 12) row = subtract(row, {parent[12], parent[13], parent[14]});
        local[i]     = dot(row, yz) * reciprocal;
        local[i + 1] = dot(row, zx) * reciprocal;
        local[i + 2] = dot(row, xy) * reciprocal;
    }
    local[15] = 1.0;
    return local;
}

Matrix4 sampled_joint_local(const SkeletonJoint& joint, const Skeleton& skeleton) {
    if (joint.parent_index < 0) return joint.world;
    return relative_pose(joint.world, skeleton.joints[joint.parent_index].world, joint.rest_local);
}

double Runtime::blended_gait_speed(const CharacterMotion& motion, const AnimationClip& clip) const {
    if (clip.reference_speed <= 0.0 || motion.directional_blend_weight_ <= 1.0e-6 ||
        motion.directional_blend_animation_id_.empty()) return clip.reference_speed;
    const auto other = world_.animation_clips.find(motion.directional_blend_animation_id_);
    if (other == world_.animation_clips.end() || other->second.reference_speed <= 0.0 ||
        other->second.skeleton_id != clip.skeleton_id || other->second.pose_frames.empty())
        return clip.reference_speed;
    return std::lerp(clip.reference_speed, other->second.reference_speed, motion.directional_blend_weight_);
}

double Runtime::distance_along_ground(EntityId id, double x, double z) const {
    // Infer rise from the local tangent plane. Actual vertical displacement also
    // contains step snaps, collision corrections and jumping, none of which
    // should advance the stride. Crossing an incline has zero rise.
    double rise = 0.0;
    if (const auto ground = terrain_characters_.find(id);
        ground != terrain_characters_.end() && ground->second.grounded) {
        const auto& normal = ground->second.ground_normal;
        if (normal.y > 1.0e-6) rise = -(x * normal.x + z * normal.z) / normal.y;
    }
    return std::sqrt(x * x + z * z + rise * rise);
}

void Runtime::evaluate_animation(CharacterMotion& motion, double delta_seconds){
    if (motion.active_animation_id_.empty()) return;
    const auto clip_found = world_.animation_clips.find(motion.active_animation_id_);
    if (clip_found == world_.animation_clips.end()) return;
    const auto& clip = clip_found->second;
    const double before=motion.animation_time_seconds_;
    if(motion.animation_playing_){
        motion.animation_time_seconds_+=delta_seconds*motion.animation_playback_speed_;
        motion.morph_animation_time_seconds_+=delta_seconds*motion.animation_playback_speed_;
        if(!motion.previous_animation_id_.empty())motion.previous_animation_time_seconds_+=delta_seconds*motion.animation_playback_speed_;
    }
    const double morph_frame=motion.morph_animation_time_seconds_*std::max(1.0e-6,clip.frame_rate);
    if(!world_.morph_targets.empty()){
        const auto pose=world_.facial_poses.find(motion.skeleton_id_);
        for(std::size_t i=0;i<world_.morph_targets.size();++i){
            auto& target=world_.morph_targets[i];
            const double sample=target.animation_keys.empty()?0.0:
                sample_morph_animation_keys(target.animation_keys,morph_frame);
            if(pose!=world_.facial_poses.end())pose->second.animation_weights.at(i)=sample;
            else if(!motion.actor_id_)target.animation_weight=sample;
        }
    }
    if(motion.animation_playing_&&motion.animation_time_seconds_>before){
        const double duration=(clip.end_frame-clip.start_frame)/std::max(1.0e-6,clip.frame_rate);
        for(const auto& event:clip.events){
            const double time=(event.frame-clip.start_frame)/std::max(1.0e-6,clip.frame_rate);
            const bool crossed=clip.looping&&duration>0.0?
                std::floor((motion.animation_time_seconds_-time)/duration)>std::floor((before-time)/duration):
                before<time&&motion.animation_time_seconds_>=time;
            if (crossed || (before == 0.0 && time == 0.0)) {
                if (motion.actor_id_) motion.markers_.push_back(event.name);
                world_.events.push_back("AnimationEvent:" + clip.id + ":" + event.name);
            }
        }
    }
    const auto skeleton_found = world_.skeletons.find(motion.actor_id_ ? motion.skeleton_id_ : clip.skeleton_id);
    if (skeleton_found == world_.skeletons.end()) return;
    auto& skeleton = skeleton_found->second;
    struct Channels{bool initialized[9]{};double values[9]{};};std::unordered_map<std::string,Channels> channels;
    auto channel_index=[](const std::string& attribute){const auto key=normalized_attribute(attribute);if(key=="translatex"||key=="tx")return 0;if(key=="translatey"||key=="ty")return 1;if(key=="translatez"||key=="tz")return 2;if(key=="rotatex"||key=="rotationx"||key=="rx")return 3;if(key=="rotatey"||key=="rotationy"||key=="ry")return 4;if(key=="rotatez"||key=="rotationz"||key=="rz")return 5;if(key=="scalex"||key=="sx")return 6;if(key=="scaley"||key=="sy")return 7;if(key=="scalez"||key=="sz")return 8;return -1;};
    auto sample_clip=[&](const AnimationClip& sampled_clip,double time_seconds){std::unordered_map<std::string,Channels> sampled;const double duration_frames=std::max(0.0,sampled_clip.end_frame-sampled_clip.start_frame);double frame=sampled_clip.start_frame+time_seconds*std::max(1.0e-6,sampled_clip.frame_rate);if(sampled_clip.looping&&duration_frames>0.0){double wrapped=std::fmod(frame-sampled_clip.start_frame,duration_frames);if(wrapped<0.0)wrapped+=duration_frames;frame=sampled_clip.start_frame+wrapped;}else frame=std::clamp(frame,sampled_clip.start_frame,sampled_clip.end_frame);for(const auto& curve:sampled_clip.curves){const int index=channel_index(curve.attribute);if(index<0||!skeleton.joint_indices.contains(curve.joint_id))continue;const double sample=sample_animation_curve(curve,frame);auto& target=sampled[curve.joint_id];if(!target.initialized[index]){target.values[index]=sample;target.initialized[index]=true;}else if(curve.additive)target.values[index]+=sample*curve.layer_weight;else target.values[index]=target.values[index]*(1.0-curve.layer_weight)+sample*curve.layer_weight;}return sampled;};
    if(!clip.pose_frames.empty()){
        // Keyboard direction changes are discontinuous, but the character pose
        // must not be. Inertialize this channel separately from clip changes.
        const double directional_alpha=1.0-std::exp(-std::max(0.0,delta_seconds)/0.055);
        motion.directional_blend_weight_+=(motion.directional_blend_target_weight_-motion.directional_blend_weight_)*directional_alpha;
        if(motion.directional_blend_target_weight_<=1.0e-6&&motion.directional_blend_weight_<1.0e-3){
            motion.directional_blend_weight_=0.0;
            if(motion.directional_blend_target_animation_id_.empty())motion.directional_blend_animation_id_.clear();
        }
        struct PoseSample{const std::vector<Matrix4>* first;const std::vector<Matrix4>* second;double alpha;};
        const auto pose_sample=[](const AnimationClip& source,double seconds)->PoseSample{
            const double maximum=static_cast<double>(source.pose_frames.size()-1U);
            double offset=seconds*std::max(1.0e-6,source.frame_rate);
            if(source.looping&&maximum>0.0){
                const double period=static_cast<double>(source.pose_frames.size());
                offset=std::fmod(offset,period);
                if(offset<0.0)offset+=period;
            }
            else offset=std::clamp(offset,0.0,maximum);
            const auto first=static_cast<std::size_t>(std::floor(offset));
            const auto second=source.looping?(first+1U)%source.pose_frames.size():std::min(first+1U,source.pose_frames.size()-1U);
            const double alpha=offset-static_cast<double>(first);
            return {&source.pose_frames[first],&source.pose_frames[second],alpha};
        };
        const auto joint_pose=[](const PoseSample& sample,std::size_t joint){
            if(sample.first==sample.second||sample.alpha==0.0)return (*sample.first)[joint];
            return interpolate_pose_matrix((*sample.first)[joint],(*sample.second)[joint],sample.alpha);
        };
        const auto current=pose_sample(clip,motion.animation_time_seconds_);
        const AnimationClip* directional_blend_clip=nullptr;
        PoseSample directional_blend_sample=current;
        if(motion.directional_blend_weight_>1.0e-6&&!motion.directional_blend_animation_id_.empty()){
            const auto secondary=world_.animation_clips.find(motion.directional_blend_animation_id_);
            if(secondary!=world_.animation_clips.end()&&secondary->second.skeleton_id==clip.skeleton_id&&
               !secondary->second.pose_frames.empty()){
                directional_blend_clip=&secondary->second;
                const double primary_duration=static_cast<double>(clip.pose_frames.size())/std::max(1.0e-6,clip.frame_rate);
                const double secondary_duration=static_cast<double>(secondary->second.pose_frames.size())/
                    std::max(1.0e-6,secondary->second.frame_rate);
                double phase=primary_duration>1.0e-9?std::fmod(motion.animation_time_seconds_,primary_duration)/primary_duration:0.0;
                if(phase<0.0)phase+=1.0;
                // The forward jog and retimed lateral cycle begin on
                // different support feet. Their measured contact curves align
                // with the lateral clip about one fifth of a cycle ahead.
                if(clip.reference_speed>3.0&&secondary->second.reference_speed<2.0&&
                   clip.pose_frames.size()==23U&&secondary->second.pose_frames.size()==23U)
                    phase=std::fmod(phase+0.20,1.0);
                directional_blend_sample=pose_sample(secondary->second,phase*secondary_duration);
            }
        }
        const auto current_joint_pose=[&](std::size_t joint){
            const auto primary=joint_pose(current,joint);
            return directional_blend_clip?
                interpolate_pose_matrix(primary,joint_pose(directional_blend_sample,joint),motion.directional_blend_weight_):primary;
        };
        const AnimationClip* previous_clip=nullptr;
        double blend_alpha=1.0;
        if(!motion.previous_animation_id_.empty()&&motion.animation_blend_duration_seconds_>0.0){
            const auto previous=world_.animation_clips.find(motion.previous_animation_id_);
            if(previous!=world_.animation_clips.end()&&previous->second.skeleton_id==clip.skeleton_id&&
               !previous->second.pose_frames.empty()){
                motion.animation_blend_elapsed_seconds_+=std::max(0.0,delta_seconds);
                blend_alpha=std::clamp(motion.animation_blend_elapsed_seconds_/motion.animation_blend_duration_seconds_,0.0,1.0);
                if(blend_alpha<1.0){
                    blend_alpha=blend_alpha*blend_alpha*(3.0-2.0*blend_alpha);
                    previous_clip=&previous->second;
                }
                else motion.previous_animation_id_.clear();
            }else motion.previous_animation_id_.clear();
        }
        if(previous_clip){
            const auto previous=pose_sample(*previous_clip,motion.previous_animation_time_seconds_);
            for(std::size_t joint=0;joint<skeleton.joints.size();++joint)
                skeleton.joints[joint].world=interpolate_pose_matrix(joint_pose(previous,joint),current_joint_pose(joint),blend_alpha);
        }else for(std::size_t joint=0;joint<skeleton.joints.size();++joint)
            skeleton.joints[joint].world=current_joint_pose(joint);
        for (auto& joint : skeleton.joints)
            joint.local = sampled_joint_local(joint, skeleton);
        return;
    }
    channels=sample_clip(clip,motion.animation_time_seconds_);
    if(motion.locomotion_entity_!=0U&&!motion.locomotion_heading_joint_.empty()){
        auto& heading=channels[motion.locomotion_heading_joint_];heading.values[4]=motion.locomotion_heading_degrees_-world_.transforms.at(motion.locomotion_entity_).rotation.y;heading.initialized[4]=true;
    }
    double blend_alpha=1.0;
    std::unordered_map<std::string,Channels> previous_channels;
    if(!motion.previous_animation_id_.empty()&&motion.animation_blend_duration_seconds_>0.0){const auto previous=world_.animation_clips.find(motion.previous_animation_id_);if(previous!=world_.animation_clips.end()&&previous->second.skeleton_id==clip.skeleton_id){motion.animation_blend_elapsed_seconds_+=std::max(0.0,delta_seconds);blend_alpha=std::clamp(motion.animation_blend_elapsed_seconds_/motion.animation_blend_duration_seconds_,0.0,1.0);if(blend_alpha<1.0)blend_alpha=blend_alpha*blend_alpha*(3.0-2.0*blend_alpha);previous_channels=sample_clip(previous->second,motion.previous_animation_time_seconds_);}else blend_alpha=1.0;}
    if(motion.locomotion_entity_!=0U&&!motion.locomotion_heading_joint_.empty()&&!motion.previous_animation_id_.empty()){
        const auto previous=world_.animation_clips.find(motion.previous_animation_id_);
        if(previous!=world_.animation_clips.end()){
            auto& heading=previous_channels[motion.locomotion_heading_joint_];heading.values[4]=motion.previous_locomotion_heading_degrees_-world_.transforms.at(motion.locomotion_entity_).rotation.y;heading.initialized[4]=true;
        }
    }
    if(blend_alpha<1.0){
        for(const auto& [id,unused]:previous_channels){(void)unused;channels.try_emplace(id);}
        for(auto& [id,current]:channels){
            const auto joint=skeleton.joint_indices.find(id);if(joint==skeleton.joint_indices.end())continue;
            const auto& rest=skeleton.joints[joint->second].rest_local;
            const auto previous=previous_channels.find(id);
            for(int index=0;index<9;++index){
                const bool had=previous!=previous_channels.end()&&previous->second.initialized[index];
                if(!current.initialized[index]&&!had)continue;
                const double base=index<3?rest[12+index]:(index<6?0.0:std::sqrt(rest[(index-6)*4]*rest[(index-6)*4]+rest[(index-6)*4+1]*rest[(index-6)*4+1]+rest[(index-6)*4+2]*rest[(index-6)*4+2]));
                const double from=had?previous->second.values[index]:base,to=current.initialized[index]?current.values[index]:base;
                current.values[index]=from+(index>=3&&index<6?std::remainder(to-from,360.0):to-from)*blend_alpha;
                current.initialized[index]=true;
            }
        }
    }else motion.previous_animation_id_.clear();
    for(auto& joint:skeleton.joints){joint.local=joint.rest_local;const auto values=channels.find(joint.id);if(values!=channels.end()){const auto& channel=values->second;if(channel.initialized[0])joint.local[12]=channel.values[0];if(channel.initialized[1])joint.local[13]=channel.values[1];if(channel.initialized[2])joint.local[14]=channel.values[2];if(channel.initialized[3]||channel.initialized[4]||channel.initialized[5]){Matrix4 rest=joint.rest_local;rest[12]=rest[13]=rest[14]=0.0;const auto rotation=rotation_matrix(channel.initialized[3]?channel.values[3]:0.0,channel.initialized[4]?channel.values[4]:0.0,channel.initialized[5]?channel.values[5]:0.0);const double tx=joint.local[12],ty=joint.local[13],tz=joint.local[14];joint.local=multiply_matrix(rotation,rest);joint.local[12]=tx;joint.local[13]=ty;joint.local[14]=tz;}for(int axis=0;axis<3;++axis)if(channel.initialized[6+axis]){const double length=std::sqrt(joint.local[axis*4]*joint.local[axis*4]+joint.local[axis*4+1]*joint.local[axis*4+1]+joint.local[axis*4+2]*joint.local[axis*4+2]);const double factor=channel.values[6+axis]/std::max(1.0e-12,length);joint.local[axis*4]*=factor;joint.local[axis*4+1]*=factor;joint.local[axis*4+2]*=factor;}}
        joint.world=joint.parent_index>=0?multiply_matrix(joint.local,skeleton.joints[static_cast<std::size_t>(joint.parent_index)].world):joint.local;
    }
}

std::string facial_control_key(const std::string& rig_id,const std::string& control_id){
    return rig_id+'\x1f'+control_id;
}

std::unordered_map<std::string,double> resolved_facial_control_values(
    const std::vector<FacialControl>& controls, const std::vector<double>* inputs=nullptr){
    std::unordered_map<std::string,double> values;
    std::unordered_set<std::string> rigs;
    values.reserve(controls.size());
    for(std::size_t index=0;index<controls.size();++index){
        const auto& control=controls[index];
        const double input=inputs?inputs->at(index):control.value;
        const double span=control.maximum-control.minimum;
        values[facial_control_key(control.rig_id,control.id)]=span>1.0e-9
            ?std::clamp((input-control.minimum)/span,0.0,1.0):0.0;
        rigs.insert(control.rig_id);
    }
    auto reconcile_pair=[&](const std::string& rig,const std::string& first,const std::string& second){
        auto& a=values[facial_control_key(rig,first)];auto& b=values[facial_control_key(rig,second)];
        const double overlap=std::min(a,b);a-=overlap;b-=overlap;
    };
    for(const auto& rig:rigs){
        reconcile_pair(rig,"jaw_left","jaw_right");reconcile_pair(rig,"mouth_left","mouth_right");
        for(const auto* suffix:{"_L","_R"}){
            reconcile_pair(rig,std::string("eye_look_up")+suffix,std::string("eye_look_down")+suffix);
            reconcile_pair(rig,std::string("eye_look_in")+suffix,std::string("eye_look_out")+suffix);
            auto& wide=values[facial_control_key(rig,std::string("upper_lid_raise")+suffix)];
            const double blink=values[facial_control_key(rig,std::string("blink")+suffix)];
            wide*=1.0-blink*0.9;
        }
        auto& press=values[facial_control_key(rig,"lip_press")];
        const double opening=std::max(values[facial_control_key(rig,"jaw_open")],values[facial_control_key(rig,"lips_part")]);
        press*=1.0-opening*0.92;
    }
    return values;
}

double World::morph_weight(const std::string& skeleton_id,std::size_t index) const {
    const auto& target=morph_targets.at(index);
    const auto pose=facial_poses.find(skeleton_id);
    const double weight=pose==facial_poses.end()
        ?target.weight+target.animation_weight
        :pose->second.weights.at(index)+pose->second.animation_weights.at(index);
    return std::clamp(weight,target.minimum,target.maximum);
}

void Runtime::reset_facial_pose(const CharacterMotion& motion) {
    if(motion.skeleton_id_.empty() || (world_.morph_targets.empty() && world_.facial_controls.empty()))return;
    auto& pose=world_.facial_poses[motion.skeleton_id_];
    const bool reset_materials=!pose.resolved.empty();
    pose.actor=motion.actor_id_;
    pose.weights.resize(world_.morph_targets.size());
    pose.animation_weights.assign(world_.morph_targets.size(),0.0);
    for(std::size_t index=0;index<pose.weights.size();++index)
        pose.weights[index]=world_.morph_targets[index].weight;
    pose.controls.resize(world_.facial_controls.size());
    for(std::size_t index=0;index<pose.controls.size();++index)
        pose.controls[index]=world_.facial_controls[index].value;
    pose.resolved.clear();
    pose.joint_overrides.clear();
    if(reset_materials)
        apply_facial_materials({},&pose,resolved_facial_control_values(world_.facial_controls));
}

FacialPose* Runtime::actor_face(const std::string& actor) {
    const auto id=actor.empty()?primary_character_:world_.find_entity(actor);
    const auto motion=character_motion_.find(id);
    if(motion!=character_motion_.end()){
        const auto found=world_.facial_poses.find(motion->second.skeleton_id_);
        if(found!=world_.facial_poses.end() && found->second.actor==id)return &found->second;
    }
    if(!actor.empty())throw std::runtime_error("No animated facial rig on actor: "+actor);
    return nullptr;
}

void Runtime::apply_facial_materials(const std::string& rig_id,const FacialPose* pose,
                                      const std::unordered_map<std::string,double>& resolved_controls){
    // Keep material response coupled to the same inspectable FACS values as
    // morph and corrective-joint evaluation.  Authored values are retained
    // separately so repeatedly moving a control never accumulates drift.
    double wrinkle_activity=0.0;
    double forehead_wrinkle_activity=0.0;
    double eye_wrinkle_activity=0.0;
    double mouth_wrinkle_activity=0.0;
    double soft_tissue_activity=0.0;
    double blink_activity=0.0;
    double mouth_opening_activity=0.0;
    double tongue_activity=0.0;
    for(const auto& source:world_.facial_controls)if(rig_id.empty()||source.rig_id==rig_id){
        const double normalized=resolved_controls.at(facial_control_key(source.rig_id,source.id));
        std::string id=source.id;std::transform(id.begin(),id.end(),id.begin(),[](unsigned char value){return static_cast<char>(std::tolower(value));});
        const bool wrinkle=id.find("brow")!=std::string::npos||id.find("squint")!=std::string::npos||id.find("wrinkle")!=std::string::npos||id.find("frown")!=std::string::npos||id.find("smile")!=std::string::npos||id.find("cheek")!=std::string::npos||id.find("lid_tight")!=std::string::npos;
        const bool soft_tissue=wrinkle||id.find("jaw")!=std::string::npos||id.find("mouth")!=std::string::npos||id.find("lip")!=std::string::npos;
        if(wrinkle)wrinkle_activity=std::max(wrinkle_activity,normalized);
        if(id.find("brow")!=std::string::npos||id.find("forehead")!=std::string::npos)
            forehead_wrinkle_activity=std::max(forehead_wrinkle_activity,normalized);
        if(id.find("blink")!=std::string::npos||id.find("squint")!=std::string::npos||
           id.find("lid")!=std::string::npos||id.find("cheek")!=std::string::npos)
            eye_wrinkle_activity=std::max(eye_wrinkle_activity,normalized);
        if(id.find("mouth")!=std::string::npos||id.find("lip")!=std::string::npos||
           id.find("smile")!=std::string::npos||id.find("frown")!=std::string::npos||
           id.find("sneer")!=std::string::npos||id.find("jaw")!=std::string::npos)
            mouth_wrinkle_activity=std::max(mouth_wrinkle_activity,normalized);
        if(soft_tissue)soft_tissue_activity=std::max(soft_tissue_activity,normalized);
        if(id.find("blink")!=std::string::npos)blink_activity=std::max(blink_activity,normalized);
        if(id=="jaw_open"||id=="lips_part")mouth_opening_activity=std::max(mouth_opening_activity,normalized);
        if(id=="tongue_out")tongue_activity=std::max(tongue_activity,normalized);
    }
    for(auto& [entity,renderable]:world_.renderables){
        if(pose){
            auto owner=entity;
            for(std::size_t depth=0;depth<world_.attachments.size() && owner!=pose->actor;++depth){
                if(character_motion_.contains(owner))break;
                const auto link=world_.attachments.find(owner);
                if(link==world_.attachments.end())break;
                owner=link->second.parent;
            }
            if(owner!=pose->actor)continue;
        }
        if(renderable.surface_role=="skin"){
            renderable.subsurface_weight=std::clamp(renderable.authored_subsurface_weight+static_cast<float>(soft_tissue_activity*0.06),0.0F,1.0F);
            renderable.micro_normal_strength=std::clamp(renderable.authored_micro_normal_strength+static_cast<float>(wrinkle_activity*0.22),0.0F,1.0F);
            renderable.detail_normal_strength=std::clamp(renderable.authored_detail_normal_strength+static_cast<float>(wrinkle_activity*0.28),0.0F,1.0F);
            renderable.wrinkle_forehead_weight=static_cast<float>(forehead_wrinkle_activity);
            renderable.wrinkle_eye_weight=static_cast<float>(eye_wrinkle_activity);
            renderable.wrinkle_mouth_weight=static_cast<float>(mouth_wrinkle_activity);
        }else if(renderable.surface_role=="eye_iris"){
            renderable.caustic_strength=std::clamp(renderable.authored_caustic_strength-static_cast<float>(blink_activity*0.08),0.0F,1.0F);
        }else if(renderable.surface_role=="eye_cornea"){
            renderable.clear_coat_roughness=std::clamp(renderable.authored_clear_coat_roughness-static_cast<float>(blink_activity*0.025),0.02F,1.0F);
        }else if(renderable.surface_role=="tearline"){
            renderable.clear_coat_roughness=std::clamp(renderable.authored_clear_coat_roughness+static_cast<float>(blink_activity*0.035),0.02F,1.0F);
        }else if(renderable.surface_role=="tongue"){
            renderable.clear_coat_roughness=std::clamp(renderable.authored_clear_coat_roughness+static_cast<float>(tongue_activity*0.045-mouth_opening_activity*0.01),0.02F,1.0F);
        }else if(renderable.surface_role=="teeth"){
            renderable.clear_coat_roughness=std::clamp(renderable.authored_clear_coat_roughness+static_cast<float>(std::max(mouth_opening_activity,tongue_activity)*0.035),0.02F,1.0F);
        }else if(renderable.surface_role=="gums"){
            renderable.clear_coat_roughness=std::clamp(renderable.authored_clear_coat_roughness+static_cast<float>(mouth_opening_activity*0.025),0.02F,1.0F);
        }else if(renderable.surface_role=="saliva"){
            renderable.clear_coat_roughness=std::clamp(renderable.authored_clear_coat_roughness-static_cast<float>(std::max(mouth_opening_activity,tongue_activity)*0.02),0.02F,1.0F);
        }
    }
}

void Runtime::apply_facial_joint_drives() {
    const auto started = Clock::now();
    profile_.facial_driver_candidates = world_.facial_joint_drivers.size();
    profile_.facial_active_drivers = 0;
    profile_.facial_oral_contact_profiles = world_.oral_cavity_profiles.size();
    profile_.facial_oral_contact_corrections = 0;
    // Resolve the distance per pose. A close-up actor cannot keep the entire
    // crowd at full detail. Standalone preview keeps the legacy nearest role.
    const auto lod_for=[&](EntityId actor){
        double nearest=std::numeric_limits<double>::infinity();
        for(const auto& [id,camera]:world_.cameras){
            if(!camera.active||!world_.transforms.contains(id))continue;
            const auto& position=world_.transforms.at(id).position;
            const auto measure=[&](EntityId entity){
                const auto it=world_.transforms.find(entity);
                if(it!=world_.transforms.end())
                    nearest=std::min(nearest,vector_length(subtract(position,it->second.position)));
            };
            if(actor)measure(actor);
            else for(const auto& [entity,role]:world_.roles)
                if(role=="player" || role=="character")measure(entity);
        }
        return resolve_facial_lod_level(nearest,std::isfinite(nearest));
    };
    profile_.facial_lod_level=lod_for(primary_character_);
    if(world_.facial_joint_drivers.empty() && world_.oral_cavity_profiles.empty()){
        profile_.facial_joint_ms=milliseconds(started,Clock::now());
        return;
    }
    struct Drive {
        double translation[3]{};
        double rotation[3]{};
        double scale[3]{};
    };
    const auto defaults=resolved_facial_control_values(world_.facial_controls);
    // Driver keys and joint names are immutable for this evaluation. Resolve
    // once per frame, even for crowds. Only numeric amounts belong to the pose.
    std::vector<std::string> driver_keys;
    driver_keys.reserve(world_.facial_joint_drivers.size());
    for (const auto& driver : world_.facial_joint_drivers)
        driver_keys.push_back(facial_control_key(driver.rig_id, driver.control_id));
    std::unordered_map<std::string_view,Drive> drives;
    for(auto& [skeleton_id,skeleton]:world_.skeletons){
        const auto found_pose=world_.facial_poses.find(skeleton_id);
        auto* pose=found_pose==world_.facial_poses.end()?nullptr:&found_pose->second;
        const int lod=pose?lod_for(pose->actor):profile_.facial_lod_level;
        if(pose) {
            pose->lod_level=lod;
            pose->joint_overrides.clear();
        }
        if(lod>=3)continue;
        const auto& controls=(pose&&!pose->resolved.empty())?pose->resolved:defaults;
        drives.clear();
        for (std::size_t i = 0; i < driver_keys.size(); ++i) {
            const auto& driver = world_.facial_joint_drivers[i];
            if (driver.lod_tier < lod) continue;
            const auto control = controls.find(driver_keys[i]);
            if (control == controls.end()) continue;
            double amount = control->second;
            if (driver.curve == "smoothstep") amount = amount * amount * (3.0 - 2.0 * amount);
            else if (driver.curve == "ease_in") amount *= amount;
            else if (driver.curve == "ease_out") amount = 1.0 - (1.0 - amount) * (1.0 - amount);
            amount *= driver.weight;
            if (std::abs(amount) <= 1.0e-10) continue;
            ++profile_.facial_active_drivers;
            auto& drive = drives[driver.joint_id];
            const float translations[3]{driver.translation.x, driver.translation.y, driver.translation.z};
            const float rotations[3]{driver.rotation.x, driver.rotation.y, driver.rotation.z};
            const float scales[3]{driver.scale.x, driver.scale.y, driver.scale.z};
            for (int axis = 0; axis < 3; ++axis) {
                drive.translation[axis] += static_cast<double>(translations[axis]) * amount;
                drive.rotation[axis] += static_cast<double>(rotations[axis]) * amount;
                drive.scale[axis] += static_cast<double>(scales[axis]) * amount;
            }
        }
        if(drives.empty() && world_.oral_cavity_profiles.empty())continue;
        // Rebuild the hierarchy from local animation results. Applying a jaw
        // correction directly to a world matrix left its lips, tongue, and chin
        // behind; evaluating in hierarchy order gives descendants the corrected
        // parent while keeping the authored local pose immutable between ticks.
        for (auto& joint : skeleton.joints) {
            const std::string_view id = joint.id;
            const auto separator = id.rfind("::");
            const auto short_id = separator == id.npos ? id : id.substr(separator + 2);
            auto found = drives.end();
            if (!drives.empty()) {
                found = drives.find(id);
                if (found == drives.end()) found = drives.find(joint.name);
                if (found == drives.end() && separator != id.npos) found = drives.find(short_id);
            }
            Matrix4 local = joint.local;
            if (found != drives.end()) {
                const auto& drive = found->second;
                const double tx = local[12] + drive.translation[0];
                const double ty = local[13] + drive.translation[1];
                const double tz = local[14] + drive.translation[2];
                local[12] = local[13] = local[14] = 0.0;
                const auto rotation = rotation_matrix(
                    std::clamp(drive.rotation[0], -90.0, 90.0),
                    std::clamp(drive.rotation[1], -90.0, 90.0),
                    std::clamp(drive.rotation[2], -90.0, 90.0));
                local = multiply_matrix(rotation, local);
                double scale[3]{
                    std::clamp(1.0 + drive.scale[0], 0.5, 1.5),
                    std::clamp(1.0 + drive.scale[1], 0.5, 1.5),
                    std::clamp(1.0 + drive.scale[2], 0.5, 1.5),
                };
                const double determinant = std::max(1.0e-8, scale[0] * scale[1] * scale[2]);
                const double compensation = std::pow(determinant, -1.0 / 3.0);
                for (int axis = 0; axis < 3; ++axis) {
                    scale[axis] = std::clamp(scale[axis] * compensation, 0.5, 1.5);
                    local[axis * 4] *= scale[axis];
                    local[axis * 4 + 1] *= scale[axis];
                    local[axis * 4 + 2] *= scale[axis];
                }
                local[12] = tx; local[13] = ty; local[14] = tz;
            }
            for (const auto& profile : world_.oral_cavity_profiles) {
                const bool tongue_joint = std::any_of(
                    profile.tongue_joint_ids.begin(), profile.tongue_joint_ids.end(),
                    [&](const std::string& value) {
                        return value == joint.id || value == joint.name || value == short_id;
                    });
                if (!tongue_joint) continue;
                const auto jaw_value = controls.find(facial_control_key(profile.rig_id, "jaw_open"));
                const double jaw_open = jaw_value == controls.end() ? 0.0 : std::clamp(jaw_value->second, 0.0, 1.0);
                const double half_width = profile.width_m * 0.5 - profile.minimum_clearance_m;
                const double palate_y = profile.height_m * 0.5 - profile.minimum_clearance_m;
                const double mouth_floor_y = -profile.height_m * (0.5 + jaw_open * 0.84) + profile.minimum_clearance_m;
                const double maximum_forward = profile.depth_m - profile.minimum_clearance_m
                    + std::max(0.0, jaw_open - 0.12) * 0.045;
                const double requested[3]{local[12], local[13], local[14]};
                local[12] = std::clamp(local[12], -half_width, half_width);
                local[13] = std::clamp(local[13], mouth_floor_y, palate_y);
                local[14] = std::clamp(local[14], -profile.minimum_clearance_m, maximum_forward);
                if (std::abs(local[12] - requested[0]) > 1.0e-9
                    || std::abs(local[13] - requested[1]) > 1.0e-9
                    || std::abs(local[14] - requested[2]) > 1.0e-9) {
                    ++profile_.facial_oral_contact_corrections;
                }
                break;
            }
            if (pose && local != joint.local)
                pose->joint_overrides.emplace_back(&joint - skeleton.joints.data(), local);
            joint.world = joint.parent_index >= 0
                ? multiply_matrix(local, skeleton.joints[static_cast<std::size_t>(joint.parent_index)].world)
                : local;
        }
    }
    profile_.facial_joint_ms = milliseconds(started, Clock::now());
}

// Rendered skeletons are stored in import space, rigid bodies in metres.
// Match the renderer's scaled roll-pitch-yaw transform for actor-owned bodies.
static Matrix4 character_to_world(const Transform& actor) {
    const auto& r = actor.rotation;
    auto result = multiply_matrix(rotation_matrix(0, 0, r.z), rotation_matrix(r.x, r.y, 0));
    for (int column = 0; column < 3; ++column) {
        result[column] *= actor.scale.x;
        result[column+4] *= actor.scale.y;
        result[column+8] *= actor.scale.z;
    }
    result[12] = actor.position.x;
    result[13] = actor.position.y;
    result[14] = actor.position.z;
    return result;
}

const std::string* Runtime::physics_pose_id(const std::string& rig, EntityId actor) const noexcept {
    if (!actor) return &rig;
    const auto channel = character_motion_.find(actor);
    if (channel != character_motion_.end()) {
        if (channel->second.rig_id_ != rig && channel->second.skeleton_id_ != rig) return nullptr;
        return &channel->second.skeleton_id_;
    }
    // Legacy skeleton-only graphs have no pose channel. Never borrow an
    // existing character's pose to satisfy an unknown actor binding.
    for (const auto& [id, motion] : character_motion_)
        if (motion.skeleton_id_ == rig) return nullptr;
    return &rig;
}

static TcGraphVector3 body_rotation_from_pose(const Matrix4& pose) {
    constexpr double degrees = 57.29577951308232;
    const double y_scale = std::max(1e-12, std::hypot(pose[4], pose[5], pose[6]));
    const double z_scale = std::max(1e-12, std::hypot(pose[8], pose[9], pose[10]));
    const double horizontal = std::hypot(pose[0], pose[1]);
    const bool vertical = horizontal <= std::hypot(horizontal, pose[2]) * 1e-9;
    return {
        static_cast<float>(degrees * (vertical ? std::atan2(-pose[9]/z_scale, pose[5]/y_scale)
                                               : std::atan2(pose[6]/y_scale, pose[10]/z_scale))),
        static_cast<float>(degrees * std::atan2(-pose[2], horizontal)),
        vertical ? 0.0F : static_cast<float>(degrees * std::atan2(pose[1], pose[0])),
    };
}

void Runtime::apply_physical_animation_drives(double step_seconds) {
    if (step_seconds <= 0.0) return;
    constexpr double radians_per_degree = 0.017453292519943295;
    for (const auto& binding : world_.physical_animation_bindings) {
        const auto* pose_id = physics_pose_id(binding.skeleton_id, binding.character_root);
        if (!pose_id) continue;
        auto skeleton = world_.skeletons.find(*pose_id);
        auto body = world_.rigid_bodies.find(binding.body);
        auto transform = world_.transforms.find(binding.body);
        if (skeleton == world_.skeletons.end() || body == world_.rigid_bodies.end() ||
            transform == world_.transforms.end() || !body->second.dynamic || body->second.kinematic) continue;
        const auto joint_index = skeleton->second.joint_indices.find(binding.joint_id);
        if (joint_index == skeleton->second.joint_indices.end()) continue;
        if (binding.character_root) {
            const auto* state = ragdoll_diagnostic(*pose_id);
            if (!state || !state->movement_locked || state->procedural_get_up) continue;
        }
        auto target = skeleton->second.joints[joint_index->second].world;
        if (binding.character_root) {
            const auto actor = world_.transforms.find(binding.character_root);
            if (actor == world_.transforms.end()) continue;
            target = multiply_matrix(target, character_to_world(actor->second));
        }
        const WorldVector3 target_position{target[12], target[13], target[14]};
        const WorldVector3 position_error = subtract(target_position, transform->second.position);
        double lifecycle_muscle = 1.0;
        if (const auto state = ragdoll_states_.find(*pose_id); state != ragdoll_states_.end())
            lifecycle_muscle = 1.0 +
                (state->second.diagnostic.effective_muscle_strength - 1.0) * binding.ragdoll_weight;
        // A fully passive fall has only the body's own damping. Leaving
        // the animation servo active even with zero spring resistance
        // prevents the torso from tipping past the knees.
        if (binding.character_root && lifecycle_muscle <= 0.0) continue;
        const double strength = binding.pose_drive_strength * binding.muscle_strength * lifecycle_muscle;
        const double spring = 120.0 * strength;
        // Implicit spring and damping keep light bones stable when frame
        // time exceeds their response time. Preserve the maximum force.
        const double mass = std::max(1.0e-9, body->second.mass);
        const double gain = binding.character_root ? std::min(mass, 1.0) : 1.0;
        const double resistance = gain * (binding.damping * 12.0 + step_seconds * spring);
        WorldVector3 force = subtract(scale(position_error, gain * spring), scale(body->second.velocity, resistance));
        const double force_length = vector_length(force);
        if (force_length > binding.maximum_force && force_length > 1.0e-12)
            force = scale(force, binding.maximum_force / force_length);
        body->second.velocity = add(body->second.velocity, scale(force, step_seconds / (mass + step_seconds * resistance)));

        const auto rotation = body_rotation_from_pose(target);
        const WorldVector3 rotation_error = binding.character_root ? scale(quaternion_rotation_error(
            euler_quaternion(rotation), euler_quaternion(transform->second.rotation)), radians_per_degree) : WorldVector3{
            std::remainder(rotation.x - transform->second.rotation.x, 360.0) * radians_per_degree,
            std::remainder(rotation.y - transform->second.rotation.y, 360.0) * radians_per_degree,
            std::remainder(rotation.z - transform->second.rotation.z, 360.0) * radians_per_degree,
        };
        const double angular_resistance = binding.damping * 8.0 + step_seconds * spring * 0.5;
        WorldVector3 torque = subtract(scale(rotation_error, spring * 0.5), scale(body->second.angular_velocity, angular_resistance));
        const double torque_length = vector_length(torque);
        if (torque_length > binding.maximum_force && torque_length > 1.0e-12)
            torque = scale(torque, binding.maximum_force / torque_length);
        body->second.angular_velocity = add(body->second.angular_velocity, {
            torque.x * step_seconds / (std::max(1.0e-9, body->second.inertia_diagonal.x) + step_seconds * angular_resistance),
            torque.y * step_seconds / (std::max(1.0e-9, body->second.inertia_diagonal.y) + step_seconds * angular_resistance),
            torque.z * step_seconds / (std::max(1.0e-9, body->second.inertia_diagonal.z) + step_seconds * angular_resistance),
        });
        body->second.sleeping = false;
    }
}

void Runtime::blend_physical_animation_pose() {
    if (world_.physical_animation_bindings.empty()) return;
    struct Target {
        const Transform* body{};
        const Transform* actor{};
        double weight{};
    };
    std::unordered_map<Skeleton*, std::vector<Target>> targets;
    for (const auto& binding : world_.physical_animation_bindings) {
        const auto* pose_id = physics_pose_id(binding.skeleton_id, binding.character_root);
        if (!pose_id) continue;
        auto skeleton = world_.skeletons.find(*pose_id);
        const auto transform = world_.transforms.find(binding.body);
        if (skeleton == world_.skeletons.end() || transform == world_.transforms.end()) continue;
        const auto joint_index = skeleton->second.joint_indices.find(binding.joint_id);
        if (joint_index == skeleton->second.joint_indices.end()) continue;
        // Unaddressed legacy bindings are always on. Explicitly owned
        // bodies follow the animation until their actor requests a fall.
        const auto* state = ragdoll_diagnostic(*pose_id);
        const auto actor = world_.transforms.find(binding.character_root);
        if (binding.character_root && actor == world_.transforms.end()) continue;
        if (binding.character_root && (!state || !state->movement_locked || state->procedural_get_up)) {
            // Follow the final animated pose exactly, even when gravity is
            // enabled or the clip was sampled after locomotion. The next fall
            // starts here with the controller's momentum. Leave authored
            // kinematic targets (e.g. mocap or gameplay attachments) alone.
            const auto body = world_.rigid_bodies.find(binding.body);
            const auto root = world_.rigid_bodies.find(binding.character_root);
            if (body == world_.rigid_bodies.end() || root == world_.rigid_bodies.end() ||
                !body->second.dynamic || body->second.kinematic) continue;
            const auto target = multiply_matrix(skeleton->second.joints[joint_index->second].world,
                                                character_to_world(actor->second));
            transform->second.position = {target[12], target[13], target[14]};
            transform->second.rotation = body_rotation_from_pose(target);
            body->second.velocity = root->second.velocity;
            body->second.angular_velocity = root->second.angular_velocity;
            body->second.sleeping = false;
            continue;
        }
        double weight = state ? state->effective_physics_blend * binding.ragdoll_weight : 1.0;
        weight *= binding.physics_blend * binding.muscle_strength;
        if (weight <= 0.0) continue;
        auto& pose = skeleton->second;
        auto& entries = targets.try_emplace(&pose, pose.joints.size()).first->second;
        entries[joint_index->second] = {&transform->second, binding.character_root ? &actor->second : nullptr, weight};
    }

    // Blend in parent order even when bodies were authored out of order.
    // Unbound children inherit the corrected parent, including hands and
    // the head. Interpolate orientation on the unit sphere to retain scale.
    for (auto& [pose, entries] : targets) {
        std::vector<bool> affected(entries.size());
        for (std::size_t i = 0; i < entries.size(); ++i) {
            auto& joint = pose->joints[i];
            const auto& target = entries[i];
            const bool inherited = joint.parent_index >= 0 && affected[joint.parent_index];
            if (!target.body && !inherited) continue;
            affected[i] = true;
            if (inherited)
                joint.world = multiply_matrix(joint.local, pose->joints[joint.parent_index].world);
            if (!target.body) continue;
            const auto& r = target.body->rotation;
            // A reduced ragdoll can skip twist joints, spine tips or
            // other pivots. Reconstruct the physical parent's orientation
            // through the unsimulated joints. Interpolating absolute
            // positions here would stretch limbs during the transition.
            int ancestor = joint.parent_index;
            Quaternion helpers{};
            if (target.actor && inherited) {
                while (ancestor >= 0 && !entries[ancestor].body) {
                    const auto& helper = pose->joints[ancestor];
                    const auto offset = euler_quaternion(body_rotation_from_pose(helper.local));
                    helpers = multiply_quaternion(offset, helpers);
                    ancestor = helper.parent_index;
                }
            }
            if (target.actor && ancestor >= 0 && entries[ancestor].actor == target.actor) {
                auto parent = euler_quaternion(entries[ancestor].body->rotation);
                if (ancestor != joint.parent_index) parent = multiply_quaternion(parent, helpers);
                const auto relative = multiply_quaternion(conjugate_quaternion(parent), euler_quaternion(r));
                const auto local_rotation = quaternion_euler(relative);
                auto local = rotation_matrix(local_rotation.x, local_rotation.y, local_rotation.z);
                for (int row : {0, 4, 8}) {
                    const double length = std::hypot(joint.local[row], joint.local[row+1], joint.local[row+2]);
                    for (int column = 0; column < 3; ++column) local[row+column] *= length;
                }
                std::copy_n(joint.local.begin() + 12, 3, local.begin() + 12);
                joint.local = interpolate_pose_matrix(joint.local, local, target.weight);
                joint.world = multiply_matrix(joint.local, pose->joints[joint.parent_index].world);
                continue;
            }
            Matrix4 goal = rotation_matrix(r.x, r.y, r.z);
            goal[12] = target.body->position.x;
            goal[13] = target.body->position.y;
            goal[14] = target.body->position.z;
            if (target.actor)
                goal = relative_pose(goal, character_to_world(*target.actor), joint.world);
            for (int row : {0, 4, 8}) {
                const auto& p = joint.world;
                const double length = std::hypot(goal[row], goal[row+1], goal[row+2]);
                if (length < 1e-12) continue;
                const double ratio = std::hypot(p[row], p[row+1], p[row+2]) / length;
                for (int column = 0; column < 3; ++column) goal[row+column] *= ratio;
            }
            joint.world = interpolate_pose_matrix(joint.world, goal, target.weight);
            joint.local = sampled_joint_local(joint, *pose);
        }
    }
}

bool Runtime::enter_ragdoll(const std::string& skeleton_id, EntityId character_root,
                            double blend_seconds, double muscle_strength) {
    const auto* pose_id = physics_pose_id(skeleton_id, character_root);
    if (!pose_id || !world_.skeletons.contains(*pose_id) || character_root == 0U ||
        !world_.transforms.contains(character_root) || !world_.rigid_bodies.contains(character_root) ||
        !std::isfinite(blend_seconds) ||
        !std::isfinite(muscle_strength) || blend_seconds < 0.0)
        return false;
    const bool has_physics = std::any_of(
        world_.physical_animation_bindings.begin(), world_.physical_animation_bindings.end(),
        [&](const PhysicalAnimationBinding& binding) {
            const auto* bound = physics_pose_id(binding.skeleton_id, binding.character_root);
            return bound && *bound == *pose_id && (!binding.character_root || binding.character_root == character_root) &&
                world_.rigid_bodies.contains(binding.body) &&
                world_.transforms.contains(binding.body);
        });
    if (!has_physics) return false;
    auto& state = ragdoll_states_[*pose_id];
    if (state.diagnostic.movement_locked)
        return state.diagnostic.character_root == character_root;
    state = {};
    if (auto it = character_motion_.find(character_root); it != character_motion_.end()) {
        // Previous anchors cannot survive a period of physical simulation.
        // Keep the immutable sole fit to avoid re-reading assets at recovery.
        auto& feet = it->second.foot_placement_;
        auto geometry = std::move(static_cast<SoleGeometry&>(feet));
        feet = {};
        static_cast<SoleGeometry&>(feet) = std::move(geometry);
    }
    state.diagnostic.skeleton_id = skeleton_id;
    state.diagnostic.character_root = character_root;
    state.diagnostic.phase = blend_seconds <= 1.0e-9 ? RagdollPhase::ragdoll : RagdollPhase::entering;
    state.diagnostic.phase_alpha = blend_seconds <= 1.0e-9 ? 1.0 : 0.0;
    state.diagnostic.effective_muscle_strength = blend_seconds <= 1.0e-9 ?
        std::clamp(muscle_strength, 0.0, 1.0) : 1.0;
    state.diagnostic.effective_physics_blend = blend_seconds <= 1.0e-9 ? 1.0 : 0.0;
    state.diagnostic.movement_locked = true;
    state.enter_seconds = blend_seconds;
    state.ragdoll_muscle_strength = std::clamp(muscle_strength, 0.0, 1.0);
    world_.events.push_back("RagdollRequested:" + skeleton_id);
    if (state.diagnostic.phase == RagdollPhase::ragdoll)
        world_.events.push_back("RagdollEntered:" + skeleton_id);
    return true;
}

bool Runtime::recover_ragdoll(EntityId actor, const std::string& skeleton_id,
                              double recovery_seconds, double get_up_seconds,
                              std::string face_up_clip, std::string face_down_clip) {
    const auto* pose = physics_pose_id(skeleton_id, actor);
    const auto* diagnostic = ragdoll_diagnostic(skeleton_id, actor);
    if (!pose || !diagnostic) return false;
    return recover_ragdoll(*pose, recovery_seconds, get_up_seconds,
                           std::move(face_up_clip), std::move(face_down_clip));
}

bool Runtime::recover_ragdoll(const std::string& skeleton_id,
                              double recovery_seconds, double get_up_seconds,
                              std::string face_up_clip, std::string face_down_clip) {
    auto found = ragdoll_states_.find(skeleton_id);
    if (found == ragdoll_states_.end() || !std::isfinite(recovery_seconds) ||
        !std::isfinite(get_up_seconds) || recovery_seconds < 0.0 || get_up_seconds < 0.0 ||
        found->second.diagnostic.phase == RagdollPhase::active)
        return false;
    const auto actor = found->second.diagnostic.character_root;
    const auto channel = character_motion_.find(actor);
    const auto& source = channel == character_motion_.end() ? skeleton_id : channel->second.rig_id_;
    if (!world_.transforms.contains(actor) || !world_.rigid_bodies.contains(actor)) return false;
    const auto valid_clip = [&](const std::string& clip_id) {
        if (clip_id.empty()) return true;
        const auto clip = world_.animation_clips.find(clip_id);
        return clip != world_.animation_clips.end() && clip->second.skeleton_id == source;
    };
    if (!valid_clip(face_up_clip) || !valid_clip(face_down_clip)) return false;
    RagdollState& state = found->second;
    if (state.diagnostic.phase == RagdollPhase::recovering ||
        state.diagnostic.phase == RagdollPhase::getting_up) return true;
    // Pick the most proximal simulated joint, not whichever component
    // happened to be serialized first.
    const auto& pose = world_.skeletons.at(skeleton_id);
    const PhysicalAnimationBinding* primary{};
    std::size_t first_index = pose.joints.size();
    for (const auto& binding : world_.physical_animation_bindings) {
        const auto* bound = physics_pose_id(binding.skeleton_id, binding.character_root);
        if (!bound || *bound != skeleton_id || !world_.transforms.contains(binding.body) ||
            (binding.character_root && binding.character_root != actor)) continue;
        const auto joint = pose.joint_indices.find(binding.joint_id);
        if (joint == pose.joint_indices.end() || joint->second >= first_index) continue;
        first_index = joint->second;
        primary = &binding;
    }
    if (!primary) return false;
    state.recovery_start_blend = state.diagnostic.effective_physics_blend;
    state.recovery_start_strength = state.diagnostic.effective_muscle_strength;
    const Transform& body_transform = world_.transforms.at(primary->body);
    state.diagnostic.face_up = std::sin(
        static_cast<double>(body_transform.rotation.x) * 0.017453292519943295) >= 0.0;
    state.face_up_clip = std::move(face_up_clip);
    state.face_down_clip = std::move(face_down_clip);
    Transform& root_transform = world_.transforms.at(state.diagnostic.character_root);
    state.recovery_start = root_transform.position;
    state.recovery_start_yaw = root_transform.rotation.y;
    // A rotated import basis can give a pelvis a very different heading
    // from the character controller. Keep the controller's authored facing.
    state.recovery_target_yaw = primary->character_root ? state.recovery_start_yaw : body_transform.rotation.y;
    state.diagnostic.recovery_position = body_transform.position;
    if (primary->character_root) {
        // Align XZ to the body without lifting the capsule to pelvis height.
        state.diagnostic.recovery_position.y = state.recovery_start.y;
    } else if (world_.simulation_settings.floor_enabled) {
        const auto collider = world_.colliders.find(state.diagnostic.character_root);
        state.diagnostic.recovery_position.y = collider == world_.colliders.end()
            ? std::max(0.0, state.diagnostic.recovery_position.y)
            : collider->second.half_extents.y - collider->second.center_offset.y;
    }
    if (auto root_body = world_.rigid_bodies.find(state.diagnostic.character_root);
        root_body != world_.rigid_bodies.end()) {
        root_body->second.velocity = {};
        root_body->second.angular_velocity = {};
        root_body->second.sleeping = false;
    }
    state.elapsed = 0.0;
    state.recovery_seconds = recovery_seconds;
    state.get_up_seconds = get_up_seconds;
    if (primary->character_root && channel != character_motion_.end())
        prepare_stand_up(state, pose, body_transform, first_index);
    state.diagnostic.get_up_variant = state.diagnostic.face_up ? "face_up" : "face_down";
    state.diagnostic.selected_get_up_clip = state.diagnostic.face_up
        ? state.face_up_clip : state.face_down_clip;
    if (state.stand_up) {
        // Recover to the locomotion idle, never to a stride frozen mid-fall.
        auto& motion = channel->second;
        if (!motion.idle_clip_.empty() && world_.animation_clips.contains(motion.idle_clip_)) {
            if (motion.active_animation_id_ != motion.idle_clip_) motion.animation_time_seconds_ = 0;
            motion.active_animation_id_ = motion.idle_clip_;
            motion.previous_animation_id_.clear();
            motion.directional_blend_animation_id_.clear();
            motion.directional_blend_target_animation_id_.clear();
            motion.directional_blend_weight_ = motion.directional_blend_target_weight_ = 0;
            motion.animation_playback_speed_ = 1;
        }
        state.diagnostic.procedural_get_up = true;
        world_.events.push_back("RagdollProceduralGetUp:" + state.diagnostic.skeleton_id +
                                ":" + state.diagnostic.get_up_variant);
    }
    state.diagnostic.phase = RagdollPhase::recovering;
    state.diagnostic.phase_alpha = recovery_seconds <= 1.0e-9 ? 1.0 : 0.0;
    state.diagnostic.movement_locked = true;
    world_.events.push_back(
        "RagdollRecoveryStarted:" + state.diagnostic.skeleton_id + ":" + state.diagnostic.get_up_variant);
    return true;
}

const RagdollDiagnostic* Runtime::ragdoll_diagnostic(const std::string& skeleton_id) const noexcept {
    const auto found = ragdoll_states_.find(skeleton_id);
    return found == ragdoll_states_.end() ? nullptr : &found->second.diagnostic;
}

const RagdollDiagnostic* Runtime::ragdoll_diagnostic(const std::string& skeleton_id,
                                                         EntityId actor) const noexcept {
    const auto* pose = physics_pose_id(skeleton_id, actor);
    const auto* result = pose ? ragdoll_diagnostic(*pose) : nullptr;
    return result && result->character_root == actor ? result : nullptr;
}

bool Runtime::ragdoll_locks_character(EntityId entity) const noexcept {
    return std::any_of(ragdoll_states_.begin(), ragdoll_states_.end(),
        [entity](const auto& item) {
            return item.second.diagnostic.character_root == entity &&
                item.second.diagnostic.movement_locked;
        });
}

void Runtime::apply_stand_up_poses() {
    for (auto& [id, state] : ragdoll_states_) {
        if (!state.stand_up) continue;
        const auto& diagnostic = state.diagnostic;
        auto& skeleton = world_.skeletons.at(id);
        const double progress = diagnostic.phase == RagdollPhase::getting_up ? diagnostic.phase_alpha : 0.0;
        pose_stand_up(skeleton, *state.stand_up, world_.transforms.at(diagnostic.character_root),
                      diagnostic.face_up, progress);
        // Convert the solved pose back to local space before the physics
        // and facial passes. Release the pose in parent space so limbs keep
        // their lengths even if the next idle has a different stance.
        const double fade = std::clamp((progress - 0.70) / 0.30, 0.0, 1.0);
        const double weight = fade * fade * (3.0 - 2.0 * fade);
        auto& joints = skeleton.joints;
        const auto set_local = [&](std::size_t index) {
            auto& joint = joints[index];
            const auto solved = sampled_joint_local(joint, skeleton);
            joint.local = weight == 0 ? solved : interpolate_pose_matrix(solved, joint.local, weight);
        };
        set_local(state.stand_up->pelvis);
        for (const auto& leg : state.stand_up->legs)
            for (const auto index : leg) set_local(index);
        if (state.stand_up->arms)
            for (const auto& arm : *state.stand_up->arms)
                for (const auto index : arm) set_local(index);
        auto& plan = *state.stand_up;
        if (diagnostic.phase == RagdollPhase::recovering && plan.fallen.size() == joints.size()) {
            // Interpolate from the pose the player actually saw. If a
            // twisted hip and chest unwind in different directions, adding
            // their local rotations can sweep the head through the floor.
            // Blend model-space orientations, retaining each joint offset.
            const auto t = diagnostic.phase_alpha;
            const auto blend = t*t*(3.0-2.0*t);
            const auto target = [&](std::size_t i) {
                const auto& a = plan.fallen[i];
                const auto& b = joints[i].world;
                return WorldVector3{std::lerp(a[12],b[12],blend),std::lerp(a[13],b[13],blend),
                                    std::lerp(a[14],b[14],blend)};
            };
            for (std::size_t i = 0; i < 4; ++i) {
                if (i >= 2 && !plan.arms) break;
                const auto& chain = i < 2 ? plan.legs[i] : (*plan.arms)[i-2];
                plan.bend_target[i] = target(chain[1]);
                plan.limb_target[i] = target(chain[2]);
            }
            const auto unwind = [&](std::size_t index) {
                auto& j = joints[index];
                j.world = interpolate_pose_matrix(plan.fallen[index], j.world, blend);
                if (index != plan.pelvis) {
                    const auto pose = multiply_matrix(j.local, joints[j.parent_index].world);
                    std::copy_n(pose.begin()+12,3,j.world.begin()+12);
                }
                j.local = sampled_joint_local(j, skeleton);
            };
            unwind(plan.pelvis);
            for (const auto i : plan.descendants.at(plan.pelvis)) unwind(i);
        } else if (weight > 0) {
            const auto rebuild = [&](std::size_t index) {
                auto& j = joints[index];
                j.world = j.parent_index < 0 ? j.local : multiply_matrix(j.local, joints[j.parent_index].world);
            };
            rebuild(state.stand_up->pelvis);
            for (const auto index : state.stand_up->descendants.at(state.stand_up->pelvis)) rebuild(index);
        }
    }
}

void Runtime::update_ragdoll_lifecycle(double step_seconds) {
    std::erase_if(ragdoll_states_, [&](const auto& entry) {
        const auto actor = entry.second.diagnostic.character_root;
        if (!world_.transforms.contains(actor) || !world_.rigid_bodies.contains(actor) ||
            !world_.skeletons.contains(entry.first)) return true;
        // Removing the last simulated body must release its owner's
        // movement lock even when other characters still have bodies.
        if (!entry.second.diagnostic.movement_locked) return false;
        return std::none_of(world_.physical_animation_bindings.begin(),
                            world_.physical_animation_bindings.end(), [&](const auto& binding) {
            if (binding.character_root && binding.character_root != actor) return false;
            const auto* pose = physics_pose_id(binding.skeleton_id, binding.character_root);
            return pose && *pose == entry.first && world_.rigid_bodies.contains(binding.body);
        });
    });
    for (auto& [pose_id, state] : ragdoll_states_) {
        const auto& skeleton_id = state.diagnostic.skeleton_id;
        state.elapsed += step_seconds;
        auto& diagnostic = state.diagnostic;
        if (state.stand_up) update_stand_up_support(state);
        const auto alpha_for = [&](double duration) {
            return duration <= 1.0e-9 ? 1.0 : std::clamp(state.elapsed / duration, 0.0, 1.0);
        };
        if (diagnostic.phase == RagdollPhase::entering) {
            diagnostic.phase_alpha = alpha_for(state.enter_seconds);
            diagnostic.effective_muscle_strength = 1.0 +
                (state.ragdoll_muscle_strength - 1.0) * diagnostic.phase_alpha;
            diagnostic.effective_physics_blend = diagnostic.phase_alpha;
            if (diagnostic.phase_alpha >= 1.0) {
                diagnostic.phase = RagdollPhase::ragdoll;
                state.elapsed = 0.0;
                world_.events.push_back("RagdollEntered:" + skeleton_id);
            }
        } else if (diagnostic.phase == RagdollPhase::ragdoll) {
            diagnostic.phase_alpha = 1.0;
            diagnostic.effective_muscle_strength = state.ragdoll_muscle_strength;
            diagnostic.effective_physics_blend = 1.0;
        } else if (diagnostic.phase == RagdollPhase::recovering) {
            diagnostic.phase_alpha = alpha_for(state.recovery_seconds);
            // An interrupted entry starts from the actual blend. Jumping
            // straight to full physics here visibly pops the character.
            diagnostic.effective_muscle_strength = state.recovery_start_strength +
                (1.0 - state.recovery_start_strength) * diagnostic.phase_alpha;
            // The procedural motion starts in a braced posture, so hand
            // control to its planted legs before the weight transfer.
            const double t = diagnostic.phase_alpha;
            diagnostic.effective_physics_blend = state.recovery_start_blend *
                (state.stand_up ? 1.0 - t * t * (3.0 - 2.0 * t) :
                 state.get_up_seconds <= 1e-9 ? (1.0 - t) : 1.0);
            if (auto root = world_.transforms.find(diagnostic.character_root);
                root != world_.transforms.end()) {
                const double alpha = state.stand_up ? t*t*(3.0-2.0*t) : t;
                root->second.position = add(
                    state.recovery_start,
                    scale(subtract(diagnostic.recovery_position, state.recovery_start), alpha));
                const double yaw_delta = std::remainder(
                    state.recovery_target_yaw - state.recovery_start_yaw, 360.0);
                root->second.rotation.y = static_cast<float>(state.recovery_start_yaw + yaw_delta * alpha);
            }
            if (diagnostic.phase_alpha >= 1.0) {
                diagnostic.phase = RagdollPhase::getting_up;
                diagnostic.phase_alpha = 0.0;
                state.elapsed = 0.0;
                if (!diagnostic.selected_get_up_clip.empty()) {
                    auto& motion = motion_for_actor(diagnostic.character_root, diagnostic.selected_get_up_clip);
                    motion.previous_animation_id_ = motion.active_animation_id_;
                    motion.previous_animation_time_seconds_ = motion.animation_time_seconds_;
                    motion.active_animation_id_ = diagnostic.selected_get_up_clip;
                    motion.animation_blend_elapsed_seconds_ = 0.0;
                    motion.animation_blend_duration_seconds_ = std::min(0.12, state.get_up_seconds);
                    motion.directional_blend_animation_id_.clear();
                    motion.directional_blend_target_animation_id_.clear();
                    motion.directional_blend_weight_ = motion.directional_blend_target_weight_ = 0.0;
                    motion.animation_playback_speed_ = 1.0;
                    motion.animation_time_seconds_ = 0.0;
                    motion.animation_playing_ = true;
                }
                world_.events.push_back(
                    "RagdollGetUpStarted:" + skeleton_id + ":" + diagnostic.get_up_variant);
            }
        } else if (diagnostic.phase == RagdollPhase::getting_up) {
            diagnostic.phase_alpha = alpha_for(state.get_up_seconds);
            diagnostic.effective_muscle_strength = 1.0;
            diagnostic.effective_physics_blend = state.stand_up ? 0.0 :
                state.recovery_start_blend * (1.0 - diagnostic.phase_alpha);
            if (diagnostic.phase_alpha >= 1.0) {
                diagnostic.phase = RagdollPhase::active;
                diagnostic.movement_locked = false;
                // Movement input was still gated at the start of this tick.
                // Give the idle pose its normal foot solve on release too.
                if (state.stand_up && terrain_characters_.contains(diagnostic.character_root)) {
                    auto m = character_motion_.find(diagnostic.character_root);
                    if (m != character_motion_.end()) m->second.locomotion_entity_ = diagnostic.character_root;
                    auto& ground = terrain_characters_.at(diagnostic.character_root);
                    ground.support = state.stand_up->base.id;
                    ground.support_frame = state.stand_up->base.frame;
                    ground.grounded = ground.support || ground.grounded;
                }
                state.stand_up.reset();
                diagnostic.effective_physics_blend = 0.0;
                state.elapsed = 0.0;
                world_.events.push_back("RagdollRecovered:" + skeleton_id);
            }
        } else {
            diagnostic.phase_alpha = 1.0;
            diagnostic.effective_muscle_strength = 1.0;
            diagnostic.effective_physics_blend = 0.0;
            diagnostic.movement_locked = false;
        }
    }
}

const CrowdNavigation* Runtime::crowd_navigation(EntityId actor) const noexcept {
    const auto found = crowd_routes_.find(actor);
    return found == crowd_routes_.end() ? nullptr : &found->second.status;
}

namespace {
WorldVector3 support_local(const Transform& frame, const WorldVector3& point) {
    const auto v=subtract(point,frame.position);
    const auto basis=box_basis(frame);
    return {dot(v,basis[0]),dot(v,basis[1]),dot(v,basis[2])};
}
WorldVector3 on_support(const Transform& frame, const WorldVector3& local) {
    return add(frame.position,rotate_local_vector(local,frame.rotation));
}
// A crowd grid already includes the agent radius and half a cell of sweep
// clearance. Scan the remaining route once for a span too narrow to pass.
// Keep this independent of local steering and of the character's frame rate.
bool next_single_file_span(const NavigationGridCache& grid, WorldVector3 from,
                           const std::vector<NavigationWaypoint>& path, std::size_t waypoint,
                           WorldVector3& entrance, WorldVector3& exit) {
    if (grid.obstacle_cells.empty()) return false;
    const double size = grid.cell_size;
    // A second walker needs a full diameter plus endpoint rounding.
    const int width = static_cast<int>(std::min(2 * grid.agent_radius / size + 1.,
        double(std::max(grid.rows,grid.columns))));
    bool narrow = false;
    for (; waypoint < path.size(); ++waypoint) {
        const auto end = path[waypoint].point;
        const auto delta = subtract(end,from);
        const bool horizontal = std::abs(delta.x) >= std::abs(delta.z);
        const int steps = static_cast<int>(std::ceil(std::max(std::abs(delta.x),std::abs(delta.z)) / size));
        for (int i=0; i<steps; ++i) {
            auto point = add(from, scale(delta, double(i)/steps));
            const auto x = static_cast<int>(std::floor((point.x-grid.minimum_x)/size));
            const auto z = static_cast<int>(std::floor((point.z-grid.minimum_z)/size));
            const auto open = [&](int offset) {
                const int u=x+(horizontal?0:offset), v=z+(horizontal?offset:0);
                return u>=0 && v>=0 && u<int(grid.columns) && v<int(grid.rows) &&
                    !grid.blocked[v*grid.columns+u];
            };
            // Require obstacles on both sides. Open space beside a
            // single wall must allow the ordinary passing behavior.
            int lo=0, hi=0;
            if (!open(0)) continue;
            while (lo>-width && open(lo-1)) --lo;
            while (hi-lo<width && open(hi+1)) ++hi;
            if (hi-lo>=width || (horizontal ? z+lo : x+lo)<=0 ||
                (horizontal ? z+hi+1>=int(grid.rows) : x+hi+1>=int(grid.columns))) {
                if (narrow) return true;
                continue;
            }
            if (horizontal) point.z=grid.minimum_z+(z+.5*(lo+hi+1))*size;
            else point.x=grid.minimum_x+(x+.5*(lo+hi+1))*size;
            if (!narrow) entrance=point;
            exit=point;
            narrow=true;
        }
        from=end;
    }
    return narrow;
}

bool separated_floors(double a, const CrowdNavigation& one, double b, const CrowdNavigation& two) {
    if (!one.follows_terrain || !two.follows_terrain) return false;
    a-=one.ground_offset;
    b-=two.ground_offset;
    return a+one.agent_height<=b+1.e-6 || b+two.agent_height<=a+1.e-6;
}

template<class Walker>
void queue_at_passages(std::vector<Walker>& walkers, const std::map<double,NavigationGridCache>& grids,
                       double cell_size, double dt, const auto& clear, const auto& distance) {
    // Velocity sampling cannot solve a head-on conflict once both
    // queues are inside a one-person passage. Yield in the approach room,
    // leaving space for the incumbent queue to emerge before reversing.
    std::vector<Walker*> single_file;
    if (walkers.size()<2) return;
    for (auto& w : walkers) {
        if (!w.route || dot(w.desired,w.desired)<1.e-12) continue;
        auto& r=*w.route;
        if (r.surveyed_plan!=r.status.path_plans) {
            r.yielded=false;
            r.surveyed_plan=r.status.path_plans;
            r.single_file=next_single_file_span(grids.at(w.radius),w.start,
                r.path,r.waypoint,r.entrance,r.exit);
        }
        if (!r.single_file) continue;
        const auto length=distance(r.entrance,r.exit);
        if (length<cell_size*.5) { r.single_file=false; continue; }
        w.lane=scale(subtract(r.exit,r.entrance),1./length);
        w.lane.y=0;
        w.to_entrance=dot(w.lane,subtract(r.entrance,w.start));
        if (w.to_entrance+length < -2*w.radius) {
            r.single_file=false;
            r.surveyed_plan=0;
            continue;
        }
        // Begin yielding five body widths away or at the configured
        // lookahead, whichever leaves more room to form a queue.
        if (w.to_entrance <= std::max(w.radius*10.,r.speed*w.profile->avoidance_horizon))
            single_file.push_back(&w);
    }
    const auto priority=[](const Walker& a) {
        return std::tuple{a.to_entrance>0., -a.profile->avoidance_priority, a.to_entrance, a.actor};
    };
    for (auto* w : single_file) {
        Walker* first=w;
        int ahead=0;
        bool opposed=false;
        for (auto* v : single_file) {
            const bool opposite=dot(w->lane,v->lane)<0;
            const auto& near_end=opposite ? v->route->exit : v->route->entrance;
            if (distance(w->route->entrance,near_end)>w->radius+v->radius ||
                separated_floors(w->route->entrance.y,w->route->status,near_end.y,v->route->status)) continue;
            if (opposite) opposed=true;
            else if (v->to_entrance<w->to_entrance ||
                     (v->to_entrance==w->to_entrance && v->actor<w->actor)) ++ahead;
            if (priority(*v)<priority(*first)) first=v;
        }
        if (!opposed || dot(first->lane,w->lane)>0) {
            if (!w->route->yielded) continue;
            const auto join = subtract(w->route->entrance,scale(w->lane,w->radius));
            auto offset=subtract(join,w->start);
            offset.y=0;
            const auto gap=vector_length(offset);
            if (gap<w->radius*.25 || w->to_entrance<=w->radius) w->route->yielded=false;
            else if (dt>0.) w->desired=scale(offset,std::min(1./dt,w->route->speed/gap));
            continue;
        }
        w->route->yielded=true;
        // Stand on the right shoulder. If it is blocked use the other
        // side, then wait rather than push another walker out of the way.
        // A body width plus a 30% buffer for turning at the mouth.
        const double spacing=2.6*w->radius;
        const auto base=subtract(w->route->entrance,scale(w->lane,spacing*(1.+ahead)));
        WorldVector3 sidestep{};
        const WorldVector3 right{w->lane.z,0,-w->lane.x};
        for (double sign:{1.,-1.}) {
            const auto bay=add(base,scale(right,sign*spacing));
            if (!clear(w->actor,bay,w->radius)) continue;
            sidestep=subtract(bay,w->start);
            sidestep.y=0;
            break;
        }
        const double gap=vector_length(sidestep);
        w->desired=gap>0.015 && dt>0. ? scale(sidestep,std::min(1./dt,w->route->speed/gap)) : WorldVector3{};
        ++w->route->status.avoidance_steps;
    }
}
}  // namespace

void Runtime::advance_crowd(double dt) {
    const auto& settings = world_.navigation_settings;
    std::erase_if(crowd_routes_, [&](const auto& item) {
        const auto& [actor, route] = item;
        const bool stopped = !route.requested || !world_.transforms.contains(actor) ||
            !world_.transforms.contains(route.status.target) || !world_.navigation_agents.contains(actor);
        if (stopped && route.status.follows_terrain) {
            terrain_characters_.erase(actor);
            if (auto it = character_motion_.find(actor); it != character_motion_.end())
                it->second.locomotion_entity_ = 0;
        }
        return stopped;
    });
    if (crowd_routes_.empty()) {
        crowd_grids_.clear();
        return;
    }
    const auto distance = [](const WorldVector3& a, const WorldVector3& b) {
        const double x = a.x - b.x, z = a.z - b.z;
        return std::sqrt(x * x + z * z);
    };
    std::vector<NavigationObstacleFootprint> obstacles;
    obstacles.reserve(world_.navigation_obstacles.size());
    for (const auto id : world_.navigation_obstacles) {
        if (active_navigation_obstacle(world_, id))
            obstacles.push_back(navigation_obstacle_footprint(world_.transforms.at(id), world_.colliders.at(id)));
    }
    const auto clear = [&](EntityId id, const WorldVector3& point, double radius) {
        if (point.x < settings.minimum_x || point.x > settings.maximum_x ||
            point.z < settings.minimum_z || point.z > settings.maximum_z ||
            navigation_area_excluded(world_, id, point)) return false;
        for (const auto& shape : obstacles)
            if (intersects_navigation_obstacle(shape, point, radius)) return false;
        return true;
    };
    // Build one occupancy grid per radius, never one per walker. Moving
    // agents are local neighbors, not new static obstacles to rasterize.
    const auto columns = std::ceil((settings.maximum_x - settings.minimum_x) / settings.cell_size);
    const auto rows = std::ceil((settings.maximum_z - settings.minimum_z) / settings.cell_size);
    if (!(columns > 0 && rows > 0 && columns * rows <= 262144.0))
        throw std::runtime_error("Invalid crowd navigation bounds");
    std::set<double> refreshed;
    struct Walker {
        EntityId actor;
        WorldVector3 start;
        double radius;
        WorldVector3 desired{}, step{};
        CrowdRoute* route{};
        const NavigationAgentProfile* profile{};
        WorldVector3 course{};
        CrowdTerrain terrain{};
        CrowdGround landing{};
        WorldVector3 lane{};
        double to_entrance{};
    };
    auto& floors=crowd_surfaces_;
    CrowdExits exits;
    std::array<double,5> exit_profile{};
    const bool ground_moved = terrain_mesh_motion_;
    bool terrain_changed = false, decks_moved = false;
    if (std::any_of(crowd_routes_.begin(), crowd_routes_.end(),
                    [](const auto& item) { return item.second.status.follows_terrain; })) {
        std::vector<std::array<double,16>> geometry;
        std::vector<CrowdFloor> boxes, decks;
        for (const auto& [id, collider] : world_.colliders) {
            if (collider.shape != ColliderShape::box || collider.trigger ||
                world_.navigation_obstacles.contains(id) || world_.navigation_agents.contains(id) ||
                !world_.transforms.contains(id) || !world_.entity_active(id)) continue;
            const auto body = world_.rigid_bodies.find(id);
            const bool deck = body != world_.rigid_bodies.end() && body->second.kinematic;
            if (!deck && body!=world_.rigid_bodies.end() && body->second.dynamic) continue;
            const auto [frame, box] = effective_primitive_collider(world_.transforms.at(id), collider);
            const auto basis = box_basis(frame);
            const auto& normal = basis[1];
            if (normal.y <= 1.e-6) continue;
            const auto top = add(frame.position, scale(normal, box.half_extents.y));
            const double thickness=2*box.half_extents.y/normal.y;
            (deck ? decks : boxes).push_back({top,normal,basis[0],basis[2],
                box.half_extents.x,box.half_extents.z,id,thickness});
            geometry.push_back({top.x,top.y,top.z,normal.x,normal.y,normal.z,
                                basis[0].x,basis[0].y,basis[0].z,basis[2].x,basis[2].y,basis[2].z,
                                box.half_extents.x,box.half_extents.z,static_cast<double>(id),thickness});
            if (deck) geometry.back()[14]=-static_cast<double>(id);
            if (deck && geometry.size()<=crowd_floor_geometry_.size() &&
                crowd_floor_geometry_[geometry.size()-1][14]!=geometry.back()[14]) terrain_changed=true;
            if (deck && geometry.size()<=crowd_floor_geometry_.size() &&
                crowd_floor_geometry_[geometry.size()-1]!=geometry.back()) decks_moved=true;
            if (!deck && geometry.size()<=crowd_floor_geometry_.size() &&
                crowd_floor_geometry_[geometry.size()-1]!=geometry.back()) terrain_changed=true;
        }
        terrain_changed |= terrain_meshes_changed_ || geometry.size()!=crowd_floor_geometry_.size();
        if (terrain_changed || decks_moved) crowd_floor_geometry_ = std::move(geometry);
        const bool rebuild = terrain_changed || (terrain_mesh_motion_ && !floors.refit_terrain(terrain_meshes_));
        terrain_mesh_motion_=terrain_meshes_changed_=false;
        if (rebuild) {
            floors.clear();
            floors.faces=std::move(boxes);
            for (const auto& face:terrain_meshes_.faces) {
                const auto body=world_.rigid_bodies.find(face.entity);
                if (body!=world_.rigid_bodies.end() && body->second.dynamic && !body->second.kinematic) continue;
                if (!world_.navigation_obstacles.contains(face.entity) && !world_.navigation_agents.contains(face.entity))
                    floors.faces.push_back(face);
            }
            floors.build();
        }
        if (decks_moved || rebuild) {
            floors.decks=std::move(decks);
            floors.layered |= !floors.decks.empty();
        }
    }
    std::vector<Walker> walkers;
    walkers.reserve(crowd_routes_.size() + 1);
    for (auto& [actor, route] : crowd_routes_) {
        auto& status = route.status;
        const auto& profile = world_.navigation_agents.at(actor);
        auto& pose=world_.transforms.at(actor);
        auto& start=pose.position;
        auto goal=world_.transforms.at(status.target).position;
        const WorldVector3 anchor_offset{0,status.ground_offset,0};
        const auto local_feet=[&](const Transform& t,WorldVector3 v){
            return support_local(t,subtract(v,anchor_offset));
        };
        const auto above_deck=[&](const Transform& t,WorldVector3 v){
            return add(on_support(t,v),anchor_offset);
        };
        const auto is_deck=[&](EntityId id) {
            const auto body=world_.rigid_bodies.find(id);
            return body!=world_.rigid_bodies.end() && body->second.kinematic &&
                   world_.entity_active(id) && world_.transforms.contains(id) && world_.colliders.contains(id);
        };
        if (status.goal_platform) {
            const auto deck=status.goal_platform;
            if (!is_deck(deck)) throw std::runtime_error("Crowd goal platform is missing or inactive");
            if (!route.has_goal) {
                status.initial_platform=initial_decks_.contains(deck) ? initial_decks_.at(deck) : world_.transforms.at(deck);
                status.goal_local_position=local_feet(status.initial_platform,goal);
                route.has_goal=true;
                // The graph can move the platform before the first navigation
                // tick. Carry only starts actually supported by the initial deck.
                if (!route.attached && !status.path_plans && !status.support_id) {
                    const auto& collider=world_.colliders.at(deck);
                    WalkSurfaceIndex initial;
                    if (collider.shape==ColliderShape::box) {
                        const auto [frame,box]=effective_primitive_collider(status.initial_platform,collider);
                        const auto axes=box_basis(frame);
                        if (axes[1].y>1.e-6) initial.faces.push_back({add(frame.position,scale(axes[1],box.half_extents.y)),
                            axes[1],axes[0],axes[2],box.half_extents.x,box.half_extents.z,deck});
                    } else initial.add_mesh(deck,status.initial_platform,collider);
                    initial.visit(start.x,start.z,[&](const CrowdFloor& f){
                        double y;
                        if (f.supports(start.x,start.z,y) && std::abs(y+status.ground_offset-start.y)<=.05) {
                            status.support_id=deck;
                            route.last_support=status.initial_platform;
                            route.attached=true;
                        }
                    });
                }
            }
            goal=above_deck(world_.transforms.at(deck),status.goal_local_position);
        }
        if (route.attached && is_deck(status.support_id)) {
            const auto& now=world_.transforms.at(status.support_id);
            const auto& last=route.last_support;
            const auto carry=[&](WorldVector3 v){return above_deck(now,local_feet(last,v));};
            const auto moved=carry(start);
            status.carried_distance+=vector_length(subtract(moved,start));
            start=moved;
            pose.rotation.y+=std::remainder(now.rotation.y-last.rotation.y,360.f);
            if (status.goal_platform==status.support_id && route.path.size()==1)
                route.planned_goal=goal;
            route.last_support=now;
        } else route.attached=false;
        status.authored_height=goal.y;
        status.waiting_for_deck=status.moving_ground_goal=false;
        bool in_transit=false, leg_changed=false;
        const double radius = navigation_agent_radius(world_, actor);
        const bool radius_changed = status.radius != radius;
        status.radius = radius;
        status.goal_position=goal;
        CrowdTerrain terrain;
        bool supported = true, on_goal_surface=true;
        if (status.follows_terrain) {
            const std::array<double,5> key{radius,route.maximum_slope,route.step_height,status.ground_offset,status.agent_height};
            if (exit_profile != key) {
                exit_profile = key;
                exits.clear();
            }
            terrain = {&floors, std::cos(route.maximum_slope * 0.017453292519943295), route.step_height, radius, &exits,status.ground_offset,status.agent_height};
            const auto ground = terrain.sample(start);
            const auto destination = terrain.sample(goal);
            if (destination.face) {
                const auto& shape = world_.colliders.at(destination.face->entity);
                if (shape.terrain_wave && !status.goal_platform &&
                    std::abs(goal.y-status.ground_offset-destination.height)<=shape.terrain_wave->amplitude+.05) {
                    goal.y = destination.height + status.ground_offset;
                    status.moving_ground_goal=true;
                }
            }
            status.goal_position=goal;
            on_goal_surface=ground.face && (!status.goal_platform || ground.face->entity==status.goal_platform);
            // Landing already checked the entire footprint. Reuse that check
            // only on unchanged floors, with the same pose and agent settings.
            // Sample the center every tick so clearance and support stay current.
            const bool stationary = !terrain_changed && !ground_moved && !radius_changed &&
                floors.decks.empty() && route.grid_revision && !status.failed && status.support_id;
            const bool same_start = stationary && ground.face && ground.face->entity==status.support_id &&
                std::abs(start.y-status.ground_height-status.ground_offset)<1.e-8 &&
                vector_length(subtract(local_feet(world_.transforms.at(status.support_id),start),
                                       status.support_local_position))<1.e-8;
            const bool same_destination = stationary && destination.face &&
                goal.x==route.planned_goal.x && goal.y==route.planned_goal.y && goal.z==route.planned_goal.z;
            supported = (same_start || terrain.supports(start,ground)) &&
                (same_destination || terrain.supports(goal,destination)) &&
                (!status.goal_platform || destination.face->entity==status.goal_platform) &&
                std::abs(destination.height + status.ground_offset - goal.y) <= 0.05 &&
                std::abs(ground.height + status.ground_offset - start.y) <= route.step_height + 0.05;
            if (supported) start.y = ground.height + status.ground_offset;
            if (supported && !shuttles_.empty()) {
                const EntityId here = ground.face->entity, there = destination.face->entity;
                if (terrain_changed || radius_changed || there!=route.destination_floor ||
                    (route.crossing<route.crossings.size() && here!=route.crossings[route.crossing].from &&
                     here!=route.crossings[route.crossing].to)) {
                    route.destination_floor = there;
                    route.crossings = transit::connections(world_,floors,here,there,start,radius,
                                                           status.ground_offset,route.speed);
                    route.crossing=0;
                    route.crossing_now=false;
                    leg_changed=true;
                }
                while (route.crossing<route.crossings.size()) {
                    const auto& edge = route.crossings[route.crossing];
                    const auto enter = transit::shifted(world_,edge.from,edge.entrance,edge.departure,false);
                    const auto leave = transit::shifted(world_,edge.to,edge.exit,edge.arrival,false);
                    if (here==edge.to && (distance(start,leave)<=.035 ||
                        transit::time_left(world_,edge.from,edge.departure)==0 ||
                        transit::time_left(world_,edge.to,edge.arrival)==0)) {
                        ++route.crossing;
                        route.crossing_now=false;
                        leg_changed=true;
                        continue;
                    }
                    const double available = std::min(transit::time_left(world_,edge.from,edge.departure),
                                                      transit::time_left(world_,edge.to,edge.arrival));
                    if (route.crossing_now && available<=0) {
                        route.crossing_now=false;
                        leg_changed=true;
                    }
                    if (!route.crossing_now && distance(start,enter)<=.035) {
                        // A timetable alone is never a bridge. Verify the entire
                        // crossing against the surfaces at this exact tick.
                        if (route.speed>0 && available>=distance(start,leave)/route.speed &&
                            terrain.walkable(start,leave)) {
                            route.crossing_now=true;
                            leg_changed=true;
                        } else status.waiting_for_deck=true;
                    }
                    goal=route.crossing_now ? leave : enter;
                    in_transit=true;
                    break;
                }
            }
        }
        walkers.push_back({actor, start, radius, {}, {}, &route, &profile, {}, terrain});
        auto& grid = crowd_grids_[radius];
        if (refreshed.insert(radius).second)
            update_navigation_grid_cache(world_, actor, grid, static_cast<std::size_t>(columns),
                                         static_cast<std::size_t>(rows), &obstacles);
        const auto goal_distance = [&](const WorldVector3& point) {
            const double planar=distance(point,goal);
            return status.follows_terrain ? std::hypot(planar,point.y-goal.y) : planar;
        };
        status.target_distance = in_transit ? vector_length(subtract(start,status.goal_position)) : goal_distance(start);
        const bool was_arrived = status.arrived;
        status.arrived = supported && !in_transit && on_goal_surface && status.target_distance <= route.stop + 1.0e-8;
        if (status.arrived || status.waiting_for_deck) {
            status.failed = false;
            continue;
        }
        if (status.moving_ground_goal) route.planned_goal.y=goal.y;
        if (in_transit && route.attached && !leg_changed && route.path.size()==1)
            route.planned_goal=goal;
        const bool moved = goal_distance(route.planned_goal) >= route.repath ||
            (status.follows_terrain && std::abs(goal.y-route.planned_goal.y) > route.step_height+.05);
        // A rigid ride preserves a straight line on the same surface.
        // Recheck detached paths when moving geometry connects or blocks them.
        const bool deck_change = decks_moved && status.follows_terrain && !in_transit &&
            (status.failed || (route.attached && (status.goal_platform!=status.support_id || route.path.size()>1)) ||
             (status.goal_platform && !route.attached));
        if (leg_changed || was_arrived || radius_changed || !status.path_plans || moved || deck_change ||
            (status.follows_terrain && (terrain_changed || (!supported && !status.failed))) ||
            route.grid_revision != grid.revision) {
            route.grid_revision = grid.revision;
            route.parked_count = 0;
            route.planned_goal = goal;
            route.waypoint = 0;
            route.path.clear();
            if (supported && clear(actor, goal, radius)) {
                // Skip search and allocation for direct runs on open ground.
                if (obstacles.empty() && world_.navigation_areas.empty() &&
                    (!status.follows_terrain || terrain.walkable(start,goal)))
                    route.path.push_back(NavigationWaypoint{goal});
                else
                    route.path = plan_navigation_path(world_, actor, goal, grid, true,
                                                      status.follows_terrain ? &terrain : nullptr);
            }
            status.failed = route.path.empty();
            ++status.path_plans;
            const char* event = status.failed ? "AINavigationPathFailed:" :
                status.path_plans > 1 ? "AINavigationPathReplanned:" : "AINavigationPathSet:";
            world_.events.push_back(std::string(event) + world_.name(actor) + ":" + world_.name(status.target));
        }
        if (status.failed) continue;
        // Base passing decisions on original destinations. Two walkers
        // rounding opposite sides of a bend may still be moving together.
        walkers.back().course = subtract(goal, start);
        walkers.back().course.y = 0;
        route.path.back().point = goal;
        // A bend marks a clear corridor, not a checkpoint. Requiring every
        // walker to touch its exact center causes traffic to jam even when
        // there is a straight, clear route around the corner.
        while (route.waypoint + 1 < route.path.size()) {
            if (distance(start, route.path[route.waypoint].point) >= settings.cell_size * 0.25) {
                if (!world_.navigation_areas.empty()) break;
                const auto& next = route.path[route.waypoint + 1].point;
                if (status.follows_terrain && !terrain.walkable(start, next)) break;
                const double length = distance(start, next);
                const double steps = std::max(1.0, std::ceil(length / (settings.cell_size * 0.4)));
                const auto delta = scale(subtract(next, start), 1.0 / steps);
                bool visible = true;
                for (double i = 0.5; i < steps; i += 1.0) {
                    if (!clear(actor, add(start, scale(delta, i)), radius + 0.5 * length / steps)) {
                        visible = false;
                        break;
                    }
                }
                if (visible) {
                    for (const auto& [id, parked] : crowd_routes_) {
                        if (!parked.status.arrived || id == actor ||
                            separated_floors(start.y,status,world_.transforms.at(id).position.y,parked.status)) continue;
                        if (navigation_point_segment_distance_2d(world_.transforms.at(id).position, start, next) <
                            radius + parked.status.radius) { visible = false; break; }
                    }
                }
                if (!visible) break;
            }
            ++route.waypoint;
        }
        const auto& point = route.path[route.waypoint].point;
        auto toward = subtract(point, start);
        toward.y = 0.0;
        const double length = distance(start, point);
        if (length > 1.0e-9 && dt > 0)
            walkers.back().desired = scale(toward, std::min(route.speed / length, 1.0 / dt));
    }
    std::erase_if(crowd_grids_, [&](const auto& item) { return !refreshed.contains(item.first); });

    // A paused route does not make the character disappear.
    for (const auto& [id, profile] : world_.navigation_agents) {
        if (!profile.avoidance_enabled || crowd_routes_.contains(id) || !world_.transforms.contains(id) ||
            world_.navigation_obstacles.contains(id) || (world_.roles.contains(id) && world_.roles.at(id) == "player"))
            continue;
        walkers.push_back({id, world_.transforms.at(id).position, navigation_agent_radius(world_, id)});
    }
    // The player's controller keeps authority over its own motion. Predict
    // its next step so walkers can yield without displacing the player.
    for (const auto& [id, role] : world_.roles) {
        if (role != "player" || crowd_routes_.contains(id) || !world_.transforms.contains(id)) continue;
        const auto& transform = world_.transforms.at(id);
        double radius = navigation_agent_radius(world_, id);
        if (const auto shape = world_.colliders.find(id); shape != world_.colliders.end()) {
            const auto extents = collider_world_half_extents(transform, shape->second);
            radius = std::max(radius, std::max(extents.x, extents.z));
        }
        WorldVector3 velocity{};
        if (const auto body = world_.rigid_bodies.find(id); body != world_.rigid_bodies.end())
            velocity = {body->second.velocity.x, 0, body->second.velocity.z};
        walkers.push_back({id, transform.position, radius, velocity, scale(velocity, dt)});
    }
    // Reserve near-term steps by priority and stable entity id. Against
    // unprocessed neighbors assume no motion for the hard separation test.
    std::sort(walkers.begin(), walkers.end(), [](const Walker& a, const Walker& b) {
        const int pa = a.profile ? a.profile->avoidance_priority : 101;
        const int pb = b.profile ? b.profile->avoidance_priority : 101;
        return pa != pb ? pa > pb : a.actor < b.actor;
    });
    if (!obstacles.empty()) queue_at_passages(walkers, crowd_grids_, settings.cell_size, dt, clear, distance);
    std::size_t parked_count = std::count_if(walkers.begin(), walkers.end(),
        [](const Walker& other) { return other.route && other.route->status.arrived; });
    std::vector<const Walker*> nearby;
    double fastest = 0, widest = 0;
    for (const auto& other : walkers) {
        fastest = std::max(fastest, vector_length(other.desired));
        widest = std::max(widest, other.radius);
    }
    for (auto& walker : walkers) {
        if (!walker.route) continue;
        auto& route = *walker.route;
        auto& status = route.status;
        const auto& profile = *walker.profile;
        const double speed = vector_length(walker.desired);
        auto& transform = world_.transforms.at(walker.actor);
        if (speed > 1.0e-8) {
            const double horizon = std::max(dt, profile.avoidance_horizon);
            const double reach = (speed + fastest) * horizon +
                (walker.radius + widest) * std::max(1.0, profile.avoidance_radius_multiplier);
            nearby.clear();
            bool oncoming = false;
            for (const auto& other : walkers) {
                if (other.actor == walker.actor || std::abs(walker.start.x-other.start.x)>reach ||
                    std::abs(walker.start.z-other.start.z)>reach) continue;
                if (other.route) {
                    if (separated_floors(walker.start.y,status,other.start.y,other.route->status)) continue;
                } else if (status.follows_terrain) {
                    // The player or a paused walker can be above this corridor.
                    const auto shape=world_.colliders.find(other.actor);
                    const double feet=walker.start.y-status.ground_offset;
                    if (shape!=world_.colliders.end()) {
                        const auto& pose=world_.transforms.at(other.actor);
                        const double y=collider_bounds_center(pose,shape->second).y;
                        const double half=collider_world_half_extents(pose,shape->second).y;
                        if (y-half>=feet+status.agent_height || y+half<=feet) continue;
                    } else if (std::abs(feet-other.start.y)>=status.agent_height) continue;
                }
                nearby.push_back(&other);
                if (dot(walker.course, other.course) < 0.0) oncoming = true;
            }
            // Sample velocities on both sides of the preferred path. The
            // first equal-cost choice is always the walker's right, so two
            // oncoming agents do not repeatedly choose the same lane.
            static constexpr double headings[][2] = {
                {1,0}, {0.96,0.28}, {0.96,-0.28}, {0.8,0.6}, {0.8,-0.6},
                {0.6,0.8}, {0.6,-0.8}, {0.28,0.96}, {0.28,-0.96}, {0,1}, {0,-1},
                {-0.28,0.96}, {-0.28,-0.96}, {-0.6,0.8}, {-0.6,-0.8}, {-0.8,0.6}, {-0.8,-0.6}, {-1,0},
            };
            double best = std::numeric_limits<double>::infinity();
            for (const auto& heading : headings) {
                const double forward = heading[0], side = heading[1];
                // Yield backwards only in opposing traffic. Without
                // a consistent passing side dense flows can oscillate.
                if (forward < 0.0 && !oncoming) break;
                double score = 1.0 - forward + (oncoming && side < 0 ? 0.25 : 0.0);
                if (score >= best) continue;
                const auto& v = walker.desired;
                const WorldVector3 candidate{v.x * forward + v.z * side, 0, v.z * forward - v.x * side};
                const auto step = scale(candidate, dt);
                bool legal = true;
                for (const auto* other : nearby) {
                    auto offset = subtract(other->start, walker.start);
                    offset.y = 0;
                    const double spacing = walker.radius + other->radius;
                    const auto relative_step = subtract(step, other->step);
                    const double dd = dot(relative_step, relative_step);
                    const double approach = dot(offset, relative_step);
                    if (approach > 0.0 && dd > 0.0) {
                        const auto closest = subtract(offset, scale(relative_step, std::min(1.0, approach / dd)));
                        if (dot(closest, closest) < spacing * spacing) {
                            legal = false;
                            break;
                        }
                    }
                    const auto closing = subtract(candidate, other->desired);
                    const double rate = dot(closing, closing);
                    const double time = rate > 1.0e-10 ? dot(offset, closing) / rate : 0;
                    if (time <= 0.0 || time > horizon) continue;
                    const auto passing_offset = subtract(offset, scale(closing, time));
                    const double safe = spacing * std::max(1.05, profile.avoidance_radius_multiplier);
                    if (dot(passing_offset, passing_offset) < safe * safe)
                        score += profile.avoidance_weight * (1.0 - time / horizon);
                    if (score >= best) break;
                }
                if (!legal || score >= best) continue;
                // Sweep the disk rather than validating only the endpoint.
                // The half-stride expansion covers gaps between samples.
                const double stride = speed * dt;
                const double increment = std::min(std::max(0.01, walker.radius), settings.cell_size * 0.5);
                const double steps = std::max(1.0, std::ceil(stride / increment));
                for (double i = 1; i <= steps; ++i) {
                    if (!clear(walker.actor, add(walker.start, scale(step, i / steps)),
                               walker.radius + stride * 0.5 / steps)) {
                        legal = false;
                        break;
                    }
                }
                if (!legal) continue;
                if (status.follows_terrain) {
                    const auto landing=walker.terrain.follow(walker.start,add(walker.start,step));
                    if (!landing.face) continue;
                    walker.landing=landing;
                }
                best = score;
                walker.step = step;
                if (score == 0.0) break;
            }
            if (distance(walker.step, scale(walker.desired, dt)) > 1.e-6) {
                ++status.avoidance_steps;
                // The leading foot can round a corner even when the direct
                // step clips its edge. Retain the corridor while local steering
                // makes progress, and search again if the passage is blocked.
                const auto preferred=add(walker.start,scale(walker.desired,dt));
                if (!clear(walker.actor,preferred,walker.radius) ||
                    (status.follows_terrain && !walker.landing.face &&
                     !walker.terrain.advance(walker.start,preferred)))
                    route.grid_revision = 0;
            }
            // React before a closing row of parked walkers traps the next
            // arrival. Search only once for a new occupancy and only if
            // an agent is obstructing the route to a more distant goal.
            if (route.parked_count != parked_count &&
                (dot(walker.step, walker.desired) < speed * speed * dt * 0.65 ||
                 std::count_if(nearby.begin(), nearby.end(), [&](const Walker* other) {
                     return other->route && other->route->status.arrived &&
                         navigation_point_segment_distance_2d(other->start, walker.start, route.planned_goal) <
                             2. * (walker.radius + other->radius);
                 }) >= 2) &&
                std::any_of(nearby.begin(), nearby.end(), [&](const Walker* other) {
                    const double spacing = walker.radius + other->radius;
                    return other->route && other->route->status.arrived &&
                        dot(subtract(route.planned_goal, other->start), walker.course) >
                            1.5 * spacing * status.target_distance &&
                        navigation_point_segment_distance_2d(other->start, walker.start, route.planned_goal) < spacing;
                })) {
                route.parked_count = parked_count;
                auto temporary = crowd_grids_.at(walker.radius);
                for (const auto& other : walkers) {
                    if (!other.route || !other.route->status.arrived ||
                        separated_floors(walker.start.y,status,other.start.y,other.route->status)) continue;
                    const double spacing = other.radius + walker.radius + 0.55 * settings.cell_size;
                    const auto cell = [&](double value, double origin, std::size_t limit) {
                        return static_cast<std::size_t>(std::clamp(
                            (value - origin) / settings.cell_size, 0.0, double(limit - 1)));
                    };
                    const auto x0 = cell(other.start.x - spacing, settings.minimum_x, temporary.columns);
                    const auto x1 = cell(other.start.x + spacing, settings.minimum_x, temporary.columns);
                    const auto z0 = cell(other.start.z - spacing, settings.minimum_z, temporary.rows);
                    const auto z1 = cell(other.start.z + spacing, settings.minimum_z, temporary.rows);
                    for (auto z = z0; z <= z1; ++z) {
                        const auto dz = settings.minimum_z + (z + .5) * settings.cell_size - other.start.z;
                        for (auto x = x0; x <= x1; ++x) {
                            const auto dx = settings.minimum_x + (x + .5) * settings.cell_size - other.start.x;
                            if (dx*dx + dz*dz < spacing*spacing) temporary.blocked[z*temporary.columns+x] = 1;
                        }
                    }
                }
                auto terrain = walker.terrain;
                CrowdExits detour_exits;
                terrain.exits = &detour_exits;
                auto detour = plan_navigation_path(world_, walker.actor, route.planned_goal, temporary, true,
                                                   status.follows_terrain ? &terrain : nullptr);
                if (detour.size() > 1) {
                    route.path = std::move(detour);
                    route.waypoint = 0;
                    ++status.path_plans;
                }
            }
            transform.position = add(walker.start, walker.step);
            const double travel = vector_length(walker.step);
            status.distance_travelled += travel;
            if (travel > 1.e-8) {
                const double yaw = std::atan2(walker.step.x, walker.step.z) * 57.29577951308232;
                const double turn = std::clamp(std::remainder(yaw - transform.rotation.y, 360.0), -540*dt, 540*dt);
                transform.rotation.y = static_cast<float>(transform.rotation.y + turn);
            }
            status.target_distance = distance(transform.position,status.goal_position);
            status.arrived = status.target_distance <= route.stop + 1.0e-8 &&
                (!status.follows_terrain || std::abs(transform.position.y-status.goal_position.y)<=route.step_height+.05);
            if (status.arrived) ++parked_count;
        }
        if (status.follows_terrain) {
            const auto ground = walker.landing.face ? walker.landing : walker.terrain.sample(transform.position);
            route.attached=false;
            status.support_id=0;
            if (ground.face && (walker.landing.face ||
                std::abs(ground.height+status.ground_offset-transform.position.y)<=route.step_height+.05)) {
                status.ground_height = ground.height;
                status.slope_degrees = std::acos(std::clamp(ground.face->normal.y, 0.0, 1.0)) * 57.29577951308232;
                transform.position.y = ground.height + status.ground_offset;
                status.support_id=ground.face->entity;
                const auto& frame=world_.transforms.at(status.support_id);
                status.support_local_position=support_local(frame,subtract(transform.position,{0,status.ground_offset,0}));
                const auto body=world_.rigid_bodies.find(status.support_id);
                route.attached=body!=world_.rigid_bodies.end() && body->second.kinematic;
                if (route.attached) route.last_support=frame;
                status.target_distance=vector_length(subtract(transform.position,status.goal_position));
                status.arrived=!status.failed && route.crossing>=route.crossings.size() && status.target_distance<=route.stop+1.e-8 &&
                    (!status.goal_platform || status.goal_platform==status.support_id);
                auto& controller = terrain_characters_[walker.actor];
                controller.step_height = route.step_height;
                controller.maximum_slope = route.maximum_slope;
                controller.grounded = true;
                controller.ground_normal = ground.face->normal;
                controller.support=status.support_id;
            } else {
                status.failed=true;
                status.arrived=false;
                terrain_characters_.erase(walker.actor);
            }
        }
        status.remaining_waypoints = status.arrived ? 0 : route.path.size() - route.waypoint;
        const auto prefix = world_.name(walker.actor) + ".navigation_";
        world_.variables[prefix + "path_active"] = status.remaining_waypoints ? 1.0 : 0.0;
        world_.variables[prefix + "arrived"] = status.arrived ? 1.0 : 0.0;
        world_.variables[prefix + "resting"] = (status.arrived || status.waiting_for_deck) ? 1.0 : 0.0;
        world_.variables[prefix + "path_failed"] = status.failed ? 1.0 : 0.0;
        world_.variables[prefix + "replans"] = status.path_plans ? double(status.path_plans - 1U) : 0.0;
        world_.variables[prefix + "target_distance"] = status.target_distance;
        world_.variables[prefix + "remaining_waypoints"] = static_cast<double>(status.remaining_waypoints);
        if (const auto motion = character_motion_.find(walker.actor); motion != character_motion_.end()) {
            auto& state = motion->second;
            if (status.follows_terrain) state.locomotion_entity_ = status.failed ? 0 : walker.actor;
            if (route.walk_clip.empty()) route.walk_clip = state.active_animation_id_;
            if (state.active_animation_id_ == route.walk_clip) {
                const auto& clip = world_.animation_clips.at(route.walk_clip);
                const double reference = clip.reference_speed > 0.0 ? clip.reference_speed : route.speed;
                state.animation_playback_speed_ = reference > 0.0 && dt > 0.0
                    ? distance_along_ground(walker.actor, walker.step.x, walker.step.z) / (dt * reference) : 0.0;
            } else if (status.arrived || status.waiting_for_deck) {
                state.animation_playback_speed_ = 1.0;
            }
        }
    }
}

Runtime::NavigationMoveResult Runtime::navigate_actor_to_position(
    EntityId actor, const WorldVector3& destination, double speed,
    double stop_distance, double repath_distance, float delta_seconds,
    const std::string& destination_label) {
    if (actor == 0U || !world_.transforms.contains(actor))
        return NavigationMoveResult::failed;
    auto& actor_transform = world_.transforms.at(actor);
    auto target_delta = subtract(destination, actor_transform.position);
    target_delta.y = 0.0;
    const double target_distance = vector_length(target_delta);
    const std::string actor_name = world_.name(actor);
    const std::string prefix = actor_name + ".";
    world_.variables[prefix + "navigation_target_distance"] = target_distance;
    if (target_distance <= stop_distance) {
        if (auto path = navigation_paths_.find(actor); path != navigation_paths_.end()) {
            if (auto body = world_.rigid_bodies.find(actor); body != world_.rigid_bodies.end())
                cancel_navigation_link_traversal(world_, actor, path->second, body->second);
            navigation_paths_.erase(path);
        }
        navigation_destinations_.erase(actor);
        if (auto body = world_.rigid_bodies.find(actor); body != world_.rigid_bodies.end()) {
            body->second.velocity.x = 0.0;
            body->second.velocity.z = 0.0;
        }
        world_.variables[prefix + "navigation_path_active"] = 0.0;
        world_.variables[prefix + "navigation_arrived"] = 1.0;
        return NavigationMoveResult::arrived;
    }
    auto& cache = navigation_grid_caches_[actor];
    const bool tiles_changed = refresh_navigation_grid_cache(world_, actor, cache) > 0U;
    const auto previous_destination = navigation_destinations_.find(actor);
    const bool target_moved = previous_destination == navigation_destinations_.end() ||
        vector_length(subtract(destination, previous_destination->second)) >= repath_distance;
    const auto existing_path = navigation_paths_.find(actor);
    const bool next_waypoint_blocked = existing_path != navigation_paths_.end() &&
        !existing_path->second.empty() &&
        navigation_point_is_blocked(world_, actor, existing_path->second.front().point);
    const bool needs_path = previous_destination == navigation_destinations_.end() ||
        existing_path == navigation_paths_.end() || existing_path->second.empty() ||
        target_moved || tiles_changed || next_waypoint_blocked;
    if (needs_path) {
        auto path = plan_navigation_path(world_, actor, destination, cache);
        if (path.empty()) {
            navigation_destinations_.erase(actor);
            navigation_paths_.erase(actor);
            if (auto body = world_.rigid_bodies.find(actor); body != world_.rigid_bodies.end()) {
                body->second.velocity.x = 0.0;
                body->second.velocity.z = 0.0;
            }
            world_.variables[prefix + "navigation_path_active"] = 0.0;
            world_.variables[prefix + "navigation_path_failed"] = 1.0;
            world_.events.push_back(
                "AINavigationPathFailed:" + actor_name + ":" + destination_label);
            return NavigationMoveResult::failed;
        }
        const bool replanned = previous_destination != navigation_destinations_.end();
        navigation_destinations_[actor] = destination;
        navigation_paths_[actor] = std::move(path);
        world_.variables[prefix + "navigation_path_failed"] = 0.0;
        world_.variables[prefix + "navigation_replans"] += replanned ? 1.0 : 0.0;
        world_.events.push_back(std::string(replanned ? "AINavigationPathReplanned:" :
            "AINavigationPathSet:") + actor_name + ":" + destination_label);
    }
    auto& path = navigation_paths_[actor];
    auto* body = world_.rigid_bodies.contains(actor) ? &world_.rigid_bodies.at(actor) : nullptr;
    const double waypoint_tolerance = std::max(
        0.15, world_.navigation_settings.enabled
            ? world_.navigation_settings.cell_size * 0.35 : 0.15);
    bool link_active = false;
    while (!path.empty()) {
        auto& waypoint = path.front();
        if (body != nullptr) {
            const auto traversal = advance_navigation_link_traversal(
                world_, actor, waypoint, *body, delta_seconds);
            if (traversal == NavigationLinkTraversalState::completed) {
                world_.events.push_back(
                    "NavigationLinkCompleted:" + actor_name + ":" + waypoint.link_name);
                path.erase(path.begin());
                continue;
            }
            if (traversal == NavigationLinkTraversalState::active) {
                link_active = true;
                break;
            }
        }
        const auto waypoint_delta = subtract(waypoint.point, actor_transform.position);
        if (std::hypot(waypoint_delta.x, waypoint_delta.z) > waypoint_tolerance) break;
        path.erase(path.begin());
    }
    if (link_active) {
        world_.variables[prefix + "navigation_path_active"] = 1.0;
        world_.variables[prefix + "navigation_arrived"] = 0.0;
        return NavigationMoveResult::moving;
    }
    WorldVector3 desired{};
    if (!path.empty()) {
        auto waypoint_delta = subtract(path.front().point, actor_transform.position);
        waypoint_delta.y = 0.0;
        const double distance = vector_length(waypoint_delta);
        if (distance > 1.0e-9) desired = scale(waypoint_delta, speed / distance);
    }
    if (vector_length(desired) > 1.0e-9)
        actor_transform.rotation.y = static_cast<float>(
            std::atan2(desired.x, desired.z) * 57.29577951308232);
    if (body != nullptr) {
        body->velocity.x = desired.x;
        body->velocity.z = desired.z;
        body->sleeping = false;
    } else if (delta_seconds > 0.0F) {
        actor_transform.position = add(actor_transform.position, scale(desired, delta_seconds));
    }
    world_.variables[prefix + "navigation_path_active"] = path.empty() ? 0.0 : 1.0;
    world_.variables[prefix + "navigation_arrived"] = 0.0;
    world_.variables[prefix + "navigation_remaining_waypoints"] =
        static_cast<double>(path.size());
    return NavigationMoveResult::moving;
}

Runtime::NavigationMoveResult Runtime::patrol_actor(
    EntityId actor, const std::vector<WorldVector3>& points, double speed,
    double arrival_tolerance, double repath_distance, double wait_seconds,
    bool loop, float delta_seconds) {
    if (actor == 0U || points.empty() || !world_.transforms.contains(actor))
        return NavigationMoveResult::failed;
    auto& index = ai_patrol_indices_[actor];
    const std::string actor_name = world_.name(actor);
    const std::string prefix = actor_name + ".";
    if (!loop && index >= points.size()) {
        world_.variables[prefix + "patrol_state"] = 3.0;
        world_.variables[prefix + "patrol_complete"] = 1.0;
        return NavigationMoveResult::arrived;
    }
    index %= points.size();
    auto& remaining_wait = ai_patrol_wait_seconds_[actor];
    if (remaining_wait > 0.0) {
        remaining_wait = std::max(0.0, remaining_wait - std::max(0.0F, delta_seconds));
        if (auto body = world_.rigid_bodies.find(actor); body != world_.rigid_bodies.end()) {
            body->second.velocity.x = 0.0;
            body->second.velocity.z = 0.0;
        }
        world_.variables[prefix + "patrol_state"] = 2.0;
        world_.variables[prefix + "patrol_wait_seconds"] = remaining_wait;
        world_.variables[prefix + "patrol_index"] = static_cast<double>(index);
        return NavigationMoveResult::moving;
    }
    const auto result = navigate_actor_to_position(
        actor, points[index], speed, arrival_tolerance, repath_distance,
        delta_seconds, "Patrol" + std::to_string(index));
    world_.variables[prefix + "patrol_index"] = static_cast<double>(index);
    world_.variables[prefix + "patrol_state"] = result == NavigationMoveResult::failed ? -1.0 : 1.0;
    if (result != NavigationMoveResult::arrived) return result;
    world_.events.push_back(
        "PatrolWaypointReached:" + actor_name + ":" + std::to_string(index));
    const bool last = index + 1U >= points.size();
    if (last && !loop) {
        index = points.size();
        world_.variables[prefix + "patrol_state"] = 3.0;
        world_.variables[prefix + "patrol_complete"] = 1.0;
        world_.events.push_back("PatrolCompleted:" + actor_name);
        return NavigationMoveResult::arrived;
    }
    index = last ? 0U : index + 1U;
    remaining_wait = std::max(0.0, wait_seconds);
    world_.variables[prefix + "patrol_wait_seconds"] = remaining_wait;
    world_.variables[prefix + "patrol_state"] = remaining_wait > 0.0 ? 2.0 : 1.0;
    world_.variables[prefix + "patrol_complete"] = 0.0;
    if (last) world_.events.push_back("PatrolLooped:" + actor_name);
    return NavigationMoveResult::moving;
}

Runtime::EnvironmentQueryResult Runtime::evaluate_environment_query(
    const EnvironmentQuery& query) {
    EnvironmentQueryResult result;
    const auto actor = world_.find_entity(query.actor);
    if (actor == 0U || !world_.transforms.contains(actor)) return result;
    const auto actor_position = world_.transforms.at(actor).position;
    std::vector<WorldVector3> candidates;
    for (const auto& generator : query.generators) {
        if (generator.kind == "circle") {
            for (std::size_t index = 0U; index < generator.count; ++index) {
                const double angle = 6.2831853071795864769 * static_cast<double>(index) /
                    static_cast<double>(generator.count);
                candidates.push_back({
                    actor_position.x + std::cos(angle) * generator.radius,
                    actor_position.y,
                    actor_position.z + std::sin(angle) * generator.radius,
                });
            }
            continue;
        }
        const auto reference = world_.find_entity(query.target);
        const WorldVector3 reference_position = reference != 0U && world_.transforms.contains(reference)
            ? world_.transforms.at(reference).position : actor_position;
        for (const auto obstacle : world_.navigation_obstacles) {
            if (!active_navigation_obstacle(world_, obstacle)) continue;
            const auto& transform = world_.transforms.at(obstacle);
            if (std::hypot(transform.position.x - actor_position.x,
                           transform.position.z - actor_position.z) > generator.radius) continue;
            const auto& collider = world_.colliders.at(obstacle);
            const auto effective_transform =
                effective_primitive_collider(transform, collider).first;
            const auto obstacle_extents = collider_world_half_extents(transform, collider);
            const double extent_x = obstacle_extents.x +
                navigation_agent_radius(world_, actor) + generator.offset;
            const double extent_z = obstacle_extents.z +
                navigation_agent_radius(world_, actor) + generator.offset;
            const std::size_t sample_count = std::max<std::size_t>(1U, generator.count);
            // Start directly behind the obstacle relative to the query target. This guarantees
            // that a bounded edge sample can represent cover instead of depending on a lucky
            // alignment with the world's cardinal axes. The remaining samples proceed in a
            // stable clockwise order around the collision shape.
            const double start_angle = std::atan2(
                effective_transform.position.z - reference_position.z,
                effective_transform.position.x - reference_position.x);
            for (std::size_t index = 0U; index < sample_count; ++index) {
                const double angle = start_angle + 6.2831853071795864769 *
                    static_cast<double>(index) / static_cast<double>(sample_count);
                candidates.push_back({
                    effective_transform.position.x + std::cos(angle) * extent_x,
                    actor_position.y,
                    effective_transform.position.z + std::sin(angle) * extent_z,
                });
            }
        }
    }
    std::sort(candidates.begin(), candidates.end(), [](const auto& first, const auto& second) {
        if (std::abs(first.x - second.x) > 1.0e-9) return first.x < second.x;
        if (std::abs(first.z - second.z) > 1.0e-9) return first.z < second.z;
        return first.y < second.y;
    });
    candidates.erase(std::unique(candidates.begin(), candidates.end(), [](const auto& first, const auto& second) {
        return vector_length(subtract(first, second)) <= 1.0e-6;
    }), candidates.end());
    result.candidates = candidates.size();
    for (const auto& candidate : candidates) {
        bool passes = true;
        double score = 0.0;
        for (const auto& test : query.tests) {
            bool test_passes = true;
            double test_score = 0.0;
            if (test.kind == "reachable") {
                test_passes = !navigation_point_is_blocked(world_, actor, candidate);
                test_score = test_passes ? test.weight : 0.0;
            } else if (test.kind == "cover") {
                const auto reference = world_.find_entity(
                    test.reference.empty() ? query.target : test.reference);
                if (reference == 0U || !world_.transforms.contains(reference)) {
                    test_passes = false;
                } else {
                    const auto origin = add(world_.transforms.at(reference).position, {0.0, 0.8, 0.0});
                    const auto destination = add(candidate, {0.0, 0.8, 0.0});
                    const auto line = subtract(destination, origin);
                    const double distance = vector_length(line);
                    PhysicsRayHit hit{};
                    test_passes = distance > 1.0e-8 && raycast(
                        origin, line, distance, hit, 0xFFFFFFFFU, reference, true) &&
                        hit.entity != actor;
                    test_score = test_passes ? test.weight : 0.0;
                }
            } else if (test.kind == "distance") {
                const auto reference = world_.find_entity(
                    test.reference.empty() ? query.actor : test.reference);
                if (reference == 0U || !world_.transforms.contains(reference)) {
                    test_passes = false;
                } else {
                    const double distance = vector_length(subtract(
                        candidate, world_.transforms.at(reference).position));
                    test_score = test.weight / (1.0 + std::abs(distance - test.ideal));
                }
            }
            if (test.require && !test_passes) {
                passes = false;
                break;
            }
            score += test_score;
        }
        if (!passes) continue;
        ++result.passing;
        if (!result.found || score > result.score + 1.0e-9 ||
            (std::abs(score - result.score) <= 1.0e-9 &&
             (candidate.x < result.point.x - 1.0e-9 ||
              (std::abs(candidate.x - result.point.x) <= 1.0e-9 && candidate.z < result.point.z)))) {
            result.found = true;
            result.point = candidate;
            result.score = score;
        }
    }
    return result;
}

void Runtime::execute(const std::vector<GraphInstruction>& instructions, float delta_seconds) {
    motion_intents_.clear();
    const auto graph_value_key = [](const GraphInstruction& instruction, const std::string& output) {
        return "@graph:" + instruction.node_id + ":" + output;
    };
    const auto resolve_entity = [this](const std::string& target) {
        if (target != "Self") return world_.find_entity(target);
        for (const auto entity : world_.entities()) {
            const auto body = world_.rigid_bodies.find(entity);
            if (body != world_.rigid_bodies.end() && body->second.dynamic) return entity;
        }
        for (const auto entity : world_.entities()) {
            if (world_.rigid_bodies.contains(entity)) return entity;
        }
        return EntityId{0};
    };
    // XZ-plane rotation has the opposite sign to the Y-axis transform.
    // Movement, evasion, view rotation and weapon direction must agree.
    const double planar_heading = -camera_orbit_yaw_degrees_ * 0.017453292519943295;
    const auto eye_position = [&](const GraphInstruction& follow, EntityId actor) {
        const TcGraphVector3 rotation{0.0F, static_cast<float>(camera_orbit_yaw_degrees_), 0.0F};
        return add(world_.transforms.at(actor).position, rotate_local_vector(
            {argument_real(follow, 2, 0.0), argument_real(follow, 3, 1.65),
             argument_real(follow, 4, 0.0)}, rotation));
    };
    const auto firing_origin = [&](EntityId actor) {
        // Resolve on fire only. A camera graph can execute after the weapon.
        for (const auto& follow : world_.tick) {
            const auto& fields = follow.arguments;
            if (follow.operation != "camera.follow" || fields.size() < 9 ||
                fields[8] != "first_person" || resolve_entity(fields[1]) != actor) continue;
            const auto camera = world_.cameras.find(resolve_entity(fields[0]));
            if (camera != world_.cameras.end() && camera->second.active) return eye_position(follow, actor);
        }
        return add(world_.transforms.at(actor).position, {0.0, 1.2, 0.0});
    };
    // Character origins may be at the soles while enemy pivots are at the waist.
    // Use collision centers so both sides measure range in the same space.
    const auto contact_center = [this](EntityId entity) {
        const auto& transform = world_.transforms.at(entity);
        const auto collider = world_.colliders.find(entity);
        if (collider == world_.colliders.end()) return transform.position;
        return collider_world_center(transform, collider->second);
    };
    const auto awaiting_respawn = [this](EntityId entity) {
        const auto found = player_respawn_dead_.find(entity);
        return found != player_respawn_dead_.end() && found->second;
    };
    const auto movement_locked = [&](EntityId entity) {
        return ragdoll_locks_character(entity) || awaiting_respawn(entity);
    };
    const auto linked_vector = [this](const std::string& key) {
        const auto component = [this, &key](const char* suffix) {
            const auto found = world_.variables.find(key + suffix);
            return found == world_.variables.end() ? 0.0 : found->second;
        };
        return WorldVector3{component(".x"), component(".y"), component(".z")};
    };
    const auto store_vector = [this](const std::string& key, const WorldVector3& value) {
        world_.variables[key + ".x"] = value.x;
        world_.variables[key + ".y"] = value.y;
        world_.variables[key + ".z"] = value.z;
    };
    for (const auto& item : instructions) {
        try {
            if (!item.guards.empty() && !std::all_of(item.guards.begin(), item.guards.end(), [this](const auto& guard) {
                const auto found = world_.variables.find(guard.variable);
                if (found == world_.variables.end() || !std::isfinite(found->second)) return false;
                const auto value = found->second;
                if (guard.comparison == "eq") return value == guard.value;
                if (guard.comparison == "ne") return value != guard.value;
                if (guard.comparison == "lt") return value < guard.value;
                if (guard.comparison == "le") return value <= guard.value;
                if (guard.comparison == "gt") return value > guard.value;
                if (guard.comparison == "ge") return value >= guard.value;
                return false;
            })) continue;
            const auto& args = item.arguments;
            if (item.operation == "variable.set" && args.size() >= 2) {
                world_.variables[args[0]] = argument_number(item, 1);
            } else if (item.operation == "world.set_data_layer_state" && args.size() >= 2) {
                const auto state=args[1]=="activated"?StreamingDataLayerState::activated:args[1]=="loaded"?StreamingDataLayerState::loaded:StreamingDataLayerState::unloaded;
                if(args[1]!="activated"&&args[1]!="loaded"&&args[1]!="unloaded")throw std::runtime_error("invalid data-layer state: "+args[1]);
                if(!set_data_layer_state(args[0],state))throw std::runtime_error("data layer not found: "+args[0]);
            } else if (item.operation == "variable.add" && args.size() >= 2) {
                world_.variables[args[0]] += argument_number(item, 1);
            } else if (item.operation == "branch.greater" && args.size() >= 3) {
                if (world_.variables[args[0]] > argument_number(item, 1)) {
                    world_.events.push_back(args[2]);
                }
            } else if (item.operation == "logic.boolean_gate" && args.size() == 1) {
                world_.variables[graph_value_key(item, "result")] = 0.0;
                if (args[0].size() > 4000U) throw std::runtime_error("Boolean program exceeds its size limit");
                std::istringstream program(args[0]);
                std::string token;
                std::vector<bool> stack;
                std::size_t count = 0U;
                while (program >> token) {
                    if (++count > 128U) throw std::runtime_error("Boolean program exceeds its token limit");
                    if (token == "0" || token == "1") stack.push_back(token == "1");
                    else if (token.starts_with("v:") && token.size() > 2U) {
                        const auto found = world_.variables.find(token.substr(2U));
                        if (found == world_.variables.end() || (found->second != 0.0 && found->second != 1.0))
                            throw std::runtime_error("Boolean gate requires a declared 0/1 member: " + token.substr(2U));
                        stack.push_back(found->second == 1.0);
                    } else if (token == "!" && !stack.empty()) stack.back() = !stack.back();
                    else if ((token == "&" || token == "|") && stack.size() >= 2U) {
                        const bool right = stack.back(); stack.pop_back();
                        const bool left = stack.back(); stack.pop_back();
                        stack.push_back(token == "&" ? left && right : left || right);
                    } else throw std::runtime_error("Invalid Boolean program token or stack");
                }
                if (stack.size() != 1U) throw std::runtime_error("Boolean program needs exactly one result");
                world_.variables[graph_value_key(item, "result")] = stack.back() ? 1.0 : 0.0;
            } else if (item.operation == "event.impact" && args.size() >= 12) {
                FxEvent impact{args[0], args[1], args[2], args[3], args[4],
                    {argument_real(item,5),argument_real(item,6),argument_real(item,7)},
                    {argument_real(item,8),argument_real(item,9),argument_real(item,10)},
                    argument_real(item,11)};
                if (impact.id.empty() || impact.impulse<0 || dot(impact.normal,impact.normal)<=1.e-12)
                    throw std::runtime_error("Invalid impact name, impulse or normal");
                impact_events_.emplace(world_.events.size(), std::move(impact));
                world_.events.push_back(args[0]);
            } else if (item.operation == "event.emit" && !args.empty()) {
                world_.events.push_back(args[0]);
            } else if (item.operation == "entity.spawn" && args.size() >= 4) {
                const auto id = world_.create_entity(args[0]);
                world_.transforms[id].position = {argument_real(item, 1), argument_real(item, 2), argument_real(item, 3)};
            } else if (item.operation == "component.set_position" && args.size() >= 4) {
                const auto id = world_.find_entity(args[0]);
                if (id == 0U) throw std::runtime_error("entity not found: " + args[0]);
                world_.transforms[id].position = {argument_real(item, 1), argument_real(item, 2), argument_real(item, 3)};
            } else if (item.operation == "component.get_position" && args.size() >= 2) {
                const auto id = world_.find_entity(args[0]);
                if (id == 0U) throw std::runtime_error("entity not found: " + args[0]);
                const auto position = world_.transforms.at(id).position;
                world_.variables[args[1] + ".x"] = position.x;
                world_.variables[args[1] + ".y"] = position.y;
                world_.variables[args[1] + ".z"] = position.z;
            } else if (item.operation == "input.move" && args.size() >= 2) {
                const auto id = world_.find_entity(args[0]);
                if (id == 0U) throw std::runtime_error("entity not found: " + args[0]);
                const float speed = argument_number(item, 1, 6.0F);
                auto& body = world_.rigid_bodies[id];
                body.velocity.x = input_axis_.x * speed;
                body.velocity.z = input_axis_.y * speed;
            } else if (item.operation == "input.read_axis" && !args.empty()) {
                store_vector(graph_value_key(item, "value"), {input_axis_.x, input_axis_.y, 0.0});
            } else if (item.operation == "character.aim" && !args.empty()) {
                const auto id = resolve_entity(args[0]);
                if (id == 0U || !world_.transforms.contains(id))
                    throw std::runtime_error("aim target not found: " + args[0]);
                if (std::hypot(aim_axis_.x, aim_axis_.y) > 1.0e-5F) {
                    world_.transforms.at(id).rotation.y = static_cast<float>(
                        std::atan2(static_cast<double>(aim_axis_.x), static_cast<double>(aim_axis_.y)) *
                        57.29577951308232);
                    world_.variables[args[0] + ".aim_x"] = aim_axis_.x;
                    world_.variables[args[0] + ".aim_y"] = aim_axis_.y;
                }
            } else if (item.operation == "survival.stamina" && args.size() >= 5) {
                const auto id = resolve_entity(args[0]);
                if (id == 0U) throw std::runtime_error("stamina target not found: " + args[0]);
                const double maximum = std::max(1.0, argument_real(item, 1, 100.0));
                const double drain = std::max(0.0, argument_real(item, 2, 24.0));
                const double regeneration = std::max(0.0, argument_real(item, 3, 18.0));
                const double threshold = std::clamp(argument_real(item, 4, 20.0), 0.0, maximum);
                auto stamina = world_.variables.try_emplace(args[0] + ".stamina", maximum).first;
                auto& exhausted = survival_stamina_exhausted_[id];
                const bool moving = std::hypot(input_axis_.x, input_axis_.y) > 0.1F;
                const double step = std::max(0.0F, delta_seconds);
                if (sprint_pressed_ && moving && !exhausted) {
                    stamina->second = std::max(0.0, stamina->second - drain * step);
                    if (stamina->second <= 0.0) {
                        exhausted = true;
                        world_.events.push_back("StaminaExhausted:" + args[0]);
                    }
                } else {
                    stamina->second = std::min(maximum, stamina->second + regeneration * step);
                    if (exhausted && stamina->second >= threshold) {
                        exhausted = false;
                        world_.events.push_back("StaminaRecovered:" + args[0]);
                    }
                }
                sprint_allowed_ = !exhausted && stamina->second > 0.0;
                world_.variables[args[0] + ".sprint_allowed"] = sprint_allowed_ ? 1.0 : 0.0;
            } else if (item.operation == "light.toggle" && !args.empty()) {
                const auto light_id = resolve_entity(args[0]);
                if (light_id == 0U || !world_.lights.contains(light_id))
                    throw std::runtime_error("toggle light not found: " + args[0]);
                auto& light = world_.lights.at(light_id);
                if (flashlight_pressed_ && !flashlight_was_pressed_)
                    light.enabled = !light.enabled;
                world_.variables[args[0] + ".enabled"] = light.enabled ? 1.0 : 0.0;
            } else if (item.operation == "interaction.automatic_doors" && args.size() >= 4) {
                const auto target = resolve_entity(args[0]);
                if (target == 0U || !world_.transforms.contains(target))
                    throw std::runtime_error("door target not found: " + args[0]);
                const auto target_position = world_.transforms.at(target).position;
                const double radius = std::max(0.0, argument_real(item, 1, 2.5));
                const double open_height = std::max(0.0, argument_real(item, 2, 3.0));
                const double speed = std::max(0.0, argument_real(item, 3, 5.0));
                const double maximum_change = speed * std::max(0.0F, delta_seconds);
                for (const auto& [door, role] : world_.roles) {
                    if (role != "automatic_door" || !world_.transforms.contains(door)) continue;
                    auto& transform = world_.transforms.at(door);
                    const auto closed = automatic_door_closed_positions_.try_emplace(door, transform.position).first;
                    const double distance = vector_length(subtract(target_position, closed->second));
                    const bool open = distance <= radius || (interact_pressed_ && distance <= radius * 1.5);
                    const double desired_y = closed->second.y + (open ? open_height : 0.0);
                    transform.position.y += std::clamp(desired_y - transform.position.y, -maximum_change, maximum_change);
                    const auto& name = world_.name(door);
                    world_.variables[name + ".open"] = open ? 1.0 : 0.0;
                    world_.variables[name + ".open_fraction"] = open_height > 0.0
                        ? std::clamp((transform.position.y - closed->second.y) / open_height, 0.0, 1.0)
                        : 0.0;
                }
            } else if (item.operation == "combat.target_lock" && args.size() >= 2) {
                const auto player = resolve_entity(args[0]);
                if (player == 0U || !world_.transforms.contains(player))
                    throw std::runtime_error("target-lock player not found: " + args[0]);
                const double radius = std::max(0.0, argument_real(item, 1, 18.0));
                if (target_lock_pressed_ && !target_lock_was_pressed_) {
                    if (combat_locked_targets_.contains(player)) {
                        combat_locked_targets_.erase(player);
                        world_.events.push_back("TargetUnlocked:" + args[0]);
                    } else {
                        EntityId closest = 0U;
                        double closest_distance = radius;
                        for (const auto& [entity, role] : world_.roles) {
                            if (role != "enemy" || !world_.transforms.contains(entity)) continue;
                            const double distance = vector_length(subtract(
                                world_.transforms.at(entity).position, world_.transforms.at(player).position));
                            if (distance <= closest_distance) { closest = entity; closest_distance = distance; }
                        }
                        if (closest != 0U) {
                            combat_locked_targets_[player] = closest;
                            world_.events.push_back("TargetLocked:" + world_.name(closest));
                        }
                    }
                }
                auto locked = combat_locked_targets_.find(player);
                if (locked != combat_locked_targets_.end()) {
                    if (!world_.transforms.contains(locked->second) || vector_length(subtract(
                            world_.transforms.at(locked->second).position,
                            world_.transforms.at(player).position)) > radius) {
                        combat_locked_targets_.erase(locked);
                    } else {
                        const auto delta = subtract(
                            world_.transforms.at(locked->second).position, world_.transforms.at(player).position);
                        world_.transforms.at(player).rotation.y = static_cast<float>(
                            std::atan2(delta.x, delta.z) * 57.29577951308232);
                    }
                }
                world_.variables[args[0] + ".target_locked"] =
                    combat_locked_targets_.contains(player) ? 1.0 : 0.0;
            } else if (item.operation == "combat.resolve_hit" && args.size() >= 12) {
                const auto attacker = resolve_entity(args[0]);
                const auto target = resolve_entity(args[1]);
                if (target == 0U)
                    throw std::runtime_error("combat hit target not found: " + args[1]);
                const std::string target_name = world_.name(target);
                const std::string attacker_name = attacker == 0U ? args[0] : world_.name(attacker);
                const std::string body_zone = args[3].empty() ? "torso" : args[3];
                const std::string trace_id = args[11];
                const bool duplicate = !trace_id.empty() && combat_processed_hit_ids_.contains(trace_id);
                if (!duplicate) {
                    if (!trace_id.empty()) combat_processed_hit_ids_.insert(trace_id);
                    const double base_damage = std::max(0.0, argument_real(item, 2, 0.0));
                    const double damage_multiplier = std::max(0.0, argument_real(item, 4, 1.0));
                    const double armor = std::max(0.0, argument_real(item, 5, 0.0));
                    const double raw_damage = base_damage * damage_multiplier;
                    const double absorbed = std::min(raw_damage, armor);
                    const double applied = std::max(0.0, raw_damage - absorbed);
                    auto health = world_.variables.try_emplace(target_name + ".health", 100.0).first;
                    const double health_before = std::max(0.0, health->second);
                    health->second = std::max(0.0, health_before - applied);
                    publish_damage_stimulus(
                        attacker, target, applied,
                        world_.transforms.contains(target) ? world_.transforms.at(target).position : WorldVector3{});
                    auto& zone_damage = combat_zone_damage_[target][body_zone];
                    zone_damage += applied;
                    const double reaction_damage = applied *
                        std::max(0.0, argument_real(item, 6, 1.0));
                    const bool staggered = reaction_damage >=
                        std::max(0.0, argument_real(item, 7, 25.0));
                    const bool knocked_down = reaction_damage >=
                        std::max(0.0, argument_real(item, 8, 65.0));
                    const bool killed = health_before > 0.0 && health->second <= 0.0;
                    const double sever_threshold = std::max(0.0, argument_real(item, 9, 100.0));
                    const bool full_gore = args[10] == "full";
                    const bool severed = full_gore && zone_damage >= sever_threshold &&
                        !combat_severed_zones_[target].contains(body_zone);
                    if (severed) combat_severed_zones_[target].insert(body_zone);

                    world_.variables[target_name + ".last_damage"] = applied;
                    world_.variables[target_name + ".last_armor_absorbed"] = absorbed;
                    world_.variables[target_name + ".zone_damage." + body_zone] = zone_damage;
                    world_.variables[target_name + ".staggered"] = staggered ? 1.0 : 0.0;
                    world_.variables[target_name + ".knocked_down"] = knocked_down ? 1.0 : 0.0;
                    world_.variables[target_name + ".alive"] = health->second > 0.0 ? 1.0 : 0.0;
                    world_.events.push_back(
                        "CombatHit:" + attacker_name + ":" + target_name + ":" + body_zone);
                    world_.events.push_back("CombatImpactFX:" + target_name + ":" + body_zone);
                    if (staggered) world_.events.push_back(
                        "CombatStaggered:" + target_name + ":" + body_zone);
                    if (knocked_down) world_.events.push_back(
                        "CombatKnockedDown:" + target_name + ":" + body_zone);
                    if (killed) world_.events.push_back(
                        "CombatKilled:" + attacker_name + ":" + target_name);
                    if (severed) {
                        world_.variables[target_name + ".zone_disabled." + body_zone] = 1.0;
                        world_.events.push_back(
                            "CombatBodyZoneDisabled:" + target_name + ":" + body_zone);
                        world_.events.push_back(
                            "CombatSevered:" + target_name + ":" + body_zone);
                    } else if (args[10] == "reduced" && applied > 0.0) {
                        world_.events.push_back(
                            "CombatReducedGore:" + target_name + ":" + body_zone);
                    }
                }
                world_.variables[target_name + ".duplicate_hit"] = duplicate ? 1.0 : 0.0;
            } else if (item.operation == "combat.detach_body_zone" && args.size() >= 11) {
                const auto target = resolve_entity(args[0]);
                const auto source = resolve_entity(args[1]);
                const std::string failure_key = args[0] + ".detach_failed";
                if (target == 0U || source == 0U || !world_.transforms.contains(source) ||
                    !world_.renderables.contains(source) || args[2].empty() ||
                    args[3].empty() || args[4].empty()) {
                    world_.variables[failure_key] = 1.0;
                    world_.events.push_back("CombatDetachFailed:" + args[0] + ":" + args[2]);
                    continue;
                }
                if (combat_hidden_zone_renderables_.contains(source)) {
                    world_.variables[args[0] + ".detach_duplicate"] = 1.0;
                    continue;
                }
                const std::size_t maximum_parts = static_cast<std::size_t>(std::max(
                    1, static_cast<int>(argument_number(item, 10, 12.0F))));
                while (detached_body_parts_.size() >= maximum_parts) {
                    world_.destroy_entity(detached_body_parts_.front().entity);
                    detached_body_parts_.erase(detached_body_parts_.begin());
                }
                combat_hidden_zone_renderables_[source] = world_.renderables.at(source);
                combat_hidden_zone_owners_[source] = target;
                combat_hidden_zone_ids_[source] = args[2];
                world_.renderables.erase(source);

                const auto detached = world_.create_entity(
                    "__tc_detached_" + args[2] + "_" +
                    std::to_string(++detached_body_part_sequence_));
                world_.transforms.at(detached) = world_.transforms.at(source);
                Renderable detached_renderable{};
                detached_renderable.mesh_asset = args[3];
                detached_renderable.material_asset = combat_hidden_zone_renderables_.at(source).material_asset;
                detached_renderable.skin_binding = args[5];
                detached_renderable.base_color = combat_hidden_zone_renderables_.at(source).base_color;
                detached_renderable.roughness = combat_hidden_zone_renderables_.at(source).roughness;
                world_.renderables[detached] = std::move(detached_renderable);
                RigidBody detached_body{};
                detached_body.mass = 4.0;
                detached_body.velocity = {
                    argument_real(item, 6, 0.0), argument_real(item, 7, 2.0),
                    argument_real(item, 8, 0.0),
                };
                detached_body.angular_velocity = {1.5, 2.0, 0.8};
                detached_body.continuous_collision = true;
                detached_body.allow_sleep = true;
                world_.rigid_bodies[detached] = detached_body;
                Collider detached_collider{};
                detached_collider.shape = ColliderShape::box;
                const auto scale_value = world_.transforms.at(source).scale;
                detached_collider.half_extents = {
                    std::max(0.05, std::fabs(static_cast<double>(scale_value.x)) * 0.5),
                    std::max(0.05, std::fabs(static_cast<double>(scale_value.y)) * 0.5),
                    std::max(0.05, std::fabs(static_cast<double>(scale_value.z)) * 0.5),
                };
                world_.colliders[detached] = detached_collider;
                world_.roles[detached] = "detached_body_part";
                detached_body_parts_.push_back({
                    detached, std::clamp(argument_real(item, 9, 20.0), 0.05, 300.0),
                });

                const auto cap = world_.create_entity(
                    "__tc_wound_cap_" + args[2] + "_" + std::to_string(detached_body_part_sequence_));
                world_.transforms.at(cap) = world_.transforms.at(source);
                Renderable cap_renderable{};
                cap_renderable.mesh_asset = args[4];
                cap_renderable.material_asset = "builtin:default_pbr";
                cap_renderable.base_color = {0.32F, 0.015F, 0.01F};
                cap_renderable.roughness = 0.78F;
                cap_renderable.casts_shadow = false;
                world_.renderables[cap] = std::move(cap_renderable);
                combat_wound_caps_[source] = cap;
                world_.variables[failure_key] = 0.0;
                world_.variables[args[0] + ".zone_disabled." + args[2]] = 1.0;
                world_.events.push_back("CombatDetached:" + args[0] + ":" + args[2]);
            } else if (item.operation == "combat.restore_body_zones" && !args.empty()) {
                const auto target = resolve_entity(args[0]);
                restore_combat_body_zones(target, args[0]);
                world_.events.push_back("CombatBodyZonesRestored:" + args[0]);
            } else if (item.operation == "combat.melee_sweep" && args.size() >= 7) {
                const auto attacker = resolve_entity(args[0]);
                if (attacker == 0U || !world_.transforms.contains(attacker))
                    throw std::runtime_error("melee sweep attacker not found: " + args[0]);
                auto& cooldown = combat_melee_sweep_cooldown_seconds_[attacker];
                cooldown = std::max(0.0, cooldown - std::max(0.0F, delta_seconds));
                if (primary_action_pressed_ && !primary_action_was_pressed_ && cooldown <= 0.0) {
                    const double damage = std::max(0.0, argument_real(item, 1, 35.0));
                    const double range = std::max(0.0, argument_real(item, 2, 2.5));
                    const double radius = std::max(0.0, argument_real(item, 3, 0.45));
                    const double arc = std::clamp(argument_real(item, 4, 100.0), 1.0, 360.0);
                    const std::size_t maximum_targets = static_cast<std::size_t>(std::max(
                        1, static_cast<int>(argument_number(item, 5, 4.0F))));
                    const auto& attacker_transform = world_.transforms.at(attacker);
                    const double yaw = static_cast<double>(attacker_transform.rotation.y) * 0.017453292519943295;
                    const WorldVector3 forward{std::sin(yaw), 0.0, std::cos(yaw)};
                    const double minimum_dot = arc >= 359.999 ? -1.0 :
                        std::cos(arc * 0.5 * 0.017453292519943295);
                    std::vector<std::pair<double, EntityId>> candidates;
                    for (const auto& [entity, role] : world_.roles) {
                        if (role != "enemy" || entity == attacker || !world_.transforms.contains(entity) ||
                            !world_.entity_active(entity)) continue;
                        auto delta = subtract(world_.transforms.at(entity).position, attacker_transform.position);
                        delta.y = 0.0;
                        const double distance = vector_length(delta);
                        if (distance > range + radius || distance <= 1.0e-8) continue;
                        const auto direction = scale(delta, 1.0 / distance);
                        if (dot(direction, forward) < minimum_dot) continue;
                        PhysicsRayHit visibility{};
                        const WorldVector3 origin = add(attacker_transform.position, {0.0, 1.0, 0.0});
                        const WorldVector3 target_point = add(world_.transforms.at(entity).position, {0.0, 0.8, 0.0});
                        const auto sight_line = subtract(target_point, origin);
                        const bool blocked = raycast(origin, sight_line, vector_length(sight_line), visibility,
                                                     0xFFFFFFFFU, attacker, true) && visibility.entity != entity;
                        if (!blocked) candidates.emplace_back(distance, entity);
                    }
                    std::sort(candidates.begin(), candidates.end(), [](const auto& first, const auto& second) {
                        if (std::fabs(first.first - second.first) > 1.0e-9) return first.first < second.first;
                        return first.second < second.second;
                    });
                    std::vector<EntityId> defeated;
                    const std::size_t hit_count = std::min(maximum_targets, candidates.size());
                    for (std::size_t index = 0; index < hit_count; ++index) {
                        const auto target = candidates[index].second;
                        const std::string target_name = world_.name(target);
                        auto health = world_.variables.try_emplace(target_name + ".health", 100.0).first;
                        health->second = std::max(0.0, health->second - damage);
                        publish_damage_stimulus(attacker, target, damage, world_.transforms.at(target).position);
                        world_.variables[target_name + ".last_damage"] = damage;
                        world_.variables[target_name + ".zone_damage.torso"] += damage;
                        world_.events.push_back("CombatHit:" + args[0] + ":" + target_name + ":torso");
                        world_.events.push_back("CombatImpactFX:" + target_name + ":torso");
                        if (damage >= 25.0)
                            world_.events.push_back("CombatStaggered:" + target_name + ":torso");
                        if (health->second <= 0.0) {
                            defeated.push_back(target);
                            world_.variables[args[0] + ".score"] += 100.0;
                            world_.events.push_back("CombatKilled:" + args[0] + ":" + target_name);
                            spawn_surface_mark(world_.transforms.at(target).position, {0.0, 1.0, 0.0},
                                               {0.22F, 0.008F, 0.006F}, 0.46, 30.0, 128U);
                        }
                    }
                    for (const auto target : defeated) world_.destroy_entity(target);
                    world_.variables[args[0] + ".melee_targets_hit"] = static_cast<double>(hit_count);
                    cooldown = std::max(0.0, argument_real(item, 6, 0.45));
                    world_.events.push_back("MeleeSweep:" + args[0] + ":" + std::to_string(hit_count));
                }
                world_.variables[args[0] + ".melee_sweep_cooldown"] = cooldown;
            } else if (item.operation == "combat.directional_hit_reaction" && args.size() >= 15) {
                const auto target = resolve_entity(args[0]);
                if (target == 0U || !world_.transforms.contains(target)) continue;
                auto& cooldown = combat_hit_reaction_cooldown_seconds_[target];
                cooldown = std::max(0.0, cooldown - std::max(0.0F, delta_seconds));
                const std::string prefix = args[0] + ".";
                const double sequence = world_.variables[prefix + "damage_stimulus_sequence"];
                if (sequence <= combat_hit_reaction_sequence_[target] + 1.0e-9 || cooldown > 0.0)
                    continue;
                combat_hit_reaction_sequence_[target] = sequence;
                const auto& transform = world_.transforms.at(target);
                const double yaw = static_cast<double>(transform.rotation.y) * 0.017453292519943295;
                const WorldVector3 forward{std::sin(yaw), 0.0, std::cos(yaw)};
                const WorldVector3 right{std::cos(yaw), 0.0, -std::sin(yaw)};
                auto source = WorldVector3{
                    world_.variables[prefix + "damage_source_x"],
                    world_.variables[prefix + "damage_source_y"],
                    world_.variables[prefix + "damage_source_z"],
                };
                auto incoming = subtract(source, transform.position);
                incoming.y = 0.0;
                incoming = normalize(incoming, forward);
                const double front_dot = dot(incoming, forward);
                const double right_dot = dot(incoming, right);
                int direction_index = 0;
                std::string direction = "front";
                if (std::fabs(front_dot) >= std::fabs(right_dot)) {
                    if (front_dot < 0.0) { direction_index = 1; direction = "back"; }
                } else if (right_dot >= 0.0) {
                    direction_index = 3; direction = "right";
                } else {
                    direction_index = 2; direction = "left";
                }
                const bool knockdown = world_.variables[prefix + "knocked_down"] > 0.5;
                const bool heavy = knockdown || world_.variables[prefix + "staggered"] > 0.5 ||
                    world_.variables[prefix + "damage_stimulus_strength"] >= 25.0;
                const int severity_offset = knockdown ? 8 : (heavy ? 4 : 0);
                const std::string& selected_clip = args[1 + severity_offset + direction_index];
                const std::string severity = knockdown ? "knockdown" : (heavy ? "heavy" : "light");
                world_.variables[prefix + "hit_reaction_direction"] = direction_index;
                world_.variables[prefix + "hit_reaction_severity"] = knockdown ? 2.0 : (heavy ? 1.0 : 0.0);
                world_.variables[prefix + "hit_reaction_missing_clip"] =
                    selected_clip.empty() || !world_.animation_clips.contains(selected_clip) ? 1.0 : 0.0;
                if (!selected_clip.empty() && world_.animation_clips.contains(selected_clip)) {
                    auto& motion = motion_for_actor(target, selected_clip);
                    motion.previous_animation_id_ = motion.active_animation_id_;
                    motion.previous_animation_time_seconds_ = motion.animation_time_seconds_;
                    motion.animation_blend_duration_seconds_ = std::max(0.0, argument_real(item, 13, 0.08));
                    motion.animation_blend_elapsed_seconds_ = 0.0;
                    motion.animation_time_seconds_ = 0.0;
                    motion.active_animation_id_ = selected_clip;
                    motion.animation_playing_ = true;
                }
                cooldown = std::max(0.0, argument_real(item, 14, 0.12));
                world_.events.push_back(
                    "CombatHitReaction:" + args[0] + ":" + direction + ":" + severity + ":" + selected_clip);
            } else if (item.operation == "combat.melee_combo" && args.size() >= 4) {
                const auto attacker = resolve_entity(args[0]);
                if (attacker == 0U || !world_.transforms.contains(attacker))
                    throw std::runtime_error("melee attacker not found: " + args[0]);
                auto& combo_seconds = combat_combo_seconds_[attacker];
                combo_seconds = std::max(0.0, combo_seconds - std::max(0.0F, delta_seconds));
                if (combo_seconds <= 0.0) combat_combo_counts_[attacker] = 0;
                if (primary_action_pressed_ && !primary_action_was_pressed_) {
                    const double range = std::max(0.0, argument_real(item, 2, 2.4));
                    EntityId target = combat_locked_targets_.contains(attacker) ? combat_locked_targets_.at(attacker) : 0U;
                    if (target == 0U || !world_.transforms.contains(target) || vector_length(subtract(
                            world_.transforms.at(target).position, world_.transforms.at(attacker).position)) > range) {
                        target = 0U;
                        double closest_distance = range;
                        for (const auto& [entity, role] : world_.roles) {
                            if (role != "enemy" || !world_.transforms.contains(entity)) continue;
                            const double distance = vector_length(subtract(
                                world_.transforms.at(entity).position, world_.transforms.at(attacker).position));
                            if (distance <= closest_distance) { target = entity; closest_distance = distance; }
                        }
                    }
                    auto& combo = combat_combo_counts_[attacker];
                    combo = combo % 3 + 1;
                    combo_seconds = std::max(0.05, argument_real(item, 3, 0.8));
                    world_.variables[args[0] + ".combo_count"] = combo;
                    world_.events.push_back("MeleeCombo:" + std::to_string(combo));
                    if (target != 0U && world_.transforms.contains(target)) {
                        const std::string enemy_name = world_.name(target);
                        auto health = world_.variables.try_emplace(enemy_name + ".health", 100.0).first;
                        health->second -= std::max(0.0, argument_real(item, 1, 38.0));
                        world_.events.push_back("EnemyHit:" + enemy_name);
                        if (health->second <= 0.0) {
                            world_.variables[args[0] + ".score"] += 100.0;
                            world_.events.push_back("EnemyDefeated:" + enemy_name);
                            combat_locked_targets_.erase(attacker);
                            world_.destroy_entity(target);
                        }
                    }
                }
            } else if (item.operation == "combat.dodge" && args.size() >= 3) {
                const auto player = resolve_entity(args[0]);
                if (player == 0U || !world_.rigid_bodies.contains(player))
                    throw std::runtime_error("dodge player not found: " + args[0]);
                auto& cooldown = combat_dodge_cooldowns_[player];
                cooldown = std::max(0.0, cooldown - std::max(0.0F, delta_seconds));
                if (dodge_pressed_ && !dodge_was_pressed_ && cooldown <= 0.0) {
                    double x = input_axis_.x, z = input_axis_.y;
                    if (std::hypot(x, z) <= 1.0e-5) z = -1.0;
                    const double length = std::max(1.0, std::hypot(x, z));
                    x /= length; z /= length;
                    const double yaw = planar_heading;
                    const WorldVector3 direction{x * std::cos(yaw) - z * std::sin(yaw), 0.0,
                                                 x * std::sin(yaw) + z * std::cos(yaw)};
                    auto& body = world_.rigid_bodies.at(player);
                    const double speed = std::max(0.0, argument_real(item, 1, 11.0));
                    body.velocity.x = direction.x * speed;
                    body.velocity.z = direction.z * speed;
                    body.sleeping = false;
                    cooldown = std::max(0.0, argument_real(item, 2, 0.65));
                    world_.events.push_back("CombatDodge:" + args[0]);
                }
                world_.variables[args[0] + ".dodge_cooldown"] = cooldown;
            } else if (item.operation == "character.dash" && args.size() >= 3) {
                const auto player = resolve_entity(args[0]);
                if (player == 0U || !world_.rigid_bodies.contains(player) || !world_.transforms.contains(player))
                    throw std::runtime_error("dash player not found: " + args[0]);
                auto& cooldown = platform_dash_cooldowns_[player];
                cooldown = std::max(0.0, cooldown - std::max(0.0F, delta_seconds));
                if (dash_pressed_ && !dash_was_pressed_ && cooldown <= 0.0) {
                    double x = input_axis_.x, z = input_axis_.y;
                    if (std::hypot(x, z) <= 1.0e-5) z = 1.0;
                    const double length = std::max(1.0, std::hypot(x, z));
                    x /= length; z /= length;
                    const double yaw = planar_heading;
                    const WorldVector3 direction{x * std::cos(yaw) - z * std::sin(yaw), 0.0,
                                                 x * std::sin(yaw) + z * std::cos(yaw)};
                    auto& body = world_.rigid_bodies.at(player);
                    const double speed = std::max(0.0, argument_real(item, 1, 14.0));
                    body.velocity.x = direction.x * speed;
                    body.velocity.z = direction.z * speed;
                    body.sleeping = false;
                    cooldown = std::max(0.0, argument_real(item, 2, 0.55));
                    world_.events.push_back("CharacterDash:" + args[0]);
                }
                world_.variables[args[0] + ".dash_cooldown"] = cooldown;
            } else if (item.operation == "character.wall_jump" && args.size() >= 4) {
                const auto player = resolve_entity(args[0]);
                if (player == 0U || !world_.rigid_bodies.contains(player))
                    throw std::runtime_error("wall-jump player not found: " + args[0]);
                auto& cooldown = platform_wall_jump_cooldowns_[player];
                cooldown = std::max(0.0, cooldown - std::max(0.0F, delta_seconds));
                WorldVector3 wall_away{};
                bool touching_wall = false;
                for (const auto& contact : physics_contacts_) {
                    if (contact.trigger || std::fabs(contact.normal.y) > 0.55) continue;
                    if (contact.first == player) {
                        wall_away = scale(contact.normal, -1.0);
                        touching_wall = true;
                        break;
                    }
                    if (contact.second == player) {
                        wall_away = contact.normal;
                        touching_wall = true;
                        break;
                    }
                }
                // The character controller deliberately leaves a small skin
                // between the capsule and a wall. Probe that gap when pushing
                // into a wall so the solver need not penetrate it to jump.
                if (!touching_wall && world_.colliders.contains(player) && world_.transforms.contains(player)) {
                    const auto& capsule = world_.colliders.at(player);
                    const double yaw = planar_heading;
                    const WorldVector3 motion{input_axis_.x * std::cos(yaw) - input_axis_.y * std::sin(yaw),
                                              0.0, input_axis_.x * std::sin(yaw) + input_axis_.y * std::cos(yaw)};
                    PhysicsSweepHit hit{};
                    if (capsule.shape == ColliderShape::capsule && vector_length(motion) > 0.01 &&
                        sweep_capsule(collider_world_center(world_.transforms.at(player), capsule),
                                      scale(motion, 0.075), capsule.radius, capsule.half_height, hit,
                                      capsule.mask, player, true) && std::abs(hit.normal.y) <= 0.55) {
                        wall_away = hit.normal;
                        touching_wall = true;
                    }
                }
                // A grounded jump beside a step must not also consume a wall
                // jump and reverse the launch. Respect wall-only controllers
                // and resolve the shared input independently of graph order.
                if (touching_wall && character_has_ground_support(player, 0.14) &&
                    std::any_of(world_.tick.begin(), world_.tick.end(), [&](const auto& node) {
                        return node.operation == "character.jump" && node.arguments.size() >= 4 &&
                               node.arguments[0] == args[0];
                    })) touching_wall = false;
                if (jump_pressed_ && !jump_was_pressed_ && touching_wall && cooldown <= 0.0) {
                    const double horizontal = std::max(0.0, argument_real(item, 1, 7.5));
                    const double vertical = std::max(0.0, argument_real(item, 2, 7.5));
                    auto& body = world_.rigid_bodies.at(player);
                    const double horizontal_length = std::hypot(wall_away.x, wall_away.z);
                    if (horizontal_length > 1.0e-5) {
                        body.velocity.x = wall_away.x / horizontal_length * horizontal;
                        body.velocity.z = wall_away.z / horizontal_length * horizontal;
                    }
                    body.velocity.y = vertical;
                    body.sleeping = false;
                    cooldown = std::max(0.0, argument_real(item, 3, 0.2));
                    world_.events.push_back("CharacterWallJump:" + args[0]);
                }
                world_.variables[args[0] + ".wall_jump_available"] = touching_wall ? 1.0 : 0.0;
            } else if (item.operation == "gameplay.item_pickup" && args.size() >= 7) {
                const auto player = resolve_entity(args[0]);
                if (player == 0U || !world_.transforms.contains(player))
                    throw std::runtime_error("item pickup player not found: " + args[0]);
                if (awaiting_respawn(player)) continue;
                const auto pickup = resolve_entity(args[1]);
                if (pickup == 0U || !world_.transforms.contains(pickup)) continue;
                const double radius = std::max(0.0, argument_real(item, 5, 1.5));
                if (vector_length(subtract(
                        contact_center(pickup), contact_center(player))) > radius) continue;
                const bool automatic = world_.roles[pickup] == "pickup" ||
                    world_.roles[pickup] == "health_pickup" || world_.roles[pickup] == "ammo_pickup";
                if (!automatic && !(interact_pressed_ && !interact_was_pressed_)) continue;
                const std::string item_id = args[2];
                const std::string kind = args[3];
                const int amount = std::max(1, static_cast<int>(argument_number(item, 4, 1.0F)));
                if (kind == "health") {
                    auto health = world_.variables.try_emplace(args[0] + ".health", 100.0).first;
                    health->second = std::min(100.0, health->second + static_cast<double>(amount));
                } else if (kind == "ammo") {
                    combat_reserve_ammo_[player] += amount;
                    world_.variables[args[0] + ".reserve_ammo"] = combat_reserve_ammo_[player];
                    const std::string equipped = gameplay_equipped_items_[player];
                    if (!equipped.empty() && gameplay_equipped_item_kinds_[player] == "gun") {
                        gameplay_item_counts_[player][equipped + ".ammo"] += amount;
                        world_.variables[args[0] + ".inventory." + equipped + ".ammo"] =
                            gameplay_item_counts_[player][equipped + ".ammo"];
                    }
                } else {
                    gameplay_item_counts_[player][item_id] += amount;
                    world_.variables[args[0] + ".inventory_count"] += amount;
                    gameplay_item_kind_counts_[player][kind] += amount;
                    gameplay_item_kinds_[player][item_id] = kind;
                    world_.variables[args[0] + ".inventory." + item_id] =
                        gameplay_item_counts_[player][item_id];
                    if (kind == "sword" || kind == "gun" || kind == "throwable") {
                        auto& quick_items = gameplay_quick_item_order_[player];
                        if (std::find(quick_items.begin(), quick_items.end(), item_id) == quick_items.end()) {
                            quick_items.push_back(item_id);
                            world_.variables[args[0] + ".quick_item_count"] =
                                static_cast<double>(quick_items.size());
                        }
                    }
                    if (kind == "gun") {
                        auto& gun_ammo = gameplay_item_counts_[player][item_id + ".ammo"];
                        const int starting_ammo = args.size() > 7 ?
                            std::max(0, static_cast<int>(argument_number(item, 7, 12.0F))) : 12;
                        gun_ammo = std::max(gun_ammo, starting_ammo);
                        world_.variables[args[0] + ".inventory." + item_id + ".ammo"] = gun_ammo;
                    }
                    if (argument_number(item, 6, 1.0F) > 0.5F) {
                        gameplay_equipped_items_[player] = item_id;
                        gameplay_equipped_item_kinds_[player] = kind;
                        const auto& quick_items = gameplay_quick_item_order_[player];
                        const auto current = std::find(quick_items.begin(), quick_items.end(), item_id);
                        if (current != quick_items.end()) {
                            gameplay_active_quick_item_indices_[player] =
                                static_cast<std::size_t>(std::distance(quick_items.begin(), current));
                        }
                        world_.events.push_back("ItemEquipped:" + args[0] + ":" + item_id);
                    }
                }
                world_.events.push_back("ItemPickedUp:" + args[0] + ":" + item_id);
                world_.destroy_entity(pickup);
            } else if (item.operation == "combat.equipped_item" && args.size() >= 7) {
                const auto player = resolve_entity(args[0]);
                if (player == 0U || !world_.transforms.contains(player))
                    throw std::runtime_error("equipped-item player not found: " + args[0]);
                const double step = std::max(0.0F, delta_seconds);
                std::vector<EntityId> spent;
                std::vector<EntityId> defeated;
                for (auto& [projectile, state] : gameplay_throwables_) {
                    state.remaining_seconds -= step;
                    if (!world_.transforms.contains(projectile) || !world_.rigid_bodies.contains(projectile) ||
                        state.remaining_seconds <= 0.0) {
                        spent.push_back(projectile);
                        continue;
                    }
                    const auto& body = world_.rigid_bodies.at(projectile);
                    const double distance = vector_length(body.velocity) * step;
                    PhysicsRayHit hit{};
                    if (distance > 1.0e-8 && raycast(
                            world_.transforms.at(projectile).position, body.velocity, distance,
                            hit, 0xFFFFFFFFU, projectile, true) && hit.entity != state.owner) {
                        const auto role = world_.roles.find(hit.entity);
                        if (role != world_.roles.end() && role->second == "enemy") {
                            const std::string enemy_name = world_.name(hit.entity);
                            auto health = world_.variables.try_emplace(enemy_name + ".health", 100.0).first;
                            health->second -= state.damage;
                            world_.events.push_back("ThrowableHit:" + enemy_name);
                            if (health->second <= 0.0) {
                                world_.variables[args[0] + ".score"] += 100.0;
                                world_.events.push_back("EnemyDefeated:" + enemy_name);
                                defeated.push_back(hit.entity);
                            }
                        }
                        spent.push_back(projectile);
                    }
                }
                for (const auto entity : defeated) world_.destroy_entity(entity);
                for (const auto entity : spent) {
                    gameplay_throwables_.erase(entity);
                    world_.destroy_entity(entity);
                }

                auto& cooldown = gameplay_item_action_cooldowns_[player];
                cooldown = std::max(0.0, cooldown - step);
                auto& quick_items = gameplay_quick_item_order_[player];
                auto& active_index = gameplay_active_quick_item_indices_[player];
                if (combat_weapon_switch_direction_ != 0 && !quick_items.empty()) {
                    const auto item_count = quick_items.size();
                    for (std::size_t attempt = 0; attempt < item_count; ++attempt) {
                        const auto signed_count = static_cast<long long>(item_count);
                        const auto candidate = static_cast<std::size_t>((
                            static_cast<long long>(active_index) + combat_weapon_switch_direction_ +
                            signed_count) % signed_count);
                        active_index = candidate;
                        const auto& item_id = quick_items[active_index];
                        if (gameplay_item_counts_[player][item_id] <= 0) continue;
                        gameplay_equipped_items_[player] = item_id;
                        gameplay_equipped_item_kinds_[player] = gameplay_item_kinds_[player][item_id];
                        world_.variables[args[0] + ".active_quick_slot"] =
                            static_cast<double>(active_index + 1U);
                        world_.events.push_back("ItemEquipped:" + args[0] + ":" + item_id);
                        break;
                    }
                }
                const bool owns_shield = gameplay_item_kind_counts_[player]["shield"] > 0;
                const bool shielding = owns_shield && secondary_action_pressed_;
                world_.variables[args[0] + ".shielding"] = shielding ? 1.0 : 0.0;
                world_.variables[args[0] + ".shield_damage_reduction"] = shielding ?
                    std::clamp(argument_real(item, 6, 0.7), 0.0, 0.95) : 0.0;
                const std::string equipped = gameplay_equipped_items_[player];
                const std::string kind = gameplay_equipped_item_kinds_[player];
                world_.variables[args[0] + ".equipped_item"] = equipped.empty() ? 0.0 : 1.0;
                world_.variables[args[0] + ".active_quick_slot"] = quick_items.empty() ? 0.0 :
                    static_cast<double>(active_index + 1U);
                if (!awaiting_respawn(player) && primary_action_pressed_ && !primary_action_was_pressed_ && cooldown <= 0.0) {
                    if (kind == "sword") {
                        const double range = std::max(0.1, argument_real(item, 2, 2.6));
                        EntityId target = 0U;
                        double nearest = range;
                        for (const auto& [entity, role] : world_.roles) {
                            if (role != "enemy" || !world_.transforms.contains(entity)) continue;
                            const double distance = vector_length(subtract(
                                contact_center(entity), contact_center(player)));
                            if (distance <= nearest) { target = entity; nearest = distance; }
                        }
                        world_.events.push_back("SwordSwung:" + args[0]);
                        if (target != 0U) {
                            const std::string enemy_name = world_.name(target);
                            auto health = world_.variables.try_emplace(enemy_name + ".health", 100.0).first;
                            health->second = std::max(0.0, health->second -
                                std::max(0.0, argument_real(item, 1, 42.0)));
                            world_.events.push_back("SwordHit:" + enemy_name);
                            if (health->second <= 0.0) {
                                world_.variables[args[0] + ".score"] += 100.0;
                                world_.events.push_back("EnemyDefeated:" + enemy_name);
                                world_.destroy_entity(target);
                            }
                        }
                        cooldown = 0.45;
                    } else if (kind == "throwable" && gameplay_item_counts_[player][equipped] > 0) {
                        --gameplay_item_counts_[player][equipped];
                        auto& inventory_count = world_.variables[args[0] + ".inventory_count"];
                        inventory_count = std::max(0.0, inventory_count - 1.0);
                        gameplay_item_kind_counts_[player]["throwable"] = std::max(
                            0, gameplay_item_kind_counts_[player]["throwable"] - 1);
                        world_.variables[args[0] + ".inventory." + equipped] =
                            gameplay_item_counts_[player][equipped];
                        const auto& source = world_.transforms.at(player);
                        const double yaw = static_cast<double>(source.rotation.y) * 0.017453292519943295;
                        const WorldVector3 direction{std::sin(yaw), 0.22, std::cos(yaw)};
                        const std::string projectile_name = "Throwable_" + std::to_string(++combat_projectile_sequence_);
                        const auto projectile = world_.create_entity(projectile_name);
                        world_.roles[projectile] = "throwable_projectile";
                        world_.transforms[projectile].position = add(source.position, {0.0, 1.1, 0.0});
                        Renderable renderable{};
                        renderable.mesh_asset = "builtin:sphere";
                        renderable.base_color = {0.18F, 0.42F, 0.12F};
                        renderable.roughness = 0.7F;
                        world_.renderables[projectile] = renderable;
                        RigidBody body{};
                        body.mass = 0.4;
                        body.velocity = scale(direction, std::max(0.1, argument_real(item, 4, 16.0)));
                        body.gravity_scale = 1.0F;
                        body.continuous_collision = true;
                        body.allow_sleep = false;
                        world_.rigid_bodies[projectile] = body;
                        Collider collider{};
                        collider.shape = ColliderShape::sphere;
                        collider.radius = 0.16;
                        collider.half_extents = {0.16, 0.16, 0.16};
                        collider.trigger = true;
                        world_.colliders[projectile] = collider;
                        gameplay_throwables_[projectile] = ProjectileState{
                            player, 0U, std::max(0.0, argument_real(item, 3, 65.0)),
                            std::max(0.1, argument_real(item, 5, 4.0)),
                        };
                        cooldown = 0.65;
                        world_.events.push_back("ItemThrown:" + args[0] + ":" + equipped);
                    } else if (kind == "gun" && gameplay_item_counts_[player][equipped] > 0) {
                        auto& gun_ammo = gameplay_item_counts_[player][equipped + ".ammo"];
                        if (gun_ammo <= 0) {
                            world_.events.push_back("GunEmpty:" + args[0] + ":" + equipped);
                            cooldown = 0.12;
                        } else {
                            --gun_ammo;
                            world_.variables[args[0] + ".inventory." + equipped + ".ammo"] = gun_ammo;
                            const auto& source = world_.transforms.at(player);
                            const double yaw = static_cast<double>(source.rotation.y) * 0.017453292519943295;
                            const double pitch = camera_orbit_pitch_degrees_ * 0.017453292519943295;
                            const WorldVector3 direction{
                                std::sin(yaw) * std::cos(pitch), -std::sin(pitch),
                                std::cos(yaw) * std::cos(pitch),
                            };
                            const std::string projectile_name = "ItemProjectile_" +
                                std::to_string(++combat_projectile_sequence_);
                            const auto projectile = world_.create_entity(projectile_name);
                            world_.roles[projectile] = "item_projectile";
                            world_.transforms[projectile].position = add(
                                firing_origin(player), scale(direction, 0.8));
                            Renderable renderable{};
                            renderable.mesh_asset = "builtin:sphere";
                            renderable.base_color = {1.0F, 0.62F, 0.08F};
                            renderable.roughness = 0.22F;
                            world_.renderables[projectile] = renderable;
                            RigidBody body{};
                            body.mass = 0.05;
                            body.velocity = scale(direction, std::max(0.1, argument_real(item, 8, 42.0)));
                            body.gravity_scale = 0.0F;
                            body.continuous_collision = true;
                            body.allow_sleep = false;
                            world_.rigid_bodies[projectile] = body;
                            Collider collider{};
                            collider.shape = ColliderShape::sphere;
                            collider.radius = 0.08;
                            collider.half_extents = {0.08, 0.08, 0.08};
                            collider.trigger = true;
                            world_.colliders[projectile] = collider;
                            gameplay_throwables_[projectile] = ProjectileState{
                                player, 0U, std::max(0.0, argument_real(item, 7, 34.0)), 3.0,
                            };
                            cooldown = std::max(0.01, argument_real(item, 10, 0.18));
                            world_.events.push_back("GunFired:" + args[0] + ":" + equipped);
                        }
                    }
                }
            } else if (item.operation == "gameplay.collect_pickups" && args.size() >= 2) {
                const auto player = resolve_entity(args[0]);
                if (player == 0U || !world_.transforms.contains(player))
                    throw std::runtime_error("pickup collector not found: " + args[0]);
                if (awaiting_respawn(player)) continue;
                const double radius = std::max(0.0, argument_real(item, 1, 1.5));
                const double goal = args.size() >= 3 ? argument_real(item, 2, 0.0) : 0.0;
                if (args.size() >= 3 && (!std::isfinite(goal) || goal <= 0.0 || std::floor(goal) != goal))
                    throw std::runtime_error("pickup goal must be a positive whole number");
                std::vector<EntityId> collected;
                for (const auto& [entity, role] : world_.roles) {
                    if (role != "pickup" || !world_.transforms.contains(entity)) continue;
                    const double distance = vector_length(subtract(
                        contact_center(entity), contact_center(player)));
                    if (distance <= radius) collected.push_back(entity);
                }
                for (const auto entity : collected) {
                    const std::string pickup_name = world_.name(entity);
                    world_.variables[args[0] + ".pickups_collected"] += 1.0;
                    world_.events.push_back("PickupCollected:" + pickup_name);
                    world_.destroy_entity(entity);
                }
                // A free-form collector has no win condition. Opt in by
                // supplying a positive goal and optionally a status widget.
                if (goal > 0.0) {
                    world_.variables[args[0] + ".pickup_goal"] = goal;
                    const double count = world_.variables[args[0] + ".pickups_collected"];
                    auto& complete = world_.variables[args[0] + ".objective_complete"];
                    if (count >= goal && complete < 0.5) {
                        complete = 1.0;
                        world_.events.push_back("ObjectiveCompleted:" + args[0]);
                        if (args.size() >= 5) {
                            for (auto& widget : world_.ui_widgets) {
                                if (widget.id == args[3] && (widget.type == "text" || widget.type == "panel")) {
                                    widget.text = args[4];
                                }
                            }
                        }
                    }
                }
            } else if (item.operation == "platform.drop_through" && args.size() >= 2) {
                const auto player = resolve_entity(args[0]);
                if (player == 0U || !world_.colliders.contains(player))
                    throw std::runtime_error("drop-through player collider not found: " + args[0]);
                auto& remaining = platform_drop_through_seconds_[player];
                remaining = std::max(0.0, remaining - std::max(0.0F, delta_seconds));
                auto& collider = world_.colliders.at(player);
                if (drop_through_pressed_ && !drop_through_was_pressed_) {
                    // Old projects used layer 2 exclusively. Authored one-way
                    // ledges share that layer with solid props and enemies.
                    if (std::none_of(world_.roles.begin(), world_.roles.end(), [](const auto& role) {
                            return role.second == "drop_through_platform";
                        })) {
                        platform_original_collision_masks_.try_emplace(player, collider.mask);
                        collider.mask &= ~2U;
                    }
                    remaining = std::max(0.0, argument_real(item, 1, 0.35));
                    world_.events.push_back("PlatformDropThrough:" + args[0]);
                }
                if (remaining <= 0.0) {
                    const auto original = platform_original_collision_masks_.find(player);
                    if (original != platform_original_collision_masks_.end()) {
                        collider.mask = original->second;
                        platform_original_collision_masks_.erase(original);
                    }
                }
                world_.variables[args[0] + ".drop_through_seconds"] = remaining;
            } else if (item.operation == "navigation.project_point" && args.size() >= 6) {
                const auto actor = resolve_entity(args[0]);
                if (actor == 0U) throw std::runtime_error("navigation projection actor not found: " + args[0]);
                const WorldVector3 requested{
                    argument_real(item, 1, 0.0), argument_real(item, 2, 0.0),
                    argument_real(item, 3, 0.0),
                };
                WorldVector3 projected{};
                const bool success = project_navigation_point(
                    actor, requested, std::max(0.0, argument_real(item, 4, 0.0)), projected);
                const std::string prefix = args[5].empty()
                    ? args[0] + ".navigation_projection" : args[5];
                world_.variables[prefix + ".success"] = success ? 1.0 : 0.0;
                world_.variables[prefix + ".x"] = projected.x;
                world_.variables[prefix + ".y"] = projected.y;
                world_.variables[prefix + ".z"] = projected.z;
            } else if (item.operation == "navigation.click_move" && args.size() >= 4) {
                const auto actor = resolve_entity(args[0]);
                if (actor == 0U || !world_.transforms.contains(actor) || !world_.rigid_bodies.contains(actor))
                    throw std::runtime_error("click-move actor not found: " + args[0]);
                const double projection = std::max(0.0, argument_real(item, 3, 18.0));
                if (primary_action_pressed_ && !primary_action_was_pressed_) {
                    world_.variables[args[0] + ".reached_move_target"] = 0.0;
                    const auto existing_path = navigation_paths_.find(actor);
                    if (existing_path != navigation_paths_.end())
                        cancel_navigation_link_traversal(
                            world_, actor, existing_path->second, world_.rigid_bodies.at(actor));
                    const auto& position = world_.transforms.at(actor).position;
                    const WorldVector3 requested{
                        position.x + static_cast<double>(cursor_axis_.x) * projection,
                        position.y,
                        position.z + static_cast<double>(cursor_axis_.y) * projection,
                    };
                    auto path = plan_navigation_path(
                        world_, actor, requested, navigation_grid_caches_[actor]);
                    if (path.empty()) {
                        navigation_destinations_.erase(actor);
                        navigation_paths_.erase(actor);
                        world_.events.push_back("NavigationPathFailed:" + args[0]);
                    } else {
                        navigation_destinations_[actor] = requested;
                        navigation_paths_[actor] = std::move(path);
                        world_.events.push_back("NavigationTargetSet:" + args[0]);
                        world_.events.push_back(
                            "NavigationPathSet:" + args[0] + ":" +
                            std::to_string(navigation_paths_.at(actor).size()));
                    }
                }
                const auto destination = navigation_destinations_.find(actor);
                if (destination != navigation_destinations_.end()) {
                    auto& body = world_.rigid_bodies.at(actor);
                    const double stop = std::max(0.0, argument_real(item, 2, 0.25));
                    auto& path = navigation_paths_[actor];
                    const bool navigation_tiles_changed = refresh_navigation_grid_cache(
                        world_, actor, navigation_grid_caches_[actor]) > 0U;
                    bool route_failed = false;
                    if (!path.empty() &&
                        !(path.front().traversal_started &&
                          (path.front().traversal_mode == "climb" ||
                           path.front().traversal_mode == "vault")) &&
                        (navigation_tiles_changed ||
                         navigation_point_is_blocked(world_, actor, path.front().point))) {
                        auto replanned = plan_navigation_path(
                            world_, actor, destination->second, navigation_grid_caches_[actor]);
                        if (replanned.empty()) {
                            body.velocity.x = body.velocity.z = 0.0;
                            navigation_destinations_.erase(destination);
                            navigation_paths_.erase(actor);
                            world_.events.push_back("NavigationPathFailed:" + args[0]);
                            route_failed = true;
                        } else {
                            path = std::move(replanned);
                            world_.events.push_back("NavigationPathReplanned:" + args[0]);
                        }
                    }
                    bool link_traversal_active = false;
                    while (!route_failed && !path.empty()) {
                        auto& waypoint = path.front();
                        const auto traversal = advance_navigation_link_traversal(
                            world_, actor, waypoint, body, delta_seconds);
                        if (traversal == NavigationLinkTraversalState::completed) {
                            world_.events.push_back(
                                "NavigationLinkCompleted:" + args[0] + ":" + waypoint.link_name);
                            path.erase(path.begin());
                            continue;
                        }
                        if (traversal == NavigationLinkTraversalState::active) {
                            link_traversal_active = true;
                            break;
                        }
                        const auto waypoint_delta = subtract(
                            waypoint.point, world_.transforms.at(actor).position);
                        if (std::hypot(waypoint_delta.x, waypoint_delta.z) > stop) break;
                        if (!waypoint.link_name.empty())
                            world_.events.push_back(
                                "NavigationLinkCompleted:" + args[0] + ":" + waypoint.link_name);
                        path.erase(path.begin());
                    }
                    if (!route_failed && path.empty()) {
                        body.velocity.x = body.velocity.z = 0.0;
                        navigation_destinations_.erase(destination);
                        navigation_paths_.erase(actor);
                        world_.variables[args[0] + ".reached_move_target"] = 1.0;
                        world_.events.push_back("NavigationArrived:" + args[0]);
                    } else if (!route_failed && !link_traversal_active) {
                        const auto delta = subtract(
                            path.front().point, world_.transforms.at(actor).position);
                        const double distance = std::hypot(delta.x, delta.z);
                        const double requested_speed = std::max(0.0, argument_real(item, 1, 7.4));
                        const double speed = delta_seconds > 0.0F
                            ? std::min(requested_speed, distance / static_cast<double>(delta_seconds))
                            : 0.0;
                        body.velocity.x = delta.x / distance * speed;
                        body.velocity.z = delta.z / distance * speed;
                        body.sleeping = false;
                    }
                }
            } else if (item.operation == "strategy.select_units" && args.size() >= 3) {
                const auto origin = resolve_entity(args[0]);
                if (origin == 0U || !world_.transforms.contains(origin))
                    throw std::runtime_error("strategy selection origin not found: " + args[0]);
                const double projection = std::max(0.0, argument_real(item, 2, 18.0));
                const auto& origin_position = world_.transforms.at(origin).position;
                const WorldVector3 point{
                    origin_position.x + static_cast<double>(cursor_axis_.x) * projection,
                    origin_position.y,
                    origin_position.z + static_cast<double>(cursor_axis_.y) * projection,
                };
                world_.variables[args[0] + ".selection_cursor_x"] = point.x;
                world_.variables[args[0] + ".selection_cursor_z"] = point.z;
                const auto apply_selection = [&](std::set<EntityId> selected, const char* event_name) {
                    for (const auto unit : strategy_selected_units_)
                        if (world_.transforms.contains(unit))
                            world_.variables[world_.name(unit) + ".selected"] = 0.0;
                    strategy_selected_units_ = std::move(selected);
                    for (const auto unit : strategy_selected_units_) {
                        world_.variables[world_.name(unit) + ".selected"] = 1.0;
                        world_.events.push_back("StrategyUnitSelected:" + world_.name(unit));
                    }
                    world_.variables[args[0] + ".selected_unit_count"] =
                        static_cast<double>(strategy_selected_units_.size());
                    world_.events.push_back(
                        "StrategySelectionChanged:" + std::to_string(strategy_selected_units_.size()));
                    world_.events.push_back(
                        std::string(event_name) + ":" + std::to_string(strategy_selected_units_.size()));
                };
                if (primary_action_pressed_ && !primary_action_was_pressed_) {
                    strategy_selection_anchors_[origin] = point;
                    const double selection_radius = std::max(0.0, argument_real(item, 1, 2.0));
                    std::set<EntityId> selected;
                    for (const auto& [unit, role] : world_.roles) {
                        if (role != "strategy_unit" || !world_.transforms.contains(unit)) continue;
                        const auto delta = subtract(world_.transforms.at(unit).position, point);
                        const double distance = std::hypot(delta.x, delta.z);
                        if (distance <= selection_radius) selected.insert(unit);
                    }
                    apply_selection(std::move(selected), "StrategyPointSelected");
                    world_.events.push_back("StrategySelectionStarted");
                } else if (!primary_action_pressed_ && primary_action_was_pressed_) {
                    const auto anchor = strategy_selection_anchors_.find(origin);
                    if (anchor != strategy_selection_anchors_.end()) {
                        const double drag_distance = std::hypot(
                            point.x - anchor->second.x, point.z - anchor->second.z);
                        const double drag_threshold = std::max(
                            0.1, std::max(0.0, argument_real(item, 1, 2.0)) * 0.25);
                        if (drag_distance >= drag_threshold) {
                            constexpr double boundary_epsilon = 1.0e-6;
                            const double minimum_x = std::min(anchor->second.x, point.x) - boundary_epsilon;
                            const double maximum_x = std::max(anchor->second.x, point.x) + boundary_epsilon;
                            const double minimum_z = std::min(anchor->second.z, point.z) - boundary_epsilon;
                            const double maximum_z = std::max(anchor->second.z, point.z) + boundary_epsilon;
                            std::set<EntityId> selected;
                            for (const auto& [unit, role] : world_.roles) {
                                if (role != "strategy_unit" || !world_.transforms.contains(unit)) continue;
                                const auto& position = world_.transforms.at(unit).position;
                                if (position.x >= minimum_x && position.x <= maximum_x &&
                                    position.z >= minimum_z && position.z <= maximum_z)
                                    selected.insert(unit);
                            }
                            apply_selection(std::move(selected), "StrategyMarqueeSelected");
                        }
                        strategy_selection_anchors_.erase(anchor);
                    }
                }
            } else if (item.operation == "strategy.control_groups" && !args.empty()) {
                const auto origin = resolve_entity(args[0]);
                if (origin == 0U)
                    throw std::runtime_error("strategy control-group origin not found: " + args[0]);
                const int group = strategy_control_group_pressed_;
                if (group >= 1 && group <= 9) {
                    auto& members = strategy_control_groups_[static_cast<std::size_t>(group)];
                    if (strategy_control_group_assign_) {
                        members.clear();
                        for (const auto unit : strategy_selected_units_) {
                            const auto role = world_.roles.find(unit);
                            if (world_.transforms.contains(unit) && role != world_.roles.end() &&
                                role->second == "strategy_unit") members.insert(unit);
                        }
                        world_.variables[args[0] + ".control_group_" + std::to_string(group) + "_count"] =
                            static_cast<double>(members.size());
                        world_.events.push_back(
                            "StrategyControlGroupAssigned:" + std::to_string(group) + ":" +
                            std::to_string(members.size()));
                    } else {
                        for (const auto unit : strategy_selected_units_)
                            if (world_.transforms.contains(unit))
                                world_.variables[world_.name(unit) + ".selected"] = 0.0;
                        strategy_selected_units_.clear();
                        for (auto member = members.begin(); member != members.end();) {
                            const auto role = world_.roles.find(*member);
                            if (!world_.transforms.contains(*member) || role == world_.roles.end() ||
                                role->second != "strategy_unit") {
                                member = members.erase(member);
                                continue;
                            }
                            strategy_selected_units_.insert(*member);
                            world_.variables[world_.name(*member) + ".selected"] = 1.0;
                            ++member;
                        }
                        world_.variables[args[0] + ".control_group_" + std::to_string(group) + "_count"] =
                            static_cast<double>(members.size());
                        world_.variables[args[0] + ".selected_unit_count"] =
                            static_cast<double>(strategy_selected_units_.size());
                        world_.variables[args[0] + ".active_control_group"] = static_cast<double>(group);
                        world_.events.push_back(
                            "StrategyControlGroupRecalled:" + std::to_string(group) + ":" +
                            std::to_string(strategy_selected_units_.size()));
                    }
                    strategy_control_group_pressed_ = 0;
                    strategy_control_group_assign_ = false;
                }
            } else if (item.operation == "strategy.command_move" && args.size() >= 3) {
                if (secondary_action_pressed_ && !secondary_action_was_pressed_) {
                    const double projection = std::max(0.0, argument_real(item, 2, 18.0));
                    WorldVector3 center{};
                    if (!strategy_selected_units_.empty()) {
                        const auto unit = *strategy_selected_units_.begin();
                        if (world_.transforms.contains(unit)) center = world_.transforms.at(unit).position;
                    }
                    const WorldVector3 destination{
                        center.x + static_cast<double>(cursor_axis_.x) * projection,
                        center.y,
                        center.z + static_cast<double>(cursor_axis_.y) * projection,
                    };
                    const auto unit_count = strategy_selected_units_.size();
                    const auto formation_columns = static_cast<std::size_t>(std::ceil(
                        std::sqrt(static_cast<double>(std::max<std::size_t>(1U, unit_count)))));
                    const auto formation_rows = (unit_count + formation_columns - 1U) / formation_columns;
                    const double formation_spacing = std::max(
                        1.5, world_.navigation_settings.agent_radius * 2.0 + 0.5);
                    std::size_t formation_index = 0U;
                    for (const auto unit : strategy_selected_units_) {
                        world_.variables[world_.name(unit) + ".reached_move_target"] = 0.0;
                        const auto existing_path = navigation_paths_.find(unit);
                        if (existing_path != navigation_paths_.end() && world_.rigid_bodies.contains(unit))
                            cancel_navigation_link_traversal(
                                world_, unit, existing_path->second, world_.rigid_bodies.at(unit));
                        const auto column = formation_index % formation_columns;
                        const auto row = formation_index / formation_columns;
                        const WorldVector3 unit_destination{
                            destination.x + (static_cast<double>(column) -
                                static_cast<double>(formation_columns - 1U) * 0.5) * formation_spacing,
                            destination.y,
                            destination.z + (static_cast<double>(row) -
                                static_cast<double>(formation_rows - 1U) * 0.5) * formation_spacing,
                        };
                        ++formation_index;
                        auto path = plan_navigation_path(
                            world_, unit, unit_destination, navigation_grid_caches_[unit]);
                        if (path.empty()) {
                            navigation_destinations_.erase(unit);
                            navigation_paths_.erase(unit);
                            world_.events.push_back("NavigationPathFailed:" + world_.name(unit));
                        } else {
                            navigation_destinations_[unit] = unit_destination;
                            navigation_paths_[unit] = std::move(path);
                            world_.events.push_back("StrategyMoveCommand:" + world_.name(unit));
                        }
                    }
                }
                for (const auto unit : strategy_selected_units_) {
                    if (!world_.transforms.contains(unit) || !world_.rigid_bodies.contains(unit)) continue;
                    const auto destination = navigation_destinations_.find(unit);
                    if (destination == navigation_destinations_.end()) continue;
                    auto& body = world_.rigid_bodies.at(unit);
                    const double stop = std::max(0.0, argument_real(item, 1, 0.2));
                    auto& path = navigation_paths_[unit];
                    const bool navigation_tiles_changed = refresh_navigation_grid_cache(
                        world_, unit, navigation_grid_caches_[unit]) > 0U;
                    if (!path.empty() &&
                        !(path.front().traversal_started &&
                          (path.front().traversal_mode == "climb" ||
                           path.front().traversal_mode == "vault")) &&
                        (navigation_tiles_changed ||
                         navigation_point_is_blocked(world_, unit, path.front().point))) {
                        auto replanned = plan_navigation_path(
                            world_, unit, destination->second, navigation_grid_caches_[unit]);
                        if (replanned.empty()) {
                            body.velocity.x = body.velocity.z = 0.0;
                            navigation_destinations_.erase(destination);
                            navigation_paths_.erase(unit);
                            world_.events.push_back("NavigationPathFailed:" + world_.name(unit));
                            continue;
                        }
                        path = std::move(replanned);
                        world_.events.push_back("NavigationPathReplanned:" + world_.name(unit));
                    }
                    bool link_traversal_active = false;
                    while (!path.empty()) {
                        auto& waypoint = path.front();
                        const auto traversal = advance_navigation_link_traversal(
                            world_, unit, waypoint, body, delta_seconds);
                        if (traversal == NavigationLinkTraversalState::completed) {
                            world_.events.push_back(
                                "NavigationLinkCompleted:" + world_.name(unit) + ":" + waypoint.link_name);
                            path.erase(path.begin());
                            continue;
                        }
                        if (traversal == NavigationLinkTraversalState::active) {
                            link_traversal_active = true;
                            break;
                        }
                        const auto waypoint_delta = subtract(
                            waypoint.point, world_.transforms.at(unit).position);
                        if (std::hypot(waypoint_delta.x, waypoint_delta.z) > stop) break;
                        if (!waypoint.link_name.empty())
                            world_.events.push_back(
                                "NavigationLinkCompleted:" + world_.name(unit) + ":" + waypoint.link_name);
                        path.erase(path.begin());
                    }
                    if (path.empty()) {
                        body.velocity.x = body.velocity.z = 0.0;
                        navigation_destinations_.erase(destination);
                        navigation_paths_.erase(unit);
                        world_.variables[world_.name(unit) + ".reached_move_target"] = 1.0;
                        world_.events.push_back("NavigationArrived:" + world_.name(unit));
                    } else if (!link_traversal_active) {
                        const auto delta = subtract(
                            path.front().point, world_.transforms.at(unit).position);
                        const double distance = std::hypot(delta.x, delta.z);
                        const double requested_speed = std::max(0.0, argument_real(item, 0, 6.0));
                        const double speed = delta_seconds > 0.0F
                            ? std::min(requested_speed, distance / static_cast<double>(delta_seconds))
                            : 0.0;
                        double velocity_x = delta.x / distance * speed;
                        double velocity_z = delta.z / distance * speed;
                        const double preferred_velocity_x = velocity_x;
                        const double preferred_velocity_z = velocity_z;
                        std::size_t avoidance_neighbors = 0U;
                        double minimum_time_to_collision = -1.0;
                        const auto& unit_position = world_.transforms.at(unit).position;
                        const auto* unit_profile = navigation_agent_profile(world_, unit);
                        const bool avoidance_enabled =
                            unit_profile == nullptr || unit_profile->avoidance_enabled;
                        const double horizon = unit_profile == nullptr
                            ? 1.5 : unit_profile->avoidance_horizon;
                        const double avoidance_weight = unit_profile == nullptr
                            ? 1.0 : unit_profile->avoidance_weight;
                        const int unit_priority = unit_profile == nullptr
                            ? 50 : unit_profile->avoidance_priority;
                        const double unit_avoidance_radius = navigation_agent_radius(world_, unit) *
                            (unit_profile == nullptr ? 1.0 : unit_profile->avoidance_radius_multiplier);
                        for (const auto other : world_.entities()) {
                            if (!avoidance_enabled) break;
                            if (other == unit || !world_.transforms.contains(other)) continue;
                            const auto role = world_.roles.find(other);
                            if (role == world_.roles.end() || role->second != "strategy_unit") continue;
                            const auto* other_profile = navigation_agent_profile(world_, other);
                            const double other_avoidance_radius = navigation_agent_radius(world_, other) *
                                (other_profile == nullptr
                                    ? 1.0 : other_profile->avoidance_radius_multiplier);
                            const double combined_radius = std::max(
                                0.05, unit_avoidance_radius + other_avoidance_radius);
                            const auto relative_position = subtract(
                                world_.transforms.at(other).position, unit_position);
                            const double separation = std::hypot(
                                relative_position.x, relative_position.z);
                            if (separation > requested_speed * horizon + combined_radius) continue;
                            double other_velocity_x = 0.0;
                            double other_velocity_z = 0.0;
                            const auto other_path = navigation_paths_.find(other);
                            if (other_path != navigation_paths_.end() && !other_path->second.empty()) {
                                const auto other_delta = subtract(
                                    other_path->second.front().point,
                                    world_.transforms.at(other).position);
                                const double other_distance = std::hypot(other_delta.x, other_delta.z);
                                if (other_distance > 1.0e-8) {
                                    const double other_speed = delta_seconds > 0.0F
                                        ? std::min(
                                            requested_speed,
                                            other_distance / static_cast<double>(delta_seconds))
                                        : 0.0;
                                    other_velocity_x = other_delta.x / other_distance * other_speed;
                                    other_velocity_z = other_delta.z / other_distance * other_speed;
                                }
                            } else if (world_.rigid_bodies.contains(other)) {
                                other_velocity_x = world_.rigid_bodies.at(other).velocity.x;
                                other_velocity_z = world_.rigid_bodies.at(other).velocity.z;
                            }
                            const double relative_velocity_x =
                                other_velocity_x - preferred_velocity_x;
                            const double relative_velocity_z =
                                other_velocity_z - preferred_velocity_z;
                            const double relative_speed_squared =
                                relative_velocity_x * relative_velocity_x +
                                relative_velocity_z * relative_velocity_z;
                            double time_to_collision = 0.0;
                            if (relative_speed_squared > 1.0e-10) {
                                time_to_collision = std::clamp(
                                    -(relative_position.x * relative_velocity_x +
                                      relative_position.z * relative_velocity_z) /
                                        relative_speed_squared,
                                    0.0, horizon);
                            }
                            const double predicted_x =
                                relative_position.x + relative_velocity_x * time_to_collision;
                            const double predicted_z =
                                relative_position.z + relative_velocity_z * time_to_collision;
                            const double predicted_separation = std::hypot(predicted_x, predicted_z);
                            if (predicted_separation >= combined_radius) continue;
                            ++avoidance_neighbors;
                            if (minimum_time_to_collision < 0.0 ||
                                time_to_collision < minimum_time_to_collision)
                                minimum_time_to_collision = time_to_collision;
                            double direction_x = 0.0;
                            double direction_z = 0.0;
                            if (separation < combined_radius && separation > 1.0e-8) {
                                direction_x = -relative_position.x / separation;
                                direction_z = -relative_position.z / separation;
                            } else if (predicted_separation > 1.0e-8) {
                                direction_x = -predicted_x / predicted_separation;
                                direction_z = -predicted_z / predicted_separation;
                            } else {
                                const bool unit_is_pair_leader = unit < other;
                                const double leader_x = unit_is_pair_leader
                                    ? preferred_velocity_x : other_velocity_x;
                                const double leader_z = unit_is_pair_leader
                                    ? preferred_velocity_z : other_velocity_z;
                                const double leader_length = std::hypot(leader_x, leader_z);
                                const double side = unit_is_pair_leader ? -1.0 : 1.0;
                                direction_x = leader_length > 1.0e-8
                                    ? -leader_z / leader_length * side : 0.0;
                                direction_z = leader_length > 1.0e-8
                                    ? leader_x / leader_length * side : side;
                            }
                            const int other_priority = other_profile == nullptr
                                ? 50 : other_profile->avoidance_priority;
                            const double priority_total = static_cast<double>(
                                unit_priority + other_priority);
                            const double responsibility = priority_total > 0.0
                                ? static_cast<double>(other_priority) / priority_total : 0.5;
                            const double collision_weight =
                                (combined_radius - predicted_separation) / combined_radius;
                            const double urgency = 1.0 +
                                (horizon - time_to_collision) / std::max(0.1, horizon);
                            const double adjustment = speed * avoidance_weight * responsibility *
                                collision_weight * urgency;
                            velocity_x += direction_x * adjustment;
                            velocity_z += direction_z * adjustment;
                        }
                        const double steered_speed = std::hypot(velocity_x, velocity_z);
                        if (steered_speed > speed && steered_speed > 1.0e-8) {
                            velocity_x *= speed / steered_speed;
                            velocity_z *= speed / steered_speed;
                        }
                        body.velocity.x = velocity_x;
                        body.velocity.z = velocity_z;
                        world_.variables[world_.name(unit) + ".avoidance_neighbors"] =
                            static_cast<double>(avoidance_neighbors);
                        world_.variables[world_.name(unit) + ".avoidance_time_to_collision"] =
                            minimum_time_to_collision;
                        world_.variables[world_.name(unit) + ".avoidance_enabled"] =
                            avoidance_enabled ? 1.0 : 0.0;
                        body.sleeping = false;
                    }
                }
            } else if (item.operation == "strategy.camera_zoom" && args.size() >= 4) {
                const auto camera = resolve_entity(args[0]);
                if (camera == 0U || !world_.transforms.contains(camera))
                    throw std::runtime_error("strategy camera not found: " + args[0]);
                auto [height, inserted] = strategy_camera_heights_.try_emplace(
                    camera, world_.transforms.at(camera).position.y);
                static_cast<void>(inserted);
                const double minimum = argument_real(item, 1, 8.0);
                const double maximum = std::max(minimum, argument_real(item, 2, 28.0));
                const double step = std::max(0.0, argument_real(item, 3, 2.0));
                height->second = std::clamp(height->second - static_cast<double>(strategy_zoom_delta_) * step,
                                            minimum, maximum);
                world_.transforms.at(camera).position.y = height->second;
                world_.variables[args[0] + ".zoom_height"] = height->second;
            } else if (item.operation == "fighting.versus" && args.size() >= 8) {
                const auto player = resolve_entity(args[0]);
                const auto opponent = resolve_entity(args[1]);
                if (player == 0U || opponent == 0U || !world_.transforms.contains(player) ||
                    !world_.transforms.contains(opponent) || !world_.rigid_bodies.contains(player) ||
                    !world_.rigid_bodies.contains(opponent))
                    throw std::runtime_error("fighting versus participants are incomplete");
                const double round_seconds = std::max(1.0, argument_real(item, 2, 90.0));
                const int rounds_to_win = std::max(1, static_cast<int>(argument_number(item, 3, 2.0F)));
                const double attack_damage = std::max(0.0, argument_real(item, 4, 12.0));
                const double throw_damage = std::max(0.0, argument_real(item, 5, 20.0));
                const double attack_range = std::max(0.1, argument_real(item, 6, 1.8));
                const double opponent_attack_delay = std::max(0.05, argument_real(item, 7, 1.0));
                fighting_start_positions_.try_emplace(player, world_.transforms.at(player).position);
                fighting_start_positions_.try_emplace(opponent, world_.transforms.at(opponent).position);
                auto player_health = world_.variables.try_emplace(args[0] + ".health", 100.0).first;
                auto opponent_health = world_.variables.try_emplace(args[1] + ".health", 100.0).first;
                auto player_rounds = world_.variables.try_emplace(args[0] + ".rounds", 0.0).first;
                auto opponent_rounds = world_.variables.try_emplace(args[1] + ".rounds", 0.0).first;
                auto round_time = world_.variables.try_emplace("Fighting.round_time", round_seconds).first;
                auto match_complete = world_.variables.try_emplace("Fighting.match_complete", 0.0).first;
                auto& player_cooldown = fighting_attack_cooldowns_[player];
                auto& opponent_cooldown = fighting_attack_cooldowns_[opponent];
                auto& player_hitstun = fighting_hitstun_seconds_[player];
                auto& opponent_hitstun = fighting_hitstun_seconds_[opponent];
                auto& player_hitstop = fighting_hitstop_seconds_[player];
                auto& opponent_hitstop = fighting_hitstop_seconds_[opponent];
                const double step = std::max(0.0F, delta_seconds);
                player_cooldown = std::max(0.0, player_cooldown - step);
                opponent_cooldown = std::max(0.0, opponent_cooldown - step);
                player_hitstun = std::max(0.0, player_hitstun - step);
                opponent_hitstun = std::max(0.0, opponent_hitstun - step);
                player_hitstop = std::max(0.0, player_hitstop - step);
                opponent_hitstop = std::max(0.0, opponent_hitstop - step);
                const bool opponent_was_reacting = opponent_hitstun > 0.0 || opponent_hitstop > 0.0;
                auto& player_transform = world_.transforms.at(player);
                auto& opponent_transform = world_.transforms.at(opponent);
                WorldVector3 delta = subtract(player_transform.position, opponent_transform.position);
                delta.y = 0.0;
                const double distance = vector_length(delta);
                if (distance > 1.0e-8) {
                    player_transform.rotation.y = static_cast<float>(
                        std::atan2(-delta.x, -delta.z) * 57.29577951308232);
                    opponent_transform.rotation.y = static_cast<float>(
                        std::atan2(delta.x, delta.z) * 57.29577951308232);
                }
                if (distance > 1.0e-8 && distance < 0.9) {
                    const auto correction = scale(delta, (0.9 - distance) * 0.5 / distance);
                    player_transform.position = add(player_transform.position, correction);
                    opponent_transform.position = subtract(opponent_transform.position, correction);
                }
                player_transform.position.x = std::clamp(player_transform.position.x, -6.35, 6.35);
                opponent_transform.position.x = std::clamp(opponent_transform.position.x, -6.35, 6.35);
                player_transform.position.z = opponent_transform.position.z = 0.0;
                // Dedicated fighting actions keep the template's named controls
                // independent. Generic action aliases remain as a compatibility
                // fallback for older manifests and embedding clients.
                const bool attacking = fighting_attack_pressed_ || primary_action_pressed_;
                const bool attack_was_pressed = fighting_attack_was_pressed_ || primary_action_was_pressed_;
                const bool guarding = fighting_guard_pressed_ || secondary_action_pressed_;
                const bool throwing = fighting_throw_pressed_ || interact_pressed_;
                const bool throw_was_pressed = fighting_throw_was_pressed_ || interact_was_pressed_;
                world_.variables[args[0] + ".guarding"] = guarding ? 1.0 : 0.0;
                const bool opponent_guarding = fighting_opponent_controls_active_ &&
                    fighting_opponent_guard_pressed_;
                world_.variables[args[1] + ".guarding"] = opponent_guarding ? 1.0 : 0.0;
                world_.variables["Fighting.local_player_2"] =
                    fighting_opponent_controls_active_ ? 1.0 : 0.0;
                if (match_complete->second <= 0.0) {
                    round_time->second = std::max(0.0, round_time->second - step);
                    auto& player_body = world_.rigid_bodies.at(player);
                    auto& opponent_body = world_.rigid_bodies.at(opponent);
                    if (player_hitstop > 0.0 || player_hitstun > 0.0) {
                        player_body.velocity.x = player_body.velocity.z = 0.0;
                    }
                    if (opponent_hitstop > 0.0) {
                        opponent_body.velocity.x = opponent_body.velocity.z = 0.0;
                    }
                    if (attacking && !attack_was_pressed &&
                        player_cooldown <= 0.0 && distance <= attack_range * 1.75) {
                        const double received = opponent_guarding ? attack_damage * 0.2 : attack_damage;
                        opponent_health->second = std::max(0.0, opponent_health->second - received);
                        player_cooldown = 0.28;
                        player_hitstop = opponent_hitstop = opponent_guarding ? 0.035 : 0.065;
                        opponent_hitstun = opponent_guarding ? 0.09 : 0.32;
                        if (!opponent_guarding && distance > 1.0e-8) {
                            opponent_body.velocity = scale(delta, -3.1 / distance);
                            opponent_body.velocity.y = 0.65;
                            opponent_body.sleeping = false;
                        }
                        world_.events.push_back(opponent_guarding ? "FightingGuard:" + args[1] :
                                                "FightingHit:" + args[0] + ":" + args[1]);
                    }
                    if (throwing && !throw_was_pressed && player_cooldown <= 0.0 &&
                        distance <= attack_range * 1.5) {
                        opponent_health->second = std::max(0.0, opponent_health->second - throw_damage);
                        player_cooldown = 0.65;
                        if (distance > 1.0e-8) {
                            opponent_transform.position = add(
                                player_transform.position, scale(delta, -0.9 / distance));
                            auto& body = world_.rigid_bodies.at(opponent);
                            body.velocity = scale(delta, -0.5 / distance);
                            body.velocity.y = 0.5;
                            body.sleeping = false;
                        }
                        world_.events.push_back("FightingThrow:" + args[0] + ":" + args[1]);
                    }
                    if (fighting_opponent_controls_active_) {
                        if (opponent_hitstun <= 0.0 && opponent_hitstop <= 0.0) {
                            const double target_velocity = static_cast<double>(fighting_opponent_move_x_) * 6.8;
                            const double response = 1.0 - std::exp(-18.0 * step);
                            opponent_body.velocity.x += (target_velocity - opponent_body.velocity.x) * response;
                            opponent_body.velocity.z = 0.0;
                            opponent_body.sleeping = false;
                        }
                        bool opponent_grounded = false;
                        for (const auto& contact : physics_contacts_) {
                            if (contact.trigger) continue;
                            const EntityId other = contact.first == opponent ? contact.second :
                                (contact.second == opponent ? contact.first : 0U);
                            if (other != 0U && world_.transforms.contains(other) &&
                                world_.transforms.at(other).position.y < opponent_transform.position.y - 0.05) {
                                opponent_grounded = true;
                                break;
                            }
                        }
                        if (fighting_opponent_jump_pressed_ && !fighting_opponent_jump_was_pressed_ &&
                            (opponent_grounded || std::abs(opponent_body.velocity.y) < 0.05)) {
                            opponent_body.velocity.y = 6.5;
                            world_.events.push_back("CharacterJump:" + args[1]);
                        }
                        if (fighting_opponent_attack_pressed_ && !fighting_opponent_attack_was_pressed_ &&
                            opponent_cooldown <= 0.0 && opponent_hitstun <= 0.0 && distance <= attack_range * 1.75) {
                            const double received = guarding ? attack_damage * 0.2 : attack_damage;
                            player_health->second = std::max(0.0, player_health->second - received);
                            opponent_cooldown = 0.28;
                            player_hitstop = opponent_hitstop = guarding ? 0.035 : 0.065;
                            player_hitstun = guarding ? 0.09 : 0.32;
                            if (!guarding && distance > 1.0e-8) {
                                player_body.velocity = scale(delta, 3.1 / distance);
                                player_body.velocity.y = 0.65;
                                player_body.sleeping = false;
                            }
                            world_.events.push_back(guarding ? "FightingGuard:" + args[0] :
                                                    "FightingHit:" + args[1] + ":" + args[0]);
                        }
                        if (fighting_opponent_throw_pressed_ && !fighting_opponent_throw_was_pressed_ &&
                            opponent_cooldown <= 0.0 && distance <= attack_range * 1.5) {
                            player_health->second = std::max(0.0, player_health->second - throw_damage);
                            opponent_cooldown = 0.65;
                            if (distance > 1.0e-8) {
                                player_transform.position = add(
                                    opponent_transform.position, scale(delta, 0.9 / distance));
                                player_body.velocity = scale(delta, 0.5 / distance);
                                player_body.velocity.y = 0.5;
                                player_body.sleeping = false;
                            }
                            world_.events.push_back("FightingThrow:" + args[1] + ":" + args[0]);
                        }
                    } else {
                        if (opponent_was_reacting) {
                            // Reaction physics owns velocity during hit stun.
                        } else if (distance > attack_range * 0.82 && distance > 1.0e-8) {
                            const auto direction = scale(delta, 1.0 / distance);
                            opponent_body.velocity.x = direction.x * 3.2;
                            opponent_body.velocity.z = direction.z * 3.2;
                            opponent_body.sleeping = false;
                        } else {
                            opponent_body.velocity.x = opponent_body.velocity.z = 0.0;
                            if (opponent_cooldown <= 0.0) {
                                const double received = guarding ? attack_damage * 0.2 : attack_damage * 0.75;
                                player_health->second = std::max(0.0, player_health->second - received);
                                opponent_cooldown = opponent_attack_delay;
                                player_hitstop = opponent_hitstop = guarding ? 0.035 : 0.065;
                                player_hitstun = guarding ? 0.09 : 0.32;
                                if (!guarding && distance > 1.0e-8) {
                                    player_body.velocity = scale(delta, 3.1 / distance);
                                    player_body.velocity.y = 0.65;
                                    player_body.sleeping = false;
                                }
                                world_.events.push_back(guarding ? "FightingGuard:" + args[0] :
                                                        "FightingHit:" + args[1] + ":" + args[0]);
                            }
                        }
                    }
                    if (player_health->second <= 0.0 || opponent_health->second <= 0.0 ||
                        round_time->second <= 0.0) {
                        const bool player_won = player_health->second > opponent_health->second;
                        auto winner_rounds = player_won ? player_rounds : opponent_rounds;
                        winner_rounds->second += 1.0;
                        world_.events.push_back(std::string("FightingRoundWon:") +
                                                (player_won ? args[0] : args[1]));
                        if (winner_rounds->second >= rounds_to_win) {
                            match_complete->second = 1.0;
                            world_.events.push_back(std::string("FightingMatchWon:") +
                                                    (player_won ? args[0] : args[1]));
                        } else {
                            player_health->second = opponent_health->second = 100.0;
                            round_time->second = round_seconds;
                            player_transform.position = fighting_start_positions_.at(player);
                            opponent_transform.position = fighting_start_positions_.at(opponent);
                            world_.rigid_bodies.at(player).velocity = {};
                            opponent_body.velocity = {};
                            world_.events.push_back("FightingRoundStarted");
                        }
                    }
                }
            } else if (item.operation == "camera.frame_pair" && args.size() >= 7) {
                const auto camera = resolve_entity(args[0]);
                const auto first = resolve_entity(args[1]);
                const auto second = resolve_entity(args[2]);
                if (camera == 0U || first == 0U || second == 0U || !world_.cameras.contains(camera) ||
                    !world_.transforms.contains(camera) || !world_.transforms.contains(first) ||
                    !world_.transforms.contains(second))
                    throw std::runtime_error("pair-framing camera or target not found");
                const auto& first_position = world_.transforms.at(first).position;
                const auto& second_position = world_.transforms.at(second).position;
                const WorldVector3 midpoint = scale(add(first_position, second_position), 0.5);
                const double separation = vector_length(subtract(first_position, second_position));
                const double height = argument_real(item, 3, 2.4);
                const double base_depth = argument_real(item, 4, -13.0);
                const double minimum_width = std::max(0.1, argument_real(item, 5, 7.0));
                const double depth = base_depth - std::max(0.0, separation - minimum_width) * 0.65;
                const WorldVector3 desired{midpoint.x, midpoint.y + height, midpoint.z + depth};
                auto& camera_transform = world_.transforms.at(camera);
                const double smoothing = std::max(0.0, argument_real(item, 6, 12.0));
                const double weight = smoothing <= 0.0 ? 1.0 :
                    1.0 - std::exp(-smoothing * std::max(0.0F, delta_seconds));
                camera_transform.position = add(
                    camera_transform.position, scale(subtract(desired, camera_transform.position), weight));
                world_.cameras.at(camera).look_at = {midpoint.x, midpoint.y + 1.0, midpoint.z};
                world_.variables[args[0] + ".framed_separation"] = separation;
            } else if (item.operation == "ai.melee_attack" && args.size() >= 4) {
                const auto target = resolve_entity(args[0]);
                if (target == 0U || !world_.transforms.contains(target))
                    throw std::runtime_error("AI melee target not found: " + args[0]);
                auto& health = world_.variables.try_emplace(args[0] + ".health", 100.0).first->second;
                const bool target_alive = world_.variables.find(args[0] + ".alive") == world_.variables.end() ||
                    world_.variables[args[0] + ".alive"] > 0.5;
                const bool target_vulnerable = world_.variables[args[0] + ".respawn_invulnerability"] <= 0.0;
                if (!target_alive || !target_vulnerable) continue;
                for (const auto& [enemy, role] : world_.roles) {
                    if (role != "enemy" || !world_.transforms.contains(enemy)) continue;
                    auto& cooldown = combat_ai_attack_cooldowns_[enemy];
                    cooldown = std::max(0.0, cooldown - std::max(0.0F, delta_seconds));
                    const double distance = vector_length(subtract(contact_center(enemy), contact_center(target)));
                    if (distance <= std::max(0.0, argument_real(item, 1, 1.8)) && cooldown <= 0.0) {
                        const double reduction = std::clamp(
                            world_.variables[args[0] + ".shield_damage_reduction"], 0.0, 0.95);
                        health = std::max(0.0, health -
                            std::max(0.0, argument_real(item, 2, 12.0)) * (1.0 - reduction));
                        cooldown = std::max(0.0, argument_real(item, 3, 1.0));
                        world_.events.push_back("PlayerDamaged:" + args[0]);
                    }
                }
            } else if (item.operation == "ai.ranged_attack" && args.size() >= 5) {
                const auto attacker = resolve_entity(args[0]);
                const auto target = resolve_entity(args[1]);
                if (attacker == 0U || target == 0U || !world_.transforms.contains(attacker) ||
                    !world_.transforms.contains(target)) continue;
                auto& cooldown = combat_ai_ranged_cooldowns_[attacker];
                cooldown = std::max(0.0, cooldown - std::max(0.0F, delta_seconds));
                world_.variables[args[0] + ".ranged_cooldown"] = cooldown;
                const bool target_alive = world_.variables.find(args[1] + ".alive") == world_.variables.end() ||
                    world_.variables[args[1] + ".alive"] > 0.5;
                const bool target_vulnerable = world_.variables[args[1] + ".respawn_invulnerability"] <= 0.0;
                const auto visible_state = world_.variables.find(args[0] + ".target_visible");
                const bool perception_allows_attack = visible_state == world_.variables.end() ||
                    visible_state->second > 0.5;
                if (!target_alive || !target_vulnerable || !perception_allows_attack || cooldown > 0.0) continue;
                const auto attacker_position = world_.transforms.at(attacker).position;
                const auto target_position = world_.transforms.at(target).position;
                const auto sight_line = subtract(target_position, attacker_position);
                const double distance = vector_length(sight_line);
                const double maximum_range = std::max(0.0, argument_real(item, 2, 30.0));
                if (distance > maximum_range) continue;
                PhysicsRayHit hit{};
                const bool obstruction = distance > 1.0e-8 && raycast(
                    add(attacker_position, {0.0, 1.2, 0.0}), sight_line, distance,
                    hit, 0xFFFFFFFFU, attacker, true) && hit.entity != target;
                world_.variables[args[0] + ".has_line_of_sight"] = obstruction ? 0.0 : 1.0;
                if (obstruction) continue;
                cooldown = std::max(0.01, argument_real(item, 4, 1.25));
                world_.variables[args[0] + ".ranged_cooldown"] = cooldown;
                const double projectile_speed = std::max(0.1, argument_real(item, 5, 18.0));
                const WorldVector3 target_velocity = world_.rigid_bodies.contains(target)
                    ? world_.rigid_bodies.at(target).velocity : WorldVector3{};
                const double intercept_a = dot(target_velocity, target_velocity) -
                    projectile_speed * projectile_speed;
                const double intercept_b = 2.0 * dot(sight_line, target_velocity);
                const double intercept_c = dot(sight_line, sight_line);
                double lead_seconds = 0.0;
                if (std::abs(intercept_a) <= 1.0e-9) {
                    if (std::abs(intercept_b) > 1.0e-9) {
                        const double candidate = -intercept_c / intercept_b;
                        if (candidate > 0.0) lead_seconds = candidate;
                    }
                } else {
                    const double discriminant = intercept_b * intercept_b -
                        4.0 * intercept_a * intercept_c;
                    if (discriminant >= 0.0) {
                        const double root = std::sqrt(discriminant);
                        const double first = (-intercept_b - root) / (2.0 * intercept_a);
                        const double second = (-intercept_b + root) / (2.0 * intercept_a);
                        if (first > 0.0 && second > 0.0) lead_seconds = std::min(first, second);
                        else if (first > 0.0) lead_seconds = first;
                        else if (second > 0.0) lead_seconds = second;
                    }
                }
                lead_seconds = std::clamp(lead_seconds, 0.0, maximum_range / projectile_speed);
                const WorldVector3 predicted_line = add(sight_line, scale(target_velocity, lead_seconds));
                world_.variables[args[0] + ".lead_seconds"] = lead_seconds;
                const std::string projectile_name = "EnemyProjectile_" +
                    std::to_string(++combat_projectile_sequence_);
                const auto projectile = world_.create_entity(projectile_name);
                world_.transforms[projectile].position = add(attacker_position, {0.0, 0.4, 0.0});
                RigidBody projectile_body{};
                projectile_body.mass = 0.05;
                projectile_body.gravity_scale = 0.0F;
                projectile_body.continuous_collision = true;
                projectile_body.allow_sleep = false;
                projectile_body.velocity = scale(normalize(predicted_line, {0.0, 0.0, 1.0}), projectile_speed);
                world_.rigid_bodies[projectile] = projectile_body;
                Collider projectile_collider{};
                projectile_collider.shape = ColliderShape::sphere;
                projectile_collider.radius = 0.1;
                projectile_collider.half_extents = {0.1, 0.1, 0.1};
                projectile_collider.trigger = true;
                world_.colliders[projectile] = projectile_collider;
                world_.roles[projectile] = "enemy_projectile";
                auto& shot = world_.renderables[projectile];
                shot.mesh_asset = "builtin:sphere";
                shot.base_color = {1.0F, 0.12F, 0.035F};
                shot.casts_shadow = false;
                combat_projectiles_[projectile] = ProjectileState{
                    attacker, target, std::max(0.0, argument_real(item, 3, 15.0)), 3.0,
                };
                world_.events.push_back("EnemyRangedAttack:" + args[0] + ":" + args[1]);
                world_.events.push_back("EnemyProjectileSpawned:" + projectile_name);
            } else if (item.operation == "ai.keep_range" && args.size() >= 5) {
                const auto attacker = resolve_entity(args[0]);
                const auto target = resolve_entity(args[1]);
                if (attacker == 0U || target == 0U || !world_.transforms.contains(attacker) ||
                    !world_.transforms.contains(target)) continue;
                const double minimum_range = std::max(0.0, argument_real(item, 2, 6.0));
                const double maximum_range = std::max(minimum_range, argument_real(item, 3, 10.0));
                const double speed = std::max(0.0, argument_real(item, 4, 3.0));
                const auto known_state = world_.variables.find(args[0] + ".target_known");
                if (known_state != world_.variables.end() && known_state->second <= 0.5) {
                    if (world_.rigid_bodies.contains(attacker)) {
                        world_.rigid_bodies[attacker].velocity.x = 0.0;
                        world_.rigid_bodies[attacker].velocity.z = 0.0;
                    }
                    world_.variables[args[0] + ".range_state"] = 3.0;
                    world_.variables[args[0] + ".avoidance_active"] = 0.0;
                    continue;
                }
                auto target_position = world_.transforms.at(target).position;
                const auto visible_state = world_.variables.find(args[0] + ".target_visible");
                if (visible_state != world_.variables.end() && visible_state->second <= 0.5) {
                    const auto last_x = world_.variables.find(args[0] + ".last_known_target_x");
                    const auto last_y = world_.variables.find(args[0] + ".last_known_target_y");
                    const auto last_z = world_.variables.find(args[0] + ".last_known_target_z");
                    if (last_x != world_.variables.end() && last_y != world_.variables.end() &&
                        last_z != world_.variables.end())
                        target_position = {last_x->second, last_y->second, last_z->second};
                }
                auto offset = subtract(target_position, world_.transforms.at(attacker).position);
                offset.y = 0.0;
                const double distance = vector_length(offset);
                const auto direction = normalize(offset, {0.0, 0.0, 1.0});
                double range_state = 0.0;
                WorldVector3 desired_velocity{};
                if (distance > maximum_range) {
                    desired_velocity = scale(direction, speed);
                    range_state = 1.0;
                } else if (distance < minimum_range) {
                    desired_velocity = scale(direction, -speed);
                    range_state = -1.0;
                }
                bool avoiding = false;
                if (vector_length(desired_velocity) > 1.0e-8) {
                    const double avoidance_distance = std::max(0.1, argument_real(item, 5, 1.5));
                    const WorldVector3 probe_origin = add(
                        world_.transforms.at(attacker).position, {0.0, 0.5, 0.0});
                    PhysicsRayHit forward_hit{};
                    const bool forward_blocked = raycast(
                        probe_origin, desired_velocity, avoidance_distance,
                        forward_hit, 0xFFFFFFFFU, attacker, true) && forward_hit.entity != target;
                    if (forward_blocked) {
                        const auto travel_direction = normalize(desired_velocity, {});
                        const WorldVector3 left{-travel_direction.z, 0.0, travel_direction.x};
                        const WorldVector3 right{travel_direction.z, 0.0, -travel_direction.x};
                        PhysicsRayHit left_hit{};
                        PhysicsRayHit right_hit{};
                        const bool left_blocked = raycast(
                            probe_origin, left, avoidance_distance,
                            left_hit, 0xFFFFFFFFU, attacker, true) && left_hit.entity != target;
                        const bool right_blocked = raycast(
                            probe_origin, right, avoidance_distance,
                            right_hit, 0xFFFFFFFFU, attacker, true) && right_hit.entity != target;
                        if (!left_blocked) desired_velocity = scale(left, speed);
                        else if (!right_blocked) desired_velocity = scale(right, speed);
                        else desired_velocity = {};
                        avoiding = true;
                        range_state = 2.0;
                    }
                }
                if (world_.rigid_bodies.contains(attacker)) {
                    auto& body = world_.rigid_bodies[attacker];
                    body.velocity.x = desired_velocity.x;
                    body.velocity.z = desired_velocity.z;
                    body.sleeping = false;
                } else {
                    world_.transforms[attacker].position = add(
                        world_.transforms.at(attacker).position,
                        scale(desired_velocity, std::max(0.0F, delta_seconds)));
                }
                world_.variables[args[0] + ".range_state"] = range_state;
                world_.variables[args[0] + ".target_distance"] = distance;
                world_.variables[args[0] + ".avoidance_active"] = avoiding ? 1.0 : 0.0;
            } else if (item.operation == "ai.perception" && args.size() >= 4) {
                const auto observer = resolve_entity(args[0]);
                const auto target = resolve_entity(args[1]);
                if (observer == 0U || target == 0U || !world_.transforms.contains(observer) ||
                    !world_.transforms.contains(target)) continue;
                const double sight_range = std::max(0.0, argument_real(item, 2, 30.0));
                const double memory_duration = std::max(0.0, argument_real(item, 3, 2.0));
                const double field_of_view = std::clamp(argument_real(item, 4, 360.0), 0.0, 360.0);
                const double hearing_range = std::max(0.0, argument_real(item, 5, 0.0));
                const double hearing_threshold = std::max(0.0, argument_real(item, 6, 0.75));
                const auto observer_position = world_.transforms.at(observer).position;
                const auto target_position = world_.transforms.at(target).position;
                const auto sight_line = subtract(target_position, observer_position);
                const double distance = vector_length(sight_line);
                auto planar_sight_line = sight_line;
                planar_sight_line.y = 0.0;
                const auto direction_to_target = normalize(planar_sight_line, {0.0, 0.0, 1.0});
                const double yaw = static_cast<double>(world_.transforms.at(observer).rotation.y) *
                    0.017453292519943295;
                const WorldVector3 forward{std::sin(yaw), 0.0, std::cos(yaw)};
                const double half_fov_cos = std::cos(
                    std::min(180.0, field_of_view * 0.5) * 0.017453292519943295);
                const bool within_field_of_view = field_of_view >= 359.999 ||
                    dot(forward, direction_to_target) >= half_fov_cos;
                PhysicsRayHit hit{};
                const bool occluded = distance > 1.0e-8 && raycast(
                    add(observer_position, {0.0, 0.8, 0.0}), sight_line, distance,
                    hit, 0xFFFFFFFFU, observer, true) && hit.entity != target;
                const bool visible = distance <= sight_range && within_field_of_view && !occluded;
                double noise_level = 0.0;
                if (const auto explicit_noise = world_.variables.find(args[1] + ".noise_level");
                    explicit_noise != world_.variables.end())
                    noise_level = std::max(0.0, explicit_noise->second);
                if (const auto body = world_.rigid_bodies.find(target); body != world_.rigid_bodies.end()) {
                    const auto velocity = body->second.velocity;
                    noise_level = std::max(noise_level, std::sqrt(
                        velocity.x * velocity.x + velocity.z * velocity.z));
                }
                const bool heard = !visible && hearing_range > 0.0 && distance <= hearing_range &&
                    noise_level >= hearing_threshold;
                const std::string memory_key = args[0] + "->" + args[1];
                auto& memory = ai_perception_memory_seconds_[memory_key];
                auto& was_known = ai_perception_known_[memory_key];
                if (visible || heard) memory = memory_duration;
                else memory = std::max(0.0, memory - std::max(0.0F, delta_seconds));
                const bool known = visible || heard || memory > 0.0;
                if (visible || heard) {
                    world_.variables[args[0] + ".last_known_target_x"] = target_position.x;
                    world_.variables[args[0] + ".last_known_target_y"] = target_position.y;
                    world_.variables[args[0] + ".last_known_target_z"] = target_position.z;
                    world_.variables[args[0] + ".has_last_known_target"] = 1.0;
                }
                world_.variables[args[0] + ".target_visible"] = visible ? 1.0 : 0.0;
                world_.variables[args[0] + ".target_heard"] = heard ? 1.0 : 0.0;
                world_.variables[args[0] + ".target_known"] = known ? 1.0 : 0.0;
                world_.variables[args[0] + ".perception_state"] = visible ? 2.0 : (known ? 1.0 : 0.0);
                world_.variables[args[0] + ".perception_stimulus"] = visible ? 2.0 : (heard ? 1.0 : 0.0);
                world_.variables[args[0] + ".perception_memory"] = memory;
                world_.variables[args[0] + ".perceived_distance"] = distance;
                world_.variables[args[0] + ".target_noise"] = noise_level;
                if (known && !was_known)
                    world_.events.push_back("TargetDetected:" + args[0] + ":" + args[1]);
                else if (!known && was_known)
                    world_.events.push_back("TargetLost:" + args[0] + ":" + args[1]);
                was_known = known;
            } else if (item.operation == "ai.react_to_damage" && args.size() >= 5) {
                const auto observer = resolve_entity(args[0]);
                if (observer == 0U || !world_.transforms.contains(observer)) continue;
                const std::string prefix = args[0] + ".";
                const double sequence = world_.variables[prefix + "damage_stimulus_sequence"];
                const bool new_damage = sequence > ai_last_damage_stimulus_sequence_[observer] + 1.0e-9;
                if (new_damage) {
                    ai_last_damage_stimulus_sequence_[observer] = sequence;
                    ai_damage_memory_seconds_[observer] = std::max(0.0, argument_real(item, 3, 5.0));
                    ai_damage_sources_[observer] = static_cast<EntityId>(std::max(
                        0.0, world_.variables[prefix + "damage_source_entity"]));
                } else {
                    ai_damage_memory_seconds_[observer] = std::max(
                        0.0, ai_damage_memory_seconds_[observer] - std::max(0.0F, delta_seconds));
                }
                const auto source = ai_damage_sources_[observer];
                if (ai_damage_memory_seconds_[observer] <= 0.0) {
                    world_.variables[prefix + "damage_reaction_state"] = 0.0;
                    continue;
                }
                WorldVector3 source_position{
                    world_.variables[prefix + "damage_source_x"],
                    world_.variables[prefix + "damage_source_y"],
                    world_.variables[prefix + "damage_source_z"],
                };
                if (source != 0U && world_.transforms.contains(source))
                    source_position = world_.transforms.at(source).position;
                const double health = std::max(0.0, world_.variables.try_emplace(prefix + "health", 100.0).first->second);
                const double maximum_health = std::max(
                    1.0, world_.variables.try_emplace(prefix + "maximum_health", 100.0).first->second);
                const double health_fraction = health / maximum_health;
                const double flee_threshold = std::clamp(argument_real(item, 1, 0.2), 0.0, 1.0);
                const double cover_threshold = std::max(0.0, argument_real(item, 2, 35.0));
                const double damage = world_.variables[prefix + "damage_stimulus_strength"];
                const double speed = std::max(0.0, argument_real(item, 4, 4.5));
                int reaction_state = 1; // retaliate
                if (health_fraction <= flee_threshold) reaction_state = 3;
                else if (damage >= cover_threshold) reaction_state = 2;
                world_.variables[prefix + "damage_reaction_state"] = reaction_state;
                world_.variables[prefix + "threat_entity"] = static_cast<double>(source);
                world_.variables[prefix + "threat_score"] =
                    std::max(world_.variables[prefix + "threat_score"], damage);
                world_.variables[prefix + "last_known_target_x"] = source_position.x;
                world_.variables[prefix + "last_known_target_y"] = source_position.y;
                world_.variables[prefix + "last_known_target_z"] = source_position.z;
                world_.variables[prefix + "has_last_known_target"] = 1.0;
                world_.variables[prefix + "target_known"] = 1.0;
                if (reaction_state >= 2) {
                    auto away = subtract(world_.transforms.at(observer).position, source_position);
                    away.y = 0.0;
                    const auto direction = normalize(away, {1.0, 0.0, 0.0});
                    const double selected_speed = reaction_state == 3 ? speed : speed * 0.65;
                    if (auto body = world_.rigid_bodies.find(observer); body != world_.rigid_bodies.end()) {
                        body->second.velocity.x = direction.x * selected_speed;
                        body->second.velocity.z = direction.z * selected_speed;
                        body->second.sleeping = false;
                    } else {
                        world_.transforms.at(observer).position = add(
                            world_.transforms.at(observer).position,
                            scale(direction, selected_speed * std::max(0.0F, delta_seconds)));
                    }
                }
                if (new_damage) world_.events.push_back(
                    std::string(reaction_state == 3 ? "AIFleeFromDamage:" :
                                reaction_state == 2 ? "AITakeCoverFromDamage:" : "AIRetaliateFromDamage:") +
                    args[0]);
            } else if (item.operation == "character.ragdoll" && args.size() >= 2) {
                const auto id = resolve_entity(args[0]);
                if (!enter_ragdoll(args[1], id, argument_real(item, 2, 0.15),
                                   argument_real(item, 3, 0.0)))
                    throw std::runtime_error("unable to enter ragdoll for skeleton: " + args[1]);
            } else if (item.operation == "character.recover" && args.size() >= 2) {
                const auto id = resolve_entity(args[0]);
                if (!recover_ragdoll(id, args[1], argument_real(item, 2, 0.35),
                                     argument_real(item, 3, 0.45),
                                     args.size() > 4 ? args[4] : std::string{},
                                     args.size() > 5 ? args[5] : std::string{}))
                    throw std::runtime_error("unable to recover ragdoll for skeleton: " + args[1]);
            } else if (item.operation == "character.move" && args.size() >= 6 &&
                       movement_locked(resolve_entity(args[0]))) {
                const auto id = resolve_entity(args[0]);
                auto& body = world_.rigid_bodies.at(id);
                body.velocity.x = 0.0;
                body.velocity.z = 0.0;
                motion_intents_[id] = {};
            } else if (item.operation == "character.move" && args.size() >= 6) {
                const auto id = resolve_entity(args[0]);
                if (id == 0U || !world_.rigid_bodies.contains(id) || !world_.transforms.contains(id))
                    throw std::runtime_error("character rigid body not found: " + args[0]);
                auto& body = world_.rigid_bodies.at(id);
                const int requested_stance=crawl_pressed_?2:(crouch_pressed_?1:0);
                int& effective_stance=character_effective_stance_[id];
                if(const auto found=world_.colliders.find(id);found!=world_.colliders.end()&&found->second.shape==ColliderShape::capsule){
                    auto& collider=found->second;
                    const auto [baseline,_]=character_standing_capsules_.try_emplace(id,collider.radius,collider.half_height);
                    const double standing_extent=baseline->second.first+baseline->second.second;
                    Collider candidate=collider;
                    candidate.radius=baseline->second.first*(requested_stance==2?0.7:(requested_stance==1?0.95:1.0));
                    candidate.half_height=baseline->second.second*(requested_stance==2?0.12:(requested_stance==1?0.45:1.0));
                    candidate.half_extents={candidate.radius,candidate.radius+candidate.half_height,candidate.radius};
                    const auto [offset,_offset_inserted]=character_standing_capsule_offsets_.try_emplace(id,collider.center_offset);
                    candidate.center_offset=offset->second;candidate.center_offset.y+=candidate.half_extents.y-standing_extent;
                    bool blocked=false;
                    if(candidate.half_extents.y>collider.half_extents.y+1.0e-6){
                        const auto& transform=world_.transforms.at(id);
                        const double feet=transform.position.y+offset->second.y-standing_extent;
                        for(const auto& [other,obstacle]:world_.colliders){
                            if(other==id||obstacle.water||obstacle.trigger||world_.belongs_to_character(obstacle,other,id)||
                               !world_.transforms.contains(other))continue;
                            const auto& obstacle_transform=world_.transforms.at(other);
                            const auto obstacle_extents=collider_world_half_extents(obstacle_transform,obstacle);
                            if(obstacle_transform.position.y+obstacle_extents.y<=feet+0.05)continue;
                            const auto overlap=collider_manifold(transform,candidate,obstacle_transform,obstacle);
                            if(overlap.hit&&overlap.penetration>0.025){blocked=true;break;}
                        }
                    }
                    if(!blocked){collider=candidate;effective_stance=requested_stance;}
                }else effective_stance=requested_stance;
                if(args.size()>7&&(argument_real(item,6,0.0)>0.0||argument_real(item,7,0.0)>0.0)){
                    auto& terrain=terrain_characters_[id];
                    terrain.step_height=std::clamp(argument_real(item,6,0.25),0.0,0.45);
                    terrain.snap_distance=std::clamp(argument_real(item,7,0.25),0.0,0.5);
                    terrain.maximum_slope=std::clamp(argument_real(item,8,45.0),0.0,60.0);
                }
                const double maximum_speed=std::max(0.0,argument_real(item,1,5.5));
                // Match controller travel to the capture's real gait speed.
                // Driving every direction at one generic speed made lateral
                // walk play more than three times faster than lateral run.
                const auto channel = character_motion_.find(id);
                const auto& motion = channel == character_motion_.end() ? preview_motion_ : channel->second;
                double captured_speed=0.0;
                if(const auto active=world_.animation_clips.find(motion.active_animation_id_);
                   active!=world_.animation_clips.end()){
                    captured_speed = blended_gait_speed(motion, active->second);
                }
                const bool captured_crawl=motion.active_animation_id_.rfind("tc_crawl",0)==0;
                const bool captured_crouch=motion.active_animation_id_.rfind("tc_crouch",0)==0;
                double requested_gait_speed=0.0;
                if(effective_stance==2)
                    requested_gait_speed=captured_crawl&&captured_speed>0.0?captured_speed:0.39;
                else if(effective_stance==1)
                    requested_gait_speed=captured_crouch&&captured_speed>0.0?captured_speed:0.68;
                else if(sprint_pressed_&&sprint_allowed_)
                    // Force entry into the high gait from a walk, then lock to
                    // the chosen run/sprint capture once it is active.
                    requested_gait_speed=(motion.active_animation_id_.rfind("tc_run",0)==0||
                                          motion.active_animation_id_.rfind("tc_sprint",0)==0)&&captured_speed>0.0?
                        captured_speed:maximum_speed;
                else
                    requested_gait_speed=captured_speed>0.0&&captured_speed<2.4?captured_speed:std::min(2.2,maximum_speed);
                double acceleration = std::max(0.0, argument_real(item, 2, 30.0));
                double deceleration = std::max(0.0, argument_real(item, 3, 38.0));
                const double air_control = std::clamp(argument_real(item, 4, 0.35), 0.0, 1.0);
                EntityId ground{};
                bool grounded = character_has_ground_support(
                    id, std::max(0.08, argument_real(item, 7, 0.25)), &ground);
                if (!grounded) acceleration *= air_control;
                else if (!world_.ground_surfaces.empty()) {
                    const double grip = world_.ground_response(ground).grip;
                    acceleration *= grip;
                    deceleration *= grip;
                }
                const bool planar = args[5] == "plane_2d";
                double input_x = static_cast<double>(planar ? planar_input_x_ : input_axis_.x);
                double input_z = planar ? 0.0 : static_cast<double>(input_axis_.y);
                const double length = std::sqrt(input_x * input_x + input_z * input_z);
                if (length > 1.0) { input_x /= length; input_z /= length; }
                const double requested_local_x = input_x, requested_local_z = input_z;
                if (!planar) {
                    const double yaw = planar_heading;
                    const double cosine = std::cos(yaw), sine = std::sin(yaw);
                    const double local_x = input_x, local_z = input_z;
                    input_x = local_x * cosine - local_z * sine;
                    input_z = local_x * sine + local_z * cosine;
                    auto& character_transform = world_.transforms.at(id);
                    if (std::fabs(camera_orbit_yaw_degrees_) > 1.0e-5) {
                        const auto [base_yaw, inserted] = character_base_yaw_degrees_.try_emplace(
                            id, character_transform.rotation.y);
                        character_transform.rotation.y = static_cast<float>(base_yaw->second + camera_orbit_yaw_degrees_);
                    } else if (const auto base_yaw = character_base_yaw_degrees_.find(id);
                               base_yaw != character_base_yaw_degrees_.end()) {
                        character_transform.rotation.y = static_cast<float>(base_yaw->second);
                        character_base_yaw_degrees_.erase(base_yaw);
                    }
                }
                const bool has_input = length > 1.0e-5;
                const double surface_length = distance_along_ground(id, input_x, input_z);
                const double speed = std::min(maximum_speed, requested_gait_speed) *
                    (has_input ? std::min(1.0, length) / surface_length : 1.0);
                const bool face_travel = args.size() >= 10U && args[9] == "face_travel";
                if (face_travel && std::abs(input_x) > 1.0e-5) {
                    world_.transforms.at(id).rotation.y = input_x >= 0.0 ? 90.0F : -90.0F;
                }
                motion_intents_[id] = MotionIntent{
                    face_travel ? 0.0 : requested_local_x * speed,
                    face_travel ? std::abs(requested_local_x) * speed : requested_local_z * speed,
                    has_input ? acceleration : deceleration,
                };
                const double maximum_change = (has_input ? acceleration : deceleration) * std::max(0.0F, delta_seconds);
                const auto approach = [maximum_change](double value, double target) {
                    return value + std::clamp(target - value, -maximum_change, maximum_change);
                };
                body.velocity.x = approach(body.velocity.x, input_x * speed);
                body.velocity.z = approach(body.velocity.z, input_z * speed);
                if (delta_seconds > 0.0F) {
                    const auto collider = world_.colliders.find(id);
                    if (collider != world_.colliders.end() && collider->second.shape == ColliderShape::capsule) {
                        const WorldVector3 proposed{
                            body.velocity.x * delta_seconds, 0.0, body.velocity.z * delta_seconds,
                        };
                        const WorldVector3 capsule_offset = collider->second.world_up
                            ? collider->second.center_offset
                            : rotate_local_vector(collider->second.center_offset, world_.transforms.at(id).rotation);
                        WorldVector3 capsule_center = add(world_.transforms.at(id).position, capsule_offset);
                        // Stair adhesion only applies while following a surface. A fall
                        // must finish under gravity, with the same contact skin as terrain.
                        double ground_snap = std::max(0.0, argument_real(item, 7, 0.25));
                        if (body.velocity.y < 0.0 && !grounded) ground_snap = 0.0;
                        if (ground_snap > 0.0 && body.velocity.y <= 0.0) {
                            // This is a vertical support probe. Sliding the *unused*
                            // probe distance down the hit plane makes an idle character
                            // move downhill every frame, even on a gentle incline.
                            PhysicsSweepHit floor{};
                            if (sweep_capsule(capsule_center, {0.0, -ground_snap, 0.0},
                                    collider->second.radius, collider->second.half_height, floor,
                                    collider->second.mask, id, true) && floor.normal.y > 0.45) {
                                constexpr double skin = .005;
                                capsule_center.y += floor.start_penetrating ?
                                    (floor.penetration + skin) / floor.normal.y :
                                    -std::max(0.0, floor.distance - skin);
                                world_.transforms.at(id).position.y = capsule_center.y - capsule_offset.y;
                                body.velocity.y = 0.0;
                                grounded = true;
                                terrain_characters_[id].grounded = true;
                            }
                        }
                        const CharacterMoveResult safe_move = move_capsule(
                            capsule_center, proposed,
                            collider->second.radius, collider->second.half_height,
                            0.005, 4, collider->second.mask, id);
                        ++profile_.character_sweep_queries;
                        profile_.character_sweep_hits += safe_move.hits.size();
                        const WorldVector3 safe_entity_position = subtract(safe_move.position, capsule_offset);
                        body.velocity.x = (safe_entity_position.x - world_.transforms.at(id).position.x) /
                            static_cast<double>(delta_seconds);
                        body.velocity.z = (safe_entity_position.z - world_.transforms.at(id).position.z) /
                            static_cast<double>(delta_seconds);
                    }
                }
                body.sleeping = false;
            } else if (item.operation == "character.jump" && args.size() >= 4 &&
                       movement_locked(resolve_entity(args[0]))) {
                character_jump_buffer_seconds_[resolve_entity(args[0])] = 0.0;
            } else if (item.operation == "character.jump" && args.size() >= 4) {
                const auto id = resolve_entity(args[0]);
                if (id == 0U || !world_.rigid_bodies.contains(id))
                    throw std::runtime_error("character rigid body not found: " + args[0]);
                // The probe can still reach the floor during the first frames
                // of a jump. Do not grant a fresh jump while rising away from it.
                auto& body = world_.rigid_bodies.at(id);
                const bool grounded = body.velocity.y <= 0.5 && character_has_ground_support(id, 0.14);
                const double coyote_time = std::max(0.0, argument_real(item, 2, 0.1));
                const double jump_buffer = std::max(0.0, argument_real(item, 3, 0.12));
                auto& ground_grace = character_ground_grace_seconds_[id];
                auto& buffered_jump = character_jump_buffer_seconds_[id];
                ground_grace = grounded ? coyote_time : std::max(0.0, ground_grace - std::max(0.0F, delta_seconds));
                const bool pressed = jump_pressed_ && !jump_was_pressed_ && character_effective_stance_[id] == 0;
                buffered_jump = pressed ? jump_buffer : std::max(0.0, buffered_jump - std::max(0.0F, delta_seconds));
                if ((pressed || buffered_jump > 0.0) && (grounded || ground_grace > 0.0)) {
                    body.velocity.y = std::max(0.0, argument_real(item, 1, 6.5));
                    body.sleeping = false;
                    buffered_jump = 0.0;
                    ground_grace = 0.0;
                    character_jump_start_seconds_[id] = 0.12;
                    character_landing_grace_seconds_[id] = 0.0;
                    world_.events.push_back("CharacterJump:" + args[0]);
                }
            } else if (item.operation == "vehicle.drive" && args.size() >= 7) {
                const auto id = resolve_entity(args[0]);
                if (id == 0U || !world_.rigid_bodies.contains(id) || !world_.transforms.contains(id))
                    throw std::runtime_error("vehicle rigid body not found: " + args[0]);
                auto& body = world_.rigid_bodies.at(id);
                auto& transform = world_.transforms.at(id);
                const double maximum_speed = std::max(0.0, argument_real(item, 1, 32.0));
                const double acceleration = std::max(0.0, argument_real(item, 2, 14.0));
                const double braking = std::max(0.0, argument_real(item, 3, 22.0));
                const double steering_rate = std::max(0.0, argument_real(item, 4, 85.0));
                const double drag = std::max(0.0, argument_real(item, 5, 1.2));
                const double handbrake = std::max(0.0, argument_real(item, 6, 40.0));
                const double yaw = static_cast<double>(transform.rotation.y) * 0.017453292519943295;
                WorldVector3 forward{std::sin(yaw), 0.0, std::cos(yaw)};
                double speed = dot(body.velocity, forward);
                const double throttle = vehicle_controls_explicit_ ?
                    static_cast<double>(vehicle_throttle_ - vehicle_brake_) :
                    static_cast<double>(input_axis_.y);
                const double steering = vehicle_controls_explicit_ ?
                    static_cast<double>(vehicle_steering_) : static_cast<double>(input_axis_.x);
                world_.variables[args[0] + ".throttle"] = vehicle_controls_explicit_ ? vehicle_throttle_ :
                    std::max(0.0, throttle);
                world_.variables[args[0] + ".brake"] = vehicle_controls_explicit_ ? vehicle_brake_ :
                    std::max(0.0, -throttle);
                world_.variables[args[0] + ".steering"] = steering;
                const double step = std::max(0.0F, delta_seconds);
                const bool reset = vehicle_reset_pressed_ && !vehicle_reset_was_pressed_ && spawn_transforms_.contains(id);
                if (reset) {
                    transform = spawn_transforms_.at(id);
                    body.velocity = {};
                    body.angular_velocity = {};
                    speed = 0.0;
                    vehicle_suspension_lengths_.erase(id);
                    world_.events.push_back("VehicleReset:" + args[0]);
                }
                if (args.size() > 7) {
                    const auto finish = resolve_entity(args[7]);
                    if (!world_.colliders.contains(finish) || !world_.colliders.at(finish).trigger)
                        throw std::runtime_error("vehicle finish must be a trigger: " + args[7]);
                    auto& completed = world_.variables[args[0] + ".reached_course_end"];
                    if (reset) completed = 0.0;
                    else if (!completed && trigger_overlaps_.contains({finish, id})) {
                        completed = 1.0;
                        world_.events.push_back("VehicleCourseComplete:" + args[0]);
                    }
                }
                if (vehicle_headlights_pressed_ && !vehicle_headlights_was_pressed_) {
                    const std::string headlights_key = args[0] + ".headlights";
                    world_.variables[headlights_key] = world_.variables[headlights_key] > 0.5 ? 0.0 : 1.0;
                    const bool enabled = world_.variables[headlights_key] > 0.5;
                    std::size_t affected_lights = 0U;
                    for (auto& [light_entity, light] : world_.lights) {
                        const auto role = world_.roles.find(light_entity);
                        const auto attachment = world_.attachments.find(light_entity);
                        if (role == world_.roles.end() || role->second != "vehicle_headlight" ||
                            attachment == world_.attachments.end() || attachment->second.parent != id)
                            continue;
                        light.enabled = enabled;
                        ++affected_lights;
                    }
                    world_.variables[args[0] + ".headlight_count"] =
                        static_cast<double>(affected_lights);
                    world_.events.push_back("VehicleHeadlights:" + args[0]);
                }
                const bool braking_to_stop = jump_pressed_ || vehicle_handbrake_pressed_;
                if (auto found = world_.vehicle_rigs.find(id); found != world_.vehicle_rigs.end()) {
                    // Graph input only. Tire forces belong to the physics substep.
                    auto& rig = found->second;
                    if (reset) vehicle::reset(rig);
                    else {
                        rig.throttle = braking_to_stop ? 0. : vehicle_controls_explicit_ ? vehicle_throttle_ : input_axis_.y;
                        rig.brake = vehicle_controls_explicit_ ? vehicle_brake_ : 0.;
                        // Stop before selecting the opposite gear on a direction
                        // change. Preserve explicitly blended brake and throttle.
                        if (rig.drivetrain && rig.brake == 0.) {
                            const auto direction = rotate_quaternion_vector({0., 0., 1.}, euler_quaternion(transform.rotation));
                            const auto along = dot(body.velocity, direction) * world_.simulation_settings.meters_per_world_unit;
                            if (std::abs(along) > .25 && along * rig.throttle < 0.) {
                                rig.brake = std::abs(rig.throttle);
                                rig.throttle = 0.;
                            }
                        }
                        rig.steering = steering;
                        rig.handbrake = braking_to_stop ? 1. : 0.;
                        rig.maximum_speed = maximum_speed;
                    }
                    world_.variables[args[0] + ".throttle"] = rig.throttle;
                    world_.variables[args[0] + ".brake"] = rig.brake;
                    world_.variables[args[0] + ".steering"] = rig.steering;
                    continue;
                }
                const double target_speed = (braking_to_stop || reset) ? 0.0 : throttle * maximum_speed;
                const double rate = braking_to_stop ? handbrake :
                    (std::fabs(target_speed) > std::fabs(speed) ? acceleration : braking);
                const double maximum_change = rate * step;
                speed += std::clamp(target_speed - speed, -maximum_change, maximum_change);
                if (std::fabs(throttle) < 1.0e-4)
                    speed *= std::exp(-drag * step);
                const double speed_ratio = maximum_speed > 1.0e-6 ?
                    std::clamp(std::fabs(speed) / maximum_speed, 0.0, 1.0) : 0.0;
                const double travel_direction = speed < 0.0 ? -1.0 : 1.0;
                transform.rotation.y += static_cast<float>(steering * steering_rate *
                    (0.18 + 0.82 * speed_ratio) * travel_direction * step);
                const double updated_yaw = static_cast<double>(transform.rotation.y) * 0.017453292519943295;
                forward = {std::sin(updated_yaw), 0.0, std::cos(updated_yaw)};
                body.velocity.x = forward.x * speed;
                body.velocity.z = forward.z * speed;
                body.sleeping = false;
                world_.variables[args[0] + ".speed"] = speed;
                world_.variables[args[0] + ".speed_kph"] = std::fabs(speed) * 3.6;
            } else if (item.operation == "vehicle.suspension" && args.size() >= 7) {
                const auto id = resolve_entity(args[0]);
                if (world_.vehicle_rigs.contains(id)) continue; // Replaced by per-wheel suspension.
                if (id == 0U || !world_.rigid_bodies.contains(id) || !world_.transforms.contains(id) ||
                    !world_.colliders.contains(id))
                    throw std::runtime_error("vehicle suspension target not found: " + args[0]);
                auto& body = world_.rigid_bodies.at(id);
                const auto& transform = world_.transforms.at(id);
                const auto& collider = world_.colliders.at(id);
                const double radius = std::max(0.01, argument_real(item, 1, 0.34));
                const double rest_length = std::max(0.0, argument_real(item, 2, 0.32));
                const double travel = std::max(0.0, argument_real(item, 3, 0.18));
                const double stiffness = std::max(0.0, argument_real(item, 4, 32000.0));
                const double damping = std::max(0.0, argument_real(item, 5, 4200.0));
                const double anti_roll = std::max(0.0, argument_real(item, 6, 7500.0));
                const double step = std::max(1.0e-6F, delta_seconds);
                const double ray_length = radius + rest_length + travel;
                const WorldVector3 center = add(
                    transform.position, rotate_local_vector(collider.center_offset, transform.rotation));
                const double half_width = std::max(0.2, collider.half_extents.x * 0.82);
                const double half_length = std::max(0.3, collider.half_extents.z * 0.68);
                const std::array<WorldVector3, 4> local_mounts{{
                    {-half_width, 0.0, half_length}, {half_width, 0.0, half_length},
                    {-half_width, 0.0, -half_length}, {half_width, 0.0, -half_length},
                }};
                auto previous_it = vehicle_suspension_lengths_.try_emplace(
                    id, std::array<double, 4>{rest_length, rest_length, rest_length, rest_length}).first;
                auto& previous = previous_it->second;
                std::array<double, 4> compressions{};
                int grounded = 0;
                double compression_sum = 0.0;
                WorldVector3 torque{};
                for (std::size_t wheel = 0; wheel < local_mounts.size(); ++wheel) {
                    const WorldVector3 mount = add(center, rotate_local_vector(local_mounts[wheel], transform.rotation));
                    PhysicsRayHit hit{};
                    const bool on_ground = raycast(
                        mount, {0.0, -1.0, 0.0}, ray_length, hit, 0xFFFFFFFFU, id, true);
                    const double length = on_ground ?
                        std::clamp(hit.distance - radius, 0.0, rest_length + travel) : rest_length + travel;
                    const double compression = on_ground ? rest_length - length : -travel;
                    const double damper_velocity = (previous[wheel] - length) / step;
                    previous[wheel] = length;
                    compressions[wheel] = compression;
                    if (!on_ground) continue;
                    ++grounded;
                    compression_sum += compression;
                    const double force_amount = std::max(0.0, stiffness * compression + damping * damper_velocity);
                    const WorldVector3 force = scale(hit.normal, force_amount);
                    body.velocity = add(body.velocity, scale(force, step / std::max(1.0, body.mass)));
                    torque = add(torque, cross(subtract(mount, center), force));
                }
                const double front_roll = compressions[0] - compressions[1];
                const double rear_roll = compressions[2] - compressions[3];
                torque.z += (front_roll + rear_roll) * anti_roll;
                const double angular_scale = step * 0.05;
                body.angular_velocity.x += torque.x * angular_scale / std::max(body.inertia_diagonal.x, body.mass);
                body.angular_velocity.y += torque.y * angular_scale / std::max(body.inertia_diagonal.y, body.mass);
                body.angular_velocity.z += torque.z * angular_scale / std::max(body.inertia_diagonal.z, body.mass);
                body.sleeping = false;
                world_.variables[args[0] + ".grounded_wheels"] = grounded;
                world_.variables[args[0] + ".suspension_compression"] =
                    grounded > 0 ? compression_sum / grounded : -travel;
            } else if (item.operation == "race.time_trial" && args.size() >= 2) {
                const auto vehicle = resolve_entity(args[0]);
                if (vehicle == 0U || !world_.transforms.contains(vehicle))
                    throw std::runtime_error("time-trial vehicle not found: " + args[0]);
                std::vector<EntityId> checkpoints;
                for (const auto& [entity, role] : world_.roles)
                    if (role == "race_checkpoint" && world_.transforms.contains(entity)) checkpoints.push_back(entity);
                std::sort(checkpoints.begin(), checkpoints.end(), [this](EntityId first, EntityId second) {
                    return world_.name(first) < world_.name(second);
                });
                if (checkpoints.empty()) throw std::runtime_error("time trial has no race checkpoints");
                const std::string prefix = args[0] + ".time_trial.";
                auto& elapsed = world_.variables[prefix + "lap_time"];
                auto& current = world_.variables[prefix + "checkpoint"];
                auto& best = world_.variables[prefix + "best_time"];
                auto& laps = world_.variables[args[0] + ".lap_count"];
                const bool reset = vehicle_reset_pressed_ && !vehicle_reset_was_pressed_;
                if (reset) {
                    elapsed = 0.0;
                    current = 0.0;
                } else {
                    elapsed += std::max(0.0F, delta_seconds);
                }
                const std::size_t index = std::min(
                    static_cast<std::size_t>(std::max(0.0, std::floor(current))), checkpoints.size() - 1U);
                const auto delta = subtract(
                    world_.transforms.at(vehicle).position, world_.transforms.at(checkpoints[index]).position);
                const double radius = std::max(0.1, argument_real(item, 1, 2.5));
                const auto checkpoint_collider = world_.colliders.find(checkpoints[index]);
                const bool reached = checkpoint_collider != world_.colliders.end() &&
                    checkpoint_collider->second.trigger
                        ? trigger_overlaps_.contains({checkpoints[index], vehicle})
                        : vector_length(delta) <= radius;
                if (reached && !reset) {
                    world_.events.push_back("RaceCheckpoint:" + std::to_string(index + 1U));
                    if (index + 1U >= checkpoints.size()) {
                        ++laps;
                        if (best <= 0.0 || elapsed < best) best = elapsed;
                        world_.events.push_back("RaceLapComplete:" + args[0]);
                        elapsed = 0.0;
                        current = 0.0;
                    } else {
                        current = static_cast<double>(index + 1U);
                    }
                }
            } else if (item.operation == "xr.teleport" && args.size() >= 2) {
                const auto origin = resolve_entity(args[0]);
                if (origin == 0U || !world_.transforms.contains(origin))
                    throw std::runtime_error("XR origin not found: " + args[0]);
                const bool teleport_pressed = xr_teleport_pressed_ || jump_pressed_;
                const bool teleport_was_pressed = xr_teleport_was_pressed_ || jump_was_pressed_;
                if (reload_pressed_ && !reload_was_pressed_ && spawn_transforms_.contains(origin)) {
                    world_.transforms.at(origin) = spawn_transforms_.at(origin);
                    if (auto body = world_.rigid_bodies.find(origin); body != world_.rigid_bodies.end()) {
                        body->second.velocity = {};
                        body->second.angular_velocity = {};
                    }
                    xr_grabbed_entities_.erase(origin);
                    world_.events.push_back("XRReset:" + args[0]);
                } else if (teleport_pressed && !teleport_was_pressed) {
                    auto& transform = world_.transforms.at(origin);
                    const double yaw = static_cast<double>(transform.rotation.y) * 0.017453292519943295;
                    const double distance = std::max(0.0, argument_real(item, 1, 4.0));
                    const WorldVector3 delta{std::sin(yaw) * distance, 0.0, std::cos(yaw) * distance};
                    if (const auto collider = world_.colliders.find(origin); collider != world_.colliders.end() &&
                        collider->second.shape == ColliderShape::capsule) {
                        const auto& shape = collider->second;
                        const WorldVector3 offset = shape.world_up ? shape.center_offset :
                            rotate_local_vector(shape.center_offset, transform.rotation);
                        const auto moved = move_capsule(
                            add(transform.position, offset), delta, shape.radius, shape.half_height,
                            0.01, 4, shape.mask, origin);
                        transform.position = subtract(moved.position, offset);
                    } else {
                        transform.position = add(transform.position, delta);
                    }
                    if (auto body = world_.rigid_bodies.find(origin); body != world_.rigid_bodies.end())
                        body->second.velocity = {};
                    world_.events.push_back("XRTeleport:" + args[0]);
                }
            } else if (item.operation == "xr.grab" && args.size() >= 2) {
                const auto origin = resolve_entity(args[0]);
                if (origin == 0U || !world_.transforms.contains(origin))
                    throw std::runtime_error("XR origin not found: " + args[0]);
                const auto goal = args.size() > 2 ? resolve_entity(args[2]) : 0U;
                const auto target = args.size() > 3 ? resolve_entity(args[3]) : 0U;
                if (args.size() > 2 && (!world_.colliders.contains(goal) || !world_.colliders.at(goal).trigger))
                    throw std::runtime_error("XR placement goal must be a trigger: " + args[2]);
                if (args.size() > 3 && (!target || !world_.transforms.contains(target)))
                    throw std::runtime_error("XR grab target not found: " + args[3]);
                if (reload_pressed_ && !reload_was_pressed_ && target && spawn_transforms_.contains(target)) {
                    world_.transforms.at(target) = spawn_transforms_.at(target);
                    world_.variables[args[3] + ".placed_at_goal"] = 0.0;
                    if (auto body = world_.rigid_bodies.find(target); body != world_.rigid_bodies.end()) {
                        body->second.velocity = {};
                        body->second.angular_velocity = {};
                    }
                }
                const bool grab_pressed = xr_grab_pressed_ || melee_pressed_;
                const bool grab_was_pressed = xr_grab_was_pressed_ || melee_was_pressed_;
                if (grab_pressed && !grab_was_pressed && !(reload_pressed_ && !reload_was_pressed_)) {
                    const double radius = std::max(0.0, argument_real(item, 1, 2.0));
                    EntityId closest = 0U;
                    double closest_distance = radius;
                    for (const auto& [entity, role] : world_.roles) {
                        if (role != "grabbable" || !world_.transforms.contains(entity) ||
                            !world_.entity_active(entity) || (target && entity != target)) continue;
                        const double distance = vector_length(subtract(
                            world_.transforms.at(entity).position, world_.transforms.at(origin).position));
                        if (distance <= closest_distance) { closest = entity; closest_distance = distance; }
                    }
                    if (closest != 0U) {
                        xr_grabbed_entities_[origin] = closest;
                        if (goal) world_.variables[world_.name(closest) + ".placed_at_goal"] = 0.0;
                        world_.events.push_back("XRGrab:" + world_.name(closest));
                    }
                }
                if (!grab_pressed && grab_was_pressed) {
                    if (const auto held = xr_grabbed_entities_.find(origin); held != xr_grabbed_entities_.end()) {
                        const auto released = held->second;
                        world_.events.push_back("XRRelease:" + world_.name(released));
                        if (goal && trigger_overlaps_.contains({goal, released}) &&
                            world_.transforms.contains(released) && world_.transforms.contains(goal)) {
                            world_.transforms.at(released).position = collider_world_center(
                                world_.transforms.at(goal), world_.colliders.at(goal));
                            world_.variables[world_.name(released) + ".placed_at_goal"] = 1.0;
                            world_.events.push_back("XRPlaced:" + world_.name(released));
                        }
                        xr_grabbed_entities_.erase(held);
                    }
                }
                if (const auto held = xr_grabbed_entities_.find(origin);
                    held != xr_grabbed_entities_.end() && world_.transforms.contains(held->second)) {
                    const auto& origin_transform = world_.transforms.at(origin);
                    const double yaw = static_cast<double>(origin_transform.rotation.y) * 0.017453292519943295;
                    world_.transforms.at(held->second).position = add(
                        origin_transform.position, {std::sin(yaw), 1.1, std::cos(yaw)});
                    if (auto body = world_.rigid_bodies.find(held->second); body != world_.rigid_bodies.end()) {
                        body->second.velocity = {};
                        body->second.sleeping = false;
                    }
                }
            } else if (item.operation == "ar.place" && args.size() >= 3) {
                const auto session = resolve_entity(args[0]);
                const auto placeable = resolve_entity(args[1]);
                if (session == 0U || placeable == 0U || !world_.transforms.contains(session) ||
                    !world_.transforms.contains(placeable))
                    throw std::runtime_error("AR session or placeable not found");
                const bool place_pressed = ar_place_pressed_ || jump_pressed_;
                const bool place_was_pressed = ar_place_was_pressed_ || jump_was_pressed_;
                const auto& session_transform = world_.transforms.at(session);
                const double yaw = static_cast<double>(session_transform.rotation.y) * 0.017453292519943295;
                const double distance = std::max(0.0, argument_real(item, 2, 2.0));
                auto destination = add(session_transform.position,
                    {std::sin(yaw) * distance, 0.5, std::cos(yaw) * distance});
                bool supported = true;
                if (args.size() > 3) {
                    // A desktop plane comes from actual collision geometry under the reticle.
                    const auto mask = static_cast<std::uint32_t>(std::clamp(
                        argument_real(item, 3, 1.0), 0.0, 4294967295.0));
                    PhysicsRayHit hit{};
                    supported = raycast(add(destination, {0.0, 1.0, 0.0}), {0.0, -1.0, 0.0},
                                        4.0, hit, mask, placeable, true) && hit.normal.y > 0.9;
                    world_.variables[args[0] + ".surface_detected"] = supported;
                    if (supported && world_.colliders.contains(placeable)) {
                        const auto& object = world_.transforms.at(placeable);
                        const auto& shape = world_.colliders.at(placeable);
                        destination.y = hit.point.y + collider_world_half_extents(object, shape).y -
                            (collider_world_center(object, shape).y - object.position.y);
                    } else if (supported) destination.y = hit.point.y;
                }
                if (place_pressed && !place_was_pressed && supported && !ar_reset_pressed_ && !melee_pressed_) {
                    world_.transforms.at(placeable).position = destination;
                    world_.variables[args[1] + ".placed"] = 1.0;
                    world_.variables[args[0] + ".placements"] += 1.0;
                    world_.events.push_back("ARPlace:" + args[1]);
                }
            } else if (item.operation == "ar.reset_session" && !args.empty()) {
                const auto session = resolve_entity(args[0]);
                if (session == 0U) throw std::runtime_error("AR session not found: " + args[0]);
                const bool reset_pressed = ar_reset_pressed_ || melee_pressed_;
                const bool reset_was_pressed = ar_reset_was_pressed_ || melee_was_pressed_;
                if (reset_pressed && !reset_was_pressed) {
                    world_.variables[args[0] + ".placements"] = 0.0;
                    if (args.size() > 1) {
                        const auto object = resolve_entity(args[1]);
                        if (!spawn_transforms_.contains(object) || !world_.transforms.contains(object))
                            throw std::runtime_error("AR reset target has no initial pose: " + args[1]);
                        world_.transforms.at(object) = spawn_transforms_.at(object);
                        world_.variables[args[1] + ".placed"] = 0.0;
                    }
                    world_.events.push_back("ARSessionReset:" + args[0]);
                }
            } else if (item.operation == "combat.weapon_inventory" && args.size() >= 10) {
                const auto shooter = resolve_entity(args[0]);
                if (shooter == 0U || !world_.transforms.contains(shooter))
                    throw std::runtime_error("weapon inventory shooter not found: " + args[0]);
                auto [slots_it, inserted] = combat_weapon_slots_.try_emplace(shooter);
                auto& slots = slots_it->second;
                if (inserted || slots.empty()) {
                    slots = {
                        {args[1], std::max(1, static_cast<int>(argument_number(item, 2, 30.0F))),
                         std::max(0, static_cast<int>(argument_number(item, 3, 120.0F))), 0.0, 0.0, 0.0, true},
                        {args[4], std::max(1, static_cast<int>(argument_number(item, 5, 6.0F))),
                         std::max(0, static_cast<int>(argument_number(item, 6, 18.0F))),
                         std::max(0.0, argument_real(item, 7, 80.0)),
                         std::max(0.1, argument_real(item, 8, 22.0)),
                         std::max(0.01, argument_real(item, 9, 0.75)),
                         args.size() <= 10 || argument_number(item, 10, 1.0F) > 0.5F},
                    };
                    combat_weapon_magazines_[shooter] = {
                        slots[0].magazine_capacity, slots[1].magazine_capacity};
                    combat_weapon_reserves_[shooter] = {
                        slots[0].reserve_capacity, slots[1].reserve_capacity};
                    combat_active_weapon_indices_[shooter] = 0U;
                    combat_magazine_ammo_[shooter] = slots[0].magazine_capacity;
                    combat_reserve_ammo_[shooter] = slots[0].reserve_capacity;
                    world_.events.push_back("WeaponEquipped:" + args[0] + ":" + slots[0].id);
                }
                auto& active_index = combat_active_weapon_indices_[shooter];
                auto& magazines = combat_weapon_magazines_[shooter];
                auto& reserves = combat_weapon_reserves_[shooter];
                active_index = std::min(active_index, slots.size() - 1U);
                magazines[active_index] = combat_magazine_ammo_[shooter];
                reserves[active_index] = combat_reserve_ammo_[shooter];
                if (combat_weapon_switch_direction_ != 0 && slots.size() > 1U) {
                    const auto count = static_cast<int>(slots.size());
                    const auto previous_index = active_index;
                    for (int attempt = 0; attempt < count; ++attempt) {
                        active_index = static_cast<std::size_t>((static_cast<int>(active_index) +
                            combat_weapon_switch_direction_ + count) % count);
                        if (slots[active_index].unlocked) break;
                    }
                    if (active_index != previous_index && slots[active_index].unlocked) {
                        combat_magazine_ammo_[shooter] = magazines[active_index];
                        combat_reserve_ammo_[shooter] = reserves[active_index];
                        combat_reload_seconds_[shooter] = 0.0;
                        combat_fire_cooldown_seconds_[shooter] = 0.0;
                        world_.events.push_back("WeaponSwitched:" + args[0] + ":" + slots[active_index].id);
                    }
                }
                world_.variables[args[0] + ".weapon_index"] = static_cast<double>(active_index);
                world_.variables[args[0] + ".weapon_number"] = static_cast<double>(active_index + 1U);
                world_.variables[args[0] + ".weapon_count"] = static_cast<double>(std::count_if(
                    slots.begin(), slots.end(), [](const CombatWeaponSlot& slot) { return slot.unlocked; }));
            } else if (item.operation == "combat.weapon_pickup" && args.size() >= 4) {
                const auto shooter = resolve_entity(args[0]);
                if (shooter == 0U || !world_.transforms.contains(shooter))
                    throw std::runtime_error("weapon pickup shooter not found: " + args[0]);
                const auto pickup = resolve_entity(args[1]);
                if (pickup == 0U || !world_.transforms.contains(pickup)) continue;
                const double radius = std::max(0.0, argument_real(item, 3, 1.5));
                if (vector_length(subtract(
                        world_.transforms.at(pickup).position,
                        world_.transforms.at(shooter).position)) > radius) continue;
                const auto slots_it = combat_weapon_slots_.find(shooter);
                if (slots_it == combat_weapon_slots_.end())
                    throw std::runtime_error("weapon pickup requires an initialized inventory: " + args[0]);
                auto& slots = slots_it->second;
                const auto slot_it = std::find_if(slots.begin(), slots.end(), [&](const CombatWeaponSlot& slot) {
                    return slot.id == args[2];
                });
                if (slot_it == slots.end())
                    throw std::runtime_error("weapon pickup references an unknown weapon: " + args[2]);
                const auto index = static_cast<std::size_t>(std::distance(slots.begin(), slot_it));
                auto& magazines = combat_weapon_magazines_[shooter];
                auto& reserves = combat_weapon_reserves_[shooter];
                slot_it->unlocked = true;
                magazines[index] = slot_it->magazine_capacity;
                reserves[index] = slot_it->reserve_capacity;
                combat_active_weapon_indices_[shooter] = index;
                combat_magazine_ammo_[shooter] = magazines[index];
                combat_reserve_ammo_[shooter] = reserves[index];
                combat_reload_seconds_[shooter] = 0.0;
                combat_fire_cooldown_seconds_[shooter] = 0.0;
                world_.variables[args[0] + ".weapon_index"] = static_cast<double>(index);
                world_.variables[args[0] + ".weapon_number"] = static_cast<double>(index + 1U);
                world_.variables[args[0] + ".weapon_count"] = static_cast<double>(std::count_if(
                    slots.begin(), slots.end(), [](const CombatWeaponSlot& slot) { return slot.unlocked; }));
                world_.events.push_back("WeaponAcquired:" + args[0] + ":" + slot_it->id);
                world_.events.push_back("WeaponEquipped:" + args[0] + ":" + slot_it->id);
                world_.destroy_entity(pickup);
            } else if (item.operation == "combat.weapon_state" && args.size() >= 5) {
                const auto shooter = resolve_entity(args[0]);
                if (shooter == 0U || !world_.transforms.contains(shooter))
                    throw std::runtime_error("combat shooter not found: " + args[0]);
                int capacity = std::max(1, static_cast<int>(argument_number(item, 1, 30.0F)));
                int reserve_capacity = std::max(0, static_cast<int>(argument_number(item, 2, 120.0F)));
                if (const auto slots = combat_weapon_slots_.find(shooter);
                    slots != combat_weapon_slots_.end() && !slots->second.empty()) {
                    const auto index = std::min(
                        combat_active_weapon_indices_[shooter], slots->second.size() - 1U);
                    capacity = slots->second[index].magazine_capacity;
                    reserve_capacity = slots->second[index].reserve_capacity;
                }
                const double reload_duration = std::max(0.0, argument_real(item, 3, 1.5));
                const bool auto_reload = argument_number(item, 4, 1.0F) > 0.5F;
                auto& ammo = combat_magazine_ammo_.try_emplace(shooter, capacity).first->second;
                auto& reserve = combat_reserve_ammo_.try_emplace(shooter, reserve_capacity).first->second;
                ammo = std::clamp(ammo, 0, capacity);
                reserve = std::clamp(reserve, 0, reserve_capacity);
                combat_reserve_capacity_[shooter] = reserve_capacity;
                combat_reload_duration_seconds_[shooter] = reload_duration;
                combat_managed_weapons_.insert(shooter);
                const double hip_fov = args.size() > 6 ?
                    std::clamp(argument_real(item, 6, 58.0), 10.0, 150.0) : 58.0;
                const double aim_fov = args.size() > 7 ?
                    std::clamp(argument_real(item, 7, 42.0), 10.0, hip_fov) : hip_fov;
                const double aim_speed = args.size() > 8 ?
                    std::max(0.0, argument_real(item, 8, 72.0)) : 72.0;
                const double hip_spread = args.size() > 9 ?
                    std::max(0.0, argument_real(item, 9, 1.25)) : 0.0;
                const double aim_spread = args.size() > 10 ?
                    std::clamp(argument_real(item, 10, 0.18), 0.0, hip_spread) : hip_spread;
                double aim_alpha = combat_aim_pressed_ ? 1.0 : 0.0;
                if (args.size() > 5 && !args[5].empty()) {
                    const auto camera_entity = resolve_entity(args[5]);
                    if (camera_entity == 0U || !world_.cameras.contains(camera_entity))
                        throw std::runtime_error("combat aim camera not found: " + args[5]);
                    auto& field_of_view = world_.cameras.at(camera_entity).field_of_view_degrees;
                    const double target_fov = combat_aim_pressed_ ? aim_fov : hip_fov;
                    const double maximum_step = aim_speed * std::max(0.0F, delta_seconds);
                    const double difference = target_fov - static_cast<double>(field_of_view);
                    field_of_view = static_cast<float>(field_of_view +
                        std::clamp(difference, -maximum_step, maximum_step));
                    const double fov_range = std::max(1.0e-6, hip_fov - aim_fov);
                    aim_alpha = std::clamp((hip_fov - field_of_view) / fov_range, 0.0, 1.0);
                }
                combat_spread_degrees_[shooter] = hip_spread + (aim_spread - hip_spread) * aim_alpha;
                const bool was_aiming = combat_was_aiming_[shooter];
                if (combat_aim_pressed_ != was_aiming)
                    world_.events.push_back(std::string(combat_aim_pressed_ ? "WeaponAimStarted:" : "WeaponAimEnded:") + args[0]);
                combat_was_aiming_[shooter] = combat_aim_pressed_;
                auto& reload_remaining = combat_reload_seconds_[shooter];
                const bool manual_request = reload_pressed_ && !reload_was_pressed_;
                const bool automatic_request = auto_reload && ammo == 0 && reserve > 0 && primary_action_pressed_;
                bool started_reload = false;
                if (reload_remaining <= 0.0 && ammo < capacity && reserve > 0 &&
                    (manual_request || automatic_request)) {
                    reload_remaining = reload_duration;
                    started_reload = true;
                    world_.events.push_back("WeaponReloadStarted:" + args[0]);
                }
                if (reload_remaining > 0.0 && !started_reload)
                    reload_remaining = std::max(0.0, reload_remaining - std::max(0.0F, delta_seconds));
                if ((started_reload && reload_duration <= 0.0) ||
                    (!started_reload && reload_remaining <= 0.0 &&
                     world_.variables[args[0] + ".reloading"] > 0.5)) {
                    const int transferred = std::min(capacity - ammo, reserve);
                    ammo += transferred;
                    reserve -= transferred;
                    reload_remaining = 0.0;
                    world_.events.push_back("WeaponReloaded:" + args[0]);
                }
                const bool reloading = reload_remaining > 0.0;
                world_.variables[args[0] + ".ammo"] = ammo;
                world_.variables[args[0] + ".reserve_ammo"] = reserve;
                world_.variables[args[0] + ".reloading"] = reloading ? 1.0 : 0.0;
                world_.variables[args[0] + ".reload_progress"] = reloading && reload_duration > 0.0 ?
                    std::clamp(1.0 - reload_remaining / reload_duration, 0.0, 1.0) : 0.0;
                world_.variables[args[0] + ".can_fire"] = !reloading && ammo > 0 ? 1.0 : 0.0;
                world_.variables[args[0] + ".aiming"] = combat_aim_pressed_ ? 1.0 : 0.0;
                world_.variables[args[0] + ".aim_alpha"] = aim_alpha;
                world_.variables[args[0] + ".spread_degrees"] = combat_spread_degrees_[shooter];
            } else if (item.operation == "combat.fire_penetrating_hitscan" && args.size() >= 8) {
                const auto shooter = resolve_entity(args[0]);
                if (shooter == 0U || !world_.transforms.contains(shooter))
                    throw std::runtime_error("penetrating hitscan shooter not found: " + args[0]);
                const int capacity = std::max(1, static_cast<int>(argument_number(item, 6, 30.0F)));
                auto ammo = combat_magazine_ammo_.try_emplace(shooter, capacity).first;
                auto& cooldown = combat_fire_cooldown_seconds_[shooter];
                cooldown = std::max(0.0, cooldown - std::max(0.0F, delta_seconds));
                if (reload_pressed_ && !reload_was_pressed_) {
                    ammo->second = capacity;
                    world_.events.push_back("WeaponReloaded:" + args[0]);
                }
                if (primary_action_pressed_ && !primary_action_was_pressed_ && cooldown <= 0.0 && ammo->second > 0) {
                    --ammo->second;
                    cooldown = std::max(0.01, argument_real(item, 7, 0.18));
                    world_.variables[args[0] + ".last_hitscan_hit_entity"] = 0.0;
                    world_.variables[args[0] + ".last_hitscan_hit_distance"] = 0.0;
                    const auto& transform = world_.transforms.at(shooter);
                    const double yaw = static_cast<double>(transform.rotation.y) * 0.017453292519943295;
                    const double pitch = camera_orbit_pitch_degrees_ * 0.017453292519943295;
                    const WorldVector3 direction{
                        std::sin(yaw) * std::cos(pitch), -std::sin(pitch), std::cos(yaw) * std::cos(pitch),
                    };
                    WorldVector3 origin = firing_origin(shooter);
                    world_.variables[args[0] + ".last_hitscan_origin_x"] = origin.x;
                    world_.variables[args[0] + ".last_hitscan_origin_y"] = origin.y;
                    world_.variables[args[0] + ".last_hitscan_origin_z"] = origin.z;
                    world_.variables[args[0] + ".last_hitscan_direction_x"] = direction.x;
                    world_.variables[args[0] + ".last_hitscan_direction_y"] = direction.y;
                    world_.variables[args[0] + ".last_hitscan_direction_z"] = direction.z;
                    double remaining_range = std::max(0.1, argument_real(item, 2, 120.0));
                    double remaining_damage = std::max(0.0, argument_real(item, 1, 45.0));
                    double penetration_power = std::max(0.0, argument_real(item, 5, 3.0));
                    const double retention = std::clamp(argument_real(item, 4, 0.72), 0.0, 1.0);
                    const int maximum_penetrations = std::max(
                        0, static_cast<int>(argument_number(item, 3, 2.0F)));
                    int penetrations = 0;
                    // Keep collider thickness and names available until the shot
                    // finishes, then release lethal hits for the respawn system.
                    std::vector<EntityId> defeated;
                    EntityId ignored = shooter;
                    while (remaining_range > 1.0e-5 && remaining_damage > 1.0e-5) {
                        PhysicsRayHit hit{};
                        if (!raycast(origin, direction, remaining_range, hit, 0xFFFFFFFFU, ignored, true)) break;
                        world_.variables[args[0] + ".last_hitscan_hit_entity"] = static_cast<double>(hit.entity);
                        world_.variables[args[0] + ".last_hitscan_hit_distance"] = hit.distance;
                        world_.variables[args[0] + ".last_hitscan_hit_x"] = hit.point.x;
                        world_.variables[args[0] + ".last_hitscan_hit_y"] = hit.point.y;
                        world_.variables[args[0] + ".last_hitscan_hit_z"] = hit.point.z;
                        if (!world_.fractures.pieces.empty())
                            fracture::damage(world_, hit.entity, remaining_damage, direction);
                        const auto impact_name = "HitscanImpact:" + world_.name(hit.entity);
                        const auto material = world_.renderables.find(hit.entity);
                        impact_events_.emplace(world_.events.size(), FxEvent{
                            impact_name, args[0], world_.name(hit.entity), "",
                            material == world_.renderables.end() ? "" : material->second.material_asset,
                            hit.point, hit.normal, remaining_damage});
                        world_.events.push_back(impact_name);
                        spawn_surface_mark(hit.point, hit.normal, {0.1F, 0.09F, 0.08F}, 0.06, 45.0, 128U);
                        const auto role = world_.roles.find(hit.entity);
                        if (role != world_.roles.end() && role->second == "enemy") {
                            spawn_surface_mark(hit.point, hit.normal, {0.34F, 0.015F, 0.01F}, 0.1, 24.0, 128U);
                            const std::string target_name = world_.name(hit.entity);
                            auto health = world_.variables.try_emplace(target_name + ".health", 100.0).first;
                            const bool was_alive = health->second > 0.0;
                            health->second = std::max(0.0, health->second - remaining_damage);
                            publish_damage_stimulus(shooter, hit.entity, remaining_damage, hit.point);
                            world_.variables[target_name + ".last_damage"] = remaining_damage;
                            world_.variables[target_name + ".zone_damage.torso"] += remaining_damage;
                            world_.events.push_back("CombatHit:" + args[0] + ":" + target_name + ":torso");
                            world_.events.push_back("CombatImpactFX:" + target_name + ":torso");
                            if (was_alive && health->second <= 0.0) {
                                defeated.push_back(hit.entity);
                                world_.variables[args[0] + ".score"] += 100.0;
                                world_.events.push_back("CombatKilled:" + args[0] + ":" + target_name);
                                spawn_surface_mark(world_.transforms.at(hit.entity).position, {0.0, 1.0, 0.0},
                                                   {0.22F, 0.008F, 0.006F}, 0.42, 30.0, 128U);
                            }
                        }
                        double thickness = 0.25;
                        if (const auto collider = world_.colliders.find(hit.entity); collider != world_.colliders.end()) {
                            const auto extents = collider_world_half_extents(
                                world_.transforms.at(hit.entity), collider->second);
                            thickness = std::max(0.02, std::min({extents.x, extents.y, extents.z}) * 2.0);
                        }
                        const double resistance = thickness;
                        if (penetrations >= maximum_penetrations || penetration_power + 1.0e-9 < resistance) break;
                        penetration_power -= resistance;
                        remaining_damage *= retention;
                        remaining_range -= hit.distance + thickness + 0.01;
                        origin = add(hit.point, scale(direction, thickness + 0.01));
                        ignored = hit.entity;
                        ++penetrations;
                        world_.events.push_back("ProjectilePenetrated:" + world_.name(hit.entity));
                    }
                    for (const auto target : defeated) world_.destroy_entity(target);
                    world_.variables[args[0] + ".last_penetration_count"] = penetrations;
                    world_.events.push_back("WeaponFired:" + args[0]);
                }
                world_.variables[args[0] + ".ammo"] = ammo->second;
            } else if (item.operation == "combat.fire_hitscan" && args.size() >= 5) {
                const auto shooter = resolve_entity(args[0]);
                if (shooter == 0U || !world_.transforms.contains(shooter))
                    throw std::runtime_error("combat shooter not found: " + args[0]);
                const int capacity = std::max(1, static_cast<int>(argument_number(item, 3, 30.0F)));
                auto ammo_it = combat_magazine_ammo_.try_emplace(shooter, capacity).first;
                auto& cooldown = combat_fire_cooldown_seconds_[shooter];
                cooldown = std::max(0.0, cooldown - std::max(0.0F, delta_seconds));
                const bool managed_weapon = combat_managed_weapons_.contains(shooter);
                if (!managed_weapon && reload_pressed_ && !reload_was_pressed_) {
                    ammo_it->second = capacity;
                    world_.events.push_back("WeaponReloaded:" + args[0]);
                }
                const bool reloading = managed_weapon && combat_reload_seconds_[shooter] > 0.0;
                if (primary_action_pressed_ && !reloading && cooldown <= 0.0 && ammo_it->second > 0) {
                    --ammo_it->second;
                    cooldown = std::max(0.01, argument_real(item, 4, 0.12));
                    const auto& shooter_transform = world_.transforms.at(shooter);
                    const auto sequence = ++combat_shot_sequences_[shooter];
                    const auto spread_sample = [](std::uint64_t value) {
                        value ^= value >> 30U;value *= 0xbf58476d1ce4e5b9ULL;
                        value ^= value >> 27U;value *= 0x94d049bb133111ebULL;value ^= value >> 31U;
                        return (static_cast<double>(value & 0xFFFFU) / 32767.5) - 1.0;
                    };
                    const double spread_radians = combat_spread_degrees_[shooter] * 0.017453292519943295;
                    const double yaw = static_cast<double>(shooter_transform.rotation.y) * 0.017453292519943295 +
                        spread_sample(sequence * 2U) * spread_radians;
                    const double pitch = camera_orbit_pitch_degrees_ * 0.017453292519943295 +
                        spread_sample(sequence * 2U + 1U) * spread_radians;
                    const WorldVector3 direction{
                        std::sin(yaw) * std::cos(pitch), -std::sin(pitch), std::cos(yaw) * std::cos(pitch),
                    };
                    const WorldVector3 origin = firing_origin(shooter);
                    PhysicsRayHit hit{};
                    if (raycast(origin, direction, std::max(0.1, argument_real(item, 2, 120.0)),
                                hit, 0xFFFFFFFFU, shooter, true)) {
                        spawn_surface_mark(hit.point, hit.normal, {0.12F, 0.11F, 0.1F}, 0.055, 45.0, 128U);
                        const auto role = world_.roles.find(hit.entity);
                        if (role != world_.roles.end() && role->second == "enemy") {
                            spawn_surface_mark(hit.point, hit.normal, {0.34F, 0.015F, 0.01F}, 0.09, 24.0, 128U);
                            const std::string enemy_name = world_.name(hit.entity);
                            const std::string health_key = enemy_name + ".health";
                            auto health = world_.variables.try_emplace(health_key, 100.0).first;
                            std::string body_zone = "torso";
                            double zone_multiplier = 1.0;
                            if (const auto collider = world_.colliders.find(hit.entity);
                                collider != world_.colliders.end()) {
                                const auto center = collider_world_center(
                                    world_.transforms.at(hit.entity), collider->second);
                                const auto extents = collider_world_half_extents(
                                    world_.transforms.at(hit.entity), collider->second);
                                const double normalized_height = extents.y > 1.0e-6 ?
                                    (hit.point.y - (center.y - extents.y)) / (extents.y * 2.0) : 0.5;
                                if (normalized_height >= 0.78) {
                                    body_zone = "head"; zone_multiplier = 2.0;
                                } else if (normalized_height <= 0.32) {
                                    body_zone = "lower_body"; zone_multiplier = 0.8;
                                }
                            }
                            const double applied_damage = std::max(
                                0.0, argument_real(item, 1, 34.0)) * zone_multiplier;
                            health->second = std::max(0.0, health->second - applied_damage);
                            publish_damage_stimulus(shooter, hit.entity, applied_damage, hit.point);
                            world_.variables[enemy_name + ".last_damage"] = applied_damage;
                            world_.variables[enemy_name + ".zone_damage." + body_zone] += applied_damage;
                            world_.events.push_back("EnemyHit:" + enemy_name);
                            world_.events.push_back(
                                "CombatHit:" + args[0] + ":" + enemy_name + ":" + body_zone);
                            world_.events.push_back("CombatImpactFX:" + enemy_name + ":" + body_zone);
                            if (applied_damage >= 25.0)
                                world_.events.push_back("CombatStaggered:" + enemy_name + ":" + body_zone);
                            if (health->second <= 0.0) {
                                world_.variables[args[0] + ".score"] += 100.0;
                                world_.events.push_back("EnemyDefeated:" + enemy_name);
                                world_.events.push_back("CombatKilled:" + args[0] + ":" + enemy_name);
                                const auto pool_point = world_.transforms.at(hit.entity).position;
                                spawn_surface_mark(pool_point, {0.0, 1.0, 0.0},
                                                   {0.22F, 0.008F, 0.006F}, 0.42, 30.0, 128U);
                                world_.destroy_entity(hit.entity);
                            }
                        }
                    }
                    world_.events.push_back("WeaponFired:" + args[0]);
                }
                world_.variables[args[0] + ".ammo"] = ammo_it->second;
            } else if (item.operation == "combat.fire_projectile" && args.size() >= 6) {
                const auto shooter = resolve_entity(args[0]);
                if (shooter == 0U || !world_.transforms.contains(shooter))
                    throw std::runtime_error("projectile shooter not found: " + args[0]);
                const double step = std::max(0.0F, delta_seconds);
                std::vector<EntityId> spent_projectiles;
                std::vector<EntityId> defeated_enemies;
                for (auto& [projectile, state] : combat_projectiles_) {
                    state.remaining_seconds -= step;
                    if (!world_.transforms.contains(projectile) || !world_.rigid_bodies.contains(projectile) ||
                        state.remaining_seconds <= 0.0) {
                        spent_projectiles.push_back(projectile);
                        continue;
                    }
                    const auto& body = world_.rigid_bodies.at(projectile);
                    const double distance = vector_length(body.velocity) * step;
                    PhysicsRayHit hit{};
                    if (distance > 1.0e-8 && raycast(
                            world_.transforms.at(projectile).position, body.velocity, distance,
                            hit, 0xFFFFFFFFU, projectile, true)) {
                        if (hit.entity != state.owner) {
                            if (state.target != 0U && hit.entity == state.target) {
                                const std::string target_name = world_.name(hit.entity);
                                const bool target_alive = world_.variables.find(target_name + ".alive") ==
                                    world_.variables.end() || world_.variables[target_name + ".alive"] > 0.5;
                                const bool target_vulnerable =
                                    world_.variables[target_name + ".respawn_invulnerability"] <= 0.0;
                                if (target_alive && target_vulnerable) {
                                    auto health = world_.variables.try_emplace(target_name + ".health", 100.0).first;
                                    const double reduction = std::clamp(
                                        world_.variables[target_name + ".shield_damage_reduction"], 0.0, 0.95);
                                    health->second = std::max(0.0, health->second - state.damage * (1.0 - reduction));
                                    world_.events.push_back("PlayerDamaged:" + target_name);
                                    world_.events.push_back("EnemyProjectileHit:" +
                                        world_.name(state.owner) + ":" + target_name);
                                }
                            } else if (state.target == 0U) {
                                const auto role = world_.roles.find(hit.entity);
                                if (role != world_.roles.end() && role->second == "enemy") {
                                const std::string enemy_name = world_.name(hit.entity);
                                auto health = world_.variables.try_emplace(enemy_name + ".health", 100.0).first;
                                health->second -= state.damage;
                                world_.events.push_back("EnemyHit:" + enemy_name);
                                if (health->second <= 0.0 &&
                                    std::find(defeated_enemies.begin(), defeated_enemies.end(), hit.entity) == defeated_enemies.end()) {
                                    world_.variables[world_.name(state.owner) + ".score"] += 100.0;
                                    world_.events.push_back("EnemyDefeated:" + enemy_name);
                                    defeated_enemies.push_back(hit.entity);
                                }
                                }
                            }
                            spent_projectiles.push_back(projectile);
                        }
                    }
                }
                for (const auto entity : defeated_enemies) world_.destroy_entity(entity);
                for (const auto entity : spent_projectiles) {
                    combat_projectiles_.erase(entity);
                    world_.destroy_entity(entity);
                }

                int capacity = std::max(1, static_cast<int>(argument_number(item, 4, 30.0F)));
                double shot_damage = std::max(0.0, argument_real(item, 1, 34.0));
                double projectile_speed = std::max(0.1, argument_real(item, 2, 42.0));
                double shot_cooldown = std::max(0.01, argument_real(item, 5, 0.12));
                if (const auto slots = combat_weapon_slots_.find(shooter);
                    slots != combat_weapon_slots_.end() && !slots->second.empty()) {
                    const auto index = std::min(
                        combat_active_weapon_indices_[shooter], slots->second.size() - 1U);
                    const auto& slot = slots->second[index];
                    capacity = slot.magazine_capacity;
                    if (slot.damage_override > 0.0) shot_damage = slot.damage_override;
                    if (slot.projectile_speed_override > 0.0) projectile_speed = slot.projectile_speed_override;
                    if (slot.cooldown_override > 0.0) shot_cooldown = slot.cooldown_override;
                }
                auto ammo = combat_magazine_ammo_.try_emplace(shooter, capacity).first;
                auto& cooldown = combat_fire_cooldown_seconds_[shooter];
                cooldown = std::max(0.0, cooldown - step);
                const bool managed_weapon = combat_managed_weapons_.contains(shooter);
                if (!managed_weapon && reload_pressed_ && !reload_was_pressed_) {
                    ammo->second = capacity;
                    world_.events.push_back("WeaponReloaded:" + args[0]);
                }
                const bool reloading = managed_weapon && combat_reload_seconds_[shooter] > 0.0;
                if (primary_action_pressed_ && !reloading && cooldown <= 0.0 && ammo->second > 0) {
                    --ammo->second;
                    cooldown = shot_cooldown;
                    const auto& shooter_transform = world_.transforms.at(shooter);
                    const auto sequence = ++combat_shot_sequences_[shooter];
                    const auto spread_sample = [](std::uint64_t value) {
                        value ^= value >> 30U;value *= 0xbf58476d1ce4e5b9ULL;
                        value ^= value >> 27U;value *= 0x94d049bb133111ebULL;value ^= value >> 31U;
                        return (static_cast<double>(value & 0xFFFFU) / 32767.5) - 1.0;
                    };
                    const double spread_radians = combat_spread_degrees_[shooter] * 0.017453292519943295;
                    const double yaw = static_cast<double>(shooter_transform.rotation.y) * 0.017453292519943295 +
                        spread_sample(sequence * 2U) * spread_radians;
                    const double pitch = camera_orbit_pitch_degrees_ * 0.017453292519943295 +
                        spread_sample(sequence * 2U + 1U) * spread_radians;
                    const WorldVector3 direction{
                        std::sin(yaw) * std::cos(pitch), -std::sin(pitch), std::cos(yaw) * std::cos(pitch),
                    };
                    const std::string projectile_name = "Projectile_" + std::to_string(++combat_projectile_sequence_);
                    const auto projectile = world_.create_entity(projectile_name);
                    world_.roles[projectile] = "projectile";
                    world_.transforms[projectile].position = add(
                        firing_origin(shooter), scale(direction, 0.8));
                    Renderable renderable{};
                    renderable.mesh_asset = "builtin:sphere";
                    renderable.base_color = {1.0F, 0.42F, 0.05F};
                    renderable.roughness = 0.25F;
                    world_.renderables[projectile] = renderable;
                    RigidBody body{};
                    body.mass = 0.05;
                    body.velocity = scale(direction, projectile_speed);
                    body.gravity_scale = 0.0F;
                    body.continuous_collision = true;
                    body.allow_sleep = false;
                    world_.rigid_bodies[projectile] = body;
                    Collider collider{};
                    collider.shape = ColliderShape::sphere;
                    collider.radius = 0.08;
                    collider.half_extents = {0.08, 0.08, 0.08};
                    collider.trigger = true;
                    world_.colliders[projectile] = collider;
                    combat_projectiles_[projectile] = ProjectileState{
                        shooter, 0U, shot_damage,
                        std::max(0.05, argument_real(item, 3, 3.0)),
                    };
                    world_.events.push_back("ProjectileSpawned:" + projectile_name);
                }
                world_.variables[args[0] + ".ammo"] = ammo->second;
            } else if (item.operation == "ai.respawn_enemy" && args.size() >= 6) {
                const std::string& enemy_name = args[0];
                const double maximum_health = std::max(1.0, argument_real(item, 4, 100.0));
                const double respawn_delay = std::max(0.0, argument_real(item, 5, 3.0));
                const auto existing = resolve_entity(enemy_name);
                if (existing != 0U) {
                    enemy_respawn_elapsed_seconds_[enemy_name] = 0.0;
                    world_.variables.try_emplace(enemy_name + ".health", maximum_health);
                    continue;
                }
                auto& elapsed = enemy_respawn_elapsed_seconds_[enemy_name];
                elapsed += std::max(0.0F, delta_seconds);
                world_.variables[enemy_name + ".respawn_remaining"] =
                    std::max(0.0, respawn_delay - elapsed);
                if (elapsed + 1.0e-9 < respawn_delay) continue;
                const auto enemy = world_.create_entity(enemy_name);
                world_.roles[enemy] = "enemy";
                world_.transforms[enemy].position = {
                    argument_real(item, 1, 0.0), argument_real(item, 2, 1.0), argument_real(item, 3, 0.0),
                };
                world_.transforms[enemy].scale = {0.9F, 1.8F, 0.9F};
                if (const auto original = enemy_spawn_appearance_.find(enemy_name);
                    original != enemy_spawn_appearance_.end()) {
                    world_.renderables[enemy] = original->second;
                } else {
                    auto& surface = world_.renderables[enemy];
                    surface.mesh_asset = "builtin:cube";
                    surface.base_color = {0.86F, 0.1F, 0.08F};
                    surface.roughness = 0.45F;
                }
                RigidBody body{};
                body.mass = 80.0;
                body.linear_damping = 0.1F;
                body.angular_damping = 0.9F;
                body.continuous_collision = true;
                world_.rigid_bodies[enemy] = body;
                Collider collider{};
                collider.shape = ColliderShape::box;
                collider.half_extents = {0.5, 0.5, 0.5};
                world_.colliders[enemy] = collider;
                world_.variables[enemy_name + ".health"] = maximum_health;
                world_.variables[enemy_name + ".respawn_remaining"] = 0.0;
                elapsed = 0.0;
                world_.events.push_back("EnemyRespawned:" + enemy_name);
            } else if (item.operation == "gameplay.spatial_match") {
                prepare_spatial_match(item);
            } else if (item.operation == "gameplay.arena_match" && args.size() >= 4) {
                const auto player = resolve_entity(args[0]);
                if (player == 0U)
                    throw std::runtime_error("arena match player not found: " + args[0]);
                const double duration = std::max(1.0, argument_real(item, 1, 180.0));
                const double score_limit = std::max(1.0, argument_real(item, 2, 1000.0));
                const double restart_delay = std::max(0.0, argument_real(item, 3, 5.0));
                const double step = std::max(0.0F, delta_seconds);
                auto& match_over = arena_match_over_[player];
                auto& elapsed = arena_match_elapsed_seconds_[player];
                auto& restart_elapsed = arena_match_restart_elapsed_seconds_[player];
                if (!match_over) {
                    elapsed = std::min(duration, elapsed + step);
                    world_.variables[args[0] + ".match_remaining"] = std::max(0.0, duration - elapsed);
                    world_.variables[args[0] + ".match_over"] = 0.0;
                    const bool score_complete = world_.variables[args[0] + ".score"] >= score_limit;
                    const bool time_complete = elapsed + 1.0e-9 >= duration;
                    if (score_complete || time_complete) {
                        match_over = true;
                        restart_elapsed = 0.0;
                        world_.variables[args[0] + ".match_over"] = 1.0;
                        world_.events.push_back("MatchEnded:" + args[0] + ":" +
                            (score_complete ? "score_limit" : "time_limit"));
                    }
                } else {
                    restart_elapsed += step;
                    world_.variables[args[0] + ".match_restart_remaining"] =
                        std::max(0.0, restart_delay - restart_elapsed);
                    if (restart_elapsed + 1.0e-9 >= restart_delay) {
                        match_over = false;
                        elapsed = 0.0;
                        restart_elapsed = 0.0;
                        world_.variables[args[0] + ".score"] = 0.0;
                        world_.variables[args[0] + ".match_over"] = 0.0;
                        world_.variables[args[0] + ".match_remaining"] = duration;
                        world_.variables[args[0] + ".match_restart_remaining"] = 0.0;
                        world_.events.push_back("MatchRestarted:" + args[0]);
                    }
                }
            } else if (item.operation == "gameplay.player_respawn" && args.size() >= 7) {
                const auto player = resolve_entity(args[0]);
                if (player == 0U || !world_.transforms.contains(player))
                    throw std::runtime_error("player respawn target not found: " + args[0]);
                const double maximum_health = std::max(1.0, argument_real(item, 1, 100.0));
                const double respawn_delay = std::max(0.0, argument_real(item, 2, 3.0));
                const double invulnerability_duration = std::max(0.0, argument_real(item, 3, 1.5));
                const double step = std::max(0.0F, delta_seconds);
                auto& dead = player_respawn_dead_[player];
                auto& elapsed = player_respawn_elapsed_seconds_[player];
                auto& invulnerability = player_respawn_invulnerability_seconds_[player];
                auto& health = world_.variables.try_emplace(args[0] + ".health", maximum_health).first->second;
                if (!dead && health <= 0.0) {
                    dead = true;
                    elapsed = 0.0;
                    invulnerability = 0.0;
                    world_.variables[args[0] + ".alive"] = 0.0;
                    world_.variables[args[0] + ".deaths"] += 1.0;
                    if (world_.rigid_bodies.contains(player)) world_.rigid_bodies[player].velocity = {};
                    world_.events.push_back("PlayerDefeated:" + args[0]);
                }
                if (dead) {
                    elapsed += step;
                    world_.variables[args[0] + ".respawn_remaining"] =
                        std::max(0.0, respawn_delay - elapsed);
                    if (elapsed + 1.0e-9 >= respawn_delay) {
                        WorldVector3 respawn_position{
                            argument_real(item, 4, 0.0), argument_real(item, 5, 1.0), argument_real(item, 6, 0.0),
                        };
                        std::string selected_spawn = "fallback";
                        double selected_safety = -1.0;
                        int selected_visible_enemies = std::numeric_limits<int>::max();
                        int blocked_candidates = 0;
                        for (const auto& [spawn, role] : world_.roles) {
                            if (role != "player_spawn" || !world_.transforms.contains(spawn)) continue;
                            const auto spawn_position = world_.transforms.at(spawn).position;
                            if (!overlap_capsule(spawn_position, 0.45, 0.45, 0xFFFFFFFFU, player, true).empty()) {
                                ++blocked_candidates;
                                continue;
                            }
                            double nearest_enemy = std::numeric_limits<double>::infinity();
                            int visible_enemies = 0;
                            for (const auto& [enemy, enemy_role] : world_.roles) {
                                if (enemy_role != "enemy" || !world_.transforms.contains(enemy)) continue;
                                const auto enemy_position = world_.transforms.at(enemy).position;
                                nearest_enemy = std::min(nearest_enemy, vector_length(subtract(
                                    spawn_position, enemy_position)));
                                const WorldVector3 eye_offset{0.0, 0.8, 0.0};
                                const auto sight_line = subtract(add(enemy_position, eye_offset), add(spawn_position, eye_offset));
                                const double sight_distance = vector_length(sight_line);
                                PhysicsRayHit sight_hit{};
                                const bool hit = sight_distance > 1.0e-8 && raycast(
                                    add(spawn_position, eye_offset), sight_line, sight_distance,
                                    sight_hit, 0xFFFFFFFFU, player, true);
                                if (!hit || sight_hit.entity == enemy) ++visible_enemies;
                            }
                            const std::string spawn_name = world_.name(spawn);
                            if (visible_enemies < selected_visible_enemies ||
                                (visible_enemies == selected_visible_enemies &&
                                 (nearest_enemy > selected_safety + 1.0e-9 ||
                                  (std::abs(nearest_enemy - selected_safety) <= 1.0e-9 &&
                                   spawn_name < selected_spawn)))) {
                                selected_safety = nearest_enemy;
                                selected_visible_enemies = visible_enemies;
                                selected_spawn = spawn_name;
                                respawn_position = spawn_position;
                            }
                        }
                        world_.transforms[player].position = respawn_position;
                        if (world_.rigid_bodies.contains(player)) {
                            auto& body = world_.rigid_bodies[player];
                            body.velocity = {};
                            body.angular_velocity = {};
                            body.sleeping = false;
                        }
                        health = maximum_health;
                        const auto restored_zones = restore_combat_body_zones(player, args[0]);
                        dead = false;
                        elapsed = 0.0;
                        invulnerability = invulnerability_duration;
                        world_.variables[args[0] + ".alive"] = 1.0;
                        world_.variables[args[0] + ".respawn_remaining"] = 0.0;
                        world_.variables[args[0] + ".spawn_safety_distance"] =
                            std::isfinite(selected_safety) ? selected_safety : -1.0;
                        world_.variables[args[0] + ".spawn_visible_enemies"] =
                            selected_visible_enemies == std::numeric_limits<int>::max() ? -1.0 : selected_visible_enemies;
                        world_.variables[args[0] + ".spawn_blocked_candidates"] = blocked_candidates;
                        world_.events.push_back("PlayerSpawnSelected:" + args[0] + ":" + selected_spawn);
                        if (restored_zones > 0U)
                            world_.events.push_back("CombatBodyZonesRestored:" + args[0]);
                        world_.events.push_back("PlayerRespawned:" + args[0]);
                    }
                } else {
                    invulnerability = std::max(0.0, invulnerability - step);
                    world_.variables[args[0] + ".alive"] = 1.0;
                }
                world_.variables[args[0] + ".respawn_invulnerability"] = invulnerability;
            } else if (item.operation == "gameplay.proximity_interactions" && args.size() >= 5) {
                const auto player = resolve_entity(args[0]);
                if (player == 0U || !world_.transforms.contains(player))
                    throw std::runtime_error("interaction player not found: " + args[0]);
                const auto player_position = world_.transforms.at(player).position;
                const double pickup_radius = std::max(0.0, argument_real(item, 1, 1.5));
                const double pad_radius = std::max(0.0, argument_real(item, 2, 2.0));
                const double jump_impulse = std::max(0.0, argument_real(item, 3, 12.0));
                const int capacity = std::max(1, static_cast<int>(argument_number(item, 4, 30.0F)));
                std::vector<EntityId> collected;
                for (const auto& [entity, role] : world_.roles) {
                    if (!world_.transforms.contains(entity)) continue;
                    const double distance = vector_length(subtract(world_.transforms.at(entity).position, player_position));
                    if (role == "weapon_pickup" && distance <= pickup_radius) {
                        combat_magazine_ammo_[player] = capacity;
                        world_.variables[args[0] + ".ammo"] = capacity;
                        world_.events.push_back("WeaponPickup:" + world_.name(entity));
                        collected.push_back(entity);
                    } else if (role == "jump_pad" && distance <= pad_radius && world_.rigid_bodies.contains(player)) {
                        auto& body = world_.rigid_bodies.at(player);
                        if (body.velocity.y <= 0.5) {
                            body.velocity.y = jump_impulse;
                            body.sleeping = false;
                            world_.events.push_back("JumpPadLaunch:" + world_.name(entity));
                        }
                    }
                }
                for (const auto entity : collected) world_.destroy_entity(entity);
            } else if (item.operation == "gameplay.interact_nearby" && args.size() >= 2) {
                const auto player = resolve_entity(args[0]);
                if (player == 0U || !world_.transforms.contains(player))
                    throw std::runtime_error("interaction player not found: " + args[0]);
                if (interact_pressed_ && !interact_was_pressed_) {
                    const double radius = std::max(0.0, argument_real(item, 1, 2.5));
                    EntityId nearest = 0U;
                    double nearest_distance = radius;
                    for (const auto& [entity, role] : world_.roles) {
                        if (role != "interactable" || !world_.transforms.contains(entity)) continue;
                        const double distance = vector_length(subtract(
                            world_.transforms.at(entity).position, world_.transforms.at(player).position));
                        if (distance < nearest_distance - 1.0e-9 ||
                            (std::fabs(distance - nearest_distance) <= 1.0e-9 &&
                             (nearest == 0U || world_.name(entity) < world_.name(nearest)))) {
                            nearest = entity;
                            nearest_distance = distance;
                        }
                    }
                    if (nearest != 0U) {
                        const std::string key = world_.name(nearest) + ".active";
                        const bool active = world_.variables[key] <= 0.5;
                        world_.variables[key] = active ? 1.0 : 0.0;
                        world_.variables[args[0] + ".interaction_available"] = 1.0;
                        world_.events.push_back(std::string(active ? "InteractionActivated:" :
                                                            "InteractionDeactivated:") + world_.name(nearest));
                    } else {
                        world_.variables[args[0] + ".interaction_available"] = 0.0;
                        world_.events.push_back("InteractionMiss:" + args[0]);
                    }
                }
            } else if (item.operation == "ai.navigate_to" && args.size() >= 4) {
                const auto actor = resolve_entity(args[0]);
                const auto target = resolve_entity(args[1]);
                // A defeated combatant has no transform while awaiting its respawn.
                // Unknown names without a respawn owner remain graph errors.
                if ((actor == 0U && enemy_respawn_elapsed_seconds_.contains(args[0])) ||
                    (target == 0U && enemy_respawn_elapsed_seconds_.contains(args[1]))) continue;
                if (actor == 0U || target == 0U || !world_.transforms.contains(actor) ||
                    !world_.transforms.contains(target))
                    throw std::runtime_error("AI navigation actor or target not found");
                const double speed = std::max(0.0, argument_real(item, 2, 2.4));
                const double stop = std::max(0.0, argument_real(item, 3, 1.8));
                const double repath = std::max(0.05, argument_real(item, 4, 0.75));
                const auto* profile = navigation_agent_profile(world_, actor);
                if (collect_crowd_goals_ && profile && profile->avoidance_enabled &&
                    !world_.rigid_bodies.contains(actor) && !world_.navigation_obstacles.contains(actor)) {
                    if (ragdoll_locks_character(actor)) continue;
                    auto& route = crowd_routes_[actor];
                    const bool terrain = args.size() >= 6;
                    const auto deck = args.size()>9 ? resolve_entity(args[9]) : EntityId{};
                    const double height = args.size()>8 ? argument_real(item,8,1.8) : 1.8;
                    if ((args.size()>9 && !deck) || !std::isfinite(height) || height<=0)
                        throw std::runtime_error("Invalid crowd agent height or goal platform");
                    if (route.status.target != target || route.status.follows_terrain != terrain ||
                        deck!=route.status.goal_platform || height!=route.status.agent_height) {
                        route.grid_revision = 0;
                        route.has_goal=false;
                        route.destination_floor=0;
                        if (!terrain) {route.attached=false;route.status.support_id=0;}
                    }
                    route.status.agent_height=height;
                    route.status.goal_platform=deck;
                    if (route.status.follows_terrain && !terrain)
                        terrain_characters_.erase(actor);
                    route.status.target = target;
                    route.requested = true;
                    route.speed = speed;
                    route.stop = stop;
                    route.repath = repath;
                    route.status.follows_terrain = terrain;
                    if (terrain) {
                        const auto previous = std::tuple{route.step_height, route.maximum_slope,
                                                         route.status.ground_offset};
                        route.step_height = argument_real(item, 5, .25);
                        route.maximum_slope = argument_real(item, 6, 45);
                        route.status.ground_offset = argument_real(item, 7, 0);
                        if (previous != std::tie(route.step_height, route.maximum_slope, route.status.ground_offset))
                            route.grid_revision = 0;
                        if (!(route.step_height >= 0 && route.step_height <= 5 &&
                              route.maximum_slope >= 0 && route.maximum_slope < 90 &&
                              std::isfinite(route.status.ground_offset)))
                            throw std::runtime_error("Invalid crowd step height, maximum slope or ground offset");
                    }
                } else {
                    navigate_actor_to_position(actor, world_.transforms.at(target).position,
                        speed, stop, repath, delta_seconds, args[1]);
                }
            } else if (item.operation == "ai.evaluate_environment_query" && !args.empty()) {
                const auto query = world_.environment_queries.find(args[0]);
                if (query == world_.environment_queries.end())
                    throw std::runtime_error("AI environment query not found: " + args[0]);
                const auto result = evaluate_environment_query(query->second);
                const std::string prefix = query->second.actor + ".";
                const auto previous = ai_environment_query_results_.find(args[0]);
                const bool changed = previous == ai_environment_query_results_.end() ||
                    previous->second.found != result.found ||
                    (result.found &&
                     (std::abs(previous->second.point.x - result.point.x) > 1.0e-6 ||
                      std::abs(previous->second.point.y - result.point.y) > 1.0e-6 ||
                      std::abs(previous->second.point.z - result.point.z) > 1.0e-6));
                world_.variables[prefix + "query_found"] = result.found ? 1.0 : 0.0;
                world_.variables[prefix + "query_score"] = result.score;
                world_.variables[prefix + "query_candidates"] = static_cast<double>(result.candidates);
                world_.variables[prefix + "query_passing"] = static_cast<double>(result.passing);
                if (result.found) {
                    world_.variables[prefix + "query_result_x"] = result.point.x;
                    world_.variables[prefix + "query_result_y"] = result.point.y;
                    world_.variables[prefix + "query_result_z"] = result.point.z;
                }
                if (changed) {
                    world_.variables[prefix + "query_revision"] += 1.0;
                    world_.events.push_back(
                        std::string(result.found ? "EnvironmentQuerySelected:" :
                                                   "EnvironmentQueryFailed:") +
                        query->second.actor + ":" + args[0]);
                }
                ai_environment_query_results_[args[0]] = result;
            } else if (item.operation == "ai.move_to_environment_query" && args.size() >= 4) {
                const auto query = world_.environment_queries.find(args[0]);
                if (query == world_.environment_queries.end())
                    throw std::runtime_error("AI environment query not found: " + args[0]);
                const auto selected = ai_environment_query_results_.find(args[0]);
                const auto actor = world_.find_entity(query->second.actor);
                const std::string prefix = query->second.actor + ".";
                if (selected == ai_environment_query_results_.end() || !selected->second.found) {
                    world_.variables[prefix + "query_move_active"] = 0.0;
                    world_.variables[prefix + "query_move_arrived"] = 0.0;
                    world_.variables[prefix + "query_move_failed"] = 1.0;
                    continue;
                }
                const auto move = navigate_actor_to_position(
                    actor, selected->second.point,
                    std::max(0.0, argument_real(item, 1, 3.2)),
                    std::max(0.0, argument_real(item, 2, 0.75)),
                    std::max(0.05, argument_real(item, 3, 0.75)),
                    delta_seconds, args[0]);
                world_.variables[prefix + "query_move_active"] =
                    move == NavigationMoveResult::moving ? 1.0 : 0.0;
                world_.variables[prefix + "query_move_arrived"] =
                    move == NavigationMoveResult::arrived ? 1.0 : 0.0;
                world_.variables[prefix + "query_move_failed"] =
                    move == NavigationMoveResult::failed ? 1.0 : 0.0;
            } else if (item.operation == "ai.evaluate_behavior" && !args.empty()) {
                const auto tree = world_.behavior_trees.find(args[0]);
                if (tree == world_.behavior_trees.end())
                    throw std::runtime_error("AI behavior tree not found: " + args[0]);
                const auto actor = resolve_entity(tree->second.actor);
                if (actor == 0U) throw std::runtime_error("AI behavior actor not found");
                const auto result = evaluate_behavior_tree(world_, tree->second);
                const std::string prefix = tree->second.actor + ".";
                world_.variables[prefix + "behavior_action"] = result.success ? result.action : 0.0;
                world_.variables[prefix + "behavior_score"] = result.score;
                world_.variables[prefix + "behavior_success"] = result.success ? 1.0 : 0.0;
                world_.variables[prefix + "behavior_nodes_visited"] = static_cast<double>(result.visited);
                auto& previous = ai_behavior_actions_[args[0]];
                if (std::abs(previous - world_.variables[prefix + "behavior_action"]) > 1.0e-9) {
                    previous = world_.variables[prefix + "behavior_action"];
                    world_.variables[prefix + "behavior_decision_revision"] += 1.0;
                    world_.events.push_back(
                        "BehaviorDecisionChanged:" + tree->second.actor + ":" + args[0] + ":" +
                        std::to_string(previous));
                }
            } else if (item.operation == "ai.patrol" && args.size() >= 8) {
                const auto actor = resolve_entity(args[0]);
                if (actor == 0U || !world_.transforms.contains(actor))
                    throw std::runtime_error("AI patrol actor not found: " + args[0]);
                std::vector<WorldVector3> points;
                for (std::size_t index = 5U; index + 2U < args.size(); index += 3U)
                    points.push_back({
                        argument_real(item, index, 0.0),
                        argument_real(item, index + 1U, world_.transforms.at(actor).position.y),
                        argument_real(item, index + 2U, 0.0),
                    });
                patrol_actor(
                    actor, points,
                    std::max(0.0, argument_real(item, 1, 2.0)),
                    std::max(0.05, argument_real(item, 2, 0.3)), 0.5,
                    std::max(0.0, argument_real(item, 3, 1.0)),
                    argument_real(item, 4, 1.0) > 0.5, delta_seconds);
            } else if (item.operation == "ai.guard_behavior" && args.size() >= 9) {
                const auto actor = resolve_entity(args[0]);
                const auto target = resolve_entity(args[1]);
                if (actor == 0U || target == 0U || !world_.transforms.contains(actor) ||
                    !world_.transforms.contains(target))
                    throw std::runtime_error("AI guard actor or target not found");
                const double speed = std::max(0.0, argument_real(item, 2, 2.0));
                const double stop_distance = std::max(0.05, argument_real(item, 3, 1.5));
                const double repath_distance = std::max(0.05, argument_real(item, 4, 0.75));
                const double patrol_wait = std::max(0.0, argument_real(item, 5, 1.0));
                std::vector<WorldVector3> points;
                for (std::size_t index = 6U; index + 2U < args.size(); index += 3U)
                    points.push_back({
                        argument_real(item, index, 0.0),
                        argument_real(item, index + 1U, world_.transforms.at(actor).position.y),
                        argument_real(item, index + 2U, 0.0),
                    });
                const std::string prefix = args[0] + ".";
                const bool visible = world_.variables[prefix + "target_visible"] > 0.5;
                const auto authored_action = world_.variables.find(prefix + "behavior_action");
                const int desired_action = authored_action == world_.variables.end()
                    ? 0 : static_cast<int>(std::llround(authored_action->second));
                if ((desired_action == 3) || (desired_action == 0 && visible)) {
                    ai_investigation_goals_.erase(actor);
                    world_.variables[prefix + "investigation_arrived"] = 0.0;
                    world_.variables[prefix + "behavior_state"] = 3.0;
                    navigate_actor_to_position(
                        actor, world_.transforms.at(target).position, speed,
                        stop_distance, repath_distance, delta_seconds, args[1]);
                    continue;
                }
                const auto last_x = world_.variables.find(prefix + "last_known_target_x");
                const auto last_y = world_.variables.find(prefix + "last_known_target_y");
                const auto last_z = world_.variables.find(prefix + "last_known_target_z");
                if (last_x != world_.variables.end() && last_y != world_.variables.end() &&
                    last_z != world_.variables.end()) {
                    const WorldVector3 perceived{last_x->second, last_y->second, last_z->second};
                    const auto previous = ai_investigation_goals_.find(actor);
                    if (previous == ai_investigation_goals_.end() ||
                        vector_length(subtract(previous->second, perceived)) > 0.05) {
                        ai_investigation_goals_[actor] = perceived;
                        world_.variables[prefix + "investigation_arrived"] = 0.0;
                        world_.events.push_back("InvestigationStarted:" + args[0]);
                    }
                }
                const auto investigation = ai_investigation_goals_.find(actor);
                if ((desired_action == 2 || desired_action == 0) &&
                    investigation != ai_investigation_goals_.end() &&
                    world_.variables[prefix + "investigation_arrived"] <= 0.5) {
                    world_.variables[prefix + "behavior_state"] = 2.0;
                    const auto result = navigate_actor_to_position(
                        actor, investigation->second, speed, stop_distance,
                        repath_distance, delta_seconds, "LastKnownTarget");
                    if (result == NavigationMoveResult::arrived) {
                        world_.variables[prefix + "investigation_arrived"] = 1.0;
                        world_.events.push_back("InvestigationCompleted:" + args[0]);
                    }
                    continue;
                }
                world_.variables[prefix + "behavior_state"] = 1.0;
                patrol_actor(
                    actor, points, speed, std::max(0.15, stop_distance * 0.25),
                    repath_distance, patrol_wait, true, delta_seconds);
            } else if (item.operation == "ai.chase" && args.size() >= 3) {
                const auto target = resolve_entity(args[0]);
                if (target == 0U || !world_.transforms.contains(target))
                    throw std::runtime_error("AI chase target not found: " + args[0]);
                const auto target_position = world_.transforms.at(target).position;
                const double speed = std::max(0.0, argument_real(item, 1, 2.4));
                const double stop_distance = std::max(0.0, argument_real(item, 2, 1.8));
                for (const auto& [entity, role] : world_.roles) {
                    if (role != "enemy" || !world_.transforms.contains(entity)) continue;
                    auto& enemy = world_.transforms.at(entity);
                    WorldVector3 delta = subtract(target_position, enemy.position);
                    delta.y = 0.0;
                    const double distance = vector_length(delta);
                    const WorldVector3 direction = distance > 1.0e-9 ? scale(delta, 1.0 / distance) : WorldVector3{};
                    enemy.rotation.y = static_cast<float>(std::atan2(direction.x, direction.z) * 57.29577951308232);
                    const WorldVector3 desired = distance > stop_distance ? scale(direction, speed) : WorldVector3{};
                    if (auto body = world_.rigid_bodies.find(entity); body != world_.rigid_bodies.end()) {
                        body->second.velocity.x = desired.x;
                        body->second.velocity.z = desired.z;
                        body->second.sleeping = false;
                    } else if (delta_seconds > 0.0F) {
                        enemy.position = add(enemy.position, scale(desired, delta_seconds));
                    }
                }
            } else if (item.operation == "camera.follow" && args.size() >= 8) {
                const auto camera_id = resolve_entity(args[0]);
                const auto target_id = resolve_entity(args[1]);
                if (camera_id == 0U || !world_.cameras.contains(camera_id) || !world_.transforms.contains(camera_id))
                    throw std::runtime_error("camera not found: " + args[0]);
                if (target_id == 0U || !world_.transforms.contains(target_id))
                    throw std::runtime_error("camera target not found: " + args[1]);
                auto& camera_transform = world_.transforms.at(camera_id);
                const auto& target = world_.transforms.at(target_id).position;
                const double offset_x=argument_real(item,2,0.0),offset_y=argument_real(item,3,3.0);
                const double offset_z=argument_real(item,4,-7.5),look_height=argument_real(item,5,1.0);
                const std::string_view mode = args.size() > 8 ? std::string_view(args[8]) : "orbit";
                if (mode == "first_person") {
                    // The focus point is in front of the lens. Probing from it
                    // back to the eye would push the player through closed doors.
                    const double range = argument_real(item, 6, 5.0);
                    if (range <= 0.0) throw std::runtime_error("Eye camera requires a positive look distance");
                    camera_transform.position = eye_position(item, target_id);
                    camera_transform.rotation = {static_cast<float>(camera_orbit_pitch_degrees_),
                                                 static_cast<float>(camera_orbit_yaw_degrees_), 0.0F};
                    world_.cameras.at(camera_id).look_at = add(camera_transform.position,
                        rotate_local_vector({0.0, look_height - offset_y, range}, camera_transform.rotation));
                    world_.variables[args[0] + ".camera_collision_blocked"] = 0.0;
                    world_.variables[args[0] + ".camera_collision_distance"] = range;
                    world_.variables[args[0] + ".camera_collision_entity"] = 0.0;
                } else {
                    const bool fixed = mode == "fixed";
                    if (!fixed && mode != "orbit") throw std::runtime_error("Unknown camera follow mode");
                    const double yaw = fixed ? 0.0 : planar_heading;
                    const double horizontal=std::hypot(offset_x,offset_z);
                    const double vertical=offset_y-look_height;
                    const double radius=std::hypot(horizontal,vertical);
                    const double pitch=std::clamp(std::atan2(vertical,horizontal)+
                        (fixed ? 0.0 : camera_orbit_pitch_degrees_*0.017453292519943295),-1.3089969389957472,1.3089969389957472);
                    const double horizontal_scale=horizontal>1.0e-9?radius*std::cos(pitch)/horizontal:0.0;
                    WorldVector3 desired{
                        target.x+(offset_x*std::cos(yaw)-offset_z*std::sin(yaw))*horizontal_scale,
                        target.y+look_height+radius*std::sin(pitch),
                        target.z+(offset_x*std::sin(yaw)+offset_z*std::cos(yaw))*horizontal_scale,
                    };
                    const WorldVector3 look_at{target.x,target.y+look_height,
                        target.z+argument_real(item,6,0.0)};
                    const WorldVector3 sight_line=subtract(desired,look_at);
                    const double sight_distance=vector_length(sight_line);
                    PhysicsRayHit camera_hit{};
                    const bool blocked=!fixed && sight_distance>1.0e-6 &&
                        raycast(look_at,sight_line,sight_distance,camera_hit,0xFFFFFFFFU,target_id,true);
                    world_.variables[args[0] + ".camera_collision_blocked"] = blocked ? 1.0 : 0.0;
                    world_.variables[args[0] + ".camera_collision_distance"] = blocked ? camera_hit.distance : sight_distance;
                    world_.variables[args[0] + ".camera_collision_entity"] = blocked ? static_cast<double>(camera_hit.entity) : 0.0;
                    if(blocked)desired=add(look_at,scale(sight_line,
                        std::max(0.0,camera_hit.distance-0.25)/sight_distance));
                    const double smoothing = std::max(0.0, argument_real(item, 7, 14.0));
                    const double weight = smoothing <= 0.0 ? 1.0 : 1.0 - std::exp(-smoothing * std::max(0.0F, delta_seconds));
                    camera_transform.position = blocked ? desired :
                        add(camera_transform.position, scale(subtract(desired, camera_transform.position), weight));
                    world_.cameras.at(camera_id).look_at = look_at;
                }
            } else if (item.operation == "movement.calculate_velocity" && args.size() >= 4) {
                WorldVector3 direction = linked_vector(args[0]);
                const double direction_length = std::sqrt(direction.x * direction.x + direction.y * direction.y);
                if (direction_length > 1.0) {
                    direction.x /= direction_length;
                    direction.y /= direction_length;
                }
                const double speed = argument_real(item, 1, 6.0);
                const double acceleration = std::max(0.0, argument_real(item, 2, 30.0));
                const auto id = resolve_entity(args[3]);
                if (id == 0U || !world_.rigid_bodies.contains(id))
                    throw std::runtime_error("rigid body not found: " + args[3]);
                const WorldVector3 current = world_.rigid_bodies.at(id).velocity;
                const WorldVector3 desired{direction.x * speed, 0.0, direction.y * speed};
                const double maximum_change = acceleration * std::max(0.0F, delta_seconds);
                const auto approach = [maximum_change](double value, double target) {
                    return value + std::clamp(target - value, -maximum_change, maximum_change);
                };
                store_vector(graph_value_key(item, "velocity"), {
                    approach(current.x, desired.x), approach(current.y, desired.y), approach(current.z, desired.z),
                });
            } else if (item.operation == "actor.set_velocity" && args.size() >= 2) {
                const auto id = resolve_entity(args[0]);
                if (id == 0U || !world_.rigid_bodies.contains(id))
                    throw std::runtime_error("rigid body not found: " + args[0]);
                auto& body = world_.rigid_bodies.at(id);
                body.velocity = linked_vector(args[1]);
                body.sleeping = false;
            } else if (item.operation == "time.accumulate" && !args.empty()) {
                world_.variables[args[0]] += delta_seconds;
            } else if (item.operation == "ui.set_text" && !args.empty()) {
                world_.hud_text = args[0];
            } else if (item.operation == "audio.play" && !args.empty()) {
                world_.events.push_back("Audio:" + args[0]);
            } else if (item.operation == "presentation.event_fx" && args.size() >= 9) {
                if (!world_.fractures.pieces.empty()) fracture::emit_events(world_, impact_events_);
                const std::size_t scan_limit = world_.events.size();
                auto& cursor = presentation_event_cursors_[item.node_id];
                cursor = std::min(cursor, scan_limit);
                const WorldVector3 tint{argument_real(item,4,1.),argument_real(item,5,1.),argument_real(item,6,1.)};
                const auto target = world_.find_entity(args[3]);
                for (std::size_t index = cursor; index < scan_limit; ++index) {
                    if (!world_.events[index].starts_with(args[0]) ||
                        world_.events[index].starts_with("EffectSpawned:") ||
                        world_.events[index].starts_with("EffectRejected:") ||
                        (world_.events[index].starts_with("Audio:") && !args[1].empty())) continue;
                    // Copy before publishing any receipts, which can reallocate the event vector.
                    FxEvent event;
                    if (const auto found = impact_events_.find(index); found != impact_events_.end()) {
                        event = found->second;
                    } else {
                        event.id = world_.events[index];
                        event.target = args[3];
                        if (world_.transforms.contains(target)) {
                            event.point = world_.transforms.at(target).position;
                        } else if (!args[3].empty()) {
                            world_.events.push_back("EffectRejected:missing_target:" + args[3]);
                            ++world_.fx_stats.rejected;
                            continue;
                        }
                    }
                    if (!args[1].empty()) world_.events.push_back("Audio:" + args[1]);
                    if (fx_.trigger(world_, args[2], event, tint, argument_real(item,7,0.42), argument_real(item,8,0.18))) {
                        world_.events.push_back("EffectSpawned:" + args[2] + ":" + event.id);
                    } else {
                        world_.events.push_back("EffectRejected:" + args[2] + ":" + event.id);
                    }
                }
                cursor = scan_limit;
            } else if (item.operation == "save.write") {
                world_.events.push_back("SaveRequested");
            } else if(item.operation=="animation.play"&&!args.empty()){
                auto& motion = playback_target(args, 2, args[0]);
                motion.locomotion_entity_=0U;motion.directional_blend_animation_id_.clear();motion.directional_blend_weight_=0.0;motion.directional_blend_target_animation_id_.clear();motion.directional_blend_target_weight_=0.0;
                if(!world_.animation_clips.contains(args[0]))throw std::runtime_error("animation clip not found: "+args[0]);
                if(motion.active_animation_id_!=args[0]){motion.previous_animation_id_=motion.active_animation_id_;motion.previous_animation_time_seconds_=motion.animation_time_seconds_;motion.animation_blend_duration_seconds_=0.12;motion.animation_blend_elapsed_seconds_=0.0;motion.animation_time_seconds_=0.0;}motion.active_animation_id_=args[0];motion.animation_playing_=true;
                if(args.size()>=2&&args[1]=="restart"){
                    motion.animation_time_seconds_=0.0;
                    motion.morph_animation_time_seconds_=0.0;
                }
            } else if(item.operation=="animation.locomotion"&&args.size()>=8){
                const auto id=resolve_entity(args[0]);
                // A ground locomotion graph runs every tick. It must not
                // replace the get-up clip while physical animation owns it.
                if (ragdoll_locks_character(id)) continue;
                auto& motion = motion_for_actor(id, args[1]);
                motion.idle_clip_ = args[1];
                motion.locomotion_entity_=id;
                if(id==0U||!world_.rigid_bodies.contains(id)||!world_.transforms.contains(id))
                    throw std::runtime_error("locomotion character not found: "+args[0]);
                const bool grounded=character_has_ground_support(id,0.14);
                const auto& velocity=world_.rigid_bodies.at(id).velocity;
                const double planar_speed=std::sqrt(velocity.x*velocity.x+velocity.z*velocity.z);
                const double gait_speed = distance_along_ground(id, velocity.x, velocity.z);
                const auto motion_intent=motion_intents_.find(id);
                const double requested_speed=motion_intent==motion_intents_.end()?0.0:
                    std::hypot(motion_intent->second.velocity_x,motion_intent->second.velocity_z);
                auto& locomotion_grace=character_locomotion_grace_seconds_[id];
                if(requested_speed>0.05)locomotion_grace=0.14;
                else locomotion_grace=std::max(0.0,locomotion_grace-static_cast<double>(delta_seconds));
                auto& locomotion_moving=character_locomotion_moving_[id];
                if(requested_speed>0.05||planar_speed>0.18||locomotion_grace>0.0)locomotion_moving=true;
                else if(planar_speed<0.08)locomotion_moving=false;
                const double motion_yaw=planar_heading;
                const double motion_cosine=std::cos(motion_yaw),motion_sine=std::sin(motion_yaw);
                const bool face_travel = args.size() >= 47U && args[46] == "face_travel";
                const double local_velocity_x=face_travel?0.0:velocity.x*motion_cosine+velocity.z*motion_sine;
                const double local_velocity_z=face_travel?planar_speed:-velocity.x*motion_sine+velocity.z*motion_cosine;
                const bool was_grounded=character_was_grounded_.contains(id)?character_was_grounded_.at(id):grounded;
                const bool directional=args.size()>=16;
                const std::size_t run_index=directional?10U:3U,jump_index=directional?11U:4U,land_index=directional?12U:5U;
                const std::size_t run_threshold_index=directional?14U:7U;
                auto& melee_seconds=character_melee_seconds_[id];
                melee_seconds=std::max(0.0,melee_seconds-static_cast<double>(delta_seconds));
                if(directional&&args.size()>=32U&&melee_pressed_&&!melee_was_pressed_&&grounded&&character_effective_stance_[id]==0){
                    const auto attack=world_.animation_clips.find(args[31]);
                    melee_seconds=attack==world_.animation_clips.end()?0.45:
                        std::max(0.05,(attack->second.end_frame-attack->second.start_frame)/std::max(1.0e-6,attack->second.frame_rate));
                    world_.events.push_back("CharacterMelee:"+args[0]);
                }
                auto& landing_grace_seconds=character_landing_grace_seconds_[id];
                if(!was_grounded&&grounded&&landing_grace_seconds<=0.0&&character_jump_start_seconds_[id]<=0.0){
                    const auto land=world_.animation_clips.find(args[land_index]);
                    const double authored_land_seconds=land==world_.animation_clips.end()?0.13:
                        (land->second.end_frame-land->second.start_frame)/std::max(1.0e-6,land->second.frame_rate);
                    // Landing is a response pose, not a movement lock. Long
                    // authored clips previously left the capsule running while
                    // the feet stayed in the landing pose for several seconds.
                    character_land_seconds_[id]=std::clamp(authored_land_seconds,0.07,0.22);
                    landing_grace_seconds=0.18;
                }
                auto& landing_seconds=character_land_seconds_[id];landing_seconds=std::max(0.0,landing_seconds-static_cast<double>(delta_seconds));
                if(grounded&&requested_speed>0.05&&landing_seconds>0.08)
                    landing_seconds=0.08;
                landing_grace_seconds=std::max(0.0,landing_grace_seconds-static_cast<double>(delta_seconds));
                auto& jump_start_seconds=character_jump_start_seconds_[id];
                jump_start_seconds=std::max(0.0,jump_start_seconds-static_cast<double>(delta_seconds));
                const auto directional_stance_clip=[&](std::size_t forward_index,std::size_t directional_start){
                    constexpr double pi=3.14159265358979323846;
                    int sector=static_cast<int>(std::lround(std::atan2(local_velocity_x,local_velocity_z)*180.0/pi/45.0));
                    if(sector>4)sector-=8;if(sector<-4)sector+=8;
                    return sector==0?forward_index:
                        sector==1?directional_start:sector==2?directional_start+1U:
                        sector==3?directional_start+2U:(sector==4||sector==-4)?directional_start+3U:
                        sector==-3?directional_start+4U:sector==-2?directional_start+5U:directional_start+6U;
                };
                std::string desired;
                if(melee_seconds>0.0&&directional&&args.size()>=32U)desired=args[31];
                else if(jump_start_seconds>0.0&&directional&&args.size()>=21U)desired=args[20];
                else if(landing_seconds>0.0)desired=args[land_index];
                else if(landing_grace_seconds<=0.0&&(!grounded||velocity.y>0.5))
                    desired=(directional&&args.size()>=22U&&velocity.y<0.0&&!args[21].empty())?args[21]:args[jump_index];
                else if(directional&&args.size()>=20&&character_effective_stance_[id]==2)
                    desired=args[locomotion_moving?(args.size()>=46U?directional_stance_clip(19U,39U):19U):18U];
                else if(directional&&args.size()>=20&&character_effective_stance_[id]==1)
                    desired=args[locomotion_moving?(args.size()>=46U?directional_stance_clip(17U,32U):17U):16U];
                else if(directional&&args.size()>=31U&&locomotion_moving&&
                        gait_speed>=argument_real(item,30U,6.25)&&local_velocity_z>0.0&&
                        std::abs(local_velocity_x)<=std::abs(local_velocity_z)*0.5)
                    desired=args[29U];
                else if(locomotion_moving&&((sprint_pressed_&&sprint_allowed_)||gait_speed>=argument_real(item,run_threshold_index,3.4))){
                    desired=args[run_index];
                    if(directional&&args.size()>=29U){
                        const int sector=static_cast<int>(std::lround(std::atan2(local_velocity_x,local_velocity_z)*180.0/3.14159265358979323846/45.0));
                        const std::size_t index=sector==0?10U:sector==1?22U:sector==2?23U:sector==3?24U:(sector==4||sector==-4)?25U:sector==-3?26U:sector==-2?27U:28U;
                        desired=args[index];
                    }
                }
                else if(locomotion_moving){
                    if(!directional)desired=args[2];
                    else{constexpr double pi=3.14159265358979323846;const double angle=std::atan2(local_velocity_x,local_velocity_z)*180.0/pi;int sector=static_cast<int>(std::lround(angle/45.0));if(sector>4)sector-=8;if(sector<-4)sector+=8;const std::size_t directional_index=sector==0?2U:sector==1?3U:sector==2?4U:sector==3?5U:(sector==4||sector==-4)?6U:sector==-3?7U:sector==-2?8U:9U;desired=args[directional_index];}
                }else desired=args[1];
                const MotionFrame* selected_motion_frame=nullptr;
                if(!motion_frames_.empty()&&melee_seconds<=0.0){
                    const std::string family=(jump_start_seconds>0.0&&directional&&args.size()>=21U)?"start":
                        landing_seconds>0.0?"land":
                        (landing_grace_seconds<=0.0&&(!grounded||velocity.y>0.5))?"air":
                        (directional&&args.size()>=20U&&character_effective_stance_[id]==2)?"crawl":
                        (directional&&args.size()>=20U&&character_effective_stance_[id]==1)?"crouch":"stand";
                    const MotionFrame* current=nullptr;
                    const auto active=world_.animation_clips.find(motion.active_animation_id_);
                    if(active!=world_.animation_clips.end()){
                        const std::size_t count=!active->second.pose_frames.empty()?active->second.pose_frames.size():
                            static_cast<std::size_t>(std::max(1.0,std::floor(active->second.end_frame-active->second.start_frame+1.0)));
                        const double elapsed_frames=std::max(0.0,std::floor(motion.animation_time_seconds_*active->second.frame_rate));
                        const std::size_t frame=active->second.looping?
                            static_cast<std::size_t>(std::fmod(elapsed_frames,static_cast<double>(count))):
                            static_cast<std::size_t>(std::min(elapsed_frames,static_cast<double>(count-1U)));
                        const auto clip_frames=motion_frame_index_by_clip_.find(motion.active_animation_id_);
                        if(clip_frames!=motion_frame_index_by_clip_.end()&&frame<clip_frames->second.size()){
                            const auto motion_index=clip_frames->second[frame];
                            if(motion_index!=std::numeric_limits<std::size_t>::max())current=&motion_frames_[motion_index];
                        }
                    }
                    double best_cost=std::numeric_limits<double>::infinity();
                    const auto intent=motion_intents_.find(id);
                    const auto predicted_velocity=[&](double horizon){
                        if(intent==motion_intents_.end())return std::pair{local_velocity_x,local_velocity_z};
                        const double limit=intent->second.acceleration*horizon;
                        return std::pair{
                            local_velocity_x+std::clamp(intent->second.velocity_x-local_velocity_x,-limit,limit),
                            local_velocity_z+std::clamp(intent->second.velocity_z-local_velocity_z,-limit,limit),
                        };
                    };
                    const auto near_velocity=predicted_velocity(0.2);
                    const auto far_velocity=predicted_velocity(0.4);
                    const auto family_frames=motion_frame_indices_by_family_.find(family);
                    if(family_frames!=motion_frame_indices_by_family_.end())for(const std::size_t candidate_index:family_frames->second){
                        const auto& candidate=motion_frames_[candidate_index];
                        const auto candidate_clip=world_.animation_clips.find(candidate.clip_id);
                        if(candidate_clip==world_.animation_clips.end() || candidate_clip->second.skeleton_id != motion.rig_id_) continue;
                        if(family=="stand"||family=="crouch"||family=="crawl"){
                            const bool moving=locomotion_moving;
                            if(moving!=(candidate_clip->second.reference_speed>0.0))continue;
                            const bool has_directional_family=family=="stand"||
                                (args.size()>=46U&&(family=="crouch"||family=="crawl"));
                            if(has_directional_family&&moving&&directional&&std::hypot(near_velocity.first,near_velocity.second)>1.0e-5){
                                const double requested_heading=std::atan2(near_velocity.first,near_velocity.second)*
                                    180.0/3.14159265358979323846;
                                const double heading_error=std::abs(std::remainder(
                                    candidate_clip->second.direction_degrees-requested_heading,360.0));
                                // Pose matching may pick a nearby phase, but it must
                                // never exchange a strafe or diagonal for a clip in
                                // a different movement sector merely because that
                                // clip's nominal speed is closer.
                                if(heading_error>30.0)continue;
                            }
                        }
                        const double near_dx=near_velocity.first-candidate.velocity_x;
                        const double near_dz=near_velocity.second-candidate.velocity_z;
                        const double far_dx=far_velocity.first-candidate.velocity_x;
                        const double far_dz=far_velocity.second-candidate.velocity_z;
                        double cost=0.4*(near_dx*near_dx+near_dz*near_dz)+
                            0.6*(far_dx*far_dx+far_dz*far_dz);
                        // Pose and continuity penalties are nonnegative; the same-clip
                        // bonus is the only possible reduction from velocity cost.
                        const bool same_clip=current&&candidate.clip_id==motion.active_animation_id_;
                        if(cost-(same_clip?0.06:0.0)>=best_cost)continue;
                        if(current){
                            const double height=current->pelvis_height-candidate.pelvis_height;
                            cost+=2.0*height*height;
                            for(std::size_t joint=0;joint<4;++joint){
                                const auto difference=subtract(current->joints[joint],candidate.joints[joint]);
                                cost+=dot(difference,difference);
                            }
                            if(same_clip){
                                cost-=0.06;
                                const auto clip=world_.animation_clips.find(candidate.clip_id);
                                const std::size_t count=!clip->second.pose_frames.empty()?clip->second.pose_frames.size():
                                    static_cast<std::size_t>(std::max(1.0,std::floor(clip->second.end_frame-clip->second.start_frame+1.0)));
                                const std::size_t predicted=clip->second.looping?
                                    (current->frame+1U)%count:std::min(current->frame+1U,count-1U);
                                const std::size_t distance=candidate.frame>predicted?candidate.frame-predicted:predicted-candidate.frame;
                                cost+=static_cast<double>(clip->second.looping?std::min(distance,count-distance):distance)*0.005;
                            }
                        }
                        if(cost<best_cost){best_cost=cost;selected_motion_frame=&candidate;}
                    }
                    ++motion_match_searches_;
                    if(selected_motion_frame)desired=selected_motion_frame->clip_id;
                }
                motion.directional_blend_target_animation_id_.clear();
                motion.directional_blend_target_weight_=0.0;
                const bool cardinal_blend_ready=directional&&locomotion_moving&&grounded&&
                    melee_seconds<=0.0&&jump_start_seconds<=0.0&&landing_seconds<=0.0&&
                    !(args.size()>=31U&&desired==args[29U])&&
                    (character_effective_stance_[id]==0?args.size()>=29U:args.size()>=46U);
                if(cardinal_blend_ready){
                    std::size_t forward=2U,right=4U,back=6U,left=8U;
                    if(character_effective_stance_[id]==2){forward=19U;right=40U;back=42U;left=44U;}
                    else if(character_effective_stance_[id]==1){forward=17U;right=33U;back=35U;left=37U;}
                    else if((sprint_pressed_&&sprint_allowed_)||gait_speed>=argument_real(item,run_threshold_index,3.4)){
                        forward=10U;right=23U;back=25U;left=27U;
                    }
                    // Drive the blend from the requested input, not the
                    // post-collision rigid-body velocity. Tiny solver changes
                    // around a 45-degree keyboard diagonal otherwise make the
                    // primary clip flip every few frames.
                    // Releasing the controls leaves a zero intent during braking.
                    // Use residual travel in character space until the actor stops.
                    const bool steering=requested_speed>1.0e-5;
                    const double blend_x=steering?motion_intent->second.velocity_x:local_velocity_x;
                    const double blend_z=steering?motion_intent->second.velocity_z:local_velocity_z;
                    const double horizontal=std::abs(blend_x),vertical=std::abs(blend_z);
                    const std::size_t horizontal_clip=blend_x>=0.0?right:left;
                    const std::size_t vertical_clip=blend_z>=0.0?forward:back;
                    // Forward/back is the stable phase master whenever that
                    // input exists. The lateral pose can reach weight 1.0
                    // without swapping clocks at the 50/50 boundary.
                    const std::size_t primary=horizontal>1.0e-5&&vertical<=1.0e-5?horizontal_clip:vertical_clip;
                    desired=args[primary];
                    if(horizontal>1.0e-5&&vertical>1.0e-5){
                        constexpr double half_pi=1.57079632679489661923;
                        motion.directional_blend_target_animation_id_=args[horizontal_clip];
                        motion.directional_blend_target_weight_=std::atan2(horizontal,vertical)/half_pi;
                        // This continuous cardinal blend replaces the authored
                        // diagonal, so its search frame is not phase-compatible.
                        selected_motion_frame=nullptr;
                    }else if(!selected_motion_frame||selected_motion_frame->clip_id!=desired){
                        selected_motion_frame=nullptr;
                    }
                }
                if(!motion.directional_blend_target_animation_id_.empty()){
                    if(motion.directional_blend_animation_id_.empty()||
                       motion.directional_blend_animation_id_==motion.directional_blend_target_animation_id_||
                       motion.directional_blend_weight_<=0.02){
                        motion.directional_blend_animation_id_=motion.directional_blend_target_animation_id_;
                    }else{
                        // Fade the old lateral channel before switching sides.
                        motion.directional_blend_target_weight_=0.0;
                    }
                }
                character_was_grounded_[id]=grounded;
                if(!world_.animation_clips.contains(desired))throw std::runtime_error("locomotion clip not found: "+desired);
                const auto& next_clip=world_.animation_clips.at(desired);
                if (next_clip.skeleton_id != motion.rig_id_)
                    throw std::runtime_error("incompatible locomotion clip for " + args[0] + ": " + desired);
                double next_time=selected_motion_frame&&selected_motion_frame->family!="start"&&selected_motion_frame->family!="land"?static_cast<double>(selected_motion_frame->frame)/std::max(1.0e-6,next_clip.frame_rate):0.0;
                if(motion.active_animation_id_!=desired){
                    motion.previous_locomotion_heading_degrees_=motion.locomotion_heading_degrees_;
                    const auto old=world_.animation_clips.find(motion.active_animation_id_);
                    if(!selected_motion_frame&&old!=world_.animation_clips.end()&&old->second.reference_speed>0.0&&next_clip.reference_speed>0.0){
                        const double old_duration=(old->second.end_frame-old->second.start_frame)/old->second.frame_rate;
                        const double next_duration=(next_clip.end_frame-next_clip.start_frame)/next_clip.frame_rate;
                        if(old_duration>0.0&&next_duration>0.0){
                            double phase=std::fmod(motion.animation_time_seconds_,old_duration)/old_duration;
                            if(terrain_characters_.contains(id)&&std::abs(old->second.stance_fraction-next_clip.stance_fraction)>1e-6){
                                const double offset=phase<old->second.stance_fraction?0.0:.5;
                                const double support=std::fmod(phase+offset,1.0);
                                const double mapped=support<old->second.stance_fraction?support/old->second.stance_fraction*next_clip.stance_fraction:
                                    next_clip.stance_fraction+(support-old->second.stance_fraction)/(1-old->second.stance_fraction)*(1-next_clip.stance_fraction);
                                phase=std::fmod(mapped-offset+1.0,1.0);
                            }
                            next_time=phase*next_duration;
                        }
                    }
                    if(terrain_characters_.contains(id)&&!selected_motion_frame&&old!=world_.animation_clips.end()&&old->second.reference_speed<=0.0&&next_clip.reference_speed>0.0)
                        next_time=(next_clip.end_frame-next_clip.start_frame)/next_clip.frame_rate*next_clip.stance_fraction*.5;
                    motion.previous_animation_id_=motion.active_animation_id_;motion.previous_animation_time_seconds_=motion.animation_time_seconds_;
                    motion.active_animation_id_=desired;motion.animation_time_seconds_=next_time;
                    motion.animation_blend_duration_seconds_=directional?std::max(0.0,argument_real(item,15,0.16)):0.12;
                    if(directional&&args.size()>=20U){
                        const bool entering_prone=desired==args[18]||desired==args[19];
                        const bool leaving_prone=motion.previous_animation_id_==args[18]||motion.previous_animation_id_==args[19];
                        if(entering_prone)motion.animation_blend_duration_seconds_=std::max(motion.animation_blend_duration_seconds_,0.38);
                        else if(leaving_prone)motion.animation_blend_duration_seconds_=std::max(motion.animation_blend_duration_seconds_,0.32);
                    }
                    if(!motion.locomotion_heading_joint_.empty()&&next_clip.reference_speed>0.0&&planar_speed>1.0e-6)
                        motion.animation_blend_duration_seconds_=std::max(motion.animation_blend_duration_seconds_,std::min(0.35,std::abs(std::remainder(static_cast<double>(world_.transforms.at(id).rotation.y)-motion.locomotion_heading_degrees_,360.0))/540.0));
                    if(jump_start_seconds>0.0)motion.animation_blend_duration_seconds_=std::min(motion.animation_blend_duration_seconds_,0.10);
                    if(landing_seconds>0.0)motion.animation_blend_duration_seconds_=std::min(motion.animation_blend_duration_seconds_,0.12);
                    motion.animation_blend_elapsed_seconds_=0.0;motion.animation_playing_=true;
                }
                if(motion.locomotion_heading_joint_.empty()){
                    const auto fallback=world_.animation_clips.find(args[2]);
                    const AnimationClip* heading_clip=next_clip.reference_speed>0.0?&next_clip:(fallback!=world_.animation_clips.end()?&fallback->second:nullptr);
                    if(heading_clip&&heading_clip->reference_speed>0.0){
                        std::vector<std::string> candidates;
                        for(const auto& curve:heading_clip->curves)
                            if(normalized_attribute(curve.attribute)=="rotatey"&&!curve.keys.empty()&&
                               std::all_of(curve.keys.begin(),curve.keys.end(),[&](const auto& key){return std::abs(key.value-heading_clip->direction_degrees)<1.0e-6;}))
                                candidates.push_back(curve.joint_id);
                        if(candidates.size()==1U){
                            motion.locomotion_heading_joint_=candidates.front();
                            const auto authored=character_base_yaw_degrees_.find(id);
                            motion.locomotion_heading_degrees_=authored!=character_base_yaw_degrees_.end()?authored->second:world_.transforms.at(id).rotation.y;
                            motion.previous_locomotion_heading_degrees_=motion.locomotion_heading_degrees_;
                        }
                    }
                }
                if(next_clip.reference_speed>0.0&&!motion.locomotion_heading_joint_.empty()&&planar_speed>1.0e-6)
                    motion.locomotion_heading_degrees_=world_.transforms.at(id).rotation.y;
                const double reference_speed = blended_gait_speed(motion, next_clip);
                motion.animation_playback_speed_ = reference_speed > 0.0
                    ? std::clamp(gait_speed / reference_speed, 0.05, 4.5) : 1.0;
            } else if(item.operation=="animation.stop"){
                auto& motion = playback_target(args, 0, {});
                motion.animation_playing_=false;motion.directional_blend_animation_id_.clear();motion.directional_blend_weight_=0.0;motion.directional_blend_target_animation_id_.clear();motion.directional_blend_target_weight_=0.0;
            } else if(item.operation=="animation.set_speed"&&!args.empty()){
                auto& motion = playback_target(args, 1, {});
                motion.locomotion_entity_=0U;
                motion.animation_playback_speed_=std::clamp(argument_real(item,0,1.0),-8.0,8.0);
            } else if((item.operation=="facial.set_control"&&args.size()>=3)||
                      (item.operation=="facial.look_at"&&args.size()>=12)){
                const auto facial_operation_started=Clock::now();
                const std::string rig_id=args[0];
                const auto rig_control=std::find_if(world_.facial_controls.begin(),world_.facial_controls.end(),[&](const FacialControl& value){return value.rig_id==rig_id;});
                if(rig_control==world_.facial_controls.end())throw std::runtime_error("facial rig not found: "+rig_id);
                const std::string deformer_id=rig_control->deformer_id;
                const std::size_t actor_slot=item.operation=="facial.set_control"?3U:12U;
                auto* pose=actor_face(args.size()>actor_slot?args[actor_slot]:std::string{});
                // Stage the whole gaze solve. Missing directions must not clear
                // the previous eye pose or leave one eye updated on failure.
                std::vector<double> inputs;
                if(pose)inputs=pose->controls;
                else{
                    inputs.reserve(world_.facial_controls.size());
                    for(const auto& control:world_.facial_controls)inputs.push_back(control.value);
                }
                if(item.operation=="facial.set_control"){
                    const auto control=std::find_if(world_.facial_controls.begin(),world_.facial_controls.end(),[&](const FacialControl& value){return value.rig_id==rig_id&&value.id==args[1];});
                    if(control==world_.facial_controls.end())throw std::runtime_error("facial control not found: "+rig_id+"/"+args[1]);
                    const double amount=argument_real(item,2);
                    if(!std::isfinite(amount))throw std::runtime_error("facial control must be finite");
                    inputs.at(control-world_.facial_controls.begin())=std::clamp(amount,control->minimum,control->maximum);
                }else{
                    const WorldVector3 left{argument_real(item,1),argument_real(item,2),argument_real(item,3)};
                    const WorldVector3 right{argument_real(item,4),argument_real(item,5),argument_real(item,6)};
                    const WorldVector3 target{argument_real(item,7),argument_real(item,8),argument_real(item,9)};
                    const double maximum_yaw=argument_real(item,10,38.0);
                    const double maximum_pitch=argument_real(item,11,28.0);
                    if(!std::isfinite(maximum_yaw)||!std::isfinite(maximum_pitch)||maximum_yaw<=0.0||maximum_pitch<=0.0)
                        throw std::runtime_error("facial look-at limits must be finite and greater than zero");
                    const double eye_dx=left.x-right.x,eye_dy=left.y-right.y,eye_dz=left.z-right.z;
                    if(eye_dx*eye_dx+eye_dy*eye_dy+eye_dz*eye_dz<=1.0e-12)
                        throw std::runtime_error("facial look-at eye positions must be distinct");
                    auto set_control=[&](const std::string& id,double value){
                        const auto found=std::find_if(world_.facial_controls.begin(),world_.facial_controls.end(),[&](const FacialControl& row){return row.rig_id==rig_id&&row.id==id;});
                        if(found==world_.facial_controls.end())return false;
                        inputs.at(found-world_.facial_controls.begin())=std::clamp(value,found->minimum,found->maximum);
                        return true;
                    };
                    for(const char* side:{"L","R"})for(const char* direction:{"in","out","up","down"})
                        set_control(std::string("eye_look_")+direction+"_"+side,0.0);
                    int directional_controls=0;
                    const auto solve_eye=[&](const WorldVector3& origin,bool is_left,const char* suffix){
                        const double dx=target.x-origin.x,dy=target.y-origin.y,dz=target.z-origin.z;
                        const double horizontal=std::max(1.0e-9,std::hypot(dx,dz));
                        const double yaw=std::clamp(std::atan2(dx,dz)*180.0/3.14159265358979323846,-maximum_yaw,maximum_yaw);
                        const double pitch=std::clamp(std::atan2(dy,horizontal)*180.0/3.14159265358979323846,-maximum_pitch,maximum_pitch);
                        const double yaw_amount=std::min(1.0,std::abs(yaw)/maximum_yaw);
                        const double pitch_amount=std::min(1.0,std::abs(pitch)/maximum_pitch);
                        const std::string horizontal_id=std::string("eye_look_")+((is_left?(yaw>=0.0):(yaw<0.0))?"in":"out")+suffix;
                        const std::string vertical_id=std::string("eye_look_")+(pitch>=0.0?"up":"down")+suffix;
                        directional_controls+=set_control(horizontal_id,yaw_amount)?1:0;
                        directional_controls+=set_control(vertical_id,pitch_amount)?1:0;
                        set_control(std::string("upper_lid_raise")+suffix,std::max(0.0,pitch/maximum_pitch)*0.45);
                        set_control(std::string("blink")+suffix,std::clamp(-pitch/maximum_pitch*0.22,0.0,0.35));
                    };
                    solve_eye(left,true,"_L");solve_eye(right,false,"_R");
                    if(directional_controls<4)throw std::runtime_error("facial look-at rig is missing required directional eye controls: "+rig_id);
                }
                auto resolved=resolved_facial_control_values(world_.facial_controls,&inputs);
                const auto output_weight=[&](std::size_t i)->double&{
                    return pose?pose->weights.at(i):world_.morph_targets[i].weight;
                };
                for(std::size_t i=0;i<world_.morph_targets.size();++i)
                    if(world_.morph_targets[i].deformer_id==deformer_id)output_weight(i)=0.0;
                for(const auto& source:world_.facial_controls){
                    if(source.rig_id!=rig_id)continue;
                    const double normalized=resolved.at(facial_control_key(source.rig_id,source.id));
                    for(const auto& output:source.outputs){
                        const double driven=std::clamp(normalized*output.scale,0.0,1.0);
                        for(std::size_t i=0;i<world_.morph_targets.size();++i){
                            const auto& target=world_.morph_targets[i];
                            if(target.deformer_id!=source.deformer_id || target.id!=output.target_id)continue;
                            auto& weight=output_weight(i);
                            if(output.combine=="replace")weight=driven;
                            else if(output.combine=="max")weight=std::max(weight,driven);
                            else weight=std::min(1.0,weight+driven);
                        }
                    }
                }
                apply_facial_materials(rig_id,pose,resolved);
                if(pose){
                    pose->controls=std::move(inputs);
                    pose->resolved=std::move(resolved);
                }else for(std::size_t i=0;i<inputs.size();++i)world_.facial_controls[i].value=inputs[i];
                if(item.operation=="facial.look_at"){
                    profile_.facial_gaze_ms=milliseconds(facial_operation_started,Clock::now());
                    ++profile_.facial_gaze_solves;
                }
            } else {
                throw std::runtime_error("unsupported operation: " + item.operation);
            }
            if (success_trace_enabled_)
                debug_trace_.push_back("OK " + item.node_id + " " + item.operation);
        } catch (const std::exception& exception) {
            std::ostringstream message;
            message << item.source_file << ':' << item.source_line << ":1: error: [TC1001] " << exception.what()
                    << " [node " << item.node_id << ']';
            debug_trace_.push_back(message.str());
        }
    }
    if (debug_trace_.size() > 2048) {
        debug_trace_.erase(debug_trace_.begin(), debug_trace_.begin() + 1024);
        debug_trace_start_index_ += 1024;
    }
}

bool build_skin_matrix_palette_from_values(const World& world,const std::string& skin_id,const std::vector<float>& values,std::vector<Matrix4>& palette,std::string& error){
    palette.clear();const auto skin_found=world.skin_bindings.find(skin_id);if(skin_found==world.skin_bindings.end()){error="Unknown skin binding: "+skin_id;return false;}const auto& skin=skin_found->second;
    const auto skeleton_found=world.skeletons.find(skin.skeleton_id);if(skeleton_found==world.skeletons.end()){error="Skin skeleton is unavailable: "+skin.skeleton_id;return false;}
    if(skin.joint_ids.size()>65535U){error="Skin palette exceeds the native joint limit.";return false;}
    if(values.size()<skin.joint_ids.size()*16U){error="Inverse-bind asset is truncated.";return false;}
    palette.reserve(skin.joint_ids.size());for(std::size_t index=0;index<skin.joint_ids.size();++index){Matrix4 inverse{};for(std::size_t component_index=0;component_index<16;++component_index){const float value=values[index*16+component_index];if(!std::isfinite(value)){error="Inverse-bind matrix contains a non-finite value: "+skin_id;palette.clear();return false;}inverse[component_index]=value;}const auto joint_index=skeleton_found->second.joint_indices.find(skin.joint_ids[index]);if(joint_index==skeleton_found->second.joint_indices.end()){error="Skin joint is unavailable: "+skin.joint_ids[index];palette.clear();return false;}const auto result=multiply_matrix(inverse,skeleton_found->second.joints[joint_index->second].world);if(std::any_of(result.begin(),result.end(),[](double value){return !std::isfinite(value);})){error="Skin palette contains a non-finite value: "+skin_id;palette.clear();return false;}palette.push_back(result);}error.clear();return true;
}

bool build_skin_matrix_palette(const World& world,const std::string& skin_id,std::vector<Matrix4>& palette,std::string& error){
    palette.clear();const auto skin_found=world.skin_bindings.find(skin_id);if(skin_found==world.skin_bindings.end()){error="Unknown skin binding: "+skin_id;return false;}const auto& skin=skin_found->second;
    const auto asset_found=world.assets.find(skin.inverse_bind_asset);if(asset_found==world.assets.end()){error="Inverse-bind asset is unavailable: "+skin.inverse_bind_asset;return false;}
    if(skin.joint_ids.size()>65535U){error="Skin palette exceeds the native joint limit.";return false;}
    const std::size_t float_count=skin.joint_ids.size()*16U;std::ifstream stream(asset_found->second.source,std::ios::binary|std::ios::ate);if(!stream){error="Could not open inverse-bind asset: "+path_utf8(asset_found->second.source);return false;}const auto byte_count=stream.tellg();if(byte_count<0||static_cast<std::uint64_t>(byte_count)<float_count*sizeof(float)){error="Inverse-bind asset is truncated.";return false;}stream.seekg(0);std::vector<float> values(float_count);stream.read(reinterpret_cast<char*>(values.data()),static_cast<std::streamsize>(float_count*sizeof(float)));if(!stream){error="Could not read inverse-bind matrices.";return false;}
    return build_skin_matrix_palette_from_values(world,skin_id,values,palette,error);
}

void Runtime::update_trigger_overlaps() {
    std::set<std::pair<EntityId, EntityId>> current;
    std::unordered_map<EntityId, std::size_t> counts;
    std::vector<EntityId> colliders;
    colliders.reserve(world_.colliders.size());
    for (const auto& [entity, collider] : world_.colliders) {
        if (!collider.water && world_.transforms.contains(entity) && world_.entity_active(entity))
            colliders.push_back(entity);
        if (collider.trigger) counts[entity] = 0U;
    }
    std::sort(colliders.begin(), colliders.end());
    for (const auto trigger_entity : colliders) {
        const auto& trigger = world_.colliders.at(trigger_entity);
        if (!trigger.trigger) continue;
        for (const auto other_entity : colliders) {
            if (other_entity == trigger_entity) continue;
            const auto& other = world_.colliders.at(other_entity);
            if (world_.belongs_to_character(other, other_entity, trigger_entity) ||
                world_.belongs_to_character(trigger, trigger_entity, other_entity)) continue;
            if ((trigger.mask & other.layer) == 0U || (other.mask & trigger.layer) == 0U)
                continue;
            if (!collider_manifold(
                    world_.transforms.at(trigger_entity), trigger,
                    world_.transforms.at(other_entity), other).hit)
                continue;
            current.emplace(trigger_entity, other_entity);
            ++counts[trigger_entity];
        }
    }
    const auto display_name = [this](EntityId entity) {
        const auto name = world_.name(entity);
        return name.empty() ? "Entity" + std::to_string(entity) : name;
    };
    // A fast body can enter and leave between overlap scans. Pair the two
    // events once, without keeping the sensor occupied on the next tick.
    std::set<std::pair<EntityId, EntityId>> crossings;
    const auto transient = [&](EntityId trigger, EntityId other) {
        const auto pair = std::pair{trigger, other};
        if (!counts.contains(trigger) || current.contains(pair) || trigger_overlaps_.contains(pair) ||
            !crossings.insert(pair).second) return;
        const auto name = display_name(trigger);
        const auto suffix = name + ":" + display_name(other);
        world_.variables[name + ".overlap_revision"] += 2.0;
        world_.events.push_back("TriggerBeginOverlap:" + suffix);
        world_.events.push_back("TriggerEndOverlap:" + suffix);
    };
    if (!counts.empty()) for (const auto& contact : physics_contacts_) {
        if (!contact.trigger) continue;
        transient(contact.first, contact.second);
        transient(contact.second, contact.first);
    }
    for (const auto& overlap : current) {
        if (trigger_overlaps_.contains(overlap)) continue;
        const auto trigger_name = display_name(overlap.first);
        world_.variables[trigger_name + ".overlap_revision"] += 1.0;
        world_.events.push_back(
            "TriggerBeginOverlap:" + trigger_name + ":" + display_name(overlap.second));
    }
    for (const auto& overlap : trigger_overlaps_) {
        if (current.contains(overlap)) continue;
        const auto trigger_name = display_name(overlap.first);
        world_.variables[trigger_name + ".overlap_revision"] += 1.0;
        world_.events.push_back(
            "TriggerEndOverlap:" + trigger_name + ":" + display_name(overlap.second));
    }
    for (const auto& [trigger, count] : counts) {
        const auto trigger_name = display_name(trigger);
        world_.variables[trigger_name + ".overlap_count"] = static_cast<double>(count);
        world_.variables[trigger_name + ".overlapping"] = count > 0U ? 1.0 : 0.0;
    }
    trigger_overlaps_ = std::move(current);
}

void Runtime::simulate(double delta_seconds) {
    const double fixed = std::max(1.0e-9, world_.simulation_settings.fixed_timestep_seconds);
    const int maximum_substeps = std::max(1, world_.simulation_settings.maximum_substeps);
    // A stalled editor frame must not turn into a handful of enormous physics
    // steps. Clamp catch-up time to the authored fixed-step budget; this trades
    // temporary slow motion for collision stability instead of tunnelling.
    const double bounded = std::clamp(delta_seconds, 0.0, fixed * maximum_substeps);
    const int steps = std::clamp(static_cast<int>(std::ceil(bounded / fixed)), 1,
                                 maximum_substeps);
    const double step = bounded / static_cast<double>(steps);
    broadphase_pairs_ = 0;
    collision_contacts_ = 0;
    profile_.physics_joint_ms = 0.0;
    profile_.physics_collision_ms = 0.0;
    profile_.physics_joint_iterations = 0;
    const auto job_stats = job_system_->stats();
    profile_.job_worker_count = job_stats.worker_count;
    profile_.job_tasks_submitted = job_stats.submitted;
    profile_.job_tasks_completed = job_stats.completed;
    profile_.job_peak_queued = job_stats.peak_queued;
    profile_.parallel_collider_count = 0;
    physics_contacts_.clear();
    physics_joint_diagnostics_.clear();
    // Authored dynamic bodies follow their owner until that actor falls.
    // Temporarily make them kinematic for all substeps so joints, gravity
    // and collisions cannot accumulate stale offsets between transitions.
    struct AnimatedBodies {
        World& world;
        std::vector<EntityId> ids;
        ~AnimatedBodies() {
            for (const auto id : ids) {
                if (auto body = world.rigid_bodies.find(id); body != world.rigid_bodies.end())
                    body->second.kinematic = false;
            }
        }
    } animated{world_, {}};
    for (const auto& binding : world_.physical_animation_bindings) {
        if (!binding.character_root) continue;
        const auto* state = ragdoll_diagnostic(binding.skeleton_id, binding.character_root);
        if (state && state->movement_locked && !state->procedural_get_up) continue;
        const auto body = world_.rigid_bodies.find(binding.body);
        if (body == world_.rigid_bodies.end() || !body->second.dynamic || body->second.kinematic) continue;
        if (animated.ids.empty()) animated.ids.reserve(world_.physical_animation_bindings.size());
        animated.ids.push_back(binding.body);
        body->second.kinematic = true;
    }
    if (water_active_) water_surfaces_.refresh_meshes(world_,nullptr,true);
    else if (!water_surfaces_.faces.empty()) water_surfaces_.clear();
    for (int index = 0; index < steps; ++index) simulate_step(step);
    if (water_active_ && step>0) emit_water_wakes();
}

void Runtime::solve_physics_joints(double step) {
    const int requested_iterations = std::clamp(world_.simulation_settings.joint_solver_iterations, 1, 64);
    const double inverse_step_squared = 1.0 / std::max(1.0e-12, step * step);
    struct JointSolveReference {
        PhysicsJoint* joint;
        Transform* first_transform;
        Transform* second_transform;
        Quaternion* first_orientation;
        Quaternion* second_orientation;
        RigidBody* first_body;
        RigidBody* second_body;
        bool first_dynamic;
        bool second_dynamic;
        double first_inverse_mass;
        double second_inverse_mass;
        double inverse_pivot_inertia;
    };
    std::vector<JointSolveReference> joints;
    joints.reserve(world_.physics_joints.size());
    std::unordered_map<EntityId, Quaternion> orientations;
    orientations.reserve(world_.physics_joints.size() * 2U);
    for (auto& [unused_joint_id, joint] : world_.physics_joints) {
        static_cast<void>(unused_joint_id);
        auto first_transform = world_.transforms.find(joint.first);
        auto second_transform = world_.transforms.find(joint.second);
        if (first_transform == world_.transforms.end() || second_transform == world_.transforms.end()) continue;
        auto first_body = world_.rigid_bodies.find(joint.first);
        auto second_body = world_.rigid_bodies.find(joint.second);
        RigidBody* first_body_pointer = first_body == world_.rigid_bodies.end() ? nullptr : &first_body->second;
        RigidBody* second_body_pointer = second_body == world_.rigid_bodies.end() ? nullptr : &second_body->second;
        const bool first_dynamic = first_body_pointer != nullptr && first_body_pointer->dynamic && !first_body_pointer->kinematic;
        const bool second_dynamic = second_body_pointer != nullptr && second_body_pointer->dynamic && !second_body_pointer->kinematic;
        // Generated character bodies pivot at the joint and place their
        // distal anchor one segment away. A transverse force at that anchor
        // needs a rotational response or the whole chain slides upright.
        double inverse_pivot_inertia = 0.0;
        if (first_dynamic && (joint.type == PhysicsJointType::cone_twist ||
                              joint.type == PhysicsJointType::hinge)) {
            const auto parent = world_.colliders.find(joint.first);
            const auto child = world_.colliders.find(joint.second);
            const auto binding = parent == world_.colliders.end() ? 0U : parent->second.physical_binding;
            if (binding && binding <= world_.physical_animation_bindings.size() &&
                child != world_.colliders.end()) {
                const auto& owner = world_.physical_animation_bindings[binding - 1];
                const double length_squared = dot(joint.first_anchor, joint.first_anchor);
                if (owner.body == joint.first && length_squared > 1.0e-8 &&
                    world_.belongs_to_character(child->second, joint.second, owner.character_root)) {
                    // Uniform segment about its proximal end, I = m L² / 3.
                    inverse_pivot_inertia = 3.0 / (std::max(1.0e-9, first_body_pointer->mass) * length_squared);
                }
            }
        }
        auto [first_orientation, first_inserted] = orientations.try_emplace(
            joint.first, euler_quaternion(first_transform->second.rotation));
        static_cast<void>(first_inserted);
        auto [second_orientation, second_inserted] = orientations.try_emplace(
            joint.second, euler_quaternion(second_transform->second.rotation));
        static_cast<void>(second_inserted);
        joints.push_back({
            &joint, &first_transform->second, &second_transform->second,
            &first_orientation->second, &second_orientation->second,
            first_body_pointer, second_body_pointer, first_dynamic, second_dynamic,
            first_dynamic ? 1.0 / std::max(1.0e-12, first_body_pointer->mass) : 0.0,
            second_dynamic ? 1.0 / std::max(1.0e-12, second_body_pointer->mass) : 0.0,
            inverse_pivot_inertia,
        });
    }
    // Preserve authored quality for ordinary scenes while bounding deterministic large-island work.
    constexpr std::size_t constraint_rows_per_substep = 5000U;
    const int workload_iterations = joints.empty() ? requested_iterations : std::max(
        5, static_cast<int>(constraint_rows_per_substep / joints.size()));
    const int iterations = std::min(requested_iterations, workload_iterations);
    profile_.physics_joint_iterations = std::max(profile_.physics_joint_iterations, iterations);
    std::unordered_map<EntityId, EntityId> island_parent;
    island_parent.reserve(joints.size() * 2U);
    for (const JointSolveReference& reference : joints) {
        const auto& joint = *reference.joint;
        if (!joint.enabled || joint.broken) continue;
        island_parent.emplace(joint.first, joint.first);
        island_parent.emplace(joint.second, joint.second);
    }
    const auto island_root = [&island_parent](EntityId entity) {
        EntityId root = entity;
        while (island_parent.contains(root) && island_parent.at(root) != root) root = island_parent.at(root);
        EntityId current = entity;
        while (island_parent.contains(current) && island_parent.at(current) != current) {
            const EntityId next = island_parent.at(current);
            island_parent[current] = root;
            current = next;
        }
        return root;
    };
    for (const JointSolveReference& reference : joints) {
        const auto& joint = *reference.joint;
        if (!joint.enabled || joint.broken) continue;
        const EntityId first_root = island_root(joint.first), second_root = island_root(joint.second);
        if (first_root != second_root) island_parent[std::max(first_root, second_root)] = std::min(first_root, second_root);
    }
    std::sort(joints.begin(), joints.end(), [&island_root](const JointSolveReference& first, const JointSolveReference& second) {
        const EntityId first_root = island_root(first.joint->first);
        const EntityId second_root = island_root(second.joint->first);
        return first_root != second_root ? first_root < second_root : first.joint->id < second.joint->id;
    });
    std::unordered_set<EntityId> island_roots;
    for (const auto& [entity, unused_parent] : island_parent) {
        static_cast<void>(unused_parent);
        island_roots.insert(island_root(entity));
    }
    solver_islands_ = island_roots.size();
    std::unordered_map<std::string, std::size_t> diagnostic_indices;
    diagnostic_indices.reserve(physics_joint_diagnostics_.size() + joints.size());
    for (std::size_t index = 0; index < physics_joint_diagnostics_.size(); ++index)
        diagnostic_indices.emplace(physics_joint_diagnostics_[index].joint_id, index);
    // Once the angular solve has oriented a free articulated tree, its
    // anchor equations determine every position up to a single translation.
    // Project the tree together so the mass ratio of a hand and a torso
    // cannot stretch their chain. Leave pinned, looped or mixed islands to
    // the general solver. The last iteration still measures residual error.
    const auto align_articulated_tree = [&](std::size_t begin, std::size_t end) {
        double strength = 1.0;
        for (auto i = begin; i < end; ++i) {
            const auto& ref = joints[i];
            if (!ref.second_dynamic || !ref.inverse_pivot_inertia ||
                !ref.joint->enabled || ref.joint->broken) return;
            strength = std::min(strength, ref.joint->stiffness);
        }
        if (strength <= 0.0) return;
        std::unordered_multimap<EntityId, const JointSolveReference*> children;
        std::unordered_set<EntityId> has_parent;
        for (auto i = begin; i < end; ++i) {
            const auto& link = joints[i];
            if (!has_parent.insert(link.joint->second).second) return;
            children.emplace(link.joint->first, &link);
        }
        struct Point { EntityId id; WorldVector3 offset; double mass; };
        std::vector<Point> points;
        points.reserve(end - begin + 1);
        for (auto i = begin; i < end; ++i) {
            const auto& link = joints[i];
            if (!has_parent.contains(link.joint->first)) {
                points.push_back({link.joint->first, {}, link.first_body->mass});
                break;
            }
        }
        double mass = 0.0;
        WorldVector3 translation{};
        for (std::size_t i = 0; i < points.size(); ++i) {
            const auto parent = points[i];
            const auto displacement = subtract(world_.transforms.at(parent.id).position, parent.offset);
            translation = add(translation, scale(displacement, parent.mass));
            mass += parent.mass;
            const auto [first, last] = children.equal_range(parent.id);
            for (auto it = first; it != last; ++it) {
                const auto& ref = *it->second;
                const auto a = rotate_quaternion_vector(ref.joint->first_anchor, *ref.first_orientation);
                const auto b = rotate_quaternion_vector(ref.joint->second_anchor, *ref.second_orientation);
                points.push_back({ref.joint->second, add(parent.offset, subtract(a, b)), ref.second_body->mass});
            }
        }
        if (points.size() != end - begin + 1 || mass <= 0.0) return;
        translation = scale(translation, 1.0 / mass);
        for (const auto& point : points) {
            auto& position = world_.transforms.at(point.id).position;
            const auto goal = add(translation, point.offset);
            position = add(position, scale(subtract(goal, position), strength));
        }
    };
    for (int iteration = 0; iteration < iterations; ++iteration) {
        if (iteration > 0 && iteration + 1 == iterations && !world_.physical_animation_bindings.empty()) {
            for (std::size_t first = 0; first < joints.size();) {
                const auto island = island_root(joints[first].joint->first);
                auto last = first + 1;
                while (last < joints.size() && island_root(joints[last].joint->first) == island) ++last;
                align_articulated_tree(first, last);
                first = last;
            }
        }
        for (JointSolveReference& reference : joints) {
            auto& joint = *reference.joint;
            const std::string& joint_id = joint.id;
            if (!joint.enabled || joint.broken) continue;
            RigidBody* first_body = reference.first_body;
            RigidBody* second_body = reference.second_body;
            const bool first_dynamic = reference.first_dynamic;
            const bool second_dynamic = reference.second_dynamic;
            const double first_inverse_mass = reference.first_inverse_mass;
            const double second_inverse_mass = reference.second_inverse_mass;
            const double inverse_mass_sum = first_inverse_mass + second_inverse_mass;
            if (inverse_mass_sum <= 0.0) continue;

            if (iteration == 0) {
                const WorldVector3 warm_linear = scale(joint.accumulated_linear_impulse, 0.8);
                const WorldVector3 warm_angular = scale(joint.accumulated_angular_impulse, 0.8);
                if (first_dynamic) {
                    first_body->velocity = add(first_body->velocity, scale(warm_linear, first_inverse_mass));
                    first_body->angular_velocity = subtract(first_body->angular_velocity, scale(warm_angular, first_inverse_mass));
                }
                if (second_dynamic) {
                    second_body->velocity = subtract(second_body->velocity, scale(warm_linear, second_inverse_mass));
                    second_body->angular_velocity = add(second_body->angular_velocity, scale(warm_angular, second_inverse_mass));
                }
            }

            auto& first_transform = *reference.first_transform;
            auto& second_transform = *reference.second_transform;
            const WorldVector3 first_anchor = add(first_transform.position, rotate_quaternion_vector(joint.first_anchor, *reference.first_orientation));
            const WorldVector3 second_anchor = add(second_transform.position, rotate_quaternion_vector(joint.second_anchor, *reference.second_orientation));
            const WorldVector3 joint_axis = normalize(rotate_quaternion_vector(joint.axis, *reference.first_orientation), {1.0, 0.0, 0.0});
            std::array<WorldVector3, 3> joint_basis{
                WorldVector3{1.0, 0.0, 0.0}, WorldVector3{0.0, 1.0, 0.0}, WorldVector3{0.0, 0.0, 1.0},
            };
            if (joint.type == PhysicsJointType::six_dof) {
                joint_basis = {
                    normalize(rotate_quaternion_vector({1.0, 0.0, 0.0}, *reference.first_orientation), {1.0, 0.0, 0.0}),
                    normalize(rotate_quaternion_vector({0.0, 1.0, 0.0}, *reference.first_orientation), {0.0, 1.0, 0.0}),
                    normalize(rotate_quaternion_vector({0.0, 0.0, 1.0}, *reference.first_orientation), {0.0, 0.0, 1.0}),
                };
            }
            const WorldVector3 anchor_delta = subtract(second_anchor, first_anchor);
            const double distance = vector_length(anchor_delta);
            WorldVector3 position_error{};
            if (joint.type == PhysicsJointType::distance || joint.type == PhysicsJointType::spring) {
                double target = joint.rest_distance;
                if (joint.limits_enabled) target = std::clamp(distance, std::min(joint.minimum_limit, joint.maximum_limit),
                                                               std::max(joint.minimum_limit, joint.maximum_limit));
                position_error = scale(normalize(anchor_delta, joint_axis), distance - target);
            } else if (joint.type == PhysicsJointType::slider) {
                const double along_axis = dot(anchor_delta, joint_axis);
                position_error = subtract(anchor_delta, scale(joint_axis, along_axis));
                if (joint.limits_enabled) {
                    const double limited = std::clamp(along_axis, std::min(joint.minimum_limit, joint.maximum_limit),
                                                       std::max(joint.minimum_limit, joint.maximum_limit));
                    position_error = add(position_error, scale(joint_axis, along_axis - limited));
                }
            } else if (joint.type == PhysicsJointType::six_dof && joint.extended_six_dof) {
                const double lower[3] = {joint.linear_lower_limit.x, joint.linear_lower_limit.y, joint.linear_lower_limit.z};
                const double upper[3] = {joint.linear_upper_limit.x, joint.linear_upper_limit.y, joint.linear_upper_limit.z};
                const double springs[3] = {joint.linear_spring_stiffness.x, joint.linear_spring_stiffness.y, joint.linear_spring_stiffness.z};
                for (int axis_index = 0; axis_index < 3; ++axis_index) {
                    const double value = dot(anchor_delta, joint_basis[axis_index]);
                    const double limited = std::clamp(value, lower[axis_index], upper[axis_index]);
                    const double spring_error = value * std::clamp(springs[axis_index] * step * step, 0.0, 1.0);
                    position_error = add(position_error, scale(joint_basis[axis_index], value - limited + spring_error));
                }
            } else {
                position_error = anchor_delta;
            }
            const double position_error_length = vector_length(position_error);
            const bool simple_angular_free =
                joint.type == PhysicsJointType::ball || joint.type == PhysicsJointType::distance ||
                joint.type == PhysicsJointType::spring;
            if (position_error_length <= 1.0e-6 && simple_angular_free && !joint.motor_enabled) {
                if (iteration + 1 == iterations) {
                    const PhysicsJointDiagnostic diagnostic{joint_id, first_anchor, second_anchor, 0.0, 0.0, false};
                    const auto existing = diagnostic_indices.find(joint_id);
                    if (existing == diagnostic_indices.end()) {
                        diagnostic_indices.emplace(joint_id, physics_joint_diagnostics_.size());
                        physics_joint_diagnostics_.push_back(diagnostic);
                    } else {
                        physics_joint_diagnostics_[existing->second] = diagnostic;
                    }
                }
                continue;
            }
            if (position_error_length > 1.0e-6 || joint.motor_enabled) {
                if (first_body != nullptr) { first_body->sleeping = false; first_body->sleep_timer = 0.0; }
                if (second_body != nullptr) { second_body->sleeping = false; second_body->sleep_timer = 0.0; }
            }

            double strength = joint.stiffness;
            if (joint.type == PhysicsJointType::spring) strength = std::clamp(joint.stiffness * step * 12.0, 0.0, 1.0);
            double effective_inverse_mass = inverse_mass_sum;
            if (reference.inverse_pivot_inertia > 0 && position_error_length > 1.0e-8 &&
                iteration < (iterations + 2) / 3) {
                const auto lever = subtract(first_anchor, first_transform.position);
                const auto axis = cross(lever, scale(position_error, 1.0 / position_error_length));
                effective_inverse_mass += dot(axis, axis) * reference.inverse_pivot_inertia;
                const double radians = strength * position_error_length * reference.inverse_pivot_inertia /
                                       effective_inverse_mass;
                // Bound a single projection when a hard impact separates the anchors.
                const double degrees = std::min(57.29577951308232 * radians,
                                                6.0 / std::max(1.0e-12, vector_length(axis)));
                *reference.first_orientation = normalized_quaternion(multiply_quaternion(
                    rotation_vector_quaternion(scale(axis, degrees)), *reference.first_orientation));
            }
            const WorldVector3 correction = scale(position_error, strength);
            if (first_dynamic) first_transform.position = add(first_transform.position, scale(correction, first_inverse_mass / effective_inverse_mass));
            if (second_dynamic) second_transform.position = subtract(second_transform.position, scale(correction, second_inverse_mass / effective_inverse_mass));

            const WorldVector3 direction = normalize(position_error, joint_axis);
            const WorldVector3 first_velocity = first_dynamic ? first_body->velocity : WorldVector3{};
            const WorldVector3 second_velocity = second_dynamic ? second_body->velocity : WorldVector3{};
            const double separating_speed = dot(subtract(second_velocity, first_velocity), direction);
            const double damping_impulse = separating_speed * joint.damping / inverse_mass_sum / static_cast<double>(iterations);
            if (first_dynamic) first_body->velocity = add(first_body->velocity, scale(direction, damping_impulse * first_inverse_mass));
            if (second_dynamic) second_body->velocity = subtract(second_body->velocity, scale(direction, damping_impulse * second_inverse_mass));
            if (iteration + 1 == iterations) joint.accumulated_linear_impulse = scale(direction, damping_impulse);
            if (joint.type == PhysicsJointType::six_dof && joint.extended_six_dof) {
                const double linear_damping[3] = {joint.linear_spring_damping.x, joint.linear_spring_damping.y, joint.linear_spring_damping.z};
                const double angular_damping[3] = {joint.angular_spring_damping.x, joint.angular_spring_damping.y, joint.angular_spring_damping.z};
                for (int axis_index = 0; axis_index < 3; ++axis_index) {
                    const double linear_speed = dot(subtract(second_velocity, first_velocity), joint_basis[axis_index]);
                    const double linear_impulse = linear_speed * std::clamp(linear_damping[axis_index] * step, 0.0, 1.0) /
                                                  inverse_mass_sum / static_cast<double>(iterations);
                    if (first_dynamic) first_body->velocity = add(first_body->velocity, scale(joint_basis[axis_index], linear_impulse * first_inverse_mass));
                    if (second_dynamic) second_body->velocity = subtract(second_body->velocity, scale(joint_basis[axis_index], linear_impulse * second_inverse_mass));
                    const WorldVector3 first_angular = first_dynamic ? first_body->angular_velocity : WorldVector3{};
                    const WorldVector3 second_angular = second_dynamic ? second_body->angular_velocity : WorldVector3{};
                    const double angular_speed = dot(subtract(second_angular, first_angular), joint_basis[axis_index]);
                    const double angular_impulse = angular_speed * std::clamp(angular_damping[axis_index] * step, 0.0, 1.0) /
                                                   inverse_mass_sum / static_cast<double>(iterations);
                    if (first_dynamic) first_body->angular_velocity = add(first_body->angular_velocity, scale(joint_basis[axis_index], angular_impulse * first_inverse_mass));
                    if (second_dynamic) second_body->angular_velocity = subtract(second_body->angular_velocity, scale(joint_basis[axis_index], angular_impulse * second_inverse_mass));
                }
            }

            WorldVector3 angular_error{};
            const bool angular_constrained =
                joint.type != PhysicsJointType::ball && joint.type != PhysicsJointType::distance &&
                joint.type != PhysicsJointType::spring;
            if (angular_constrained) {
            const Quaternion relative_orientation = normalized_quaternion(
                multiply_quaternion(conjugate_quaternion(*reference.first_orientation), *reference.second_orientation));
            const Quaternion rest_orientation{
                joint.rest_orientation[0], joint.rest_orientation[1], joint.rest_orientation[2], joint.rest_orientation[3]};
            const WorldVector3 relative_rotation = quaternion_rotation_error(relative_orientation, rest_orientation);
            if (joint.type == PhysicsJointType::six_dof && joint.extended_six_dof) {
                const double values[3] = {relative_rotation.x, relative_rotation.y, relative_rotation.z};
                const double lower[3] = {joint.angular_lower_limit.x, joint.angular_lower_limit.y, joint.angular_lower_limit.z};
                const double upper[3] = {joint.angular_upper_limit.x, joint.angular_upper_limit.y, joint.angular_upper_limit.z};
                const double springs[3] = {joint.angular_spring_stiffness.x, joint.angular_spring_stiffness.y, joint.angular_spring_stiffness.z};
                double errors[3]{};
                for (int axis_index = 0; axis_index < 3; ++axis_index) {
                    const double limited = std::clamp(values[axis_index], lower[axis_index], upper[axis_index]);
                    errors[axis_index] = values[axis_index] - limited +
                        values[axis_index] * std::clamp(springs[axis_index] * step * step, 0.0, 1.0);
                }
                angular_error = {errors[0], errors[1], errors[2]};
            } else if (joint.type == PhysicsJointType::fixed || joint.type == PhysicsJointType::six_dof || joint.type == PhysicsJointType::slider) {
                angular_error = relative_rotation;
            } else if (joint.type == PhysicsJointType::hinge) {
                const auto axis = reference.inverse_pivot_inertia > 0.0 ? normalize(joint.axis, joint_axis) : joint_axis;
                const double angle = dot(relative_rotation, axis);
                angular_error = subtract(relative_rotation, scale(axis, angle));
                if (joint.limits_enabled) {
                    const double limited = std::clamp(angle, std::min(joint.minimum_limit, joint.maximum_limit),
                                                       std::max(joint.minimum_limit, joint.maximum_limit));
                    angular_error = add(angular_error, scale(axis, angle - limited));
                }
            } else if (joint.type == PhysicsJointType::cone_twist && joint.limits_enabled) {
                const double angle = vector_length(relative_rotation);
                const double maximum = std::max(std::fabs(joint.minimum_limit), std::fabs(joint.maximum_limit));
                if (angle > maximum) angular_error = scale(normalize(relative_rotation, joint_axis), angle - maximum);
            }
            const double angular_amount = strength;
            const WorldVector3 angular_axis = normalize(angular_error, joint.axis);
            const auto projected_inverse_inertia = [&angular_axis](const RigidBody& body) {
                return angular_axis.x * angular_axis.x / std::max(1.0e-9, body.inertia_diagonal.x) +
                       angular_axis.y * angular_axis.y / std::max(1.0e-9, body.inertia_diagonal.y) +
                       angular_axis.z * angular_axis.z / std::max(1.0e-9, body.inertia_diagonal.z);
            };
            const double first_angular_weight = first_dynamic ? projected_inverse_inertia(*first_body) : 0.0;
            const double second_angular_weight = second_dynamic ? projected_inverse_inertia(*second_body) : 0.0;
            const double angular_weight_sum = first_angular_weight + second_angular_weight;
            if (angular_weight_sum > 0.0 && vector_length(angular_error) > 1.0e-9) {
                if (first_dynamic) *reference.first_orientation = normalized_quaternion(multiply_quaternion(
                    *reference.first_orientation, rotation_vector_quaternion(scale(angular_error, angular_amount * first_angular_weight / angular_weight_sum))));
                if (second_dynamic) {
                    // relative_rotation lives in the parent frame. Applying it
                    // in a child's rotated bind axes can amplify the error.
                    const auto correction_axis = reference.inverse_pivot_inertia > 0.0
                        ? rotate_quaternion_vector(angular_error, conjugate_quaternion(relative_orientation))
                        : angular_error;
                    *reference.second_orientation = normalized_quaternion(multiply_quaternion(
                        *reference.second_orientation, rotation_vector_quaternion(
                            scale(correction_axis, -angular_amount * second_angular_weight / angular_weight_sum))));
                }
            }
            }

            if (joint.motor_enabled && joint.motor_maximum_force > 0.0) {
                const double maximum_delta = joint.motor_maximum_force * step / std::max(1.0e-12, 1.0 / inverse_mass_sum);
                if (joint.type == PhysicsJointType::slider) {
                    const double current = dot(subtract(second_velocity, first_velocity), joint_axis);
                    const double delta = std::clamp(joint.motor_target_velocity - current, -maximum_delta, maximum_delta);
                    if (first_dynamic) first_body->velocity = subtract(first_body->velocity, scale(joint_axis, delta * first_inverse_mass / inverse_mass_sum));
                    if (second_dynamic) second_body->velocity = add(second_body->velocity, scale(joint_axis, delta * second_inverse_mass / inverse_mass_sum));
                    if (iteration + 1 == iterations) joint.accumulated_linear_impulse = scale(joint_axis, -delta / inverse_mass_sum);
                } else {
                    const WorldVector3 first_angular = first_dynamic ? first_body->angular_velocity : WorldVector3{};
                    const WorldVector3 second_angular = second_dynamic ? second_body->angular_velocity : WorldVector3{};
                    const double current = dot(subtract(second_angular, first_angular), joint_axis);
                    const double delta = std::clamp(joint.motor_target_velocity - current, -maximum_delta, maximum_delta);
                    if (first_dynamic) first_body->angular_velocity = subtract(first_body->angular_velocity, scale(joint_axis, delta * first_inverse_mass / inverse_mass_sum));
                    if (second_dynamic) second_body->angular_velocity = add(second_body->angular_velocity, scale(joint_axis, delta * second_inverse_mass / inverse_mass_sum));
                    if (iteration + 1 == iterations) joint.accumulated_angular_impulse = scale(joint_axis, delta / inverse_mass_sum);
                }
            }
            if (joint.type == PhysicsJointType::six_dof && joint.extended_six_dof) {
                const double linear_targets[3] = {joint.linear_drive_velocity.x, joint.linear_drive_velocity.y, joint.linear_drive_velocity.z};
                const double linear_forces[3] = {joint.linear_drive_maximum_force.x, joint.linear_drive_maximum_force.y, joint.linear_drive_maximum_force.z};
                const double angular_targets[3] = {joint.angular_drive_velocity.x, joint.angular_drive_velocity.y, joint.angular_drive_velocity.z};
                const double angular_forces[3] = {joint.angular_drive_maximum_force.x, joint.angular_drive_maximum_force.y, joint.angular_drive_maximum_force.z};
                for (int axis_index = 0; axis_index < 3; ++axis_index) {
                    if (linear_forces[axis_index] > 0.0) {
                        const double current = dot(subtract(second_body != nullptr ? second_body->velocity : WorldVector3{},
                                                            first_body != nullptr ? first_body->velocity : WorldVector3{}), joint_basis[axis_index]);
                        const double delta = std::clamp(linear_targets[axis_index] - current, -linear_forces[axis_index] * step, linear_forces[axis_index] * step);
                        if (first_dynamic) first_body->velocity = subtract(first_body->velocity, scale(joint_basis[axis_index], delta * first_inverse_mass / inverse_mass_sum));
                        if (second_dynamic) second_body->velocity = add(second_body->velocity, scale(joint_basis[axis_index], delta * second_inverse_mass / inverse_mass_sum));
                    }
                    if (angular_forces[axis_index] > 0.0) {
                        const double current = dot(subtract(second_body != nullptr ? second_body->angular_velocity : WorldVector3{},
                                                            first_body != nullptr ? first_body->angular_velocity : WorldVector3{}), joint_basis[axis_index]);
                        const double delta = std::clamp(angular_targets[axis_index] - current, -angular_forces[axis_index] * step, angular_forces[axis_index] * step);
                        if (first_dynamic) first_body->angular_velocity = subtract(first_body->angular_velocity, scale(joint_basis[axis_index], delta * first_inverse_mass / inverse_mass_sum));
                        if (second_dynamic) second_body->angular_velocity = add(second_body->angular_velocity, scale(joint_basis[axis_index], delta * second_inverse_mass / inverse_mass_sum));
                    }
                }
            }

            const double applied_force = vector_length(position_error) * inverse_step_squared / inverse_mass_sum;
            const double applied_torque = vector_length(angular_error) * inverse_step_squared / inverse_mass_sum;
            if ((joint.break_force > 0.0 && applied_force > joint.break_force) ||
                (joint.break_torque > 0.0 && applied_torque > joint.break_torque)) joint.broken = true;
            if (joint.broken || iteration + 1 == iterations) {
                const PhysicsJointDiagnostic diagnostic{
                    joint_id, first_anchor, second_anchor, vector_length(position_error), applied_force, joint.broken,
                };
                const auto existing = diagnostic_indices.find(joint_id);
                if (existing == diagnostic_indices.end()) {
                    diagnostic_indices.emplace(joint_id, physics_joint_diagnostics_.size());
                    physics_joint_diagnostics_.push_back(diagnostic);
                } else {
                    physics_joint_diagnostics_[existing->second] = diagnostic;
                }
            }
        }
    }
    for (const auto& [entity, orientation] : orientations) {
        world_.transforms.at(entity).rotation = quaternion_euler(orientation);
    }
}

void Runtime::simulate_microscopic_forces(double step, bool molecular) {
    constexpr double coulomb_constant = 8.9875517923e9;
    const auto& settings = world_.simulation_settings;
    const double meters_per_unit = std::max(1.0e-30, settings.meters_per_world_unit);
    const double permittivity = std::max(1.0e-12, settings.relative_permittivity);
    std::vector<EntityId> particles;
    for (const auto& [entity, material] : world_.particles) {
        static_cast<void>(material);
        if (world_.transforms.contains(entity) && world_.rigid_bodies.contains(entity)) particles.push_back(entity);
    }
    for (std::size_t left = 0; left < particles.size(); ++left) for (std::size_t right = left + 1; right < particles.size(); ++right) {
        const EntityId first_id = particles[left], second_id = particles[right];
        auto& first_body = world_.rigid_bodies[first_id];auto& second_body = world_.rigid_bodies[second_id];
        if (!first_body.dynamic && !second_body.dynamic) continue;
        const auto& first_material = world_.particles.at(first_id);const auto& second_material = world_.particles.at(second_id);
        const auto& first = world_.transforms.at(first_id).position;const auto& second = world_.transforms.at(second_id).position;
        const WorldVector3 delta_units{second.x-first.x,second.y-first.y,second.z-first.z};
        const double distance_units_squared=delta_units.x*delta_units.x+delta_units.y*delta_units.y+delta_units.z*delta_units.z;
        const double softening=std::max(1.0e-15,0.05*std::min(first_material.radius_meters,second_material.radius_meters));
        const double distance_squared=distance_units_squared*meters_per_unit*meters_per_unit+softening*softening;
        const double distance=std::sqrt(distance_squared);if(distance<=1.0e-30)continue;
        double force_per_delta_meter=-coulomb_constant*first_material.charge_coulombs*second_material.charge_coulombs/
                                      (permittivity*distance_squared*distance);
        if(molecular&&first_material.lennard_jones_epsilon_joules>0&&second_material.lennard_jones_epsilon_joules>0){
            const double epsilon=std::sqrt(first_material.lennard_jones_epsilon_joules*second_material.lennard_jones_epsilon_joules);
            const double sigma=0.5*(first_material.lennard_jones_sigma_meters+second_material.lennard_jones_sigma_meters);
            const double ratio=std::min(10.0,sigma/distance),ratio2=ratio*ratio,ratio6=ratio2*ratio2*ratio2,ratio12=ratio6*ratio6;
            force_per_delta_meter+=-24.0*epsilon*(2.0*ratio12-ratio6)/distance_squared;
        }
        if(!std::isfinite(force_per_delta_meter))continue;
        const double first_factor=force_per_delta_meter*step/std::max(1.0e-40,first_body.mass);
        const double second_factor=force_per_delta_meter*step/std::max(1.0e-40,second_body.mass);
        if(first_body.dynamic){first_body.velocity.x+=delta_units.x*first_factor;first_body.velocity.y+=delta_units.y*first_factor;first_body.velocity.z+=delta_units.z*first_factor;}
        if(second_body.dynamic){second_body.velocity.x-=delta_units.x*second_factor;second_body.velocity.y-=delta_units.y*second_factor;second_body.velocity.z-=delta_units.z*second_factor;}
    }
}

void Runtime::apply_thermal_motion(double step) {
    constexpr double boltzmann_constant = 1.380649e-23;
    const auto& settings = world_.simulation_settings;
    const double meters_per_unit=std::max(1.0e-30,settings.meters_per_world_unit);
    for(const auto& [entity,material]:world_.particles){
        if(!material.thermal_motion||!world_.transforms.contains(entity)||!world_.rigid_bodies.contains(entity))continue;
        auto& body=world_.rigid_bodies[entity];if(!body.dynamic)continue;
        const double viscosity=material.viscosity_pascal_seconds>0?material.viscosity_pascal_seconds:settings.medium_viscosity_pascal_seconds;
        const double drag=6.0*3.141592653589793*std::max(1.0e-15,viscosity)*std::max(1.0e-15,material.radius_meters);
        const double damping=std::exp(-drag/std::max(1.0e-40,body.mass)*step);
        body.velocity.x*=damping;body.velocity.y*=damping;body.velocity.z*=damping;
        const double diffusion=boltzmann_constant*std::max(0.0,settings.temperature_kelvin)/drag;
        const double deviation=std::sqrt(std::max(0.0,2.0*diffusion*step))/meters_per_unit;
        auto& position=world_.transforms[entity].position;
        const std::uint64_t base=settings.random_seed^(simulation_step_index_*0x9E3779B97F4A7C15ULL)^(static_cast<std::uint64_t>(entity)<<24U);
        position.x+=deviation*normal_random(base+1,base+2);position.y+=deviation*normal_random(base+3,base+4);position.z+=deviation*normal_random(base+5,base+6);
    }
}

void Runtime::simulate_fluid_forces(double step) {
    const double meters_per_unit=std::max(1.0e-30,world_.simulation_settings.meters_per_world_unit);
    std::vector<EntityId> ids;
    double smoothing_radius=0.0;
    for(const auto& [entity,particle]:world_.particles)if(world_.transforms.contains(entity)&&world_.rigid_bodies.contains(entity)){
        ids.push_back(entity);smoothing_radius=std::max(smoothing_radius,particle.radius_meters*4.0);
    }
    if(ids.empty()||smoothing_radius<=0)return;
    const double smoothing_radius_units=smoothing_radius/meters_per_unit;
    SpatialNeighborhoodIndex neighborhoods(smoothing_radius_units);
    std::vector<SpatialEntry> entries;entries.reserve(ids.size());
    std::unordered_map<EntityId,std::size_t> particle_index;particle_index.reserve(ids.size());
    for(std::size_t index=0;index<ids.size();++index){
        const auto& position=world_.transforms.at(ids[index]).position;
        entries.push_back({ids[index],{position.x,position.y,position.z}});particle_index.emplace(ids[index],index);
    }
    neighborhoods.rebuild(entries);
    const double h2=smoothing_radius*smoothing_radius;
    const double poly6=315.0/(64.0*3.141592653589793*std::pow(smoothing_radius,9));
    std::vector<double> density(ids.size(),0.0),pressure(ids.size(),0.0);
    for(std::size_t i=0;i<ids.size();++i){
        const auto& a=world_.transforms.at(ids[i]).position;
        for(const EntityId neighbor:neighborhoods.query_radius({a.x,a.y,a.z},smoothing_radius_units)){
        const auto j=particle_index.at(neighbor);const auto& b=world_.transforms.at(neighbor).position;
        const double dx=(b.x-a.x)*meters_per_unit,dy=(b.y-a.y)*meters_per_unit,dz=(b.z-a.z)*meters_per_unit;
        const double r2=dx*dx+dy*dy+dz*dz;if(r2<h2)density[i]+=world_.rigid_bodies.at(ids[j]).mass*poly6*std::pow(h2-r2,3);
        }
    }
    for(std::size_t i=0;i<ids.size();++i){const auto& particle=world_.particles.at(ids[i]);density[i]=std::max(1.0e-12,density[i]);pressure[i]=particle.pressure_stiffness*(density[i]-particle.rest_density_kg_per_m3);}
    const double spiky=45.0/(3.141592653589793*std::pow(smoothing_radius,6));
    for(std::size_t i=0;i<ids.size();++i){
        const auto& a=world_.transforms.at(ids[i]).position;
        for(const EntityId neighbor:neighborhoods.query_radius({a.x,a.y,a.z},smoothing_radius_units)){
        const auto j=particle_index.at(neighbor);if(j<=i)continue;const auto& b=world_.transforms.at(ids[j]).position;
        const double dx=(b.x-a.x)*meters_per_unit,dy=(b.y-a.y)*meters_per_unit,dz=(b.z-a.z)*meters_per_unit;
        const double distance=std::sqrt(dx*dx+dy*dy+dz*dz);if(distance<=1.0e-15||distance>=smoothing_radius)continue;
        const double nx=dx/distance,ny=dy/distance,nz=dz/distance;
        const double gradient=spiky*std::pow(smoothing_radius-distance,2);
        auto& first=world_.rigid_bodies[ids[i]];auto& second=world_.rigid_bodies[ids[j]];
        const double first_pressure=-second.mass*(pressure[i]/(density[i]*density[i])+pressure[j]/(density[j]*density[j]))*gradient;
        const double second_pressure=-first.mass*(pressure[i]/(density[i]*density[i])+pressure[j]/(density[j]*density[j]))*gradient;
        if(first.dynamic){first.velocity.x+=nx*first_pressure/meters_per_unit*step;first.velocity.y+=ny*first_pressure/meters_per_unit*step;first.velocity.z+=nz*first_pressure/meters_per_unit*step;}
        if(second.dynamic){second.velocity.x-=nx*second_pressure/meters_per_unit*step;second.velocity.y-=ny*second_pressure/meters_per_unit*step;second.velocity.z-=nz*second_pressure/meters_per_unit*step;}
        const double laplacian=spiky*(smoothing_radius-distance);
        const double viscosity=0.5*(world_.particles.at(ids[i]).viscosity_pascal_seconds+world_.particles.at(ids[j]).viscosity_pascal_seconds);
        const WorldVector3 velocity_delta{second.velocity.x-first.velocity.x,second.velocity.y-first.velocity.y,second.velocity.z-first.velocity.z};
        const double viscous=viscosity*laplacian*step/std::max(1.0e-12,0.5*(density[i]+density[j]));
        if(first.dynamic){first.velocity.x+=velocity_delta.x*viscous;first.velocity.y+=velocity_delta.y*viscous;first.velocity.z+=velocity_delta.z*viscous;}
        if(second.dynamic){second.velocity.x-=velocity_delta.x*viscous;second.velocity.y-=velocity_delta.y*viscous;second.velocity.z-=velocity_delta.z*viscous;}
        }
    }
}

// At +/-90 degrees of yaw the two atan2 pairs in a general Euler conversion
// collapse. Preserve the combined pitch/roll by choosing roll = 0 there.
static TcGraphVector3 vehicle_orientation(Quaternion q) {
    constexpr double degrees = 180. / std::numbers::pi;
    const auto n = normalized_quaternion(q);
    const double sine = 2. * (n.w * n.y - n.z * n.x);
    if (std::abs(sine) >= 1. - 1.e-14)
        return {static_cast<float>(2. * std::atan2(n.x, n.w) * degrees),
                sine > 0. ? 90.f : -90.f, 0.f};
    return quaternion_euler(n);
}

// Rotate +X along the link. Using yaw then elevation leaves local +Z
// perpendicular to both the segment and chassis up before applying CV spin.
static void position_vehicle_links(World& world, const VehicleLinkage& geometry,
                                   const VehicleWheel& wheel, const WorldVector3& origin,
                                   const Quaternion& rotation, double metres) {
    for (const auto& link : wheel.links) {
        if (!link.mesh_entity) continue;
        const auto segment = vehicle::link_segment(wheel, geometry, link.kind);
        const auto delta = subtract(segment.tip, segment.base);
        const double yaw = .5 * std::atan2(-delta.z, delta.x);
        const double bank = .5 * std::atan2(delta.y, std::hypot(delta.x, delta.z));
        const Quaternion align = multiply_quaternion(
            {0., std::sin(yaw), 0., std::cos(yaw)}, {0., 0., std::sin(bank), std::cos(bank)});
        const Quaternion roll{std::sin(.5 * segment.spin), 0., 0., std::cos(.5 * segment.spin)};
        auto& mesh = world.transforms.at(link.mesh_entity);
        const auto middle = scale(add(segment.tip, segment.base), .5 / metres);
        mesh.position = add(origin, rotate_quaternion_vector(middle, rotation));
        mesh.rotation = vehicle_orientation(multiply_quaternion(rotation, multiply_quaternion(align, roll)));
        mesh.scale.x = static_cast<float>(vector_length(delta) / metres);
    }
}

// Sample the shoulder and leading/trailing halves of a finite tire. Avoid
// averaging a curb top with the lower road. The support centroid, including
// off-centre edge support, supplies the lever arm for tire forces.
template <typename Cast>
static int sample_tire_patch(const VehicleWheel& wheel, const WorldVector3& probe, WorldVector3 right,
                             WorldVector3 forward, double angle, double metres, double load,
                             PhysicsRayHit& hit, bool centered, Cast cast) {
    const auto patch = vehicle::tire_footprint(wheel, load);
    if (!patch.area) return centered ? 5 : 0;
    const auto x = scale(subtract(scale(right, std::cos(angle)), scale(forward, std::sin(angle))), .25 * patch.width / metres);
    const auto z = scale(add(scale(forward, std::cos(angle)), scale(right, std::sin(angle))), .25 * patch.length / metres);
    std::array<PhysicsRayHit, 5> rays{};
    int n = 0;
    if (centered) rays[n++] = hit;
    for (auto offset : {x, scale(x, -1.), z, scale(z, -1.)})
        if (cast(add(probe, offset), rays[n])) ++n;
    if (!n) return 0;
    const auto& top = *std::min_element(rays.begin(), rays.begin() + n,
        [](const auto& a, const auto& b) { return a.distance < b.distance; });
    int count = 0;
    WorldVector3 point{}, normal{};
    double distance = 0.;
    for (int i = 0; i < n; ++i) {
        const auto& sample = rays[i];
        if (std::abs(dot(subtract(sample.point, top.point), top.normal)) * metres > .1 * wheel.radius) continue;
        ++count;
        point = add(point, sample.point);
        normal = add(normal, sample.normal);
        distance += sample.distance;
    }
    if (count != 5 || std::abs(distance / count - hit.distance) * metres > 1.e-8) {
        hit = top;
        hit.point = scale(point, 1. / count);
        hit.normal = normalize(normal, top.normal);
        hit.distance = distance / count;
    }
    return count;
}

void Runtime::update_vehicle_wheels(double step) {
    if (world_.vehicle_rigs.empty()) return;
    const double metres = world_.simulation_settings.meters_per_world_unit;
    const bool apply = step > 0.;
    for (auto& [id, rig] : world_.vehicle_rigs) {
        if (!world_.entity_active(id)) continue;
        const auto& pose = world_.transforms.at(id);
        auto& body = world_.rigid_bodies.at(id);
        const auto rotation = euler_quaternion(pose.rotation);
        const auto up = rotate_quaternion_vector({0, 1, 0}, rotation);
        const auto right = rotate_quaternion_vector({1, 0, 0}, rotation);
        const auto forward = rotate_quaternion_vector({0, 0, 1}, rotation);
        const auto down = scale(up, -1.);
        const auto chassis_point = [&](WorldVector3 local) {
            return add(pose.position, scale(rotate_quaternion_vector(local, rotation), 1. / metres));
        };
        const auto com = chassis_point(rig.center_of_mass_offset);
        const auto velocity = scale(body.velocity, metres);
        const auto rack = rig.steering * std::min(89., rig.maximum_steer_angle) * std::numbers::pi / 180.;
        const double speed = dot(velocity, forward);
        const double share = rig.mass / static_cast<double>(rig.wheels.size());
        WorldVector3 total_force{}, torque{};
        std::size_t grounded = 0;
        double compression = 0.;
        for (auto& wheel : rig.wheels) {
            wheel.mount_world = chassis_point(wheel.mount_position);
            const double limit = wheel.suspension_rest_length + wheel.suspension_travel;
            const double reach = (limit + wheel.radius) / metres;
            PhysicsRayHit hit{};
            const double side = std::copysign(1., wheel.mount_position.x);
            const double rest = wheel.suspension_rest_length;
            const double travel = wheel.suspension_travel;
            double lateral = 0.;
            auto probe = wheel.mount_world;
            const int probes = wheel.radial_stiffness > 0. ? 8 : 3;
            const auto cast = [&](WorldVector3 start, PhysicsRayHit& result) {
                return raycast_surface(start, down, reach, result, wheel.layer_mask, id, true, wheel.static_only)
                    && dot(result.normal, up) > 0.;
            };
            const double dt = apply ? step : rig.step_seconds;
            for (int pass = 0; pass < probes; ++pass) {
                wheel.grounded = cast(probe, hit);
                if (wheel.pressure_kpa > 0.) {
                    const double center = wheel.grounded ? rest + wheel.radius - hit.distance * metres : 0.;
                    const double squash = vehicle::tire_deflection(wheel, center, dt);
                    const double load = wheel.grounded && squash > 0. ? squash * vehicle::radial_rate(wheel) : share * 9.81;
                    const double angle = rig.linkage && wheel.steerable ? vehicle::knuckle_angle(*rig.linkage,
                        side, std::clamp(center - squash, -travel, std::min(rest, travel)), -rig.linkage->rack_travel * rig.steering)
                        : vehicle::steering_angle(wheel, rack);
                    wheel.patch_hits = sample_tire_patch(wheel, probe, right, forward, angle, metres, load, hit, wheel.grounded, cast);
                    wheel.grounded = wheel.patch_hits > 0;
                }
                const double stroke = wheel.grounded ? rest + wheel.radius - hit.distance * metres : -travel;
                wheel.deflection = wheel.grounded ?
                    vehicle::tire_deflection(wheel, stroke, dt, wheel.patch_hits) : 0.;
                if (!rig.linkage) break;
                const double measured = stroke - wheel.deflection;
                const double c = std::clamp(measured, -travel, std::min(rest, travel));
                const double mismatch = std::abs(vehicle::track_offset(*rig.linkage, side, c) - lateral);
                if (mismatch <= 1.e-8) break;
                if (pass + 1 == probes) {
                    // A discontinuous edge can alternate between the top and
                    // void. Never push off a hit that's outside the swept arc.
                    if (mismatch > 1.e-5) wheel.grounded = false;
                    break;
                }
                const double slope = wheel.grounded ? dot(hit.normal, right) / dot(hit.normal, up) : 0.;
                lateral = vehicle::contact_offset(*rig.linkage, wheel, side, measured, lateral, slope);
                probe = add(wheel.mount_world, scale(right, lateral / metres));
            }
            if (!wheel.grounded) { wheel.deflection = 0.; wheel.patch_hits = 0; }
            wheel.suspension_length = wheel.grounded ?
                std::clamp(hit.distance * metres - wheel.radius + wheel.deflection, std::max(0., rest - travel), limit) : limit;
            wheel.compression = rest - wheel.suspension_length;
            if (rig.linkage) {
                const auto& g = *rig.linkage;
                lateral = vehicle::track_offset(g, side, wheel.compression);
                probe = add(wheel.mount_world, scale(right, lateral / metres));
                wheel.rack_offset = wheel.steerable ? -g.rack_travel * rig.steering : 0.;
                wheel.steering_angle = wheel.steerable ? vehicle::knuckle_angle(g, side, wheel.compression, wheel.rack_offset) : 0.;
            } else {
                wheel.steering_angle = vehicle::steering_angle(wheel, rack);
            }
            wheel.contact_entity = wheel.grounded ? hit.entity : 0;
            wheel.contact_point = wheel.grounded ? hit.point : add(probe, scale(down, reach));
            wheel.contact_normal = wheel.grounded ? hit.normal : up;
            wheel.center_world = add(probe, scale(down, wheel.suspension_length / metres));
            if (wheel.grounded) {
                ++grounded;
                compression += wheel.compression;
            } else {
                wheel.suspension_force = wheel.drive_force = wheel.brake_force = 0;
            }
            if (!apply) {
                const auto hub = rig.linkage ? vehicle::hub_axes(*rig.linkage, side, wheel.compression, wheel.steering_angle)
                                             : vehicle::HubAxes{};
                wheel.camber = hub.camber;
                if (rig.linkage && !wheel.links.empty())
                    position_vehicle_links(world_, *rig.linkage, wheel, pose.position, rotation, metres);
                if (wheel.mesh_entity) {
                    auto& mesh = world_.transforms.at(wheel.mesh_entity);
                    mesh.position = wheel.center_world;
                    if (wheel.radial_stiffness > 0.) {
                        const auto surface = world_.renderables.find(wheel.mesh_entity);
                        if (surface != world_.renderables.end()) {
                            auto& tire = surface->second;
                            tire.tire_up = wheel.contact_normal;
                            // Project the actual hub gap onto the hit plane.
                            // The suspension axis leans with the body on a bank.
                            tire.tire_deflection = wheel.grounded && wheel.deflection > 0. ?
                                std::clamp(wheel.radius - dot(subtract(wheel.center_world, hit.point),
                                    hit.normal) * metres, 0., .25 * wheel.radius) : 0.;
                            tire.tire_radius = wheel.radius;
                        }
                    }
                    const double half_steer = wheel.steering_angle * .5, half_spin = wheel.spin_angle * .5;
                    const Quaternion steer = rig.linkage ?
                        normalized_quaternion({hub.y.z - hub.z.y, hub.z.x - hub.x.z, hub.x.y - hub.y.x,
                                               1. + hub.x.x + hub.y.y + hub.z.z}) :
                        Quaternion{0, std::sin(half_steer), 0, std::cos(half_steer)};
                    const Quaternion spin{std::sin(half_spin), 0, 0, std::cos(half_spin)};
                    mesh.rotation = vehicle_orientation(multiply_quaternion(rotation, multiply_quaternion(steer, spin)));
                }
                continue;
            }
            const double rate = wheel.has_previous_length ? (wheel.previous_length - wheel.suspension_length) / step : 0.;
            wheel.previous_length = wheel.suspension_length;
            wheel.has_previous_length = true;
            if (wheel.grounded)
                wheel.suspension_force = wheel.radial_stiffness > 0. ? vehicle::radial_rate(wheel, wheel.patch_hits) * wheel.deflection :
                    std::max(0., wheel.spring_stiffness * wheel.compression + wheel.spring_damping * rate);
        }
        if (!apply) {
            const auto& name = world_.name(id);
            world_.variables[name + ".physical_vehicle"] = 1.;
            world_.variables[name + ".wheel_count"] = static_cast<double>(rig.wheels.size());
            world_.variables[name + ".speed"] = speed;
            world_.variables[name + ".speed_kph"] = std::abs(speed) * 3.6;
            world_.variables[name + ".grounded_wheels"] = static_cast<double>(grounded);
            world_.variables[name + ".suspension_compression"] = grounded ? compression / static_cast<double>(grounded) : 0.;
            if (rig.drivetrain) {
                world_.variables[name + ".engine_rpm"] = rig.gearbox.rpm;
                world_.variables[name + ".gear"] = rig.gearbox.gear;
            }
            continue;
        }
        vehicle::distribute_load(rig);
        rig.step_seconds = step;
        double driven_mean = 0.;
        const bool limiting = rig.throttle * speed > 0. && std::abs(speed) >= rig.maximum_speed;
        if (rig.drivetrain) {
            double sum = 0., rolling = 0.;
            for (auto& axle : rig.driven_axles) axle.mean = 0.;
            // Estimate power lost to ground resistance and lateral scrub in the
            // previous substep. A long rigid tandem can consume most of the
            // available power on a tight turn at light throttle.
            double road_load = std::max(0., speed) *
                (rig.mass * 9.81 * rig.rolling_resistance + rig.aerodynamic_drag * speed * speed);
            for (const auto& wheel : rig.wheels) {
                road_load += std::max(0., -wheel.tire.lateral_force * wheel.tire.lateral_speed);
                if (!wheel.driven) continue;
                driven_mean += wheel.angular_velocity;
                double weight = 1. / static_cast<double>(rig.driven_count);
                if (rig.torque_split) {
                    auto& axle = rig.driven_axles[wheel.drive_group];
                    axle.mean += wheel.angular_velocity / static_cast<double>(axle.count);
                    weight = rig.torque_split->axles[wheel.drive_group].share / static_cast<double>(axle.count);
                }
                sum += weight * wheel.angular_velocity;
                rolling += weight * speed / (wheel.radius - wheel.deflection);
            }
            driven_mean /= static_cast<double>(rig.driven_count);
            drivetrain::shift(*rig.drivetrain, rig.gearbox, sum,
                              limiting ? 0. : rig.throttle, step, rolling, road_load);
        }
        // One pre-solve contact frame per wheel. All driven wheels see the
        // same power cut regardless of iteration order or differential layout.
        double worst_slip = 0., available_torque = 0.;
        for (auto& wheel : rig.wheels) {
            wheel.force_patch_hits = wheel.patch_hits;
            wheel.force_ground = wheel.contact_entity;
            wheel.ground_grip = world_.ground_response(wheel.force_ground).grip;
            wheel.footprint = vehicle::tire_footprint(wheel, wheel.suspension_force, wheel.patch_hits);
            wheel.force_radius = wheel.radius - wheel.deflection;
            const auto lever = scale(subtract(wheel.contact_point, com), metres);
            const auto normal = wheel.contact_normal;
            const double side = std::copysign(1., wheel.mount_position.x);
            const auto spindle = rig.linkage ?
                rotate_quaternion_vector(vehicle::hub_axes(*rig.linkage, side, wheel.compression, wheel.steering_angle).x, rotation) :
                subtract(scale(right, std::cos(wheel.steering_angle)), scale(forward, std::sin(wheel.steering_angle)));
            const auto heading = add(scale(forward, std::cos(wheel.steering_angle)), scale(right, std::sin(wheel.steering_angle)));
            const bool aligned = rig.linkage && (rig.linkage->caster != 0. || rig.linkage->static_camber != 0. ||
                (rig.linkage->upper_arm_length > 0. && rig.linkage->upper_arm_length != rig.linkage->arm_length));
            const auto tire_right = (rig.drivetrain || aligned) ? normalize(cross(normal, cross(spindle, normal)), right) :
                normalize(cross(normal, heading), right);
            const auto tire_forward = cross(tire_right, normal);
            auto relative = add(velocity, cross(body.angular_velocity, lever));
            if (const auto ground = world_.rigid_bodies.find(wheel.contact_entity); ground != world_.rigid_bodies.end()) {
                const auto offset = subtract(wheel.contact_point, world_.transforms.at(wheel.contact_entity).position);
                relative = subtract(relative, scale(add(ground->second.velocity,
                    cross(ground->second.angular_velocity, offset)), metres));
            }
            wheel.longitudinal = dot(relative, tire_forward);
            wheel.lateral = dot(relative, tire_right);
            wheel.road_camber = -std::asin(std::clamp(dot(spindle, normal), -1., 1.));
            wheel.lever = lever;
            wheel.tire_right = tire_right;
            wheel.tire_forward = tire_forward;
            if (rig.traction_control && wheel.driven && wheel.grounded) {
                available_torque += rig.drivetrain->friction * wheel.ground_grip * wheel.suspension_force * wheel.force_radius;
                worst_slip = std::max(worst_slip, drivetrain::traction_slip(*rig.traction_control,
                    rig.gearbox.raw_output_torque, wheel.angular_velocity, wheel.force_radius, wheel.longitudinal, wheel.suspension_force));
            }
        }
        if (rig.traction_control) {
            auto& box = rig.gearbox;
            box.traction_before = box.traction_multiplier;
            box.traction_slip = worst_slip;
            box.traction_multiplier = drivetrain::traction_multiplier(*rig.traction_control, box.traction_before,
                box.raw_output_torque, worst_slip, step);
            // Bound the first torque request by the loaded drive tires' grip.
            // Feedback covers unequal loading, lateral demand and transients.
            if (available_torque > 0. && std::abs(box.raw_output_torque) > available_torque)
                box.traction_multiplier = std::min(box.traction_multiplier, available_torque / std::abs(box.raw_output_torque));
            box.output_torque = box.raw_output_torque * box.traction_multiplier;
        }
        for (auto& wheel : rig.wheels) {
            const double parking = wheel.handbrake_axle ? rig.handbrake : 0.;
            const double pedal = std::max(rig.brake, parking);
            const auto& lever = wheel.lever;
            const auto& normal = wheel.contact_normal;
            const auto& tire_forward = wheel.tire_forward;
            const auto& tire_right = wheel.tire_right;
            const double longitudinal = wheel.longitudinal;
            const double lateral_speed = wheel.lateral;
            double fx = 0., fy = 0.;
            if (rig.drivetrain) {
                const auto& drive = *rig.drivetrain;
                double output = 0.;
                if (wheel.driven && rig.torque_split) {
                    const auto& axle = rig.driven_axles[wheel.drive_group];
                    const auto& split = rig.torque_split->axles[wheel.drive_group];
                    output = drivetrain::axle_torque(drive, rig.gearbox, wheel.angular_velocity,
                        rig.driven_count, axle.mean, axle.count, driven_mean, split.share,
                        split.lock, rig.torque_split->center_lock, step);
                } else if (wheel.driven) {
                    output = drivetrain::wheel_torque(drive, rig.gearbox, wheel.angular_velocity, rig.driven_count, step);
                }
                const double load = wheel.grounded ? wheel.suspension_force : 0.;
                wheel.abs_input_pressure = wheel.abs_pressure;
                if (rig.abs)
                    wheel.abs_pressure = drivetrain::abs_pressure(*rig.abs, wheel.abs_pressure, rig.brake,
                        wheel.angular_velocity, wheel.force_radius, longitudinal, load, step);
                const double brake = std::max(parking, rig.brake * wheel.abs_pressure);
                const double camber = wheel.road_camber;
                wheel.tire = drivetrain::evaluate(drive, wheel.angular_velocity, output, brake * wheel.brake_torque,
                    wheel.force_radius, load, longitudinal, lateral_speed, share, step, camber, wheel.ground_grip);
                wheel.angular_velocity = wheel.tire.omega;
                wheel.drive_force = wheel.grounded ? output / wheel.force_radius : 0.;
                wheel.brake_force = wheel.grounded ? wheel.tire.brake_torque / wheel.force_radius : 0.;
                fx = wheel.tire.longitudinal_force;
                fy = wheel.tire.lateral_force;
            } else if (wheel.grounded) {
                wheel.drive_force = wheel.driven && !limiting ?
                    rig.throttle * rig.engine_force / static_cast<double>(rig.driven_count) : 0.;
                const double brake = std::min(pedal * wheel.brake_torque / wheel.force_radius, std::abs(longitudinal) * share / step);
                wheel.brake_force = -std::copysign(brake, longitudinal);
                fx = wheel.drive_force + wheel.brake_force;
                fy = -lateral_speed * share * std::min(10., 1. / step);
                if (wheel.ground_grip != 1.) {
                    const double limit = wheel.ground_grip * wheel.suspension_force;
                    const double demand = std::hypot(fx, fy);
                    if (demand > limit) { fx *= limit / demand; fy *= limit / demand; }
                }
                wheel.angular_velocity = longitudinal / wheel.force_radius;
            } else {
                wheel.angular_velocity *= std::max(0., 1. - pedal * step * 8.);
            }
            if (!wheel.grounded) continue;
            const auto force = add(scale(normal, wheel.suspension_force),
                                   add(scale(tire_forward, fx), scale(tire_right, fy)));
            total_force = add(total_force, force);
            torque = add(torque, cross(lever, force));
        }
        vehicle::apply_locks(rig, step);
        for (auto& wheel : rig.wheels) {
            wheel.spin_angle += wheel.angular_velocity * step;
            if (!world_.ground_surfaces.empty() || wheel.trail.touching)
                world_.record_wheel_track(id, wheel, step);
        }
        total_force = subtract(total_force, scale(velocity, rig.aerodynamic_drag * vector_length(velocity)));
        if (grounded) {
            const WorldVector3 flat{velocity.x, 0., velocity.z};
            const auto resistance = std::min(rig.rolling_resistance * 9.81, vector_length(flat) / step);
            total_force = subtract(total_force, scale(normalize(flat, {}), rig.mass * resistance));
        }
        if (!body.dynamic || body.kinematic) continue;
        body.sleeping = false;
        body.velocity = add(body.velocity, scale(total_force, step / (rig.mass * metres)));
        // Rotate world torque into the chassis principal frame and back. The
        // default unit inertia would make a tonne-scale chassis unstable.
        const auto local = rotate_quaternion_vector(torque, conjugate_quaternion(rotation));
        const auto inertia = body.inertia_diagonal;
        const WorldVector3 impulse{local.x * step / std::max(inertia.x, rig.mass),
                                   local.y * step / std::max(inertia.y, rig.mass),
                                   local.z * step / std::max(inertia.z, rig.mass)};
        body.angular_velocity = add(body.angular_velocity, rotate_quaternion_vector(impulse, rotation));
    }
}

void Runtime::simulate_step(double step) {
    if (step > 0.) update_vehicle_wheels(step);
    const auto& simulation = world_.simulation_settings;
    const std::string domain = simulation.domain;
    const bool orbital = domain == "galactic" || domain == "astronomical";
    std::unordered_map<EntityId, WorldVector3> previous_positions;
    struct SimulatedJoint {
        Transform* transform;
        RigidBody* body;
        WorldVector3 position;
        Quaternion rotation;
    };
    std::vector<SimulatedJoint> simulated;
    std::unordered_map<EntityId, WorldVector3> joint_origins;
    if (domain == "microscopic" || domain == "molecular") simulate_microscopic_forces(step, domain == "molecular");
    if (domain == "fluid" || domain == "sph") simulate_fluid_forces(step);
    if (orbital) {
        constexpr double gravitational_constant = 6.67430e-11;
        std::vector<EntityId> bodies;
        for (const auto& [entity, body] : world_.rigid_bodies) if (world_.transforms.contains(entity)&&world_.entity_active(entity)) bodies.push_back(entity);
        const double meters_per_unit = std::max(1.0e-30, simulation.meters_per_world_unit);
        const double softening_squared = simulation.gravity_softening_meters * simulation.gravity_softening_meters;
        if(bodies.size()>64U){
            std::vector<MassPoint> mass_points;mass_points.reserve(bodies.size());
            for(const EntityId entity:bodies){const auto& position=world_.transforms.at(entity).position;mass_points.push_back({entity,{position.x*meters_per_unit,position.y*meters_per_unit,position.z*meters_per_unit},world_.rigid_bodies.at(entity).mass});}
            const BarnesHutMassTree force_tree(std::move(mass_points));
            for(const EntityId entity:bodies){auto& body=world_.rigid_bodies[entity];if(!body.dynamic)continue;const auto& position=world_.transforms.at(entity).position;const auto acceleration=force_tree.acceleration_at(entity,{position.x*meters_per_unit,position.y*meters_per_unit,position.z*meters_per_unit},gravitational_constant,simulation.gravity_softening_meters,std::clamp(simulation.long_range_approximation_theta,0.1,1.5));body.velocity.x+=acceleration.x/meters_per_unit*step;body.velocity.y+=acceleration.y/meters_per_unit*step;body.velocity.z+=acceleration.z/meters_per_unit*step;}
        }else{
        for (std::size_t left = 0; left < bodies.size(); ++left) for (std::size_t right = left + 1; right < bodies.size(); ++right) {
            auto& first_body = world_.rigid_bodies[bodies[left]];auto& second_body = world_.rigid_bodies[bodies[right]];
            if(!first_body.dynamic&&!second_body.dynamic)continue;
            const auto& first = world_.transforms.at(bodies[left]).position;const auto& second = world_.transforms.at(bodies[right]).position;
            const WorldVector3 delta{second.x-first.x,second.y-first.y,second.z-first.z};
            const double distance_squared=(delta.x*delta.x+delta.y*delta.y+delta.z*delta.z)*meters_per_unit*meters_per_unit+softening_squared;
            const double inverse_distance_cubed=1.0/(distance_squared*std::sqrt(distance_squared));
            const double first_factor=gravitational_constant*second_body.mass*meters_per_unit*inverse_distance_cubed*step;
            const double second_factor=gravitational_constant*first_body.mass*meters_per_unit*inverse_distance_cubed*step;
            if(first_body.dynamic){first_body.velocity.x+=delta.x*first_factor;first_body.velocity.y+=delta.y*first_factor;first_body.velocity.z+=delta.z*first_factor;}
            if(second_body.dynamic){second_body.velocity.x-=delta.x*second_factor;second_body.velocity.y-=delta.y*second_factor;second_body.velocity.z-=delta.z*second_factor;}
        }
        }
    }
    water_contacts_.clear();
    for (auto& [entity, body] : world_.rigid_bodies) {
        if (!body.dynamic || body.kinematic || !world_.transforms.contains(entity) || !world_.entity_active(entity))
            continue;
        if (!water_surfaces_.faces.empty() && !orbital && step>0) {
            const auto shape=world_.colliders.find(entity);
            if (shape!=world_.colliders.end() && !shape->second.trigger && !shape->second.water &&
                (shape->second.shape==ColliderShape::box || shape->second.shape==ColliderShape::sphere ||
                 shape->second.shape==ColliderShape::capsule)) {
                const auto [pose,hull]=effective_primitive_collider(world_.transforms.at(entity),shape->second);
                apply_water_forces(entity,body,pose,hull,box_basis(pose),step);
            }
        }
        if (body.sleeping) continue;
        const double meters_per_unit = std::max(1.0e-30, simulation.meters_per_world_unit);
        if (body.continuous_collision) previous_positions[entity] = world_.transforms.at(entity).position;
        if (!orbital) {
            body.velocity.x += simulation.gravity_meters_per_second_squared.x / meters_per_unit * step * body.gravity_scale;
            body.velocity.y += simulation.gravity_meters_per_second_squared.y / meters_per_unit * step * body.gravity_scale;
            body.velocity.z += simulation.gravity_meters_per_second_squared.z / meters_per_unit * step * body.gravity_scale;
        }
        const double linear_damping = std::exp(-std::max(0.0F, body.linear_damping) * step);
        const double angular_damping = std::exp(-std::max(0.0F, body.angular_damping) * step);
        body.velocity = scale(body.velocity, linear_damping);
        body.angular_velocity = scale(body.angular_velocity, angular_damping);
        auto& transform = world_.transforms[entity];
        constexpr double degrees_per_radian = 57.29577951308232;
        const auto collider = world_.colliders.find(entity);
        const auto binding = collider == world_.colliders.end() ? 0U : collider->second.physical_binding;
        if (binding && binding <= world_.physical_animation_bindings.size() &&
            world_.physical_animation_bindings[binding-1].body == entity && !orbital && step > 0) {
            if (simulated.empty()) simulated.reserve(world_.physical_animation_bindings.size());
            const auto rotation = euler_quaternion(transform.rotation);
            simulated.push_back({&transform, &body, transform.position, rotation});
            joint_origins.emplace(entity, collider_world_center(transform,collider->second));
            transform.rotation = quaternion_euler(multiply_quaternion(
                rotation_vector_quaternion(scale(body.angular_velocity, step * degrees_per_radian)), rotation));
        } else if (const auto rig = world_.vehicle_rigs.find(entity); rig != world_.vehicle_rigs.end()) {
            // Wheel velocities and moments are measured about the center of mass.
            // Keep it fixed during rotation, then apply its linear displacement below.
            const auto rotation = euler_quaternion(transform.rotation);
            transform.rotation = vehicle_orientation(multiply_quaternion(
                rotation_vector_quaternion(scale(body.angular_velocity, step * degrees_per_radian)), rotation));
            const auto& offset = rig->second.center_of_mass_offset;
            const auto before = rotate_quaternion_vector(offset, rotation);
            const auto after = rotate_quaternion_vector(offset, euler_quaternion(transform.rotation));
            transform.position = add(transform.position, scale(subtract(before, after), 1. / meters_per_unit));
        } else {
            transform.rotation.x += static_cast<float>(body.angular_velocity.x * step * degrees_per_radian);
            transform.rotation.y += static_cast<float>(body.angular_velocity.y * step * degrees_per_radian);
            transform.rotation.z += static_cast<float>(body.angular_velocity.z * step * degrees_per_radian);
        }
        transform.position.x += body.velocity.x * step;
        transform.position.y += body.velocity.y * step;
        transform.position.z += body.velocity.z * step;
        double floor_offset = collider == world_.colliders.end() ? 0.5 :
            collider->second.half_extents.y - collider->second.center_offset.y;
        if (simulation.floor_enabled && collider != world_.colliders.end() && collider->second.physical_binding) {
            const auto center = collider_world_center(transform, collider->second);
            floor_offset = collider_world_half_extents(transform, collider->second).y + transform.position.y - center.y;
        }
        if (simulation.floor_enabled && !orbital && transform.position.y < floor_offset) {
            transform.position.y = floor_offset;
            if (body.velocity.y < 0.0F) {
                const float collider_restitution = collider == world_.colliders.end() ? body.restitution : collider->second.restitution;
                const float friction = collider == world_.colliders.end() ? 0.5F : collider->second.friction;
                body.velocity.y = -body.velocity.y * std::clamp(std::max(body.restitution, collider_restitution), 0.0F, 1.0F);
                const double floor_friction = std::max(0.0, 1.0 - static_cast<double>(friction) * step * 8.0);
                body.velocity.x *= floor_friction;
                body.velocity.z *= floor_friction;
                if (std::fabs(body.velocity.y) < 0.05F) body.velocity.y = 0.0F;
            }
        }
    }
    for(const auto& [entity,terrain]:terrain_characters_){(void)terrain;support_terrain_character(entity,step);}
    if (domain == "microscopic" || domain == "molecular") apply_thermal_motion(step);
    const auto joint_start = Clock::now();
    solve_physics_joints(step);
    if (!simulated.empty()) {
        // Carry solved motion into the next substep. Otherwise a supported
        // torso keeps accumulating downward speed, pulling the limbs back
        // into the floor. Filter projection impulses over time, especially
        // the angular corrections of short, low-inertia segments.
        const double linear_gain = 1.0 - std::exp(-step * 60.0);
        const double angular_gain = 1.0 - std::exp(-step * 20.0);
        constexpr double radians_per_degree = 0.017453292519943295;
        for (const auto& joint : simulated) {
            auto& body = *joint.body;
            const auto linear = scale(subtract(joint.transform->position, joint.position), 1.0 / step);
            const auto rotation = euler_quaternion(joint.transform->rotation);
            const auto angular = scale(quaternion_rotation_error(rotation, joint.rotation), radians_per_degree / step);
            body.velocity = add(body.velocity, scale(subtract(linear, body.velocity), linear_gain));
            body.angular_velocity = add(body.angular_velocity, scale(subtract(angular, body.angular_velocity), angular_gain));
        }
    }
    profile_.physics_joint_ms += milliseconds(joint_start, Clock::now());
    ++simulation_step_index_;
    if (orbital) return;

    const auto collision_start = Clock::now();

    struct BroadphaseProxy {
        EntityId entity;
        WorldVector3 minimum;
        WorldVector3 maximum;
        std::uint32_t layer, mask;
        bool can_move;
    };
    struct PreparedCollider {
        EntityId entity{0};
        WorldVector3 extents{};
        BroadphaseProxy proxy{};
    };
    std::vector<EntityId> collider_ids;
    collider_ids.reserve(world_.colliders.size());
    for (const auto& [entity, collider] : world_.colliders) {
        if (!collider.water && world_.transforms.contains(entity)&&world_.entity_active(entity)) collider_ids.push_back(entity);
    }
    std::sort(collider_ids.begin(), collider_ids.end());
    std::vector<PreparedCollider> prepared(collider_ids.size());
    const auto job_stats_before = job_system_->stats();
    job_system_->parallel_for(collider_ids.size(), 32, [&](std::size_t begin, std::size_t end) {
        for (std::size_t index = begin; index < end; ++index) {
            const EntityId entity = collider_ids[index];
            const auto& collider = world_.colliders.at(entity);
            const auto& transform = world_.transforms.at(entity);
            auto& output = prepared[index];
            output.entity = entity;
            output.extents = collider_world_half_extents(transform, collider);
            const auto position = collider_bounds_center(transform,collider);
            const WorldVector3 offset = subtract(position, transform.position);
            const auto joint = joint_origins.find(entity);
            const WorldVector3 previous = joint != joint_origins.end() ? joint->second : previous_positions.contains(entity) ?
                add(previous_positions.at(entity), offset) : position;
            const auto body = world_.rigid_bodies.find(entity);
            // A breakable support may be released by an earlier pair this step.
            const bool can_move = (body != world_.rigid_bodies.end() && body->second.dynamic && !body->second.kinematic) ||
                                  world_.fractures.pieces.contains(entity);
            output.proxy = {
                entity,
                {std::min(position.x, previous.x) - output.extents.x,
                 std::min(position.y, previous.y) - output.extents.y,
                 std::min(position.z, previous.z) - output.extents.z},
                {std::max(position.x, previous.x) + output.extents.x,
                 std::max(position.y, previous.y) + output.extents.y,
                 std::max(position.z, previous.z) + output.extents.z},
                collider.layer, collider.mask, can_move,
            };
        }
    });
    const auto job_stats_after = job_system_->stats();
    profile_.job_worker_count = job_stats_after.worker_count;
    profile_.job_tasks_submitted = job_stats_after.submitted;
    profile_.job_tasks_completed = job_stats_after.completed;
    profile_.job_peak_queued = job_stats_after.peak_queued;
    profile_.parallel_collider_count = job_stats_after.submitted > job_stats_before.submitted
        ? prepared.size() : 0U;
    std::unordered_map<EntityId, WorldVector3> collider_extents;
    collider_extents.reserve(prepared.size());
    std::vector<BroadphaseProxy> proxies;
    proxies.reserve(prepared.size());
    for (const auto& collider : prepared) {
        collider_extents.emplace(collider.entity, collider.extents);
        proxies.push_back(collider.proxy);
    }
    std::sort(proxies.begin(), proxies.end(), [](const BroadphaseProxy& first, const BroadphaseProxy& second) {
        return first.minimum.x != second.minimum.x ? first.minimum.x < second.minimum.x : first.entity < second.entity;
    });
    std::vector<std::uint64_t> candidates;
    candidates.reserve(collider_extents.size() * 8U);
    for (std::size_t left = 0; left < proxies.size(); ++left) {
        const auto& first = proxies[left];
        for (std::size_t right = left + 1; right < proxies.size(); ++right) {
            const auto& second = proxies[right];
            if (second.minimum.x > first.maximum.x) break;
            if ((!first.can_move && !second.can_move) ||
                (first.mask & second.layer) == 0U || (second.mask & first.layer) == 0U) continue;
            if (second.minimum.y > first.maximum.y || second.maximum.y < first.minimum.y ||
                second.minimum.z > first.maximum.z || second.maximum.z < first.minimum.z) continue;
            const EntityId minimum = std::min(first.entity, second.entity);
            const EntityId maximum = std::max(first.entity, second.entity);
            candidates.push_back((static_cast<std::uint64_t>(minimum) << 32U) | maximum);
        }
    }
    std::unordered_set<std::uint64_t> disabled_collision_pairs;
    disabled_collision_pairs.reserve(world_.physics_joints.size());
    std::unordered_map<EntityId, EntityId> attached_parent;
    for (const auto& [unused_joint_id, joint] : world_.physics_joints) {
        static_cast<void>(unused_joint_id);
        if (!joint.enabled || joint.broken || joint.collision_enabled) continue;
        const EntityId minimum = std::min(joint.first, joint.second);
        const EntityId maximum = std::max(joint.first, joint.second);
        disabled_collision_pairs.insert((static_cast<std::uint64_t>(minimum) << 32U) | maximum);
        // A short intermediate pivot can put two bodies in permanent
        // contact across a joint. Honor adjacent collision exclusions
        // through one such link on the same articulated character. Keep
        // distant limbs and explicitly collision-enabled links independent.
        if (simulated.empty() || (joint.type != PhysicsJointType::cone_twist &&
            joint.type != PhysicsJointType::hinge)) continue;
        const auto child = world_.colliders.find(joint.second);
        const auto parent = world_.colliders.find(joint.first);
        if (parent == world_.colliders.end() || child == world_.colliders.end()) continue;
        const auto binding = parent->second.physical_binding;
        if (!binding || binding > world_.physical_animation_bindings.size()) continue;
        const auto& owner = world_.physical_animation_bindings[binding-1];
        if (owner.body == joint.first && world_.belongs_to_character(child->second, joint.second, owner.character_root))
            attached_parent.emplace(joint.second, joint.first);
    }
    for (const auto& [child, parent] : attached_parent) {
        const auto ancestor = attached_parent.find(parent);
        if (ancestor == attached_parent.end()) continue;
        const auto grandparent = ancestor->second;
        disabled_collision_pairs.insert((static_cast<std::uint64_t>(std::min(child, grandparent)) << 32U) |
                                        std::max(child, grandparent));
    }
    broadphase_pairs_ = std::max(broadphase_pairs_, candidates.size());
    for (const std::uint64_t encoded : candidates) {
        const EntityId first = static_cast<EntityId>(encoded >> 32U);
        const EntityId second = static_cast<EntityId>(encoded & 0xFFFFFFFFULL);
        auto first_body = world_.rigid_bodies.find(first);
        auto second_body = world_.rigid_bodies.find(second);
        bool first_dynamic = first_body != world_.rigid_bodies.end() && first_body->second.dynamic && !first_body->second.kinematic;
        bool second_dynamic = second_body != world_.rigid_bodies.end() && second_body->second.dynamic && !second_body->second.kinematic;
        if (!first_dynamic && !second_dynamic) continue;
        auto& first_transform = world_.transforms[first];
        auto& second_transform = world_.transforms[second];
        const auto& first_collider = world_.colliders.at(first);
        const auto& second_collider = world_.colliders.at(second);
        if (disabled_collision_pairs.contains(encoded) ||
            world_.belongs_to_character(first_collider, first, second) ||
            world_.belongs_to_character(second_collider, second, first)) continue;
        if ((first_collider.mask & second_collider.layer) == 0U || (second_collider.mask & first_collider.layer) == 0U) continue;
        if (!platform_drop_through_seconds_.empty() && !first_collider.trigger && !second_collider.trigger) {
            const auto passes = [&](EntityId body, EntityId platform) {
                if (!platform_drop_through_seconds_.contains(body)) return false;
                const auto& t = world_.transforms.at(body);
                const auto& c = world_.colliders.at(body);
                const double rise = previous_positions.contains(body)
                    ? t.position.y - previous_positions.at(body).y : 0.0;
                const double foot = collider_world_center(t, c).y - collider_extents.at(body).y;
                const double top = collider_world_center(world_.transforms.at(platform),
                    world_.colliders.at(platform)).y + collider_extents.at(platform).y;
                return pass_through_platform(body, platform, foot - rise, top, rise);
            };
            if (passes(first, second) || passes(second, first)) continue;
        }
        const bool continuous_pair = previous_positions.contains(first) || previous_positions.contains(second);
        ContactManifold contact = collider_manifold(
            first_transform, first_collider, second_transform, second_collider);
        // Solving a hinge can pull an ankle through the middle of a thin
        // floor in one substep. The nearest exit would eject it underneath.
        // Keep the entry face when its centre actually crossed that face.
        if (!joint_origins.empty() && first_dynamic != second_dynamic) {
            const auto joint = joint_origins.find(first_dynamic ? first : second);
            const auto& limb = first_dynamic ? first_collider : second_collider;
            const auto& solid = first_dynamic ? second_collider : first_collider;
            if (joint != joint_origins.end() && solid.shape == ColliderShape::box &&
                limb.shape == ColliderShape::capsule && !limb.trigger && !solid.trigger) {
                const auto [pose, shape] = effective_primitive_collider(
                    first_dynamic ? first_transform : second_transform, limb);
                const auto [frame, box] = effective_primitive_collider(
                    first_dynamic ? second_transform : first_transform, solid);
                const auto basis = box_basis(frame);
                const double extent[] = {box.half_extents.x, box.half_extents.y, box.half_extents.z};
                const auto from = subtract(joint->second, frame.position);
                const auto to = subtract(pose.position, frame.position);
                for (int i = 0; i < 3; ++i) {
                    const double a = dot(from, basis[i]), b = dot(to, basis[i]);
                    // A previous contact can remain slightly embedded after
                    // finite solver iterations. Do not treat crossing the
                    // centre of a wide floor as a hit against its side.
                    if (a*b >= 0 || std::abs(a) < extent[i]-std::min(.5*extent[i],shape.radius)) continue;
                    const auto outward = scale(basis[i], a > 0 ? 1.0 : -1.0);
                    const auto u = std::max(0.0, std::abs(a)-extent[i]) / std::abs(a-b);
                    const auto p = add(from,scale(subtract(to,from),u));
                    const int j = (i+1)%3, k = (i+2)%3;
                    if (std::abs(dot(p,basis[j])) > extent[j] || std::abs(dot(p,basis[k])) > extent[k]) continue;
                    const auto [start,end] = capsule_segment(pose,shape);
                    const double depth = extent[i] + shape.radius + std::abs(b) +
                        .5*std::abs(dot(subtract(end,start),outward));
                    contact = {first_dynamic ? scale(outward,-1.0) : outward,
                               add(frame.position,p),depth,true};
                    break;
                }
            }
        }
        // An enclosing-sphere sweep must not synthesize a solid surface
        // across a mesh opening after an exact narrow-phase rejection.
        const bool rounded_mesh=(first_collider.shape==ColliderShape::triangle_mesh &&
            (second_collider.shape==ColliderShape::sphere || second_collider.shape==ColliderShape::capsule)) ||
            (second_collider.shape==ColliderShape::triangle_mesh &&
            (first_collider.shape==ColliderShape::sphere || first_collider.shape==ColliderShape::capsule));
        if (!contact.hit && continuous_pair && rounded_mesh) {
            const bool mesh_first=first_collider.shape==ColliderShape::triangle_mesh;
            const auto& mesh=mesh_first ? first_collider : second_collider;
            const auto& terrain=mesh_first ? first_transform : second_transform;
            const auto moving=mesh_first ? second : first;
            auto& body=mesh_first ? second_transform : first_transform;
            if (mesh.cooked && previous_positions.contains(moving)) {
                auto [pose,round]=effective_primitive_collider(body,mesh_first ? second_collider : first_collider);
                const auto old=previous_positions.at(moving), travel=subtract(body.position,old);
                const auto end=pose.position;
                const double distance=vector_length(travel),radius=round.radius;
                // Advance by at most the current surface separation. An
                // inflated probe measures that distance even outside contact.
                double t=0;
                for (int i=0;i<32 && t<1 && distance>1.e-9;++i) {
                    pose.position=subtract(end,scale(travel,1-t));
                    const double remaining=distance*(1-t);
                    round.radius=radius+remaining+1.e-6;
                    auto probe=rounded_mesh_manifold(pose,round,terrain,mesh);
                    if (!probe.hit) break;
                    const double gap=round.radius-probe.penetration-radius;
                    if (gap<=1.e-6) {
                        if (dot(travel,probe.normal)<=0) break;
                        if (!mesh.trigger && !first_collider.trigger && !second_collider.trigger)
                            body.position=add(old,scale(travel,t));
                        contact=probe;
                        contact.penetration=1.e-6;
                        if (mesh_first) contact.normal=scale(contact.normal,-1);
                        break;
                    }
                    t+=gap/distance;
                }
            }
        }
        if (!contact.hit && continuous_pair && !rounded_mesh) {
            const WorldVector3 first_previous = previous_positions.contains(first) ? previous_positions.at(first) : first_transform.position;
            const WorldVector3 second_previous = previous_positions.contains(second) ? previous_positions.at(second) : second_transform.position;
            const auto first_motion = subtract(first_transform.position, first_previous);
            const auto second_motion = subtract(second_transform.position, second_previous);
            const auto primitive = [](ColliderShape shape) {
                return shape == ColliderShape::sphere || shape == ColliderShape::capsule || shape == ColliderShape::box;
            };
            double time = 0.;
            if (primitive(first_collider.shape) && primitive(second_collider.shape)) {
                contact = sweep_primitives(first_transform, first_collider, first_motion,
                                           second_transform, second_collider, second_motion, time);
            } else {
                // Preserve the conservative bound for other cooked geometry.
                const auto relative_start = subtract(second_previous, first_previous);
                const auto motion = subtract(second_motion, first_motion);
                const double radius = vector_length(collider_extents.at(first)) + vector_length(collider_extents.at(second));
                const double a = dot(motion, motion), b = 2.0 * dot(relative_start, motion);
                const double c = dot(relative_start, relative_start) - radius * radius;
                const double discriminant = b * b - 4.0 * a * c;
                if (a > 1.0e-12 && discriminant >= 0.0) {
                    time = (-b - std::sqrt(discriminant)) / (2.0 * a);
                    if (time >= 0.0 && time <= 1.0) {
                        contact.normal = normalize(add(relative_start, scale(motion, time)), {1.0, 0.0, 0.0});
                        contact.point = scale(add(add(first_previous, scale(first_motion, time)),
                                                  add(second_previous, scale(second_motion, time))), 0.5);
                        contact.penetration = 1.0e-6;
                        contact.hit = true;
                    }
                }
            }
            if (contact.hit && !first_collider.trigger && !second_collider.trigger) {
                // Block only the closing component after impact. Truncating the
                // entire step at the time of impact pins an actor to a ramp lip
                // when a grazing contact repeats at the start of every step.
                const auto slide = [&](Transform& end, const WorldVector3& travel) {
                    const double inward = dot(travel, contact.normal);
                    end.position = subtract(end.position, scale(contact.normal, inward * (1.0 - time)));
                };
                if (first_dynamic) slide(first_transform, first_motion);
                if (second_dynamic) slide(second_transform, second_motion);
            }
        }
        if (!contact.hit) continue;
        ++collision_contacts_;
        const bool trigger = first_collider.trigger || second_collider.trigger;
        physics_contacts_.push_back({first, second, contact.point, contact.normal, contact.penetration, trigger});
        if (trigger) continue;
        if (first_body != world_.rigid_bodies.end()) { first_body->second.sleeping = false; first_body->second.sleep_timer = 0.0; }
        if (second_body != world_.rigid_bodies.end()) { second_body->second.sleeping = false; second_body->second.sleep_timer = 0.0; }
        double first_inverse_mass = first_dynamic ? 1.0 / std::max(1.0e-12, first_body->second.mass) : 0.0;
        double second_inverse_mass = second_dynamic ? 1.0 / std::max(1.0e-12, second_body->second.mass) : 0.0;
        const double shock = simulation.shock_propagation_factor;
        if (first_dynamic && second_dynamic && std::fabs(contact.normal.y) > 0.45) {
            if (first_transform.position.y < second_transform.position.y) first_inverse_mass *= 1.0 - shock;
            else second_inverse_mass *= 1.0 - shock;
        }
        double inverse_mass_sum = first_inverse_mass + second_inverse_mass;
        if (inverse_mass_sum <= 0.0) continue;
        const int contact_iterations = std::max(1, simulation.contact_solver_iterations);
        const double correction_fraction = 1.0 - std::pow(0.2, 1.0 / static_cast<double>(contact_iterations));
        const double resolved_fraction = 1.0 - std::pow(1.0 - correction_fraction, contact_iterations);
        // The articulated solver reprojects joint anchors next substep.
        // A full-depth push between parts of the same body would then
        // feed back as a fresh impact. Separate gradually and without
        // restitution, keeping the normal and friction response.
        const auto handle = first_collider.physical_binding;
        const bool internal = handle && handle <= world_.physical_animation_bindings.size() &&
            world_.physical_animation_bindings[handle-1].body == first &&
            world_.belongs_to_character(second_collider, second,
                world_.physical_animation_bindings[handle-1].character_root);
        const double depth = internal ? std::min(contact.penetration,
            0.25 * step / std::max(1.e-9, simulation.meters_per_world_unit)) : contact.penetration;
        const WorldVector3 correction = scale(contact.normal, depth / inverse_mass_sum * resolved_fraction);
        if (first_dynamic) first_transform.position = subtract(first_transform.position, scale(correction, first_inverse_mass));
        if (second_dynamic) second_transform.position = add(second_transform.position, scale(correction, second_inverse_mass));
        const WorldVector3 first_velocity = first_dynamic ? first_body->second.velocity : WorldVector3{};
        const WorldVector3 second_velocity = second_dynamic ? second_body->second.velocity : WorldVector3{};
        WorldVector3 relative_velocity = subtract(second_velocity, first_velocity);
        const double velocity_along_normal = dot(relative_velocity, contact.normal);
        if (velocity_along_normal >= 0.0) continue;
        const float restitution = internal ? 0.0F :
            std::clamp(std::max(first_collider.restitution, second_collider.restitution), 0.0F, 1.0F);
        double impulse_amount = -(1.0 + restitution) * velocity_along_normal / inverse_mass_sum;
        WorldVector3 impulse = scale(contact.normal, impulse_amount);
        if (!world_.fractures.pieces.empty() &&
            fracture::collide(world_, first, second, impulse, -velocity_along_normal)) {
            // The static target was released by this very contact. Both bodies
            // now participate in the normal impulse and the friction solve.
            first_dynamic = second_dynamic = true;
            first_inverse_mass = 1.0 / std::max(1.e-12, first_body->second.mass);
            second_inverse_mass = 1.0 / std::max(1.e-12, second_body->second.mass);
            inverse_mass_sum = first_inverse_mass + second_inverse_mass;
            impulse_amount = -(1.0 + restitution) * velocity_along_normal / inverse_mass_sum;
            impulse = scale(contact.normal, impulse_amount);
        }
        if (first_dynamic) first_body->second.velocity = subtract(first_body->second.velocity, scale(impulse, first_inverse_mass));
        if (second_dynamic) second_body->second.velocity = add(second_body->second.velocity, scale(impulse, second_inverse_mass));
        relative_velocity = subtract(second_dynamic ? second_body->second.velocity : WorldVector3{}, first_dynamic ? first_body->second.velocity : WorldVector3{});
        const WorldVector3 tangent_unscaled = subtract(relative_velocity, scale(contact.normal, dot(relative_velocity, contact.normal)));
        const WorldVector3 tangent = normalize(tangent_unscaled, {});
        double friction_impulse = -dot(relative_velocity, tangent) / inverse_mass_sum;
        double friction = std::sqrt(static_cast<double>(first_collider.friction) * second_collider.friction);
        if (!world_.ground_surfaces.empty())
            friction *= world_.ground_response(first).grip * world_.ground_response(second).grip;
        friction_impulse = std::clamp(friction_impulse, -impulse_amount * friction, impulse_amount * friction);
        const WorldVector3 tangent_impulse = scale(tangent, friction_impulse);
        if (first_dynamic) first_body->second.velocity = subtract(first_body->second.velocity, scale(tangent_impulse, first_inverse_mass));
        if (second_dynamic) second_body->second.velocity = add(second_body->second.velocity, scale(tangent_impulse, second_inverse_mass));
    }
    for (auto& [entity, body] : world_.rigid_bodies) {
        // A steady input may add less than the sleep threshold per substep.
        // Let it accumulate instead of repeatedly zeroing the first impulse.
        const bool powered = !world_.vehicle_rigs.empty() && world_.vehicle_rigs.contains(entity)
            && world_.vehicle_rigs.at(entity).throttle != 0.;
        if (!body.dynamic || body.kinematic || !body.allow_sleep || powered) {
            body.sleep_timer = 0.0;
            body.sleeping = false;
            continue;
        }
        if (vector_length(body.velocity) <= simulation.sleep_linear_threshold &&
            vector_length(body.angular_velocity) <= simulation.sleep_angular_threshold) {
            body.sleep_timer += step;
            if (body.sleep_timer >= simulation.sleep_delay_seconds) {
                body.sleeping = true;
                body.velocity = {};
                body.angular_velocity = {};
            }
        } else {
            body.sleep_timer = 0.0;
            body.sleeping = false;
        }
    }
    profile_.physics_collision_ms += milliseconds(collision_start, Clock::now());
}

const std::vector<PhysicsContact>& Runtime::physics_contacts() const noexcept { return physics_contacts_; }

bool Runtime::pass_through_platform(EntityId body, EntityId platform,
                                    double previous_foot, double top, double rise) const {
    if (!platform_drop_through_seconds_.contains(body)) return false;
    const auto role = world_.roles.find(platform);
    if (role == world_.roles.end() || role->second != "drop_through_platform") return false;
    return platform_drop_through_seconds_.at(body) > 0.0 || rise > 1.0e-5 || previous_foot < top - 0.04;
}

bool Runtime::character_has_ground_support(EntityId entity, double probe_distance, EntityId* support) const {
    if (support) *support = 0;
    const auto found = [&](EntityId id) { if (support) *support = id; return true; };
    if (!world_.transforms.contains(entity) || !world_.colliders.contains(entity)) return false;
    if (const auto terrain = terrain_characters_.find(entity);
        terrain != terrain_characters_.end() && terrain->second.grounded) return found(terrain->second.support);

    // Contact normals are stored from the first entity toward the second.
    // Reorient them toward the character before deciding whether a contact is
    // walkable; position-only checks incorrectly treated nearby walls and
    // undersides as floors.
    for (const auto& contact : physics_contacts_) {
        if (contact.trigger) continue;
        WorldVector3 support_normal{};
        if (contact.first == entity) support_normal = scale(contact.normal, -1.0);
        else if (contact.second == entity) support_normal = contact.normal;
        else continue;
        if (support_normal.y > 0.45) return found(contact.first == entity ? contact.second : contact.first);
    }

    const auto& transform = world_.transforms.at(entity);
    const auto& collider = world_.colliders.at(entity);
    const WorldVector3 offset = collider.world_up
        ? collider.center_offset : rotate_local_vector(collider.center_offset, transform.rotation);
    const WorldVector3 center = add(transform.position, offset);
    double distance = std::clamp(probe_distance, 0.03, 0.5);
    if (const auto body = world_.rigid_bodies.find(entity);
        body != world_.rigid_bodies.end() && body->second.velocity.y < 0.0)
        distance = std::min(distance, 0.045);
    if (collider.shape == ColliderShape::capsule) {
        PhysicsSweepHit hit{};
        if (sweep_capsule(
                center, {0.0, -distance, 0.0}, collider.radius, collider.half_height,
                hit, collider.mask, entity, true) && hit.normal.y > 0.45) return found(hit.entity);
    } else {
        const double foot = center.y - collider.half_extents.y;
        PhysicsRayHit hit{};
        if (raycast(
                {center.x, foot + 0.02, center.z}, {0.0, -1.0, 0.0}, distance + 0.02,
                hit, collider.mask, entity, true) && hit.normal.y > 0.45) return found(hit.entity);
    }
    if (!world_.simulation_settings.floor_enabled) return false;
    return center.y - collider.half_extents.y <= std::min(distance, 0.08);
}

const std::vector<PhysicsJointDiagnostic>& Runtime::physics_joint_diagnostics() const noexcept {
    return physics_joint_diagnostics_;
}

bool Runtime::navigation_point_blocked(EntityId actor, const WorldVector3& point) const {
    if (!std::isfinite(point.x) || !std::isfinite(point.y) || !std::isfinite(point.z))
        throw std::invalid_argument("Navigation occupancy queries require a finite world point.");
    return navigation_point_is_blocked(world_, actor, point);
}

bool Runtime::project_navigation_point(
    EntityId actor, const WorldVector3& point, double search_radius,
    WorldVector3& projected_point) const {
    if (!std::isfinite(point.x) || !std::isfinite(point.y) || !std::isfinite(point.z) ||
        !std::isfinite(search_radius) || search_radius < 0.0)
        throw std::invalid_argument(
            "Navigation projection requires a finite world point and non-negative search radius.");
    const auto& settings = world_.navigation_settings;
    if (!settings.enabled || settings.cell_size <= 0.0) return false;
    if (!navigation_point_is_blocked(world_, actor, point)) {
        projected_point = point;
        return true;
    }
    const std::size_t columns = static_cast<std::size_t>(std::max(
        1.0, std::ceil((settings.maximum_x - settings.minimum_x) / settings.cell_size)));
    const std::size_t rows = static_cast<std::size_t>(std::max(
        1.0, std::ceil((settings.maximum_z - settings.minimum_z) / settings.cell_size)));
    const auto minimum_cell = [](double value, double minimum, double cell_size) {
        return static_cast<long long>(std::floor((value - minimum) / cell_size));
    };
    const long long minimum_x = std::max<long long>(
        0, minimum_cell(point.x - search_radius, settings.minimum_x, settings.cell_size));
    const long long maximum_x = std::min<long long>(
        static_cast<long long>(columns) - 1,
        minimum_cell(point.x + search_radius, settings.minimum_x, settings.cell_size));
    const long long minimum_z = std::max<long long>(
        0, minimum_cell(point.z - search_radius, settings.minimum_z, settings.cell_size));
    const long long maximum_z = std::min<long long>(
        static_cast<long long>(rows) - 1,
        minimum_cell(point.z + search_radius, settings.minimum_z, settings.cell_size));
    bool found = false;
    double best_distance_squared = std::numeric_limits<double>::infinity();
    for (long long z = minimum_z; z <= maximum_z; ++z)
        for (long long x = minimum_x; x <= maximum_x; ++x) {
            const WorldVector3 candidate{
                settings.minimum_x + (static_cast<double>(x) + 0.5) * settings.cell_size,
                point.y,
                settings.minimum_z + (static_cast<double>(z) + 0.5) * settings.cell_size,
            };
            const double delta_x = candidate.x - point.x;
            const double delta_z = candidate.z - point.z;
            const double distance_squared = delta_x * delta_x + delta_z * delta_z;
            if (distance_squared > search_radius * search_radius + 1.0e-12 ||
                navigation_point_is_blocked(world_, actor, candidate) ||
                distance_squared >= best_distance_squared)
                continue;
            projected_point = candidate;
            best_distance_squared = distance_squared;
            found = true;
        }
    return found;
}

std::vector<EntityId> Runtime::overlap_capsule(
    const WorldVector3& position, double radius, double half_height,
    std::uint32_t layer_mask, EntityId ignored_entity, bool ignore_triggers) const {
    if (!std::isfinite(position.x) || !std::isfinite(position.y) || !std::isfinite(position.z) ||
        !std::isfinite(radius) || !std::isfinite(half_height) || radius <= 0.0 || half_height < 0.0)
        throw std::invalid_argument("Capsule overlap requires a finite position and positive dimensions.");
    Collider query{};
    query.shape = ColliderShape::capsule;
    query.radius = radius;
    query.half_height = half_height;
    query.half_extents = {radius, radius + half_height, radius};
    query.world_up = true;
    Transform query_transform{};
    query_transform.position = position;
    const WorldVector3 query_extents{radius, radius + half_height, radius};
    std::vector<EntityId> result;
    for (const auto& [entity, collider] : world_.colliders) {
        if (entity == ignored_entity || world_.belongs_to_character(collider, entity, ignored_entity) ||
            collider.water || (ignore_triggers && collider.trigger) ||
            (collider.layer & layer_mask) == 0U || !world_.transforms.contains(entity) ||
            !world_.entity_active(entity)) continue;
        const Transform& obstacle_transform = world_.transforms.at(entity);
        const WorldVector3 obstacle_center = collider_bounds_center(obstacle_transform, collider);
        const WorldVector3 obstacle_extents = collider_world_half_extents(obstacle_transform, collider);
        if (std::fabs(position.x - obstacle_center.x) > query_extents.x + obstacle_extents.x ||
            std::fabs(position.y - obstacle_center.y) > query_extents.y + obstacle_extents.y ||
            std::fabs(position.z - obstacle_center.z) > query_extents.z + obstacle_extents.z)
            continue;
        if (collider_manifold(query_transform, query, obstacle_transform, collider).hit)
            result.push_back(entity);
    }
    std::sort(result.begin(), result.end());
    return result;
}

bool Runtime::sweep_capsule(
    const WorldVector3& start, const WorldVector3& delta, double radius, double half_height,
    PhysicsSweepHit& hit, std::uint32_t layer_mask, EntityId ignored_entity,
    bool ignore_triggers) const {
    hit = {};
    if (!std::isfinite(start.x) || !std::isfinite(start.y) || !std::isfinite(start.z) ||
        !std::isfinite(delta.x) || !std::isfinite(delta.y) || !std::isfinite(delta.z) ||
        !std::isfinite(radius) || !std::isfinite(half_height) || radius <= 0.0 || half_height < 0.0)
        throw std::invalid_argument("Capsule sweep requires finite vectors and positive dimensions.");

    Collider query{};
    query.shape = ColliderShape::capsule;
    query.radius = radius;
    query.half_height = half_height;
    query.half_extents = {radius, radius + half_height, radius};
    query.world_up = true;
    const WorldVector3 end = add(start, delta);
    const WorldVector3 query_extents{radius, radius + half_height, radius};
    const WorldVector3 sweep_min{
        std::min(start.x, end.x) - query_extents.x,
        std::min(start.y, end.y) - query_extents.y,
        std::min(start.z, end.z) - query_extents.z};
    const WorldVector3 sweep_max{
        std::max(start.x, end.x) + query_extents.x,
        std::max(start.y, end.y) + query_extents.y,
        std::max(start.z, end.z) + query_extents.z};
    // A held item travels with its bearer. Ignore it only for that bearer's
    // sweep, keeping collisions for other actors and drop-zone overlaps.
    const auto held = xr_grabbed_entities_.find(ignored_entity);
    const EntityId carried = held == xr_grabbed_entities_.end() ? 0U : held->second;
    std::vector<EntityId> candidates;
    candidates.reserve(world_.colliders.size());
    for (const auto& [entity, collider] : world_.colliders) {
        if (entity == ignored_entity || entity == carried || world_.belongs_to_character(collider, entity, ignored_entity) ||
            collider.water || (ignore_triggers && collider.trigger) ||
            (collider.layer & layer_mask) == 0U || !world_.transforms.contains(entity) ||
            !world_.entity_active(entity))
            continue;
        const Transform& obstacle_transform = world_.transforms.at(entity);
        const WorldVector3 obstacle_center = collider_bounds_center(obstacle_transform, collider);
        const WorldVector3 obstacle_extents = collider_world_half_extents(obstacle_transform, collider);
        if (obstacle_center.x + obstacle_extents.x < sweep_min.x ||
            obstacle_center.y + obstacle_extents.y < sweep_min.y ||
            obstacle_center.z + obstacle_extents.z < sweep_min.z ||
            obstacle_center.x - obstacle_extents.x > sweep_max.x ||
            obstacle_center.y - obstacle_extents.y > sweep_max.y ||
            obstacle_center.z - obstacle_extents.z > sweep_max.z)
            continue;
        if (pass_through_platform(ignored_entity, entity, start.y - query_extents.y,
                                  obstacle_center.y + obstacle_extents.y, delta.y)) continue;
        candidates.push_back(entity);
    }
    std::sort(candidates.begin(), candidates.end());

    struct QueryContact { EntityId entity{0}; ContactManifold manifold{}; };
    const auto contact_at = [&](const WorldVector3& position) {
        QueryContact best{};
        Transform query_transform{};
        query_transform.position = position;
        for (const EntityId entity : candidates) {
            const ContactManifold candidate = collider_manifold(
                query_transform, query, world_.transforms.at(entity), world_.colliders.at(entity));
            if (!candidate.hit) continue;
            if (best.entity == 0U || candidate.penetration > best.manifold.penetration + 1.0e-12 ||
                (std::fabs(candidate.penetration - best.manifold.penetration) <= 1.0e-12 && entity < best.entity))
                best = {entity, candidate};
        }
        return best;
    };
    const auto write_hit = [&](const QueryContact& contact, double fraction, bool start_penetrating) {
        hit.entity = contact.entity;
        hit.point = contact.manifold.point;
        hit.normal = scale(contact.manifold.normal, -1.0);
        hit.fraction = std::clamp(fraction, 0.0, 1.0);
        hit.distance = vector_length(delta) * hit.fraction;
        hit.penetration = contact.manifold.penetration;
        hit.start_penetrating = start_penetrating;
    };

    const QueryContact initial = contact_at(start);
    if (initial.entity != 0U) {
        write_hit(initial, 0.0, true);
        return true;
    }
    const double distance = vector_length(delta);
    if (distance <= 1.0e-12 || candidates.empty()) return false;

    // Character movement is short-range and frame-local. Sampling at a fraction
    // of capsule radius gives stable broad coverage; binary refinement makes the
    // final impact independent of the sample spacing.
    const double sample_distance = std::max(0.005, std::min(0.05, radius * 0.2));
    const int sample_count = std::clamp(
        static_cast<int>(std::ceil(distance / sample_distance)), 1, 1024);
    double previous_fraction = 0.0;
    for (int sample = 1; sample <= sample_count; ++sample) {
        const double fraction = static_cast<double>(sample) / static_cast<double>(sample_count);
        const QueryContact contact = contact_at(add(start, scale(delta, fraction)));
        if (contact.entity == 0U) {
            previous_fraction = fraction;
            continue;
        }
        double low = previous_fraction;
        double high = fraction;
        QueryContact refined = contact;
        for (int iteration = 0; iteration < 18; ++iteration) {
            const double middle = 0.5 * (low + high);
            const QueryContact middle_contact = contact_at(add(start, scale(delta, middle)));
            if (middle_contact.entity == 0U) low = middle;
            else { high = middle; refined = middle_contact; }
        }
        write_hit(refined, high, false);
        return true;
    }
    return false;
}

CharacterMoveResult Runtime::move_capsule(
    const WorldVector3& start, const WorldVector3& desired_delta,
    double radius, double half_height, double skin_width, int maximum_iterations,
    std::uint32_t layer_mask, EntityId ignored_entity) const {
    if (!std::isfinite(skin_width) || skin_width < 0.0)
        throw std::invalid_argument("Character move skin width must be finite and nonnegative.");
    CharacterMoveResult result{};
    result.position = start;
    result.remaining_delta = desired_delta;
    const int iteration_limit = std::clamp(maximum_iterations, 1, 16);
    for (int iteration = 0; iteration < iteration_limit; ++iteration) {
        const double remaining_distance = vector_length(result.remaining_delta);
        if (remaining_distance <= 1.0e-9) { result.remaining_delta = {}; break; }
        ++result.iterations;
        PhysicsSweepHit hit{};
        if (!sweep_capsule(result.position, result.remaining_delta, radius, half_height, hit,
                           layer_mask, ignored_entity, true)) {
            result.position = add(result.position, result.remaining_delta);
            result.remaining_delta = {};
            break;
        }
        result.hits.push_back(hit);
        result.started_penetrating = result.started_penetrating || hit.start_penetrating;
        if (hit.start_penetrating) {
            result.position = add(result.position, scale(hit.normal, hit.penetration + skin_width));
            continue;
        }
        const double safe_fraction = std::max(0.0, hit.fraction - skin_width / remaining_distance);
        result.position = add(result.position, scale(result.remaining_delta, safe_fraction));
        result.position = add(result.position, scale(hit.normal, skin_width));
        WorldVector3 leftover = scale(result.remaining_delta, 1.0 - safe_fraction);
        const double into_surface = dot(leftover, hit.normal);
        if (into_surface < 0.0) leftover = subtract(leftover, scale(hit.normal, into_surface));
        result.remaining_delta = leftover;
    }
    return result;
}

bool Runtime::raycast(const WorldVector3& origin, const WorldVector3& direction, double maximum_distance,
                      PhysicsRayHit& hit, std::uint32_t layer_mask, EntityId ignored_entity,
                      bool ignore_triggers) const {
    return raycast_surface(origin, direction, maximum_distance, hit, layer_mask, ignored_entity, ignore_triggers, false);
}

bool Runtime::raycast_surface(const WorldVector3& origin, const WorldVector3& direction, double maximum_distance,
                              PhysicsRayHit& hit, std::uint32_t layer_mask, EntityId ignored_entity,
                              bool ignore_triggers, bool static_only) const {
    const WorldVector3 ray = normalize(direction, {});
    if (vector_length(ray) <= 1.0e-12 || maximum_distance < 0.0) return false;
    bool found = false;
    double closest = maximum_distance;
    for (const auto& [entity, collider] : world_.colliders) {
        if (static_only) {
            const auto rigid = world_.rigid_bodies.find(entity);
            if (rigid != world_.rigid_bodies.end() && (rigid->second.dynamic || rigid->second.kinematic))
                continue;
        }
        if (entity == ignored_entity || world_.belongs_to_character(collider, entity, ignored_entity) ||
            collider.water || (ignore_triggers && collider.trigger) ||
            (collider.layer & layer_mask) == 0U ||
            !world_.transforms.contains(entity) || !world_.entity_active(entity)) continue;
        const auto& transform = world_.transforms.at(entity);
        const auto [effective_transform, effective_collider] =
            effective_primitive_collider(transform, collider);
        if (collider.shape==ColliderShape::triangle_mesh && collider.cooked) {
            const auto& mesh=*collider.cooked;
            if (ray.x==0 && ray.z==0 && terrain_meshes_.matches(entity,transform,collider)) {
                terrain_meshes_.visit(origin.x,origin.z,[&](const CrowdFloor& face) {
                    double y;
                    if (entity!=face.entity || !face.supports(origin.x,origin.z,y)) return;
                    const double t=(y-origin.y)/ray.y;
                    if (t<0 || t>closest) return;
                    closest=t;
                    hit={entity,{origin.x,y,origin.z},ray.y>0 ? scale(face.normal,-1) : face.normal,t};
                    found=true;
                });
                continue;
            }
            // Uncached and nonvertical queries use the same cooked triangles,
            // never the enclosing box across a gap or under an overpass.
            auto frame=transform;
            frame.position=collider_world_center(transform,collider);
            const auto axes=box_basis(frame);
            const auto unrotate=[&](WorldVector3 v) {
                return WorldVector3{dot(v,axes[0]),dot(v,axes[1]),dot(v,axes[2])};
            };
            const auto local_ray=unrotate(ray), local_origin=unrotate(subtract(origin,frame.position));
            const auto scaled=[&](std::size_t i) {
                const auto& v=mesh.vertices[i];
                return WorldVector3{v.x*frame.scale.x,v.y*frame.scale.y,v.z*frame.scale.z};
            };
            for (const auto& tri:mesh.triangles) {
                const auto a=scaled(tri[0]), u=subtract(scaled(tri[1]),a), v=subtract(scaled(tri[2]),a);
                const auto h=cross(local_ray,v);
                const double det=dot(u,h);
                if (std::abs(det)<1.e-13) continue;
                const auto delta=subtract(local_origin,a);
                const double s=dot(delta,h)/det;
                if (s< -1.e-8 || s>1.00000001) continue;
                const auto q=cross(delta,u);
                const double r=dot(local_ray,q)/det;
                if (r< -1.e-8 || s+r>1.00000001) continue;
                const double t=dot(v,q)/det;
                if (t<0 || t>closest) continue;
                const auto n=normalize(cross(u,v),{0,1,0});
                closest=t;
                hit={entity,add(origin,scale(ray,t)),rotate_local_vector(det<0 ? scale(n,-1) : n,frame.rotation),t};
                found=true;
            }
            continue;
        }
        const auto center = collider_world_center(transform, collider);
        double near_distance = 0.0;
        double far_distance = closest;
        WorldVector3 normal{};
        const bool oriented=effective_collider.shape==ColliderShape::box;
        const auto basis=box_basis(effective_transform);
        const auto relative=subtract(origin,center);
        const double origins[3] = {oriented?dot(relative,basis[0]):origin.x, oriented?dot(relative,basis[1]):origin.y, oriented?dot(relative,basis[2]):origin.z};
        const double directions[3] = {oriented?dot(ray,basis[0]):ray.x, oriented?dot(ray,basis[1]):ray.y, oriented?dot(ray,basis[2]):ray.z};
        const double centers[3] = {oriented?0.0:center.x, oriented?0.0:center.y, oriented?0.0:center.z};
        const auto world_extents=oriented ? effective_collider.half_extents :
            collider_world_half_extents(transform, collider);
        const double extents[3] = {world_extents.x, world_extents.y, world_extents.z};
        bool intersects = true;
        int near_axis = -1;
        double near_sign = 0.0;
        for (int axis = 0; axis < 3; ++axis) {
            if (std::fabs(directions[axis]) <= 1.0e-12) {
                if (origins[axis] < centers[axis] - extents[axis] || origins[axis] > centers[axis] + extents[axis]) intersects = false;
                continue;
            }
            double first = (centers[axis] - extents[axis] - origins[axis]) / directions[axis];
            double second = (centers[axis] + extents[axis] - origins[axis]) / directions[axis];
            double sign = -1.0;
            if (first > second) { std::swap(first, second); sign = 1.0; }
            if (first > near_distance) { near_distance = first; near_axis = axis; near_sign = sign; }
            far_distance = std::min(far_distance, second);
            if (near_distance > far_distance) intersects = false;
        }
        if (!intersects || near_distance < 0.0 || near_distance > closest) continue;
        closest = near_distance;
        if (near_axis == 0) normal.x = near_sign;
        else if (near_axis == 1) normal.y = near_sign;
        else if (near_axis == 2) normal.z = near_sign;
        if(oriented)normal=add(add(scale(basis[0],normal.x),scale(basis[1],normal.y)),scale(basis[2],normal.z));
        hit = {entity, add(origin, scale(ray, closest)), normal, closest};
        found = true;
    }
    return found;
}

namespace {

constexpr std::size_t kMaximumSaveBytes = 16U * 1024U * 1024U;

// Unknown formats may be valid checkpoints from a different player. Only a
// missing or damaged *known* format can participate in ordinary crash recovery.
bool read_validated_save_file(const std::filesystem::path& candidate, std::string& payload,
                              std::string& protected_file) {
    std::error_code size_error;
    const auto reject = [&](const char* reason) {
        protected_file = std::string(reason) + ": " + path_utf8(candidate);
        return false;
    };
    if (!std::filesystem::exists(candidate, size_error))
        return size_error ? reject("Cannot inspect save file") : false;
    const auto size = std::filesystem::file_size(candidate, size_error);
    if (size_error || size > kMaximumSaveBytes) return reject("Cannot inspect save file");
    if (size == 0) return false;
    std::ifstream input(candidate, std::ios::binary);
    if (!input) return reject("Cannot read save file");
    payload.resize(static_cast<std::size_t>(size));
    input.read(payload.data(), static_cast<std::streamsize>(size));
    if (!input) return reject("Cannot read save file");
    const auto header_end = payload.find('\n');
    const std::string_view bytes(payload);
    const auto header = bytes.substr(0, header_end);
    if (header != "TCSAVE\t1" && header != "TCSAVE\t2" && header != "TCSAVE\t3")
        return reject("Unsupported save game format");
    if (header_end == std::string::npos) return false;
    for (auto start = header_end + 1; start < bytes.size();) {
        const auto end = bytes.find('\n', start);
        const auto line = bytes.substr(start, end - start);
        const auto tab = line.find('\t');
        // A partial line at EOF may be a torn write, with no complete tag.
        if (tab == std::string_view::npos && end == std::string_view::npos) break;
        const auto tag = line.substr(0, tab);
        const bool known = tag == "VAR" ||
            (header == "TCSAVE\t1" && tag == "POS") ||
            (header == "TCSAVE\t2" && tag == "BODY") ||
            (header == "TCSAVE\t3" && (tag == "SCENE" || tag == "BODY" || tag == "JOINTSTATE" ||
                tag == "GEARSTATE" || tag == "WHEELSTATE" || tag == "REMOVED" ||
                tag == "SPAWN" || tag == "INVENTORY" || tag == "CHECKSUM"));
        if (!known && !tag.empty() && tag != "\r") return reject("Unsupported save game record");
        if (end == std::string_view::npos) break;
        start = end + 1;
    }
    if (payload.back() != '\n') return false;
    if (header == "TCSAVE\t1" || header == "TCSAVE\t2") return true;
    const auto footer_start = payload.rfind("CHECKSUM\t");
    if (footer_start == std::string::npos || footer_start == 0 || payload[footer_start - 1] != '\n') return false;
    const auto footer = payload.substr(footer_start + 9);
    if (footer.size() != 17 || footer.back() != '\n') return false;
    std::uint64_t actual = 1469598103934665603ULL;
    for (std::size_t index = 0; index < footer_start; ++index)
        actual = (actual ^ static_cast<unsigned char>(payload[index])) * 1099511628211ULL;
    std::ostringstream expected;
    expected.imbue(std::locale::classic());
    expected << std::hex << std::setw(16) << std::setfill('0') << actual;
    if (footer.substr(0, 16) != expected.str()) return false;
    payload.resize(footer_start);
    return true;
}

bool valid_encoded_save_name(const std::string& value) {
    for (std::size_t index = 0; index < value.size(); ++index) {
        if (value[index] != '%') continue;
        if (index + 2 >= value.size() ||
            std::isxdigit(static_cast<unsigned char>(value[index + 1])) == 0 ||
            std::isxdigit(static_cast<unsigned char>(value[index + 2])) == 0) return false;
        index += 2;
    }
    return true;
}

struct SavedInventory {
    std::unordered_map<std::string, int> counts, kind_counts;
    std::unordered_map<std::string, std::string> kinds;
    std::vector<std::string> quick;
    std::string equipped;
    std::size_t active{};
    double cooldown{};
};

// One owner per record. Quick items precede storage-only items in slot order.
bool read_inventory(const std::vector<std::string>& row, SavedInventory& state) {
    if (row.size() < 10 || (row.size() - 6) % 4 != 0 || row[1].empty() ||
        !valid_encoded_save_name(row[2])) return false;
    const auto integer = [](const std::string& value, auto& out) {
        const auto end = value.data() + value.size();
        const auto result = std::from_chars(value.data(), end, out);
        return result.ec == std::errc{} && result.ptr == end;
    };
    state.equipped = decode(row[2]);
    std::size_t quick_count{}, used{};
    state.cooldown = std::stod(row[4], &used);
    if (!integer(row[3], state.active) || !integer(row[5], quick_count) ||
        quick_count > (row.size() - 6) / 4 || state.active >= std::max<std::size_t>(quick_count, 1) ||
        used != row[4].size() || !std::isfinite(state.cooldown) || state.cooldown < 0.) return false;
    for (std::size_t i = 6; i < row.size(); i += 4) {
        if (row[i].empty() || row[i+1].empty() || !valid_encoded_save_name(row[i]) ||
            !valid_encoded_save_name(row[i+1])) return false;
        const auto id = decode(row[i]), kind = decode(row[i+1]);
        int count{}, ammo{};
        if (!integer(row[i+2], count) || !integer(row[i+3], ammo) || count < 0 || ammo < 0 ||
            count > std::numeric_limits<int>::max() - state.kind_counts[kind] ||
            !state.counts.emplace(id, count).second) return false;
        if (kind == "gun" && !state.counts.emplace(id + ".ammo", ammo).second) return false;
        state.kinds.emplace(id, kind);
        state.kind_counts[kind] += count;
        if (state.quick.size() < quick_count) state.quick.push_back(id);
    }
    return state.equipped.empty() || state.kinds.contains(state.equipped);
}

bool valid_save_records(const std::string& payload) {
    try {
        std::istringstream stream(payload);
        std::string line;
        std::getline(stream, line);
        const bool legacy_v1 = line == "TCSAVE\t1";
        const bool legacy_v2 = line == "TCSAVE\t2";
        if (!legacy_v1 && !legacy_v2 && line != "TCSAVE\t3") return false;
        std::unordered_set<std::string> seen_records;
        std::size_t record_count = 0;
        while (std::getline(stream, line)) {
            if (!line.empty() && line.back() == '\r') line.pop_back();
            const auto row = fields(line);
            const bool shape_valid =
                (row[0] == "VAR" && row.size() == 3) ||
                (!legacy_v1 && !legacy_v2 && row[0] == "SCENE" && row.size() == 2) ||
                (legacy_v1 && row[0] == "POS" && row.size() == 5) ||
                (legacy_v2 && row[0] == "BODY" && row.size() == 17) ||
                (!legacy_v1 && !legacy_v2 &&
                 (((row[0] == "REMOVED" || row[0] == "SPAWN") && row.size() == 2 && !row[1].empty()) ||
                  (row[0] == "INVENTORY" && row.size() >= 10) ||
                  (row[0] == "BODY" && (row.size() == 17 || row.size() == 23)) ||
                  (row[0] == "WHEELSTATE" && (row.size() == 6 || row.size() == 7)) ||
                  (row[0] == "GEARSTATE" && (row.size() == 5 || row.size() == 6)) ||
                  (row[0] == "JOINTSTATE" && (row.size() == 4 || row.size() == 10))));
            if (!shape_valid) return false;
            if (row[0] != "SCENE" && !valid_encoded_save_name(row[1])) return false;
            std::string record_key = row[0] == "SCENE" ? "SCENE" : row[0] + "\t" + decode(row[1]);
            if (row[0] == "WHEELSTATE") {
                if (!valid_encoded_save_name(row[2])) return false;
                record_key = encode(record_key) + "\t" + encode(decode(row[2]));
            }
            if (!seen_records.insert(record_key).second) return false;
            if (row[0] == "INVENTORY") {
                SavedInventory state;
                if (!read_inventory(row, state)) return false;
                continue;
            }
            if (row[0] == "SCENE" &&
                (row[1].size() != 24 || !std::all_of(row[1].begin(), row[1].end(), [](unsigned char ch) {
                    return std::isxdigit(ch) != 0;
                }))) return false;
            ++record_count;
            if (row[0] == "SCENE") continue;
            const std::size_t first_numeric = row[0] == "JOINTSTATE" ? 4U : row[0] == "WHEELSTATE" ? 3U : 2U;
            for (std::size_t index = first_numeric; index < row.size(); ++index) {
                if (row[0] == "BODY" && (index == 20U || index == 21U)) {
                    if (row[index] != "0" && row[index] != "1") return false;
                    continue;
                }
                std::size_t used = 0;
                const double value = std::stod(row[index], &used);
                if (used != row[index].size() || !std::isfinite(value)) return false;
                if (row[0] == "WHEELSTATE" && index == 6U && (value < 0. || value > 1.)) return false;
                if (row[0] == "BODY" && index >= 5U && index <= 10U) {
                    const float narrowed = std::stof(row[index]);
                    if (!std::isfinite(narrowed)) return false;
                }
            }
            if (row[0] == "JOINTSTATE" &&
                ((row[2] != "0" && row[2] != "1") ||
                 (row[3] != "0" && row[3] != "1"))) return false;
        }
        for (const auto& key : seen_records) {
            if (key.starts_with("REMOVED\t") && seen_records.contains("BODY\t" + key.substr(8))) return false;
            if (key.starts_with("SPAWN\t") && !seen_records.contains("BODY\t" + key.substr(6))) return false;
            if (key.starts_with("INVENTORY\t") && !seen_records.contains("BODY\t" + key.substr(10))) return false;
        }
        return record_count != 0 || (!legacy_v1 && !legacy_v2);
    } catch (const std::exception&) {
        return false;
    }
}

bool save_records_match_scene(const std::string& payload, const std::string& scene_id) {
    std::istringstream stream(payload);
    std::string line;
    while (std::getline(stream, line)) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        const auto row = fields(line);
        if (row.size() == 2 && row[0] == "SCENE") {
            return row[1].size() == scene_id.size() &&
                std::equal(row[1].begin(), row[1].end(), scene_id.begin(),
                           [](unsigned char left, unsigned char right) {
                               return std::tolower(left) == std::tolower(right);
                           });
        }
    }
    return true; // A pre-binding save has no scene identity to compare.
}

bool compatible_gear_state(const std::vector<std::string>& row, const World& world) {
    const auto rig = world.vehicle_rigs.find(world.find_entity(decode(row[1])));
    if (rig == world.vehicle_rigs.end() || !rig->second.drivetrain) return false;
    const auto& drive = *rig->second.drivetrain;
    if ((row.size() != 5 && row.size() != 6) || (row.size() == 6 &&
        (!rig->second.traction_control || !(real_number(row, 5) >= 0. && real_number(row, 5) <= 1.)))) return false;
    const auto gear = real_number(row, 2), rpm = real_number(row, 3), remaining = real_number(row, 4);
    return (gear == -1. || (gear >= 1. && gear <= drive.forward_gears.size() && gear == std::floor(gear))) &&
           rpm >= 0. && rpm <= drive.redline_rpm && remaining >= 0. && remaining <= drive.shift_time + 1.e-6;
}

bool save_records_reference_missing_scene_state(
    const std::string& payload, const World& world,
    const std::unordered_set<std::string>& scene_entities,
    const std::unordered_set<std::string>& spawn_names) {
    // A legacy unbound save must not silently discard state while migrating
    // into an identified scene. Unidentified legacy worlds retain their old
    // permissive loading behavior.
    if (world.scene_id.empty() && payload.find("\nSCENE\t") == std::string::npos) return false;
    std::istringstream stream(payload);
    std::string line;
    while (std::getline(stream, line)) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        const auto row = fields(line);
        if (row[0] == "REMOVED" && !scene_entities.contains(decode(row[1]))) return true;
        if (row[0] == "SPAWN" && !spawn_names.contains(decode(row[1]))) return true;
        if (row.size() >= 2 && (row[0] == "POS" || row[0] == "BODY")) {
            const auto name = decode(row[1]);
            const auto entity = world.find_entity(name);
            if (!scene_entities.contains(name) && !spawn_names.contains(name) &&
                (entity == 0U || !world.transforms.contains(entity))) return true;
        }
        if (row[0] == "GEARSTATE" && !compatible_gear_state(row, world)) return true;
        if ((row.size() == 6 || row.size() == 7) && row[0] == "WHEELSTATE") {
            const auto rig = world.vehicle_rigs.find(world.find_entity(decode(row[1])));
            const auto key = decode(row[2]);
            if (rig == world.vehicle_rigs.end() || std::none_of(rig->second.wheels.begin(), rig->second.wheels.end(),
                [&](const VehicleWheel& wheel) { return wheel.wheel_id == key; })) return true;
        }
        if (row.size() >= 2 && row[0] == "JOINTSTATE" &&
            !world.physics_joints.contains(decode(row[1]))) return true;
    }
    return false;
}

}  // namespace

bool Runtime::save(const std::filesystem::path& path, std::string& error) const {
    std::ostringstream stream;
    stream.imbue(std::locale::classic());
    stream << std::setprecision(17);
    stream << "TCSAVE\t3\n";
    if (!world_.scene_id.empty()) stream << "SCENE\t" << world_.scene_id << '\n';
    for (const auto& [name, value] : world_.variables) stream << "VAR\t" << encode(name) << '\t' << value << '\n';
    for (const auto& name : scene_entities_)
        if (!world_.find_entity(name)) stream << "REMOVED\t" << encode(name) << '\n';
    for (const auto entity : world_.entities()) {
        const auto& name = world_.name(entity);
        if (graph_spawn_names_.contains(name)) stream << "SPAWN\t" << encode(name) << '\n';
        else if (!scene_manifest_.empty() && !scene_entities_.contains(name)) {
            // Transient projectiles, hit marks and detached fragments do not
            // have a scene definition from which a fresh player can load them.
            continue;
        }
        const auto kinds = gameplay_item_kinds_.find(entity);
        if (kinds != gameplay_item_kinds_.end() && !kinds->second.empty()) {
            const auto equipped = gameplay_equipped_items_.find(entity);
            const auto active = gameplay_active_quick_item_indices_.find(entity);
            const auto cooldown = gameplay_item_action_cooldowns_.find(entity);
            const auto quick = gameplay_quick_item_order_.find(entity);
            const auto& counts = gameplay_item_counts_.at(entity);
            stream << "INVENTORY\t" << encode(name) << '\t'
                   << (equipped == gameplay_equipped_items_.end() ? "" : encode(equipped->second)) << '\t'
                   << (active == gameplay_active_quick_item_indices_.end() ? 0U : active->second) << '\t'
                   << (cooldown == gameplay_item_action_cooldowns_.end() ? 0. : cooldown->second) << '\t'
                   << (quick == gameplay_quick_item_order_.end() ? 0U : quick->second.size());
            const auto write_item = [&](const std::string& item) {
                const auto ammo = counts.find(item + ".ammo");
                stream << '\t' << encode(item) << '\t' << encode(kinds->second.at(item)) << '\t'
                       << counts.at(item) << '\t' << (ammo == counts.end() ? 0 : ammo->second);
            };
            std::unordered_set<std::string> written;
            if (quick != gameplay_quick_item_order_.end())
                for (const auto& item : quick->second) {
                    write_item(item);
                    written.insert(item);
                }
            for (const auto& entry : kinds->second)
                if (!written.contains(entry.first)) write_item(entry.first);
            stream << '\n';
        }
        const auto found = world_.transforms.find(entity);
        if (found != world_.transforms.end()) {
            const auto& transform = found->second;
            const auto base_yaw = character_base_yaw_degrees_.find(entity);
            const double saved_yaw = base_yaw == character_base_yaw_degrees_.end() ?
                transform.rotation.y : base_yaw->second;
            const auto body = world_.rigid_bodies.find(entity);
            const WorldVector3 velocity = body == world_.rigid_bodies.end() ? WorldVector3{} : body->second.velocity;
            const WorldVector3 angular_velocity = body == world_.rigid_bodies.end() ? WorldVector3{} : body->second.angular_velocity;
            stream << "BODY\t" << encode(world_.name(entity))
                   << '\t' << transform.position.x << '\t' << transform.position.y << '\t' << transform.position.z
                   << '\t' << transform.rotation.x << '\t' << saved_yaw << '\t' << transform.rotation.z
                   << '\t' << transform.scale.x << '\t' << transform.scale.y << '\t' << transform.scale.z
                   << '\t' << velocity.x << '\t' << velocity.y << '\t' << velocity.z
                   << '\t' << angular_velocity.x << '\t' << angular_velocity.y << '\t' << angular_velocity.z;
            if (body != world_.rigid_bodies.end()) {
                stream << '\t' << body->second.inertia_diagonal.x << '\t' << body->second.inertia_diagonal.y << '\t' << body->second.inertia_diagonal.z
                       << '\t' << (body->second.allow_sleep ? 1 : 0) << '\t' << (body->second.sleeping ? 1 : 0)
                       << '\t' << body->second.sleep_timer;
            }
            stream << '\n';
        }
    }
    for (const auto& [id, rig] : world_.vehicle_rigs)
        if (rig.drivetrain) {
            stream << "GEARSTATE\t" << encode(world_.name(id)) << '\t' << rig.gearbox.gear << '\t'
                   << rig.gearbox.rpm << '\t' << rig.gearbox.shift_remaining;
            if (rig.traction_control) stream << '\t' << rig.gearbox.traction_multiplier;
            stream << '\n';
        }
    for (const auto& [id, rig] : world_.vehicle_rigs)
        for (const auto& wheel : rig.wheels) {
            stream << "WHEELSTATE\t" << encode(world_.name(id)) << '\t' << encode(wheel.wheel_id)
                   << '\t' << wheel.spin_angle << '\t' << wheel.angular_velocity
                   << '\t' << (wheel.has_previous_length ? wheel.previous_length : -1.);
            if (rig.abs) stream << '\t' << wheel.abs_pressure;
            stream << '\n';
        }
    std::vector<std::string> joint_ids;
    joint_ids.reserve(world_.physics_joints.size());
    for (const auto& [joint_id, unused_joint] : world_.physics_joints) {
        static_cast<void>(unused_joint);
        joint_ids.push_back(joint_id);
    }
    std::sort(joint_ids.begin(), joint_ids.end());
    for (const auto& joint_id : joint_ids) {
        const auto& joint = world_.physics_joints.at(joint_id);
        stream << "JOINTSTATE\t" << encode(joint_id) << '\t' << (joint.enabled ? 1 : 0) << '\t' << (joint.broken ? 1 : 0)
               << '\t' << joint.accumulated_linear_impulse.x << '\t' << joint.accumulated_linear_impulse.y << '\t' << joint.accumulated_linear_impulse.z
               << '\t' << joint.accumulated_angular_impulse.x << '\t' << joint.accumulated_angular_impulse.y << '\t' << joint.accumulated_angular_impulse.z << '\n';
    }
    const std::string body = stream.str();
    // Reject a payload the loader cannot read before touching the primary,
    // temporary, or backup files. Runtime state can acquire non-finite values
    // after scene loading, and the recovery path must keep the last valid save.
    constexpr std::size_t checksum_record_bytes = 9U + 16U + 1U;
    if (body.size() > kMaximumSaveBytes - checksum_record_bytes || !valid_save_records(body)) {
        error = "TC save game state is invalid or exceeds the supported size";
        return false;
    }
    std::uint64_t checksum = 1469598103934665603ULL;
    for (const unsigned char byte : body) checksum = (checksum ^ byte) * 1099511628211ULL;
    stream << "CHECKSUM\t" << std::hex << std::setw(16) << std::setfill('0') << checksum << '\n';
    const auto io_path = save_io_path(path);
    const auto temporary = save_sidecar_path(io_path, ".tmp");
    const auto backup = save_sidecar_path(io_path, ".bak");
    std::error_code filesystem_error;
    std::string previous_payload, protected_file;
    const bool previous_save_valid =
        read_validated_save_file(io_path, previous_payload, protected_file) && valid_save_records(previous_payload);
    // The temporary is opened with truncation and the backup can be replaced.
    // Check all three before the first mutation, even if the primary is missing.
    for (const auto* sidecar : {&temporary, &backup}) {
        if (!protected_file.empty()) break;
        std::string discarded;
        read_validated_save_file(*sidecar, discarded, protected_file);
    }
    if (!protected_file.empty()) {
        error = protected_file;
        return false;
    }
    if (previous_save_valid) {
        if (!save_records_match_scene(previous_payload, world_.scene_id)) {
            error = "Existing save game belongs to another scene: " + path_utf8(path);
            return false;
        }
        if (save_records_reference_missing_scene_state(previous_payload, world_, scene_entities_, graph_spawn_names_)) {
            error = "Existing save game references missing scene entities or joints: " + path_utf8(path);
            return false;
        }
    }
    {
        std::ofstream output(temporary, std::ios::binary | std::ios::trunc);
        output << stream.str();
        output.flush();
        if (!output) {
            error = "Could not write temporary save game: " + path_utf8(temporary);
            return false;
        }
    }
    if (previous_save_valid) {
        std::filesystem::copy_file(io_path, backup, std::filesystem::copy_options::overwrite_existing, filesystem_error);
        if (filesystem_error) {
            std::filesystem::remove(temporary);
            error = "Could not preserve previous save game: " + filesystem_error.message();
            return false;
        }
    }
#if defined(_WIN32)
    if (!MoveFileExW(temporary.c_str(), io_path.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) {
        std::filesystem::remove(temporary);
        error = "Could not atomically replace save game: " + path_utf8(path);
        return false;
    }
#else
    std::filesystem::rename(temporary, io_path, filesystem_error);
    if (filesystem_error) {
        std::filesystem::remove(temporary);
        error = "Could not atomically replace save game: " + filesystem_error.message();
        return false;
    }
#endif
    error.clear();
    return true;
}

bool Runtime::load_save(const std::filesystem::path& path, std::string& error) {
    const auto io_path = save_io_path(path);
    bool incompatible_scene_candidate = false;
    std::unordered_map<EntityId, SavedInventory> inventories;
    auto parse_payload = [this, &incompatible_scene_candidate, &inventories](
        const std::string& payload, World& restored) {
        try {
            if (!valid_save_records(payload) || !save_records_match_scene(payload, world_.scene_id)) return false;
            const bool strict_structure = !world_.scene_id.empty() ||
                payload.find("\nSCENE\t") != std::string::npos;
            inventories.clear();
            std::unordered_set<std::string> removed, spawned;
            std::istringstream membership(payload);
            std::string record;
            while (std::getline(membership, record)) {
                if (!record.empty() && record.back() == '\r') record.pop_back();
                if (record.starts_with("REMOVED\t")) removed.insert(decode(record.substr(8)));
                if (record.starts_with("SPAWN\t")) spawned.insert(decode(record.substr(6)));
            }
            for (const auto& name : removed)
                if (!scene_entities_.contains(name)) { incompatible_scene_candidate = true; return false; }
            for (const auto& name : spawned)
                if (!graph_spawn_names_.contains(name)) { incompatible_scene_candidate = true; return false; }

            // Reopen authored components only when rewinding past a destruction.
            // A candidate must validate completely before it replaces live state.
            const bool rewind = !scene_manifest_.empty() &&
                std::any_of(scene_entities_.begin(), scene_entities_.end(), [&](const auto& name) {
                    return !removed.contains(name) && !world_.find_entity(name);
                });
            if (rewind) {
                auto seed = std::make_unique<Runtime>();
                std::string load_error;
                if (!seed->load_manifest(scene_manifest_, load_error) ||
                    seed->world_.scene_id != world_.scene_id || seed->scene_entities_ != scene_entities_) {
                    incompatible_scene_candidate = true;
                    return false;
                }
                restored = std::move(seed->world_);
                restored.input_bindings = world_.input_bindings;
                restored.gamepad_bindings = world_.gamepad_bindings;
            } else {
                restored = world_;
            }
            if (payload.starts_with("TCSAVE\t3\n")) {
                restored.variables.clear();
                const auto live = restored.entities();
                for (const auto id : live) {
                    const auto& name = restored.name(id);
                    if (removed.contains(name) || (!scene_manifest_.empty() &&
                        !scene_entities_.contains(name) && !spawned.contains(name)))
                        restored.destroy_entity(id);
                }
                for (const auto& name : spawned) restored.create_entity(name);
            }
            if (!restored.fractures.pieces.empty()) {
                std::erase_if(restored.variables, [](const auto& item) { return item.first.starts_with("fracture:"); });
                restored.fractures.pending_events.clear();
            }
            // Older saves contain only body transforms. Never inherit the
            // spin or damping history from the session being replaced.
            for (auto& [_, rig] : restored.vehicle_rigs) vehicle::reset(rig);
            std::istringstream stream(payload);
            std::string line;
            std::getline(stream, line);
            while (std::getline(stream, line)) {
                if (!line.empty() && line.back() == '\r') line.pop_back();
                const auto row = fields(line);
                if (row.size() >= 3 && row[0] == "VAR")
                    restored.variables[decode(row[1])] = real_number(row, 2);
                if (row[0] == "INVENTORY") {
                    const auto owner = restored.find_entity(decode(row[1]));
                    if (!owner || !read_inventory(row, inventories[owner])) return false;
                }
                if (row.size() >= 5 && row[0] == "POS") {
                    const auto id = restored.find_entity(decode(row[1]));
                    if (id == 0U || !restored.transforms.contains(id)) {
                        if (strict_structure) {
                            incompatible_scene_candidate = true;
                            return false;
                        }
                    } else {
                        restored.transforms[id].position = {
                            real_number(row, 2), real_number(row, 3), real_number(row, 4)};
                    }
                }
                if (row.size() >= 17 && row[0] == "BODY") {
                    const auto id = restored.find_entity(decode(row[1]));
                    if (id == 0U || !restored.transforms.contains(id)) {
                        if (strict_structure) {
                            incompatible_scene_candidate = true;
                            return false;
                        }
                    } else {
                        auto& transform = restored.transforms[id];
                        transform.position = {real_number(row, 2), real_number(row, 3), real_number(row, 4)};
                        transform.rotation = {number(row, 5), number(row, 6), number(row, 7)};
                        transform.scale = {number(row, 8, 1.0F), number(row, 9, 1.0F), number(row, 10, 1.0F)};
                        const auto body = restored.rigid_bodies.find(id);
                        if (body != restored.rigid_bodies.end()) {
                            body->second.velocity = {real_number(row, 11), real_number(row, 12), real_number(row, 13)};
                            body->second.angular_velocity = {real_number(row, 14), real_number(row, 15), real_number(row, 16)};
                            if (row.size() >= 23) {
                                body->second.inertia_diagonal = {real_number(row, 17, 1.0), real_number(row, 18, 1.0), real_number(row, 19, 1.0)};
                                body->second.allow_sleep = flag(row, 20, true);
                                body->second.sleeping = flag(row, 21);
                                body->second.sleep_timer = std::max(0.0, real_number(row, 22));
                            }
                        }
                    }
                }
                if (row[0] == "GEARSTATE") {
                    if (!compatible_gear_state(row, restored)) { incompatible_scene_candidate = true; return false; }
                    auto& rig = restored.vehicle_rigs.at(restored.find_entity(decode(row[1])));
                    rig.gearbox = {static_cast<int>(real_number(row, 2)), real_number(row, 3), real_number(row, 4)};
                    if (row.size() == 6) rig.gearbox.traction_multiplier = real_number(row, 5);
                    rig.step_seconds = 0.;
                }
                if (row[0] == "WHEELSTATE") {
                    const auto rig = restored.vehicle_rigs.find(restored.find_entity(decode(row[1])));
                    if (rig == restored.vehicle_rigs.end()) { incompatible_scene_candidate = true; return false; }
                    const auto key = decode(row[2]);
                    auto& wheels = rig->second.wheels;
                    const auto wheel = std::find_if(wheels.begin(), wheels.end(),
                        [&](const VehicleWheel& value) { return value.wheel_id == key; });
                    if (wheel == wheels.end()) { incompatible_scene_candidate = true; return false; }
                    wheel->spin_angle = real_number(row, 3);
                    wheel->angular_velocity = real_number(row, 4);
                    wheel->previous_length = real_number(row, 5);
                    wheel->abs_pressure = row.size() == 7 ? real_number(row, 6) : 1.;
                    if (wheel->abs_pressure < 0. || wheel->abs_pressure > 1. ||
                        (row.size() == 7 && !rig->second.abs)) { incompatible_scene_candidate = true; return false; }
                    wheel->has_previous_length = wheel->previous_length >= 0.;
                }
                if (row.size() >= 4 && row[0] == "JOINTSTATE") {
                    const auto joint = restored.physics_joints.find(decode(row[1]));
                    if (joint == restored.physics_joints.end()) {
                        if (strict_structure) {
                            incompatible_scene_candidate = true;
                            return false;
                        }
                    } else {
                        joint->second.enabled = flag(row, 2, true);
                        joint->second.broken = flag(row, 3);
                        if (row.size() >= 10) {
                            joint->second.accumulated_linear_impulse = {real_number(row, 4), real_number(row, 5), real_number(row, 6)};
                            joint->second.accumulated_angular_impulse = {real_number(row, 7), real_number(row, 8), real_number(row, 9)};
                        }
                    }
                }
            }
            return true;
        } catch (const std::exception&) {
            return false;
        }
    };
    World restored;
    bool foreign_scene_candidate = false;
    std::string protected_file;
    auto load_candidate = [&](const std::string& payload) {
        if (valid_save_records(payload) && !save_records_match_scene(payload, world_.scene_id))
            foreign_scene_candidate = true;
        if (!parse_payload(payload, restored)) return false;
        if (!fracture::restore(restored)) return false;
        world_ = std::move(restored);
        gameplay_item_counts_.clear();
        gameplay_item_kind_counts_.clear();
        gameplay_item_kinds_.clear();
        gameplay_quick_item_order_.clear();
        gameplay_active_quick_item_indices_.clear();
        gameplay_item_action_cooldowns_.clear();
        gameplay_equipped_items_.clear();
        gameplay_equipped_item_kinds_.clear();
        gameplay_throwables_.clear();
        combat_projectiles_.clear();
        for (auto& [owner, state] : inventories) {
            if (!state.equipped.empty()) {
                gameplay_equipped_items_[owner] = state.equipped;
                gameplay_equipped_item_kinds_[owner] = state.kinds.at(state.equipped);
            }
            gameplay_item_counts_[owner] = std::move(state.counts);
            gameplay_item_kind_counts_[owner] = std::move(state.kind_counts);
            gameplay_item_kinds_[owner] = std::move(state.kinds);
            gameplay_quick_item_order_[owner] = std::move(state.quick);
            gameplay_active_quick_item_indices_[owner] = state.active;
            gameplay_item_action_cooldowns_[owner] = state.cooldown;
        }
        fx_.restart(world_);
        impact_events_.clear();
        for (auto& entry : presentation_event_cursors_) entry.second = world_.events.size();
        // Contact marks are transient. Keep the session sequence monotonic
        // so a mid-replay reload cannot hide new stamps from the recorder.
        world_.ground_tracks.clear();
        for (auto& [_, motion] : character_motion_) motion.foot_placement_.trails = {};
        for (auto& [id, rig] : world_.vehicle_rigs) {
            const auto key = world_.name(id) + ".steering";
            if (world_.variables.contains(key)) rig.steering = std::clamp(world_.variables.at(key), -1., 1.);
        }
        update_vehicle_wheels(0.);
        character_base_yaw_degrees_.clear();
        return true;
    };
    std::string primary, backup_payload;
    if (read_validated_save_file(io_path, primary, protected_file) && load_candidate(primary)) {
        error.clear();
        return true;
    }
    // Inspect both recovery candidates before committing either one. A valid
    // primary remains readable even if an unsupported sidecar blocks new saves.
    const bool pending_valid = protected_file.empty() &&
        read_validated_save_file(save_sidecar_path(io_path, ".tmp"), primary, protected_file);
    const bool backup_valid = protected_file.empty() &&
        read_validated_save_file(save_sidecar_path(io_path, ".bak"), backup_payload, protected_file);
    if (!protected_file.empty()) {
        error = protected_file;
        return false;
    }
    if (pending_valid && load_candidate(primary)) {
        error = "Recovered pending TC save game from temporary file";
        return true;
    }
    if (backup_valid && load_candidate(backup_payload)) {
        error = "Recovered previous TC save game from backup";
        return true;
    }
    error = foreign_scene_candidate ? "TC save game belongs to another scene" :
        incompatible_scene_candidate ? "TC save game references missing scene entities or joints" :
        "Unsupported, missing, malformed, or incomplete TC save game";
    return false;
}

bool Runtime::set_facial_control(const std::string& rig_id,const std::string& control_id,
                                 double value,std::string& error) {
    return set_facial_control(rig_id,control_id,value,error,{});
}

bool Runtime::set_facial_control(const std::string& rig_id,const std::string& control_id,
                                 double value,std::string& error,const std::string& actor) {
    if(!std::isfinite(value)){
        error="Facial control must be finite";
        return false;
    }
    return execute_face_command("facial.set_control",
        {rig_id,control_id,std::to_string(value)},actor,error);
}

bool Runtime::look_at_facial_target(
    const std::string& rig_id, const WorldVector3& left_eye,
    const WorldVector3& right_eye, const WorldVector3& target,
    double maximum_yaw, double maximum_pitch, std::string& error) {
    return look_at_facial_target(rig_id,left_eye,right_eye,target,maximum_yaw,maximum_pitch,error,{});
}

bool Runtime::look_at_facial_target(
    const std::string& rig_id, const WorldVector3& left_eye,
    const WorldVector3& right_eye, const WorldVector3& target,
    double maximum_yaw, double maximum_pitch, std::string& error,const std::string& actor) {
    return execute_face_command("facial.look_at",{
        rig_id,
        std::to_string(left_eye.x), std::to_string(left_eye.y), std::to_string(left_eye.z),
        std::to_string(right_eye.x), std::to_string(right_eye.y), std::to_string(right_eye.z),
        std::to_string(target.x), std::to_string(target.y), std::to_string(target.z),
        std::to_string(maximum_yaw), std::to_string(maximum_pitch),
    },actor,error);
}

bool Runtime::execute_face_command(const std::string& operation,std::vector<std::string> arguments,
                                   const std::string& actor,std::string& error){
    GraphInstruction instruction;
    instruction.node_id="api."+operation;
    instruction.operation=operation;
    instruction.arguments=std::move(arguments);
    if(!actor.empty())instruction.arguments.push_back(actor);
    instruction.source_file="native_api";
    // A prior rejected edit must not poison the next valid one when
    // successful graph nodes are omitted from the debug trace.
    const auto previous=debug_trace_start_index_+debug_trace_.size();
    execute({instruction},0.0F);
    if(debug_trace_start_index_+debug_trace_.size()>previous && !debug_trace_.empty() &&
       debug_trace_.back().find("error:")!=std::string::npos){
        error=debug_trace_.back();
        return false;
    }
    if(operation=="facial.set_control"){
        const auto& args=instruction.arguments;
        const auto control=std::find_if(world_.facial_controls.begin(),world_.facial_controls.end(),
            [&](const auto& row){return row.rig_id==args[0] && row.id==args[1];});
        if(control==world_.facial_controls.end()){
            error="Missing facial control: "+args[1];
            return false;
        }
        const auto* pose=actor_face(actor);
        const double observed=pose?pose->controls.at(control-world_.facial_controls.begin()):control->value;
        const double expected=std::clamp(std::stod(args[2]),control->minimum,control->maximum);
        if(!std::isfinite(observed)||std::abs(observed-expected)>1.0e-6){
            error="Facial control did not accept the requested value: "+args[0]+"/"+args[1];
            return false;
        }
    }
    error.clear();
    return true;
}

World& Runtime::world() noexcept { return world_; }
const World& Runtime::world() const noexcept { return world_; }
const RuntimeProfile& Runtime::profile() const noexcept { return profile_; }
const std::vector<std::string>& Runtime::debug_trace() const noexcept { return debug_trace_; }

}  // namespace tc::runtime
