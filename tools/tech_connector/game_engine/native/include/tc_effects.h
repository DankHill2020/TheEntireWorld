#pragma once

#include <array>
#include <cstdint>
#include <string>
#include <unordered_map>
#include <vector>

namespace tc::runtime {

struct WorldVector3 {
    double x{0.0};
    double y{0.0};
    double z{0.0};
};

class World;

inline constexpr std::size_t maximum_fx_particles = 32768;
enum class FxRenderer { sprite, streak, light, vignette, flash, beam };

struct FxParticle {
    WorldVector3 position{}, velocity{}, color{};
    double size{}, opacity{};
    FxRenderer renderer{};
    bool additive{}, soft{};
    std::uint64_t instance{};
    double rotation{};
    WorldVector3 segment{};
    std::uint32_t form_target{}, form_seed{};
    float form_weight{};
};

struct FxStats {
    std::uint64_t accepted{}, rejected{}, spawned{}, dropped{}, render_overflow{};
    std::size_t systems{}, active{}, live{}, bytes{};
    double simulation_ms{};
};

struct FxEvent {
    std::string id, source, target, surface, material;
    WorldVector3 point{}, normal{0,1,0};
    double impulse{};
};

struct FxTrace {
    FxEvent event;
    std::string system, result;
    std::uint64_t instance{}, tick{}, seed{};
    std::size_t spawned{}, dropped{}, submitted{};
};

// Compiled definitions never point into a project directory. Runtime instances
// only borrow them by index, so manifest reload and world snapshots stay safe.
class FxRuntime {
public:
    void load(const std::vector<std::string>& row);
    void restart(World& world);
    void validate(const World& world) const;
    bool knows(const std::string& name) const { return ids_.contains(name); }
    bool trigger(World& world, const std::string& key, FxEvent event,
                 WorldVector3 tint, double duration, double size);
    void advance(World& world, double seconds);
private:
    struct Draw { FxRenderer mode{}; bool additive{}, soft{}; double scale{1}; };
    struct Burst { double time; unsigned count; };
    struct Key { double time; WorldVector3 color; double alpha; };
    enum class ForceKind { gravity, drag, attraction, vortex, noise, orbit };
    struct Force {
        ForceKind kind{};
        double strength{}, frequency{};
        WorldVector3 center{}, axis{};
    };
    struct Link { std::size_t target; unsigned count; double inherit_velocity; };
    struct Emitter {
        std::string shape;
        WorldVector3 center{}, extent{}, velocity{}, start{}, end{};
        double spin_low{}, spin_high{}, thickness{}, jitter{};
        std::vector<Force> forces;
        std::vector<Link> on_death;
        double lifetime_min{}, lifetime_max{}, speed_min{}, speed_max{}, size_min{}, size_max{};
        double rate{}, angle{}, speed{};
        WorldVector3 axis{};
        unsigned capacity{};
        bool local{}, loop{};
        double duration{};
        std::vector<Burst> bursts;
        std::vector<Key> colors;
        std::vector<std::array<double,2>> sizes;
        std::vector<Draw> draws;
    };
    struct System {
        std::string name, digest;
        double duration{};
        bool loop{};
        std::uint64_t seed{};
        std::vector<Emitter> emitters;
    };
    struct Binding {
        std::string owner, socket;
        WorldVector3 tint{1,1,1};
        double size{1};
        std::size_t system{};
        std::string form_target;
        double form_start{}, form_finish{1.};
    };
    struct ChildBurst { WorldVector3 point, velocity; std::size_t count; };
    struct State {
        std::size_t live{}, queued{};
        double remainder{};
        std::vector<ChildBurst> children;
    };
    struct Instance {
        std::size_t system{}, binding{};
        std::uint64_t token{}, seed{};
        WorldVector3 origin{}, tint{};
        double time{}, duration{}, size{};
        bool attached{}, looping{}, started{}, retired{};
        std::uint32_t form_target{};
        std::vector<State> states;
    };
    struct Particle {
        std::size_t slot{}, emitter{};
        WorldVector3 point{}, velocity{};
        double size{}, age{}, lifetime{}, rotation{}, spin{};
        WorldVector3 segment{};
        std::uint32_t form_seed{};
    };
    std::vector<System> systems_;
    std::unordered_map<std::string,std::size_t> ids_;
    std::vector<Binding> bindings_;
    std::vector<Instance> instances_;
    std::vector<std::size_t> available_;
    std::vector<Particle> particles_;
    std::uint64_t sequence_{}, tick_{};
    bool start(World& world, std::size_t system, std::size_t binding, FxEvent event,
               WorldVector3 tint, double duration, double size);
};

} // namespace tc::runtime
