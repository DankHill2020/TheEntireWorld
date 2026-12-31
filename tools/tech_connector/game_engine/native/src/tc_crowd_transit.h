#pragma once
#include "tc_runtime_core.h"
#include <stdexcept>
#include <limits>

namespace tc::runtime::transit {

inline const ShuttleMotion* schedule(const World& world, EntityId id) {
    const auto body = world.rigid_bodies.find(id);
    if (body == world.rigid_bodies.end() || !body->second.shuttle) return nullptr;
    return &*body->second.shuttle;
}

inline void advance(World& world, EntityId id, const Transform& base, double dt) {
    if (!world.entity_active(id) || !world.transforms.contains(id) || !schedule(world,id)) return;
    auto& trip = *world.rigid_bodies.at(id).shuttle;
    const double leg = trip.dwell_seconds + trip.travel_seconds;
    trip.elapsed = std::fmod(trip.elapsed + dt, 2. * leg);
    const bool returning = trip.elapsed >= leg;
    const double time = trip.elapsed - (returning ? leg : 0.);
    trip.remaining = std::max(0., trip.dwell_seconds - time);
    trip.stop = trip.remaining > 0 ? int(returning) : -1;
    const double t = std::clamp((time - trip.dwell_seconds) / trip.travel_seconds, 0., 1.);
    const double smooth = t*t*(3.-2.*t);
    const double u = trip.fraction = returning ? 1. - smooth : smooth;
    world.transforms.at(id).position = {base.position.x + u*trip.offset.x,
        base.position.y + u*trip.offset.y, base.position.z + u*trip.offset.z};
}

inline WorldVector3 shifted(const World& world, EntityId id, WorldVector3 p, int stop, bool to_stop) {
    if (auto* trip = schedule(world,id)) {
        const double delta = (stop-trip->fraction) * (to_stop ? 1. : -1.);
        p.x += trip->offset.x * delta;
        p.y += trip->offset.y * delta;
        p.z += trip->offset.z * delta;
    }
    return p;
}

inline double time_left(const World& world, EntityId id, int stop) {
    const auto* trip = schedule(world,id);
    if (!trip) return std::numeric_limits<double>::infinity();
    return trip->stop == stop ? trip->remaining : 0.;
}

// Find actual edge contact, not just overlapping bounds. Lane choice is the
// projection of the walker's start onto the shared, radius-inset interval.
inline bool portal(const CrowdFloor& a, const CrowdFloor& b, WorldVector3 start,
                   double inset, double offset, DeckCrossing& link) {
    if (std::abs(a.top.y-b.top.y) > 1.e-4) return false;
    const auto project = [&](WorldVector3 p, WorldVector3 axis) {
        return (p.x-a.top.x)*axis.x + (p.z-a.top.z)*axis.z;
    };
    const double cosine = std::abs(a.along.x*b.along.x+a.along.z*b.along.z);
    if (cosine>1.e-6 && cosine<1.-1.e-10) return false;
    for (bool across : {false,true}) {
        const auto forward = across ? a.across : a.along;
        const auto side = across ? a.along : a.across;
        const auto half = across ? a.half_z : a.half_x;
        const auto width = across ? a.half_x : a.half_z;
        const bool swap = across != (cosine < .5);
        const double reach = swap ? b.half_z : b.half_x;
        const double span = swap ? b.half_x : b.half_z;
        const double delta = project(b.top,forward);
        if (std::abs(std::abs(delta)-half-reach)>1.e-6 || std::min(half,reach)<inset) continue;
        const double lateral = project(b.top,side);
        const double low = std::max(-width,lateral-span)+inset;
        const double high = std::min(width,lateral+span)-inset;
        if (low>high) continue;
        const double lane = std::clamp(project(start,side),low,high);
        const auto point = [&](double distance, double height) {
            const double s = std::copysign(distance,delta);
            return WorldVector3{a.top.x+forward.x*s+side.x*lane, height+offset,
                                a.top.z+forward.z*s+side.z*lane};
        };
        link.entrance = point(half-inset,a.top.y);
        link.exit = point(half+inset,b.top.y);
        return true;
    }
    return false;
}

// The graph contains surfaces, not frames. A ride connects both stops of
// one surface. The traveller still has to walk between the doors on deck.
inline std::vector<DeckCrossing> connections(const World& world, const WalkSurfaceIndex& floors,
        EntityId source, EntityId target, WorldVector3 start, double radius, double offset, double speed) {
    if (!source || !target || source==target || speed<=0.) return {};
    struct Port { CrowdFloor face; int stop; };
    std::vector<Port> ports;
    for (const auto& face : floors.faces)
        if (!face.triangle && face.normal.y > .999999) ports.push_back({face,0});
    for (auto face : floors.decks) {
        const auto* trip = schedule(world,face.entity);
        if (!trip || face.normal.y < .999999) continue;
        for (int stop : {0,1}) {
            auto endpoint = face;
            endpoint.top = shifted(world,face.entity,face.top,stop,true);
            ports.push_back({endpoint,stop});
        }
    }
    std::sort(ports.begin(),ports.end(),[](const Port& a, const Port& b){
        return a.face.entity != b.face.entity ? a.face.entity<b.face.entity : a.stop<b.stop;
    });
    const double inset = radius + .09;
    std::map<EntityId,DeckCrossing> via;
    std::vector<EntityId> open{source};
    for (std::size_t i=0; i<open.size(); ++i) {
        for (const auto& a : ports) {
            if (a.face.entity!=open[i]) continue;
            for (const auto& b : ports) {
                const auto next = b.face.entity;
                if (next==source || via.contains(next) || next==open[i]) continue;
                const auto* from = schedule(world,open[i]);
                const auto* to = schedule(world,next);
                const double crossing = 2.*inset/speed;
                if ((from && from->dwell_seconds<crossing) || (to && to->dwell_seconds<crossing)) continue;
                // Equal periods with opposite stops never dock simultaneously.
                if (from && to && a.stop!=b.stop &&
                    from->travel_seconds+from->dwell_seconds==to->travel_seconds+to->dwell_seconds) continue;
                DeckCrossing link{open[i],next,a.stop,b.stop};
                if (!portal(a.face,b.face,start,inset,offset,link)) continue;
                via.emplace(next,link);
                open.push_back(next);
                if (next!=target) continue;
                std::vector<DeckCrossing> path;
                for (auto id=target; id!=source; id=via.at(id).from) path.push_back(via.at(id));
                std::reverse(path.begin(),path.end());
                for (const auto& edge:path)
                    if (schedule(world,edge.from) || schedule(world,edge.to)) return path;
                return {};
            }
        }
    }
    return {};
}
} // namespace tc::runtime::transit
