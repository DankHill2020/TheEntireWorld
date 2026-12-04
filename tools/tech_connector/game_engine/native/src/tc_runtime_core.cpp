#include "tc_runtime_core.h"
#include "tc_force_tree.h"
#include "tc_spatial_index.h"

#include <algorithm>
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
WorldVector3 collider_world_center(const Transform& transform, const Collider& collider);
WorldVector3 collider_world_half_extents(const Transform& transform, const Collider& collider);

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

bool navigation_point_is_blocked(
    const World& world, EntityId actor, const WorldVector3& point) {
    const auto& settings = world.navigation_settings;
    if (!settings.enabled) return false;
    if (point.x < settings.minimum_x || point.x > settings.maximum_x ||
        point.z < settings.minimum_z || point.z > settings.maximum_z) return true;
    for (const auto obstacle : world.navigation_obstacles) {
        if (obstacle == actor || !world.transforms.contains(obstacle) ||
            !world.colliders.contains(obstacle)) continue;
        const auto footprint = navigation_obstacle_footprint(
            world.transforms.at(obstacle), world.colliders.at(obstacle));
        const double agent_radius = navigation_agent_radius(world, actor);
        const WorldVector3 delta{point.x - footprint.center.x, 0.0, point.z - footprint.center.z};
        if (footprint.kind == NavigationObstacleFootprint::Kind::polygon &&
            navigation_point_inside_polygon(point, footprint, agent_radius)) {
            return true;
        }
        if (footprint.kind == NavigationObstacleFootprint::Kind::circle &&
            std::hypot(delta.x, delta.z) <= footprint.radius + agent_radius) {
            return true;
        }
        if (footprint.kind == NavigationObstacleFootprint::Kind::capsule &&
            navigation_point_segment_distance_2d(
                point, footprint.segment_start, footprint.segment_end) <=
                footprint.radius + agent_radius) {
            return true;
        }
        if (footprint.kind == NavigationObstacleFootprint::Kind::aabb &&
            std::abs(delta.x) <= footprint.world_extents.x + agent_radius &&
            std::abs(delta.z) <= footprint.world_extents.z + agent_radius) {
            return true;
        }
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
    std::size_t columns, std::size_t rows) {
    const auto& settings = world.navigation_settings;
    const double agent_radius = navigation_agent_radius(world, actor);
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
        if (obstacle == actor || !world.transforms.contains(obstacle) ||
            !world.colliders.contains(obstacle)) continue;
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
                cache.blocked[z * columns + x] =
                    navigation_point_is_blocked(world, actor, point) ? 1U : 0U;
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

std::vector<NavigationWaypoint> plan_navigation_path(
    World& world, EntityId actor, const WorldVector3& requested_destination,
    NavigationGridCache& navigation_cache) {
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
    update_navigation_grid_cache(world, actor, navigation_cache, columns, rows);
    std::vector<std::uint8_t> blocked = navigation_cache.blocked;
    const auto start_coordinates = cell_coordinates(world.transforms.at(actor).position);
    const auto requested_coordinates = cell_coordinates(requested_destination);
    const std::size_t start = cell_index(start_coordinates.first, start_coordinates.second);
    std::size_t goal = cell_index(requested_coordinates.first, requested_coordinates.second);
    blocked[start] = 0U;
    if (const auto* profile = navigation_agent_profile(world, actor);
        profile != nullptr && !profile->excluded_areas.empty()) {
        for (std::size_t cell = 0; cell < blocked.size(); ++cell) {
            if (navigation_area_excluded(
                    world, actor, cell_center(cell, world.transforms.at(actor).position.y)))
                blocked[cell] = 1U;
        }
        blocked[start] = 0U;
    }
    if (blocked[goal]) {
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
    std::vector<double> costs(blocked.size(), infinity);
    std::vector<std::size_t> previous(blocked.size(), std::numeric_limits<std::size_t>::max());
    std::vector<std::size_t> previous_link(
        blocked.size(), std::numeric_limits<std::size_t>::max());
    std::priority_queue<NavigationQueueNode> open;
    costs[start] = 0.0;
    open.push({0.0, start});
    const auto heuristic_for = [&](std::size_t cell) {
        if (!world.navigation_links.empty()) return 0.0;
        const double remaining_x = std::abs(
            static_cast<double>(cell % columns) - static_cast<double>(goal % columns));
        const double remaining_z = std::abs(
            static_cast<double>(cell / columns) - static_cast<double>(goal / columns));
        return std::max(remaining_x, remaining_z) +
            0.4142135623730951 * std::min(remaining_x, remaining_z);
    };
    while (!open.empty()) {
        const auto current = open.top().cell; open.pop();
        if (current == goal) break;
        const auto x = current % columns; const auto z = current / columns;
        for (int dz = -1; dz <= 1; ++dz) for (int dx = -1; dx <= 1; ++dx) {
            if (dx == 0 && dz == 0) continue;
            const auto nx = static_cast<long long>(x) + dx;
            const auto nz = static_cast<long long>(z) + dz;
            if (nx < 0 || nz < 0 || nx >= static_cast<long long>(columns) || nz >= static_cast<long long>(rows)) continue;
            const auto next = cell_index(static_cast<std::size_t>(nx), static_cast<std::size_t>(nz));
            if (blocked[next]) continue;
            if (dx != 0 && dz != 0 &&
                (blocked[cell_index(static_cast<std::size_t>(nx), z)] ||
                 blocked[cell_index(x, static_cast<std::size_t>(nz))])) continue;
            const double step = dx != 0 && dz != 0 ? 1.4142135623730951 : 1.0;
            const double candidate = costs[current] +
                step * navigation_traversal_cost(
                    world, actor, cell_center(next, world.transforms.at(actor).position.y));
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
        waypoint.point = cell_center(cell, world.transforms.at(actor).position.y);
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
        goal == cell_index(requested_coordinates.first, requested_coordinates.second))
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
            if (attachment.inherit_rotation) {
                child_transform.rotation = quaternion_euler(multiply_quaternion(
                    euler_quaternion(parent_transform.rotation),
                    euler_quaternion(attachment.local_rotation)));
            } else {
                child_transform.rotation = attachment.local_rotation;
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

ContactManifold sphere_box_manifold(const Transform& sphere_transform, const Collider& sphere,
                                    const Transform& box_transform, const Collider& box) {
    const WorldVector3 closest = closest_point_on_box(sphere_transform.position, box_transform, box);
    const WorldVector3 sphere_position = sphere_transform.position;
    const WorldVector3 sphere_to_box = subtract(closest, sphere_position);
    const double distance = vector_length(sphere_to_box);
    if (distance >= sphere.radius) return {};
    const WorldVector3 normal = normalize(sphere_to_box, normalize(subtract(box_transform.position, sphere_position), {1.0, 0.0, 0.0}));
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

ContactManifold capsule_capsule_manifold(const Transform& first_transform, const Collider& first,
                                         const Transform& second_transform, const Collider& second) {
    const auto [first_start, first_end] = capsule_segment(first_transform, first);
    const auto [second_start, second_end] = capsule_segment(second_transform, second);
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
    for (int iteration = 0; iteration < 10; ++iteration) {
        const double first = (2.0 * low + high) / 3.0, second = (low + 2.0 * high) / 3.0;
        if (distance_squared(first) < distance_squared(second)) high = second; else low = first;
    }
    const WorldVector3 capsule_point = add(start, scale(direction, 0.5 * (low + high)));
    const WorldVector3 box_point = closest_on_box(capsule_point);
    const WorldVector3 delta = subtract(box_point, capsule_point);
    const double distance = vector_length(delta);
    if (distance >= capsule.radius) return {};
    const WorldVector3 normal = normalize(delta, normalize(subtract(box_transform.position, capsule_transform.position), {1.0, 0.0, 0.0}));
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

WorldVector3 collider_world_center(const Transform& transform, const Collider& collider) {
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
    } else {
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

bool World::destroy_entity(EntityId entity) {
    const auto found = names_.find(entity);
    if (found == names_.end()) {
        return false;
    }
    ids_by_name_.erase(found->second);
    names_.erase(found);
    std::erase(entities_, entity);
    transforms.erase(entity);
    renderables.erase(entity);
    rigid_bodies.erase(entity);
    colliders.erase(entity);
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
    std::erase_if(physics_joints, [entity](const auto& item) {
        return item.second.first == entity || item.second.second == entity;
    });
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
        profile_ = RuntimeProfile{};
        debug_trace_.clear();
        debug_trace_start_index_ = 0;
        input_axis_ = {};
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
        terrain_characters_.clear();foot_placement_=FootPlacementState{};foot_contacts_.clear();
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
        arena_match_elapsed_seconds_.clear();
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
        streaming_load_jobs_.clear();
        active_animation_id_.clear();previous_animation_id_.clear();locomotion_heading_joint_.clear();directional_blend_animation_id_.clear();directional_blend_weight_=0.0;directional_blend_target_animation_id_.clear();directional_blend_target_weight_=0.0;locomotion_heading_degrees_=previous_locomotion_heading_degrees_=0.0;animation_time_seconds_=0.0;morph_animation_time_seconds_=0.0;previous_animation_time_seconds_=0.0;animation_blend_duration_seconds_=0.0;animation_blend_elapsed_seconds_=0.0;animation_playback_speed_=1.0;animation_playing_=true;
        std::string line;
        if (!std::getline(stream, line)) {
            error = "TC runtime manifest is empty";
            return false;
        }
        if (!line.empty() && line.back() == '\r') line.pop_back();
        if (line != "TCRUNTIME\t1") {
            error = "Unsupported or invalid TC runtime manifest";
            return false;
        }
        std::size_t line_number = 1;
        bool scene_id_seen = false;
        std::unordered_map<std::string, std::shared_ptr<const std::vector<float>>> groom_sdf_cache;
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
            } else if (type == "RENDER" && row.size() >= 10) {
                const auto id = world_.create_entity(decode(row[1]));
                world_.renderables[id] = Renderable{
                    row[2], row[3], "", "", "", "", "", "", "", "", "",
                    {number(row, 4), number(row, 5), number(row, 6)},
                    number(row, 7), number(row, 8, 0.45F), flag(row, 9, true),
                };
                if (row.size() >= 15) {
                    auto& renderable = world_.renderables[id];
                    renderable.base_color_texture = row[10];
                    renderable.normal_texture = row[11];
                    renderable.roughness_texture = row[12];
                    renderable.metallic_texture = row[13];
                    renderable.emission_texture = row[14];
                }
                if(row.size()>=16)world_.renderables[id].skin_binding=decode(row[15]);
                if (row.size() >= 25) {
                    auto& renderable = world_.renderables[id];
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
                }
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
                };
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
            } else if (type == "GRAPH" && row.size() >= 7) {
                GraphInstruction instruction;
                instruction.node_id = decode(row[2]);
                instruction.operation = row[3];
                instruction.source_file = decode(row[4]);
                instruction.source_line = std::stoi(row[5]);
                for (std::size_t index = 6; index < row.size(); ++index) {
                    instruction.arguments.push_back(decode(row[index]));
                }
                (row[1] == "begin" ? world_.begin_play : world_.tick).push_back(std::move(instruction));
            } else if(type=="SKELETON"&&row.size()>=3){Skeleton skeleton;skeleton.id=decode(row[1]);skeleton.declared_joint_count=static_cast<std::size_t>(std::stoull(row[2]));if(world_.skeletons.contains(skeleton.id))throw std::runtime_error("duplicate skeleton: "+skeleton.id);world_.skeletons.emplace(skeleton.id,std::move(skeleton));
            } else if(type=="JOINT"&&row.size()>=21){const std::string skeleton_id=decode(row[1]);auto found=world_.skeletons.find(skeleton_id);if(found==world_.skeletons.end())throw std::runtime_error("joint references unknown skeleton: "+skeleton_id);SkeletonJoint joint;joint.id=decode(row[2]);if(found->second.joint_indices.contains(joint.id))throw std::runtime_error("duplicate skeleton joint: "+joint.id);const std::string parent_id=decode(row[3]);joint.name=decode(row[4]);for(std::size_t index=0;index<16;++index)joint.rest_local[index]=real_number(row,5+index);joint.local=joint.rest_local;joint.world=joint.rest_local;if(!parent_id.empty()){const auto parent=found->second.joint_indices.find(parent_id);if(parent==found->second.joint_indices.end())throw std::runtime_error("joint parent must precede child: "+parent_id);joint.parent_index=static_cast<int>(parent->second);}found->second.joint_indices[joint.id]=found->second.joints.size();found->second.joints.push_back(std::move(joint));
            } else if(type=="ANIMATION"&&row.size()>=8){AnimationClip clip;clip.id=decode(row[1]);clip.name=decode(row[2]);clip.skeleton_id=decode(row[3]);clip.start_frame=real_number(row,4,1.0);clip.end_frame=real_number(row,5,clip.start_frame);clip.frame_rate=real_number(row,6,24.0);clip.looping=flag(row,7,true);clip.reference_speed=std::max(0.0,real_number(row,8,0.0));clip.direction_degrees=real_number(row,9,0.0);clip.stance_fraction=std::clamp(real_number(row,10,0.5),0.05,0.95);if(!world_.skeletons.contains(clip.skeleton_id))throw std::runtime_error("animation references unknown skeleton: "+clip.skeleton_id);if(active_animation_id_.empty())active_animation_id_=clip.id;world_.animation_clips[clip.id]=std::move(clip);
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
            } else if(type=="PHYSANIM"&&row.size()>=9){PhysicalAnimationBinding binding;binding.skeleton_id=decode(row[1]);binding.joint_id=decode(row[2]);binding.body=world_.find_entity(decode(row[3]));binding.pose_drive_strength=std::clamp(real_number(row,4,0.8),0.0,1.0);binding.damping=std::max(0.0,real_number(row,5,0.5));binding.maximum_force=std::max(0.0,real_number(row,6,10000.0));binding.physics_blend=std::clamp(real_number(row,7,1.0),0.0,1.0);binding.muscle_strength=std::clamp(real_number(row,8,1.0),0.0,1.0);binding.ragdoll_weight=std::clamp(real_number(row,9,1.0),0.0,1.0);if(binding.body==0U||!world_.rigid_bodies.contains(binding.body))throw std::runtime_error("physical animation references invalid rigid body");const auto skeleton=world_.skeletons.find(binding.skeleton_id);if(skeleton==world_.skeletons.end()||!skeleton->second.joint_indices.contains(binding.joint_id))throw std::runtime_error("physical animation references invalid skeleton joint: "+binding.joint_id);world_.physical_animation_bindings.push_back(std::move(binding));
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
        update_entity_attachments(world_);
        error.clear();
        return true;
    } catch (const std::exception& exception) {
        error = exception.what();
        // Parsing may already have created entities, assets, or graph nodes.
        // A failed load must not leave that partial scene runnable.
        world_ = World{};
        motion_frames_.clear();
        motion_frame_indices_by_family_.clear();
        motion_frame_index_by_clip_.clear();
        active_animation_id_.clear();
        previous_animation_id_.clear();
        streaming_runtime_.set_settings(StreamingSettings{});
        streaming_runtime_.set_cells({});
        return false;
    }
}

void Runtime::begin_play() {
    spawn_transforms_.clear();
    trigger_overlaps_.clear();
    for (const auto& [id, role] : world_.roles)
        if ((role == "player" || role == "player_vehicle") && world_.transforms.contains(id))
            spawn_transforms_[id] = world_.transforms.at(id);
    animation_time_seconds_=0.0;execute(world_.begin_play, 0.0F);previous_animation_id_.clear();evaluate_animation(0.0);apply_facial_joint_drives();
}

void Runtime::set_input_axis(float x, float y) noexcept {
    input_axis_.x = std::isfinite(x) ? std::clamp(x, -1.0F, 1.0F) : 0.0F;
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
    vehicle_throttle_ = std::isfinite(throttle) ? std::clamp(throttle, 0.0F, 1.0F) : 0.0F;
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
    const auto receipt=streaming_runtime_.tick(sources,world_.streaming_data_layers);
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
    update_world_streaming(delta_seconds);
    for (auto& effect : transient_presentation_effects_) {
        effect.remaining_seconds -= std::max(0.0F, delta_seconds);
        if (world_.transforms.contains(effect.entity)) {
            auto& transform = world_.transforms.at(effect.entity);
            transform.position = add(transform.position, scale(effect.velocity, std::max(0.0F, delta_seconds)));
            const float fade = static_cast<float>(std::clamp(effect.remaining_seconds / 0.42, 0.05, 1.0));
            transform.scale = {transform.scale.x * fade, transform.scale.y * fade, transform.scale.z * fade};
        }
        if (effect.remaining_seconds <= 0.0) world_.destroy_entity(effect.entity);
    }
    std::erase_if(transient_presentation_effects_, [](const auto& effect) {
        return effect.remaining_seconds <= 0.0;
    });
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
    locomotion_entity_=0U;
    run_phase("graph",[&]{execute(world_.tick, delta_seconds);});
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
    const auto clip=world_.animation_clips.find(active_animation_id_);
    const bool travel_matched=locomotion_entity_!=0U&&world_.transforms.contains(locomotion_entity_)&&clip!=world_.animation_clips.end()&&clip->second.reference_speed>0.0;
    const WorldVector3 start=travel_matched?world_.transforms.at(locomotion_entity_).position:WorldVector3{};
    run_phase("animation",[&]{evaluate_animation(travel_matched?0.0:delta_seconds);apply_facial_joint_drives();});
    run_phase("physical animation",[&]{apply_physical_animation_drives(delta_seconds);});
    const auto graph_end = Clock::now();
    run_phase("simulation",[&]{simulate(static_cast<double>(delta_seconds) * std::max(0.0, world_.simulation_settings.time_scale));});
    run_phase("trigger overlaps",[&]{update_trigger_overlaps();});
    for (const auto& [volume_id, role] : world_.roles) {
        if (role != "reset_volume" || !world_.transforms.contains(volume_id) || !world_.colliders.contains(volume_id)) continue;
        for (const auto& [player_id, spawn] : spawn_transforms_) {
            if (!world_.transforms.contains(player_id) || !world_.colliders.contains(player_id)) continue;
            if (!trigger_overlaps_.contains({volume_id, player_id})) continue;
            world_.transforms.at(player_id) = spawn;
            if (auto body = world_.rigid_bodies.find(player_id); body != world_.rigid_bodies.end()) {
                body->second.velocity = {};
                body->second.angular_velocity = {};
                body->second.sleeping = false;
            }
            character_was_grounded_[player_id] = true;
            character_jump_start_seconds_[player_id] = 0.0;
            character_land_seconds_[player_id] = 0.0;
            character_landing_grace_seconds_[player_id] = 0.0;
            character_melee_seconds_[player_id] = 0.0;
            if (world_.animation_clips.contains("tc_idle")) {
                previous_animation_id_.clear();
                active_animation_id_ = "tc_idle";
                animation_time_seconds_ = 0.0;
                animation_blend_elapsed_seconds_ = animation_blend_duration_seconds_ = 0.0;
            }
            world_.events.push_back("CharacterReset:" + world_.name(player_id));
        }
    }
    run_phase("attachments", [&]{ update_entity_attachments(world_); });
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
    if(travel_matched){
        const auto animation_start=Clock::now();
        const auto& finish=world_.transforms.at(locomotion_entity_).position;
        const double speed=delta_seconds>0.0F?std::hypot(finish.x-start.x,finish.z-start.z)/delta_seconds:0.0;
        animation_playback_speed_=std::clamp(speed/clip->second.reference_speed/(terrain_characters_.contains(locomotion_entity_)?terrain_characters_.at(locomotion_entity_).stride_scale:1.0),0.0,terrain_characters_.contains(locomotion_entity_)?6.0:3.0);
        // Directional clips already describe forward, diagonal, backward and
        // lateral footwork. Keep the body aligned with the camera-facing
        // character transform; turning it toward the velocity vector changes
        // a correct A/D strafe back into a forward-looking run.
        if(speed>1.0e-6&&!locomotion_heading_joint_.empty())
            locomotion_heading_degrees_=world_.transforms.at(locomotion_entity_).rotation.y;
        run_phase("deferred animation",[&]{evaluate_animation(delta_seconds);apply_facial_joint_drives();});
        deferred_animation_ms=milliseconds(animation_start,Clock::now());
    }
    for (auto& widget : world_.ui_widgets) {
        if (widget.binding.empty()) continue;
        const auto value = world_.variables.find(widget.binding);
        if (value == world_.variables.end()) continue;
        std::ostringstream text;
        text.imbue(std::locale::classic());
        text << widget.binding_prefix;
        if (widget.binding_value_format == "clock") {
            const double seconds = std::max(0.0, value->second);
            const auto minutes = static_cast<long long>(seconds / 60.0);
            const double remainder = seconds - static_cast<double>(minutes) * 60.0;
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
    run_phase("physical pose blend",[&]{blend_physical_animation_pose();});
    const auto foot_start=Clock::now();
    run_phase("foot placement",[&]{place_locomotion_feet(delta_seconds);});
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
        event_log_pruned_total_ += prune_count;
    }
    profile_.event_backlog = world_.events.size();
    profile_.event_log_pruned = event_log_pruned_total_;
    profile_.event_compaction_ms = milliseconds(event_compaction_started, Clock::now());
    profile_.frame_ms = milliseconds(frame_start, Clock::now());
}

void Runtime::evaluate_animation(double delta_seconds){
    if(active_animation_id_.empty())return;const auto clip_found=world_.animation_clips.find(active_animation_id_);if(clip_found==world_.animation_clips.end())return;const auto& clip=clip_found->second;auto skeleton_found=world_.skeletons.find(clip.skeleton_id);if(skeleton_found==world_.skeletons.end())return;auto& skeleton=skeleton_found->second;
    struct Channels{bool initialized[9]{};double values[9]{};};std::unordered_map<std::string,Channels> channels;
    auto channel_index=[](const std::string& attribute){const auto key=normalized_attribute(attribute);if(key=="translatex"||key=="tx")return 0;if(key=="translatey"||key=="ty")return 1;if(key=="translatez"||key=="tz")return 2;if(key=="rotatex"||key=="rotationx"||key=="rx")return 3;if(key=="rotatey"||key=="rotationy"||key=="ry")return 4;if(key=="rotatez"||key=="rotationz"||key=="rz")return 5;if(key=="scalex"||key=="sx")return 6;if(key=="scaley"||key=="sy")return 7;if(key=="scalez"||key=="sz")return 8;return -1;};
    auto sample_clip=[&](const AnimationClip& sampled_clip,double time_seconds){std::unordered_map<std::string,Channels> sampled;const double duration_frames=std::max(0.0,sampled_clip.end_frame-sampled_clip.start_frame);double frame=sampled_clip.start_frame+time_seconds*std::max(1.0e-6,sampled_clip.frame_rate);if(sampled_clip.looping&&duration_frames>0.0){double wrapped=std::fmod(frame-sampled_clip.start_frame,duration_frames);if(wrapped<0.0)wrapped+=duration_frames;frame=sampled_clip.start_frame+wrapped;}else frame=std::clamp(frame,sampled_clip.start_frame,sampled_clip.end_frame);for(const auto& curve:sampled_clip.curves){const int index=channel_index(curve.attribute);if(index<0||!skeleton.joint_indices.contains(curve.joint_id))continue;const double sample=sample_animation_curve(curve,frame);auto& target=sampled[curve.joint_id];if(!target.initialized[index]){target.values[index]=sample;target.initialized[index]=true;}else if(curve.additive)target.values[index]+=sample*curve.layer_weight;else target.values[index]=target.values[index]*(1.0-curve.layer_weight)+sample*curve.layer_weight;}return sampled;};
    const double before=animation_time_seconds_;
    if(animation_playing_){
        animation_time_seconds_+=delta_seconds*animation_playback_speed_;
        morph_animation_time_seconds_+=delta_seconds*animation_playback_speed_;
        if(!previous_animation_id_.empty())previous_animation_time_seconds_+=delta_seconds*animation_playback_speed_;
    }
    const double morph_frame=morph_animation_time_seconds_*std::max(1.0e-6,clip.frame_rate);
    for(auto& target:world_.morph_targets){
        target.animation_weight=target.animation_keys.empty()?0.0:
            sample_morph_animation_keys(target.animation_keys,morph_frame);
    }
    if(animation_playing_&&animation_time_seconds_>before){
        const double duration=(clip.end_frame-clip.start_frame)/std::max(1.0e-6,clip.frame_rate);
        for(const auto& event:clip.events){
            const double time=(event.frame-clip.start_frame)/std::max(1.0e-6,clip.frame_rate);
            const bool crossed=clip.looping&&duration>0.0?
                std::floor((animation_time_seconds_-time)/duration)>std::floor((before-time)/duration):
                before<time&&animation_time_seconds_>=time;
            if(crossed||(before==0.0&&time==0.0))world_.events.push_back("AnimationEvent:"+clip.id+":"+event.name);
        }
    }
    if(!clip.pose_frames.empty()){
        // Keyboard direction changes are discontinuous, but the character pose
        // must not be. Inertialize this channel separately from clip changes.
        const double directional_alpha=1.0-std::exp(-std::max(0.0,delta_seconds)/0.055);
        directional_blend_weight_+=(directional_blend_target_weight_-directional_blend_weight_)*directional_alpha;
        if(directional_blend_target_weight_<=1.0e-6&&directional_blend_weight_<1.0e-3){
            directional_blend_weight_=0.0;
            if(directional_blend_target_animation_id_.empty())directional_blend_animation_id_.clear();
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
        const auto current=pose_sample(clip,animation_time_seconds_);
        const AnimationClip* directional_blend_clip=nullptr;
        PoseSample directional_blend_sample=current;
        if(directional_blend_weight_>1.0e-6&&!directional_blend_animation_id_.empty()){
            const auto secondary=world_.animation_clips.find(directional_blend_animation_id_);
            if(secondary!=world_.animation_clips.end()&&secondary->second.skeleton_id==clip.skeleton_id&&
               !secondary->second.pose_frames.empty()){
                directional_blend_clip=&secondary->second;
                const double primary_duration=static_cast<double>(clip.pose_frames.size())/std::max(1.0e-6,clip.frame_rate);
                const double secondary_duration=static_cast<double>(secondary->second.pose_frames.size())/
                    std::max(1.0e-6,secondary->second.frame_rate);
                double phase=primary_duration>1.0e-9?std::fmod(animation_time_seconds_,primary_duration)/primary_duration:0.0;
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
                interpolate_pose_matrix(primary,joint_pose(directional_blend_sample,joint),directional_blend_weight_):primary;
        };
        const AnimationClip* previous_clip=nullptr;
        double blend_alpha=1.0;
        if(!previous_animation_id_.empty()&&animation_blend_duration_seconds_>0.0){
            const auto previous=world_.animation_clips.find(previous_animation_id_);
            if(previous!=world_.animation_clips.end()&&previous->second.skeleton_id==clip.skeleton_id&&
               !previous->second.pose_frames.empty()){
                animation_blend_elapsed_seconds_+=std::max(0.0,delta_seconds);
                blend_alpha=std::clamp(animation_blend_elapsed_seconds_/animation_blend_duration_seconds_,0.0,1.0);
                if(blend_alpha<1.0){
                    blend_alpha=blend_alpha*blend_alpha*(3.0-2.0*blend_alpha);
                    previous_clip=&previous->second;
                }
                else previous_animation_id_.clear();
            }else previous_animation_id_.clear();
        }
        if(previous_clip){
            const auto previous=pose_sample(*previous_clip,previous_animation_time_seconds_);
            for(std::size_t joint=0;joint<skeleton.joints.size();++joint)
                skeleton.joints[joint].world=interpolate_pose_matrix(joint_pose(previous,joint),current_joint_pose(joint),blend_alpha);
        }else for(std::size_t joint=0;joint<skeleton.joints.size();++joint)
            skeleton.joints[joint].world=current_joint_pose(joint);
        return;
    }
    channels=sample_clip(clip,animation_time_seconds_);
    if(locomotion_entity_!=0U&&!locomotion_heading_joint_.empty()){
        auto& heading=channels[locomotion_heading_joint_];heading.values[4]=locomotion_heading_degrees_-world_.transforms.at(locomotion_entity_).rotation.y;heading.initialized[4]=true;
    }
    double blend_alpha=1.0;
    std::unordered_map<std::string,Channels> previous_channels;
    if(!previous_animation_id_.empty()&&animation_blend_duration_seconds_>0.0){const auto previous=world_.animation_clips.find(previous_animation_id_);if(previous!=world_.animation_clips.end()&&previous->second.skeleton_id==clip.skeleton_id){animation_blend_elapsed_seconds_+=std::max(0.0,delta_seconds);blend_alpha=std::clamp(animation_blend_elapsed_seconds_/animation_blend_duration_seconds_,0.0,1.0);if(blend_alpha<1.0)blend_alpha=blend_alpha*blend_alpha*(3.0-2.0*blend_alpha);previous_channels=sample_clip(previous->second,previous_animation_time_seconds_);}else blend_alpha=1.0;}
    if(locomotion_entity_!=0U&&!locomotion_heading_joint_.empty()&&!previous_animation_id_.empty()){
        const auto previous=world_.animation_clips.find(previous_animation_id_);
        if(previous!=world_.animation_clips.end()){
            auto& heading=previous_channels[locomotion_heading_joint_];heading.values[4]=previous_locomotion_heading_degrees_-world_.transforms.at(locomotion_entity_).rotation.y;heading.initialized[4]=true;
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
    }else previous_animation_id_.clear();
    for(auto& joint:skeleton.joints){joint.local=joint.rest_local;const auto values=channels.find(joint.id);if(values!=channels.end()){const auto& channel=values->second;if(channel.initialized[0])joint.local[12]=channel.values[0];if(channel.initialized[1])joint.local[13]=channel.values[1];if(channel.initialized[2])joint.local[14]=channel.values[2];if(channel.initialized[3]||channel.initialized[4]||channel.initialized[5]){Matrix4 rest=joint.rest_local;rest[12]=rest[13]=rest[14]=0.0;const auto rotation=rotation_matrix(channel.initialized[3]?channel.values[3]:0.0,channel.initialized[4]?channel.values[4]:0.0,channel.initialized[5]?channel.values[5]:0.0);const double tx=joint.local[12],ty=joint.local[13],tz=joint.local[14];joint.local=multiply_matrix(rotation,rest);joint.local[12]=tx;joint.local[13]=ty;joint.local[14]=tz;}for(int axis=0;axis<3;++axis)if(channel.initialized[6+axis]){const double length=std::sqrt(joint.local[axis*4]*joint.local[axis*4]+joint.local[axis*4+1]*joint.local[axis*4+1]+joint.local[axis*4+2]*joint.local[axis*4+2]);const double factor=channel.values[6+axis]/std::max(1.0e-12,length);joint.local[axis*4]*=factor;joint.local[axis*4+1]*=factor;joint.local[axis*4+2]*=factor;}}
        joint.world=joint.parent_index>=0?multiply_matrix(joint.local,skeleton.joints[static_cast<std::size_t>(joint.parent_index)].world):joint.local;
    }
}

std::string facial_control_key(const std::string& rig_id,const std::string& control_id){
    return rig_id+'\x1f'+control_id;
}

std::unordered_map<std::string,double> resolved_facial_control_values(const std::vector<FacialControl>& controls){
    std::unordered_map<std::string,double> values;
    std::unordered_set<std::string> rigs;
    values.reserve(controls.size());
    for(const auto& control:controls){
        const double span=control.maximum-control.minimum;
        values[facial_control_key(control.rig_id,control.id)]=span>1.0e-9
            ?std::clamp((control.value-control.minimum)/span,0.0,1.0):0.0;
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

void Runtime::apply_facial_joint_drives() {
    const auto started = Clock::now();
    profile_.facial_driver_candidates = world_.facial_joint_drivers.size();
    profile_.facial_active_drivers = 0;
    double facial_camera_distance = 0.0;
    bool facial_distance_available = false;
    for (const auto& [camera_entity, camera] : world_.cameras) {
        if (!camera.active || !world_.transforms.contains(camera_entity)) continue;
        for (const auto& [entity, role] : world_.roles) {
            if ((role != "player" && role != "character") || !world_.transforms.contains(entity)) continue;
            const double distance = vector_length(subtract(
                world_.transforms.at(camera_entity).position, world_.transforms.at(entity).position));
            if (!facial_distance_available || distance < facial_camera_distance) facial_camera_distance = distance;
            facial_distance_available = true;
        }
    }
    profile_.facial_lod_level = resolve_facial_lod_level(
        facial_camera_distance, facial_distance_available);
    profile_.facial_oral_contact_profiles = world_.oral_cavity_profiles.size();
    profile_.facial_oral_contact_corrections = 0;
    struct Drive {
        double translation[3]{};
        double rotation[3]{};
        double scale[3]{};
    };
    std::unordered_map<std::string, Drive> drives;
    const auto controls=resolved_facial_control_values(world_.facial_controls);
    for (const auto& driver : world_.facial_joint_drivers) {
        if (profile_.facial_lod_level >= 3 || driver.lod_tier < profile_.facial_lod_level) continue;
        const auto control = controls.find(driver.rig_id + '\x1f' + driver.control_id);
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
    if (drives.empty() && world_.oral_cavity_profiles.empty()) {
        profile_.facial_joint_ms = milliseconds(started, Clock::now());
        return;
    }
    for (auto& [skeleton_id, skeleton] : world_.skeletons) {
        (void)skeleton_id;
        // Rebuild the hierarchy from local animation results. Applying a jaw
        // correction directly to a world matrix left its lips, tongue, and chin
        // behind; evaluating in hierarchy order gives descendants the corrected
        // parent while keeping the authored local pose immutable between ticks.
        for (auto& joint : skeleton.joints) {
            auto found = drives.find(joint.id);
            if (found == drives.end()) found = drives.find(joint.name);
            if (found == drives.end()) {
                const auto separator = joint.id.rfind("::");
                if (separator != std::string::npos) found = drives.find(joint.id.substr(separator + 2));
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
                const auto separator = joint.id.rfind("::");
                const auto short_id = separator == std::string::npos ? joint.id : joint.id.substr(separator + 2);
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
            joint.world = joint.parent_index >= 0
                ? multiply_matrix(local, skeleton.joints[static_cast<std::size_t>(joint.parent_index)].world)
                : local;
        }
    }
    profile_.facial_joint_ms = milliseconds(started, Clock::now());
}

void Runtime::apply_physical_animation_drives(double step_seconds) {
    if (step_seconds <= 0.0) return;
    constexpr double radians_per_degree = 0.017453292519943295;
    for (const auto& binding : world_.physical_animation_bindings) {
        auto skeleton = world_.skeletons.find(binding.skeleton_id);
        auto body = world_.rigid_bodies.find(binding.body);
        auto transform = world_.transforms.find(binding.body);
        if (skeleton == world_.skeletons.end() || body == world_.rigid_bodies.end() ||
            transform == world_.transforms.end() || !body->second.dynamic || body->second.kinematic) continue;
        const auto joint_index = skeleton->second.joint_indices.find(binding.joint_id);
        if (joint_index == skeleton->second.joint_indices.end()) continue;
        const Matrix4& target = skeleton->second.joints[joint_index->second].world;
        const WorldVector3 target_position{target[12], target[13], target[14]};
        const WorldVector3 position_error = subtract(target_position, transform->second.position);
        double lifecycle_muscle = 1.0;
        if (const auto state = ragdoll_states_.find(binding.skeleton_id); state != ragdoll_states_.end())
            lifecycle_muscle = 1.0 +
                (state->second.diagnostic.effective_muscle_strength - 1.0) * binding.ragdoll_weight;
        const double strength = binding.pose_drive_strength * binding.muscle_strength * lifecycle_muscle;
        const double spring = 120.0 * strength;
        WorldVector3 force = subtract(scale(position_error, spring), scale(body->second.velocity, binding.damping * 12.0));
        const double force_length = vector_length(force);
        if (force_length > binding.maximum_force && force_length > 1.0e-12)
            force = scale(force, binding.maximum_force / force_length);
        body->second.velocity = add(body->second.velocity, scale(force, step_seconds / std::max(1.0e-9, body->second.mass)));

        const double target_y = std::asin(std::clamp(-target[2], -1.0, 1.0));
        const double target_x = std::atan2(target[6], target[10]);
        const double target_z = std::atan2(target[1], target[0]);
        const WorldVector3 rotation_error{
            target_x - transform->second.rotation.x * radians_per_degree,
            target_y - transform->second.rotation.y * radians_per_degree,
            target_z - transform->second.rotation.z * radians_per_degree,
        };
        WorldVector3 torque = subtract(scale(rotation_error, spring * 0.5), scale(body->second.angular_velocity, binding.damping * 8.0));
        const double torque_length = vector_length(torque);
        if (torque_length > binding.maximum_force && torque_length > 1.0e-12)
            torque = scale(torque, binding.maximum_force / torque_length);
        body->second.angular_velocity = add(body->second.angular_velocity, {
            torque.x * step_seconds / std::max(1.0e-9, body->second.inertia_diagonal.x),
            torque.y * step_seconds / std::max(1.0e-9, body->second.inertia_diagonal.y),
            torque.z * step_seconds / std::max(1.0e-9, body->second.inertia_diagonal.z),
        });
        body->second.sleeping = false;
    }
}

void Runtime::blend_physical_animation_pose() {
    for (const auto& binding : world_.physical_animation_bindings) {
        auto skeleton = world_.skeletons.find(binding.skeleton_id);
        const auto transform = world_.transforms.find(binding.body);
        if (skeleton == world_.skeletons.end() || transform == world_.transforms.end()) continue;
        const auto joint_index = skeleton->second.joint_indices.find(binding.joint_id);
        if (joint_index == skeleton->second.joint_indices.end()) continue;
        Matrix4& pose = skeleton->second.joints[joint_index->second].world;
        double lifecycle_blend = 1.0;
        if (const auto state = ragdoll_states_.find(binding.skeleton_id); state != ragdoll_states_.end())
            lifecycle_blend = state->second.diagnostic.effective_physics_blend * binding.ragdoll_weight;
        const double blend = binding.physics_blend * binding.muscle_strength * lifecycle_blend;
        const Matrix4 body_rotation = rotation_matrix(
            transform->second.rotation.x, transform->second.rotation.y, transform->second.rotation.z);
        for (std::size_t index = 0; index < 12; ++index)
            pose[index] = pose[index] * (1.0 - blend) + body_rotation[index] * blend;
        pose[12] = pose[12] * (1.0 - blend) + transform->second.position.x * blend;
        pose[13] = pose[13] * (1.0 - blend) + transform->second.position.y * blend;
        pose[14] = pose[14] * (1.0 - blend) + transform->second.position.z * blend;
    }
}

bool Runtime::enter_ragdoll(const std::string& skeleton_id, EntityId character_root,
                            double blend_seconds, double muscle_strength) {
    if (!world_.skeletons.contains(skeleton_id) || character_root == 0U ||
        !world_.transforms.contains(character_root) || !world_.rigid_bodies.contains(character_root) ||
        !std::isfinite(blend_seconds) ||
        !std::isfinite(muscle_strength) || blend_seconds < 0.0)
        return false;
    const bool has_physics = std::any_of(
        world_.physical_animation_bindings.begin(), world_.physical_animation_bindings.end(),
        [&](const PhysicalAnimationBinding& binding) {
            return binding.skeleton_id == skeleton_id && world_.rigid_bodies.contains(binding.body) &&
                world_.transforms.contains(binding.body);
        });
    if (!has_physics) return false;
    RagdollState& state = ragdoll_states_[skeleton_id];
    state = {};
    state.diagnostic.skeleton_id = skeleton_id;
    state.diagnostic.character_root = character_root;
    state.diagnostic.phase = blend_seconds <= 1.0e-9 ? RagdollPhase::ragdoll : RagdollPhase::entering;
    state.diagnostic.phase_alpha = blend_seconds <= 1.0e-9 ? 1.0 : 0.0;
    state.diagnostic.effective_muscle_strength = 1.0;
    state.diagnostic.effective_physics_blend = blend_seconds <= 1.0e-9 ? 1.0 : 0.0;
    state.diagnostic.movement_locked = true;
    state.enter_seconds = blend_seconds;
    state.ragdoll_muscle_strength = std::clamp(muscle_strength, 0.0, 1.0);
    world_.events.push_back("RagdollRequested:" + skeleton_id);
    if (state.diagnostic.phase == RagdollPhase::ragdoll)
        world_.events.push_back("RagdollEntered:" + skeleton_id);
    return true;
}

bool Runtime::recover_ragdoll(const std::string& skeleton_id,
                              double recovery_seconds, double get_up_seconds,
                              std::string face_up_clip, std::string face_down_clip) {
    auto found = ragdoll_states_.find(skeleton_id);
    if (found == ragdoll_states_.end() || !std::isfinite(recovery_seconds) ||
        !std::isfinite(get_up_seconds) || recovery_seconds < 0.0 || get_up_seconds < 0.0 ||
        found->second.diagnostic.phase == RagdollPhase::active)
        return false;
    const auto valid_clip = [&](const std::string& clip_id) {
        if (clip_id.empty()) return true;
        const auto clip = world_.animation_clips.find(clip_id);
        return clip != world_.animation_clips.end() && clip->second.skeleton_id == skeleton_id;
    };
    if (!valid_clip(face_up_clip) || !valid_clip(face_down_clip)) return false;
    RagdollState& state = found->second;
    const auto primary = std::find_if(
        world_.physical_animation_bindings.begin(), world_.physical_animation_bindings.end(),
        [&](const PhysicalAnimationBinding& binding) {
            return binding.skeleton_id == skeleton_id && world_.transforms.contains(binding.body);
        });
    if (primary == world_.physical_animation_bindings.end()) return false;
    const Transform& body_transform = world_.transforms.at(primary->body);
    state.diagnostic.face_up = std::sin(
        static_cast<double>(body_transform.rotation.x) * 0.017453292519943295) >= 0.0;
    state.diagnostic.get_up_variant = state.diagnostic.face_up ? "face_up" : "face_down";
    state.face_up_clip = std::move(face_up_clip);
    state.face_down_clip = std::move(face_down_clip);
    state.diagnostic.selected_get_up_clip = state.diagnostic.face_up
        ? state.face_up_clip : state.face_down_clip;
    Transform& root_transform = world_.transforms.at(state.diagnostic.character_root);
    state.recovery_start = root_transform.position;
    state.recovery_start_yaw = root_transform.rotation.y;
    state.recovery_target_yaw = body_transform.rotation.y;
    state.diagnostic.recovery_position = body_transform.position;
    if (world_.simulation_settings.floor_enabled) {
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
    state.diagnostic.phase = RagdollPhase::recovering;
    state.diagnostic.phase_alpha = recovery_seconds <= 1.0e-9 ? 1.0 : 0.0;
    state.diagnostic.movement_locked = true;
    world_.events.push_back(
        "RagdollRecoveryStarted:" + skeleton_id + ":" + state.diagnostic.get_up_variant);
    return true;
}

const RagdollDiagnostic* Runtime::ragdoll_diagnostic(const std::string& skeleton_id) const noexcept {
    const auto found = ragdoll_states_.find(skeleton_id);
    return found == ragdoll_states_.end() ? nullptr : &found->second.diagnostic;
}

bool Runtime::ragdoll_locks_character(EntityId entity) const noexcept {
    return std::any_of(ragdoll_states_.begin(), ragdoll_states_.end(),
        [entity](const auto& item) {
            return item.second.diagnostic.character_root == entity &&
                item.second.diagnostic.movement_locked;
        });
}

void Runtime::update_ragdoll_lifecycle(double step_seconds) {
    for (auto& [skeleton_id, state] : ragdoll_states_) {
        state.elapsed += step_seconds;
        auto& diagnostic = state.diagnostic;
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
            diagnostic.effective_muscle_strength = state.ragdoll_muscle_strength +
                (1.0 - state.ragdoll_muscle_strength) * diagnostic.phase_alpha;
            diagnostic.effective_physics_blend = 1.0;
            if (auto root = world_.transforms.find(diagnostic.character_root);
                root != world_.transforms.end()) {
                const double alpha = diagnostic.phase_alpha;
                root->second.position = add(
                    state.recovery_start,
                    scale(subtract(diagnostic.recovery_position, state.recovery_start), alpha));
                const double yaw_delta = std::remainder(
                    state.recovery_target_yaw - state.recovery_start_yaw, 360.0);
                root->second.rotation.y = static_cast<float>(state.recovery_start_yaw + yaw_delta * alpha);
            }
            if (diagnostic.phase_alpha >= 1.0) {
                diagnostic.phase = RagdollPhase::getting_up;
                state.elapsed = 0.0;
                if (!diagnostic.selected_get_up_clip.empty()) {
                    previous_animation_id_ = active_animation_id_;
                    active_animation_id_ = diagnostic.selected_get_up_clip;
                    animation_time_seconds_ = 0.0;
                    animation_playing_ = true;
                }
                world_.events.push_back(
                    "RagdollGetUpStarted:" + skeleton_id + ":" + diagnostic.get_up_variant);
            }
        } else if (diagnostic.phase == RagdollPhase::getting_up) {
            diagnostic.phase_alpha = alpha_for(state.get_up_seconds);
            diagnostic.effective_muscle_strength = 1.0;
            diagnostic.effective_physics_blend = 1.0 - diagnostic.phase_alpha;
            if (diagnostic.phase_alpha >= 1.0) {
                diagnostic.phase = RagdollPhase::active;
                diagnostic.movement_locked = false;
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
            if (!world_.transforms.contains(obstacle) || !world_.colliders.contains(obstacle)) continue;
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
                    world_.variables[world_.name(door) + ".open"] = open ? 1.0 : 0.0;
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
                    previous_animation_id_ = active_animation_id_;
                    previous_animation_time_seconds_ = animation_time_seconds_;
                    animation_blend_duration_seconds_ = std::max(0.0, argument_real(item, 13, 0.08));
                    animation_blend_elapsed_seconds_ = 0.0;
                    animation_time_seconds_ = 0.0;
                    active_animation_id_ = selected_clip;
                    animation_playing_ = true;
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
                    const double yaw = camera_orbit_yaw_degrees_ * 0.017453292519943295;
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
                    const double yaw = camera_orbit_yaw_degrees_ * 0.017453292519943295;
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
                const auto pickup = resolve_entity(args[1]);
                if (pickup == 0U || !world_.transforms.contains(pickup)) continue;
                const double radius = std::max(0.0, argument_real(item, 5, 1.5));
                if (vector_length(subtract(
                        world_.transforms.at(pickup).position,
                        world_.transforms.at(player).position)) > radius) continue;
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
                world_.variables[args[0] + ".inventory_count"] += amount;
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
                if (primary_action_pressed_ && !primary_action_was_pressed_ && cooldown <= 0.0) {
                    if (kind == "sword") {
                        const double range = std::max(0.1, argument_real(item, 2, 2.6));
                        EntityId target = 0U;
                        double nearest = range;
                        for (const auto& [entity, role] : world_.roles) {
                            if (role != "enemy" || !world_.transforms.contains(entity)) continue;
                            const double distance = vector_length(subtract(
                                world_.transforms.at(entity).position, world_.transforms.at(player).position));
                            if (distance <= nearest) { target = entity; nearest = distance; }
                        }
                        world_.events.push_back("SwordSwung:" + args[0]);
                        if (target != 0U) {
                            const std::string enemy_name = world_.name(target);
                            auto health = world_.variables.try_emplace(enemy_name + ".health", 100.0).first;
                            health->second -= std::max(0.0, argument_real(item, 1, 42.0));
                            world_.events.push_back("SwordHit:" + enemy_name);
                            if (health->second <= 0.0) {
                                world_.variables[args[0] + ".score"] += 100.0;
                                world_.destroy_entity(target);
                            }
                        }
                        cooldown = 0.45;
                    } else if (kind == "throwable" && gameplay_item_counts_[player][equipped] > 0) {
                        --gameplay_item_counts_[player][equipped];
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
                                source.position, add({0.0, 1.2, 0.0}, scale(direction, 0.8)));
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
                const double radius = std::max(0.0, argument_real(item, 1, 1.5));
                std::vector<EntityId> collected;
                for (const auto& [entity, role] : world_.roles) {
                    if (role != "pickup" || !world_.transforms.contains(entity)) continue;
                    const double distance = vector_length(subtract(
                        world_.transforms.at(entity).position, world_.transforms.at(player).position));
                    if (distance <= radius) collected.push_back(entity);
                }
                for (const auto entity : collected) {
                    const std::string pickup_name = world_.name(entity);
                    world_.variables[args[0] + ".pickups_collected"] += 1.0;
                    world_.events.push_back("PickupCollected:" + pickup_name);
                    world_.destroy_entity(entity);
                }
            } else if (item.operation == "platform.drop_through" && args.size() >= 2) {
                const auto player = resolve_entity(args[0]);
                if (player == 0U || !world_.colliders.contains(player))
                    throw std::runtime_error("drop-through player collider not found: " + args[0]);
                auto& remaining = platform_drop_through_seconds_[player];
                remaining = std::max(0.0, remaining - std::max(0.0F, delta_seconds));
                auto& collider = world_.colliders.at(player);
                if (drop_through_pressed_ && !drop_through_was_pressed_) {
                    platform_original_collision_masks_.try_emplace(player, collider.mask);
                    collider.mask &= ~2U;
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
                auto health = world_.variables.try_emplace(args[0] + ".health", 100.0).first;
                const bool target_alive = world_.variables.find(args[0] + ".alive") == world_.variables.end() ||
                    world_.variables[args[0] + ".alive"] > 0.5;
                const bool target_vulnerable = world_.variables[args[0] + ".respawn_invulnerability"] <= 0.0;
                if (!target_alive || !target_vulnerable) continue;
                for (const auto& [enemy, role] : world_.roles) {
                    if (role != "enemy" || !world_.transforms.contains(enemy)) continue;
                    auto& cooldown = combat_ai_attack_cooldowns_[enemy];
                    cooldown = std::max(0.0, cooldown - std::max(0.0F, delta_seconds));
                    const double distance = vector_length(subtract(
                        world_.transforms.at(enemy).position, world_.transforms.at(target).position));
                    if (distance <= std::max(0.0, argument_real(item, 1, 1.8)) && cooldown <= 0.0) {
                        const double reduction = std::clamp(
                            world_.variables[args[0] + ".shield_damage_reduction"], 0.0, 0.95);
                        health->second = std::max(0.0, health->second -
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
                const auto* state = ragdoll_diagnostic(args[1]);
                if (state == nullptr || state->character_root != id ||
                    !recover_ragdoll(args[1], argument_real(item, 2, 0.35),
                                     argument_real(item, 3, 0.45),
                                     args.size() > 4 ? args[4] : std::string{},
                                     args.size() > 5 ? args[5] : std::string{}))
                    throw std::runtime_error("unable to recover ragdoll for skeleton: " + args[1]);
            } else if (item.operation == "character.move" && args.size() >= 6 &&
                       ragdoll_locks_character(resolve_entity(args[0]))) {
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
                            if(other==id||obstacle.trigger||!world_.transforms.contains(other))continue;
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
                // Preserve requested travel speed along an incline, rather than
                // increasing total speed by treating its vertical rise as free.
                const double terrain_speed=terrain_characters_.contains(id)&&terrain_characters_.at(id).grounded?terrain_characters_.at(id).ground_normal.y:1.0;
                const double maximum_speed=std::max(0.0,argument_real(item,1,5.5));
                // Match controller travel to the capture's real gait speed.
                // Driving every direction at one generic speed made lateral
                // walk play more than three times faster than lateral run.
                double captured_speed=0.0;
                if(const auto active=world_.animation_clips.find(active_animation_id_);
                   active!=world_.animation_clips.end()){
                    captured_speed=active->second.reference_speed;
                    if(captured_speed>0.0&&directional_blend_weight_>1.0e-6&&
                       !directional_blend_animation_id_.empty()){
                        const auto secondary=world_.animation_clips.find(directional_blend_animation_id_);
                        if(secondary!=world_.animation_clips.end()&&secondary->second.reference_speed>0.0)
                            captured_speed+=(secondary->second.reference_speed-captured_speed)*directional_blend_weight_;
                    }
                }
                const bool captured_crawl=active_animation_id_.rfind("tc_crawl",0)==0;
                const bool captured_crouch=active_animation_id_.rfind("tc_crouch",0)==0;
                double requested_gait_speed=0.0;
                if(effective_stance==2)
                    requested_gait_speed=captured_crawl&&captured_speed>0.0?captured_speed:0.39;
                else if(effective_stance==1)
                    requested_gait_speed=captured_crouch&&captured_speed>0.0?captured_speed:0.68;
                else if(sprint_pressed_&&sprint_allowed_)
                    // Force entry into the high gait from a walk, then lock to
                    // the chosen run/sprint capture once it is active.
                    requested_gait_speed=(active_animation_id_.rfind("tc_run",0)==0||
                                          active_animation_id_.rfind("tc_sprint",0)==0)&&captured_speed>0.0?
                        captured_speed:maximum_speed;
                else
                    requested_gait_speed=captured_speed>0.0&&captured_speed<2.4?captured_speed:std::min(2.2,maximum_speed);
                const double speed=std::min(maximum_speed,requested_gait_speed)*terrain_speed;
                double acceleration = std::max(0.0, argument_real(item, 2, 30.0));
                const double deceleration = std::max(0.0, argument_real(item, 3, 38.0));
                const double air_control = std::clamp(argument_real(item, 4, 0.35), 0.0, 1.0);
                bool grounded = character_has_ground_support(
                    id, std::max(0.08, argument_real(item, 7, 0.25)));
                if (!grounded) acceleration *= air_control;
                double input_x = static_cast<double>(input_axis_.x);
                double input_z = static_cast<double>(input_axis_.y);
                if (args[5] == "plane_2d") input_z = 0.0;
                const double length = std::sqrt(input_x * input_x + input_z * input_z);
                if (length > 1.0) { input_x /= length; input_z /= length; }
                const double requested_local_x = input_x, requested_local_z = input_z;
                if (args[5] != "plane_2d") {
                    const double yaw = camera_orbit_yaw_degrees_ * 0.017453292519943295;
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
                        const double ground_snap = std::max(0.0, argument_real(item, 7, 0.25));
                        if (ground_snap > 0.0 && body.velocity.y <= 0.0) {
                            const CharacterMoveResult ground_move = move_capsule(
                                capsule_center, {0.0, -ground_snap, 0.0},
                                collider->second.radius, collider->second.half_height,
                                0.005, 4, collider->second.mask, id);
                            const bool found_support = std::any_of(
                                ground_move.hits.begin(), ground_move.hits.end(),
                                [](const auto& hit) { return hit.normal.y > 0.45; });
                            if (found_support) {
                                world_.transforms.at(id).position = subtract(ground_move.position, capsule_offset);
                                capsule_center = ground_move.position;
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
                       ragdoll_locks_character(resolve_entity(args[0]))) {
                character_jump_buffer_seconds_[resolve_entity(args[0])] = 0.0;
            } else if (item.operation == "character.jump" && args.size() >= 4) {
                const auto id = resolve_entity(args[0]);
                if (id == 0U || !world_.rigid_bodies.contains(id))
                    throw std::runtime_error("character rigid body not found: " + args[0]);
                const bool grounded = character_has_ground_support(id, 0.14);
                const double coyote_time = std::max(0.0, argument_real(item, 2, 0.1));
                const double jump_buffer = std::max(0.0, argument_real(item, 3, 0.12));
                auto& ground_grace = character_ground_grace_seconds_[id];
                auto& buffered_jump = character_jump_buffer_seconds_[id];
                ground_grace = grounded ? coyote_time : std::max(0.0, ground_grace - std::max(0.0F, delta_seconds));
                if (jump_pressed_ && !jump_was_pressed_ && character_effective_stance_[id]==0)
                    buffered_jump = jump_buffer;
                else buffered_jump = std::max(0.0, buffered_jump - std::max(0.0F, delta_seconds));
                if (buffered_jump > 0.0 && ground_grace > 0.0) {
                    auto& body = world_.rigid_bodies.at(id);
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
                if (vehicle_reset_pressed_ && !vehicle_reset_was_pressed_ && spawn_transforms_.contains(id)) {
                    transform = spawn_transforms_.at(id);
                    body.velocity = {};
                    body.angular_velocity = {};
                    speed = 0.0;
                    world_.events.push_back("VehicleReset:" + args[0]);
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
                const double target_speed = throttle * maximum_speed;
                const double rate = (jump_pressed_ || vehicle_handbrake_pressed_) ? handbrake :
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
                elapsed += std::max(0.0F, delta_seconds);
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
                if (reached) {
                    world_.events.push_back("RaceCheckpoint:" + std::to_string(index + 1U));
                    if (index + 1U >= checkpoints.size()) {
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
                if (teleport_pressed && !teleport_was_pressed) {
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
                const bool grab_pressed = xr_grab_pressed_ || melee_pressed_;
                const bool grab_was_pressed = xr_grab_was_pressed_ || melee_was_pressed_;
                if (grab_pressed && !grab_was_pressed) {
                    const double radius = std::max(0.0, argument_real(item, 1, 2.0));
                    EntityId closest = 0U;
                    double closest_distance = radius;
                    for (const auto& [entity, role] : world_.roles) {
                        if (role != "grabbable" || !world_.transforms.contains(entity)) continue;
                        const double distance = vector_length(subtract(
                            world_.transforms.at(entity).position, world_.transforms.at(origin).position));
                        if (distance <= closest_distance) { closest = entity; closest_distance = distance; }
                    }
                    if (closest != 0U) {
                        xr_grabbed_entities_[origin] = closest;
                        world_.events.push_back("XRGrab:" + world_.name(closest));
                    }
                }
                if (!grab_pressed && grab_was_pressed) {
                    if (const auto held = xr_grabbed_entities_.find(origin); held != xr_grabbed_entities_.end()) {
                        world_.events.push_back("XRRelease:" + world_.name(held->second));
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
                if (place_pressed && !place_was_pressed) {
                    const auto& session_transform = world_.transforms.at(session);
                    const double yaw = static_cast<double>(session_transform.rotation.y) * 0.017453292519943295;
                    const double distance = std::max(0.0, argument_real(item, 2, 2.0));
                    world_.transforms.at(placeable).position = add(
                        session_transform.position, {std::sin(yaw) * distance, 0.5, std::cos(yaw) * distance});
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
                    WorldVector3 origin = add(transform.position, {0.0, 1.2, 0.0});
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
                    EntityId ignored = shooter;
                    while (remaining_range > 1.0e-5 && remaining_damage > 1.0e-5) {
                        PhysicsRayHit hit{};
                        if (!raycast(origin, direction, remaining_range, hit, 0xFFFFFFFFU, ignored, true)) break;
                        world_.variables[args[0] + ".last_hitscan_hit_entity"] = static_cast<double>(hit.entity);
                        world_.variables[args[0] + ".last_hitscan_hit_distance"] = hit.distance;
                        world_.variables[args[0] + ".last_hitscan_hit_x"] = hit.point.x;
                        world_.variables[args[0] + ".last_hitscan_hit_y"] = hit.point.y;
                        world_.variables[args[0] + ".last_hitscan_hit_z"] = hit.point.z;
                        world_.events.push_back("HitscanImpact:" + world_.name(hit.entity));
                        spawn_surface_mark(hit.point, hit.normal, {0.1F, 0.09F, 0.08F}, 0.06, 45.0, 128U);
                        const auto role = world_.roles.find(hit.entity);
                        if (role != world_.roles.end() && role->second == "enemy") {
                            spawn_surface_mark(hit.point, hit.normal, {0.34F, 0.015F, 0.01F}, 0.1, 24.0, 128U);
                            const std::string target_name = world_.name(hit.entity);
                            auto health = world_.variables.try_emplace(target_name + ".health", 100.0).first;
                            health->second = std::max(0.0, health->second - remaining_damage);
                            publish_damage_stimulus(shooter, hit.entity, remaining_damage, hit.point);
                            world_.variables[target_name + ".last_damage"] = remaining_damage;
                            world_.variables[target_name + ".zone_damage.torso"] += remaining_damage;
                            world_.events.push_back("CombatHit:" + args[0] + ":" + target_name + ":torso");
                            world_.events.push_back("CombatImpactFX:" + target_name + ":torso");
                            if (health->second <= 0.0) {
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
                    const WorldVector3 origin = add(shooter_transform.position, {0.0, 1.2, 0.0});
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
                        shooter_transform.position, add({0.0, 1.2, 0.0}, scale(direction, 0.8)));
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
                Renderable renderable{};
                renderable.mesh_asset = "builtin:cube";
                renderable.base_color = {0.86F, 0.1F, 0.08F};
                renderable.roughness = 0.45F;
                world_.renderables[enemy] = renderable;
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
                auto health = world_.variables.try_emplace(args[0] + ".health", maximum_health).first;
                if (!dead && health->second <= 0.0) {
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
                        health->second = maximum_health;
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
                if (actor == 0U || target == 0U || !world_.transforms.contains(actor) ||
                    !world_.transforms.contains(target))
                    throw std::runtime_error("AI navigation actor or target not found");
                navigate_actor_to_position(
                    actor, world_.transforms.at(target).position,
                    std::max(0.0, argument_real(item, 2, 2.4)),
                    std::max(0.0, argument_real(item, 3, 1.8)),
                    std::max(0.05, argument_real(item, 4, 0.75)),
                    delta_seconds, args[1]);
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
                const double yaw=camera_orbit_yaw_degrees_*0.017453292519943295;
                const double horizontal=std::hypot(offset_x,offset_z);
                const double vertical=offset_y-look_height;
                const double radius=std::hypot(horizontal,vertical);
                const double pitch=std::clamp(std::atan2(vertical,horizontal)+
                    camera_orbit_pitch_degrees_*0.017453292519943295,-1.3089969389957472,1.3089969389957472);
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
                const bool blocked=sight_distance>1.0e-6 &&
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
                const std::size_t scan_limit = world_.events.size();
                auto& cursor = presentation_event_cursors_[item.node_id];
                cursor = std::min(cursor, scan_limit);
                bool matched = false;
                std::string matched_event;
                for (std::size_t event_index = cursor; event_index < scan_limit; ++event_index) {
                    if (world_.events[event_index].starts_with(args[0])) {
                        matched = true;
                        matched_event = world_.events[event_index];
                        break;
                    }
                }
                cursor = scan_limit;
                if (matched) {
                    if (!args[1].empty()) world_.events.push_back("Audio:" + args[1]);
                    const auto target = world_.find_entity(args[3]);
                    const WorldVector3 origin = target != 0U && world_.transforms.contains(target)
                        ? world_.transforms.at(target).position : WorldVector3{};
                    const float red = std::clamp(argument_number(item, 4, 1.0F), 0.0F, 8.0F);
                    const float green = std::clamp(argument_number(item, 5, 1.0F), 0.0F, 8.0F);
                    const float blue = std::clamp(argument_number(item, 6, 1.0F), 0.0F, 8.0F);
                    const double duration = std::clamp(argument_real(item, 7, 0.42), 0.02, 5.0);
                    const float particle_size = std::clamp(argument_number(item, 8, 0.18F), 0.01F, 4.0F);
                    for (std::size_t particle_index = 0; particle_index < 6U; ++particle_index) {
                        const double angle = static_cast<double>(particle_index) * 1.0471975511965976;
                        const auto entity = world_.create_entity(
                            "__tc_event_fx_" + std::to_string(++presentation_effect_sequence_));
                        world_.transforms.at(entity).position = {
                            origin.x + std::cos(angle) * particle_size,
                            origin.y + 1.0 + (particle_index % 2U) * particle_size,
                            origin.z + std::sin(angle) * particle_size,
                        };
                        world_.transforms.at(entity).scale = {particle_size, particle_size, particle_size};
                        Renderable renderable;
                        renderable.mesh_asset = "builtin:cube";
                        renderable.material_asset = "builtin:default_pbr";
                        renderable.base_color = {red, green, blue};
                        renderable.roughness = 0.12F;
                        renderable.casts_shadow = false;
                        world_.renderables[entity] = std::move(renderable);
                        transient_presentation_effects_.push_back({
                            entity, duration,
                            {std::cos(angle) * 2.2, 1.2 + 0.35 * static_cast<double>(particle_index % 3U),
                             std::sin(angle) * 2.2},
                        });
                    }
                    world_.events.push_back("EffectSpawned:" + args[2] + ":" + matched_event);
                }
            } else if (item.operation == "save.write") {
                world_.events.push_back("SaveRequested");
            } else if(item.operation=="animation.play"&&!args.empty()){
                locomotion_entity_=0U;directional_blend_animation_id_.clear();directional_blend_weight_=0.0;directional_blend_target_animation_id_.clear();directional_blend_target_weight_=0.0;
                if(!world_.animation_clips.contains(args[0]))throw std::runtime_error("animation clip not found: "+args[0]);
                if(active_animation_id_!=args[0]){previous_animation_id_=active_animation_id_;previous_animation_time_seconds_=animation_time_seconds_;animation_blend_duration_seconds_=0.12;animation_blend_elapsed_seconds_=0.0;animation_time_seconds_=0.0;}active_animation_id_=args[0];animation_playing_=true;
                if(args.size()>=2&&args[1]=="restart")animation_time_seconds_=0.0;
            } else if(item.operation=="animation.locomotion"&&args.size()>=8){
                const auto id=resolve_entity(args[0]);
                locomotion_entity_=id;
                if(id==0U||!world_.rigid_bodies.contains(id)||!world_.transforms.contains(id))
                    throw std::runtime_error("locomotion character not found: "+args[0]);
                const bool grounded=character_has_ground_support(id,0.14);
                const auto& velocity=world_.rigid_bodies.at(id).velocity;
                const double planar_speed=std::sqrt(velocity.x*velocity.x+velocity.z*velocity.z);
                const double gait_speed=planar_speed/(terrain_characters_.contains(id)&&terrain_characters_.at(id).grounded?terrain_characters_.at(id).ground_normal.y:1.0);
                const auto motion_intent=motion_intents_.find(id);
                const double requested_speed=motion_intent==motion_intents_.end()?0.0:
                    std::hypot(motion_intent->second.velocity_x,motion_intent->second.velocity_z);
                auto& locomotion_grace=character_locomotion_grace_seconds_[id];
                if(requested_speed>0.05)locomotion_grace=0.14;
                else locomotion_grace=std::max(0.0,locomotion_grace-static_cast<double>(delta_seconds));
                auto& locomotion_moving=character_locomotion_moving_[id];
                if(requested_speed>0.05||planar_speed>0.18||locomotion_grace>0.0)locomotion_moving=true;
                else if(planar_speed<0.08)locomotion_moving=false;
                const double motion_yaw=camera_orbit_yaw_degrees_*0.017453292519943295;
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
                    const auto active=world_.animation_clips.find(active_animation_id_);
                    if(active!=world_.animation_clips.end()){
                        const std::size_t count=!active->second.pose_frames.empty()?active->second.pose_frames.size():
                            static_cast<std::size_t>(std::max(1.0,std::floor(active->second.end_frame-active->second.start_frame+1.0)));
                        const double elapsed_frames=std::max(0.0,std::floor(animation_time_seconds_*active->second.frame_rate));
                        const std::size_t frame=active->second.looping?
                            static_cast<std::size_t>(std::fmod(elapsed_frames,static_cast<double>(count))):
                            static_cast<std::size_t>(std::min(elapsed_frames,static_cast<double>(count-1U)));
                        const auto clip_frames=motion_frame_index_by_clip_.find(active_animation_id_);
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
                        if(candidate_clip==world_.animation_clips.end())continue;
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
                        const bool same_clip=current&&candidate.clip_id==active_animation_id_;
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
                directional_blend_target_animation_id_.clear();
                directional_blend_target_weight_=0.0;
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
                    const double blend_x=motion_intent==motion_intents_.end()?local_velocity_x:motion_intent->second.velocity_x;
                    const double blend_z=motion_intent==motion_intents_.end()?local_velocity_z:motion_intent->second.velocity_z;
                    const double horizontal=std::abs(blend_x),vertical=std::abs(blend_z);
                    const std::size_t horizontal_clip=blend_x>=0.0?right:left;
                    const std::size_t vertical_clip=blend_z>=0.0?forward:back;
                    // Forward/back is the stable phase master whenever that
                    // input exists. The lateral pose can reach weight 1.0
                    // without swapping clocks at the 50/50 boundary.
                    const std::size_t primary=vertical>1.0e-5?vertical_clip:horizontal_clip;
                    desired=args[primary];
                    if(horizontal>1.0e-5&&vertical>1.0e-5){
                        constexpr double half_pi=1.57079632679489661923;
                        directional_blend_target_animation_id_=args[horizontal_clip];
                        directional_blend_target_weight_=std::atan2(horizontal,vertical)/half_pi;
                        // This continuous cardinal blend replaces the authored
                        // diagonal, so its search frame is not phase-compatible.
                        selected_motion_frame=nullptr;
                    }else if(!selected_motion_frame||selected_motion_frame->clip_id!=desired){
                        selected_motion_frame=nullptr;
                    }
                }
                if(!directional_blend_target_animation_id_.empty()){
                    if(directional_blend_animation_id_.empty()||
                       directional_blend_animation_id_==directional_blend_target_animation_id_||
                       directional_blend_weight_<=0.02){
                        directional_blend_animation_id_=directional_blend_target_animation_id_;
                    }else{
                        // Fade the old lateral channel before switching sides.
                        directional_blend_target_weight_=0.0;
                    }
                }
                character_was_grounded_[id]=grounded;
                if(!world_.animation_clips.contains(desired))throw std::runtime_error("locomotion clip not found: "+desired);
                const auto& next_clip=world_.animation_clips.at(desired);
                double next_time=selected_motion_frame&&selected_motion_frame->family!="start"&&selected_motion_frame->family!="land"?static_cast<double>(selected_motion_frame->frame)/std::max(1.0e-6,next_clip.frame_rate):0.0;
                if(active_animation_id_!=desired){
                    previous_locomotion_heading_degrees_=locomotion_heading_degrees_;
                    const auto old=world_.animation_clips.find(active_animation_id_);
                    if(!selected_motion_frame&&old!=world_.animation_clips.end()&&old->second.reference_speed>0.0&&next_clip.reference_speed>0.0){
                        const double old_duration=(old->second.end_frame-old->second.start_frame)/old->second.frame_rate;
                        const double next_duration=(next_clip.end_frame-next_clip.start_frame)/next_clip.frame_rate;
                        if(old_duration>0.0&&next_duration>0.0){
                            double phase=std::fmod(animation_time_seconds_,old_duration)/old_duration;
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
                    previous_animation_id_=active_animation_id_;previous_animation_time_seconds_=animation_time_seconds_;
                    active_animation_id_=desired;animation_time_seconds_=next_time;
                    animation_blend_duration_seconds_=directional?std::max(0.0,argument_real(item,15,0.16)):0.12;
                    if(directional&&args.size()>=20U){
                        const bool entering_prone=desired==args[18]||desired==args[19];
                        const bool leaving_prone=previous_animation_id_==args[18]||previous_animation_id_==args[19];
                        if(entering_prone)animation_blend_duration_seconds_=std::max(animation_blend_duration_seconds_,0.38);
                        else if(leaving_prone)animation_blend_duration_seconds_=std::max(animation_blend_duration_seconds_,0.32);
                    }
                    if(!locomotion_heading_joint_.empty()&&next_clip.reference_speed>0.0&&planar_speed>1.0e-6)
                        animation_blend_duration_seconds_=std::max(animation_blend_duration_seconds_,std::min(0.35,std::abs(std::remainder(static_cast<double>(world_.transforms.at(id).rotation.y)-locomotion_heading_degrees_,360.0))/540.0));
                    if(jump_start_seconds>0.0)animation_blend_duration_seconds_=std::min(animation_blend_duration_seconds_,0.10);
                    if(landing_seconds>0.0)animation_blend_duration_seconds_=std::min(animation_blend_duration_seconds_,0.12);
                    animation_blend_elapsed_seconds_=0.0;animation_playing_=true;
                }
                if(locomotion_heading_joint_.empty()){
                    const auto fallback=world_.animation_clips.find(args[2]);
                    const AnimationClip* heading_clip=next_clip.reference_speed>0.0?&next_clip:(fallback!=world_.animation_clips.end()?&fallback->second:nullptr);
                    if(heading_clip&&heading_clip->reference_speed>0.0){
                        std::vector<std::string> candidates;
                        for(const auto& curve:heading_clip->curves)
                            if(normalized_attribute(curve.attribute)=="rotatey"&&!curve.keys.empty()&&
                               std::all_of(curve.keys.begin(),curve.keys.end(),[&](const auto& key){return std::abs(key.value-heading_clip->direction_degrees)<1.0e-6;}))
                                candidates.push_back(curve.joint_id);
                        if(candidates.size()==1U){
                            locomotion_heading_joint_=candidates.front();
                            const auto authored=character_base_yaw_degrees_.find(id);
                            locomotion_heading_degrees_=authored!=character_base_yaw_degrees_.end()?authored->second:world_.transforms.at(id).rotation.y;
                            previous_locomotion_heading_degrees_=locomotion_heading_degrees_;
                        }
                    }
                }
                if(next_clip.reference_speed>0.0&&!locomotion_heading_joint_.empty()&&planar_speed>1.0e-6)
                    locomotion_heading_degrees_=world_.transforms.at(id).rotation.y;
                double synchronized_reference_speed=next_clip.reference_speed;
                if(synchronized_reference_speed>0.0&&directional_blend_weight_>1.0e-6&&
                   !directional_blend_animation_id_.empty()){
                    const auto secondary=world_.animation_clips.find(directional_blend_animation_id_);
                    if(secondary!=world_.animation_clips.end()&&secondary->second.reference_speed>0.0)
                        synchronized_reference_speed+=(secondary->second.reference_speed-synchronized_reference_speed)*directional_blend_weight_;
                }
                animation_playback_speed_=synchronized_reference_speed>0.0?
                    std::clamp(planar_speed/synchronized_reference_speed,0.05,4.5):1.0;
            } else if(item.operation=="animation.stop"){
                animation_playing_=false;directional_blend_animation_id_.clear();directional_blend_weight_=0.0;directional_blend_target_animation_id_.clear();directional_blend_target_weight_=0.0;
            } else if(item.operation=="animation.set_speed"&&!args.empty()){
                locomotion_entity_=0U;
                animation_playback_speed_=std::clamp(argument_real(item,0,1.0),-8.0,8.0);
            } else if((item.operation=="facial.set_control"&&args.size()>=3)||
                      (item.operation=="facial.look_at"&&args.size()>=12)){
                const auto facial_operation_started=Clock::now();
                const std::string rig_id=args[0];
                const auto rig_control=std::find_if(world_.facial_controls.begin(),world_.facial_controls.end(),[&](const FacialControl& value){return value.rig_id==rig_id;});
                if(rig_control==world_.facial_controls.end())throw std::runtime_error("facial rig not found: "+rig_id);
                const std::string deformer_id=rig_control->deformer_id;
                if(item.operation=="facial.set_control"){
                    const auto control=std::find_if(world_.facial_controls.begin(),world_.facial_controls.end(),[&](const FacialControl& value){return value.rig_id==rig_id&&value.id==args[1];});
                    if(control==world_.facial_controls.end())throw std::runtime_error("facial control not found: "+rig_id+"/"+args[1]);
                    control->value=std::clamp(argument_real(item,2),control->minimum,control->maximum);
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
                        found->value=std::clamp(value,found->minimum,found->maximum);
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
                const auto resolved_controls=resolved_facial_control_values(world_.facial_controls);
                for(auto& target:world_.morph_targets)if(target.deformer_id==deformer_id)target.weight=0.0;
                for(const auto& source:world_.facial_controls)if(source.rig_id==rig_id){const double normalized=resolved_controls.at(facial_control_key(source.rig_id,source.id));for(const auto& output:source.outputs){const double driven=std::clamp(normalized*output.scale,0.0,1.0);for(auto& target:world_.morph_targets)if(target.deformer_id==source.deformer_id&&target.id==output.target_id){if(output.combine=="replace")target.weight=driven;else if(output.combine=="max")target.weight=std::max(target.weight,driven);else target.weight=std::min(1.0,target.weight+driven);}}}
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
                for(const auto& source:world_.facial_controls)if(source.rig_id==rig_id){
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
                    (void)entity;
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
        if (world_.transforms.contains(entity) && world_.entity_active(entity))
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
    for (int index = 0; index < steps; ++index) simulate_step(step);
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
    for (int iteration = 0; iteration < iterations; ++iteration) {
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
            const WorldVector3 correction = scale(position_error, strength);
            if (first_dynamic) first_transform.position = add(first_transform.position, scale(correction, first_inverse_mass / inverse_mass_sum));
            if (second_dynamic) second_transform.position = subtract(second_transform.position, scale(correction, second_inverse_mass / inverse_mass_sum));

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
                const double angle = dot(relative_rotation, joint_axis);
                angular_error = subtract(relative_rotation, scale(joint_axis, angle));
                if (joint.limits_enabled) {
                    const double limited = std::clamp(angle, std::min(joint.minimum_limit, joint.maximum_limit),
                                                       std::max(joint.minimum_limit, joint.maximum_limit));
                    angular_error = add(angular_error, scale(joint_axis, angle - limited));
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
                if (second_dynamic) *reference.second_orientation = normalized_quaternion(multiply_quaternion(
                    *reference.second_orientation, rotation_vector_quaternion(scale(angular_error, -angular_amount * second_angular_weight / angular_weight_sum))));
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

void Runtime::simulate_step(double step) {
    const auto& simulation = world_.simulation_settings;
    const std::string domain = simulation.domain;
    const bool orbital = domain == "galactic" || domain == "astronomical";
    std::unordered_map<EntityId, WorldVector3> previous_positions;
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
    for (auto& [entity, body] : world_.rigid_bodies) {
        if (!body.dynamic || body.kinematic || body.sleeping || !world_.transforms.contains(entity) || !world_.entity_active(entity)) {
            continue;
        }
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
        transform.position.x += body.velocity.x * step;
        transform.position.y += body.velocity.y * step;
        transform.position.z += body.velocity.z * step;
        constexpr double degrees_per_radian = 57.29577951308232;
        transform.rotation.x += static_cast<float>(body.angular_velocity.x * step * degrees_per_radian);
        transform.rotation.y += static_cast<float>(body.angular_velocity.y * step * degrees_per_radian);
        transform.rotation.z += static_cast<float>(body.angular_velocity.z * step * degrees_per_radian);
        const auto collider = world_.colliders.find(entity);
        const double floor_offset = collider == world_.colliders.end() ? 0.5 :
            collider->second.half_extents.y - collider->second.center_offset.y;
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
    profile_.physics_joint_ms += milliseconds(joint_start, Clock::now());
    ++simulation_step_index_;
    if (orbital) return;

    const auto collision_start = Clock::now();

    struct BroadphaseProxy {
        EntityId entity;
        WorldVector3 minimum;
        WorldVector3 maximum;
    };
    struct PreparedCollider {
        EntityId entity{0};
        WorldVector3 extents{};
        BroadphaseProxy proxy{};
    };
    std::vector<EntityId> collider_ids;
    collider_ids.reserve(world_.colliders.size());
    for (const auto& [entity, collider] : world_.colliders) {
        static_cast<void>(collider);
        if (world_.transforms.contains(entity)&&world_.entity_active(entity)) collider_ids.push_back(entity);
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
            const WorldVector3 position = collider_world_center(transform, collider);
            const WorldVector3 offset = subtract(position, transform.position);
            const WorldVector3 previous = previous_positions.contains(entity) ?
                add(previous_positions.at(entity), offset) : position;
            output.proxy = {
                entity,
                {std::min(position.x, previous.x) - output.extents.x,
                 std::min(position.y, previous.y) - output.extents.y,
                 std::min(position.z, previous.z) - output.extents.z},
                {std::max(position.x, previous.x) + output.extents.x,
                 std::max(position.y, previous.y) + output.extents.y,
                 std::max(position.z, previous.z) + output.extents.z},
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
            if (second.minimum.y > first.maximum.y || second.maximum.y < first.minimum.y ||
                second.minimum.z > first.maximum.z || second.maximum.z < first.minimum.z) continue;
            const EntityId minimum = std::min(first.entity, second.entity);
            const EntityId maximum = std::max(first.entity, second.entity);
            candidates.push_back((static_cast<std::uint64_t>(minimum) << 32U) | maximum);
        }
    }
    std::unordered_set<std::uint64_t> disabled_collision_pairs;
    disabled_collision_pairs.reserve(world_.physics_joints.size());
    for (const auto& [unused_joint_id, joint] : world_.physics_joints) {
        static_cast<void>(unused_joint_id);
        if (!joint.enabled || joint.broken || joint.collision_enabled) continue;
        const EntityId minimum = std::min(joint.first, joint.second);
        const EntityId maximum = std::max(joint.first, joint.second);
        disabled_collision_pairs.insert((static_cast<std::uint64_t>(minimum) << 32U) | maximum);
    }
    broadphase_pairs_ = std::max(broadphase_pairs_, candidates.size());
    for (const std::uint64_t encoded : candidates) {
        const EntityId first = static_cast<EntityId>(encoded >> 32U);
        const EntityId second = static_cast<EntityId>(encoded & 0xFFFFFFFFULL);
        auto first_body = world_.rigid_bodies.find(first);
        auto second_body = world_.rigid_bodies.find(second);
        const bool first_dynamic = first_body != world_.rigid_bodies.end() && first_body->second.dynamic && !first_body->second.kinematic;
        const bool second_dynamic = second_body != world_.rigid_bodies.end() && second_body->second.dynamic && !second_body->second.kinematic;
        if (!first_dynamic && !second_dynamic) continue;
        auto& first_transform = world_.transforms[first];
        auto& second_transform = world_.transforms[second];
        const auto& first_collider = world_.colliders.at(first);
        const auto& second_collider = world_.colliders.at(second);
        if (disabled_collision_pairs.contains(encoded)) continue;
        if ((first_collider.mask & second_collider.layer) == 0U || (second_collider.mask & first_collider.layer) == 0U) continue;
        const bool continuous_pair = previous_positions.contains(first) || previous_positions.contains(second);
        ContactManifold contact = collider_manifold(
            first_transform, first_collider, second_transform, second_collider);
        if (!contact.hit && continuous_pair) {
            const WorldVector3 first_previous = previous_positions.contains(first) ? previous_positions.at(first) : first_transform.position;
            const WorldVector3 second_previous = previous_positions.contains(second) ? previous_positions.at(second) : second_transform.position;
            const WorldVector3 relative_start = subtract(second_previous, first_previous);
            const WorldVector3 relative_end = subtract(second_transform.position, first_transform.position);
            const WorldVector3 motion = subtract(relative_end, relative_start);
            const double radius = vector_length(collider_extents.at(first)) + vector_length(collider_extents.at(second));
            const double a = dot(motion, motion), b = 2.0 * dot(relative_start, motion);
            const double c = dot(relative_start, relative_start) - radius * radius;
            const double discriminant = b * b - 4.0 * a * c;
            if (a > 1.0e-12 && discriminant >= 0.0) {
                const double time = (-b - std::sqrt(discriminant)) / (2.0 * a);
                if (time >= 0.0 && time <= 1.0) {
                    if (first_dynamic) first_transform.position = add(first_previous, scale(subtract(first_transform.position, first_previous), time));
                    if (second_dynamic) second_transform.position = add(second_previous, scale(subtract(second_transform.position, second_previous), time));
                    contact.normal = normalize(add(relative_start, scale(motion, time)), {1.0, 0.0, 0.0});
                    contact.point = scale(add(first_transform.position, second_transform.position), 0.5);
                    contact.penetration = 1.0e-6;
                    contact.hit = true;
                }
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
        const double inverse_mass_sum = first_inverse_mass + second_inverse_mass;
        if (inverse_mass_sum <= 0.0) continue;
        const int contact_iterations = std::max(1, simulation.contact_solver_iterations);
        const double correction_fraction = 1.0 - std::pow(0.2, 1.0 / static_cast<double>(contact_iterations));
        const double resolved_fraction = 1.0 - std::pow(1.0 - correction_fraction, contact_iterations);
        const WorldVector3 correction = scale(contact.normal, contact.penetration / inverse_mass_sum * resolved_fraction);
        if (first_dynamic) first_transform.position = subtract(first_transform.position, scale(correction, first_inverse_mass));
        if (second_dynamic) second_transform.position = add(second_transform.position, scale(correction, second_inverse_mass));
        const WorldVector3 first_velocity = first_dynamic ? first_body->second.velocity : WorldVector3{};
        const WorldVector3 second_velocity = second_dynamic ? second_body->second.velocity : WorldVector3{};
        WorldVector3 relative_velocity = subtract(second_velocity, first_velocity);
        const double velocity_along_normal = dot(relative_velocity, contact.normal);
        if (velocity_along_normal >= 0.0) continue;
        const float restitution = std::clamp(std::max(first_collider.restitution, second_collider.restitution), 0.0F, 1.0F);
        const double impulse_amount = -(1.0 + restitution) * velocity_along_normal / inverse_mass_sum;
        const WorldVector3 impulse = scale(contact.normal, impulse_amount);
        if (first_dynamic) first_body->second.velocity = subtract(first_body->second.velocity, scale(impulse, first_inverse_mass));
        if (second_dynamic) second_body->second.velocity = add(second_body->second.velocity, scale(impulse, second_inverse_mass));
        relative_velocity = subtract(second_dynamic ? second_body->second.velocity : WorldVector3{}, first_dynamic ? first_body->second.velocity : WorldVector3{});
        const WorldVector3 tangent_unscaled = subtract(relative_velocity, scale(contact.normal, dot(relative_velocity, contact.normal)));
        const WorldVector3 tangent = normalize(tangent_unscaled, {});
        double friction_impulse = -dot(relative_velocity, tangent) / inverse_mass_sum;
        const double friction = std::sqrt(static_cast<double>(first_collider.friction) * second_collider.friction);
        friction_impulse = std::clamp(friction_impulse, -impulse_amount * friction, impulse_amount * friction);
        const WorldVector3 tangent_impulse = scale(tangent, friction_impulse);
        if (first_dynamic) first_body->second.velocity = subtract(first_body->second.velocity, scale(tangent_impulse, first_inverse_mass));
        if (second_dynamic) second_body->second.velocity = add(second_body->second.velocity, scale(tangent_impulse, second_inverse_mass));
    }
    for (auto& [unused_entity, body] : world_.rigid_bodies) {
        static_cast<void>(unused_entity);
        if (!body.dynamic || body.kinematic || !body.allow_sleep) {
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

bool Runtime::character_has_ground_support(EntityId entity, double probe_distance) const {
    if (!world_.transforms.contains(entity) || !world_.colliders.contains(entity)) return false;
    if (const auto terrain = terrain_characters_.find(entity);
        terrain != terrain_characters_.end() && terrain->second.grounded) return true;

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
        if (support_normal.y > 0.45) return true;
    }

    const auto& transform = world_.transforms.at(entity);
    const auto& collider = world_.colliders.at(entity);
    const WorldVector3 offset = collider.world_up
        ? collider.center_offset : rotate_local_vector(collider.center_offset, transform.rotation);
    const WorldVector3 center = add(transform.position, offset);
    const double distance = std::clamp(probe_distance, 0.03, 0.5);
    if (collider.shape == ColliderShape::capsule) {
        PhysicsSweepHit hit{};
        if (sweep_capsule(
                center, {0.0, -distance, 0.0}, collider.radius, collider.half_height,
                hit, collider.mask, entity, true) && hit.normal.y > 0.45) return true;
    } else {
        const double foot = center.y - collider.half_extents.y;
        PhysicsRayHit hit{};
        if (raycast(
                {center.x, foot + 0.02, center.z}, {0.0, -1.0, 0.0}, distance + 0.02,
                hit, collider.mask, entity, true) && hit.normal.y > 0.45) return true;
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
        if (entity == ignored_entity || (ignore_triggers && collider.trigger) ||
            (collider.layer & layer_mask) == 0U || !world_.transforms.contains(entity) ||
            !world_.entity_active(entity)) continue;
        const Transform& obstacle_transform = world_.transforms.at(entity);
        const WorldVector3 obstacle_center = collider_world_center(obstacle_transform, collider);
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
    std::vector<EntityId> candidates;
    candidates.reserve(world_.colliders.size());
    for (const auto& [entity, collider] : world_.colliders) {
        if (entity == ignored_entity || (ignore_triggers && collider.trigger) ||
            (collider.layer & layer_mask) == 0U || !world_.transforms.contains(entity) ||
            !world_.entity_active(entity))
            continue;
        const Transform& obstacle_transform = world_.transforms.at(entity);
        const WorldVector3 obstacle_center = collider_world_center(obstacle_transform, collider);
        const WorldVector3 obstacle_extents = collider_world_half_extents(obstacle_transform, collider);
        if (obstacle_center.x + obstacle_extents.x < sweep_min.x ||
            obstacle_center.y + obstacle_extents.y < sweep_min.y ||
            obstacle_center.z + obstacle_extents.z < sweep_min.z ||
            obstacle_center.x - obstacle_extents.x > sweep_max.x ||
            obstacle_center.y - obstacle_extents.y > sweep_max.y ||
            obstacle_center.z - obstacle_extents.z > sweep_max.z)
            continue;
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
    const WorldVector3 ray = normalize(direction, {});
    if (vector_length(ray) <= 1.0e-12 || maximum_distance < 0.0) return false;
    bool found = false;
    double closest = maximum_distance;
    for (const auto& [entity, collider] : world_.colliders) {
        if (entity == ignored_entity || (ignore_triggers && collider.trigger) ||
            (collider.layer & layer_mask) == 0U ||
            !world_.transforms.contains(entity) || !world_.entity_active(entity)) continue;
        const auto& transform = world_.transforms.at(entity);
        const auto [effective_transform, effective_collider] =
            effective_primitive_collider(transform, collider);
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

bool read_validated_save_file(const std::filesystem::path& candidate, std::string& payload) {
    std::error_code size_error;
    const auto size = std::filesystem::file_size(candidate, size_error);
    if (size_error || size == 0 || size > kMaximumSaveBytes) return false;
    std::ifstream input(candidate, std::ios::binary);
    if (!input) return false;
    payload.resize(static_cast<std::size_t>(size));
    input.read(payload.data(), static_cast<std::streamsize>(size));
    if (!input) return false;
    const auto header_end = payload.find('\n');
    if (header_end == std::string::npos) return false;
    const auto header = payload.substr(0, header_end);
    if (payload.back() != '\n') return false;
    if (header == "TCSAVE\t1" || header == "TCSAVE\t2") return true;
    if (header != "TCSAVE\t3") return false;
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
                 ((row[0] == "BODY" && (row.size() == 17 || row.size() == 23)) ||
                  (row[0] == "JOINTSTATE" && (row.size() == 4 || row.size() == 10))));
            if (!shape_valid) return false;
            if (row[0] != "SCENE" && !valid_encoded_save_name(row[1])) return false;
            const std::string record_key = row[0] == "SCENE" ? "SCENE" : row[0] + "\t" + decode(row[1]);
            if (!seen_records.insert(record_key).second) return false;
            if (row[0] == "SCENE" &&
                (row[1].size() != 24 || !std::all_of(row[1].begin(), row[1].end(), [](unsigned char ch) {
                    return std::isxdigit(ch) != 0;
                }))) return false;
            ++record_count;
            if (row[0] == "SCENE") continue;
            const std::size_t first_numeric = row[0] == "JOINTSTATE" ? 4U : 2U;
            for (std::size_t index = first_numeric; index < row.size(); ++index) {
                if (row[0] == "BODY" && (index == 20U || index == 21U)) {
                    if (row[index] != "0" && row[index] != "1") return false;
                    continue;
                }
                std::size_t used = 0;
                const double value = std::stod(row[index], &used);
                if (used != row[index].size() || !std::isfinite(value)) return false;
                if (row[0] == "BODY" && index >= 5U && index <= 10U) {
                    const float narrowed = std::stof(row[index]);
                    if (!std::isfinite(narrowed)) return false;
                }
            }
            if (row[0] == "JOINTSTATE" &&
                ((row[2] != "0" && row[2] != "1") ||
                 (row[3] != "0" && row[3] != "1"))) return false;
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

bool save_records_reference_missing_scene_state(const std::string& payload, const World& world) {
    // A legacy unbound save must not silently discard state while migrating
    // into an identified scene. Unidentified legacy worlds retain their old
    // permissive loading behavior.
    if (world.scene_id.empty() && payload.find("\nSCENE\t") == std::string::npos) return false;
    std::istringstream stream(payload);
    std::string line;
    while (std::getline(stream, line)) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        const auto row = fields(line);
        if (row.size() >= 2 && (row[0] == "POS" || row[0] == "BODY")) {
            const auto entity = world.find_entity(decode(row[1]));
            if (entity == 0U || !world.transforms.contains(entity)) return true;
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
    for (const auto entity : world_.entities()) {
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
    std::string previous_payload;
    const bool previous_save_valid = std::filesystem::exists(io_path, filesystem_error) &&
        read_validated_save_file(io_path, previous_payload) && valid_save_records(previous_payload);
    if (previous_save_valid) {
        if (!save_records_match_scene(previous_payload, world_.scene_id)) {
            error = "Existing save game belongs to another scene: " + path_utf8(path);
            return false;
        }
        if (save_records_reference_missing_scene_state(previous_payload, world_)) {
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
    auto parse_payload = [this, &incompatible_scene_candidate](const std::string& payload, World& restored) {
        try {
            if (!valid_save_records(payload) || !save_records_match_scene(payload, world_.scene_id)) return false;
            const bool strict_structure = !world_.scene_id.empty() ||
                payload.find("\nSCENE\t") != std::string::npos;
            restored = world_;
            std::istringstream stream(payload);
            std::string line;
            std::getline(stream, line);
            while (std::getline(stream, line)) {
                if (!line.empty() && line.back() == '\r') line.pop_back();
                const auto row = fields(line);
                if (row.size() >= 3 && row[0] == "VAR")
                    restored.variables[decode(row[1])] = real_number(row, 2);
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
    std::string payload;
    World restored;
    bool foreign_scene_candidate = false;
    auto load_candidate = [&](const std::filesystem::path& candidate) {
        if (!read_validated_save_file(candidate, payload)) return false;
        if (valid_save_records(payload) && !save_records_match_scene(payload, world_.scene_id))
            foreign_scene_candidate = true;
        return parse_payload(payload, restored);
    };
    if (load_candidate(io_path)) {
        world_ = std::move(restored);
        character_base_yaw_degrees_.clear();
        error.clear();
        return true;
    }
    if (load_candidate(save_sidecar_path(io_path, ".tmp"))) {
        world_ = std::move(restored);
        character_base_yaw_degrees_.clear();
        error = "Recovered pending TC save game from temporary file";
        return true;
    }
    if (load_candidate(save_sidecar_path(io_path, ".bak"))) {
        world_ = std::move(restored);
        character_base_yaw_degrees_.clear();
        error = "Recovered previous TC save game from backup";
        return true;
    }
    error = foreign_scene_candidate ? "TC save game belongs to another scene" :
        incompatible_scene_candidate ? "TC save game references missing scene entities or joints" :
        "Unsupported, missing, malformed, or incomplete TC save game";
    return false;
}

bool Runtime::set_facial_control(const std::string& rig_id, const std::string& control_id,
                                 double value, std::string& error) {
    const auto control = std::find_if(
        world_.facial_controls.begin(), world_.facial_controls.end(),
        [&](const FacialControl& row) { return row.rig_id == rig_id && row.id == control_id; });
    if (control == world_.facial_controls.end()) {
        error = "facial control not found: " + rig_id + "/" + control_id;
        return false;
    }
    GraphInstruction instruction;
    instruction.node_id = "api.facial.set_control";
    instruction.operation = "facial.set_control";
    instruction.arguments = {rig_id, control_id, std::to_string(value)};
    instruction.source_file = "native_api";
    execute({instruction}, 0.0F);
    const auto updated = std::find_if(
        world_.facial_controls.begin(), world_.facial_controls.end(),
        [&](const FacialControl& row) { return row.rig_id == rig_id && row.id == control_id; });
    const double expected = std::clamp(value, control->minimum, control->maximum);
    if (updated == world_.facial_controls.end() || std::abs(updated->value - expected) > 1.0e-6) {
        error = "facial control did not accept the requested value: " + rig_id + "/" + control_id;
        return false;
    }
    error.clear();
    return true;
}

bool Runtime::look_at_facial_target(
    const std::string& rig_id, const WorldVector3& left_eye,
    const WorldVector3& right_eye, const WorldVector3& target,
    double maximum_yaw, double maximum_pitch, std::string& error) {
    GraphInstruction instruction;
    instruction.node_id = "api.facial.look_at";
    instruction.operation = "facial.look_at";
    instruction.arguments = {
        rig_id,
        std::to_string(left_eye.x), std::to_string(left_eye.y), std::to_string(left_eye.z),
        std::to_string(right_eye.x), std::to_string(right_eye.y), std::to_string(right_eye.z),
        std::to_string(target.x), std::to_string(target.y), std::to_string(target.z),
        std::to_string(maximum_yaw), std::to_string(maximum_pitch),
    };
    instruction.source_file = "native_api";
    execute({instruction}, 0.0F);
    if (!debug_trace_.empty()
        && debug_trace_.back().find("[node api.facial.look_at]") != std::string::npos
        && debug_trace_.back().find("error:") != std::string::npos) {
        error = debug_trace_.back();
        return false;
    }
    error.clear();
    return true;
}

World& Runtime::world() noexcept { return world_; }
const World& Runtime::world() const noexcept { return world_; }
const RuntimeProfile& Runtime::profile() const noexcept { return profile_; }
const std::vector<std::string>& Runtime::debug_trace() const noexcept { return debug_trace_; }

}  // namespace tc::runtime
