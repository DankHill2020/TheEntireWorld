#include "tc_runtime_core.h"
#include "tc_deformers.h"

#include <cmath>
#include <stdexcept>

using namespace tc::runtime;

void check(bool value) {
    if (!value) throw std::runtime_error("Unexpected mesh deformer output.");
}


// Animated meshes move between cells. Compare both point and range lookups
// against every face, including disconnected geometry and old cell footprints.
void check_deformed_floor_index() {
    World world;
    const auto id=world.create_entity("Support");
    world.transforms[id]={};
    auto rest=std::make_shared<CookedCollisionAsset>();
    rest->bounds_min={-1.,0.,-1.};
    rest->bounds_max={1.,1.,1.};
    for (unsigned i=0;i<12;++i) {
        const double y=double(i)/11.;
        rest->vertices.insert(rest->vertices.end(),{{-1.,y,-1.},{1.,y,-1.},{0.,y,1.}});
        rest->triangles.push_back({3*i,3*i+1,3*i+2});
    }
    auto& c=world.colliders[id];
    c.shape=ColliderShape::triangle_mesh;
    c.cooked=rest;
    deformers::attach(world,id,{"MESHDEFORMERS","Support","melt","y",".8","0","1","1"});
    WalkSurfaceIndex index;
    auto compare=[&](double x,double z) {
        const auto test=[&](double margin) {
            std::vector<std::size_t> expected, observed;
            auto collect=[&](const CrowdFloor& f){ observed.push_back(&f-index.faces.data()); };
            for (const auto& f : index.faces) {
                if (f.min_x<=x+margin && f.max_x>=x-margin && f.min_z<=z+margin && f.max_z>=z-margin)
                    expected.push_back(&f-index.faces.data());
            }
            if (!margin) index.visit(x,z,collect);
            else index.visit_bounds(x-margin,z-margin,x+margin,z+margin,collect);
            std::sort(observed.begin(),observed.end());
            check(observed==expected);
        };
        test(0.); test(.3); test(25.);
    };
    deformers::evaluate(c,0.,true);
    EntityId other{};
    for (int i=0;i<=4;++i) {
        if (i) deformers::evaluate(c,.25,false);
        if (i==2) {
            other=world.create_entity("Distant");
            world.transforms[other].position.x=5000.;
            auto& far=world.colliders[other];
            far.shape=ColliderShape::triangle_mesh;
            far.cooked=rest;
        }
        if (i==3) {
            world.colliders.erase(other);
            auto& transform=world.transforms.at(id);
            transform.rotation.y=35.;
            transform.position={-.3,0.,-.6};
        }
        check(index.refresh_meshes(world));
        check(!index.refresh_meshes(world));
        for (int x=-10;x<=10;++x) for (int z=-10;z<=10;++z) compare(x*.25,z*.25);
        compare(5000.,0.);
    }
}

int main() {
    check_deformed_floor_index();
    Runtime runtime;
    auto& world = runtime.world();
    const auto id = world.create_entity("Panel");
    world.transforms[id] = {};
    auto& c = world.colliders[id];
    c.shape = ColliderShape::triangle_mesh;
    auto surface = std::make_shared<CookedCollisionAsset>();
    surface->vertices = {{-1,0,0},{1,0,0},{1,2,0},{-1,2,0}};
    surface->triangles = {{0,1,2},{0,2,3}};
    surface->bounds_min = {-1,0,0};
    surface->bounds_max = {1,2,0};
    c.cooked = surface;
    for (const auto& bad : {"nan", "1.0oops", "-1", "1"}) {
        bool refused = false;
        try { deformers::attach(world,id,{"MESHDEFORMERS","Panel","taper","y",bad,"4","0"}); }
        catch (const std::runtime_error&) { refused = true; }
        check(refused && !c.mesh_deformers && c.cooked == surface);
    }
    deformers::attach(world,id,{"MESHDEFORMERS","Panel","taper","y",".5","0","0",
                                "twist","y","90","4","0"});
    deformers::evaluate(c,0.,true);
    check(c.cooked->vertices[2].x == 1.5 && c.half_extents.x == 1.5);
    PhysicsRayHit hit;
    check(runtime.raycast({.9,1.6,-3},{0,0,1},5.,hit) && hit.entity == id);
    deformers::evaluate(c,1.,false);
    check(!runtime.raycast({.9,1.6,-3},{0,0,1},5.,hit));
    const auto rotated = deformers::surface_normal(c,2,{0.,0.,1.});
    check(rotated.x > .99 && std::abs(rotated.z) < 1.e-6 && rotated.y > 1.);
    const auto& top = c.cooked->vertices[2];
    check(std::abs(top.x) < 1.e-6 && std::abs(top.z + 1.5) < 1.e-6);
    check(c.cooked->vertices[0].x == -1. && c.half_extents.z == 1.5);
    check(c.cooked->triangles == surface->triangles && surface->vertices[2].x == 1.);
    deformers::evaluate(c,0.,true);
    check(c.cooked->vertices[2].x == 1.5 && c.cooked->vertices[2].z == 0.);
    auto other = world.create_entity("Arch");
    auto& arch = world.colliders[other];
    arch.shape = ColliderShape::triangle_mesh;
    arch.cooked = surface;
    deformers::attach(world,other,{"MESHDEFORMERS","Arch","bend","y","90","0","0"});
    deformers::evaluate(arch,0.,true);
    check(std::abs(arch.cooked->vertices[2].y - 4./std::acos(-1.)) < 1.e-6);
    check(std::abs(arch.cooked->vertices[2].z - 4./std::acos(-1.)) < 1.e-6);
    const auto normal = deformers::surface_normal(arch,2,{0.,0.,1.});
    check(std::abs(normal.z) < 1.e-6 && std::abs(normal.y + 1.) < 1.e-6);
    auto held = arch.cooked;
    deformers::evaluate(arch,1.,false);
    check(held == arch.cooked && arch.terrain_revision == 1);

    const auto wax_id = world.create_entity("Wax");
    world.transforms[wax_id].position = {10.,0.,0.};
    auto& wax = world.colliders[wax_id];
    wax.shape = ColliderShape::triangle_mesh;
    auto wax_rest = std::make_shared<CookedCollisionAsset>(*surface);
    // Extra samples on the same edge provide an independent normal check.
    wax_rest->vertices.insert(wax_rest->vertices.end(), {{1.,.99999,0.},{1.,1.,0.},{1.,1.00001,0.}});
    wax.cooked = wax_rest;
    for (const auto& invalid : std::vector<std::vector<std::string>>{
        {"melt","y",".9","0","1"}, {"melt","y","1","0","1","2"}, {"melt","y",".5","1","1","2"},
        {"melt","y",".5","0","-1","2"}, {"melt","y",".5","0","1","-1"}}) {
        std::vector<std::string> row{"MESHDEFORMERS","Wax"};
        row.insert(row.end(),invalid.begin(),invalid.end());
        bool refused=false;
        try { deformers::attach(world,wax_id,row); }
        catch(const std::runtime_error&) { refused=true; }
        check(refused && !wax.mesh_deformers && wax.cooked==wax_rest);
    }
    deformers::attach(world,wax_id,{"MESHDEFORMERS","Wax","melt","y",".75","0","2","2"});
    deformers::evaluate(wax,0.,true);
    check(wax.cooked->vertices[2].y==2. && wax.cooked->vertices[0].x==-1.);
    check(runtime.raycast({10.,1.5,-3},{0,0,1},5.,hit) && hit.entity==wax_id);
    deformers::evaluate(wax,1.,false);
    check(wax.cooked->vertices[2].y==1.25 && wax.cooked->vertices[0].x==-1.75);
    check(!runtime.raycast({10.,1.5,-3},{0,0,1},5.,hit));
    const auto n=deformers::surface_normal(wax,5,{1.,0.,0.});
    const auto& points=wax.cooked->vertices;
    check(n.y>0. && std::abs(n.x*(points[6].x-points[4].x)+n.y*(points[6].y-points[4].y))<1.e-12);
    deformers::evaluate(wax,1.,false);
    check(wax.cooked->vertices[2].y==.5 && wax.cooked->vertices[0].y==0. && wax.half_extents.x==2.5);
    auto frozen=wax.cooked;
    deformers::evaluate(wax,1.,false);
    check(frozen==wax.cooked && wax.terrain_revision==3);
    deformers::evaluate(wax,0.,true);
    check(wax.cooked->vertices[2].y==2. && wax.mesh_deformers->animated);

    const auto reform_id = world.create_entity("Reform");
    world.transforms[reform_id].position = {20.,0.,0.};
    auto& reform=world.colliders[reform_id];
    reform.shape=ColliderShape::triangle_mesh;
    reform.cooked=wax_rest;
    for (const auto& invalid : std::vector<std::vector<std::string>>{
        {"reform"}, {"reform","1"}, {"reform","-1","1"}, {"reform","1","0"}, {"reform","0","nan"}}) {
        std::vector<std::string> row{"MESHDEFORMERS","Reform","melt","y",".75","0","2","2"};
        row.insert(row.end(),invalid.begin(),invalid.end());
        bool refused=false;
        try { deformers::attach(world,reform_id,row); }
        catch (const std::runtime_error&) { refused=true; }
        check(refused && !reform.mesh_deformers && reform.cooked==wax_rest);
    }
    deformers::attach(world,reform_id,{"MESHDEFORMERS","Reform","melt","y",".75","0","2","2",
                                      "reform","1","4"});
    deformers::evaluate(reform,0.,true);
    deformers::evaluate(reform,1.,false);
    const auto descending=reform.cooked;
    deformers::evaluate(reform,1.,false);
    const auto pooled=reform.cooked;
    check(pooled->bounds_max.y==.5 && !runtime.raycast({20.,1.5,-3},{0,0,1},5.,hit));
    deformers::evaluate(reform,1.,false);
    check(reform.cooked==pooled && reform.terrain_revision==3 && reform.terrain_seconds==3.);
    deformers::evaluate(reform,2.,false);
    check(reform.cooked->vertices[2].y==descending->vertices[2].y &&
          reform.cooked->vertices[0].x==descending->vertices[0].x);
    deformers::evaluate(reform,2.1,false);
    check(!reform.mesh_deformers->animated && reform.half_extents.x==1. && reform.half_extents.y==2.);
    check(runtime.raycast({20.,1.5,-3},{0,0,1},5.,hit) && hit.entity==reform_id);
    for (std::size_t i=0;i<wax_rest->vertices.size();++i) {
        const auto& v=reform.cooked->vertices[i];
        const auto& rest=wax_rest->vertices[i];
        check(v.x==rest.x && v.y==rest.y && v.z==rest.z);
        const auto normal=deformers::surface_normal(reform,i,{1.,0.,0.});
        check(normal.x==1. && normal.y==0. && normal.z==0.);
    }
    deformers::evaluate(reform,5.,false);
    check(reform.terrain_revision==5);
    deformers::evaluate(reform,0.,true);
    check(reform.mesh_deformers->animated && reform.terrain_seconds==0.);

    const auto id2 = world.create_entity("Partial");
    auto& partial=world.colliders[id2];
    partial.shape=ColliderShape::triangle_mesh;
    partial.cooked=wax_rest;
    deformers::attach(world,id2,{"MESHDEFORMERS","Partial","melt","y",".5",".5","1","0",
                                "twist","y","25","3","0"});
    deformers::evaluate(partial,0.,true);
    check(partial.cooked->vertices[2].y==1.5 && partial.cooked->vertices[4].y==.99999);
    check(partial.cooked->vertices[5].x==1. && partial.cooked->vertices[5].y==1.);
    check(partial.mesh_deformers->animated);
}
