#pragma once

#include "tc_runtime_core.h"
#include "tc_drivetrain.h"
#include <charconv>
#include <cctype>
#include <numbers>
#include <stdexcept>

namespace tc::runtime::vehicle {

// Front-view suspension in chassis metres. Positive tilt moves the upper
// ball joint outboard. The projected upright is rigid at every stroke.
struct Upright {
    double shift, tilt, rate;
};

inline double upper_length(const VehicleLinkage& g) {
    return g.upper_arm_length == 0. ? g.arm_length : g.upper_arm_length;
}

inline double arm_projection(double length, double compression) {
    return std::sqrt(std::max(0., length * length - compression * compression));
}

inline Upright upright(const VehicleLinkage& g, double c) {
    const double lower = g.arm_length, upper = upper_length(g);
    if (upper == lower && std::abs(c) < lower) {
        const double reach = arm_projection(lower, c);
        return {reach - lower, 0., -c / reach};
    }
    const double h = g.upright_height * .5;
    double phi = 0.;
    for (int i = 0; i < 12; ++i) {
        const double sn = std::sin(phi), cs = std::cos(phi);
        const double dy = h * (cs - 1.), yu = c + dy, yl = c - dy;
        if (std::abs(yu) >= upper || std::abs(yl) >= lower) break;
        const double xu = arm_projection(upper, yu), xl = arm_projection(lower, yl);
        const double residual = (xu - upper) - (xl - lower) - 2.*h*sn;
        const double du = -yu/xu, dl = -yl/xl;
        const double jacobian = -h * (sn * (du + dl) + 2.*cs);
        if (jacobian >= -1.e-9 || cs <= 0.) break;
        if (std::abs(residual) < 1.e-12) {
            const double tilt_rate = (dl - du) / jacobian;
            return {.5 * (xu - upper + xl - lower), phi, .5 * (du + dl + h*sn*tilt_rate*(dl - du))};
        }
        phi -= residual / jacobian;
    }
    throw std::runtime_error("Double wishbone cannot close on the working branch at this stroke");
}

inline double track_offset(const VehicleLinkage& g, double side, double compression) {
    return side * upright(g, compression).shift;
}

inline WorldVector3 roll_vector(WorldVector3 v, double roll) {
    const double co = std::cos(roll), sn = std::sin(roll);
    return {co*v.x - sn*v.y, sn*v.x + co*v.y, v.z};
}

// Steer around the inclined kingpin, then roll the entire upright.
inline WorldVector3 turn_upright(WorldVector3 v, const VehicleLinkage& g, double steer, double roll) {
    const double caster = g.caster * (std::numbers::pi / 180.);
    const double ct = std::cos(caster), st = std::sin(caster);
    const double co = std::cos(steer), sn = std::sin(steer);
    const double vertical = ct*v.y - st*v.z, forward = st*v.y + ct*v.z;
    const double rotated = co*forward - sn*v.x;
    return roll_vector({co*v.x + sn*forward, ct*vertical + st*rotated, ct*rotated - st*vertical}, roll);
}

struct HubAxes {
    WorldVector3 x, y, z;
    double camber;
};

inline HubAxes hub_axes(const VehicleLinkage& g, double side, double c, double steer) {
    const double roll = -side * upright(g, c).tilt;
    const double alignment = -side * g.static_camber * (std::numbers::pi / 180.);
    const auto x = turn_upright(roll_vector({1., 0., 0.}, alignment), g, steer, roll);
    return {x, turn_upright(roll_vector({0., 1., 0.}, alignment), g, steer, roll),
            turn_upright({0., 0., 1.}, g, steer, roll), -side * std::asin(std::clamp(x.y, -1., 1.))};
}

// In the inclined kingpin frame, the squared tie-rod length becomes
// a*cos(theta) + b*sin(theta) = target. Choose the straight-at-rest branch.
inline double knuckle_angle(const VehicleLinkage& g, double side, double c, double rack) {
    const auto pose = upright(g, c);
    if (rack == 0. && pose.tilt == 0.) return 0.;
    const double dx = side * (g.arm_length + pose.shift + g.steering_inset) - rack;
    const auto r = roll_vector({dx, c, g.steering_arm}, side * pose.tilt);
    const double caster = g.caster * (std::numbers::pi / 180.);
    const double ct = std::cos(caster), st = std::sin(caster);
    const double vertical = ct*r.y - st*r.z + st*g.steering_arm, forward = st*r.y + ct*r.z;
    const double p = -side * g.steering_inset, q = -ct*g.steering_arm;
    const double a = r.x*p + forward*q, b = r.x*q - forward*p;
    const double target = .5 * (g.arm_length*g.arm_length - r.x*r.x - vertical*vertical - forward*forward - p*p - q*q);
    const double radius = std::hypot(a, b);
    if (!(radius > std::abs(target) + 1.e-12) || !std::isfinite(radius))
        throw std::runtime_error("Tie rod cannot reach this rack position without locking");
    return std::remainder(std::atan2(b, a) + side * std::acos(target / radius), 2. * std::numbers::pi);
}

// Intersect the measured plane and suspension path. At a seam the next
// ray measures the actual surface at the corrected track position.
inline double contact_offset(const VehicleLinkage& g, const VehicleWheel& wheel, double side,
                             double measured, double previous, double slope) {
    const double travel = wheel.suspension_travel;
    const double limit = std::min(travel, wheel.suspension_rest_length);
    const double k = side * slope, length = g.arm_length;
    if (upper_length(g) == length) {
        const double h = measured + previous * slope + k * length;
        const double determinant = (1. + k*k) * length * length - h*h;
        if (determinant >= 0. && std::abs(k) * travel < arm_projection(length, travel))
            measured = (h - k * std::sqrt(determinant)) / (1. + k*k);
        return track_offset(g, side, std::clamp(measured, -travel, limit));
    }
    double c = std::clamp(measured, -travel, limit);
    for (int i = 0; i < 6; ++i) {
        const auto pose = upright(g, c);
        const double derivative = 1. + k*pose.rate;
        const double error = c - measured + slope * (side*pose.shift - previous);
        if (derivative <= 1.e-6 || std::abs(error) < 1.e-10) break;
        c = std::clamp(c - error/derivative, -travel, limit);
    }
    return track_offset(g, side, c);
}

struct LinkSegment {
    WorldVector3 base{}, tip{};
    double spin{};
};

// Bind a unit-length mesh centred on its local X axis.
inline LinkSegment link_segment(const VehicleWheel& wheel, const VehicleLinkage& g, VehicleLink::Kind part) {
    const auto& mount = wheel.mount_position;
    const double side = std::copysign(1., mount.x);
    const double rest = mount.y - wheel.suspension_rest_length;
    const auto pose = upright(g, wheel.compression);
    WorldVector3 hub{mount.x + side * pose.shift, mount.y - wheel.suspension_length, mount.z};
    if (part == VehicleLink::halfshaft)
        return {{mount.x - side * g.shaft_length, rest, mount.z}, hub, side * wheel.spin_angle};
    if (part == VehicleLink::tie_rod) {
        const double offset = -side * g.steering_inset;
        const auto tip = turn_upright({offset, 0., -g.steering_arm}, g, wheel.steering_angle, -side*pose.tilt);
        return {{mount.x - side * g.arm_length + offset + wheel.rack_offset, rest, mount.z - g.steering_arm},
                {hub.x + tip.x, hub.y + tip.y, hub.z + tip.z}, 0.};
    }
    const bool upper = part == VehicleLink::upper_arm;
    const double height = (upper ? .5 : -.5) * g.upright_height;
    const double z = mount.z - height * std::tan(g.caster * (std::numbers::pi / 180.));
    return {{mount.x - side * (upper ? upper_length(g) : g.arm_length), rest + height, z},
            {hub.x + side * height * std::sin(pose.tilt), hub.y + height * std::cos(pose.tilt), z}, 0.};
}

inline void validate_travel(const VehicleRig& rig, const VehicleWheel& wheel) {
    const auto& g = *rig.linkage;
    if (!(g.arm_length > wheel.suspension_travel && g.arm_length >= .0001 &&
          upper_length(g) > wheel.suspension_travel && upper_length(g) >= .0001 &&
          std::abs(g.static_camber) <= 45. && std::abs(g.caster) <= 45. && g.upright_height >= .0001 &&
          g.steering_arm >= .0001 && g.steering_inset >= 0. && g.shaft_length >= .0001 &&
          g.maximum_plunge >= 0. && g.rack_travel >= 0. &&
          g.maximum_inboard_angle > 0. && g.maximum_inboard_angle < 90. &&
          g.maximum_outboard_angle > 0. && g.maximum_outboard_angle < 90. &&
          std::abs(wheel.mount_position.x) >= 1.e-6))
        throw std::runtime_error("Invalid mechanical linkage dimensions on wheel: " + wheel.wheel_id);
    constexpr double radians = std::numbers::pi / 180.;
    const double side = std::copysign(1., wheel.mount_position.x);
    for (int i = -8; i <= 8; ++i) {
        const double stroke = i * wheel.suspension_travel / 8.;
        const auto pose = upright(g, stroke);
        const double span = g.shaft_length + pose.shift;
        const double length = std::hypot(span, stroke);
        if (wheel.driven && (!(span > 0.) || std::abs(length - g.shaft_length) > g.maximum_plunge + 1.e-9 ||
            std::atan2(std::abs(stroke), span) > (g.maximum_inboard_angle + 1.e-7) * radians))
            throw std::runtime_error("Inboard CV exceeds plunge or articulation at full travel: " + wheel.wheel_id);
        for (double offset : {-g.rack_travel, g.rack_travel}) {
            const double steer = wheel.steerable ? knuckle_angle(g, side, stroke, offset) : 0.;
            if (std::abs(steer) > rig.maximum_steer_angle * radians + 1.e-7)
                throw std::runtime_error("Steering exceeds the knuckle limit: " + wheel.wheel_id);
            if (wheel.steerable) {
                const auto tip = turn_upright({-side*g.steering_inset, 0., -g.steering_arm}, g, steer, -side*pose.tilt);
                const double transverse = g.arm_length + pose.shift + g.steering_inset + side*(tip.x - offset);
                if (transverse <= 0.) throw std::runtime_error("Tie rod crosses the upright: " + wheel.wheel_id);
            }
            if (!wheel.driven) continue;
            const auto x = hub_axes(g, side, stroke, steer).x;
            if ((x.x*span + x.y*side*stroke)/length < std::cos((g.maximum_outboard_angle + 1.e-7) * radians))
                throw std::runtime_error("Outboard CV exceeds articulation at full travel: " + wheel.wheel_id);
        }
    }
}

inline void add_link(VehicleRig& rig, const std::string& id, const std::string& role, const std::string& mesh) {
    if (!rig.linkage) throw std::runtime_error("Mechanical link requires a preceding linkage");
    auto it = std::find_if(rig.wheels.begin(), rig.wheels.end(), [&](const auto& w) { return w.wheel_id == id; });
    if (it == rig.wheels.end()) throw std::runtime_error("Mechanical link references missing wheel: " + id);
    const auto& names = VehicleLink::names;
    auto kind = std::find(names.begin(), names.end(), role);
    if (kind == names.end()) throw std::runtime_error("Unknown vehicle link: " + role);
    const auto part = static_cast<VehicleLink::Kind>(kind - names.begin());
    if ((part == VehicleLink::tie_rod && !it->steerable) || (part == VehicleLink::halfshaft && !it->driven))
        throw std::runtime_error("Link incompatible with wheel: " + id + "." + role);
    for (const auto& link : it->links)
        if (link.kind == part) throw std::runtime_error("Duplicate mechanical link: " + id + "." + role);
    it->links.push_back({part, mesh, 0});
}

// Binding runs after every manifest entity exists. Resolving names earlier
// makes valid references to a wheel declared after its chassis look missing.
inline void bind(World& world) {
    std::unordered_set<EntityId> assigned;
    for (auto& [id, rig] : world.vehicle_rigs) {
        auto body = world.rigid_bodies.find(id);
        if (body == world.rigid_bodies.end() || !body->second.dynamic || body->second.kinematic ||
            !world.transforms.contains(id) || world.attachments.contains(id))
            throw std::runtime_error("Vehicle rig requires an independent dynamic chassis: " + world.name(id));
        if (rig.mass <= 0 || rig.maximum_steer_angle < 0 || rig.maximum_steer_angle >= 90 ||
            rig.engine_force < 0 || rig.rolling_resistance < 0 || rig.aerodynamic_drag < 0 ||
            rig.anti_roll_stiffness < 0 || rig.wheels.empty())
            throw std::runtime_error("Invalid chassis properties or empty wheel list: " + world.name(id));
        body->second.mass = rig.mass;
        world.transforms.at(id).use_physics_rotation = true;
        rig.axle_pairs.clear();
        rig.driven_count = 0;
        std::size_t fixed_count = 0;
        double fixed_z = 0;
        std::unordered_set<std::string> ids;
        std::map<std::string, std::vector<std::size_t>> axles;
        for (std::size_t i = 0; i < rig.wheels.size(); ++i) {
            auto& wheel = rig.wheels[i];
            if (wheel.wheel_id.empty() || !ids.insert(wheel.wheel_id).second)
                throw std::runtime_error("Missing or duplicate vehicle wheel ID: " + wheel.wheel_id);
            if (wheel.radius <= 0 || wheel.suspension_rest_length < 0 || wheel.suspension_travel < 0 ||
                wheel.spring_stiffness < 0 || wheel.spring_damping < 0 || wheel.brake_torque < 0 || wheel.axle.empty())
                throw std::runtime_error("Invalid dimensions or forces on wheel: " + wheel.wheel_id);
            const auto& mask = wheel.collision_mask;
            wheel.static_only = mask == "world_static";
            wheel.layer_mask = 0xFFFFFFFFU;
            if (!wheel.static_only && mask != "all") {
                const auto end = mask.data() + mask.size();
                const auto parsed = std::from_chars(mask.data(), end, wheel.layer_mask);
                if (parsed.ec != std::errc{} || parsed.ptr != end || wheel.layer_mask == 0)
                    throw std::runtime_error("Unsupported wheel collision mask: " + mask);
            }
            wheel.mesh_entity = 0;
            auto assign = [&](const std::string& name) {
                const auto mesh = world.find_entity(name);
                if (!mesh || !world.transforms.contains(mesh) || !world.renderables.contains(mesh) ||
                    world.attachments.contains(mesh) || world.colliders.contains(mesh) ||
                    world.rigid_bodies.contains(mesh) || !assigned.insert(mesh).second)
                    throw std::runtime_error("Wheel requires a unique independent render entity: " + name);
                world.transforms.at(mesh).use_physics_rotation = true;
                return mesh;
            };
            if (!wheel.mesh_binding.empty()) wheel.mesh_entity = assign(wheel.mesh_binding);
            if (rig.linkage) validate_travel(rig, wheel);
            for (auto& link : wheel.links) {
                link.mesh_entity = assign(link.mesh_binding);
                const auto& size = world.transforms.at(link.mesh_entity).scale;
                if (!(size.y > 0. && size.z > 0.))
                    throw std::runtime_error("Mechanical link requires a positive cross section: " + link.mesh_binding);
            }
            if (wheel.driven) ++rig.driven_count;
            if (!wheel.steerable) {
                ++fixed_count;
                fixed_z += wheel.mount_position.z;
            }
            auto key = wheel.axle;
            std::transform(key.begin(), key.end(), key.begin(),
                [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
            wheel.handbrake_axle = key == "rear";
            axles[key].push_back(i);
        }
        if (rig.drivetrain && !rig.driven_count)
            throw std::runtime_error("A drivetrain requires at least one driven wheel: " + world.name(id));
        if (!rig.drivetrain && (rig.abs || rig.torque_split))
            throw std::runtime_error("ABS and torque split require a drivetrain: " + world.name(id));
        if (rig.traction_control && !rig.drivetrain)
            throw std::runtime_error("Traction control requires a drivetrain: " + world.name(id));
        if (rig.traction_control) drivetrain::validate(*rig.traction_control);
        if (rig.abs) drivetrain::validate(*rig.abs);
        rig.driven_axles.clear();
        if (rig.torque_split) {
            std::vector<std::string> driven;
            for (const auto& wheel : rig.wheels) if (wheel.driven) driven.push_back(wheel.axle);
            drivetrain::validate(*rig.torque_split, driven);
            const auto& groups = rig.torque_split->axles;
            rig.driven_axles.resize(groups.size());
            for (auto& wheel : rig.wheels) if (wheel.driven) {
                const auto axle = std::find_if(groups.begin(), groups.end(),
                    [&](const auto& group) { return group.axle == wheel.axle; });
                wheel.drive_group = static_cast<std::size_t>(axle - groups.begin());
                ++rig.driven_axles[wheel.drive_group].count;
            }
        }
        for (const auto& entry : axles)
            if (entry.second.size() == 2U)
                rig.axle_pairs.emplace_back(entry.second.front(), entry.second.back());
        for (auto& wheel : rig.wheels)
            wheel.steering_base = fixed_count ?
                std::abs(wheel.mount_position.z - fixed_z / static_cast<double>(fixed_count)) : 0.;
    }
}

inline void reset(VehicleRig& rig) {
    rig.gearbox = {};
    rig.step_seconds = 0.;
    rig.throttle = rig.steering = rig.brake = rig.handbrake = 0;
    for (auto& wheel : rig.wheels) {
        wheel.tire = {};
        wheel.patch_hits = wheel.force_patch_hits = 0;
        wheel.footprint = {};
        wheel.trail = {};
        wheel.ground_grip = 1.;
        wheel.force_ground = 0;
        wheel.abs_pressure = wheel.abs_input_pressure = 1.;
        wheel.deflection = 0.;
        wheel.force_radius = wheel.radius;
        wheel.spin_angle = wheel.angular_velocity = wheel.steering_angle = 0;
        wheel.has_previous_length = false;
    }
}

// A fixed casing contribution plus a linear pressure contribution. Keep
// legacy stiffness exactly at the authored reference cold gauge pressure.
inline double radial_rate(const VehicleWheel& wheel, int hits = 5) {
    if (wheel.pressure_kpa == 0.) return wheel.radial_stiffness;
    const double ratio = wheel.pressure_kpa / wheel.reference_pressure_kpa;
    return wheel.radial_stiffness * (1. + .55 * (ratio - 1.)) * (hits / 5.);
}

// Equivalent ellipse from F / p, limited by the compressed circle's chord.
// This is an estimate of support area, not a measured contact stress map.
inline TirePatch tire_footprint(const VehicleWheel& wheel, double load, int hits = 5) {
    if (!hits || load <= 0. || wheel.pressure_kpa <= 0.) return {};
    const double squash = std::min(.25 * wheel.radius, load / radial_rate(wheel, hits));
    const double chord = 2. * std::sqrt(squash * (2. * wheel.radius - squash));
    const double width = .85 * wheel.tire_width * (hits / 5.);
    const double length = std::min(chord, 4. * load / (std::numbers::pi * width * wheel.pressure_kpa * 1000.));
    return {width, length, std::numbers::pi * width * length / 4., load};
}

// Solve the suspension and radial tire spring in series. Implicit damping
// uses the previous suspension length, never the previous ray iteration.
inline double tire_deflection(const VehicleWheel& wheel, double compression, double dt, int hits = 5) {
    if (wheel.radial_stiffness <= 0.) return 0.;
    const double damper = wheel.has_previous_length && dt > 0. ? wheel.spring_damping / dt : 0.;
    const double previous = wheel.suspension_rest_length - wheel.previous_length;
    const double load = wheel.spring_stiffness * compression + damper * (compression - previous);
    const double bump = std::min(wheel.suspension_travel, wheel.suspension_rest_length);
    return std::clamp(std::max(compression - bump, load /
        (radial_rate(wheel, hits) + wheel.spring_stiffness + damper)), 0.,
        std::clamp(compression + wheel.suspension_travel, 0., .25 * wheel.radius));
}

inline double steering_angle(const VehicleWheel& wheel, double rack_angle) {
    if (!wheel.steerable) return 0;
    constexpr double limit = 89.0 * std::numbers::pi / 180.;
    rack_angle = std::clamp(rack_angle, -limit, limit);
    // Ackermann about the mean non-steering axle. Crab steering when there
    // is no fixed axle. The sign is preserved through a reverse manoeuvre.
    if (wheel.steering_base < 1.e-8) return rack_angle;
    const double tangent = std::tan(rack_angle);
    return std::clamp(std::atan2(wheel.steering_base * tangent,
        wheel.steering_base - wheel.mount_position.x * tangent), -limit, limit);
}

// Project post-contact wheel speeds onto the rigid differential constraints.
// Average before projecting. No wheel can observe another's corrected rate.
inline void apply_locks(VehicleRig& rig, double dt) {
    if (!rig.torque_split) return;
    const auto& split = *rig.torque_split;
    if (!split.center_locked && std::none_of(split.axles.begin(), split.axles.end(),
        [](const auto& axle) { return axle.locked; })) return;
    double total = 0.;
    for (auto& group : rig.driven_axles) group.mean = 0.;
    for (const auto& w : rig.wheels) if (w.driven) {
        auto& group = rig.driven_axles[w.drive_group];
        group.mean += w.tire.free_omega / static_cast<double>(group.count);
        total += w.tire.free_omega;
    }
    const double mean = total / static_cast<double>(rig.driven_count);
    for (auto& w : rig.wheels) if (w.driven) {
        auto& t = w.tire;
        t.lock_torque = drivetrain::lock_torque(*rig.drivetrain, t.free_omega,
            rig.driven_axles[w.drive_group].mean, mean, split.axles[w.drive_group].locked, split.center_locked, dt);
        t.omega = t.free_omega + dt * t.lock_torque / rig.drivetrain->wheel_inertia;
        w.angular_velocity = t.omega;
    }
}

inline void distribute_load(VehicleRig& rig) {
    for (const auto& [first, second] : rig.axle_pairs) {
        auto& a = rig.wheels[first];
        auto& b = rig.wheels[second];
        if (!a.grounded || !b.grounded) continue;
        const double transfer = std::clamp(rig.anti_roll_stiffness * (a.compression - b.compression),
            -a.suspension_force, b.suspension_force);
        a.suspension_force += transfer;
        b.suspension_force -= transfer;
    }
}

}  // namespace tc::runtime::vehicle
