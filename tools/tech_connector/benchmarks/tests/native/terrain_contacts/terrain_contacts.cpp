#include "tc_runtime_core.h"
#include <cmath>
#include <iostream>
#include <stdexcept>
using namespace tc::runtime;
void check(bool value,const char* message){if(!value)throw std::runtime_error(message);}
int main(int argc,char** argv){try{
    Runtime ray;auto& w=ray.world();auto ramp=w.create_entity("Ramp");w.transforms[ramp].rotation.x=-18;w.colliders[ramp].half_extents={2,.2,4};
    PhysicsRayHit hit;check(ray.raycast({0,3,1},{0,-1,0},5,hit),"ramp ray must hit");
    const double angle=18*3.14159265358979323846/180;
    check(std::abs(hit.point.y-(std::tan(angle)+.2/std::cos(angle)))<1e-6,"ramp ray must hit OBB plane, not expanded AABB");
    check(std::abs(hit.normal.y-std::cos(angle))<1e-6&&std::abs(hit.normal.z+std::sin(angle))<1e-6,"ramp ray normal must be world-space slope normal");
    w.colliders[ramp].trigger=true;check(!ray.raycast({0,3,1},{0,-1,0},5,hit,0xFFFFFFFFU,0U,true),"trigger must not support character");
    std::cout<<"PASS: oriented ramp plane, world normal, trigger rejection\n";
    // A high riser must remain an obstacle; triggers must remain non-supporting.
    for(const bool trigger:{false,true}){
        Runtime blocked;auto& scene=blocked.world();const auto actor=scene.create_entity("Player");
        scene.rigid_bodies[actor].restitution=0;
        auto& capsule=scene.colliders[actor];capsule.shape=ColliderShape::capsule;capsule.radius=.35;capsule.half_height=.55;capsule.half_extents={.35,.9,.35};capsule.center_offset={0,.9,0};capsule.world_up=true;capsule.restitution=0;
        const auto wall=scene.create_entity("HighRiser");scene.transforms[wall].position={0,.3,2.25};scene.colliders[wall].half_extents={2,.3,.25};scene.colliders[wall].trigger=trigger;scene.colliders[wall].restitution=0;
        scene.tick={{"move","character.move",{"Player","1.65","30","38",".35","free_3d",".25",".25","45"}}};
        double top=0;for(int frame=0;frame<300;++frame){blocked.set_input_axis(0,1);blocked.tick(1.F/60);top=std::max(top,scene.transforms.at(actor).position.y);}
        if(trigger)check(scene.transforms.at(actor).position.z>5,"trigger must not obstruct or step up the character");
        else check(scene.transforms.at(actor).position.z<2&&top<.05,"60cm riser must not be climbed by 25cm step support");
    }
    std::cout<<"PASS: high riser rejection and trigger traversal\n";

    if(argc>1){
        Runtime r;std::string error;check(r.load_manifest(argv[1],error),error.c_str());r.begin_play();check(r.active_animation_id()=="tc_idle"&&r.previous_animation_id().empty()&&r.animation_blend_alpha()==1,"startup must apply the intended idle without a hidden prior-clip blend");
        double maximum_gap=0,maximum_slide=0,highest=0,farthest=0,maximum_foot_step=0,maximum_pelvis_step=0,previous_pelvis=0;bool have_pelvis=false;std::size_t samples=0;std::array<WorldVector3,2> previous_centers{};std::array<bool,2> previous_plants{};const auto player=r.world().find_entity("Player");
        for(int frame=0;frame<1440;++frame){const float axis=(frame>=60&&frame<600)?.3F:(frame>=660&&frame<1200)?-.3F:(frame>=1260&&frame<1320)?.7F:(frame>=1320&&frame<1380)?-.7F:0; r.set_input_axis(0,axis);r.tick(1.F/60);
            highest=std::max(highest,r.world().transforms.at(player).position.y);farthest=std::max(farthest,r.world().transforms.at(player).position.z);
            const auto& skeleton=r.world().skeletons.at(r.world().animation_clips.at(r.active_animation_id()).skeleton_id);
            const auto& pelvis=skeleton.joints.at(skeleton.joint_indices.at("tc_starter::tc_hips")).world;
            const double pelvis_y=pelvis[13]+r.world().transforms.at(player).position.y;
            if(have_pelvis&&frame>90)maximum_pelvis_step=std::max(maximum_pelvis_step,std::abs(pelvis_y-previous_pelvis));
            previous_pelvis=pelvis_y;have_pelvis=true;
            for(const auto side:{"l","r"}){
                auto location=[&](const char* part){const auto& m=skeleton.joints.at(skeleton.joint_indices.at(std::string("tc_starter::tc_")+side+"_"+part)).world;return WorldVector3{m[12],m[13],m[14]};};
                const auto hip=location("thigh"),knee=location("knee"),ankle=location("ankle");
                auto distance=[](WorldVector3 a,WorldVector3 b){return std::sqrt((a.x-b.x)*(a.x-b.x)+(a.y-b.y)*(a.y-b.y)+(a.z-b.z)*(a.z-b.z));};
                check(std::abs(distance(hip,knee)-std::hypot(.45,.03))<1e-5,"foot IK must preserve thigh length");
                check(std::abs(distance(knee,ankle)-std::hypot(.43,.03))<1e-5,"foot IK must preserve shin length");
                const auto& body=skeleton.joints.at(skeleton.joint_indices.at("tc_starter::tc_hips")).world;
                const auto axis=WorldVector3{ankle.x-hip.x,ankle.y-hip.y,ankle.z-hip.z};
                const double axis_squared=axis.x*axis.x+axis.y*axis.y+axis.z*axis.z;
                const double along=((knee.x-hip.x)*axis.x+(knee.y-hip.y)*axis.y+(knee.z-hip.z)*axis.z)/axis_squared;
                const double forward_bend=(knee.x-hip.x-axis.x*along)*body[8]+(knee.z-hip.z-axis.z*along)*body[10];
                check(forward_bend>=-.001,"knees must bend forward relative to the character, not flip backward");
            }
            for(const auto& sole:r.foot_contacts()){
                const std::size_t side=sole.side=="left"?0:1;
                if(frame>90&&sole.planted&&previous_plants[side])maximum_slide=std::max(maximum_slide,std::hypot(sole.sole_center.x-previous_centers[side].x,sole.sole_center.z-previous_centers[side].z)*60);
                if(frame>90){const auto delta=WorldVector3{sole.sole_center.x-previous_centers[side].x,sole.sole_center.y-previous_centers[side].y,sole.sole_center.z-previous_centers[side].z};maximum_foot_step=std::max(maximum_foot_step,std::sqrt(delta.x*delta.x+delta.y*delta.y+delta.z*delta.z));}
                previous_centers[side]=sole.sole_center;previous_plants[side]=sole.planted;
                if(frame>90&&sole.minimum_gap<=-.015)std::cout<<"PENETRATION frame="<<frame<<" gap="<<sole.minimum_gap<<" correction="<<sole.correction<<" planted="<<sole.planted<<"\n";
                if(frame>90)check(sole.maximum_penetration<.003,"actual sole vertices must not embed into the oriented stair or ramp boxes");
                if(frame>90)check(sole.minimum_gap>-.015,"sole must not penetrate the support surface by more than 15mm");
            }
            for(const auto& sole:r.foot_contacts())if(sole.planted&&frame>90){check(sole.sole_vertices>=3,"sole measurement needs actual mesh vertices");check(std::isfinite(sole.minimum_gap),"sole contact must stay finite");check(sole.maximum_vertex_speed<.005,"individual planted sole vertices must not rotate or slide across the support surface");if(std::abs(sole.minimum_gap)>maximum_gap){maximum_gap=std::abs(sole.minimum_gap);if(maximum_gap>.03)std::cout<<"GAP frame="<<frame<<" side="<<sole.side<<" gap="<<sole.minimum_gap<<" z="<<r.world().transforms.at(player).position.z<<" y="<<r.world().transforms.at(player).position.y<<" reach="<<sole.reach_limit<<" drop="<<sole.pelvis_drop<<" correction="<<sole.correction<<"\n";}++samples;}
        }
        std::cout<<"MEASURE contact_samples="<<samples<<" maximum_gap="<<maximum_gap<<" maximum_slide="<<maximum_slide<<"\n";
        std::cout<<"MOTION max_foot_step="<<maximum_foot_step<<" max_pelvis_step="<<maximum_pelvis_step<<"\n";
        check(maximum_foot_step<.15,"swing feet must not teleport more than 15cm between 60Hz frames");
        check(maximum_pelvis_step<.06,"terrain walking must not snap the body vertically by more than 6cm per frame");
        check(samples>1400,"foot solver must produce measured contacts through the full route");
        check(maximum_gap<.01,"planted actual sole clearance must stay within 10mm");
        check(maximum_slide<.005,"planted actual sole must not slide faster than 5mm/s, including transitions");
        check(farthest>12,"character must actually traverse the terrain");
        check(std::abs(r.world().transforms.at(player).position.y)<.05,"return route must descend to ground");
        if(argc>2)check(highest>=std::stod(argv[2]),"character must reach the top surface");
        std::cout<<"INFO z="<<r.world().transforms.at(player).position.z<<" y="<<r.world().transforms.at(player).position.y<<" maximum sole gap="<<maximum_gap<<" max_slide="<<maximum_slide<<" samples="<<samples<<"\n";
    }
    return 0;
}catch(const std::exception& e){std::cerr<<"FAIL: "<<e.what()<<"\n";return 1;}}
