#include "tc_runtime_core.h"

#include <algorithm>
#include <cmath>
#include <numbers>
#include <stdexcept>

// Quasi-static displacement against the triangles that are actually drawn.
// This is a free-surface model, not a closed-volume pressure solver.
namespace tc::runtime {
namespace {
using Vec = WorldVector3;
constexpr double pi=std::numbers::pi;
constexpr double lifetime=1.6;
Vec operator+(Vec a,Vec b){return {a.x+b.x,a.y+b.y,a.z+b.z};}
Vec operator-(Vec a,Vec b){return {a.x-b.x,a.y-b.y,a.z-b.z};}
Vec operator*(Vec a,double k){return {a.x*k,a.y*k,a.z*k};}
double inner(Vec a,Vec b){return a.x*b.x+a.y*b.y+a.z*b.z;}

struct Slice {
    double volume{}, moment{}, section{};
    Slice operator-(const Slice& other) const {
        return {volume-other.volume,moment-other.moment,section-other.section};
    }
};

// Volume and first axial moment below a plane in a capsule with round ends.
// A sphere has zero cylindrical half-length. Subtracting concentric slices
// with progressively smaller cap heights gives equal-area annular bands.
Slice below(double radius,double half,double level) {
    const double r2=radius*radius;
    const double end=2*pi*r2*radius/3;
    const double full=2*(end+pi*r2*half);
    if (level<=-radius-half) return {};
    if (level>=radius+half) return {full,0};
    const double z=std::abs(level);
    if(z>=half){
        const double h=radius+half-z;
        const double cap=pi*h*h*(radius-h/3);
        const double chord=r2-(z-half)*(z-half);
        return {level<0 ? cap : full-cap,-half*cap-pi*chord*chord*.25,pi*chord};
    }
    return {end+pi*r2*(half+level),-half*end-pi*r2*(r2*.25+(half*half-z*z)*.5),pi*r2};
}

struct Displacement {
    double volume{}, mass{}, height{}, drag{}, damping{}, waterplane{};
    Vec offset{}, flow{};
    EntityId surface{};
    double largest{};
};

// Intersect a slender, body-aligned column with a local surface triangle.
// One winner per sample avoids double-counting stacked or overlapping pools.
template<class Integral>
void column(Displacement& sum,const WalkSurfaceIndex& index,const World& world,
            const Collider& hull,Vec center,Vec offset,Vec axis,double length,
            double units,double weight,Integral integrate) {
    const auto probe=center+offset;
    const WaterSettings* fluid=nullptr;
    EntityId owner{};
    double top{};
    Slice wet;
    index.visit(probe.x,probe.z,[&](const CrowdFloor& face) {
        double y;
        if (!face.supports(probe.x,probe.z,y) ||
            (fluid && (y<top || (y==top && owner<=face.entity)))) return;
        const auto& sheet=world.colliders.at(face.entity);
        if (!(sheet.mask&hull.layer) || !(hull.mask&sheet.layer)) return;
        const auto& water=*sheet.water;
        const double slope=inner(axis,face.normal)/face.normal.y;
        const double h=y-probe.y, bottom=h-water.depth/units;
        const double extent=length*std::abs(slope);
        if (h<=-extent || bottom>=extent) return;
        Slice hit;
        if (extent<1.e-10) hit=integrate(length);
        else {
            const auto a=integrate(bottom/slope), b=integrate(h/slope);
            hit=slope>0 ? b-a : a-b;
            // dV/d(depth) at the surface, with finite-depth clipping. Only
            // a restoring (positive) derivative contributes to stiffness.
            hit.section=std::max(0.,b.section-a.section)/std::abs(slope);
        }
        if (hit.volume<=0) return;
        wet=hit;
        top=y;
        fluid=&water;
        owner=face.entity;
    });
    if (!fluid) return;
    const auto volume=wet.volume*weight;
    const auto mass=volume*fluid->density;
    sum.mass+=mass;
    sum.waterplane+=weight*wet.section*fluid->density;
    sum.volume+=volume;
    sum.offset=sum.offset+(offset*wet.volume+axis*wet.moment)*(weight*fluid->density);
    sum.height+=volume*top;
    sum.flow=sum.flow+Vec{fluid->flow_x,0,fluid->flow_z}*mass;
    sum.drag+=mass*fluid->drag;
    sum.damping+=mass*fluid->angular_damping;
    if(volume>sum.largest || (volume==sum.largest && owner<sum.surface)) {
        sum.largest=volume;
        sum.surface=owner;
    }
}

double box_displacement(Displacement& wet,const WalkSurfaceIndex& index,const World& world,
                        const Collider& shape,Vec center,const std::array<Vec,3>& axes,double units) {
    const auto h=shape.half_extents;
    const double sizes[]={h.x,h.y,h.z};
    // Choose the most vertical axis for a well-conditioned intersection
    // even when the object has rolled through ninety degrees.
    int up=0;
    for(int i=1;i<3;++i) if(std::abs(axes[i].y)>std::abs(axes[up].y)) up=i;
    const int a=(up+1)%3,b=(up+2)%3;
    const double r=sizes[up];
    constexpr int resolution=6;
    const double area=4*sizes[a]*sizes[b]/(resolution*resolution);
    for(int i=0;i<resolution;++i) for(int j=0;j<resolution;++j) {
        const auto offset=axes[a]*(sizes[a]*((2.*i+1)/resolution-1.))+
                          axes[b]*(sizes[b]*((2.*j+1)/resolution-1.));
        column(wet,index,world,shape,center,offset,axes[up],r,units,area,[=](double y){
            const double q=std::clamp(y,-r,r);
            return Slice{q+r,.5*(q*q-r*r),std::abs(y)<r ? 1. : 0.};
        });
    }
    return 8*h.x*h.y*h.z;
}

double round_displacement(Displacement& wet,const WalkSurfaceIndex& index,const World& world,
                          const Collider& shape,Vec center,const std::array<Vec,3>& axes,double units) {
    const auto radius=shape.radius;
    const bool sphere=shape.shape==ColliderShape::sphere;
    const auto half=sphere?0.:shape.half_height;
    const bool upright=sphere||shape.world_up;
    const Vec side=upright?Vec{1,0,0}:axes[0], axis=upright?Vec{0,1,0}:axes[1], front=upright?Vec{0,0,1}:axes[2];
    constexpr int rings=3, sectors=8;
    for(int i=0;i<rings;++i) {
        const double outer=radius*std::sqrt(1.-double(i)/rings);
        const double inner=radius*std::sqrt(1.-double(i+1)/rings);
        const double radial=radius*std::sqrt((i+.5)/rings);
        for(int j=0;j<sectors;++j) {
            const auto angle=2*pi*(j+.5)/sectors;
            const auto offset=(side*std::cos(angle)+front*std::sin(angle))*radial;
            column(wet,index,world,shape,center,offset,axis,half+outer,units,1./sectors,
                   [=](double y){return below(outer,half,y)-below(inner,half,y);});
        }
    }
    return below(radius,half,radius+half).volume;
}

double projected_area(const Collider& shape,const std::array<Vec,3>& basis,Vec n) {
    if(shape.shape==ColliderShape::box) {
        const auto h=shape.half_extents;
        return 4*(h.y*h.z*std::abs(inner(n,basis[0]))+h.x*h.z*std::abs(inner(n,basis[1]))+
                  h.x*h.y*std::abs(inner(n,basis[2])));
    }
    const double disk=pi*shape.radius*shape.radius;
    if(shape.shape==ColliderShape::sphere)return disk;
    const double axis=shape.world_up?n.y:inner(n,basis[1]);
    return disk+4*shape.radius*shape.half_height*std::sqrt(std::max(0.,1.-axis*axis));
}
} // namespace

void World::validate_water_surface(EntityId id) const {
    const auto& shape=colliders.at(id);
    const auto& water=*shape.water;
    const auto pose=transforms.find(id);
    if (!shape.terrain_wave || !shape.terrain_wave->surface_grid || shape.shape!=ColliderShape::triangle_mesh ||
        !shape.cooked || shape.trigger || attachments.contains(id) || navigation_obstacles.contains(id) ||
        shape.mesh_deformers || ground_surfaces.contains(id) || pose==transforms.end() ||
        pose->second.rotation.x!=0 || pose->second.rotation.z!=0 ||
        !(pose->second.scale.x>0 && pose->second.scale.y>0 && pose->second.scale.z>0) ||
        rigid_bodies.contains(id) ||
        !(water.depth>0 && water.depth<=1.e5 && water.density>0 && water.density<=50000 &&
          water.drag>=0 && water.drag<=10 && water.angular_damping>=0 && water.angular_damping<=100 &&
          std::abs(water.flow_x)<=1000 && std::abs(water.flow_z)<=1000 &&
          water.wake_strength>=0 && water.wake_strength<=1))
        throw std::runtime_error("Expected valid water controls, positive scale and a stationary Y-up wave on "+name(id));
}

void Runtime::apply_water_forces(EntityId id,RigidBody& body,const Transform& pose,
                                 const Collider& shape,const std::array<Vec,3>& basis,double step) {
    const auto& settings=world_.simulation_settings;
    const double units=settings.meters_per_world_unit;
    if (!(units>0 && body.mass>0)) return;
    Displacement wet;
    const auto total=shape.shape==ColliderShape::box ?
        box_displacement(wet,water_surfaces_,world_,shape,pose.position,basis,units):
        round_displacement(wet,water_surfaces_,world_,shape,pose.position,basis,units);
    if (!(total>0 && wet.volume>0 && wet.mass>0)) return;
    const double fraction=std::clamp(wet.volume/total,0.,1.);
    const double volume=wet.volume*units*units*units;
    const double gravity=-settings.gravity_meters_per_second_squared.y;
    const double lift=wet.mass*units*units*units*gravity;
    const auto offset=wet.offset*(1./wet.mass);
    const auto current=wet.flow*(1./wet.mass);
    // Integrate quadratic drag implicitly in SI units. Include the gravity
    // impulse here, then remove it since the shared integrator applies it.
    const double fall=gravity*body.gravity_scale*step;
    const auto incoming=body.velocity*units-current;
    auto relative=incoming+Vec{0,lift*step/body.mass-fall,0};
    // Implicit heave. Moving upward by dt*v reduces displacement by
    // A_waterplane*dt*v. Solving for v avoids launching a very light prop
    // through the surface when one physics step exceeds its response time.
    const double stiffness=wet.waterplane*units*units*std::max(0.,gravity);
    relative.y/=1.+step*step*stiffness/body.mass;
    const double speed=std::sqrt(inner(relative,relative));
    if(speed>0 && wet.drag>0){
        const double area=projected_area(shape,basis,relative*(1./speed))*units*units;
        const double rate=.5*wet.drag/total*area/body.mass;
        relative=relative*(2./(1.+std::sqrt(1.+4*rate*step*speed)));
    }
    body.velocity=(relative+current+Vec{0,fall,0})*(1./units);
    body.sleeping=false;
    body.sleep_timer=0;
    if(shape.shape==ColliderShape::box || (shape.shape==ColliderShape::capsule && !shape.world_up)) {
        // Lift acts at the centre of buoyancy, not the body pivot.
        const Vec torque{-offset.z*units*lift,0,offset.x*units*lift};
        const auto inertia=body.inertia_diagonal;
        const double i[]={inertia.x,inertia.y,inertia.z};
        for(int k=0;k<3;++k)
            body.angular_velocity=body.angular_velocity+basis[k]*(step*inner(torque,basis[k])/std::max(i[k],1.e-9));
    }
    body.angular_velocity=body.angular_velocity*std::exp(-step*fraction*wet.damping/wet.mass);
    water_contacts_.push_back({id,wet.surface,pose.position+offset,wet.height/wet.volume,fraction,
                               volume,lift,std::sqrt(inner(incoming,incoming))});
}

void Runtime::emit_water_wakes() {
    // Feedback is sampled once per frame, independent of solver substeps.
    // Keep a small, deterministic set of short-lived impact and trail rings.
    auto& all=world_.water_ripples;
    std::erase_if(all,[&](auto& pair){
        const auto surface=world_.colliders.find(pair.first);
        return surface==world_.colliders.end() || !surface->second.water;
    });
    for(auto& [id,rings]:all) {
        const double now=world_.colliders.at(id).terrain_seconds;
        std::erase_if(rings,[&](const auto& r){return now-r.started>=lifetime;});
    }
    std::sort(water_contacts_.begin(),water_contacts_.end(),[](const auto& a,const auto& b){
        return a.body<b.body;
    });
    for(const auto& hit:water_contacts_) {
        const auto& sheet=world_.colliders.at(hit.surface);
        const double strength=sheet.water->wake_strength;
        if(strength<=0 || hit.submerged>=.9999 || hit.relative_speed<.18)continue;
        auto& rings=all[hit.surface];
        const auto now=sheet.terrain_seconds;
        if(std::any_of(rings.begin(),rings.end(),[&](const auto& r){
            return r.body==hit.body && now-r.started<.14;
        }))continue;
        const double width=std::clamp(.36*std::cbrt(hit.displaced_m3/hit.submerged),.06,2.);
        const double amplitude=width*.45*strength*std::min(1.,hit.relative_speed/3.);
        if(rings.size()>=12) rings.erase(rings.begin());
        rings.push_back({hit.body,hit.center.x,hit.center.z,now,amplitude,width});
    }
}

void World::apply_water_ripples(EntityId id,double seconds,CookedCollisionAsset& mesh) const {
    const auto entry=water_ripples.find(id);
    if(entry==water_ripples.end() || entry->second.empty())return;
    const auto& t=transforms.at(id);
    const auto& shape=colliders.at(id);
    const auto& water=*shape.water;
    const double units=simulation_settings.meters_per_world_unit;
    const double angle=t.rotation.y*pi/180.;
    const double sine=std::sin(angle),cosine=std::cos(angle);
    const double speed=std::sqrt(std::max(0.,-simulation_settings.gravity_meters_per_second_squared.y)
                                 *std::min(.35,water.depth));
    const auto amplitude=shape.terrain_wave->amplitude;
    for(const auto& r:entry->second) {
        const double elapsed=seconds-r.started;
        if(elapsed<0 || elapsed>=lifetime)continue;
        const double decay=1.-elapsed/lifetime;
        const double gain=r.amplitude*decay*decay/(units*t.scale.y);
        const double x=(r.x-t.position.x)*units+water.flow_x*elapsed;
        const double z=(r.z-t.position.z)*units+water.flow_z*elapsed;
        const double cx=x*cosine-z*sine, cz=x*sine+z*cosine;
        const double front=elapsed*speed;
        const double limit=(front+r.width)*(front+r.width);
        for(std::size_t i=0;i<mesh.vertices.size();++i) {
            auto& v=mesh.vertices[i];
            const double dx=v.x*t.scale.x*units-cx,dz=v.z*t.scale.z*units-cz;
            const double d2=dx*dx+dz*dz;
            if(d2>limit)continue;
            const double q=(std::sqrt(d2)-front)/r.width;
            if(q< -1.)continue;
            const double rest=shape.terrain_wave->rest->vertices[i].y;
            const double wave=gain*(1.-q*q)*(1.-q*q)*std::cos(pi*q*1.5);
            v.y=std::clamp(v.y+wave,rest-amplitude,rest+amplitude);
        }
    }
    mesh.bounds_min.y=mesh.bounds_max.y=mesh.vertices.front().y;
    for(const auto& v:mesh.vertices) {
        mesh.bounds_min.y=std::min(mesh.bounds_min.y,v.y);
        mesh.bounds_max.y=std::max(mesh.bounds_max.y,v.y);
    }
}

} // namespace tc::runtime
