#include "tc_runtime_core.h"

#include <charconv>
#include <iomanip>
#include <sstream>
#include <stdexcept>

namespace tc::runtime::fracture {
namespace {
using Ids = std::unordered_set<EntityId>;

double numeric(const std::string& value) {
    double parsed{};
    const auto end = value.data() + value.size();
    const auto result = std::from_chars(value.data(), end, parsed);
    if (result.ec != std::errc{} || result.ptr != end || !std::isfinite(parsed))
        throw std::runtime_error("Invalid fracture parameter: " + value);
    return parsed;
}

std::string key(const FracturePiece& piece) {
    return "fracture:" + piece.collection + ":" + piece.id;
}

Ids supported(const World& world, const std::string* group = nullptr, const Ids* released = nullptr) {
    Ids found;
    std::deque<EntityId> pending;
    for (const auto& [id, piece] : world.fractures.pieces)
        if (piece.anchored && (!group || piece.collection == *group)) {
            found.insert(id);
            pending.push_back(id);
        }
    while (!pending.empty()) {
        const auto current = pending.front();
        pending.pop_front();
        for (const auto next : world.fractures.pieces.at(current).neighbors)
            if (!(released ? released->contains(next) : world.fractures.pieces.at(next).released) &&
                found.insert(next).second)
                pending.push_back(next);
    }
    return found;
}

void release(World& world, EntityId id, bool lost_support, WorldVector3 normal = {0., 1., 0.}) {
    auto& piece = world.fractures.pieces.at(id);
    auto& body = world.rigid_bodies.at(id);
    piece.released = true;
    body.dynamic = true;
    body.sleeping = false;
    body.sleep_timer = 0.;
    world.variables[key(piece) + ":released"] = 1.;
    world.events.push_back("FractureBreak:" + piece.collection + ":" + piece.id +
                           (lost_support ? ":lost_support" : ":threshold"));
    const auto mesh = world.renderables.find(id);
    world.fractures.pending_events.insert_or_assign(world.events.size() - 1, FxEvent{
        world.events.back(), piece.collection, world.name(id), "",
        mesh == world.renderables.end() ? "" : mesh->second.material_asset,
        world.transforms.at(id).position, normal, piece.damage});
}

void release_unsupported(World& world, const std::string& group) {
    const auto attached = supported(world, &group);
    std::vector<EntityId> falling;
    for (const auto& [id, piece] : world.fractures.pieces)
        if (piece.collection == group && piece.initially_supported && !piece.released && !attached.contains(id))
            falling.push_back(id);
    std::sort(falling.begin(), falling.end());
    for (const auto id : falling) release(world, id, true);
}

bool apply_damage(World& world, EntityId id, double amount, WorldVector3 direction) {
    if (world.fractures.remote_authority) return false;
    const auto found = world.fractures.pieces.find(id);
    if (found == world.fractures.pieces.end() || !(amount > 0.) || !std::isfinite(amount)) return false;
    auto& piece = found->second;
    if (piece.anchored || piece.released) return false;
    piece.damage = std::min(piece.threshold, piece.damage + amount);
    world.variables[key(piece) + ":damage"] = piece.damage;
    if (piece.damage < piece.threshold) return false;
    const double length = std::hypot(direction.x, direction.y, direction.z);
    const WorldVector3 normal = length > 0. && std::isfinite(length)
        ? WorldVector3{-direction.x / length, -direction.y / length, -direction.z / length}
        : WorldVector3{0., 1., 0.};
    release(world, id, false, normal);
    if (piece.initially_supported) release_unsupported(world, piece.collection);
    return true;
}
} // namespace

void add_piece(World& world, const std::vector<std::string>& row) {
    if (row.size() < 8 || row[1].empty() || row[2].empty() || row[1].find(':') != std::string::npos ||
        row[2].find(':') != std::string::npos || (row[4] != "0" && row[4] != "1"))
        throw std::runtime_error("Invalid FRACTUREPIECE record");
    const auto id = world.find_entity(row[3]);
    if (!id || !world.renderables.contains(id) || !world.colliders.contains(id) ||
        world.colliders.at(id).trigger || world.rigid_bodies.contains(id))
        throw std::runtime_error("Fracture requires a rendered solid without an existing body: " + row[3]);
    FracturePiece piece;
    piece.collection = row[1];
    piece.id = row[2];
    piece.anchored = row[4] == "1";
    piece.threshold = numeric(row[5]);
    piece.minimum_speed = numeric(row[7]);
    RigidBody body{};
    body.mass = numeric(row[6]);
    body.dynamic = false;
    if (piece.threshold <= 0. || body.mass <= 0. || piece.minimum_speed < 0.)
        throw std::runtime_error("Invalid threshold, mass or minimum speed for " + row[3]);
    for (std::size_t i = 8; i < row.size(); ++i) {
        const auto neighbor = world.find_entity(row[i]);
        if (!neighbor || neighbor == id) throw std::runtime_error("Invalid fracture neighbor: " + row[i]);
        piece.neighbors.push_back(neighbor);
    }
    std::sort(piece.neighbors.begin(), piece.neighbors.end());
    if (std::adjacent_find(piece.neighbors.begin(), piece.neighbors.end()) != piece.neighbors.end())
        throw std::runtime_error("Duplicate fracture neighbor: " + row[3]);
    world.fractures.pieces.emplace(id, std::move(piece));
    world.rigid_bodies.emplace(id, body);
}

void finish(World& world) {
    if (world.fractures.pieces.empty()) return;
    std::unordered_set<std::string> identifiers;
    for (const auto& [id, piece] : world.fractures.pieces) {
        if (!identifiers.insert(key(piece)).second || world.attachments.contains(id))
            throw std::runtime_error("Duplicate or attached fracture piece " + piece.id);
        for (const auto next : piece.neighbors) {
            const auto match = world.fractures.pieces.find(next);
            if (match == world.fractures.pieces.end() || match->second.collection != piece.collection ||
                !std::binary_search(match->second.neighbors.begin(), match->second.neighbors.end(), id))
                throw std::runtime_error("Invalid fracture connectivity on " + piece.id);
        }
    }
    const auto connected = supported(world);
    for (auto& [id, piece] : world.fractures.pieces) {
        piece.initially_supported = connected.contains(id);
        world.variables[key(piece) + ":damage"] = 0.;
        world.variables[key(piece) + ":released"] = 0.;
    }
}

bool damage(World& world, EntityId entity, double amount, WorldVector3 direction) {
    if (!apply_damage(world, entity, amount, direction)) return false;
    auto& body = world.rigid_bodies.at(entity);
    const double length = std::hypot(direction.x, direction.y, direction.z);
    if (std::isfinite(length) && length > 0.) {
        const double speed = std::min(amount / body.mass, 30.) / length;
        body.velocity = {direction.x * speed, direction.y * speed, direction.z * speed};
    }
    return true;
}

bool collide(World& world, EntityId first, EntityId second, WorldVector3 impulse, double closing_speed) {
    const auto& pieces = world.fractures.pieces;
    const double intensity = std::hypot(impulse.x, impulse.y, impulse.z);
    for (const auto id : {first, second}) {
        const auto found = pieces.find(id);
        if (found == pieces.end() || found->second.released || found->second.anchored ||
            closing_speed < found->second.minimum_speed) continue;
        const auto other = world.rigid_bodies.find(id == first ? second : first);
        if (other == world.rigid_bodies.end() || !other->second.dynamic || other->second.kinematic) continue;
        const auto direction = id == first ? WorldVector3{-impulse.x, -impulse.y, -impulse.z} : impulse;
        // Return the change of state to the contact solver so both normal
        // and friction impulses use the masses of the now movable pair.
        return apply_damage(world, id, intensity, direction);
    }
    return false;
}

void forget(World& world, EntityId entity) {
    auto& pieces = world.fractures.pieces;
    const auto found = pieces.find(entity);
    if (found == pieces.end()) return;
    const auto group = found->second.collection;
    for (const auto next : found->second.neighbors) std::erase(pieces.at(next).neighbors, entity);
    world.variables.erase(key(found->second) + ":released");
    world.variables.erase(key(found->second) + ":damage");
    pieces.erase(found);
    release_unsupported(world, group);
}

void emit_events(World& world, std::unordered_map<std::size_t, FxEvent>& events) {
    for (auto& [index, event] : world.fractures.pending_events) {
        if (index < world.events.size() && world.events[index] == event.id)
            events.insert_or_assign(index, std::move(event));
    }
    world.fractures.pending_events.clear();
}

bool restore(World& world) {
    world.fractures.pending_events.clear();
    if (world.fractures.pieces.empty()) return true;
    for (auto& [id, piece] : world.fractures.pieces) {
        const auto prefix = key(piece);
        if (!world.variables.contains(prefix + ":released") || !world.variables.contains(prefix + ":damage") ||
            !world.rigid_bodies.contains(id)) return false;
        const double state = world.variables.at(prefix + ":released");
        piece.damage = world.variables.at(prefix + ":damage");
        if ((state != 0. && state != 1.) || (piece.anchored && (state != 0. || piece.damage != 0.)) ||
            !std::isfinite(piece.damage) || piece.damage < 0. || piece.damage > piece.threshold ||
            (state == 0. && piece.damage >= piece.threshold)) return false;
        piece.released = state == 1.;
        world.rigid_bodies.at(id).dynamic = piece.released;
    }
    const auto attached = supported(world);
    for (const auto& [id, piece] : world.fractures.pieces)
        if (piece.initially_supported && !piece.released && !attached.contains(id)) return false;
    return true;
}

namespace {
// A fixed collection is part of the loaded scene. Identify it by authored
// bindings and adjacency in canonical order, never by process-local entity IDs.
struct SnapshotLayout {
    std::vector<EntityId> ids;
    std::string header;
};

SnapshotLayout snapshot_layout(const World& world) {
    const auto& pieces = world.fractures.pieces;
    if (pieces.empty() || pieces.size() > 8) return {};
    SnapshotLayout layout;
    for (const auto& [id, piece] : pieces) {
        if (piece.id.size() > 64 || piece.collection.size() > 64 || world.name(id).size() > 64 ||
            !world.transforms.contains(id) || !world.rigid_bodies.contains(id) ||
            !world.variables.contains(key(piece) + ":damage") ||
            !world.variables.contains(key(piece) + ":released")) return {};
        layout.ids.push_back(id);
    }
    std::sort(layout.ids.begin(), layout.ids.end(), [&](EntityId a, EntityId b) {
        return key(pieces.at(a)) < key(pieces.at(b));
    });
    std::ostringstream signature;
    signature << std::setprecision(17) << " TCF1 " << layout.ids.size();
    for (const auto id : layout.ids) {
        const auto& piece = pieces.at(id);
        unsigned mask = 0;
        for (std::size_t i=0; i<layout.ids.size(); ++i)
            if (std::binary_search(piece.neighbors.begin(), piece.neighbors.end(), layout.ids[i]))
                mask |= 1U << i;
        signature << ' ' << std::quoted(key(piece)) << ' ' << std::quoted(world.name(id)) << ' '
                  << mask << ' ' << piece.anchored << ' ' << piece.threshold << ' ' << piece.minimum_speed
                  << ' ' << world.rigid_bodies.at(id).mass;
    }
    layout.header = signature.str();
    return layout;
}

struct SnapshotPiece {
    Transform transform;
    WorldVector3 velocity, angular;
    double damage{}, sleep_timer{};
    bool released{}, sleeping{};
};

bool valid_snapshot_piece(const SnapshotPiece& row, const FracturePiece& piece) {
    const auto finite = [](auto v, double limit) {
        return std::abs(v.x) <= limit && std::abs(v.y) <= limit && std::abs(v.z) <= limit;
    };
    return row.damage >= 0. && row.damage <= piece.threshold &&
           (row.released || row.damage < piece.threshold) &&
           (!piece.anchored || (!row.released && row.damage == 0.)) &&
           row.sleep_timer >= 0. && std::isfinite(row.sleep_timer) &&
           finite(row.transform.position, 1.e12) && finite(row.transform.rotation, 1.e8) &&
           finite(row.transform.scale, 1.e4) && finite(row.velocity, 1.e6) && finite(row.angular, 1.e6);
}
} // namespace

bool write_snapshot(const World& world, std::ostream& stream) {
    if (world.fractures.pieces.empty()) return true;
    const auto layout = snapshot_layout(world);
    if (layout.ids.empty()) return false;
    stream << std::setprecision(17) << layout.header;
    for (const auto id : layout.ids) {
        const auto& piece = world.fractures.pieces.at(id);
        const auto& t = world.transforms.at(id);
        const auto& b = world.rigid_bodies.at(id);
        if (b.dynamic != piece.released || b.kinematic ||
            !valid_snapshot_piece({t, b.velocity, b.angular_velocity, piece.damage, b.sleep_timer,
                                   piece.released, b.sleeping}, piece)) return false;
        const auto vector = [&](auto v) { stream << ' ' << v.x << ' ' << v.y << ' ' << v.z; };
        stream << ' ' << piece.damage << ' ' << piece.released << ' ' << b.sleeping << ' '
               << b.sleep_timer << ' ' << t.use_physics_rotation;
        vector(t.position);
        vector(t.rotation);
        vector(t.scale);
        vector(b.velocity);
        vector(b.angular_velocity);
    }
    stream << " END";
    return stream.good();
}

bool apply_snapshot(World& world, std::istream& stream, bool initial) {
    if (world.fractures.pieces.empty()) return stream.peek() == std::char_traits<char>::eof();
    const auto layout = snapshot_layout(world);
    if (layout.ids.empty()) return false;
    std::string header(layout.header.size(), '\0');
    if (!stream.read(header.data(), static_cast<std::streamsize>(header.size())) || header != layout.header)
        return false;
    std::array<SnapshotPiece, 8> pending{};
    Ids released;
    for (std::size_t i=0; i<layout.ids.size(); ++i) {
        const auto id = layout.ids[i];
        auto& row = pending[i];
        auto& t = row.transform;
        const auto& piece = world.fractures.pieces.at(id);
        const auto read_vector = [&](auto& v) { return bool(stream >> v.x >> v.y >> v.z); };
        if (!(stream >> row.damage >> row.released >> row.sleeping >> row.sleep_timer >> t.use_physics_rotation)
            || !read_vector(t.position) || !read_vector(t.rotation) || !read_vector(t.scale)
            || !read_vector(row.velocity) || !read_vector(row.angular) ||
            !valid_snapshot_piece(row, piece) || (!initial && piece.released && !row.released)) return false;
        if (row.released) released.insert(id);
    }
    std::string end;
    if (!(stream >> end) || end != "END" || stream.peek() != std::char_traits<char>::eof()) return false;
    const auto attached = supported(world, nullptr, &released);
    for (const auto id : layout.ids)
        if (world.fractures.pieces.at(id).initially_supported && !released.contains(id) && !attached.contains(id))
            return false;
    // Commit only after validating the complete packet. An initial snapshot is
    // history and must not replay impacts. New transitions emit exactly once.
    for (std::size_t i=0; i<layout.ids.size(); ++i) {
        const auto id = layout.ids[i];
        const auto& row = pending[i];
        auto& piece = world.fractures.pieces.at(id);
        auto& body = world.rigid_bodies.at(id);
        world.transforms.at(id) = row.transform;
        piece.damage = row.damage;
        if (!initial && row.released && !piece.released) release(world, id, row.damage < piece.threshold);
        body.dynamic = piece.released = row.released;
        body.velocity = row.velocity;
        body.angular_velocity = row.angular;
        body.sleeping = row.sleeping;
        body.sleep_timer = row.sleep_timer;
        world.variables.at(key(piece) + ":damage") = row.damage;
        world.variables.at(key(piece) + ":released") = row.released ? 1. : 0.;
    }
    return true;
}

} // namespace tc::runtime::fracture
