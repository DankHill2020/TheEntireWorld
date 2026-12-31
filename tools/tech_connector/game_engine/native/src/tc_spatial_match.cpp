// Spatial match graph node. Contact tests run on the simulated position for this tick.
#include "tc_runtime_core.h"

#include <algorithm>
#include <cmath>
#include <stdexcept>
#include <utility>

namespace tc::runtime {
namespace {

// Return the first intersection with a horizontal contact circle. Looking only at
// the end of a frame misses narrow targets both at low frame rates and on grazes.
double entry_time(const WorldVector3& from, const WorldVector3& to, const WorldVector3& center,
                  double radius) {
    const double x = from.x - center.x, z = from.z - center.z;
    const double dx = to.x - from.x, dz = to.z - from.z;
    const double outside = x * x + z * z - radius * radius;
    if (outside <= 0) return 0;
    const double toward = -(x * dx + z * dz);
    if (toward <= 0) return -1;
    const double discriminant = toward * toward - outside * (dx * dx + dz * dz);
    if (discriminant < 0) return -1;
    // Rationalized form avoids subtracting almost equal near-contact values.
    return outside / (toward + std::sqrt(discriminant));
}

} // namespace

void Runtime::prepare_spatial_match(const GraphInstruction& instruction) {
    auto& match = spatial_match_;
    const auto& args = instruction.arguments;
    if (match.active) throw std::runtime_error("Only one spatial match may run per world tick");
    if (match.player == 0U) {
        if (args.size() < 8 || (args.size() - 8) % 5 != 0)
            throw std::runtime_error("Spatial match needs 8 settings and 5 values per target");
        const auto number = [](const std::string& value) {
            std::size_t end{};
            const double result = std::stod(value, &end);
            if (end != value.size() || !std::isfinite(result))
                throw std::runtime_error("Invalid spatial match number");
            return result;
        };
        SpatialMatch setup;
        setup.arguments = args;
        setup.player = world_.find_entity(args[0]);
        if (!spawn_transforms_.contains(setup.player) || !world_.rigid_bodies.contains(setup.player))
            throw std::runtime_error("Spatial match requires a player with a rigid body");
        setup.half_width = number(args[1]) * 0.5;
        setup.half_length = number(args[2]) * 0.5;
        setup.duration = number(args[3]);
        setup.timeout = args[4];
        setup.restart = args[5];
        setup.goal = number(args[6]);
        setup.on_goal = args[7];
        if (setup.half_width <= 0 || setup.half_length <= 0 || setup.duration < 0 || setup.goal < 0 ||
            (setup.timeout != "lose" && setup.timeout != "win" && setup.timeout != "none") ||
            (setup.restart != "R" && setup.restart != "E" && setup.restart != "Space") ||
            (setup.on_goal != "win" && setup.on_goal != "none"))
            throw std::runtime_error("Invalid spatial match settings");

        double available_score = 0;
        std::unordered_set<EntityId> actors{setup.player};
        for (std::size_t i = 8; i < args.size(); i += 5) {
            SpatialTarget target;
            target.id = world_.find_entity(args[i]);
            target.radius = number(args[i + 1]);
            target.activation = args[i + 2];
            target.effect = args[i + 3];
            target.points = number(args[i + 4]);
            if (!actors.emplace(target.id).second || !world_.transforms.contains(target.id) ||
                !world_.renderables.contains(target.id) || target.radius <= 0 ||
                (target.activation != "touch" && target.activation != "interact" && target.activation != "none") ||
                (target.effect != "score" && target.effect != "exit" && target.effect != "win" &&
                 target.effect != "lose" && target.effect != "none"))
                throw std::runtime_error("Invalid spatial match target: " + args[i]);
            if (target.effect == "score" && target.activation != "none") available_score += target.points;
            if (target.effect == "exit") {
                setup.manual_exit |= target.activation == "interact";
                setup.touch_exit |= target.activation == "touch";
            }
            setup.targets.push_back(std::move(target));
        }
        setup.contacts.reserve(setup.targets.size());
        if (setup.goal > 0 && available_score > setup.goal && setup.on_goal == "none") {
            // A threshold is not a capacity. Keep optional points in the total.
            for (auto& widget : world_.ui_widgets)
                if (widget.id == "game_score" && widget.binding == "game.score")
                    widget.binding_suffix = " (goal " + args[6] + ")";
        }
        match = std::move(setup);
        world_.hud_focus = match.player;
        world_.variables["game.round"] = 1;
        world_.variables["game.score"] = 0;
        world_.variables["game.status"] = 0;
        world_.variables["game.time"] = match.duration;
        world_.events.emplace_back("GameStarted");
    } else if (match.arguments != args) {
        throw std::runtime_error("The spatial match rules changed during play");
    }
    if (world_.variables.at("game.status") != 0)
        world_.rigid_bodies.at(match.player).velocity = {};
    match.start = world_.transforms.at(match.player).position;
    match.active = true;
}

void Runtime::update_spatial_match(double delta_seconds) {
    auto& match = spatial_match_;
    match.active = false;
    auto& player = world_.transforms.at(match.player);
    auto& position = player.position;
    auto& status = world_.variables.at("game.status");
    auto& score = world_.variables.at("game.score");
    auto& remaining = world_.variables.at("game.time");
    const bool interact = interact_pressed_ && !interact_was_pressed_;
    const bool restart = match.restart == "E" ? interact :
        match.restart == "Space" ? jump_pressed_ && !jump_was_pressed_ : reload_pressed_ && !reload_was_pressed_;
    bool can_interact = false, at_exit = false;
    bool locked = false;

    if (status != 0) {
        if (!restart) return;
        player = spawn_transforms_.at(match.player);
        world_.rigid_bodies.at(match.player).velocity = {};
        for (auto& target : match.targets) {
            if (!target.hidden.empty()) world_.renderables.insert(std::move(target.hidden));
            target.collected = false;
            target.nearby = false;
        }
        world_.variables.at("game.round") += 1;
        status = 0;
        score = 0;
        remaining = match.duration;
        world_.events.emplace_back("GameRestarted");
    } else {
        position.x = std::clamp(position.x, -match.half_width, match.half_width);
        position.z = std::clamp(position.z, -match.half_length, match.half_length);
        remaining = std::max(0.0, remaining - std::max(0.0, delta_seconds));
        auto& hits = match.contacts;
        hits.clear();
        for (std::size_t i = 0; i < match.targets.size(); ++i) {
            auto& target = match.targets[i];
            if (target.collected || target.activation == "none" || target.effect == "none") continue;
            const auto& location = world_.transforms.at(target.id).position;
            const double dx = position.x - location.x;
            const double dz = position.z - location.z;
            const bool inside = dx * dx + dz * dz <= target.radius * target.radius;
            // Interactions require a key press at the player's present location.
            // A touch can also happen in transit, but leaving is never a new touch.
            const double entry = target.activation == "touch"
                ? entry_time(match.start, position, location, target.radius) : 1.0;
            if (inside || (target.activation == "touch" && !target.nearby && entry >= 0 && entry <= 1))
                hits.emplace_back(std::clamp(entry, 0.0, 1.0), i);
            else target.nearby = false;
        }
        // Do not let authored list order grant a score beyond an earlier hazard.
        std::sort(hits.begin(), hits.end());
        for (const auto& [entry, index] : hits) {
            auto& target = match.targets[index];
            const auto& location = world_.transforms.at(target.id).position;
            const double dx = position.x - location.x;
            const double dz = position.z - location.z;
            const bool entered = !target.nearby;
            target.nearby = dx * dx + dz * dz <= target.radius * target.radius;
            const bool manual = target.activation == "interact";
            if (target.effect == "exit" && score < match.goal) {
                locked = target.nearby;
                if (manual ? interact : entered) world_.events.push_back("ExitLocked:" + world_.name(target.id));
                continue;
            }
            if (manual && !interact) {
                can_interact = true;
                at_exit = target.effect == "exit";
                continue;
            }
            if (target.effect == "score") {
                target.collected = true;
                target.hidden = world_.renderables.extract(target.id);
                score += target.points;
                world_.events.push_back("Scored:" + world_.name(target.id));
                if (match.on_goal == "win" && score >= match.goal) status = 1;
            } else {
                status = target.effect == "lose" ? 2 : 1;
                world_.events.push_back("Activated:" + world_.name(target.id));
            }
            if (status != 0) {
                if (!target.nearby) {
                    position.x = match.start.x + entry * (position.x - match.start.x);
                    position.z = match.start.z + entry * (position.z - match.start.z);
                }
                break;
            }
        }
        if (status == 0 && match.duration > 0 && remaining == 0 && match.timeout != "none") {
            world_.events.emplace_back("TimeExpired");
            status = match.timeout == "win" ? 1 : 2;
        }
        if (status != 0) {
            world_.rigid_bodies.at(match.player).velocity = {};
            world_.events.emplace_back(status == 1 ? "GameWon" : "GameLost");
        }
    }
    for (auto& widget : world_.ui_widgets) {
        if (widget.id != "game_status") continue;
        if (status != 0) widget.text = std::string(status == 1 ? "You won! " : "You lost. ") +
            "Press " + match.restart + " to restart";
        else if (locked) widget.text = "Exit locked. Reach the target score";
        else if (at_exit) widget.text = "Press E to exit";
        else if (can_interact) widget.text = "Press E to interact";
        else if (score >= match.goal && match.manual_exit && !match.touch_exit)
            widget.text = "Goal met. Reach the exit and press E";
        else if (score >= match.goal && match.touch_exit) widget.text = "Goal met. Reach the exit";
        else widget.text = "WASD to move";
    }
}

} // namespace tc::runtime

