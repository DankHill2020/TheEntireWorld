#include "tc_runtime_core.h"

#include <charconv>
#include <chrono>
#include <numbers>
#include <stdexcept>

namespace tc::runtime {
namespace {

using V = WorldVector3;
V sum(V a, V b) { return {a.x+b.x, a.y+b.y, a.z+b.z}; }
V product(V a, V b) { return {a.x*b.x, a.y*b.y, a.z*b.z}; }
V mul(V a, double f) { return {a.x*f,a.y*f,a.z*f}; }
V cross(V a, V b) { return {a.y*b.z-a.z*b.y, a.z*b.x-a.x*b.z, a.x*b.y-a.y*b.x}; }
V unit(V v) {
    const double length = std::sqrt(v.x*v.x+v.y*v.y+v.z*v.z);
    return length > 1.e-12 ? mul(v, 1./length) : V{0,1,0};
}

double random01(std::uint64_t& state) {
    state = state * 6364136223846793005ULL + 1442695040888963407ULL;
    return double(state >> 11) * 0x1p-53;
}

V direction(const std::string& shape, V axis, double angle, std::uint64_t& state) {
    const double phi = 2. * std::numbers::pi * random01(state);
    double y = 2.*random01(state)-1.;
    if (shape == "cone") y = std::lerp(std::cos(angle*std::numbers::pi/180.), 1., random01(state));
    if (shape == "hemisphere") y = std::abs(y);
    if (shape == "disc" || shape == "ring") y = 0.;
    const double r = std::sqrt(std::max(0.,1.-y*y));
    const V up = unit(axis);
    const V side = unit(cross(up, std::abs(up.z)<.99 ? V{0,0,1} : V{1,0,0}));
    return sum(mul(up,y),sum(mul(side,r*std::cos(phi)),mul(cross(side,up),r*std::sin(phi))));
}

void check(bool ok, const std::string& item) {
    if (!ok) throw std::runtime_error("Invalid native effect " + item);
}

template<class T> T number(const std::string& field) {
    T value{};
    auto last = field.data()+field.size();
    auto result = std::from_chars(field.data(), last, value);
    check(result.ec == std::errc{} && result.ptr == last && std::isfinite(double(value)),field);
    return value;
}

V origin(const World& world, const std::string& actor, const std::string& socket) {
    const auto id = world.find_entity(actor);
    check(world.transforms.contains(id), "owner "+actor);
    const auto& transform = world.transforms.at(id);
    if (socket.empty()) return transform.position;
    if (world.renderables.contains(id)) {
        const auto& skin = world.renderables.at(id).skin_binding;
        if (world.skin_bindings.contains(skin)) {
            const auto& rig = world.skeletons.at(world.skin_bindings.at(skin).skeleton_id);
            for (const auto& joint : rig.joints) if (joint.name==socket || joint.id==socket) {
                return world.ground_world_point(id,{joint.world[12],joint.world[13],joint.world[14]});
            }
        }
    }
    // Named attachment entities are valid sockets only within the owner's hierarchy.
    const auto anchor = world.find_entity(socket);
    auto current = anchor;
    for (std::size_t i=0; i<world.attachments.size() && world.attachments.contains(current); ++i) {
        current = world.attachments.at(current).parent;
        if (current==id) return world.transforms.at(anchor).position;
    }
    throw std::runtime_error("Unresolved effect socket "+socket+" on "+actor);
}

} // namespace

void FxRuntime::load(const std::vector<std::string>& row) {
    const auto& type = row.at(0);
    auto count = [&](std::size_t n) { check(row.size()==n, type+" arity"); };
    auto real = [&](std::size_t i) { return number<double>(row.at(i)); };
    auto vec = [&](std::size_t i) { return V{real(i),real(i+1),real(i+2)}; };
    auto flag = [&](std::size_t i) {
        check(row.at(i)=="1" || row.at(i)=="0",type+" flag");
        return row[i]=="1";
    };
    if (type=="FX_SYSTEM") {
        count(6);
        check(!row[1].empty() && row[2].size()==64 && real(3)>=1.e-4 &&
              ids_.emplace(row[1],systems_.size()).second, type+" identity or duration");
        systems_.push_back({row[1],row[2],real(3),flag(4),number<std::uint64_t>(row[5]),{}});
        return;
    }
    if (type=="FX_BIND") {
        check(row.size()==8 || row.size()==11,type+" arity");
        check(ids_.contains(row[1]) && real(7)>0.,type+" reference");
        Binding binding{row[2],row[3],vec(4),real(7),ids_.at(row[1]),{}};
        if (row.size()==11) {
            binding.form_target=row[8];
            binding.form_start=real(9);
            binding.form_finish=real(10);
            check(!binding.form_target.empty() && binding.form_start>=0. &&
                  binding.form_finish<=1. && binding.form_finish>binding.form_start,type+" formation");
        }
        bindings_.push_back(std::move(binding));
        return;
    }
    check(!systems_.empty(), type+" requires a system");
    auto& rows = systems_.back().emitters;
    if (type=="FX_EMITTER") {
        count(30);
        auto& e = rows.emplace_back();
        e.shape=row[1]; e.capacity=number<unsigned>(row[2]); e.rate=real(3); e.local=flag(4);
        e.lifetime_min=real(5); e.lifetime_max=real(6); e.speed_min=real(7); e.speed_max=real(8);
        e.size_min=real(9); e.size_max=real(10);
        e.center=vec(11); e.extent=vec(14); e.velocity=vec(17);
        e.axis=vec(20); e.angle=real(23); e.speed=real(24);
        e.duration=real(25); e.loop=flag(26);
        e.spin_low=real(27); e.spin_high=real(28); e.thickness=real(29);
        check(e.duration>=1.e-4,type+" duration");
        check(e.shape=="cone" || e.shape=="box" || e.shape=="point" || e.shape=="sphere" ||
              e.shape=="hemisphere" || e.shape=="shell" || e.shape=="disc" || e.shape=="line" || e.shape=="beam" || e.shape=="ring", "shape "+e.shape);
        check(e.capacity && e.rate>=0 && e.rate<=1.e8 && e.lifetime_min>0 &&
              e.lifetime_max>=e.lifetime_min && e.size_min>=0 && e.size_max>=e.size_min &&
              e.spin_high>=e.spin_low && e.speed_max>=e.speed_min,type+" range");
        return;
    }
    check(!rows.empty(), type+" requires an emitter");
    auto& e=rows.back();
    if (type=="FX_DEATH") {
        count(5);
        const auto source=number<std::size_t>(row[1]);
        const auto target=number<std::size_t>(row[2]);
        const auto amount=number<unsigned>(row[3]);
        check(source<rows.size() && target<rows.size() && amount>0, type+" link");
        rows[source].on_death.push_back({target,amount,real(4)});
    } else if (type=="FX_FORCE") {
        count(10);
        static const std::unordered_map<std::string,ForceKind> kinds{
            {"gravity",ForceKind::gravity},{"drag",ForceKind::drag},{"point_attractor",ForceKind::attraction},
            {"vortex",ForceKind::vortex},{"orbit",ForceKind::orbit},{"curl_noise",ForceKind::noise}};
        check(kinds.contains(row[1]) && (row[1]!="drag" || real(2)>=0), type+" kind or strength");
        e.forces.push_back({kinds.at(row[1]),real(2),real(3),vec(4),unit(vec(7))});
    } else if (type=="FX_LINE") {
        count(8);
        e.start=vec(1); e.end=vec(4); e.jitter=real(7);
    } else if (type=="FX_BURST") {
        count(3);
        check(real(1)>=0 && real(1)<=e.duration,type+" time");
        e.bursts.push_back({real(1),number<unsigned>(row[2])});
    } else if (type=="FX_COLOR") {
        count(6);
        check(real(1)>=0 && real(1)<=1 && (e.colors.empty() || e.colors.back().time<real(1)),type+" order");
        e.colors.push_back({real(1),vec(2),real(5)});
    } else if (type=="FX_SIZE") {
        count(3);
        check(real(1)>=0 && real(1)<=1 && (e.sizes.empty() || e.sizes.back()[0]<real(1)),type+" order");
        e.sizes.push_back({real(1),real(2)});
    } else if (type=="FX_DRAW") {
        count(5);
        static const std::unordered_map<std::string,FxRenderer> modes{
            {"sprite",FxRenderer::sprite},{"streak",FxRenderer::streak},{"light",FxRenderer::light},
            {"beam",FxRenderer::beam},{"flash",FxRenderer::flash},{"vignette",FxRenderer::vignette}};
        check(modes.contains(row[1]) && real(4)>0, type+" mode or size");
        e.draws.push_back({modes.at(row[1]),flag(2),flag(3),real(4)});
    } else throw std::runtime_error("Unknown effect instruction "+type);
}

void FxRuntime::validate(const World& world) const {
    for (const auto& system : systems_) {
        check(!system.emitters.empty(),"empty system "+system.name);
        std::vector<std::size_t> incoming(system.emitters.size(),0), ready;
        for (const auto& e : system.emitters)
            for (const auto& link : e.on_death) ++incoming[link.target];
        for (std::size_t i=0; i<system.emitters.size(); ++i) {
            const auto& e=system.emitters[i];
            check(!e.colors.empty() && !e.draws.empty() && (incoming[i] || e.rate>0. || !e.bursts.empty()),
                  "empty emitter "+system.name);
            if (!incoming[i]) ready.push_back(i);
        }
        for (std::size_t i=0; i<ready.size(); ++i) {
            for (const auto& link : system.emitters[ready[i]].on_death)
                if (!--incoming[link.target]) ready.push_back(link.target);
        }
        check(ready.size()==system.emitters.size(), "cyclic event graph "+system.name);
    }
    for (const auto& b : bindings_) {
        (void)origin(world,b.owner,b.socket);
        if (b.form_target.empty()) continue;
        const auto id=world.find_entity(b.form_target);
        check(world.transforms.contains(id) && world.renderables.contains(id),"formation target "+b.form_target);
        const auto& material=world.renderables.at(id);
        const auto mesh=world.assets.find(material.mesh_asset);
        check(mesh!=world.assets.end() && mesh->second.source.extension()==".obj",
              "formation requires an imported static or skinned OBJ on "+b.form_target);
        bool spatial=false;
        for(const auto& emitter:systems_.at(b.system).emitters) for(const auto& draw:emitter.draws)
            spatial |= draw.mode!=FxRenderer::flash && draw.mode!=FxRenderer::vignette;
        check(spatial,"formation needs a world-space renderer");
    }
    for (const auto* graph : {&world.begin_play,&world.tick}) for (const auto& node : *graph) {
        if (node.operation=="presentation.event_fx") {
            const auto& args=node.arguments;
            check(args.size()>=9 && !args[0].empty() && knows(args[2]), "asset or binding on "+node.node_id);
        }
        if (node.operation=="event.impact") check(node.arguments.size()==12, "impact arguments on "+node.node_id);
    }
}

void FxRuntime::restart(World& world) {
    world.fx_stats={};
    world.fx_stats.systems=systems_.size();
    world.fx_particles.clear();
    world.fx_traces.clear();
    tick_=sequence_=0;
    instances_.clear();
    available_.clear();
    particles_.clear();
    for (std::size_t i=0; i<bindings_.size(); ++i) {
        const auto& b=bindings_[i];
        start(world,b.system,i,{"Attached",b.owner,b.socket,"","",origin(world,b.owner,b.socket)},b.tint,0,b.size);
    }
}

bool FxRuntime::trigger(World& world,const std::string& key,FxEvent event,V tint,double duration,double size) {
    if (!ids_.contains(key)) throw std::runtime_error("Missing native effect "+key);
    return start(world,ids_.at(key),bindings_.size(),std::move(event),tint,duration,size/.18);
}

bool FxRuntime::start(World& world,std::size_t system,std::size_t binding,FxEvent event,V tint,double duration,double size) {
    const auto& program=systems_[system];
    const auto token=++sequence_;
    const auto seed=program.seed ^ (token * 0x9e3779b97f4a7c15ULL);
    // Keep diagnostics for one frame, including accepted instances awaiting a delayed burst.
    if (tick_ && !world.fx_traces.empty() && world.fx_traces.back().tick<tick_) world.fx_traces.clear();
    auto& trace=world.fx_traces.emplace_back(std::move(event),program.name,"accepted",token,tick_,seed);
    std::size_t slot=instances_.size();
    if (available_.empty()) {
        if (instances_.size()>=4096) {
            ++world.fx_stats.rejected;
            trace.result="instance_capacity";
            return false;
        }
        instances_.emplace_back();
    } else {
        slot=available_.back();
        available_.pop_back();
    }
    auto& v=instances_[slot];
    const bool attached=binding<bindings_.size();
    v.system=system; v.binding=binding; v.token=token; v.seed=seed;
    v.origin=trace.event.point; v.tint=tint; v.size=size;
    v.form_target=attached && !bindings_[binding].form_target.empty()
        ? world.find_entity(bindings_[binding].form_target) : 0;
    v.time=0; v.started=false; v.retired=false; v.attached=attached;
    const bool loops=std::any_of(program.emitters.begin(),program.emitters.end(),
                                 [](const auto& emitter){return emitter.loop;});
    v.looping=loops && attached;
    v.duration=0;
    for (const auto& emitter : program.emitters)
        v.duration=std::max(v.duration,emitter.loop && !attached && duration>0 ? duration : emitter.duration);
    v.states.assign(program.emitters.size(),State{});
    ++world.fx_stats.accepted;
    return true;
}

void FxRuntime::advance(World& world, double seconds) {
    if (systems_.empty()) return;
    const auto start_time=std::chrono::steady_clock::now();
    auto& stats=world.fx_stats;
    stats.active=0;
    world.fx_particles.clear();
    if (!world.fx_traces.empty() && world.fx_traces.back().tick<tick_) world.fx_traces.clear();
    auto trace_for=[&](const Instance& v) -> FxTrace* {
        if (world.fx_traces.empty()) return nullptr;
        const auto index=v.token-world.fx_traces.front().instance;
        return index<world.fx_traces.size() ? &world.fx_traces[index] : nullptr;
    };
    const double dt=std::max(0.,seconds);
    if (instances_.size()==available_.size() && particles_.empty()) {
        // Idle frames never scan the high-water mark left by an earlier explosion.
        stats.live=0;
        stats.simulation_ms=0;
        ++tick_;
        return;
    }
    std::erase_if(particles_,[&](Particle& particle) {
        auto& instance=instances_[particle.slot];
        const auto& e=systems_[instance.system].emitters[particle.emitter];
        particle.age+=dt;
        if (particle.age>=particle.lifetime) {
            --instance.states[particle.emitter].live;
            for (const auto& link : e.on_death) {
                auto& target=instance.states[link.target];
                const auto& child=systems_[instance.system].emitters[link.target];
                const auto limit=std::min<std::size_t>(maximum_fx_particles,child.capacity);
                const auto n=std::min<std::size_t>(link.count,limit-target.queued);
                stats.dropped+=link.count-n;
                if (!n) continue;
                target.queued+=n;
                target.children.push_back({e.local ? particle.point : sum(particle.point,mul(instance.origin,-1.)),
                                           mul(particle.velocity,link.inherit_velocity),n});
            }
            return true;
        }
        // Preserve force order. Drag followed by acceleration is different from
        // acceleration followed by drag, especially at a low simulation rate.
        particle.rotation+=dt*particle.spin;
        const V position=e.local ? particle.point : sum(particle.point,mul(instance.origin,-1.));
        for (const auto& force : e.forces) {
            V delta{};
            const double gain=force.strength*dt;
            switch (force.kind) {
            case ForceKind::drag:
                particle.velocity=mul(particle.velocity,std::exp(-gain));
                continue;
            case ForceKind::gravity:
                delta=mul(force.center,dt);
                break;
            case ForceKind::attraction:
                delta=mul(unit(sum(force.center,mul(position,-1.))),gain);
                break;
            case ForceKind::vortex:
            case ForceKind::orbit: {
                const auto tangent=cross(force.axis,sum(position,mul(force.center,-1.)));
                delta=mul(force.kind==ForceKind::vortex ? unit(tangent) : tangent,gain);
                break;
            }
            case ForceKind::noise: {
                const auto point=mul(position,force.frequency);
                delta=mul({std::sin(point.y+instance.time),std::sin(point.z+2.1+instance.time),
                           std::sin(point.x+4.2+instance.time)},gain);
                break;
            }
            }
            particle.velocity=sum(particle.velocity,delta);
        }
        particle.point=sum(particle.point,mul(particle.velocity,dt));
        return false;
    });
    for (std::size_t slot=0; slot<instances_.size(); ++slot) {
        auto& v=instances_[slot];
        if (v.retired) continue;
        const auto& system=systems_[v.system];
        if (v.attached) {
            const auto& binding=bindings_[v.binding];
            const auto owner=world.find_entity(binding.owner);
            if (!owner) {
                v.attached=false;
                v.looping=false;
                v.time=v.duration;
            } else if (!world.entity_active(owner)) continue;
            else v.origin=origin(world,binding.owner,binding.socket);
        }
        const double previous=v.time;
        v.time=v.looping ? previous+dt : std::min(previous+dt, v.duration);
        bool alive=v.looping;
        for (std::size_t index=0; index<system.emitters.size(); ++index) {
            const auto& e=system.emitters[index];
            auto& state=v.states[index];
            std::uint64_t wanted=0;
            const double end=e.loop ? v.time : std::min(v.time,e.duration);
            if (end>previous || !v.started) {
                const double total=state.remainder+std::max(0.,end-previous)*e.rate;
                wanted=static_cast<std::uint64_t>(total);
                state.remainder=total-double(wanted);
                for (const auto& burst : e.bursts) {
                    auto through=[&](double time) -> std::uint64_t {
                        if (time+1.e-9<burst.time) return 0;
                        if (!e.loop) return 1;
                        return 1+static_cast<std::uint64_t>(std::floor((time+1.e-9-burst.time)/e.duration));
                    };
                    wanted+=burst.count*(through(end)-(v.started ? through(previous) : 0));
                }
            }
            wanted+=state.queued;
            const auto count=std::min<std::size_t>({std::size_t(wanted),e.capacity-state.live,
                                                    maximum_fx_particles-particles_.size()});
            stats.dropped+=wanted-count;
            stats.spawned+=count;
            if (auto* trace=trace_for(v)) {
                trace->spawned+=count;
                trace->dropped+=wanted-count;
                if (count<wanted) trace->result="particle_capacity";
            }
            V previous_tip=e.start;
            std::size_t child_index=0;
            for (std::size_t n=0; n<count; ++n) {
                const auto dir=direction(e.shape,e.axis,e.angle,v.seed);
                V offset{};
                if (e.shape=="box") {
                    offset={2*random01(v.seed)-1,2*random01(v.seed)-1,2*random01(v.seed)-1};
                } else if (e.shape=="shell") offset=dir;
                else if (e.shape=="sphere" || e.shape=="disc" || e.shape=="hemisphere")
                    offset=mul(dir,std::cbrt(random01(v.seed)));
                auto point=sum(e.center,product(offset,e.extent));
                V segment{};
                if (e.shape=="ring") {
                    point=sum(e.center,mul(dir,e.extent.x+e.thickness*(2.*random01(v.seed)-1.)));
                } else if (e.shape=="line" || e.shape=="beam") {
                    const double fraction=e.shape=="line" ? random01(v.seed) : double(n+1)/double(count);
                    auto tip=sum(mul(e.start,1.-fraction),mul(e.end,fraction));
                    if (fraction<1.) tip=sum(tip,mul(dir,e.jitter*random01(v.seed)));
                    if (e.shape=="beam") {
                        point=mul(sum(previous_tip,tip),.5);
                        segment=sum(tip,mul(previous_tip,-1.));
                        previous_tip=tip;
                    } else point=tip;
                }
                V inherited{};
                if (n<state.queued) {
                    auto& child=state.children.at(child_index);
                    point=child.point;
                    inherited=child.velocity;
                    if (!--child.count) ++child_index;
                }
                if (!e.local) point=sum(point,v.origin);
                const auto speed=std::lerp(e.speed_min,e.speed_max,random01(v.seed));
                // Shape launch and the authored random velocity are independent.
                const auto scatter=e.shape=="cone" && speed>0. && e.speed!=0.
                    ? direction("sphere",{0,1,0},0,v.seed) : dir;
                const auto width=v.size*std::lerp(e.size_min,e.size_max,random01(v.seed));
                const auto lifetime=std::lerp(e.lifetime_min,e.lifetime_max,random01(v.seed));
                double spin=0,rotation=0;
                if (e.spin_low!=0 || e.spin_high!=0) {
                    rotation=random01(v.seed)*2*std::numbers::pi;
                    spin=std::lerp(e.spin_low,e.spin_high,random01(v.seed));
                }
                const auto velocity=sum(sum(e.velocity,inherited),sum(mul(dir,e.speed),mul(scatter,speed)));
                particles_.push_back({slot,index,point,velocity,width,0.,lifetime,rotation,spin,segment,
                                      static_cast<std::uint32_t>(v.seed>>32)});
            }
            state.children.clear();
            state.queued=0;
            state.live+=count;
            if (!alive) {
                alive=state.live!=0 || (v.time<v.duration && (e.loop || (v.time<e.duration &&
                    (e.rate>0 || std::any_of(e.bursts.begin(), e.bursts.end(), [&](auto b){return b.time>v.time;})))));
            }
        }
        v.started=true;
        if (alive) ++stats.active;
        else {
            v.retired=true;
            available_.push_back(slot);
        }
    }
    for (const auto& particle : particles_) {
        const auto& v=instances_[particle.slot];
        const auto& e=systems_[v.system].emitters[particle.emitter];
        const double t=particle.age/particle.lifetime;
        auto color=e.colors.front().color;
        double alpha=e.colors.front().alpha;
        for (std::size_t i=1; i<e.colors.size(); ++i) {
            const auto& end=e.colors[i];
            const auto& begin=e.colors[i-1];
            const double f=std::clamp((t-begin.time)/(end.time-begin.time),0.,1.);
            color=sum(mul(begin.color,1.-f),mul(end.color,f));
            alpha=std::lerp(begin.alpha,end.alpha,f);
            if (t<=end.time) break;
        }
        double scale=e.sizes.empty() ? 1. : e.sizes.front()[1];
        for (std::size_t i=1; i<e.sizes.size(); ++i) {
            const auto& end=e.sizes[i];
            const auto& begin=e.sizes[i-1];
            scale=std::lerp(begin[1],end[1],std::clamp((t-begin[0])/(end[0]-begin[0]),0.,1.));
            if (t<=end[0]) break;
        }
        const auto point=e.local ? sum(particle.point,v.origin) : particle.point;
        float weight=0;
        if (v.form_target) {
            const auto& b=bindings_[v.binding];
            const auto f=std::clamp((t-b.form_start)/(b.form_finish-b.form_start),0.,1.);
            weight=static_cast<float>(f*f*(3.-2.*f));
        }
        for (const auto& draw : e.draws) {
            if (world.fx_particles.size()>=maximum_fx_particles) {
                ++stats.render_overflow;
                continue;
            }
            world.fx_particles.push_back({point,particle.velocity,product(color,v.tint),
                particle.size*scale*draw.scale,alpha,draw.mode,draw.additive,draw.soft,v.token,particle.rotation,particle.segment,
                v.form_target,particle.form_seed,weight});
            if (auto* trace=trace_for(v)) ++trace->submitted;
        }
    }
    ++tick_;
    stats.live=particles_.size();
    stats.bytes=particles_.capacity()*sizeof(Particle)+world.fx_particles.capacity()*sizeof(FxParticle);
    stats.simulation_ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start_time).count();
}

} // namespace tc::runtime
