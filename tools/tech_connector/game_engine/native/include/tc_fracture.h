#pragma once

#include "tc_effects.h"

#include <cstdint>
#include <iosfwd>
#include <string>
#include <unordered_map>
#include <vector>

namespace tc::runtime {
class World;

struct FracturePiece {
    std::string collection, id;
    std::vector<std::uint32_t> neighbors;
    double threshold{1.}, minimum_speed{.5}, damage{};
    bool anchored{}, initially_supported{}, released{};
};

struct FractureState {
    std::unordered_map<std::uint32_t, FracturePiece> pieces;
    std::unordered_map<std::size_t, FxEvent> pending_events;
    bool remote_authority{};
};

namespace fracture {
void add_piece(World& world, const std::vector<std::string>& fields);
void finish(World& world);
void forget(World& world, std::uint32_t entity);
bool restore(World& world);
// Optional tail of a TCRN5 full-state update. No bytes for ordinary scenes.
bool write_snapshot(const World& world, std::ostream& stream);
bool apply_snapshot(World& world, std::istream& stream, bool initial);
void emit_events(World& world, std::unordered_map<std::size_t, FxEvent>& events);
bool collide(World& world, std::uint32_t first, std::uint32_t second, WorldVector3 impulse, double closing_speed);
bool damage(World& world, std::uint32_t entity, double amount, WorldVector3 direction);
}  // namespace fracture
}  // namespace tc::runtime
