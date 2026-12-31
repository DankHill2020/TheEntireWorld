#include "tc_runtime_core.h"

#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>

using namespace tc::runtime;

namespace {
void check(bool ok, const std::string& message) {
    if (!ok) throw std::runtime_error(message);
}

void write_scene(const std::filesystem::path& file, bool invalid = false) {
    std::ofstream out(file);
    out << "TCRUNTIME\t1\n";
    const auto tile = [&](const char* id, double x, double y) {
        out << "TRANSFORM\t" << id << '\t' << x << '\t' << y << "\t0\t0\t0\t0\t1\t1\t1\n"
            << "COLLIDER\t" << id << "\t0.49\t0.49\t0.49\t0\n"
            << "RENDER\t" << id << "\tmesh\tmat\t0.4\t0.3\t0.2\t0\t0.5\t1\n";
    };
    tile("Footing", -1., 2.);
    tile("Pier", 0., 2.);
    tile("Lintel", 0., 3.);
    tile("Window", -1., 3.);
    out << "NAVIGATION\t-4\t-4\t4\t4\t0.2\t0.15\n"
        << "NAVOBSTACLE\tPier\n";
    out << "FRACTUREPIECE\tgroup\tbase\tFooting\t1\t5\t1\t0.5\tPier\tWindow\n"
        << "FRACTUREPIECE\tgroup\tpost\tPier\t0\t5\t1\t0.5\tFooting\tLintel\n"
        << "FRACTUREPIECE\tgroup\tspan\tLintel\t0\t5\t1\t0.5\tPier\n"
        << "FRACTUREPIECE\tgroup\tside\tWindow\t0\t5\t1\t0.5\t"
        << (invalid ? "Pier" : "Footing") << '\n';
}

void verify_snapshots(const World& intact, const World& broken, EntityId wall) {
    const auto encode = [](const World& world) {
        std::ostringstream stream;
        check(fracture::write_snapshot(world, stream), "Cannot encode collection");
        return stream.str();
    };
    const auto decode = [](World& world, const std::string& bytes, bool initial) {
        std::istringstream stream(bytes);
        return fracture::apply_snapshot(world, stream, initial);
    };
    const auto snapshot = encode(broken);
    auto replica = intact;
    replica.fractures.remote_authority = true;
    replica.events.clear();
    check(!fracture::damage(replica, wall, 10., {}), "Client damage created an authoritative break");
    check(!decode(replica, snapshot.substr(0, snapshot.size()-1), true) &&
          !decode(replica, snapshot + " extra", true) && encode(replica) == encode(intact),
          "Partial update changed the world");
    replica.fractures.pieces.at(wall).threshold += 1.;
    check(!decode(replica, snapshot, true), "Mismatched collection accepted");
    replica.fractures.pieces.at(wall).threshold -= 1.;
    check(decode(replica, snapshot, true) && encode(replica) == snapshot && replica.events.empty(),
          "Late join changed the state or replayed break events");
    check(!decode(replica, encode(intact), false), "Stale snapshot reset a released piece");
    replica = intact;
    replica.events.clear();
    check(decode(replica, snapshot, false) && decode(replica, snapshot, false) && replica.events.size() == 2,
          "Live break did not emit one event per piece");
}

void verify(const std::filesystem::path& dir) {
    const auto file = dir / "break.tcruntime";
    const auto save = dir / "after.tcsave";
    const auto intact = dir / "before.tcsave";
    write_scene(file);
    std::string error;
    Runtime rt;
    check(rt.load_manifest(file, error), error);
    rt.begin_play();
    auto& w = rt.world();
    const auto wall = w.find_entity("Pier"), cap = w.find_entity("Lintel");
    const auto base = w.find_entity("Footing"), side = w.find_entity("Window");
    PhysicsRayHit hit{};
    const auto blocked = [&] { return rt.raycast({0.,2.,-2.}, {0.,0.,1.}, 4., hit); };
    const auto nav_blocked = [&] { return rt.navigation_point_blocked(0, {0.,2.,0.}); };
    check(nav_blocked(), "Navigation ignored the intact obstruction");
    check(blocked() && hit.entity == wall, "Intact piece did not block the ray");
    check(!fracture::damage(w, base, 100., {}), "Anchor released");
    check(!fracture::damage(w, wall, 2., {0,0,1}), "Gentle hit broke the piece");
    check(rt.save(intact, error), error);
    const auto pristine = w;
    check(fracture::damage(w, wall, 4., {0,0,1}), "Cumulative hit did not break the piece");
    check(w.rigid_bodies.at(wall).dynamic && w.rigid_bodies.at(cap).dynamic, "Unsupported pieces held");
    check(!w.rigid_bodies.at(side).dynamic && !w.rigid_bodies.at(base).dynamic, "Support propagation failed");
    check(!fracture::damage(w, wall, 10., {}), "Duplicate break");
    check(std::count(w.events.begin(), w.events.end(), "FractureBreak:group:post:threshold") == 1,
          "No unique break event");
    check(std::count(w.events.begin(), w.events.end(), "FractureBreak:group:span:lost_support") == 1,
          "Missing support loss event");
    for (int i=0; i<60; ++i) rt.tick(1.f/60.f);
    check(!blocked(), "Broken wall still blocks the original opening");
    check(!nav_blocked() && rt.navigation_point_blocked(0, w.transforms.at(wall).position),
          "The navigation obstacle did not follow the detached pier");
    check(w.renderables.contains(wall) && w.colliders.contains(wall) && w.transforms.at(wall).position.z > .5,
          "Detached mesh and solid collider must travel together");
    check(rt.save(save, error), error);
    verify_snapshots(pristine, w, wall);
    check(rt.load_save(intact, error), error);
    check(!w.rigid_bodies.at(wall).dynamic && w.fractures.pieces.at(wall).damage == 2. && blocked() && nav_blocked(),
          "Intact save failed to restore partial damage and collision");
    check(rt.load_save(save, error), error);
    check(w.rigid_bodies.at(wall).dynamic && w.rigid_bodies.at(cap).dynamic && !blocked() && !nav_blocked(),
          "Broken save did not restore open passage");
    auto damaged = w;
    damaged.variables.erase("fracture:group:post:released");
    check(!fracture::restore(damaged), "Missing released state accepted");
    damaged = w;
    damaged.variables["fracture:group:base:released"] = 1.;
    check(!fracture::restore(damaged), "Released anchor accepted");

    Runtime collision;
    check(collision.load_manifest(file, error), error);
    auto& stage = collision.world();
    const auto ram = stage.create_entity("Ram");
    stage.transforms.at(ram).position = {0.,2.,-1.1};
    stage.colliders[ram] = {};
    auto& body = stage.rigid_bodies[ram];
    body.velocity = {1.,0.,8.};
    body.mass = 2.;
    body.gravity_scale = 0.f;
    // Shock propagation deliberately changes inverse mass in stacks.
    stage.simulation_settings.shock_propagation_factor = 0.;
    collision.begin_play();
    const auto target = stage.find_entity("Pier");
    for (int i=0; i<4; ++i) {
        collision.tick(1.f/60.f);
        double momentum_z = 0., momentum_x = 0.;
        // The falling lintel can hit the ram again, so measure the full system.
        for (const auto& [id, current] : stage.rigid_bodies) {
            if (!current.dynamic) continue;
            momentum_z += current.mass * current.velocity.z;
            momentum_x += current.mass * current.velocity.x;
        }
        check(std::abs(momentum_z - 16.) < .03, "Normal momentum after release was " + std::to_string(momentum_z));
        check(std::abs(momentum_x - 2.) < .03, "Tangent momentum after release was " + std::to_string(momentum_x));
    }
    check(stage.fractures.pieces.at(target).released, "Collision did not release target");
    check(stage.rigid_bodies.at(target).velocity.x > 0., "Oblique impact failed to transfer tangential impulse");
    write_scene(file, true);
    Runtime malformed;
    check(!malformed.load_manifest(file, error), "Asymmetric connectivity accepted");
}
} // namespace

int main() {
    const auto path = std::filesystem::temp_directory_path() /
        ("tc_break_" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()));
    std::filesystem::create_directory(path);
    try {
        verify(path);
        std::filesystem::remove_all(path);
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << ex.what() << '\n';
        std::filesystem::remove_all(path);
        return 1;
    }
}
