#include "tc_runtime_core.h"
#include "tc_force_tree.h"
#include "tc_spatial_index.h"

#include <algorithm>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <limits>
#include <string>
#include <stdexcept>

namespace {

void verify_swept_motion_retains_tangent() {
    using namespace tc::runtime;
    for (bool reverse : {false, true}) {
        for (auto shape : {ColliderShape::box, ColliderShape::capsule, ColliderShape::sphere}) {
            Runtime runtime;
            auto& world = runtime.world();
            world.simulation_settings.floor_enabled = false;
            world.simulation_settings.gravity_meters_per_second_squared = {};
            world.simulation_settings.maximum_substeps = 1;
            const auto first = world.create_entity("First");
            const auto second = world.create_entity("Second");
            const auto mover = reverse ? second : first;
            const auto wall = reverse ? first : second;
            world.transforms[mover].position = {-2., 0., 0.};
            auto& body = world.rigid_bodies[mover];
            body.continuous_collision = true;
            body.linear_damping = 0;
            body.velocity = {480., 0., 120.};
            auto& hull = world.colliders[mover];
            hull.shape = shape;
            hull.radius = .25;
            hull.half_extents = {.25, .25, .25};
            world.transforms[wall].position = {};
            world.colliders[wall].half_extents = {.1, 3., 4.};
            runtime.tick(1.f / 120);
            const auto end = world.transforms[mover].position;
            if (std::abs(end.x + .35) > .0001 || std::abs(end.z - 1.) > .0001)
                throw std::runtime_error("Sweep lost tangential travel or crossed the solid");
        }
    }
}

void verify_continuous_sensor_crossings() {
    using namespace tc::runtime;
    for (const auto shape : {ColliderShape::sphere, ColliderShape::capsule, ColliderShape::box}) {
        for (const bool reverse : {false, true}) {
            for (const bool trigger : {false, true}) {
                Runtime runtime;
                auto& world = runtime.world();
                world.simulation_settings.floor_enabled = false;
                world.simulation_settings.gravity_meters_per_second_squared = {};
                world.simulation_settings.maximum_substeps = 1;
                const auto first = world.create_entity(reverse ? "Gate" : "Mover");
                const auto second = world.create_entity(reverse ? "Mover" : "Gate");
                const auto actor = reverse ? second : first;
                const auto gate = reverse ? first : second;
                world.transforms[actor].position = {-10, 0, 0};
                auto& body = world.rigid_bodies[actor];
                body.velocity = {2400, 0, 0};
                body.continuous_collision = true;
                body.linear_damping = 0;
                auto& hull = world.colliders[actor];
                hull.shape = shape;
                hull.radius = .25;
                hull.half_extents = {.25, .25, .25};
                world.transforms[gate].position = {};
                auto& sensor = world.colliders[gate];
                sensor.half_extents = {.1, 2, 2};
                sensor.center_offset.x = .5;
                sensor.trigger = trigger;
                runtime.tick(1.f/120);
                if (runtime.physics_contacts().size() != 1 ||
                    runtime.physics_contacts().front().trigger != trigger)
                    throw std::runtime_error("Expected one continuous contact");
                const double x = world.transforms.at(actor).position.x;
                if (trigger) {
                    if (std::abs(x - 10.) > .00001 || body.velocity.x != 2400. ||
                        world.variables.at("Gate.overlap_count") != 0. ||
                        world.variables.at("Gate.overlap_revision") != 2. ||
                        std::count(world.events.begin(), world.events.end(), "TriggerBeginOverlap:Gate:Mover") != 1 ||
                        std::count(world.events.begin(), world.events.end(), "TriggerEndOverlap:Gate:Mover") != 1)
                        throw std::runtime_error("Sensor changed travel or lost the transient crossing");
                    runtime.tick(1.f/120);
                    if (world.variables.at("Gate.overlap_revision") != 2.)
                        throw std::runtime_error("Repeated transient crossing without a new contact");
                } else if (std::abs(x - .15) > .00001 || body.velocity.x >= 0.) {
                    throw std::runtime_error("Continuous solid contact missed the offset surface");
                }
            }
        }
    }
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.floor_enabled = false;
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.simulation_settings.maximum_substeps = 1;
    const auto actor = world.create_entity("Miss");
    const auto gate = world.create_entity("Corner");
    world.transforms[actor].position = {-10, 1.2, 1.2};
    world.rigid_bodies[actor].velocity = {2400, 0, 0};
    world.rigid_bodies[actor].continuous_collision = true;
    auto& ball = world.colliders[actor];
    ball.shape = ColliderShape::sphere;
    ball.radius = .25;
    ball.half_extents = {.25, .25, .25};
    world.transforms[gate].position = {};
    world.colliders[gate].half_extents = {.1, 1, 1};
    runtime.tick(1.f/120);
    if (!runtime.physics_contacts().empty() || world.transforms.at(actor).position.x < 9.)
        throw std::runtime_error("A sphere outside a box corner hit the enclosing bound");
}

void verify_surface_detail() {
    using namespace tc::runtime;
    const auto manifest=std::filesystem::temp_directory_path()/"tc_core_detail_test.tcruntime";
    const std::string main="RENDER\tWoven%20yarn\tcube\tmat\t0.1\t0.2\t0.3\t0\t0.4\t1\n";
    const std::string second="RENDER\tControl\tcube\tmat\t0.1\t0.2\t0.3\t0\t0.4\t1\n";
    const std::string extra="SURFACE_V1\tWoven%20yarn\t3\t256\t0.6\t-90\t0.2\t0.3\t0.4\t0.25"
        "\t1\t0.4\t0.2\t0.4\t0.8\t0.3\t0.6\t0.75\t0.3\t3\t0.001\t0.4"
        "\t0.2\t0.3\t0.4\t0.55\t0.65\t0.7\t0.8\t0.9\n";
    Runtime runtime;
    std::string error;
    auto check=[&](const std::string& rows,bool valid) {
        std::ofstream(manifest,std::ios::binary)<<"TCRUNTIME\t1\n"<<rows;
        if(runtime.load_manifest(manifest,error)!=valid)
            throw std::runtime_error("Unexpected surface load result: "+error);
    };
    auto material=[&](const std::string& name) {
        return runtime.world().renderables.at(runtime.world().find_entity(name)).surface_detail;
    };
    check(main+extra+second,true);
    const auto d=material("Woven yarn");
    if(!d || d->pattern!=3 || d->scale!=256 || d->accent.y!=.3F || d->thread_width!=.8F ||
       d->scatter!=.75F || d->bands!=3 || d->halftone!=.55F || d->seed!=.9F ||
       std::abs(d->cosine)>1.e-6F || d->sine!=-1.0F || material("Control"))
        throw std::runtime_error("Surface controls or isolation failed.");
    const std::string track="MATERIAL_KEYS_V1\tWoven%20yarn\tsurface_detail.toon\t2\t0\tsmooth\t0\t0\t2\t1\n";
    const std::string color="MATERIAL_KEYS_V1\tWoven%20yarn\tbase_color\t2\t0\tsmooth\t0\t1\t0\t0\t2\t0\t1\t0\n";
    check(main+extra+second+track+color,true);
    auto& w=runtime.world();
    const auto id=w.find_entity("Woven yarn");
    if (!w.has_animated_materials() || material("Woven yarn")->toon!=0)
        throw std::runtime_error("Missing first material key.");
    w.advance_environment(.5);
    if (std::abs(material("Woven yarn")->toon-.15625F)>1.e-6F ||
        w.renderables.at(id).base_color.x!=.84375F || w.renderables.at(id).base_color.y!=.15625F ||
        w.renderables.at(w.find_entity("Control")).base_color.y!=.2F)
        throw std::runtime_error("Material color or smooth curve leaked across renderables.");
    w.advance_environment(2.);
    if (w.has_animated_materials() || material("Woven yarn")->toon!=1)
        throw std::runtime_error("Material held or stopped at the wrong time.");
    runtime.begin_play();
    if (material("Woven yarn")->toon!=0) throw std::runtime_error("Material clock did not reset.");
    // A painted stripe moves one texel in one second and decays continuously.
    std::string layer="LAYER_RENDER_V1"+main.substr(6,main.size()-7);
    for (int col=10;col<52;++col) layer+="\t0";
    const auto uv=layer+"\t1\t0\t0\t0\t2\t0\t0\t0\t26\t0\t1\t0\n";
    const std::string state="LAYER_STATE_V1\tWoven%20yarn\t3\t0.69314718\t0.5\t0\t1"
                            "\t0\t0\t0\t0\t1\t0\t0\t1\t0\t0\t1\t0\t0\n";
    check(main+uv+state+"LAYER_"+color,true);
    auto coating=[&]() -> const MaterialLayer& {
        return w.renderables.at(w.find_entity("Woven yarn")).material_layers->layers.at(0);
    };
    if (coating().field[3]!=1 || coating().field[4]!=0) throw std::runtime_error("Paint missing at load.");
    w.advance_environment(1./30.);
    if (coating().field[4]<=0 || coating().field[5]!=0) throw std::runtime_error("Layer flow read its own output.");
    auto partial=coating().field;
    w.advance_environment(1.);
    if (coating().material.base_color.y<=.5F || w.renderables.at(w.find_entity("Woven yarn")).base_color.y!=.2F)
        throw std::runtime_error("Layer clip leaked across materials.");
    runtime.begin_play();
    if (coating().field[3]!=1 || coating().field[4]!=0) throw std::runtime_error("Restart retained field history.");
    w.advance_environment(1./60.);
    w.advance_environment(1./60.);
    if (coating().field!=partial) throw std::runtime_error("Field simulation depends on render cadence.");
    auto stationary=state;
    stationary.replace(stationary.find("0.5"),3,"0.0");
    check(main+uv+stationary,true);
    w.advance_environment(1.);
    if (std::abs(coating().field[3]-.5F)>1.e-5F) throw std::runtime_error("Incorrect field decay.");
    check(main+layer+"\t10\t0\t0\t0\n",false);
    check(main+uv+state+state,false);
    check(main+uv,false);
    const std::string paint="LAYER_STATE_V1\tWoven%20yarn\t2\t0\t0\t0\t1\t0\t0.5\t0\t0\n";
    check(main+uv+paint+paint,false);
    check(main+uv+paint+"LAYER_"+color,true);
    if(!w.has_animated_materials()) throw std::runtime_error("Layer keys did not start the preview clock.");
    w.advance_environment(2.);
    if(w.has_animated_materials()) throw std::runtime_error("Layer keys kept polling after the final frame.");
    // One common clock controls keyed material, layer and mask channels.
    auto remap=[](const std::string& options){
        return "MATERIAL_KEYS_V2\tWoven%20yarn\troughness\t2\t"+options+"\t0\t0\t2\t1\n";
    };
    auto expect_roughness=[&](double seconds,float expected,bool playing){
        w.advance_environment(seconds);
        if (w.renderables.at(w.find_entity("Woven yarn")).roughness!=expected ||
            w.has_animated_materials()!=playing)
            throw std::runtime_error("Wrong material playback value or clock state.");
    };
    check(main+remap("1\tlinear\t-2\t0\t0"),true);
    expect_roughness(0,1,true);
    expect_roughness(.75,.25F,true);
    expect_roughness(.25,1,true);
    expect_roughness(1.25,.75F,true);
    check(main+remap("0\tlinear\t1\t.5\t1"),true);
    expect_roughness(0,.25F,true);
    expect_roughness(1.5,1,true);
    expect_roughness(1.25,.375F,true);
    expect_roughness(.75,0,false);
    check(main+remap("0\tlinear\t-1\t0\t1"),true);
    expect_roughness(0,1,true);
    expect_roughness(3,0,false);
    check(main+remap("1\tlinear\t0\t1\t1"),true);
    expect_roughness(9,.5F,false);
    check(main+remap("1\tlinear\t17\t0\t0"),false);
    check(main+remap("1\tlinear\t1\t-1\t0"),false);
    check(main+remap("1\tlinear\t1\t0\t2"),false);
    const auto weight=layer+"\t0\t1\t1\t0\n";
    const std::string mask_keys="LAYER_MASK_KEYS_V2\tWoven%20yarn\t1\t2\t1\tlinear\t1\t0\t0\t0\t0\t2\t1\n";
    check(main+weight+mask_keys,true);
    if(!w.has_animated_materials() || coating().mask[0][1]!=0)
        throw std::runtime_error("Mask keys missed initial frame.");
    w.advance_environment(1.);
    if(coating().mask[0][1]!=.5F) throw std::runtime_error("Mask key interpolation failed.");
    runtime.begin_play();
    if(coating().mask[0][1]!=0) throw std::runtime_error("Mask keys survived restart.");
    check(main+weight,false);
    check(main+weight+mask_keys+mask_keys,false);
    check(main+layer+"\t0\t1\t2\t0\n"+mask_keys,false);
    check(main+extra+track+track,false);
    check(main+track,false);
    check(main+extra+"MATERIAL_KEYS_V1\tWoven%20yarn\troughness\t1\t1\tlinear\t1\t.2\t0\t.9\n",false);
    check(main+extra+"MATERIAL_KEYS_V1\tWoven%20yarn\tinvalid\t2\t0\tstep\t0\t1\n",false);
    check(main,true);
    if(material("Woven yarn")) throw std::runtime_error("Surface overrides survived level reload.");
    check(extra+main,false);
    check(main+extra+extra,false);
    check(main+extra+main,false);
    check(main+extra.substr(0,extra.size()-5),false);
    auto water=extra;
    water.replace(water.find("V1"),2,"V2");
    water.replace(water.find("\t3\t256"),6,"\t9\t256");
    water.pop_back();
    water+="\t-2.7\t5.56\t0.17\t0.15\n";
    check(main+water,true);
    const auto waves=material("Woven yarn");
    if(!waves || !waves->animated() || waves->luminous_card() || waves->speed!=-2.7F ||
       waves->intensity!=5.56F || waves->width!=.17F || waves->phase!=.15F)
        throw std::runtime_error("Element controls were not preserved.");
    check(main+water+extra,false);
    for (const auto& [key,replacement] : std::vector<std::pair<std::string,std::string>>{
             {"V2","V1"},{"\t9\t256","\t15\t256"},{"-2.7","-4.1"},{"5.56","16.01"},
             {"0.17","nan"},{"0.15","1.01"},{"\t0.15",""}}) {
        auto bad=water;
        bad.replace(bad.find(key),key.size(),replacement);
        check(main+bad,false);
    }
    for (const auto& [key,replacement] : std::vector<std::pair<std::string,std::string>>{
             {"V1","V2"},{"\t3\t256","\t3.5\t256"},{"\t256","\t0"},{"-90","361"},
             {"\t3\t0.001","\t14\t0.001"},{".55",".55bad"},{"0.65","nan"},{"0.9","1.01"}}) {
        auto bad=extra;
        bad.replace(bad.find(key),key.size(),replacement);
        check(main+bad,false);
    }
    std::filesystem::remove(manifest);
}

void verify_scientific_volume() {
    using namespace tc::runtime;
    const auto folder=std::filesystem::temp_directory_path();
    const auto manifest=folder/"tc_core_volume_test.tcruntime";
    const auto grid=folder/"tc_core_volume_test.tcvol";
    const std::string record="SCIENTIFIC_VOLUME\ttc_core_volume_test.tcvol\t1\t2\t3\t4\t5\t6\t7\n";
    auto write_scene=[&](const std::string& records) {
        std::ofstream(manifest,std::ios::binary)<<"TCRUNTIME\t1\nENTITY\tCamera\n"<<records;
    };
    // Independent LE bytes, two densities [0, 1] then temperatures [0.5, 0].
    const std::string good("TCVOL1\0\0\2\0\0\0\1\0\0\0\1\0\0\0"
                           "\0\0\0\0\0\0\x80\x3f\0\0\0\x3f\0\0\0\0",36);
    Runtime runtime;
    std::string error;
    auto check=[&](const std::string& data,bool valid) {
        std::ofstream(grid,std::ios::binary)<<data;
        const bool loaded=runtime.load_manifest(manifest,error);
        if(loaded!=valid || (!valid && runtime.world().scientific_volume))
            throw std::runtime_error("Unexpected TCVOL1 load result: "+error);
    };
    write_scene(record);
    check(good,true);
    const auto image=runtime.world().scientific_volume;
    if(!image || image->samples!=std::vector<std::uint16_t>{0,32768,65535,0} ||
       image->center.z!=3 || image->size.y!=5 || image->extinction!=7)
        throw std::runtime_error("Invalid scientific volume upload layout.");
    auto& world=runtime.world();
    const std::array<float,2> density={1,.25F}, temperature={0,.75F};
    world.set_live_volume(density,temperature);
    const auto snapshot=world.live_volume;
    if(!snapshot || snapshot->dimensions!=image->dimensions ||
       snapshot->samples!=std::vector<std::uint16_t>{65535,0,16384,49151})
        throw std::runtime_error("Incorrect live volume interleave.");
    auto reject=[&](std::span<const float> invalid){
        const auto before=world.live_volume;
        try {world.set_live_volume(density,invalid);}
        catch(const std::runtime_error&){
            if(world.live_volume==before) return;
        }
        throw std::runtime_error("Invalid live volume replaced the current samples.");
    };
    reject(std::array<float,1>{.1F});
    reject(std::array<float,2>{.1F,std::numeric_limits<float>::quiet_NaN()});
    reject(std::array<float,2>{.1F,1.01F});
    world.set_live_volume(temperature,density);
    if(world.live_volume==snapshot || snapshot->samples[0]!=65535 ||
       world.live_volume->samples[0]!=0 || world.scientific_volume!=image || image->samples[0]!=0)
        throw std::runtime_error("Solver publication modified a prior snapshot or its bake.");
    world.restore_baked_volume();
    if(world.live_volume || world.scientific_volume!=image)
        throw std::runtime_error("Baked volume was not restored.");
    world.set_live_volume(density,temperature);
    check(good.substr(0,28),true);
    if(world.live_volume) throw std::runtime_error("Solver data survived level travel.");
    if(runtime.world().scientific_volume->channels!=1) throw std::runtime_error("Missing scalar-only mode.");
    auto sequence=good.substr(0,20)+std::string("\2\0\0\0\0\0\0\0\0\0\x80\x3f",12)
        +good.substr(20)+good.substr(20);
    sequence[5]='2';
    check(sequence,true);
    if(runtime.world().scientific_volume->times!=std::vector<float>{0,1} ||
       runtime.world().scientific_volume->samples.size()!=8) throw std::runtime_error("Invalid TCVOL2 samples.");
    check(sequence.substr(0,sequence.size()-1),false);
    sequence[30]=sequence[31]=0;
    check(sequence,false);
    check(good.substr(0,27),false);
    check(good+"x",false);
    auto bad=good;
    bad[8]=0;
    check(bad,false);
    bad=good;
    bad[27]=0x7f; // +infinity
    check(bad,false);
    const auto hidden=record.substr(0,record.size()-1)+"\tTRANSFER_V1\t0";
    const std::string heat="\t1\t0.1\t0.85\t0.4\t0.6\t1\t0.7\t3";
    write_scene(hidden+heat+"\n");
    check(good,true);
    const auto field=runtime.world().scientific_volume;
    if(!field || field->visible || field->transfer_layers.size()!=1 ||
       !field->transfer_layers.front().heat || field->transfer_layers.front().tint.y!=0.6F ||
       field->transfer_layers.front().opacity!=0.7F || field->transfer_layers.front().emission!=3)
        throw std::runtime_error("Hidden volume lost its transfer function.");
    check(good.substr(0,28),false);
    write_scene(hidden+heat+"\t0\n");
    check(good,false);
    write_scene(hidden+"\t0\t0\t1\t1\t1\t1\t-1\t0\n");
    check(good,false);
    std::string overflow=hidden;
    for(int i=0;i<17;++i) overflow+=heat;
    write_scene(overflow+"\n");
    check(good,false);
    const std::string actor="RENDER\tTarget\tcube\tmat\t0.1\t0.2\t0.3\t0\t0.4\t1\n";
    std::string layer=actor+"LAYER_RENDER_V1"+actor.substr(6,actor.size()-7);
    for(int col=10;col<52;++col) layer+="\t0";
    const auto heat_mask=layer+"\t28\t0\t0\t0\n";
    write_scene(heat_mask);
    check(good,false);
    write_scene(heat_mask+hidden+"\n");
    check(good,true);
    if(!runtime.world().materials_sample_volume) throw std::runtime_error("Unbound volume mask.");
    check(good.substr(0,28),false);
    write_scene(hidden+"\n"+layer+"\t27\t0\t0\t0\n");
    check(good.substr(0,28),true);
    write_scene(record+record);
    check(good,false);
    write_scene("");
    check(good,true);
    if(runtime.world().scientific_volume) throw std::runtime_error("Old scientific volume survived scene travel.");
    reject(temperature);
    std::filesystem::remove(grid);
    std::filesystem::remove(manifest);
}

void verify_shuttle_connections() {
    using namespace tc::runtime;
    for (bool broken : {false,true}) {
        Runtime runtime;
        auto& w = runtime.world();
        w.navigation_settings = {true,-9,-4,9,4,.25,.26};
        auto pier = [&](std::string name,double x, double dx) {
            auto id=w.create_entity(name);
            w.transforms[id].position={x,.6,0};
            w.colliders[id].half_extents={1.,.12,2.};
            if (dx) {
                auto& body=w.rigid_bodies[id];
                body.kinematic=true;
                body.shuttle=ShuttleMotion{{dx,0,0},1.,1.65};
            }
            return id;
        };
        const auto first=pier("Pier",-6.,0.);
        const auto outbound=pier("West",-4.,3.);
        const auto inbound=pier("East",4.,broken ? -2.9 : -3.);
        const auto last=pier("Other pier",6.,0.);
        auto goal=w.create_entity("Land");
        w.transforms[goal].position={6.,.72,0};
        auto actor=w.create_entity("Traveller");
        w.transforms[actor].position={-6.,.72,0};
        w.navigation_agents[actor].radius=.26;
        w.tick={{"walk","ai.navigate_to",{"Traveller","Land","2",".03",".2",".2","30"}}};
        runtime.begin_play();
        std::vector<EntityId> visits;
        bool waited=false;
        for (int frame=0; frame<520; ++frame) {
            runtime.tick(1.f/60);
            const auto& route=*runtime.crowd_navigation(actor);
            if (!route.support_id) throw std::runtime_error("Lost shuttle support");
            if (visits.empty() || visits.back()!=route.support_id) visits.push_back(route.support_id);
            waited |= route.waiting_for_deck;
            if (!broken && route.failed) throw std::runtime_error("Waiting for a deck is not a path failure");
            if (broken && route.arrived) throw std::runtime_error("Crossed a gap between shuttles");
        }
        const auto& status=*runtime.crowd_navigation(actor);
        if (!broken && (!waited || !status.arrived || status.carried_distance<5.99 ||
                        visits!=std::vector<EntityId>{first,outbound,inbound,last}))
            throw std::runtime_error("Missed a connection between moving decks");
    }
}

void verify_crowd_ground() {
    using namespace tc::runtime;
    Runtime runtime;
    auto& world = runtime.world();
    world.navigation_settings = {true, -6, -4, 6, 4, .25, .26};
    auto slab = [&](std::string name, double x, double top, double z, double half_x, double half_z) {
        auto id = world.create_entity(name);
        world.transforms[id].position = {x,top-.1,z};
        world.colliders[id].half_extents = {half_x,.1,half_z};
        return id;
    };
    slab("Lower", -3.5, 0, 0, 1.5, 3);
    const auto ramp = slab("Ramp", 0, .5, 1, std::hypot(2.,.5), 1);
    const double angle = std::atan(.25);
    world.transforms[ramp].rotation.z = static_cast<float>(angle * 57.29577951308232);
    world.transforms[ramp].position = {.1*std::sin(angle),.5-.1*std::cos(angle),1};
    const auto upper = slab("Upper", 3.5, 1.15, 0, 1.5, 3);
    const auto actor = world.create_entity("Climber");
    const auto target = world.create_entity("Waypoint");
    world.transforms[actor].position = {-4,.6,-1};
    world.transforms[target].position = {4,1.75,-1};
    world.navigation_agents[actor].radius = .26;
    world.tick = {{"climb","ai.navigate_to",{"Climber","Waypoint","1.8",".04",".2",".2","32",".6"}}};
    runtime.begin_play();
    bool uphill = false;
    for (int i=0; i<480; ++i) {
        runtime.tick(1.f / 60);
        auto& p = world.transforms.at(actor).position;
        auto* nav = runtime.crowd_navigation(actor);
        if (std::abs(p.x) < 1.99) {
            if (p.z < 0 || p.z > 2 || std::abs(p.y-(1.1+.25*p.x)) > .001 ||
                nav->slope_degrees < 14 || nav->slope_degrees > 15)
                throw std::runtime_error("Walker departed the ramp");
            uphill = true;
        }
    }
    if (!uphill || !runtime.crowd_navigation(actor)->arrived)
        throw std::runtime_error("No walker reached the upper landing");
    world.transforms[target].position = {-4,.6,-1};
    world.transforms[upper].position.y += .35;
    world.transforms[actor].position.y += .35;
    runtime.tick(1.f / 60);
    if (!runtime.crowd_navigation(actor)->failed)
        throw std::runtime_error("Walker ignored excessive drop");
    world.transforms[upper].position.y -= .35;
    world.transforms[actor].position.y -= .35;
    world.tick.front().arguments[6] = "8";
    runtime.tick(1.f / 60);
    if (!runtime.crowd_navigation(actor)->failed)
        throw std::runtime_error("Walker ignored its maximum slope");
    world.tick.front().arguments[6] = "32";
    world.transforms[ramp].position.x += .015;
    runtime.tick(1.f / 60);
    if (!runtime.crowd_navigation(actor)->failed)
        throw std::runtime_error("Walker crossed a gap in support");
    world.transforms[ramp].position.x -= .015;
    for (int i=0; i<480; ++i) runtime.tick(1.f / 60);
    if (!runtime.crowd_navigation(actor)->arrived)
        throw std::runtime_error("Walker failed to descend a repaired ramp");
}

void verify_stacked_crowd_routes() {
    using namespace tc::runtime;
    Runtime runtime;
    auto& world = runtime.world();
    world.navigation_settings = {true,-7,-5,7,5,.25,.2};
    const auto slab = [&](const char* name, double x, double y, double z, double hx, double hz) {
        const auto id = world.create_entity(name);
        world.transforms[id].position = {x,y-.1,z};
        world.colliders[id].half_extents = {hx,.1,hz};
        return id;
    };
    const auto lower = slab("Lower",-4,0,0,2,4);
    const auto upper = slab("Upper",-4,3,1,2,2);
    const auto actor = world.create_entity("Walker");
    const auto target = world.create_entity("Destination");
    world.transforms[actor].position = {-4,.5,1};
    world.transforms[target].position = {-4,3.5,1};
    world.navigation_agents[actor].radius = .2;
    world.tick = {{"route","ai.navigate_to",{"Walker","Destination","2.5",".04",".2",".25","36",".5"}}};
    runtime.begin_play();
    runtime.tick(1.f/60);
    const auto* state = runtime.crowd_navigation(actor);
    if (!state || state->arrived || !state->failed || state->support_id != lower)
        throw std::runtime_error("Stacked goal reached without a route between floors");

    // A U-shaped climb returns to the starting XZ on the bridge above.
    const auto ramp = slab("Ramp",1,1.5,-2,std::hypot(3.,1.5),1);
    const double angle = std::atan(.5);
    world.transforms[ramp].rotation.z = static_cast<float>(angle * 57.29577951308232);
    world.transforms[ramp].position = {1+.1*std::sin(angle),1.5-.1*std::cos(angle),-2};
    slab("Turn",5,3,0,1,3);
    slab("Return",1,3,2,3,1);
    for (auto destination : {upper, lower}) {
        world.transforms[target].position.y = destination == upper ? 3.5 : .5;
        bool crossed_ramp = false;
        const auto prior_plans=runtime.crowd_navigation(actor)->path_plans;
        for (int tick=0; tick<720; ++tick) {
            const double y = world.transforms.at(actor).position.y;
            runtime.tick(1.f/60);
            const auto& p = world.transforms.at(actor).position;
            state = runtime.crowd_navigation(actor);
            if (!state || state->failed || std::abs(y-p.y) > .03)
                throw std::runtime_error("Lost the route or jumped between floors");
            if (state->support_id == ramp && std::abs(p.y-2.) < .1) crossed_ramp = true;
            if (state->arrived) break;
        }
        if (!crossed_ramp || !state->arrived || state->support_id != destination)
            throw std::runtime_error("Did not complete a layered route via the ramp");
        if (state->path_plans!=prior_plans+1)
            throw std::runtime_error("Local corner steering discarded a valid layered route");
    }
    world.transforms[upper].position.y = 1.75;
    runtime.tick(1.f/60);
    if (!runtime.crowd_navigation(actor)->failed)
        throw std::runtime_error("Insufficient clearance under the upper floor");
}

void verify_deforming_triangle_contacts() {
    using namespace tc::runtime;
    Runtime runtime;
    auto& world=runtime.world();
    const auto surface=world.create_entity("Active");
    auto rest=std::make_shared<CookedCollisionAsset>();
    rest->vertices={{0,0,-1},{0,0,1},{2,0,-1},{2,0,1}};
    rest->triangles={{0,1,2},{2,1,3}};
    rest->bounds_min={0,0,-1};
    rest->bounds_max={2,0,1};
    auto& terrain=world.colliders[surface];
    terrain.shape=ColliderShape::triangle_mesh;
    terrain.cooked=rest;
    terrain.half_extents={1,0,1};
    const auto stable=world.create_entity("Static");
    world.colliders[stable]=terrain;
    world.transforms[stable].position.x=5;
    terrain.terrain_wave=std::make_shared<TerrainWave>(TerrainWave{.4,8.,1.,1.,0.,0.,rest});
    if (world.sample_preview_wave(surface))
        throw std::runtime_error("Invisible collision started the preview clock.");
    world.renderables[surface].mesh_asset="cube";
    world.renderables[stable].mesh_asset="cube";
    if (!world.sample_preview_wave(surface) || world.sample_preview_wave(stable) ||
        std::abs(terrain.cooked->vertices[2].y-.4)>1.e-6 || terrain.terrain_seconds!=0)
        throw std::runtime_error("Lit preview missed the initial wave.");
    const auto first_preview=terrain.cooked;
    world.advance_environment(.25);
    for (int sample=0; sample<2; ++sample) {
        if (!world.sample_preview_wave(surface) || std::abs(terrain.cooked->vertices[0].y+.4)>1.e-6 ||
            std::abs(terrain.cooked->vertices[2].y)>1.e-6 || terrain.terrain_seconds!=.25 ||
            world.colliders.at(stable).cooked!=rest || rest->vertices[0].y!=0 ||
            std::abs(first_preview->vertices[2].y-.4)>1.e-6)
            throw std::runtime_error("Lit preview accumulated displacement or changed another collider.");
    }
    runtime.begin_play();
    const auto initial=terrain.cooked;
    auto height=[&](double x,EntityId support){
        PhysicsRayHit hit;
        if (!runtime.raycast({x,2.,0},{0,-1,0},5.,hit) || hit.entity!=support)
            throw std::runtime_error("Missing terrain support.");
        return hit.point.y;
    };
    // At this position the actual triangle height differs from evaluating
    // the continuous wave. Physics must interpolate the displaced corners.
    for(int t=0;t<24;++t){
        const auto phase=t*6.283185307179586/16.;
        const auto expected=.4*(.75*std::sin(-phase)+.25*std::cos(phase));
        if(std::abs(height(.5,surface)-expected)>1.e-6 ||
           std::abs(height(5.5,stable))>1.e-6 || rest->vertices.front().y!=0)
            throw std::runtime_error("Deformed triangle raycast diverged or mutated a shared collider.");
        runtime.tick(1.f/16);
    }
    if (initial->vertices[2].y<.39999 || terrain.cooked->vertices[2].y>-.39999)
        throw std::runtime_error("Deformed terrain snapshots were overwritten.");
    runtime.begin_play();
    if (std::abs(height(.5,surface)-.1)>1.e-6)
        throw std::runtime_error("Restart did not restore the original wave phase.");
}

void verify_water_interaction() {
    using namespace tc::runtime;
    Runtime runtime;
    auto& world=runtime.world();
    world.simulation_settings.floor_enabled=false;
    // Use a single integration step so the last diagnostic samples the
    // authored pose before any acceleration or torque changes its position.
    world.simulation_settings.fixed_timestep_seconds=1./60.;
    auto mesh=std::make_shared<CookedCollisionAsset>();
    mesh->vertices={{-1,0,-1},{-1,0,1},{1,0,-1},{1,0,1}};
    mesh->triangles={{0,1,2},{2,1,3}};
    mesh->bounds_min={-1,0,-1};
    mesh->bounds_max={1,0,1};
    const auto sheet=world.create_entity("Pool");
    auto& water=world.colliders[sheet];
    water.cooked=mesh;
    water.shape=ColliderShape::triangle_mesh;
    // Near-flat surface for analytic displacement and moment comparisons.
    water.terrain_wave=std::make_shared<TerrainWave>(TerrainWave{1.e-10,3,1,1,0,0,mesh,true});
    auto fluid=std::make_shared<WaterSettings>();
    water.water=fluid;
    const auto id=world.create_entity("Probe");
    auto& body=world.rigid_bodies[id];
    auto& pose=world.transforms[id];
    auto& shape=world.colliders[id];
    body.mass=500;
    body.allow_sleep=false;
    body.linear_damping=body.angular_damping=0;
    runtime.begin_play();
    PhysicsRayHit hit;
    if(runtime.raycast({0,1,0},{0,-1,0},2,hit,0xffffffff,id,true))
        throw std::runtime_error("Water was mistaken for solid ground.");
    auto probe=[&](double x,double y) {
        pose.position={x,y,0};
        pose.rotation={};
        body.velocity={};
        body.angular_velocity={};
        runtime.tick(1.f/120);
        return runtime.water_contacts();
    };
    const auto half=probe(0,0);
    if(half.size()!=1 || std::abs(half[0].submerged-.5)>1.e-6 ||
       std::abs(half[0].displaced_m3-.5)>1.e-6 || std::abs(half[0].lift_newtons-4903.325)>.002 ||
       std::abs(half[0].center.y+.25)>1.e-6 || std::abs(body.velocity.y)>1.e-6)
        throw std::runtime_error("Half submerged box did not balance Archimedes lift.");
    if(!probe(0,1).empty() || !probe(1.6,0).empty() || !probe(0,-5).empty())
        throw std::runtime_error("Fluid reached dry air, the far bank or below the floor.");
    fluid->depth=.125;
    const auto thin=probe(0,0);
    if(thin.size()!=1 || std::abs(thin[0].displaced_m3-.125)>1.e-6)
        throw std::runtime_error("Thin water layer displaced the entire hull.");
    fluid->depth=4;
    const auto edge=probe(1,0);
    if(edge.size()!=1 || std::abs(edge[0].submerged-.25)>1.e-6 || body.angular_velocity.z>=0)
        throw std::runtime_error("Partial footprint did not generate off-centre torque: fraction "+
            std::to_string(edge.empty() ? -1. : edge[0].submerged)+", spin "+std::to_string(body.angular_velocity.z));
    shape.mask=0;
    if(!probe(0,0).empty()) throw std::runtime_error("Water ignored the collision mask.");
    shape.mask=0xffffffff;
    body.kinematic=true;
    if(!probe(0,0).empty()) throw std::runtime_error("Water moved a kinematic body.");
    body.kinematic=false;
    shape.shape=ColliderShape::sphere;
    const auto cap=probe(0,.25);
    if(cap.size()!=1 || std::abs(cap[0].displaced_m3-5.*std::acos(-1.)/192.)>1.e-6)
        throw std::runtime_error("Sphere displacement differs from the analytical cap.");
    shape.shape=ColliderShape::capsule;
    const auto capsule=probe(0,0);
    if(capsule.size()!=1 || std::abs(capsule[0].displaced_m3-5.*std::acos(-1.)/24.)>1.e-6)
        throw std::runtime_error("Capsule displacement lost an end cap.");
    shape.shape=ColliderShape::box;
    fluid->flow_x=2;
    const auto flow=probe(0,0);
    if(flow.empty() || !(body.velocity.x>0 && body.velocity.x<2) || world.water_ripples.empty())
        throw std::runtime_error("Water current did not drag the object and seed a wake.");
    runtime.begin_play();
    if(!world.water_ripples.empty() || !runtime.water_contacts().empty())
        throw std::runtime_error("Water state leaked through restart.");
    fluid->flow_x=0;
    fluid->wake_strength=0;
    body.mass=1;
    probe(0,.75);
    for(int frame=0;frame<360;++frame)runtime.tick(1.f/60);
    // A square metre waterplane displaces 1 kg at one millimetre draft.
    if(std::abs(pose.position.y-.499)>1.e-4 || std::abs(body.velocity.y)>1.e-4)
        throw std::runtime_error("Light hull did not settle at its physical draft: "+std::to_string(pose.position.y));
    body.mass=500;
    world.simulation_settings.meters_per_world_unit=.01;
    pose.scale={100,100,100};
    world.transforms.at(sheet).scale={100,100,100};
    const auto centimeters=probe(0,0);
    if(centimeters.empty() || std::abs(centimeters[0].displaced_m3-.5)>1.e-6)
        throw std::runtime_error("Water displacement depended on the scene's length unit.");
    world.transforms.at(sheet).rotation.x=15;
    try {runtime.begin_play();}
    catch(const std::runtime_error&) {return;}
    throw std::runtime_error("Water silently accepted a tipped domain.");
}

void verify_crowd_triangle_seams() {
    using namespace tc::runtime;
    Runtime runtime;
    auto& world = runtime.world();
    world.navigation_settings = {true,-3,-2,3,2,.25,.2};
    const auto surface = world.create_entity("Terrain");
    auto& collider = world.colliders[surface];
    collider.shape = ColliderShape::triangle_mesh;
    // A walker's footprint spans several facets. A narrow missing strip
    // between them must block the path even if no grid center falls in it.
    const auto strips = [](bool gap) {
        auto mesh = std::make_shared<CookedCollisionAsset>();
        mesh->bounds_min = {-2.5,-.5,-1};
        mesh->bounds_max = { 2.5, .5, 1};
        for (int i=0; i<50; ++i) {
            const double x = -2.5 + .1*i, end = x + (gap && i == 25 ? .09 : .1);
            const auto base = static_cast<std::uint32_t>(mesh->vertices.size());
            mesh->vertices.insert(mesh->vertices.end(), {{x,.2*x,-1},{x,.2*x,1},{end,.2*end,-1},{end,.2*end,1}});
            mesh->triangles.push_back({base,base+1,base+2});
            mesh->triangles.push_back({base+2,base+1,base+3});
        }
        return mesh;
    };
    collider.cooked = strips(true);
    const auto actor = world.create_entity("Walker");
    const auto target = world.create_entity("Destination");
    world.transforms[actor].position = {-2,.1,0};
    world.transforms[target].position = {2,.9,0};
    world.navigation_agents[actor].radius = .2;
    world.tick = {{"route","ai.navigate_to",{"Walker","Destination","1.5",".04",".2",".1","20",".5"}}};
    runtime.begin_play();
    runtime.tick(1.f/60);
    const auto* state = runtime.crowd_navigation(actor);
    if (!state || !state->failed)
        throw std::runtime_error("Triangle route crossed a gap between grid centers");
    world.colliders.at(surface).cooked = strips(false);
    for (int tick=0; tick<200; ++tick) {
        runtime.tick(1.f/60);
        state = runtime.crowd_navigation(actor);
        const auto& pos = world.transforms.at(actor).position;
        if (!state || state->failed || state->support_id != surface || std::abs(pos.y-.5-.2*pos.x) > 1.e-5)
            throw std::runtime_error("Walker did not stay on the cooked triangle surface");
        if (state->arrived) break;
    }
    if (!state->arrived) throw std::runtime_error("Walker did not complete the repaired triangle route");
}

void verify_parked_row() {
    using namespace tc::runtime;
    Runtime runtime;
    auto& world = runtime.world();
    world.navigation_settings = {true,-6,-5,6,5,.25,.26};
    for (int i = -2; i <= 2; ++i) {
        const auto name = "Stationary" + std::to_string(i);
        auto id = world.create_entity(name);
        world.transforms[id].position = {0,0,double(i)};
        world.navigation_agents[id].radius = .26;
        world.tick.push_back({name, "ai.navigate_to", {name,name,"1.8",".04",".2"}});
    }
    const auto walker = world.create_entity("Walker");
    const auto goal = world.create_entity("Exit");
    world.transforms[walker].position = {-4,0,0};
    world.transforms[goal].position = {4,0,0};
    world.navigation_agents[walker].radius = .26;
    world.tick.push_back({"go","ai.navigate_to",{"Walker","Exit","1.8",".04",".2"}});
    runtime.begin_play();
    for (int tick = 0; tick < 480; ++tick) runtime.tick(1.f/60);
    const auto* status = runtime.crowd_navigation(walker);
    if (!status || !status->arrived || status->path_plans != 2)
        throw std::runtime_error("Walker failed to detour around a stationary row");
}

void verify_crowd_bottleneck() {
    using namespace tc::runtime;
    // Both approaches lead into the same one-person passage. Neither
    // queue may enter on top of the opposing queue or ghost through it.
    // The last room has two destination rows. Reaching one of them too
    // early used to box the remaining walkers in between parked agents.
    for (const auto& [vertical,lanes] : {std::pair{false,1}, std::pair{true,1}, std::pair{false,2}}) {
        Runtime runtime;
        auto& world = runtime.world();
        world.navigation_settings = {true,-10,-10,10,10,.2,.3};
        const auto point = [vertical](double along, double across, double height=0.) {
            return WorldVector3{vertical ? across : along, height, vertical ? along : across};
        };
        const auto floor = world.create_entity("Ground");
        world.transforms[floor].position = {0,-.1,0};
        world.colliders[floor].half_extents = {10,.1,10};
        for (int side : {-1,1}) {
            const auto wall = world.create_entity(side<0 ? "LowerWall" : "UpperWall");
            world.transforms[wall].position = point(0,side*5.26,1.);
            const auto size = point(1.6,4.74);
            world.colliders[wall].half_extents = {float(size.x),1,float(size.z)};
            world.navigation_obstacles.insert(wall);
        }
        const int count = 4 * lanes;
        std::vector<EntityId> actors;
        for (int i=0; i<count; ++i) for (int side : {-1,1}) {
            const auto name = "Walker" + std::to_string(actors.size());
            const auto goal = "Goal" + std::to_string(actors.size());
            const auto actor = world.create_entity(name);
            const auto target = world.create_entity(goal);
            world.navigation_agents[actor].radius = .3;
            const double offset = (i%lanes - .5*(lanes-1)) * .9;
            world.transforms[actor].position = point(side*(3.+i/lanes*.88),offset);
            world.transforms[target].position = point(-side*(3.+(count-1-i)/lanes*.88),offset);
            world.tick.push_back({"move"+name,"ai.navigate_to",
                {name,goal,vertical && side<0 ? "1.1" : "1.8",".06",".22",".2","32","0"}});
            actors.push_back(actor);
        }
        runtime.begin_play();
        for (int tick=0; tick<1440; ++tick) {
            runtime.tick(1.f/60);
            std::size_t arrivals=0;
            for (auto id : actors) {
                const auto& p = world.transforms.at(id).position;
                const auto* status = runtime.crowd_navigation(id);
                if (!status || status->failed || status->support_id != floor ||
                    (std::abs(vertical ? p.z : p.x)<1.6 && std::abs(vertical ? p.x : p.z)>.22001))
                    throw std::runtime_error("Single-file passage lost a valid walking surface");
                for (auto other : actors) {
                    const auto& q = world.transforms.at(other).position;
                    if (id<other && std::hypot(p.x-q.x,p.z-q.z)<.59999)
                        throw std::runtime_error("Opposing queues lost separation");
                }
                if (status->arrived) ++arrivals;
            }
            if (arrivals == actors.size()) break;
        }
        for (auto actor : actors)
            if (!runtime.crowd_navigation(actor)->arrived)
                throw std::runtime_error("Opposing queues failed to drain");
    }
}

void verify_crossing_crowd() {
    using namespace tc::runtime;
    // Every shortest path crosses the same point at the same time.
    // A one-step collision guard alone leaves the crowd deadlocked.
    Runtime runtime;
    auto& world = runtime.world();
    world.navigation_settings = {true, -13, -9, 13, 9, 0.25, 0.32};
    constexpr int count = 64;
    std::vector<EntityId> actors;
    for (int index = 0; index < count; ++index) {
        const double angle = index * 6.283185307179586 / count;
        const double x = 7.8 * std::cos(angle), z = 7.8 * std::sin(angle);
        const auto name = "walker" + std::to_string(index);
        const auto target = "goal" + std::to_string(index);
        const auto id = world.create_entity(name);
        const auto goal = world.create_entity(target);
        world.navigation_agents[id].radius = 0.32;
        world.transforms[id].position = {x, 0, z};
        world.transforms[goal].position = {-x, 0, -z};
        world.tick.push_back({"walk" + name, "ai.navigate_to", {name, target, "1.75", "0.08", "0.3"}});
        actors.push_back(id);
    }
    runtime.begin_play();
    for (int frame = 0; frame < 1800; ++frame) {
        runtime.tick(1.0F / 60);
        int arrived = 0;
        std::array<WorldVector3, count> positions{};
        for (int i = 0; i < count; ++i) {
            const auto* status = runtime.crowd_navigation(actors[i]);
            if (!status || status->failed || status->path_plans != 1)
                throw std::runtime_error("Neighbor avoidance discarded a valid route");
            positions[i] = world.transforms.at(actors[i]).position;
            const auto& point = positions[i];
            for (int j = 0; j < i; ++j) {
                const double dx = positions[j].x - point.x, dz = positions[j].z - point.z;
                if (dx*dx + dz*dz < 0.64 * 0.64 - 1.e-8)
                    throw std::runtime_error("Crossing crowd lost separation");
            }
            if (status->arrived) ++arrived;
        }
        if (arrived == count) return;
    }
    throw std::runtime_error("Crossing crowd failed to resolve opposing traffic");
}

void verify_walking_crowds() {
    using namespace tc::runtime;
    // Both walkers use the same clip and swap places. Their graph order
    // must not determine who gets to move, or which clock advances.
    std::vector<WorldVector3> reference;
    for (const bool reverse : {false, true}) {
        Runtime runtime;
        auto& world = runtime.world();
        world.navigation_settings = {true, -5, -5, 5, 5, 0.25, 0.3};
        auto& rig = world.skeletons["body"];
        rig.id = "body";
        const Matrix4 identity{1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1};
        rig.joints = {{"root", "root", -1, identity, identity, identity}};
        rig.joint_indices["root"] = 0;
        auto& walk = world.animation_clips["walk"];
        walk.id = "walk";
        walk.skeleton_id = rig.id;
        walk.frame_rate = 1;
        walk.end_frame = 8;
        walk.reference_speed = 2.0;
        walk.pose_frames = {{identity}, {identity}};
        auto& idle = world.animation_clips["idle"];
        idle = walk;
        idle.id = "idle";
        idle.reference_speed = 0.0;
        const auto add = [&](const std::string& name, double x) {
            const auto actor = world.create_entity(name);
            world.transforms[actor].position = {x, 0, 0};
            world.navigation_agents[actor].radius = 0.3;
            const auto target = world.create_entity(name + "Goal");
            world.transforms[target].position = {-x, 0, 0};
            world.begin_play.push_back({"play", "animation.play", {"walk", "restart", name}});
            world.tick.push_back({"move", "ai.navigate_to", {name, name+"Goal", "1.5", "0.04", "0.25"}});
            return actor;
        };
        const auto left = add("L", -3);
        const auto right = add("R", 3);
        if (reverse) std::reverse(world.tick.begin(), world.tick.end());
        world.tick.push_back({"rest", "animation.play", {"idle", "continue", "L"},
                              "", 0, {{"L.navigation_arrived", "eq", 1}}});
        runtime.begin_play();
        for (int i = 0; i < 360; ++i) {
            runtime.tick(1.0F / 60);
            const auto a = world.transforms.at(left).position;
            const auto b = world.transforms.at(right).position;
            if (std::hypot(a.x-b.x, a.z-b.z) < 0.59999)
                throw std::runtime_error("Opposing paths overlapped");
            if (reverse) {
                if (std::hypot(reference[i].x-a.x, reference[i].z-a.z) > 1.e-8)
                    throw std::runtime_error("Graph order changed crowd motion");
            } else reference.push_back(a);
            if (i == 20 && std::abs(runtime.character_playback().front().playback_speed - 0.75) > 1.e-6)
                throw std::runtime_error("Crowd clip speed ignored the stride length");
        }
        for (const auto id : {left, right}) {
            const auto* status = runtime.crowd_navigation(id);
            if (!status || !status->arrived || !status->avoidance_steps ||
                status->distance_travelled <= 6 || status->path_plans != 1)
                throw std::runtime_error("Crowd walkers failed to pass and arrive");
        }
        const auto playback = runtime.character_playback();
        if (playback.front().clip != "idle" || playback.front().playback_speed != 1.0 ||
            playback.back().playback_speed != 0)
            throw std::runtime_error("Walking continued after arrival or held the idle pose");
    }

    Runtime runtime;
    auto& world = runtime.world();
    world.navigation_settings = {true, -5, -5, 5, 5, 0.25, 0.3};
    const auto actor = world.create_entity("Walker");
    const auto goal = world.create_entity("Gate");
    const auto wall = world.create_entity("Wall");
    world.transforms[actor].position = {-3, 0, 0};
    world.transforms[goal].position = {3, 0, 0};
    world.navigation_agents[actor].radius = 0.3;
    world.transforms[wall].position = {};
    world.colliders[wall].half_extents = {0.5, 1, 6};
    world.navigation_obstacles.insert(wall);
    world.tick = {{"move", "ai.navigate_to", {"Walker", "Gate", "1.5", "0.05", "0.25"}}};
    runtime.begin_play();
    for (int i = 0; i < 20; ++i) runtime.tick(1.0F / 60);
    const auto* status = runtime.crowd_navigation(actor);
    if (!status || !status->failed || status->path_plans != 1 || status->distance_travelled != 0)
        throw std::runtime_error("Unreachable route failed to stop or kept rebuilding");
    world.colliders[wall].half_extents.z = 1.25;
    for (int i = 0; i < 360; ++i) {
        runtime.tick(1.0F / 60);
        if (runtime.navigation_point_blocked(actor, world.transforms.at(actor).position))
            throw std::runtime_error("Crowd walker cut a navigation corner");
    }
    if (!status->arrived || status->failed || status->path_plans != 2 || status->distance_travelled <= 6)
        throw std::runtime_error("Walker failed to take a newly opened detour");
    world.tick.clear();
    world.destroy_entity(actor);
    runtime.tick(1.0F / 60);
    if (runtime.crowd_navigation(actor) || world.navigation_agents.contains(actor))
        throw std::runtime_error("Despawn retained a crowd route or profile");
}

void verify_independent_character_motion() {
    using namespace tc::runtime;
    for (bool reverse : {false, true}) {
        Runtime runtime;
        auto& world = runtime.world();
        const auto slow = world.create_entity("Slow");
        const auto fast = world.create_entity("Fast");
        const auto coat = world.create_entity("Coat");
        world.roles[slow] = "player";
        world.attachments[coat].parent = fast;
        auto& rig = world.skeletons["shared"];
        rig.id = "shared";
        const Matrix4 identity{1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1};
        rig.joints = {{"base", "base", -1, identity, identity, identity}};
        rig.joint_indices["base"] = 0;
        for (const auto id : {slow, fast, coat}) {
            world.transforms[id] = {};
            const std::string surface = id == coat ? "cloth" : "skin";
            world.renderables[id].skin_binding = surface;
            world.skin_bindings[surface].id = surface;
            world.skin_bindings[surface].skeleton_id = rig.id;
        }
        auto& clip = world.animation_clips["reach"];
        clip.id = "reach";
        clip.skeleton_id = rig.id;
        clip.frame_rate = 1;
        clip.end_frame = 2;
        clip.pose_frames = {{identity}, {identity}};
        clip.pose_frames[1][0][12] = 4.0;
        clip.events.push_back({1.4, "marker"});
        auto play = [&](const std::string& name, const std::string& rate) {
            world.begin_play.push_back({"start", "animation.play", {"reach", "restart", name}, "", 0, {}});
            world.begin_play.push_back({"rate", "animation.set_speed", {rate, name}, "", 0, {}});
        };
        if (reverse) play("Fast", "2");
        play("Slow", "1");
        if (!reverse) play("Fast", "2");
        runtime.begin_play();
        const auto pose = [&](EntityId id) -> const Skeleton& {
            return world.skeletons.at(world.skin_bindings.at(world.renderables.at(id).skin_binding).skeleton_id);
        };
        const auto x = [&](EntityId id) { return pose(id).joints.front().world[12]; };
        int markers = 0;
        for (int i = 0; i < 15; ++i) {
            runtime.tick(1.0F/60);
            for (const auto& channel : runtime.character_playback()) {
                if (channel.markers.empty()) continue;
                if (channel.actor_id != fast || channel.markers != std::vector<std::string>{"marker"})
                    throw std::runtime_error("Animation marker delivered to wrong actor");
                ++markers;
            }
        }
        if (markers != 1) throw std::runtime_error("Missing or repeated animation marker");
        if (std::abs(x(fast)-2.0)>1e-5 || std::abs(x(slow)-1.0)>1e-5 ||
            &pose(fast)!=&pose(coat) || &pose(fast)==&pose(slow) ||
            world.animation_clips.size()!=1 || std::abs(runtime.animation_time_seconds()-.25)>1e-5 ||
            std::count(world.events.begin(), world.events.end(), "AnimationEvent:reach:marker") != 1)
            throw std::runtime_error("Shared rig overwrote a clock, pose, marker or clothing binding");
        world.tick = {{"stop", "animation.stop", {"Fast"}, "", 0, {}}};
        runtime.tick(1.0F/60);
        if (x(slow)<=1.01 || std::abs(x(fast)-2.0)>1e-5)
            throw std::runtime_error("Stopping one actor paused another");
        world.tick.clear();
        runtime.begin_play();
        if (world.skeletons.size()!=2 || x(fast)!=0 || x(slow)!=0)
            throw std::runtime_error("Restart retained a pose or cloned another rig");
        world.destroy_entity(fast);
        runtime.tick(1.0F/60);
        if (runtime.character_playback().size()!=1 || world.skeletons.size()!=1 ||
            world.skin_bindings.size()!=2 || x(slow)<=0 || pose(coat).id!="shared")
            throw std::runtime_error("Despawn lost the surviving pose or leaked an instance");
        world.tick = {{"typo", "animation.stop", {"Absent"}, "", 0, {}}};
        runtime.tick(1.0F/60);
        const bool rejected = std::any_of(runtime.debug_trace().begin(), runtime.debug_trace().end(),
            [](const auto& line) { return line.find("animation target has no active playback") != std::string::npos; });
        if (!rejected || !runtime.character_playback().front().playing)
            throw std::runtime_error("An unknown actor silently stopped the main character");
    }
}

void verify_camera_follow_modes() {
    using namespace tc::runtime;
    const auto near = [](double value, double expected) {
        return std::abs(value - expected) < 1.0e-5;
    };
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.floor_enabled = false;
    const auto hero = world.create_entity("Hero");
    const auto view = world.create_entity("View");
    const auto wall = world.create_entity("Wall");
    world.cameras[view] = Camera{};
    world.transforms[wall].position = {0.0, 1.0, -2.0};
    world.colliders[wall].half_extents = {1.0, 1.0, 0.25};
    world.tick = {{"follow", "camera.follow",
                   {"View", "Hero", "0", "1", "-5", "1", "0", "0"}, "", 0, {}}};
    runtime.tick(1.0F / 60.0F);
    const auto& position = world.transforms.at(view).position;
    if (world.variables.at("View.camera_collision_blocked") != 1.0 ||
        world.variables.at("View.camera_collision_entity") != static_cast<double>(wall) ||
        position.z >= 0.0 || position.z <= -1.75)
        throw std::runtime_error("Legacy follow cameras must retract before hitting the wall");

    world.tick.front().arguments.push_back("fixed");
    runtime.set_camera_orbit(90.0F, 30.0F);
    runtime.tick(1.0F / 60.0F);
    if (world.variables.at("View.camera_collision_blocked") != 0.0 ||
        world.variables.at("View.camera_collision_entity") != 0.0 ||
        !near(position.x, 0.0) || !near(position.y, 1.0) || !near(position.z, -5.0))
        throw std::runtime_error("Fixed views must keep their authored offset despite walls and orbit input");

    // The wall between the lens and its focus must stop the shot without
    // moving the eye. Exercise weapon evaluation before camera evaluation.
    world.transforms[wall].position = {2.0, 1.35, -0.25};
    world.colliders[wall].half_extents = {0.125, 0.125, 0.125};
    world.rigid_bodies[hero].gravity_scale = 0.0F;
    world.tick = {
        {"move", "character.move", {"Hero", "4", "60", "30", "1", "free_3d"}, "", 0, {}},
        {"shoot", "combat.fire_penetrating_hitscan", {"Hero", "10", "10", "0", "1", "0", "1", "0.1"}, "", 0, {}},
        {"follow", "camera.follow", {"View", "Hero", "0.25", "1.65", "0.1", "1.65", "5", "0", "first_person"}, "", 0, {}},
    };
    runtime.set_camera_orbit(90.0F, 10.0F);
    runtime.set_input_axis(0.0F, 1.0F);
    runtime.set_combat_actions(true, false);
    runtime.tick(1.0F / 60.0F);
    const auto& velocity = world.rigid_bodies.at(hero).velocity;
    if (velocity.x <= 0.0 || !near(velocity.z, 0.0))
        throw std::runtime_error("Forward movement must align with the horizontal view direction after yaw");
    if (!near(position.x, 0.1) || !near(position.y, 1.65) || !near(position.z, -0.25) ||
        world.variables.at("View.camera_collision_blocked") != 0.0)
        throw std::runtime_error("A first-person camera must remain at the rotated eye offset");
    const auto& focus = world.cameras.at(view).look_at;
    const auto shot = [&](const std::string& field) {
        return world.variables.at("Hero.last_hitscan_" + field);
    };
    if (!near(shot("origin_x"), position.x) || !near(shot("origin_y"), position.y) ||
        !near(shot("origin_z"), position.z) ||
        !near(shot("direction_x"), (focus.x - position.x) / 5.0) ||
        !near(shot("direction_y"), (focus.y - position.y) / 5.0) ||
        !near(shot("direction_z"), (focus.z - position.z) / 5.0) ||
        shot("hit_entity") != static_cast<double>(wall))
        throw std::runtime_error("The shot must reach the obstruction from the camera eye along the sight line");
}

void verify_spatial_match_controls() {
    using namespace tc::runtime;
    Runtime runtime;
    auto& world = runtime.world();
    const auto player = world.create_entity("Pilot");
    const auto terminal = world.create_entity("Terminal");
    const auto goal = world.create_entity("Gate");
    world.roles[player] = "player";
    world.transforms[player].position = {};
    world.rigid_bodies[player].gravity_scale = 0;
    world.rigid_bodies[player].linear_damping = 0;
    world.rigid_bodies[player].allow_sleep = false;
    world.transforms[terminal].position = {1, 0, 0};
    world.transforms[goal].position = {-1, 0, 0};
    world.renderables[terminal].mesh_asset = "console";
    world.renderables[goal].mesh_asset = "portal";
    world.ui_widgets.resize(2);
    auto& timer = world.ui_widgets[0];
    timer.binding = "game.time";
    timer.binding_value_format = "clock";
    auto& lap = world.ui_widgets[1];
    lap.binding = "lap_time";
    lap.binding_value_format = "clock";
    world.variables[lap.binding] = 0.02;
    world.tick.push_back({"pilot", "input.move", {"Pilot", "4"}, "", 0, {}});
    world.tick.push_back({"session", "gameplay.spatial_match",
        {"Pilot", "6", "8", "2", "lose", "Space", "4", "none",
         "Terminal", "0.45", "interact", "score", "4",
         "Gate", "0.45", "touch", "exit", "0"}, "", 0, {}});
    const auto move = [&](int frames, float axis) {
        runtime.set_input_axis(axis, 0);
        for (int i = 0; i < frames; ++i) runtime.tick(1.0F / 60);
    };
    const auto check = [&](int round, int status, int score) {
        if (world.variables.at("game.round") != round || world.variables.at("game.status") != status ||
            world.variables.at("game.score") != score || world.renderables.contains(terminal) != (score == 0))
            throw std::runtime_error("Unexpected spatial match state after input");
    };
    runtime.begin_play();
    move(15, -1);
    if (world.hud_focus != player) throw std::runtime_error("The HUD locator must follow the controlled actor");
    check(1, 0, 0);  // Locked goal
    move(30, 1);
    check(1, 0, 0);  // Requires explicit interaction
    runtime.set_interaction_actions(false, true);
    move(4, 0);
    check(1, 0, 4);
    runtime.set_interaction_actions(false, false);
    move(30, -1);
    check(1, 1, 4);
    const auto finished = world.transforms.at(player).position.x;
    move(120, 1);
    check(1, 1, 4);
    if (world.transforms.at(player).position.x != finished)
        throw std::runtime_error("Terminal state did not stop player movement");
    runtime.set_jump_pressed(true);
    move(1, 0);
    check(2, 0, 0);
    if (world.transforms.at(player).position.x != 0 || world.variables.at("game.time") != 2 ||
        world.renderables.at(terminal).mesh_asset != "console")
        throw std::runtime_error("Restart did not restore the player, visuals and timer");
    move(119, 1);
    check(2, 0, 0);
    if (timer.text != "0:01" || lap.text != "0:00" || world.variables.at("game.time") <= 0 ||
        world.variables.at("game.time") >= 0.02)
        throw std::runtime_error("The timer must reserve 0:00 for expiry without changing elapsed clocks");
    if (world.transforms.at(player).position.x != 3)
        throw std::runtime_error("Player left the arena");
    move(1, 0);
    check(2, 2, 0);
    if (timer.text != "0:00") throw std::runtime_error("Countdown did not reach 0:00 on timeout");
    move(1, 0);
    check(2, 2, 0);  // Held restart must not silently start a new round
}

void verify_spatial_touch_order() {
    using namespace tc::runtime;
    for (bool manual : {false, true}) {
        Runtime runtime;
        auto& world = runtime.world();
        const auto player = world.create_entity("Scout");
        const auto first_target = world.create_entity("Beacon");
        const auto last_target = world.create_entity("Charge");
        world.roles[player] = "player";
        world.transforms[player].position = {-0.44, 0, 0};
        world.rigid_bodies[player].gravity_scale = 0;
        world.rigid_bodies[player].linear_damping = 0;
        world.transforms[first_target].position = {0, 0, 0};
        world.transforms[last_target].position = {0.75, 0, 0};
        world.renderables[first_target].mesh_asset = "beacon";
        world.renderables[last_target].mesh_asset = "charge";
        world.tick.push_back({"run", "input.move", {"Scout", "14"}, "", 0, {}});
        world.tick.push_back({"rules", "gameplay.spatial_match",
            {"Scout", "8", "8", "0", "none", "R", "1", "win",
             "Charge", "0.35", "touch", "score", "1",
             "Beacon", "0.35", manual ? "interact" : "touch", "lose", "0"}, "", 0, {}});
        runtime.begin_play();
        runtime.set_input_axis(1, 0);
        runtime.set_interaction_actions(false, true);
        runtime.tick(0.066F);  // 0.924 m move crosses a 0.7 m target completely.
        const auto x = world.transforms.at(player).position.x;
        if (manual) {
            if (x < 0.4 || world.variables.at("game.status") != 1 || world.variables.at("game.score") != 1)
                throw std::runtime_error("A manual trigger fired despite ending the frame outside");
        } else if (std::abs(x + 0.35) > 0.0001 || world.variables.at("game.status") != 2 ||
                   world.variables.at("game.score") != 0 || !world.renderables.contains(last_target)) {
            throw std::runtime_error("Touch triggers must resolve earliest contact first, even at low FPS");
        }
    }
}

void verify_spatial_exit_hints() {
    using namespace tc::runtime;
    Runtime runtime;
    auto& world = runtime.world();
    const auto player = world.create_entity("Scout");
    world.roles[player] = "player";
    world.transforms[player].position = {};
    world.rigid_bodies[player].gravity_scale = 0;
    world.rigid_bodies[player].linear_damping = 0;
    world.rigid_bodies[player].allow_sleep = false;
    const auto marker = [&](const char* name, double x) {
        const auto id = world.create_entity(name);
        world.transforms[id].position = {x, 0, 0};
        world.renderables[id].mesh_asset = "relay";
    };
    marker("Start", 0);
    marker("Objective", 1);
    marker("Bonus", 2);
    world.ui_widgets.resize(2);
    auto& status = world.ui_widgets[0];
    status.id = "game_status";
    auto& count = world.ui_widgets[1];
    count.id = "game_score";
    count.binding = "game.score";
    count.binding_prefix = "Score ";
    count.binding_suffix = " / 1";
    world.tick.push_back({"run", "input.move", {"Scout", "3"}, "", 0, {}});
    world.tick.push_back({"rules", "gameplay.spatial_match",
        {"Scout", "8", "8", "0", "none", "E", "1", "none",
         "Start", "0.35", "interact", "exit", "0",
         "Objective", "0.35", "touch", "score", "1",
         "Bonus", "0.35", "touch", "score", "1"}, "", 0, {}});
    runtime.begin_play();
    runtime.set_interaction_actions(false, true);
    runtime.tick(1.0F / 60);
    runtime.set_interaction_actions(false, false);
    runtime.tick(1.0F / 60);
    if (status.text.find("locked") == std::string::npos)
        throw std::runtime_error("An exit must stay visibly locked while the player is on it below the threshold");
    runtime.set_input_axis(1, 0);
    for (int i = 0; i < 40; ++i) runtime.tick(1.0F / 60);
    if (count.text != "Score 2 (goal 1)" || status.text.find("Goal met") == std::string::npos)
        throw std::runtime_error("Optional score and objective are ambiguous");
    runtime.set_input_axis(-1, 0);
    for (int i = 0; i < 40; ++i) runtime.tick(1.0F / 60);
    if (world.variables.at("game.status") != 0 || status.text != "Press E to exit")
        throw std::runtime_error("An unlocked manual exit must prompt, not activate");
    runtime.set_interaction_actions(false, true);
    runtime.tick(1.0F / 60);
    if (world.variables.at("game.status") != 1) throw std::runtime_error("A qualified exit did not open");
}

void verify_passive_ragdoll_contacts() {
    using namespace tc::runtime;
    Runtime runtime;
    auto& world = runtime.world();
    world.simulation_settings.gravity_meters_per_second_squared = {};
    world.simulation_settings.floor_enabled = false;
    const auto actor = world.create_entity("Falling");
    world.rigid_bodies[actor].kinematic = true;
    auto& rig = world.skeletons["fall"];
    rig.id = "fall";
    std::array<EntityId,4> bodies{};
    for (int i = 0; i < 4; ++i) {
        const auto name = "part_" + std::to_string(i);
        const auto id = bodies[i] = world.create_entity(name);
        world.transforms[id].position = {i*.01,0,0};
        auto& sphere = world.colliders[id];
        sphere.shape = ColliderShape::sphere;
        sphere.radius = .02;
        sphere.trigger = i == 1 || i == 2;
        auto& body = world.rigid_bodies[id];
        body.linear_damping = 0;
        body.velocity.x = 1;
        const Matrix4 local{1,0,0,0, 0,1,0,0, 0,0,1,0, i ? .01 : 0,0,0,1};
        rig.joint_indices[name] = rig.joints.size();
        rig.joints.push_back({name,name,i-1,local,local,local});
        PhysicalAnimationBinding binding{rig.id,name,id};
        binding.character_root = actor;
        world.physical_animation_bindings.push_back(binding);
        if (i > 0) {
            auto& joint = world.physics_joints[name];
            joint.id = name;
            joint.first = bodies[i-1];
            joint.second = id;
            joint.first_anchor = {.01,0,0};
            joint.type = PhysicsJointType::cone_twist;
        }
    }
    runtime.begin_play();
    if (!runtime.enter_ragdoll(rig.id,actor,0,0))
        throw std::runtime_error("Could not enter passive ragdoll");
    runtime.tick(1.0F/120.0F);
    const auto touched = [&](int i, int j) {
        for (const auto& c : runtime.physics_contacts())
            if ((c.first == bodies[i] && c.second == bodies[j]) ||
                (c.second == bodies[i] && c.first == bodies[j])) return true;
        return false;
    };
    if (touched(0,2) || !touched(0,3) || std::abs(world.rigid_bodies.at(bodies[0]).velocity.x-1) > 1e-5)
        throw std::runtime_error("Passive fall changed momentum or incorrectly filtered distant contacts");
    const auto separation = world.transforms.at(bodies[3]).position.x - world.transforms.at(bodies[0]).position.x;
    if (!(separation > .03 && separation < .035))
        throw std::runtime_error("Self-contact must separate without a full-depth impulse into the chain");
    world.physics_joints.at("part_1").collision_enabled = true;
    runtime.tick(1.0F/120.0F);
    if (!touched(0,1) || !touched(0,2))
        throw std::runtime_error("Explicitly enabled contacts must survive intermediate pivots");
    // A solver-driven body can cross an entire thin tread in one substep.
    // It must stay on the side it approached, even with a centre offset.
    world.physics_joints.clear();
    const auto tread = world.create_entity("Tread");
    world.transforms[tread].position = {4, 1, 0};
    world.colliders[tread].half_extents = {2, .025, 2};
    const auto ankle = bodies[3];
    world.transforms[ankle].position = {4, 1.10, 0};
    auto& capsule = world.colliders.at(ankle);
    capsule.shape = ColliderShape::capsule;
    capsule.half_height = 0;
    capsule.center_offset = {0,-.015,0};
    world.rigid_bodies.at(ankle).velocity = {0,-24,0};
    runtime.tick(1.0F/120.0F);
    if (collider_world_center(world.transforms.at(ankle),capsule).y < 1.0)
        throw std::runtime_error("Fast physical limb crossed through its support");
}

void verify_stand_up_motion() {
    using namespace tc::runtime;
    for (const auto face_up : {false, true}) {
        Runtime runtime;
        auto& world = runtime.world();
        world.simulation_settings.gravity_meters_per_second_squared = {};
        world.simulation_settings.floor_enabled = false;
        const auto owner = world.create_entity("Walker");
        const auto body = world.create_entity("Hip");
        world.transforms[owner].scale = {.01F,.01F,.01F};
        world.rigid_bodies[owner] = {};
        world.rigid_bodies[body].kinematic = true;
        world.transforms[body].position = {0, .12, 0};
        world.transforms[body].rotation.x = face_up ? -90.0F : 90.0F;
        auto& rig = world.skeletons["walker"];
        rig.id = "walker";
        const auto bone = [&](std::string name, int parent, double x, double y, double z) {
            const Matrix4 local{1,0,0,0, 0,1,0,0, 0,0,1,0, x,y,z,1};
            rig.joint_indices[name] = rig.joints.size();
            rig.joints.push_back({name,name,parent,local,local,local});
        };
        // Exercise a direct leg root and a separate branch returning from
        // the spine to an unnamed pivot at the pelvis. The pivot must not
        // slide away from the upper body during the recovery.
        const int leg_parent = face_up ? 2 : 0;
        bone(face_up ? "body" : "hips",-1,0,100,0);
        bone("torso",0,0,14,0);
        bone("pivot",1,0,-14,0);
        bone("a",leg_parent,12,0,0); bone("b",3,0,-46,1); bone("c",4,0,-46,-1);
        bone("d",leg_parent,-12,0,0); bone("e",6,0,-46,1); bone("f",7,0,-46,-1);
        bone("chest",1,0,37,0);
        bone("LeftArm",9,21,0,0); bone("LeftForeArm",10,29,0,0); bone("LeftHand",11,28,0,0);
        bone("RightArm",9,-21,0,0); bone("RightForeArm",13,-29,0,0); bone("RightHand",14,-28,0,0);
        rig.foot_lock_chains = Skeleton::LegChains{{{3,4,5},{6,7,8}}};
        for (auto id : {"stand", "recorded"}) {
            auto& clip = world.animation_clips[id];
            clip.id = id;
            clip.skeleton_id = rig.id;
            clip.end_frame = 60;
        }
        PhysicalAnimationBinding binding{"walker", rig.joints.front().id, body};
        binding.character_root = owner;
        world.physical_animation_bindings.push_back(binding);
        // No simulated spine or chest. A physical shoulder target can be
        // displaced by constraint error, but the collarbone must retain
        // its animated length through the intermediate joints.
        const auto shoulder = world.create_entity("Shoulder");
        world.rigid_bodies[shoulder].kinematic = true;
        world.transforms[shoulder].position = {.29, .10, face_up ? -.5 : .5};
        binding.joint_id = "LeftArm";
        binding.body = shoulder;
        world.physical_animation_bindings.push_back(binding);
        world.begin_play = {{"walk", "animation.play", {"stand","restart","Walker"}}};
        runtime.begin_play();
        runtime.tick(.01F);
        if (!runtime.enter_ragdoll("walker", owner, 0, 0) ||
            !runtime.recover_ragdoll(owner, "walker", .25, 1.0))
            throw std::runtime_error("Cannot enter un-authored recovery");
        const auto* state = runtime.ragdoll_diagnostic("walker", owner);
        if (!state || state->face_up != face_up || !state->procedural_get_up)
            throw std::runtime_error("Imported pelvis basis chose the wrong recovery");
        const auto& joints = rig.joints;
        for (int i = 0; i < 8; ++i) {
            runtime.tick(.03125F);
            for (int joint : {4, 5, 7, 8})
                if (joints[joint].world[13] < -0.01)
                    throw std::runtime_error("Blending a fall to standing put a leg below the floor");
            const auto& arm = joints[10].local;
            if (std::abs(std::hypot(arm[12],arm[13],arm[14]) - 21) > .01)
                throw std::runtime_error("Unbound helper joints introduced shoulder stretch");
        }
        const auto hip_y = joints[0].world[13];
        if (std::abs(joints[2].world[13] - hip_y) > .01)
            throw std::runtime_error("Leg pivot separated from the pelvis during stand-up");
        if (state->phase != RagdollPhase::getting_up || !state->movement_locked ||
            !(hip_y > 15 && hip_y < 52) || !(joints[4].world[14] > 1) ||
            !(std::abs(joints[5].world[13] - 8) < .01) ||
            !(std::abs(joints[8].world[13] - 8) < .01) ||
            (face_up ? !(joints[9].world[14] < 0) : !(joints[9].world[14] > 0)) ||
            !(joints[12].world[13] < joints[10].world[13]))
            throw std::runtime_error("Expected a low braced pose with both feet planted. Up=" +
                std::to_string(face_up) + " phase=" + std::to_string(static_cast<int>(state->phase)) +
                " hips=" + std::to_string(hip_y) + " kneeZ=" + std::to_string(joints[4].world[14]) +
                " feetY=" + std::to_string(joints[5].world[13]) + "," + std::to_string(joints[8].world[13]) +
                " chestZ=" + std::to_string(joints[9].world[14]) + " handY=" + std::to_string(joints[12].world[13]) +
                " shoulderY=" + std::to_string(joints[10].world[13]));
        for (int i = 0; i < 16; ++i) runtime.tick(.03125F);
        const auto middle = joints[0].world[13];
        if (!(middle > hip_y && middle < 90 && joints[9].world[14] > 0) ||
            !(std::abs(joints[5].world[13] - 8) < .01))
            throw std::runtime_error("Expected weight transfer over a planted foot before standing");
        for (int i = 0; i < 16; ++i) runtime.tick(.03125F);
        if (state->movement_locked || std::abs(joints[0].world[13]-100) > .01 ||
            std::abs(joints[12].world[13]-151) > .01)
            throw std::runtime_error("Recovery did not release the original idle pose");
        if (!runtime.enter_ragdoll("walker", owner, 0, 0))
            throw std::runtime_error("Cannot re-enter ragdoll");
        // The last displayed chest is twisted opposite the pelvis. An
        // authored clip exists only for the chest-facing direction.
        for (const auto index : {10,13}) {
            rig.joints[index].world[13] = joints[0].world[13];
            rig.joints[index].world[14] = face_up ? 51 : -51;
        }
        if (!runtime.recover_ragdoll(owner, "walker", .25, 1.0,
                                     face_up ? "" : "recorded", face_up ? "recorded" : "") ||
            state->face_up == face_up || state->procedural_get_up || state->selected_get_up_clip != "recorded")
            throw std::runtime_error("Recovery ignored the displayed chest orientation or its authored clip");
        for (int i = 0; i < 42; ++i) runtime.tick(.03125F);

        // Both supports travel. A raised patch under just one foot stays
        // above the platform and should not lift its opposite ankle.
        auto& capsule = world.colliders[owner];
        capsule.world_up = true;
        capsule.half_extents = {.25,.9,.25};
        capsule.center_offset = {0,.9,0};
        world.rigid_bodies[owner].kinematic = true;
        const auto deck = world.create_entity("Deck");
        const auto tread = world.create_entity("Tread");
        world.transforms[deck].position = {0,-.10,0};
        world.colliders[deck].half_extents = {1,.10,1};
        world.transforms[tread].position = {.12,.025,0};
        world.colliders[tread].half_extents = {.075,.025,.3};
        if (!runtime.enter_ragdoll("walker", owner, 0, 0) ||
            !runtime.recover_ragdoll(owner, "walker", .25, 1.0))
            throw std::runtime_error("Cannot start elevated recovery");
        for (int i=0;i<16;++i) {
            for (auto platform : {deck,tread}) {
                world.transforms[platform].position.x += .007;
                world.transforms[platform].position.y += .003;
            }
            runtime.tick(.03125F);
        }
        if (std::abs(world.transforms.at(owner).position.x - .112) > .0001 ||
            std::abs(world.transforms.at(owner).position.y - .048) > .0001 ||
            std::abs(joints[5].world[13] - 13) > .01 ||
            std::abs(joints[8].world[13] - 8) > .01)
            throw std::runtime_error("Recovery lost moving split-level contact. root " +
                std::to_string(world.transforms.at(owner).position.x) + " " +
                std::to_string(world.transforms.at(owner).position.y) + " feet " +
                std::to_string(joints[5].world[13]) + " " + std::to_string(joints[8].world[13]));
    }
}

void verify_independent_facial_animation() {
    using namespace tc::runtime;
    Runtime runtime;
    auto& world = runtime.world();
    const auto lead = world.create_entity("Lead");
    const auto second = world.create_entity("Second");
    const auto eye = world.create_entity("AttachedSkin");
    world.roles[lead] = "player";
    world.attachments[eye].parent = second;
    for (auto id : {lead, second, eye}) {
        world.transforms[id] = {};
        world.renderables[id].surface_role = "skin";
        world.renderables[id].skin_binding = "body";
    }
    world.skin_bindings["body"].id = "body";
    world.skin_bindings["body"].skeleton_id = "rig";
    const Matrix4 identity{1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1};
    auto& rig = world.skeletons["rig"];
    rig.id = "rig";
    rig.joints = {{"jaw", "jaw", -1, identity, identity, identity},
                  {"chin", "chin", 0, identity, identity, identity}};
    rig.joint_indices = {{"jaw", 0}, {"chin", 1}};
    auto& clip = world.animation_clips["gesture"];
    clip.id = "gesture";
    clip.skeleton_id = "rig";
    clip.frame_rate = 8;
    clip.end_frame = 4;
    clip.pose_frames = {{identity, identity}, {identity, identity}};
    auto& target = world.morph_targets.emplace_back();
    target.id = "open";
    target.deformer_id = "mouth";
    target.animation_keys = {{0,0}, {2,0.2}};
    world.facial_controls.push_back({"expressions","mouth","jaw_open",0,1,0,{{"open",1,"replace"}}});
    world.facial_controls.push_back({"expressions","mouth","blink_L",0,1,0,{}});
    auto& driver = world.facial_joint_drivers.emplace_back();
    driver.rig_id = "expressions";
    driver.control_id = "jaw_open";
    driver.joint_id = "jaw";
    driver.translation.y = -0.1F;
    driver.curve = "linear";
    world.begin_play = {
        {"start", "animation.play", {"gesture","restart","Second"}},
        {"lead", "animation.play", {"gesture","restart","Lead"}},
        {"speed", "animation.set_speed", {"2","Second"}},
    };
    runtime.begin_play();
    const auto& first_id = world.skin_bindings.at(world.renderables.at(lead).skin_binding).skeleton_id;
    const auto& other_id = world.skin_bindings.at(world.renderables.at(second).skin_binding).skeleton_id;
    const auto check = [](double value, double expected) {
        if (!std::isfinite(value) || std::abs(value-expected)>1.e-6)
            throw std::runtime_error("Facial pose crossed actors, expected "+std::to_string(expected)+
                                     " got "+std::to_string(value));
    };
    const auto jaw = [&](const std::string& id) { return world.skeletons.at(id).joints.at(1).world[13]; };
    std::string error;
    if (runtime.set_facial_control("expressions","jaw_open",0.7,error,"Absent"))
        throw std::runtime_error("An unknown actor wrote to the primary face");
    if (!runtime.set_facial_control("expressions","jaw_open",0.2,error) ||
        !runtime.set_facial_control("expressions","jaw_open",0.6,error,"Second") ||
        !runtime.set_facial_control("expressions","blink_L",0.5,error,"Second"))
        throw std::runtime_error(error);
    // A rejected gaze must leave the actor's existing controls untouched.
    if (runtime.look_at_facial_target("expressions",{-1,0,0},{1,0,0},{0,1,4},30,20,error,"Second"))
        throw std::runtime_error("A rig without gaze channels accepted a partial gaze");
    runtime.tick(0.0625F);
    check(jaw(first_id),-0.02);
    check(jaw(other_id),-0.06);
    check(world.facial_poses.at(other_id).joint_overrides.at(0).second[13],-0.06);
    check(world.skeletons.at(other_id).joints.at(0).local[13],0);
    check(world.morph_weight(first_id,0),0.25);
    check(world.morph_weight(other_id,0),0.7);
    check(world.renderables.at(lead).wrinkle_mouth_weight,0.2);
    check(world.renderables.at(eye).wrinkle_mouth_weight,0.6);
    check(world.facial_poses.at(other_id).controls.at(1),0.5);
    const auto camera = world.create_entity("Camera");
    world.transforms[camera] = {};
    world.cameras[camera] = {};
    world.transforms[second].position.z = 40;
    runtime.tick(0.0625F);
    check(jaw(first_id),-0.02);
    check(jaw(other_id),0);
    if (!world.facial_poses.at(other_id).joint_overrides.empty())
        throw std::runtime_error("Grounding retained a disabled facial drive");
    world.transforms[second].position.z = 0;
    runtime.tick(0.0625F);
    check(jaw(other_id),-0.06);
    runtime.begin_play();
    check(world.morph_weight(first_id,0),0);
    check(world.morph_weight(other_id,0),0);
    check(world.renderables.at(eye).wrinkle_mouth_weight,0);
    world.destroy_entity(second);
    runtime.tick(1.0F/60);
    if (world.facial_poses.size()!=1 || !world.facial_poses.contains(first_id))
        throw std::runtime_error("Retained a dead character face");
}

void verify_cached_pose_with_face_controls() {
    using namespace tc::runtime;
    Runtime runtime;
    auto& world = runtime.world();
    auto& rig = world.skeletons["puppet"];
    rig.id = "puppet";
    const Matrix4 identity{1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1};
    rig.joints = {
        {"root", "root", -1, identity, identity, identity},
        {"arm", "arm", 0, identity, identity, identity},
        {"jaw", "jaw", 0, identity, identity, identity},
        {"lip", "lip", 2, identity, identity, identity},
        {"tongue", "tongue", 2, identity, identity, identity},
    };
    rig.declared_joint_count = rig.joints.size();
    for (std::size_t i = 0; i < rig.joints.size(); ++i)
        rig.joint_indices.emplace(rig.joints[i].id, i);

    // A translated, rotated skeleton with different scale on each axis.
    const auto pose = [](double x, double y, double z) -> Matrix4 {
        return {0,0.01,0,0, -0.02,0,0,0, 0,0,0.03,0, x,y,z,1};
    };
    auto& clip = world.animation_clips["gesture"];
    clip.id = "gesture";
    clip.skeleton_id = rig.id;
    clip.frame_rate = 8.0;
    clip.end_frame = 2.0;
    clip.looping = false;
    clip.pose_frames = {
        {pose(2,3,4), pose(1.96,2.96,4.09), pose(2.02,3.05,4), pose(2.02,3.07,4), pose(2.02,3.05,4.0036)},
        {pose(3,3,4), pose(2.94,2.98,4.12), pose(3.02,3.05,4), pose(3.02,3.07,4), pose(3.02,3.05,4.0036)},
    };
    world.begin_play.push_back({"start", "animation.play", {clip.id}, "", 0, {}});
    world.oral_cavity_profiles.push_back({"face", 0.065, 0.028, 0.085, 0.0015, {"tongue"}});
    world.facial_controls.push_back({"face", "", "lift", 0.0, 1.0, 0.0, {}});
    FacialJointDriver driver;
    driver.rig_id = "face";
    driver.control_id = "lift";
    driver.joint_id = "jaw";
    driver.translation.x = 2.0F;
    world.facial_joint_drivers.push_back(driver);

    const auto expect = [](double actual, double expected) {
        if (!std::isfinite(actual) || std::abs(actual - expected) > 1.0e-9)
            throw std::runtime_error("Cached pose with facial controls: expected "
                + std::to_string(expected) + ", got " + std::to_string(actual));
    };
    runtime.begin_play();
    const auto& joints = rig.joints;
    // The oral constraint alone must leave unaffected joints animated.
    expect(joints[0].local[12], 2.0);
    expect(joints[1].world[13], 2.96);
    expect(joints[1].local[12], -4.0);
    expect(joints[4].world[14], 4.0 + 0.03 * (0.085 - 0.0015));

    world.facial_controls.front().value = 1.0;
    runtime.tick(0.0625F);
    expect(joints[1].world[12], 2.45);
    expect(joints[1].local[13], 2.5);
    expect(joints[1].local[14], 3.5);
    expect(joints[2].world[13], 3.07);
    expect(joints[3].world[13], 3.09);
    for (int i = 0; i < 16; ++i) runtime.tick(0.0625F);
    expect(joints[1].world[12], 2.94);
    expect(joints[2].local[12], 5.0);
    expect(joints[3].world[13], 3.09);
    world.facial_controls.front().value = 0.0;
    runtime.tick(0.0625F);
    expect(joints[3].world[13], 3.07);
    expect(joints[1].world[14], 4.12);
}

}  // namespace

int main() try {
    using namespace tc::runtime;
    verify_swept_motion_retains_tangent();
    verify_continuous_sensor_crossings();
    verify_surface_detail();
    verify_scientific_volume();
    verify_walking_crowds();
    verify_crowd_bottleneck();
    verify_crossing_crowd();
    verify_shuttle_connections();
    verify_crowd_ground();
    verify_stacked_crowd_routes();
    verify_deforming_triangle_contacts();
    verify_water_interaction();
    verify_crowd_triangle_seams();
    verify_parked_row();
    verify_independent_character_motion();
    verify_independent_facial_animation();
    verify_passive_ragdoll_contacts();
    verify_stand_up_motion();
    verify_camera_follow_modes();
    verify_spatial_match_controls();
    verify_spatial_touch_order();
    verify_spatial_exit_hints();
    verify_cached_pose_with_face_controls();
    SpatialNeighborhoodIndex spatial_index(0.5);
    spatial_index.rebuild({{3,{1.0e12+0.2,2.0,3.0}},{1,{1.0e12,2.0,3.0}},{2,{1.0e12+0.6,2.0,3.0}}});
    const auto nearby=spatial_index.query_radius({1.0e12,2.0,3.0},0.25);
    if(nearby!=std::vector<std::uint32_t>{1,3})return 28;
    bool invalid_cell_rejected=false;
    try{SpatialNeighborhoodIndex invalid(0.0);static_cast<void>(invalid);}catch(const std::invalid_argument&){invalid_cell_rejected=true;}
    if(!invalid_cell_rejected)return 29;
    BarnesHutMassTree mass_tree({{1,{0.0,0.0,0.0},1.0},{2,{10.0,0.0,0.0},10.0}});
    const auto tree_acceleration=mass_tree.acceleration_at(1,{0.0,0.0,0.0},1.0,0.0,0.6);
    if(std::fabs(tree_acceleration.x-0.1)>1.0e-12||tree_acceleration.y!=0.0||tree_acceleration.z!=0.0)return 30;
    const auto manifest = std::filesystem::temp_directory_path() / "tc_runtime_core_test.tcruntime";
    {
        std::ofstream stream(manifest, std::ios::binary | std::ios::trunc);
        stream << "TCRUNTIME\t1\n"
               << "ASSET\ttc.asset.cube\tmesh\tbuiltin%3Acube\tstable\n"
               << "ENTITY\tPlayer\n"
               << "TRANSFORM\tPlayer\t0\t2\t0\t0\t0\t0\t1\t1\t1\n"
               << "RENDER\tPlayer\ttc.asset.cube\tmat.blue\t0.1\t0.5\t0.9\t0.1\t0.4\t1\n"
               << "RIGID\tPlayer\t0\t0\t0\t1\t0\t1\t0\t1\t0\t0\t0\t1\t0\t1\n"
               << "COLLIDER\tPlayer\t0.5\t0.5\t0.5\t0\tsphere\t0.5\t0.5\t1\t4294967295\t0.75\t0.4\n"
               << "PROBE\tPlayer\ttc.asset.studio\t4\t3\t5\t1.25\t2\n"
               << "GRAPH\tbegin\tn1\tvariable.set\tsample.tcgraph\t4\tscore\t1\n"
               << "GRAPH\ttick\tn2\ttime.accumulate\tsample.tcgraph\t8\telapsed\n"
               << "GRAPH\ttick\tn3\tinput.move\tsample.tcgraph\t9\tPlayer\t4\n"
               << "GRAPH\ttick\tn4\tbranch.greater\tsample.tcgraph\t10\telapsed\t0.01\tReady\n"
               << "GRAPH\ttick\tread\tinput.read_axis\tsample.tcgraph\t11\tMove\n"
               << "GRAPH\ttick\tcalculate\tmovement.calculate_velocity\tsample.tcgraph\t12\t@graph:read:value\t7.5\t30\tSelf\n"
               << "GRAPH\ttick\tapply\tactor.set_velocity\tsample.tcgraph\t13\tSelf\t@graph:calculate:velocity\n";
    }

    Runtime runtime;
    std::string error;
    if (!runtime.load_manifest(manifest, error)) return 1;
    if (runtime.world().entities().size() != 1) return 2;
    if (runtime.world().assets.size() != 1) return 3;
    if (runtime.world().reflection_probes.size() != 1) return 15;
    if (runtime.world().reflection_probes.begin()->second.priority != 2) return 16;
    const auto loaded_player = runtime.world().find_entity("Player");
    if (runtime.world().colliders.at(loaded_player).shape != ColliderShape::sphere) return 38;
    if (!runtime.world().rigid_bodies.at(loaded_player).continuous_collision) return 39;
    PhysicsRayHit ray_hit;
    if (!runtime.raycast({-2.0, 2.0, 0.0}, {1.0, 0.0, 0.0}, 10.0, ray_hit) || ray_hit.entity != loaded_player) return 40;
    runtime.begin_play();
    runtime.set_input_axis(1.0F, 0.0F);
    runtime.tick(1.0F / 30.0F);
    const auto player = runtime.world().find_entity("Player");
    if (player == 0U) return 4;
    if (runtime.world().transforms[player].position.x <= 0.0F) return 5;
    if (runtime.world().variables["score"] != 1.0F) return 6;
    if (runtime.world().variables["@graph:calculate:velocity.x"] <= 0.0F) return 78;
    if (runtime.world().events.empty()) return 7;
    const auto obstacle = runtime.world().create_entity("Obstacle");
    runtime.world().transforms[obstacle].position = {0.8F, runtime.world().transforms[player].position.y, 0.0F};
    runtime.world().colliders[obstacle] = Collider{{0.5F, 0.5F, 0.5F}, false};
    runtime.tick(1.0F / 60.0F);
    if (runtime.profile().broadphase_pairs == 0) return 13;
    if (runtime.profile().collision_contacts == 0) return 14;
    if (runtime.profile().physics_collision_ms <= 0.0 || runtime.profile().physics_integration_ms < 0.0) return 76;
    if (runtime.physics_contacts().empty() || runtime.physics_contacts().front().penetration <= 0.0) return 41;

    const auto locomotion_manifest = std::filesystem::temp_directory_path() / "tc_runtime_locomotion_test.tcruntime";
    {
        std::ofstream stream(locomotion_manifest, std::ios::binary | std::ios::trunc);
        stream << "TCRUNTIME\t1\n"
               << "ENTITY\tHero\nTRANSFORM\tHero\t0\t0.2\t0\t0\t0\t0\t1\t1\t1\n"
               << "RIGID\tHero\t0\t0\t0\t80\t0\t1\t0\t0.08\t0.05\t1\t0\t1\n"
               << "COLLIDER\tHero\t0.45\t0.9\t0.45\t0\tcapsule\t0.45\t0.9\t4\t4294967295\t0.5\t0\n"
               << "ENTITY\tGround\nTRANSFORM\tGround\t0\t-0.5\t0\t0\t0\t0\t1\t1\t1\n"
               << "COLLIDER\tGround\t12\t0.5\t12\t0\tbox\t0.5\t0.5\t1\t4294967295\t0.8\t0\n"
               << "ENTITY\tPlayerCamera\nTRANSFORM\tPlayerCamera\t0\t4\t-14\t0\t0\t0\t1\t1\t1\n"
               << "CAMERA\tPlayerCamera\t58\t0.05\t5000\t1\t0\t1\t0\n"
               << "SKELETON\tsk\t1\n"
               << "JOINT\tsk\troot\t\troot\t1\t0\t0\t0\t0\t1\t0\t0\t0\t0\t1\t0\t0\t0\t0\t1\n"
               << "ANIMATION\tidle\tidle\tsk\t1\t25\t24\t1\n"
               << "ANIMATION\tforward\tforward\tsk\t1\t25\t24\t1\n"
               << "ANIMATION\tforward_right\tforward_right\tsk\t1\t25\t24\t1\n"
               << "ANIMATION\tright\tright\tsk\t1\t25\t24\t1\n"
               << "ANIMATION\tbackward_right\tbackward_right\tsk\t1\t25\t24\t1\n"
               << "ANIMATION\tbackward\tbackward\tsk\t1\t25\t24\t1\n"
               << "ANIMATION\tbackward_left\tbackward_left\tsk\t1\t25\t24\t1\n"
               << "ANIMATION\tleft\tleft\tsk\t1\t25\t24\t1\n"
               << "ANIMATION\tforward_left\tforward_left\tsk\t1\t25\t24\t1\n"
               << "ANIMATION\trun\trun\tsk\t1\t17\t24\t1\n"
               << "ANIMATION\tjump_clip\tjump_clip\tsk\t1\t25\t24\t1\n"
               << "ANIMATION\tland\tland\tsk\t1\t13\t24\t0\n"
               << "GRAPH\ttick\tmove\tcharacter.move\tlocomotion.tcgraph\t1\tHero\t5.5\t30\t38\t0.35\tfree_3d\n"
               << "GRAPH\ttick\tjump\tcharacter.jump\tlocomotion.tcgraph\t2\tHero\t6.5\t0.1\t0.12\n"
               << "GRAPH\ttick\tanimate\tanimation.locomotion\tlocomotion.tcgraph\t3\tHero\tidle\tforward\tforward_right\tright\tbackward_right\tbackward\tbackward_left\tleft\tforward_left\trun\tjump_clip\tland\t0.15\t3.4\t0.16\n"
               << "GRAPH\ttick\tfollow\tcamera.follow\tlocomotion.tcgraph\t4\tPlayerCamera\tHero\t0\t3.2\t-7.5\t1\t0\t14\n"
               << "SIMULATION\teveryday\t1\t1\t0\t-9.80665\t0\t0.008333333333333333\t8\t10000\t1\t1\t293.15\t0.001\t1\t1\t0.6\t12\n";
    }
    Runtime locomotion;
    if (!locomotion.load_manifest(locomotion_manifest, error)) return 82;
    locomotion.begin_play();
    locomotion.tick(1.0F / 60.0F);  // Establish grounded contact before accepting a jump.
    locomotion.set_input_axis(1.0F, 0.0F);
    locomotion.tick(1.0F / 60.0F);
    if (locomotion.active_animation_id() != "right") return 87;
    if (locomotion.previous_animation_id().empty() || locomotion.animation_blend_alpha() >= 1.0) return 88;
    locomotion.set_jump_pressed(true);
    locomotion.tick(1.0F / 60.0F);
    const auto hero = locomotion.world().find_entity("Hero");
    const auto player_camera = locomotion.world().find_entity("PlayerCamera");
    if (locomotion.world().rigid_bodies.at(hero).velocity.x <= 0.0) return 83;
    if (locomotion.world().rigid_bodies.at(hero).velocity.y <= 0.0) return 84;
    if (locomotion.world().transforms.at(player_camera).position.z <= -14.0) return 85;
    if (locomotion.world().events.empty() || locomotion.world().events.back() != "CharacterJump:Hero") return 86;

    const auto joint_manifest = std::filesystem::temp_directory_path() / "tc_runtime_joint_test.tcruntime";
    {
        std::ofstream stream(joint_manifest, std::ios::binary | std::ios::trunc);
        stream << "TCRUNTIME\t1\n"
               << "ENTITY\tAnchor\nTRANSFORM\tAnchor\t0\t3\t0\t0\t0\t0\t1\t1\t1\n"
               << "RIGID\tAnchor\t0\t0\t0\t1\t0\t0\n"
               << "ENTITY\tWeight\nTRANSFORM\tWeight\t0\t1\t0\t0\t0\t0\t1\t1\t1\n"
               << "RIGID\tWeight\t0\t0\t0\t1\t0\t1\n"
               << "PHYSICSJOINT\thanger\tdistance\tAnchor\tWeight\t0\t0\t0\t0\t0\t0\t0\t1\t0\t2\t2\t1\t0.2\t0\t0\t0\t0\t1\t0\t0\t1\n"
               << "SIMULATION\teveryday\t1\t1\t0\t-9.80665\t0\t0.008333333333333333\t8\t10000\t1\t0\t293.15\t0.001\t1\t1\t0.6\t16\n";
    }
    Runtime joint_runtime;
    if (!joint_runtime.load_manifest(joint_manifest, error)) return 42;
    if (joint_runtime.world().physics_joints.size() != 1U) return 43;
    for (int frame = 0; frame < 120; ++frame) joint_runtime.tick(1.0F / 60.0F);
    if (joint_runtime.profile().physics_joint_ms <= 0.0) return 77;
    const auto anchor_id = joint_runtime.world().find_entity("Anchor");
    const auto weight_id = joint_runtime.world().find_entity("Weight");
    const auto separation = joint_runtime.world().transforms.at(anchor_id).position.y - joint_runtime.world().transforms.at(weight_id).position.y;
    if (std::fabs(separation - 2.0) > 0.02) return 44;
    if (joint_runtime.physics_joint_diagnostics().size() != 1U || joint_runtime.physics_joint_diagnostics().front().joint_id != "hanger") return 45;
    joint_runtime.world().physics_joints.at("hanger").break_force = 1.0;
    joint_runtime.world().transforms.at(weight_id).position.y = -10.0;
    joint_runtime.tick(1.0F / 60.0F);
    if (!joint_runtime.world().physics_joints.at("hanger").broken) return 46;
    if (joint_runtime.physics_joint_diagnostics().empty() || !joint_runtime.physics_joint_diagnostics().front().broken) return 47;
    const auto joint_save = std::filesystem::temp_directory_path() / "tc_runtime_joint_test.tcsave";
    joint_runtime.world().transforms.at(weight_id).rotation = {12.0F, 23.0F, 34.0F};
    joint_runtime.world().rigid_bodies.at(weight_id).velocity = {4.0, 5.0, 6.0};
    if (!joint_runtime.save(joint_save, error)) return 48;
    joint_runtime.world().transforms.at(weight_id).rotation = {};
    joint_runtime.world().rigid_bodies.at(weight_id).velocity = {};
    joint_runtime.world().physics_joints.at("hanger").broken = false;
    if (!joint_runtime.load_save(joint_save, error)) return 49;
    if (joint_runtime.world().transforms.at(weight_id).rotation.y != 23.0F) return 50;
    if (joint_runtime.world().rigid_bodies.at(weight_id).velocity.z != 6.0) return 51;
    if (!joint_runtime.world().physics_joints.at("hanger").broken) return 52;

    const auto local_anchor_manifest = std::filesystem::temp_directory_path() / "tc_runtime_local_anchor_test.tcruntime";
    {
        std::ofstream stream(local_anchor_manifest, std::ios::binary | std::ios::trunc);
        stream << "TCRUNTIME\t1\n"
               << "ENTITY\tRotated\nTRANSFORM\tRotated\t0\t0\t0\t0\t0\t90\t1\t1\t1\nRIGID\tRotated\t0\t0\t0\t1\t0\t0\n"
               << "ENTITY\tFollower\nTRANSFORM\tFollower\t0\t1\t0\t0\t0\t90\t1\t1\t1\nRIGID\tFollower\t0\t0\t0\t1\t0\t1\n"
               << "PHYSICSJOINT\tlocal_anchor\tball\tRotated\tFollower\t1\t0\t0\t0\t0\t0\t1\t0\t0\t0\t0\t1\t0.1\t0\t0\t0\t0\t0\t0\t0\t1\n"
               << "SIMULATION\teveryday\t1\t1\t0\t0\t0\t0.008333333333333333\t8\t10000\t1\t0\t293.15\t0.001\t1\t1\t0.6\t12\n";
    }
    Runtime local_anchor_runtime;
    if (!local_anchor_runtime.load_manifest(local_anchor_manifest, error)) return 53;
    local_anchor_runtime.tick(1.0F / 60.0F);
    const auto follower_id = local_anchor_runtime.world().find_entity("Follower");
    if (std::fabs(local_anchor_runtime.world().transforms.at(follower_id).position.x) > 1.0e-6 ||
        std::fabs(local_anchor_runtime.world().transforms.at(follower_id).position.y - 1.0) > 1.0e-6) return 54;

    Runtime stress_runtime;
    stress_runtime.world().simulation_settings.floor_enabled = false;
    stress_runtime.world().simulation_settings.gravity_meters_per_second_squared = {};
    stress_runtime.world().simulation_settings.maximum_substeps = 1;
    stress_runtime.world().simulation_settings.joint_solver_iterations = 8;
    EntityId previous_body = 0U;
    for (int index = 0; index <= 1000; ++index) {
        std::ostringstream body_name;
        body_name << "StressBody::" << std::setw(4) << std::setfill('0') << index;
        const EntityId body_id = stress_runtime.world().create_entity(body_name.str());
        stress_runtime.world().transforms[body_id].position = {static_cast<double>(index), 2.0, 0.0};
        RigidBody body;
        body.dynamic = index != 0;
        stress_runtime.world().rigid_bodies[body_id] = body;
        if (index > 0) {
            std::ostringstream joint_name;
            joint_name << "StressJoint::" << std::setw(4) << std::setfill('0') << index;
            PhysicsJoint joint;
            joint.id = joint_name.str();
            joint.type = PhysicsJointType::ball;
            joint.first = previous_body;
            joint.second = body_id;
            joint.first_anchor = {0.5, 0.0, 0.0};
            joint.second_anchor = {-0.5, 0.0, 0.0};
            joint.rest_distance = 0.0;
            stress_runtime.world().physics_joints[joint.id] = joint;
        }
        previous_body = body_id;
    }
    stress_runtime.tick(1.0F / 120.0F);
    if (stress_runtime.physics_joint_diagnostics().size() != 1000U) return 55;
    if (stress_runtime.profile().physics_joint_iterations != 5) return 79;
    if (!std::isfinite(stress_runtime.profile().maximum_joint_position_error) ||
        stress_runtime.profile().maximum_joint_position_error > 0.1) return 81;
    for (const auto& diagnostic : stress_runtime.physics_joint_diagnostics()) {
        if (!std::isfinite(diagnostic.position_error) || diagnostic.position_error > 0.1) return 80;
    }
    if (stress_runtime.physics_joint_diagnostics().front().joint_id != "StressJoint::0001" ||
        stress_runtime.physics_joint_diagnostics().back().joint_id != "StressJoint::1000") return 56;

    Runtime oriented_collision;
    oriented_collision.world().simulation_settings.floor_enabled = false;
    oriented_collision.world().simulation_settings.gravity_meters_per_second_squared = {};
    const auto box_a = oriented_collision.world().create_entity("OrientedA");
    const auto box_b = oriented_collision.world().create_entity("OrientedB");
    oriented_collision.world().transforms[box_a].rotation.z = 45.0F;
    oriented_collision.world().transforms[box_b].position = {0.0, 0.2, 0.0};
    oriented_collision.world().transforms[box_b].rotation.z = -45.0F;
    oriented_collision.world().rigid_bodies[box_a].dynamic = false;
    oriented_collision.world().rigid_bodies[box_b] = RigidBody{};
    oriented_collision.world().colliders[box_a].half_extents = {1.0, 0.1, 0.1};
    oriented_collision.world().colliders[box_b].half_extents = {1.0, 0.1, 0.1};
    oriented_collision.tick(1.0F / 120.0F);
    if (oriented_collision.physics_contacts().empty()) return 57;

    // A center inside an off-axis floor slab has no closest-point
    // direction. Use the nearest face, keeping lateral position intact.
    for (const auto shape : {ColliderShape::sphere, ColliderShape::capsule}) {
        Runtime contact;
        auto& world = contact.world();
        world.simulation_settings.floor_enabled = false;
        world.simulation_settings.gravity_meters_per_second_squared = {};
        const auto ground = world.create_entity("Slab");
        world.transforms[ground].position = {3,-.5,0};
        world.colliders[ground].half_extents = {6,.5,2};
        const auto joint = world.create_entity("Inside");
        world.transforms[joint].position = {0,-.06,0};
        world.rigid_bodies[joint] = RigidBody{};
        auto& collision = world.colliders[joint];
        collision.shape = shape;
        collision.radius = .04;
        collision.half_height = shape == ColliderShape::capsule ? .08 : 0;
        contact.tick(1.0F / 60.0F);
        const auto& center = world.transforms.at(joint).position;
        if (std::abs(center.x) > .0001 || center.y < collision.half_height - .001)
            throw std::runtime_error("Embedded collision must clear the nearest supporting face");
    }

    Runtime capsule_collision;
    capsule_collision.world().simulation_settings.floor_enabled = false;
    capsule_collision.world().simulation_settings.gravity_meters_per_second_squared = {};
    const auto capsule_a = capsule_collision.world().create_entity("CapsuleA");
    const auto capsule_b = capsule_collision.world().create_entity("CapsuleB");
    capsule_collision.world().transforms[capsule_a].rotation.z = 90.0F;
    capsule_collision.world().transforms[capsule_b].position = {0.0, 0.8, 0.0};
    capsule_collision.world().transforms[capsule_b].rotation.z = 90.0F;
    capsule_collision.world().rigid_bodies[capsule_a].dynamic = false;
    capsule_collision.world().rigid_bodies[capsule_b] = RigidBody{};
    Collider capsule;
    capsule.shape = ColliderShape::capsule;
    capsule.radius = 0.5;
    capsule.half_height = 1.0;
    capsule.half_extents = {0.5, 1.5, 0.5};
    capsule_collision.world().colliders[capsule_a] = capsule;
    capsule_collision.world().colliders[capsule_b] = capsule;
    capsule_collision.tick(1.0F / 120.0F);
    if (capsule_collision.physics_contacts().empty()) return 58;

    Runtime capsule_box_collision;
    capsule_box_collision.world().simulation_settings.floor_enabled = false;
    capsule_box_collision.world().simulation_settings.gravity_meters_per_second_squared = {};
    const auto capsule_body = capsule_box_collision.world().create_entity("CapsuleBody");
    const auto box_body = capsule_box_collision.world().create_entity("BoxBody");
    capsule_box_collision.world().transforms[capsule_body].position = {0.0, 0.6, 0.0};
    capsule_box_collision.world().transforms[capsule_body].rotation.z = 35.0F;
    capsule_box_collision.world().transforms[box_body].rotation.y = 20.0F;
    capsule_box_collision.world().rigid_bodies[capsule_body] = RigidBody{};
    capsule_box_collision.world().rigid_bodies[box_body].dynamic = false;
    capsule_box_collision.world().colliders[capsule_body] = capsule;
    capsule_box_collision.world().colliders[box_body].half_extents = {0.75, 0.25, 0.75};
    capsule_box_collision.tick(1.0F / 120.0F);
    if (capsule_box_collision.physics_contacts().empty()) return 78;

    Runtime ccd_runtime;
    ccd_runtime.world().simulation_settings.floor_enabled = false;
    ccd_runtime.world().simulation_settings.gravity_meters_per_second_squared = {};
    ccd_runtime.world().simulation_settings.maximum_substeps = 1;
    const auto projectile = ccd_runtime.world().create_entity("Projectile");
    const auto wall = ccd_runtime.world().create_entity("Wall");
    ccd_runtime.world().transforms[projectile].position = {-10.0, 0.0, 0.0};
    ccd_runtime.world().rigid_bodies[projectile] = RigidBody{};
    ccd_runtime.world().rigid_bodies[projectile].velocity = {2400.0, 0.0, 0.0};
    ccd_runtime.world().rigid_bodies[projectile].continuous_collision = true;
    ccd_runtime.world().colliders[projectile].shape = ColliderShape::sphere;
    ccd_runtime.world().colliders[projectile].radius = 0.25;
    ccd_runtime.world().colliders[projectile].half_extents = {0.25, 0.25, 0.25};
    ccd_runtime.world().rigid_bodies[wall].dynamic = false;
    ccd_runtime.world().colliders[wall].half_extents = {0.1, 2.0, 2.0};
    ccd_runtime.tick(1.0F / 120.0F);
    if (ccd_runtime.physics_contacts().empty() || ccd_runtime.world().transforms.at(projectile).position.x >= 0.0) return 59;

    Runtime cooked_collision;
    cooked_collision.world().simulation_settings.floor_enabled = false;
    cooked_collision.world().simulation_settings.gravity_meters_per_second_squared = {};
    const auto cooked_surface = cooked_collision.world().create_entity("CookedSurface");
    const auto cooked_sphere = cooked_collision.world().create_entity("CookedSphere");
    cooked_collision.world().transforms[cooked_sphere].position = {0.0, 0.2, 0.0};
    cooked_collision.world().rigid_bodies[cooked_surface].dynamic = false;
    cooked_collision.world().rigid_bodies[cooked_sphere] = RigidBody{};
    cooked_collision.world().colliders[cooked_sphere].shape = ColliderShape::sphere;
    cooked_collision.world().colliders[cooked_sphere].radius = 0.5;
    auto cooked_asset = std::make_shared<CookedCollisionAsset>();
    cooked_asset->shape = ColliderShape::triangle_mesh;
    cooked_asset->bounds_min = {-1.0, 0.0, -1.0}; cooked_asset->bounds_max = {1.0, 0.0, 1.0};
    cooked_asset->vertices = {{-1.0,0.0,-1.0},{1.0,0.0,-1.0},{1.0,0.0,1.0},{-1.0,0.0,1.0}};
    cooked_asset->triangles = {{{0,1,2}},{{0,2,3}}};
    cooked_collision.world().colliders[cooked_surface].shape = ColliderShape::triangle_mesh;
    cooked_collision.world().colliders[cooked_surface].half_extents = {1.0, 0.01, 1.0};
    cooked_collision.world().colliders[cooked_surface].cooked = cooked_asset;
    cooked_collision.tick(1.0F / 120.0F);
    if (cooked_collision.physics_contacts().empty()) return 60;

    Runtime physical_animation;
    physical_animation.world().simulation_settings.floor_enabled = false;
    physical_animation.world().simulation_settings.gravity_meters_per_second_squared = {};
    const auto muscle_body = physical_animation.world().create_entity("MuscleBody");
    physical_animation.world().rigid_bodies[muscle_body] = RigidBody{};
    Skeleton muscle_skeleton;
    muscle_skeleton.id = "MuscleSkeleton";
    SkeletonJoint muscle_joint;
    muscle_joint.id = "Hip"; muscle_joint.rest_local = Matrix4{1,0,0,0,0,1,0,0,0,0,1,0,2,0,0,1};
    muscle_joint.local = muscle_joint.rest_local; muscle_joint.world = muscle_joint.rest_local;
    muscle_skeleton.joint_indices["Hip"] = 0; muscle_skeleton.joints.push_back(muscle_joint);
    physical_animation.world().skeletons[muscle_skeleton.id] = muscle_skeleton;
    physical_animation.world().physical_animation_bindings.push_back({"MuscleSkeleton", "Hip", muscle_body, 1.0, 0.5, 10000.0, 1.0, 1.0});
    physical_animation.tick(1.0F / 60.0F);
    if (physical_animation.world().rigid_bodies.at(muscle_body).velocity.x <= 0.0) return 61;
    if (physical_animation.world().skeletons.at("MuscleSkeleton").joints[0].world[12] <= 0.0) return 62;
    if (stable_asset_id("mesh", R"(C:\Project\Hero.fbx)") != stable_asset_id("MESH", "c:/project/hero.fbx")) return 11;
    if (stable_asset_id("mesh", "hero.fbx") == stable_asset_id("material", "hero.fbx")) return 12;

    const auto save = std::filesystem::temp_directory_path() / "tc_runtime_core_test.tcsave";
    if (!runtime.save(save, error)) return 8;
    runtime.world().variables["score"] = 0.0F;
    if (!runtime.load_save(save, error)) return 9;
    if (std::fabs(runtime.world().variables["score"] - 1.0F) >= 0.001F) return 10;

    const auto orbital_manifest = std::filesystem::temp_directory_path() / "tc_runtime_orbital_test.tcruntime";
    {
        std::ofstream stream(orbital_manifest, std::ios::binary | std::ios::trunc);
        stream << "TCRUNTIME\t1\n"
               << "SIMULATION\tastronomical\t1000000000\t1\t0\t0\t0\t0.001\t64\t1000000\t1000000\t0\n"
               << "ENTITY\tSun\nTRANSFORM\tSun\t0\t0\t0\t0\t0\t0\t1\t1\t1\n"
               << "RIGID\tSun\t0\t0\t0\t1.98847e30\t0\t0\n"
               << "ENTITY\tEarth\nTRANSFORM\tEarth\t149.59787070000001\t0\t0\t0\t0\t0\t1\t1\t1\n"
               << "RIGID\tEarth\t0\t0\t2.978e-5\t5.9722e24\t0\t1\n";
    }
    Runtime orbital;
    if (!orbital.load_manifest(orbital_manifest, error)) return 17;
    const auto earth = orbital.world().find_entity("Earth");
    if (std::fabs(orbital.world().transforms.at(earth).position.x - 149.59787070000001) > 1.0e-13) return 18;
    orbital.tick(1.0F / 60.0F);
    if (orbital.world().rigid_bodies.at(earth).velocity.x >= -1.0e-15) return 19;

    const auto microscopic_manifest = std::filesystem::temp_directory_path() / "tc_runtime_microscopic_test.tcruntime";
    {
        std::ofstream stream(microscopic_manifest, std::ios::binary | std::ios::trunc);
        stream << "TCRUNTIME\t1\nSIMULATION\tmicroscopic\t1e-9\t1\t0\t0\t0\t1e-6\t1\t10000\t1e-12\t0\t300\t0.001\t1\t7\n"
               << "ENTITY\tA\nTRANSFORM\tA\t-1\t0\t0\t0\t0\t0\t1\t1\t1\nRIGID\tA\t0\t0\t0\t1e-18\t0\t1\nPARTICLE\tA\t1e-10\t1e-24\t0\t1e-9\t1000\t0.001\t2000\t0\t0\n"
               << "ENTITY\tB\nTRANSFORM\tB\t1\t0\t0\t0\t0\t0\t1\t1\t1\nRIGID\tB\t0\t0\t0\t1e-18\t0\t1\nPARTICLE\tB\t1e-10\t1e-24\t0\t1e-9\t1000\t0.001\t2000\t0\t0\n";
    }
    Runtime microscopic;
    if (!microscopic.load_manifest(microscopic_manifest, error)) return 20;
    microscopic.tick(1.0e-6F);
    if (!(microscopic.world().rigid_bodies.at(microscopic.world().find_entity("A")).velocity.x < 0.0 &&
          microscopic.world().rigid_bodies.at(microscopic.world().find_entity("B")).velocity.x > 0.0)) return 21;

    const auto molecular_manifest = std::filesystem::temp_directory_path() / "tc_runtime_molecular_test.tcruntime";
    {
        std::ofstream stream(molecular_manifest, std::ios::binary | std::ios::trunc);
        stream << "TCRUNTIME\t1\nSIMULATION\tmolecular\t1e-9\t1\t0\t0\t0\t1e-6\t1\t10000\t1e-12\t0\t0\t0.001\t1\t9\n"
               << "ENTITY\tA\nTRANSFORM\tA\t0\t0\t0\t0\t0\t0\t1\t1\t1\nRIGID\tA\t0\t0\t0\t1e-18\t0\t1\nPARTICLE\tA\t1e-10\t0\t1e-21\t1e-9\t1000\t0.001\t2000\t0\t0\n"
               << "ENTITY\tB\nTRANSFORM\tB\t0.8\t0\t0\t0\t0\t0\t1\t1\t1\nRIGID\tB\t0\t0\t0\t1e-18\t0\t1\nPARTICLE\tB\t1e-10\t0\t1e-21\t1e-9\t1000\t0.001\t2000\t0\t0\n";
    }
    Runtime molecular;
    if (!molecular.load_manifest(molecular_manifest, error)) return 22;
    molecular.tick(1.0e-6F);
    if (!(molecular.world().rigid_bodies.at(molecular.world().find_entity("A")).velocity.x < 0.0 &&
          molecular.world().rigid_bodies.at(molecular.world().find_entity("B")).velocity.x > 0.0)) return 23;

    const auto thermal_manifest = std::filesystem::temp_directory_path() / "tc_runtime_thermal_test.tcruntime";
    {
        std::ofstream stream(thermal_manifest, std::ios::binary | std::ios::trunc);
        stream << "TCRUNTIME\t1\nSIMULATION\tmicroscopic\t1e-9\t1\t0\t0\t0\t1e-6\t1\t10000\t1e-12\t0\t300\t0.001\t1\t42\n"
               << "ENTITY\tP\nTRANSFORM\tP\t0\t0\t0\t0\t0\t0\t1\t1\t1\nRIGID\tP\t0\t0\t0\t1e-18\t0\t1\nPARTICLE\tP\t1e-9\t0\t0\t1e-9\t1000\t0.001\t2000\t1\t0\n";
    }
    Runtime thermal_first,thermal_second;
    if(!thermal_first.load_manifest(thermal_manifest,error)||!thermal_second.load_manifest(thermal_manifest,error))return 24;
    thermal_first.tick(1.0e-6F);thermal_second.tick(1.0e-6F);
    const auto first_position=thermal_first.world().transforms.at(thermal_first.world().find_entity("P")).position;
    const auto second_position=thermal_second.world().transforms.at(thermal_second.world().find_entity("P")).position;
    if(first_position.x==0.0||first_position.x!=second_position.x||first_position.y!=second_position.y||first_position.z!=second_position.z)return 25;

    const auto fluid_manifest = std::filesystem::temp_directory_path() / "tc_runtime_fluid_test.tcruntime";
    {
        std::ofstream stream(fluid_manifest, std::ios::binary | std::ios::trunc);
        stream << "TCRUNTIME\t1\nSIMULATION\tfluid\t1\t1\t0\t0\t0\t0.001\t1\t10000\t0.01\t0\t0\t0.001\t1\t3\n"
               << "ENTITY\tA\nTRANSFORM\tA\t-0.5\t0\t0\t0\t0\t0\t1\t1\t1\nRIGID\tA\t0\t0\t0\t1\t0\t1\nPARTICLE\tA\t1\t0\t0\t1\t0.01\t0.001\t10\t0\t0\n"
               << "ENTITY\tB\nTRANSFORM\tB\t0.5\t0\t0\t0\t0\t0\t1\t1\t1\nRIGID\tB\t0\t0\t0\t1\t0\t1\nPARTICLE\tB\t1\t0\t0\t1\t0.01\t0.001\t10\t0\t0\n";
    }
    Runtime fluid;
    if(!fluid.load_manifest(fluid_manifest,error))return 26;fluid.tick(0.001F);
    const double fluid_a=fluid.world().rigid_bodies.at(fluid.world().find_entity("A")).velocity.x;
    const double fluid_b=fluid.world().rigid_bodies.at(fluid.world().find_entity("B")).velocity.x;
    if(!std::isfinite(fluid_a)||!std::isfinite(fluid_b)||!(fluid_a<0.0&&fluid_b>0.0))return 27;
    const auto animation_manifest=std::filesystem::temp_directory_path()/"tc_runtime_animation_test.tcruntime";
    const auto inverse_bind_file=std::filesystem::temp_directory_path()/"ib.f32";
    {std::ofstream stream(inverse_bind_file,std::ios::binary|std::ios::trunc);const float identity_values[32]={1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1,1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1};stream.write(reinterpret_cast<const char*>(identity_values),sizeof(identity_values));}
    {
        std::ofstream stream(animation_manifest,std::ios::binary|std::ios::trunc);
        stream<<"TCRUNTIME\t1\nASSET\tib\trig_blob\tib.f32\th\nASSET\trp\trig_blob\trp.f32\th\nASSET\tio\trig_blob\tio.u32\th\nASSET\tji\trig_blob\tji.u32\th\nASSET\twt\trig_blob\twt.f32\th\nSKELETON\trig\t2\n"
              <<"JOINT\trig\troot\t\tRoot\t1\t0\t0\t0\t0\t1\t0\t0\t0\t0\t1\t0\t0\t0\t0\t1\n"
              <<"JOINT\trig\thip\troot\tHip\t1\t0\t0\t0\t0\t1\t0\t0\t0\t0\t1\t0\t0\t1\t0\t1\n"
              <<"ANIMATION\twalk\tWalk\trig\t1\t25\t24\t1\n"
              <<"ANIMCURVE\twalk\thip\ttranslateY\t1\t0\t2\t1\t1\tauto\t25\t13\tauto\n"
              <<"SKIN\tskin\tmesh\trig\tlinear_blend_skinning\t1\t1\t2\troot\thip\tib\trp\tio\tji\twt\n"
              <<"GRAPH\tbegin\tplay_walk\tanimation.play\ttest.tcgraph\t1\twalk\trestart\n"
              <<"GRAPH\ttick\thalf_speed\tanimation.set_speed\ttest.tcgraph\t2\t0.5\n";
    }
    Runtime animated;if(!animated.load_manifest(animation_manifest,error))return 31;animated.begin_play();
    if(animated.world().skin_bindings.at("skin").weights_asset!="wt")return 35;
    if(animated.world().skeletons.at("rig").joints.at(1).world[13]!=1.0)return 32;
    animated.tick(0.5F);
    if(std::fabs(animated.world().skeletons.at("rig").joints.at(1).world[13]-4.0)>1.0e-12)return 33;
    animated.tick(0.5F);
    if(std::fabs(animated.world().skeletons.at("rig").joints.at(1).world[13]-7.0)>1.0e-12)return 34;
    std::vector<Matrix4> skin_palette;if(!build_skin_matrix_palette(animated.world(),"skin",skin_palette,error)||skin_palette.size()!=2U)return 36;
    if(std::fabs(skin_palette[1][13]-7.0)>1.0e-12)return 37;
    std::filesystem::remove(manifest);
    std::filesystem::remove(locomotion_manifest);
    std::filesystem::remove(save);
    std::filesystem::remove(orbital_manifest);
    std::filesystem::remove(microscopic_manifest);std::filesystem::remove(molecular_manifest);
    std::filesystem::remove(thermal_manifest);std::filesystem::remove(fluid_manifest);
    std::filesystem::remove(animation_manifest);
    std::filesystem::remove(inverse_bind_file);
    return 0;
} catch (const std::exception& error) {
    std::cerr << "Runtime check failed: " << error.what() << '\n';
    return 1;
}
