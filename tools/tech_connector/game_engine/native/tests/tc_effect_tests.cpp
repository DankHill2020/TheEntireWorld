#include "tc_runtime_core.h"
#include <cassert>
#include <cmath>
#include <stdexcept>

using namespace tc::runtime;

static FxRuntime system_with_burst(bool loop) {
    FxRuntime fx;
    fx.load({"FX_SYSTEM","demo",std::string(64,'a'),"1","0","123"});
    fx.load({"FX_EMITTER","point","10","0","1","0.4","0.4","0","0","0.1","0.1",
             "0","0","0","0","0","0","0","0","0","0","1","0","0","0","1",loop?"1":"0","0","0","0"});
    fx.load({"FX_BURST","0.25","5"});
    fx.load({"FX_COLOR","0","1","0.5","0","1"});
    fx.load({"FX_COLOR","1","1","0","0","0"});
    fx.load({"FX_DRAW","sprite","0","1","1"});
    fx.load({"FX_DRAW","light","1","1","2"});
    return fx;
}

int main() {
    World world;
    {
        World moving;
        auto forming=system_with_burst(false);
        const auto id=moving.create_entity("Body");
        moving.transforms[id]={};
        moving.renderables[id].mesh_asset="target";
        moving.assets["target"].source="body.obj";
        forming.load({"FX_BIND","demo","Body","","1","1","1","1","Body","0.1","0.9"});
        forming.validate(moving);
        forming.restart(moving);
        forming.advance(moving,.25);
        const auto seed=moving.fx_particles.at(0).form_seed;
        assert(seed!=moving.fx_particles.at(2).form_seed && seed==moving.fx_particles.at(1).form_seed);
        assert(moving.fx_particles.at(0).form_weight==0 && moving.fx_particles.at(0).form_target==id);
        forming.advance(moving,.2);
        assert(moving.fx_particles.at(0).form_seed==seed && moving.fx_particles.at(0).form_weight==.5F);
        forming.advance(moving,.18);
        assert(moving.fx_particles.at(0).form_weight==1.F);
        moving.assets["target"].source="invalid";
        bool caught=false;
        try { forming.validate(moving); } catch(const std::runtime_error&) { caught=true; }
        assert(caught);
    }
    auto fx=system_with_burst(false);
    fx.validate(world);
    fx.restart(world);
    for (int i=0;i<100;++i) {
        FxEvent event;
        event.id=std::to_string(i);
        event.point.x=i;
        assert(fx.trigger(world,"demo",event,{1,1,1},.42,.18));
    }
    fx.advance(world,.2);
    assert(world.fx_traces.size()==100 && world.fx_particles.empty());
    fx.advance(world,.05);
    assert(world.fx_stats.spawned==500 && world.fx_particles.size()==1000);
    for (int i=0;i<100;++i) {
        const auto& p=world.fx_particles.at(i*10);
        assert(p.position.x==i && p.renderer==FxRenderer::sprite);
        assert(world.fx_particles.at(i*10+1).renderer==FxRenderer::light);
    }
    fx.advance(world,.2);
    assert(world.fx_particles.front().opacity==.5);
    fx.advance(world,.21);
    assert(world.fx_stats.active==0 && world.fx_particles.empty());
    // An expired pool must be reusable without changing the configured limit.
    for (int i=0;i<4097;++i) assert(fx.trigger(world,"demo",{},{1,1,1},.42,.18)==(i<4096));
    fx.advance(world,.25);
    assert(world.fx_stats.active==4096 && world.fx_stats.rejected==1);
    assert(world.fx_stats.live==20480 && world.fx_stats.render_overflow==8192);
    fx.restart(world);
    assert(world.fx_stats.active==0 && world.fx_particles.empty() && world.fx_traces.empty());

    auto chained=system_with_burst(false);
    chained.load({"FX_EMITTER","point","30","0","0","0.4","0.4","0","0","0.1","0.1",
                  "0","0","0","0","0","0","0","0","0","0","1","0","0","0","1","0","0","0","0"});
    chained.load({"FX_COLOR","0","1","0","1","1"});
    chained.load({"FX_DRAW","sprite","0","1","1"});
    chained.load({"FX_DEATH","0","1","3","0.25"});
    chained.validate(world);
    chained.restart(world);
    assert(chained.trigger(world,"demo",{},{1,1,1},1,.18));
    chained.advance(world,.25);
    chained.advance(world,.41);
    assert(world.fx_stats.spawned==20 && world.fx_stats.live==15 && world.fx_particles.size()==15);
    chained.advance(world,.41);
    assert(world.fx_stats.spawned==20 && world.fx_stats.live==0);
    chained.load({"FX_DEATH","1","0","1","0"});
    bool cyclic=false;
    try { chained.validate(world); } catch(const std::runtime_error&) { cyclic=true; }
    assert(cyclic);
    const auto parent=world.create_entity("Actor");
    const auto socket=world.create_entity("Socket");
    world.attachments[socket].parent=parent;
    fx=system_with_burst(true);
    fx.load({"FX_BIND","demo","Actor","Socket","1","1","1","1"});
    fx.validate(world);
    fx.restart(world);
    fx.advance(world,.25);
    world.transforms.at(socket).position.x=4.25;
    fx.advance(world,.01);
    assert(world.fx_particles.size()==10 && world.fx_particles[0].position.x==4.25);
    for (int i=0;i<100;++i) fx.advance(world,.01);
    assert(world.fx_stats.spawned==10 && world.fx_stats.live==5);
    // Thirty minutes of fixed steps. This stresses looping simulation and
    // allocation reuse independently of the time needed to render each frame.
    const auto capacity=world.fx_stats.bytes;
    for (int tick=0; tick<108000; ++tick) {
        fx.advance(world,1./60.);
        assert(world.fx_stats.bytes==capacity && world.fx_stats.live<=5);
        assert(world.fx_traces.empty() && world.fx_stats.dropped==0);
    }
    assert(world.fx_stats.spawned==9010 && world.fx_stats.live==5);
    bool rejected=false;
    world.tick.push_back({"bad","presentation.event_fx",{"Hit:","","missing","Actor","1","1","1","1","1"}});
    try { fx.validate(world); } catch(const std::runtime_error&) { rejected=true; }
    assert(rejected);
}
