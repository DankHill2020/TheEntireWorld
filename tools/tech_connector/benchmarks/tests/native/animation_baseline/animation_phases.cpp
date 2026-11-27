#include "tc_runtime_core.h"
#include <iostream>
#include <cmath>
#include <algorithm>
#include <stdexcept>
using namespace tc::runtime;
void check(bool value, const char* message) {if(!value) throw std::runtime_error(message);}
int run_checks(int argc, char** argv){
    if(argc>1){
        Runtime probe;std::string error;
        check(probe.load_manifest(argv[1],error),error.c_str());
        const auto original_locomotion=*std::find_if(probe.world().tick.begin(),probe.world().tick.end(),[](const auto& row){return row.operation=="animation.locomotion";});
        probe.world().begin_play.clear();probe.world().tick={{"pose","animation.play",{"tc_crawl_walk"}}};
        probe.begin_play();probe.tick(0.1F);probe.tick(0.5F);
        const auto& clip=probe.world().animation_clips.at("tc_crawl_walk");
        std::cout<<"curves="<<clip.curves.size()<<" skeleton="<<clip.skeleton_id<<"\n";
        for(const auto& joint:probe.world().skeletons.at(clip.skeleton_id).joints)
            if(joint.name=="tc_hips"||joint.name=="tc_l_ankle"||joint.name=="tc_l_upperarm")
                std::cout<<joint.name<<" localY="<<joint.local[13]<<" world="<<joint.world[12]<<","<<joint.world[13]<<","<<joint.world[14]<<"\n";
        const auto player=probe.world().find_entity("Player");
        check(std::abs(probe.world().colliders.at(player).center_offset.y-0.9)<1e-6,"authored feet origin must survive serialization");
        check(probe.world().animation_clips.size()==46U,"all starter clips must load");
        const auto& skeleton=probe.world().skeletons.at(clip.skeleton_id);
        for(const auto& joint:skeleton.joints)
            if(joint.name=="tc_l_ankle"||joint.name=="tc_r_ankle")check(std::abs(joint.world[13]-0.07)<0.002,"native planted ankle height");
        std::vector<std::string> names;for(const auto& item:probe.world().animation_clips)names.push_back(item.first);
        for(const auto& name:names){
            const auto& take=probe.world().animation_clips.at(name);
            probe.world().tick={{"review","animation.play",{name}}};
            probe.tick(static_cast<float>((take.end_frame-take.start_frame)/take.frame_rate+0.25));
            check(probe.active_animation_id()==name,"every clip must actually activate");
            for(const auto& bone:probe.world().skeletons.at(take.skeleton_id).joints)
                for(const auto value:bone.world)check(std::isfinite(value),"rendered pose must stay finite");
            if(!take.looping){
                const auto terminal=probe.world().skeletons.at(take.skeleton_id).joints;
                probe.tick(0.25F);
                const auto& held=probe.world().skeletons.at(take.skeleton_id).joints;
                for(std::size_t joint=0;joint<held.size();++joint)
                    for(std::size_t element=0;element<16;++element)
                        check(std::abs(held[joint].world[element]-terminal[joint].world[element])<1e-6,"one-shot clip must hold its terminal pose without wrapping");
            }
        }
        check(std::any_of(probe.world().events.begin(),probe.world().events.end(),[](const auto& value){return value.find(":foot_contact_")!=std::string::npos;}),"authored contact events must execute");
        probe.world().tick={{"move","character.move",{"Player","5.5","30","38","0.35","free_3d"}}};
        probe.set_stance_pressed(true,false);probe.tick(0.016F);
        check(std::abs(probe.world().colliders.at(player).center_offset.y-probe.world().colliders.at(player).half_extents.y)<1e-6,"stance change must keep capsule feet planted");
        // Crouch is a persistent stance in the player. Moving after entering it
        // must stay in the crouch family instead of falling back to stand/walk.
        probe.world().tick={{"move","character.move",{"Player","5.5","30","38","0.35","free_3d"}},original_locomotion};
        probe.set_input_axis(0.0F,1.0F);
        for(int i=0;i<12;++i)probe.tick(1.0F/60.0F);
        check(probe.active_animation_id()=="tc_crouch_walk","forward movement must remain crouch-walk while crouched");
        probe.set_input_axis(0.0F,0.0F);
        probe.set_stance_pressed(false,false);probe.tick(1.0F/60.0F);
        probe.world().tick={original_locomotion};
        probe.world().transforms.at(player).position={0.0,0.0,0.0};
        probe.world().rigid_bodies.at(player).velocity={1.0,0.0,0.0};
        for(int i=0;i<20;++i)probe.tick(1.0F/60.0F);
        probe.world().rigid_bodies.at(player).velocity={};
        for(int i=0;i<30;++i)probe.tick(1.0F/60.0F);
        const auto& hips=skeleton.joints.at(skeleton.joint_indices.at("tc_starter::tc_hips"));
        check(std::abs(std::atan2(hips.world[8],hips.world[10]))<1e-5,"strafing must preserve camera-facing body heading");
        // Off-axis travel selects a directional clip without rotating the
        // camera-facing body toward the movement vector.
        for(const auto [degrees,expected_blend]:std::vector<std::pair<double,double>>{{22.5,.25},{45.0,.5},{67.5,.75},{-112.5,.75}}){
            const double angle=degrees*3.14159265358979323846/180.0;
            probe.world().rigid_bodies.at(player).velocity={2.0*std::sin(angle),0.0,2.0*std::cos(angle)};
            for(int i=0;i<30;++i)probe.tick(1.0F/60.0F);
            check(std::abs(std::remainder(probe.locomotion_heading_degrees(),360.0))<1e-5,"off-axis travel must preserve camera-facing heading");
            check(!probe.directional_blend_animation_id().empty(),"diagonal travel must use a neighboring cardinal pose");
            check(std::abs(probe.directional_blend_weight()-expected_blend)<1e-5,"diagonal cardinal blend weight");
        }
        probe.world().rigid_bodies.at(player).velocity={};
        for(int i=0;i<30;++i)probe.tick(1.0F/60.0F);
        probe.world().transforms.at(player).rotation.y=45.0;
        for(int i=0;i<30;++i)probe.tick(1.0F/60.0F);
        check(std::abs(std::remainder(std::atan2(hips.world[8],hips.world[10])*180.0/3.14159265358979323846+45.0,360.0))<1e-4,"idle actor rotation must not drag planted body heading");
        probe.world().transforms.at(player).rotation.y=0.0;
        probe.world().rigid_bodies.at(player).velocity={0.0,0.0,2.0};
        for(int i=0;i<20;++i)probe.tick(1.0F/60.0F);
        probe.world().rigid_bodies.at(player).velocity={0.0,0.0,-2.0};
        probe.tick(0.05F);
        check(probe.animation_blend_alpha()<0.25,"reversal needs a longer blend than a small direction change");
        std::cout<<"PASS: all 46 native clip poses, serialized feet origin, stance origin and contact events\n";
        return 0;
    }

    Runtime runtime;
    auto& world=runtime.world();
    const auto player=world.create_entity("Player");
    world.transforms[player].position.y=10.0;
    world.rigid_bodies[player].gravity_scale=0.0F;
    world.simulation_settings.floor_enabled=false;
    std::vector<std::string> args={"Player","idle","walk","fr","right","br","back","bl","left","fl","run","air","land","0.15","3.4","0.16","ci","cw","pi","pw","start","fall"};
    for(const auto& name:args){AnimationClip clip;clip.id=name;world.animation_clips[name]=clip;}
    world.tick.push_back({"locomotion","animation.locomotion",args});
    world.rigid_bodies[player].velocity.y=2.0;
    runtime.tick(0.016F);check(runtime.active_animation_id()=="air","rising must use airborne loop");
    world.rigid_bodies[player].velocity.y=-2.0;
    runtime.tick(0.016F);check(runtime.active_animation_id()=="fall","descending must use fall");
    world.tick[0].arguments.resize(20);
    runtime.tick(0.016F);check(runtime.active_animation_id()=="air","legacy graphs retain airborne fallback");
    world.tick[0].arguments=args;
    world.simulation_settings.floor_enabled=true;
    world.colliders[player]=Collider{};
    world.transforms[player].position.y=0.0;
    world.rigid_bodies[player].velocity={};
    runtime.tick(0.016F);check(runtime.active_animation_id()=="land","ground contact must select landing");
    for(int i=0;i<30;++i)runtime.tick(0.016F);
    check(runtime.active_animation_id()=="idle","landing must return to idle");
    world.tick.insert(world.tick.begin(), {"jump","character.jump",{"Player","6.5","0.1","0.12"}});
    runtime.set_jump_pressed(true);
    runtime.tick(0.016F);check(runtime.active_animation_id()=="start","jump input must select takeoff");
    runtime.set_jump_pressed(false);
    for(int i=0;i<10;++i)runtime.tick(0.016F);
    check(runtime.active_animation_id()=="air","takeoff must advance to airborne loop");
    world.tick={{"locomotion","animation.locomotion",args}};
    world.simulation_settings.floor_enabled=true;
    world.transforms[player].position={0.0,0.5,0.0};
    world.rigid_bodies[player].velocity={};
    for(int i=0;i<30;++i)runtime.tick(0.016F);
    world.rigid_bodies[player].velocity={0.0,0.0,2.0};
    world.rigid_bodies[player].linear_damping=1.0F;
    world.animation_clips["walk"].reference_speed=1.6;
    world.animation_clips["walk"].end_frame=41.0;
    world.animation_clips["walk"].frame_rate=60.0;
    const double before=world.transforms[player].position.z;
    runtime.tick(0.016F);
    const double actual_speed=(world.transforms[player].position.z-before)/0.016F;
    check(std::abs(runtime.animation_playback_speed()*1.6-actual_speed)<1e-6,"gait speed must match post-physics displacement");
    std::cout << "PASS: rising, falling, legacy fallback, landing, idle recovery, jump takeoff, takeoff-to-air\n";
    return 0;
}

int main(int argc,char** argv){try{return run_checks(argc,argv);}catch(const std::exception& error){std::cerr<<"FAIL: "<<error.what()<<"\n";return 1;}}
