#include "tc_runtime_core.h"

namespace tc::runtime {
namespace {

using V = WorldVector3;

V difference(V a, V b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }

V along(V p, V axis, double distance) {
    return {p.x + axis.x * distance, p.y + axis.y * distance, p.z + axis.z * distance};
}

double project(V a, V b) { return a.x * b.x + a.y * b.y + a.z * b.z; }

double magnitude(V v) { return std::sqrt(project(v, v)); }

// Residue belongs to one shoe or tire. Dry ground can receive it, but
// walking over a print never recharges a shoe or changes road friction.
bool collect_or_transfer(ContactTrail& trail, const GroundSurface& surface, double travel_m, GroundTrack& mark) {
    if (surface.kind != GroundKind::dry) {
        trail.residue = surface;
        trail.remaining_m = surface.transfer_m;
    }
    mark.transfer = surface.kind == GroundKind::dry;
    if (mark.transfer && trail.remaining_m <= 0.) return false;
    const auto& ink = trail.residue;
    mark.kind = ink.kind;
    mark.color = ink.color;
    mark.lifetime = ink.lifetime;
    mark.depth_m = mark.transfer ? 0. : ink.depth_m;
    mark.opacity = ink.opacity;
    if (mark.transfer) {
        mark.opacity *= .85 * trail.remaining_m / ink.transfer_m;
        trail.remaining_m = std::max(0., trail.remaining_m - travel_m);
    }
    return mark.opacity > 0.;
}

} // namespace

const GroundSurface& World::ground_response(EntityId entity) const {
    static const GroundSurface dry{};
    const auto it = ground_surfaces.find(entity);
    return it == ground_surfaces.end() ? dry : it->second;
}

void Runtime::record_foot_plant(EntityId actor, EntityId support, bool left, V center, V normal,
                                V forward, double width, double length) {
    auto found = character_motion_.find(actor);
    if (found == character_motion_.end() || !support || !world_.transforms.contains(support)) return;
    auto& trail = found->second.foot_placement_.trails[left ? 0 : 1];
    const double metres = world_.simulation_settings.meters_per_world_unit;
    const V last = trail.receiver == support ? world_.ground_world_point(support, trail.anchor) : trail.last_point;
    const double distance = trail.touching ? magnitude(difference(center, last)) * metres : 0.;
    if (distance > std::max(4., 12. * length * metres)) trail = {};
    trail.touching = true;
    trail.receiver = support;
    trail.last_point = center;
    trail.anchor = world_.ground_local_point(support, center);
    GroundTrack mark{};
    if (!collect_or_transfer(trail, world_.ground_response(support), std::max(length * metres, distance), mark)) return;
    mark.source = actor;
    mark.receiver = support;
    mark.shape = left ? TrackShape::left_foot : TrackShape::right_foot;
    mark.center = center;
    mark.normal = normal;
    mark.forward = forward;
    mark.width = width;
    mark.length = length;
    world_.stamp_track(mark);
}

void World::record_wheel_track(EntityId actor, VehicleWheel& wheel, double dt) {
    auto& trail = wheel.trail;
    const auto support = wheel.force_ground;
    if (!wheel.grounded || !support || wheel.suspension_force <= 0. || !transforms.contains(support)) {
        // Preserve material on the tire in flight, never draw across a gap.
        trail.touching = false;
        return;
    }
    const auto& surface = ground_response(support);
    if (surface.kind == GroundKind::dry && trail.remaining_m <= 0.) {
        trail.touching = false;
        return;
    }
    const double metres = simulation_settings.meters_per_world_unit;
    const double width_m = wheel.footprint.width > 0. ? wheel.footprint.width
        : (wheel.tire_width > 0. ? .85 * wheel.tire_width : .55 * wheel.radius);
    const auto here = wheel.contact_point;
    const auto local = ground_local_point(support, here);
    const bool continuing = trail.touching && trail.receiver == support;
    const auto start = continuing ? ground_world_point(support, trail.anchor) : here;
    const double speed = std::hypot(wheel.longitudinal, wheel.lateral);
    const double jump = magnitude(difference(local, trail.last_point)) * metres;
    const double span = std::max(.25, 2. * width_m + 3. * dt * speed);
    if (continuing && jump > span) trail = {};
    const bool connected = continuing && trail.touching;
    trail.last_point = local;
    trail.touching = true;
    trail.receiver = support;
    const auto normal = wheel.contact_normal;
    auto path = connected ? difference(here, start) : V{};
    path = along(path, normal, -project(path, normal));
    const double run = magnitude(path);
    if (connected && run * metres < .7 * width_m) return;
    trail.anchor = local;
    const double width = width_m / metres;
    const double length = connected ? run : (wheel.footprint.length > 0. ? wheel.footprint.length / metres : .60 * width);
    GroundTrack mark{};
    if (!collect_or_transfer(trail, surface, length * metres, mark)) return;
    mark.receiver = support;
    mark.source = actor;
    mark.width = width;
    mark.length = length * 1.02;
    mark.normal = normal;
    mark.center = along(here, path, -.5);
    mark.slip = std::min(1., std::max(std::abs(wheel.tire.slip_ratio), std::abs(std::sin(wheel.tire.slip_angle))));
    const double direction = project(path, wheel.tire_forward) < 0. ? -1. : 1.;
    mark.forward = connected ? along({}, path, direction / run) : wheel.tire_forward;
    const double cycles = direction * run / (.55 * width);
    mark.tread_phase = trail.phase + .5 * cycles;
    mark.tread_phase -= std::floor(mark.tread_phase);
    trail.phase += cycles;
    trail.phase -= std::floor(trail.phase);
    stamp_track(mark);
}

} // namespace tc::runtime
