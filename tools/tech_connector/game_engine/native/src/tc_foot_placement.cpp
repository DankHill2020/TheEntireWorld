// Terrain support and measured-sole foot placement. Legacy characters opt out.
#include "tc_runtime_core.h"
#include <algorithm>
#include <cmath>
#include <fstream>
#include <limits>

namespace tc::runtime {
namespace {
using V=WorldVector3;
V add(V a,V b){return {a.x+b.x,a.y+b.y,a.z+b.z};}
V sub(V a,V b){return {a.x-b.x,a.y-b.y,a.z-b.z};}
V mul(V a,double s){return {a.x*s,a.y*s,a.z*s};}
double dot(V a,V b){return a.x*b.x+a.y*b.y+a.z*b.z;}
V cross(V a,V b){return {a.y*b.z-a.z*b.y,a.z*b.x-a.x*b.z,a.x*b.y-a.y*b.x};}
double length(V a){return std::sqrt(dot(a,a));}
V unit(V a,V fallback={0,1,0}){const double n=length(a);return n>1e-9?mul(a,1/n):fallback;}
Matrix4 product(const Matrix4& a,const Matrix4& b){Matrix4 m{};for(int r=0;r<4;++r)for(int c=0;c<4;++c)for(int k=0;k<4;++k)m[r*4+c]+=a[r*4+k]*b[k*4+c];return m;}
V point(V p,const Matrix4& m){return {p.x*m[0]+p.y*m[4]+p.z*m[8]+m[12],p.x*m[1]+p.y*m[5]+p.z*m[9]+m[13],p.x*m[2]+p.y*m[6]+p.z*m[10]+m[14]};}
V position(const Matrix4& m){return {m[12],m[13],m[14]};}
Matrix4 inverse_rigid(const Matrix4& m){
    Matrix4 result{m[0],m[4],m[8],0,m[1],m[5],m[9],0,m[2],m[6],m[10],0,0,0,0,1};
    const V t=point({-m[12],-m[13],-m[14]},result);result[12]=t.x;result[13]=t.y;result[14]=t.z;return result;
}

Matrix4 yaw(double degrees){const double a=degrees*0.017453292519943295,c=std::cos(a),s=std::sin(a);return {c,0,-s,0,0,1,0,0,s,0,c,0,0,0,0,1};}
V rotated(V value,const TcGraphVector3& degrees){
    const double x=degrees.x*.017453292519943295,y=degrees.y*.017453292519943295,z=degrees.z*.017453292519943295;
    value={value.x,value.y*std::cos(x)-value.z*std::sin(x),value.y*std::sin(x)+value.z*std::cos(x)};
    value={value.x*std::cos(y)+value.z*std::sin(y),value.y,-value.x*std::sin(y)+value.z*std::cos(y)};
    return {value.x*std::cos(z)-value.y*std::sin(z),value.x*std::sin(z)+value.y*std::cos(z),value.z};
}
Matrix4 foot_basis(double degrees,V normal){
    normal=unit(normal);const double a=degrees*.017453292519943295;
    const V right=unit(cross(normal,{std::sin(a),0,std::cos(a)}),{1,0,0});const V forward=unit(cross(right,normal),{0,0,1});
    return {right.x,right.y,right.z,0,normal.x,normal.y,normal.z,0,forward.x,forward.y,forward.z,0,0,0,0,1};
}
void copy_rotation(Matrix4& target,const Matrix4& source){for(int r=0;r<3;++r)for(int c=0;c<3;++c)target[r*4+c]=source[r*4+c];}
void turn(Matrix4& m,V from,V to){
    from=unit(from);to=unit(to);const double c=std::clamp(dot(from,to),-1.0,1.0);V axis=cross(from,to);double sine=length(axis);
    if(sine<1e-8){if(c>0)return;axis=unit(cross(from,{1,0,0}),{0,0,1});}else axis=mul(axis,1/sine);
    const double x=axis.x,y=axis.y,z=axis.z,t=1-c;
    const Matrix4 r{x*x*t+c,x*y*t+z*sine,x*z*t-y*sine,0,x*y*t-z*sine,y*y*t+c,y*z*t+x*sine,0,x*z*t+y*sine,y*z*t-x*sine,z*z*t+c,0,0,0,0,1};
    const V saved=position(m);m=product(m,r);m[12]=saved.x;m[13]=saved.y;m[14]=saved.z;
}
void descendants(Skeleton& skeleton,std::size_t root){
    std::vector<bool> changed(skeleton.joints.size(),false);changed[root]=true;
    for(std::size_t i=root+1;i<skeleton.joints.size();++i){auto& j=skeleton.joints[i];if(j.parent_index>=0&&changed[static_cast<std::size_t>(j.parent_index)]){j.world=product(j.local,skeleton.joints[static_cast<std::size_t>(j.parent_index)].world);changed[i]=true;}}
}
void solve_leg(Skeleton& skeleton,const std::array<std::size_t,3>& chain,V target,double& reach_limit){
    const auto [thigh,knee,ankle]=chain;
    const V hip=position(skeleton.joints[thigh].world),bend=position(skeleton.joints[knee].world),foot=position(skeleton.joints[ankle].world);
    const double a=length(sub(bend,hip)),b=length(sub(foot,bend));
    reach_limit=std::max(reach_limit,length(sub(target,hip))-a-b);
    const V axis=unit(sub(target,hip));const double reach=std::clamp(length(sub(target,hip)),std::abs(a-b)+1e-5,a+b-1e-5);target=add(hip,mul(axis,reach));
    const double along=(a*a+reach*reach-b*b)/(2*reach),height=std::sqrt(std::max(0.0,a*a-along*along));
    const int parent=skeleton.joints[thigh].parent_index;
    const auto& pelvis=parent>=0?skeleton.joints[static_cast<std::size_t>(parent)].world:skeleton.joints[thigh].world;
    const V forward=unit(V{pelvis[8],0,pelvis[10]},{0,0,1});
    const V up_fallback=unit(sub(V{0,1,0},mul(axis,axis.y)),{0,0,1});
    const V pole=unit(sub(forward,mul(axis,dot(forward,axis))),up_fallback);
    const V desired_knee=add(add(hip,mul(axis,along)),mul(pole,height));
    turn(skeleton.joints[thigh].world,sub(bend,hip),sub(desired_knee,hip));descendants(skeleton,thigh);
    const V new_knee=position(skeleton.joints[knee].world),new_foot=position(skeleton.joints[ankle].world);
    turn(skeleton.joints[knee].world,sub(new_foot,new_knee),sub(target,new_knee));descendants(skeleton,knee);
}
template<class T> bool read_asset(const World& world,const std::string& id,std::vector<T>& out,std::size_t maximum){
    const auto asset=world.assets.find(id);if(asset==world.assets.end())return false;
    std::ifstream stream(asset->second.source,std::ios::binary|std::ios::ate);if(!stream)return false;
    const auto bytes=stream.tellg();if(bytes<0||static_cast<std::uint64_t>(bytes)%sizeof(T)!=0||static_cast<std::uint64_t>(bytes)/sizeof(T)>maximum)return false;
    out.resize(static_cast<std::size_t>(bytes)/sizeof(T));stream.seekg(0);stream.read(reinterpret_cast<char*>(out.data()),static_cast<std::streamsize>(out.size()*sizeof(T)));return static_cast<bool>(stream);
}
}

void Runtime::support_terrain_character(EntityId id,double seconds){
    auto& config=terrain_characters_.at(id);
    if(!world_.transforms.contains(id)||!world_.rigid_bodies.contains(id)||!world_.colliders.contains(id))return;
    auto& body=world_.rigid_bodies.at(id);auto& actor=world_.transforms.at(id);const auto& collider=world_.colliders.at(id);
    const bool previously_grounded=config.grounded;config.grounded=false;
    if(body.velocity.y>0.5||!body.dynamic||body.kinematic)return;
    const double foot=actor.position.y+collider.center_offset.y-collider.half_extents.y;
    const V direction=unit({body.velocity.x,0,body.velocity.z},{0,0,0});
    double best=-std::numeric_limits<double>::infinity();V normal{0,1,0};
    double center_height=foot,edge_height=0;bool step_edge=false;
    const double slope_cos=std::cos(config.maximum_slope*0.017453292519943295);
    // Probe ahead within the capsule radius so a permitted riser is cleared
    // before the capsule's side strikes it. Large risers remain walls.
    for(const double ahead:{0.0,collider.radius*1.15}){
        const V origin{actor.position.x+direction.x*ahead,foot+config.step_height+0.06,actor.position.z+direction.z*ahead};
        PhysicsRayHit hit;
        if(raycast(origin,{0,-1,0},config.step_height+config.snap_distance+0.12,hit,collider.mask,id,true)&&hit.normal.y>=slope_cos){
            const double height=hit.point.y+collider.radius*(1/std::max(0.5,hit.normal.y)-1);
            if(ahead==0.0)center_height=height;
            if(ahead>0.0&&std::abs(height-center_height)>.06){step_edge=true;edge_height=std::abs(height-center_height);}
            if(height-foot<=config.step_height+0.01&&height>best){best=height;normal=hit.normal;}
        }
    }
    if(world_.simulation_settings.floor_enabled&&foot<=0.04&&best<0)best=0;
    if(!std::isfinite(best))return;
    const double difference=best-foot;
    if(difference < -config.snap_distance || (!previously_grounded&&difference < -0.045))return;
    if(step_edge||std::abs(difference)>.055||normal.y<.985){config.terrain_seconds=.4;config.terrain_stride_target=std::max(edge_height,std::abs(difference))>.20?.5:std::clamp(.6-1.8*std::max(0.0,.95-normal.y),.45,.6);}
    else config.terrain_seconds=std::max(0.0,config.terrain_seconds-seconds);
    const double desired_stride=config.terrain_seconds>0?config.terrain_stride_target:1.0;
    config.stride_scale+=(desired_stride-config.stride_scale)*(1-std::exp(-seconds*14));
    actor.position.y+=difference;body.velocity.y=0;config.grounded=true;config.ground_normal=normal;
}

void Runtime::place_locomotion_feet(double seconds){
    (void)seconds;foot_contacts_.clear();
    const auto controller=terrain_characters_.find(locomotion_entity_);
    if(controller==terrain_characters_.end())return;
    const auto active=world_.animation_clips.find(active_animation_id_);if(active==world_.animation_clips.end())return;
    auto found=world_.skeletons.find(active->second.skeleton_id);if(found==world_.skeletons.end())return;auto& skeleton=found->second;
    const auto& actor=world_.transforms.at(locomotion_entity_);
    struct Obstacle {V center,extents;std::array<V,3> basis;};std::vector<Obstacle> obstacles;
    for(const auto& [id,collider]:world_.colliders){
        if(id==locomotion_entity_||collider.trigger||collider.shape!=ColliderShape::box||!world_.transforms.contains(id)||(collider.layer&world_.colliders.at(locomotion_entity_).mask)==0U)continue;
        const auto& transform=world_.transforms.at(id);
        obstacles.push_back({add(transform.position,collider.world_up?collider.center_offset:rotated(collider.center_offset,transform.rotation)),collider.half_extents,{rotated({1,0,0},transform.rotation),rotated({0,1,0},transform.rotation),rotated({0,0,1},transform.rotation)}});
    }

    if(std::min({std::abs(actor.scale.x),std::abs(actor.scale.y),std::abs(actor.scale.z)})<1e-6||std::abs(actor.rotation.x)>.01||std::abs(actor.rotation.z)>.01)return;
    if(std::any_of(world_.physical_animation_bindings.begin(),world_.physical_animation_bindings.end(),[&](const auto& binding){return binding.skeleton_id==skeleton.id;}))return;
    // This initial implementation is deliberately limited to a verified humanoid
    // chain. It never guesses bones or changes an unrelated imported skeleton.
    std::array<std::array<std::size_t,3>,2> chains{};
    for(std::size_t side=0;side<2;++side)for(std::size_t part=0;part<3;++part){
        const std::string name=std::string("tc_")+(side==0?"l_":"r_")+(part==0?"thigh":part==1?"knee":"ankle");
        const auto bone=std::find_if(skeleton.joints.begin(),skeleton.joints.end(),[&](const auto& j){return j.name==name;});
        if(bone==skeleton.joints.end())return;chains[side][part]=static_cast<std::size_t>(bone-skeleton.joints.begin());
    }
    for(const auto& chain:chains)if(skeleton.joints[chain[1]].parent_index!=static_cast<int>(chain[0])||skeleton.joints[chain[2]].parent_index!=static_cast<int>(chain[1]))return;
    if(foot_placement_.initialized&&!foot_placement_.skin_id.empty()&&world_.skin_bindings.at(foot_placement_.skin_id).skeleton_id!=skeleton.id)foot_placement_=FootPlacementState{};
    if(active->second.reference_speed>0){
        for(const auto& chain:chains){
            const auto [thigh,knee,ankle]=chain;(void)knee;
            const V hip=position(skeleton.joints[thigh].world);V target=position(skeleton.joints[ankle].world);
            target.x=hip.x+(target.x-hip.x)*controller->second.stride_scale;
            target.z=hip.z+(target.z-hip.z)*controller->second.stride_scale;
            const auto orientation=skeleton.joints[ankle].world;double unused=0;
            solve_leg(skeleton,chain,target,unused);
            auto& foot=skeleton.joints[ankle].world;
            for(int r=0;r<3;++r)for(int c=0;c<3;++c)foot[r*4+c]=orientation[r*4+c];
            descendants(skeleton,ankle);
            for(const auto index:chain){auto& bone=skeleton.joints[index];
                if(bone.parent_index>=0)bone.local=product(bone.world,inverse_rigid(skeleton.joints[static_cast<std::size_t>(bone.parent_index)].world));
            }
        }
    }
    auto& cache=foot_placement_;
    if(!cache.initialized){
        cache.initialized=true;
        const auto skin=std::find_if(world_.skin_bindings.begin(),world_.skin_bindings.end(),[&](const auto& item){return item.second.skeleton_id==skeleton.id;});
        if(skin==world_.skin_bindings.end())return;
        const auto& binding=skin->second;cache.skin_id=skin->first;
        std::vector<float> rest,weights;std::vector<std::uint32_t> offsets,indices;
        if(!read_asset(world_,binding.rest_positions_asset,rest,binding.vertex_count*3)||rest.size()!=binding.vertex_count*3||
           !read_asset(world_,binding.influence_offsets_asset,offsets,binding.vertex_count+1)||offsets.size()!=binding.vertex_count+1||
           !read_asset(world_,binding.joint_indices_asset,indices,binding.vertex_count*binding.maximum_influences)||
           !read_asset(world_,binding.weights_asset,weights,binding.vertex_count*binding.maximum_influences)||indices.size()!=weights.size()||offsets.back()!=indices.size()||
           !read_asset(world_,binding.inverse_bind_asset,cache.inverse_bind,binding.joint_ids.size()*16)||cache.inverse_bind.size()!=binding.joint_ids.size()*16)return;
        std::array<std::vector<SoleVertex>,2> candidates;
        for(std::size_t v=0;v<binding.vertex_count;++v){
            if(offsets[v]>offsets[v+1]||offsets[v+1]>indices.size())return;
            SoleVertex vertex{{rest[v*3],rest[v*3+1],rest[v*3+2]}, {}};std::array<double,2> foot_weights{};
            for(std::size_t k=offsets[v];k<offsets[v+1];++k){
                if(indices[k]>=binding.joint_ids.size()||!std::isfinite(weights[k])||weights[k]<0)return;
                vertex.influences.emplace_back(indices[k],weights[k]);const auto& name=binding.joint_ids[indices[k]];
                for(std::size_t side=0;side<2;++side){const auto tag=std::string("tc_")+(side==0?"l_":"r_");if(name.find(tag+"ankle")!=std::string::npos||name.find(tag+"ball")!=std::string::npos||name.find(tag+"toe")!=std::string::npos)foot_weights[side]+=weights[k];}
            }
            for(std::size_t side=0;side<2;++side)if(foot_weights[side]>.7)candidates[side].push_back(vertex);
        }
        for(std::size_t side=0;side<2;++side){
            double bottom=std::numeric_limits<double>::infinity();for(const auto& v:candidates[side])bottom=std::min(bottom,v.rest.y);
            for(const auto& v:candidates[side])if(v.rest.y<=bottom+0.015)cache.soles[side].push_back(v);
        }
    }
    if(cache.soles[0].empty()||cache.soles[1].empty())return;
    std::vector<Matrix4> palette;std::string error;
    auto samples=[&](std::size_t side){
        std::vector<V> points;
        if(!build_skin_matrix_palette_from_values(world_,cache.skin_id,cache.inverse_bind,palette,error))return points;
        const auto rotation=yaw(actor.rotation.y);
        for(const auto& v:cache.soles[side]){V p{};double total=0;for(const auto& [joint,weight]:v.influences){p=add(p,mul(point(v.rest,palette[joint]),weight));total+=weight;}if(total>1e-8){p=mul(p,1/total);p={p.x*actor.scale.x,p.y*actor.scale.y,p.z*actor.scale.z};points.push_back(add(point(p,rotation),actor.position));}}
        return points;
    };
    const auto surface=[&](V p,PhysicsRayHit& hit){
        const double high=controller->second.step_height+0.35;
        if(raycast({p.x,p.y+high,p.z},{0,-1,0},high+0.8,hit,world_.colliders.at(locomotion_entity_).mask,locomotion_entity_,true)&&hit.normal.y>=std::cos(controller->second.maximum_slope*0.017453292519943295)&&hit.point.y<=p.y+controller->second.step_height+.06)return true;
        if(world_.simulation_settings.floor_enabled&&p.y>-0.2){hit={0,{p.x,0,p.z},{0,1,0},p.y};return true;}return false;
    };
    const auto to_model=[&](V p){p=point(sub(p,actor.position),yaw(-actor.rotation.y));return V{p.x/actor.scale.x,p.y/actor.scale.y,p.z/actor.scale.z};};
    const double duration=(active->second.end_frame-active->second.start_frame)/active->second.frame_rate;
    const bool allowed=controller->second.grounded&&active_animation_id_.find("jump")==std::string::npos&&active_animation_id_.find("fall")==std::string::npos;
    if(cache.root_initialized&&allowed)cache.visual_root_offset+=cache.previous_root_y-actor.position.y;
    cache.previous_root_y=actor.position.y;cache.root_initialized=true;
    cache.visual_root_offset=std::clamp(cache.visual_root_offset,-.3,.3)*std::exp(-std::max(0.0,seconds)*10);
    const auto hip_bone=std::find_if(skeleton.joints.begin(),skeleton.joints.end(),[](const auto& j){return j.name=="tc_hips";});
    if(hip_bone!=skeleton.joints.end()){
        hip_bone->world[13]+=cache.visual_root_offset;
        descendants(skeleton,static_cast<std::size_t>(hip_bone-skeleton.joints.begin()));
    }
    double pelvis_drop=0.0;
    for(std::size_t side=0;side<2;++side){
        auto points=samples(side);if(points.empty())continue;
        V center{};for(const auto p:points)center=add(center,p);center=mul(center,1.0/static_cast<double>(points.size()));
        const double phase=duration>0?std::fmod(animation_time_seconds_/duration+(side==0?0:.5),1.0):0;
        const bool desired_contact=allowed&&(active->second.reference_speed<=0||phase<active->second.stance_fraction);
        const auto begin_release=[&](){if(cache.locked[side]){cache.release_anchors[side]=cache.anchors[side];cache.release_age[side]=0;}cache.locked[side]=false;};
        if(!desired_contact){begin_release();cache.released[side]=false;}
        else if(!cache.released[side]&&!cache.locked[side]){cache.anchors[side]=center;cache.locked[side]=true;cache.orientation_initialized[side]=false;}
        if(cache.locked[side]){
            const auto [thigh,knee,ankle]=chains[side];(void)knee;
            const V hip=add(point(position(skeleton.joints[thigh].world),yaw(actor.rotation.y)),actor.position);
            const V foot=add(point(position(skeleton.joints[ankle].world),yaw(actor.rotation.y)),actor.position);
            const V target=add(foot,{cache.anchors[side].x-center.x,0,cache.anchors[side].z-center.z});
            if(std::hypot(target.x-hip.x,target.z-hip.z)>.52){begin_release();cache.released[side]=true;}
        }
        cache.release_age[side]+=std::max(0.0,seconds);
        const bool anticipate=allowed&&active->second.reference_speed>0.0&&phase>.78;
        if(!cache.locked[side]&&!anticipate)continue;
        const V horizontal=cache.locked[side]?V{cache.anchors[side].x-center.x,0,cache.anchors[side].z-center.z}:V{};
        double gap=std::numeric_limits<double>::infinity();V predicted_normal{0,1,0};
        for(auto p:points){p=add(p,horizontal);PhysicsRayHit hit;if(surface(p,hit)&&p.y-hit.point.y<gap){gap=p.y-hit.point.y;predicted_normal=hit.normal;}}
        if(!std::isfinite(gap))continue;
        const auto [thigh,knee,ankle]=chains[side];
        const V hip=position(skeleton.joints[thigh].world),bend=position(skeleton.joints[knee].world),foot=position(skeleton.joints[ankle].world);
        const auto original=skeleton.joints[ankle].world;
        const V model_normal=point(predicted_normal,yaw(-actor.rotation.y));
        auto& foot_matrix=skeleton.joints[ankle].world;
        if(cache.locked[side]&&cache.orientation_initialized[side])copy_rotation(foot_matrix,product(foot_basis(cache.plant_yaws[side],cache.plant_normals[side]),yaw(-actor.rotation.y)));
        else turn(foot_matrix,{foot_matrix[4],foot_matrix[5],foot_matrix[6]},model_normal);
        descendants(skeleton,ankle);
        const auto tilted=samples(side);V tilted_center{};
        for(const auto p:tilted)tilted_center=add(tilted_center,p);
        tilted_center=mul(tilted_center,1.0/static_cast<double>(tilted.size()));
        const V planned_horizontal=cache.locked[side]?V{cache.anchors[side].x-tilted_center.x,0,cache.anchors[side].z-tilted_center.z}:V{};
        gap=std::numeric_limits<double>::infinity();
        for(auto p:tilted){p=add(p,planned_horizontal);PhysicsRayHit hit;if(surface(p,hit))gap=std::min(gap,p.y-hit.point.y);}
        skeleton.joints[ankle].world=original;descendants(skeleton,ankle);
        if(!std::isfinite(gap))continue;
        const V foot_world=add(point(foot,yaw(actor.rotation.y)),actor.position);
        // Sole vertices can retain a small shin influence. Reserve reach for
        // their measured deformed extent, including the actual ankle tilt.
        const double vertical=(.003-gap)*(gap>.003?1.25:1.0);
        const V target=to_model(add(foot_world,add(planned_horizontal,{0,vertical,0})));
        const double reach=(length(sub(bend,hip))+length(sub(foot,bend)))*.96;
        const double planar=(target.x-hip.x)*(target.x-hip.x)+(target.z-hip.z)*(target.z-hip.z);
        const double down=std::sqrt(std::max(.01,reach*reach-planar));
        pelvis_drop=std::max(pelvis_drop,hip.y-target.y-down+.045+.1*std::sqrt(std::max(0.0,1-predicted_normal.y*predicted_normal.y)));
    }
    const double drop=std::clamp(pelvis_drop,0.0,.42);
    cache.pelvis_drop+=std::clamp((drop-cache.pelvis_drop)*(1-std::exp(-std::max(0.0,seconds)*35)),-2.4*seconds,2.4*seconds);
    if(cache.pelvis_drop>1e-6){
        const auto hips=std::find_if(skeleton.joints.begin(),skeleton.joints.end(),[](const auto& j){return j.name=="tc_hips";});
        if(hips!=skeleton.joints.end()){hips->world[13]-=cache.pelvis_drop;descendants(skeleton,static_cast<std::size_t>(hips-skeleton.joints.begin()));}
    }
    if(hip_bone!=skeleton.joints.end()){
        double height=hip_bone->world[13]*actor.scale.y+actor.position.y;
        if(allowed&&cache.pelvis_initialized)height=cache.previous_pelvis_y+std::clamp(height-cache.previous_pelvis_y,-2.4*seconds,2.4*seconds);
        hip_bone->world[13]=(height-actor.position.y)/actor.scale.y;
        descendants(skeleton,static_cast<std::size_t>(hip_bone-skeleton.joints.begin()));
        cache.previous_pelvis_y=height;cache.pelvis_initialized=true;
    }
    for(std::size_t side=0;side<2;++side){
        auto points=samples(side);if(points.empty())continue;
        V center{};for(const auto p:points)center=add(center,p);center=mul(center,1.0/static_cast<double>(points.size()));
        if(cache.locked[side]){
            const V anchor_delta{cache.anchors[side].x-center.x,0,cache.anchors[side].z-center.z};
            double gap=std::numeric_limits<double>::infinity(),tilt_margin=0;
            for(auto p:points){p=add(p,anchor_delta);PhysicsRayHit hit;if(surface(p,hit)){gap=std::min(gap,p.y-hit.point.y);tilt_margin=std::max(tilt_margin,.1*std::sqrt(std::max(0.0,1-hit.normal.y*hit.normal.y)));}}
            const auto [thigh,knee,ankle]=chains[side];
            const V hip=position(skeleton.joints[thigh].world),bend=position(skeleton.joints[knee].world),foot=position(skeleton.joints[ankle].world);
            const V foot_world=add(point(foot,yaw(actor.rotation.y)),actor.position);
            const V target=to_model(add(foot_world,add(anchor_delta,{0,.003-gap-tilt_margin,0})));
            if(std::isfinite(gap)&&length(sub(target,hip))>length(sub(bend,hip))+length(sub(foot,bend))-.003){
                cache.release_anchors[side]=cache.anchors[side];cache.release_age[side]=0;
                cache.locked[side]=false;cache.released[side]=true;
            }
        }
        bool planted=cache.locked[side];
        const double release_phase=std::clamp(cache.release_age[side]/.16,0.0,1.0);
        const double release_weight=1.0-release_phase*release_phase*(3-2*release_phase);
        V horizontal{};
        if(planted)horizontal={cache.anchors[side].x-center.x,0,cache.anchors[side].z-center.z};
        else if(release_phase<1.0)horizontal=mul({cache.release_anchors[side].x-center.x,0,cache.release_anchors[side].z-center.z},release_weight);
        double lowest=std::numeric_limits<double>::infinity();V normal{0,1,0};bool grounded=false;
        for(auto p:points){p=add(p,horizontal);PhysicsRayHit hit;if(surface(p,hit)){const double gap=p.y-hit.point.y;if(gap<lowest){lowest=gap;normal=hit.normal;}grounded=true;}}
        double correction=0,reach_limit=0;
        if(grounded&&(allowed||lowest<0)){
            const double clearance=planted?.003:(release_phase<1.0?.003+.08*std::sin(3.14159265358979323846*release_phase):.035);
            correction=std::clamp(clearance-lowest,-.35,.35);
            if(!planted)correction=std::max(0.0,correction);
            const auto [thigh,knee,ankle]=chains[side];
            const auto solve=[&](V target){solve_leg(skeleton,chains[side],target,reach_limit);};
            const auto actor_rotation=yaw(actor.rotation.y);
            const V foot_world=add(point(position(skeleton.joints[ankle].world),actor_rotation),actor.position);
            const auto authored_orientation=skeleton.joints[ankle].world;
            solve(to_model(add(foot_world,add(horizontal,{0,correction,0}))));
            auto& initial_foot=skeleton.joints[ankle].world;
            for(int r=0;r<3;++r)for(int c=0;c<3;++c)initial_foot[r*4+c]=authored_orientation[r*4+c];
            descendants(skeleton,ankle);
            {
                auto& m=skeleton.joints[ankle].world;
                if(planted){
                    if(!cache.orientation_initialized[side]){
                        const auto world_orientation=product(authored_orientation,yaw(actor.rotation.y));
                        cache.plant_yaws[side]=std::atan2(world_orientation[8],world_orientation[10])*57.29577951308232;
                        cache.plant_normals[side]=normal;cache.orientation_initialized[side]=true;
                    }
                    copy_rotation(m,product(foot_basis(cache.plant_yaws[side],cache.plant_normals[side]),yaw(-actor.rotation.y)));
                }else if(allowed&&release_phase<1.0&&cache.orientation_initialized[side]){
                    const auto world_orientation=product(authored_orientation,yaw(actor.rotation.y));
                    const double next_yaw=std::atan2(world_orientation[8],world_orientation[10])*57.29577951308232;
                    const double blend=1-release_weight;
                    const double heading=cache.plant_yaws[side]+std::remainder(next_yaw-cache.plant_yaws[side],360.0)*blend;
                    const V up=unit(add(mul(cache.plant_normals[side],1-blend),mul(V{world_orientation[4],world_orientation[5],world_orientation[6]},blend)));
                    copy_rotation(m,product(foot_basis(heading,up),yaw(-actor.rotation.y)));
                }
                descendants(skeleton,ankle);
                const auto orientation=m;
                // Tilt changes the sole pivot; re-solve the leg instead of
                // translating the ankle independently and stretching the shin.
                for(int iteration=0;iteration<4;++iteration){
                    points=samples(side);V measured{};double gap=std::numeric_limits<double>::infinity();
                    for(const auto p:points){measured=add(measured,p);PhysicsRayHit hit;if(surface(p,hit))gap=std::min(gap,p.y-hit.point.y);}
                    if(!std::isfinite(gap))break;
                    measured=mul(measured,1.0/static_cast<double>(points.size()));
                    const V desired_center=planted?cache.anchors[side]:add(center,horizontal);
                    const double vertical=planted?clearance-gap:std::max(0.0,clearance-gap);
                    const V shift{desired_center.x-measured.x,std::clamp(vertical,-.15,.15),desired_center.z-measured.z};
                    if(length(shift)<.00025)break;
                    const V current=add(point(position(skeleton.joints[ankle].world),actor_rotation),actor.position);
                    solve(to_model(add(current,shift)));
                    auto& corrected=skeleton.joints[ankle].world;
                    for(int row=0;row<3;++row)for(int column=0;column<3;++column)corrected[row*4+column]=orientation[row*4+column];
                    descendants(skeleton,ankle);
                }
            }
            if(!cache.previous_sole_points[side].empty()&&seconds>0){
                const auto& previous=cache.previous_sole_points[side];V old_center{};
                for(const auto p:previous)old_center=add(old_center,p);old_center=mul(old_center,1.0/static_cast<double>(previous.size()));
                points=samples(side);V desired{};for(const auto p:points)desired=add(desired,p);desired=mul(desired,1.0/static_cast<double>(points.size()));
                const double maximum=6.0*seconds;
                const V travel=sub(desired,old_center);const double distance=length(travel);
                if(distance>maximum&&!(planted&&cache.previous_planted[side])){
                    V limited=add(old_center,mul(travel,maximum/distance));
                    // If a riser blocks the bounded path, lift before advancing
                    // horizontally. Do not teleport the swing foot onto it.
                    double gap=std::numeric_limits<double>::infinity();
                    for(auto p:points){p=add(p,sub(limited,desired));PhysicsRayHit hit;if(surface(p,hit))gap=std::min(gap,p.y-hit.point.y);}
                    if(gap<.003){
                        const double required=.003-gap;
                        if(limited.y+required-old_center.y>maximum){limited.x=old_center.x;limited.z=old_center.z;limited.y=old_center.y+maximum;}
                        else limited.y+=required;
                    }
                    const auto orientation=skeleton.joints[ankle].world;
                    const V current=add(point(position(skeleton.joints[ankle].world),actor_rotation),actor.position);
                    solve(to_model(add(current,sub(limited,desired))));
                    copy_rotation(skeleton.joints[ankle].world,orientation);descendants(skeleton,ankle);
                    if(planted){planted=false;cache.locked[side]=false;cache.released[side]=false;}
                }
            }
        }
        points=samples(side);center={};double minimum=std::numeric_limits<double>::infinity(),maximum=-minimum;
        for(const auto p:points){center=add(center,p);PhysicsRayHit hit;if(surface(p,hit)){minimum=std::min(minimum,p.y-hit.point.y);maximum=std::max(maximum,p.y-hit.point.y);}}
        center=mul(center,1.0/static_cast<double>(points.size()));
        double vertex_speed=0;
        if(planted&&cache.previous_planted[side]&&seconds>0&&cache.previous_sole_points[side].size()==points.size()){
            for(std::size_t i=0;i<points.size();++i)vertex_speed=std::max(vertex_speed,std::hypot(points[i].x-cache.previous_sole_points[side][i].x,points[i].z-cache.previous_sole_points[side][i].z)/seconds);
        }
        double penetration=0;
        for(const auto p:points)for(const auto& obstacle:obstacles){const auto relative=sub(p,obstacle.center);
            const double depth=std::min({obstacle.extents.x-std::abs(dot(relative,obstacle.basis[0])),obstacle.extents.y-std::abs(dot(relative,obstacle.basis[1])),obstacle.extents.z-std::abs(dot(relative,obstacle.basis[2]))});
            penetration=std::max(penetration,depth);
        }
        cache.previous_sole_points[side]=points;cache.previous_planted[side]=planted;
        if(std::isfinite(minimum))foot_contacts_.push_back({side==0?"left":"right",points.size(),center,minimum,maximum,planted,correction,reach_limit,cache.pelvis_drop,vertex_speed,penetration});
    }
}
} // namespace tc::runtime
