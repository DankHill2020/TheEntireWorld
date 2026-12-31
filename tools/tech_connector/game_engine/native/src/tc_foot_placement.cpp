// Terrain support and measured-sole foot placement. Legacy characters opt out.
#include "tc_runtime_core.h"
#include <algorithm>
#include <cmath>
#include <cctype>
#include <map>
#include <string_view>
#include <type_traits>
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
using AffectedJoints = std::unordered_map<std::size_t, std::vector<std::size_t>>;

void cache_descendants(const Skeleton& rig, AffectedJoints& result, std::size_t root) {
    auto& children = result[root];
    std::vector<bool> affected(rig.joints.size());
    affected[root] = true;
    for (std::size_t i = root + 1; i < rig.joints.size(); ++i) {
        const int parent = rig.joints[i].parent_index;
        if (parent >= 0 && affected[parent]) {
            affected[i] = true;
            children.push_back(i);
        }
    }
}
void descendants(Skeleton& skeleton,const AffectedJoints& affected,std::size_t root){
    for(const auto index:affected.at(root)){
        auto& joint=skeleton.joints[index];
        joint.world=product(joint.local,skeleton.joints[joint.parent_index].world);
    }
}
void solve_two_bone(Skeleton& skeleton,const AffectedJoints& affected,const std::array<std::size_t,3>& chain,V target,
               double& reach_limit, std::optional<V> bend_hint = std::nullopt,
               std::optional<double> minimum_bend = std::nullopt){
    const auto [thigh,knee,ankle]=chain;
    const V hip=position(skeleton.joints[thigh].world),bend=position(skeleton.joints[knee].world),foot=position(skeleton.joints[ankle].world);
    const double a=length(sub(bend,hip)),b=length(sub(foot,bend));
    reach_limit=std::max(reach_limit,length(sub(target,hip))-a-b);
    const V axis=unit(sub(target,hip));const double reach=std::clamp(length(sub(target,hip)),std::abs(a-b)+1e-5,a+b-1e-5);target=add(hip,mul(axis,reach));
    const double along=(a*a+reach*reach-b*b)/(2*reach),height=std::sqrt(std::max(0.0,a*a-along*along));
    const auto old_axis=unit(sub(foot,hip));
    const auto authored=sub(sub(bend,hip),mul(old_axis,dot(sub(bend,hip),old_axis)));
    const V forward=bend_hint.value_or(length(authored)>1e-4?unit(authored):V{0,0,1});
    V pole=unit(sub(forward,mul(axis,dot(forward,axis))),unit(cross({1,0,0},axis)));
    if (minimum_bend && hip.y + along*axis.y + height*pole.y < *minimum_bend) {
        // The possible knee positions form a circle around the limb axis.
        // Take the closest point on its clear arc, preserving both lengths.
        const V lift = sub({0,1,0},mul(axis,axis.y));
        const double available = length(lift) * height;
        if (available > 1.e-8) {
            const V up = unit(lift);
            const double amount = std::clamp((*minimum_bend-hip.y-along*axis.y)/available,-1.0,1.0);
            const V tangent = unit(sub(pole,mul(up,dot(pole,up))),cross(axis,up));
            pole = add(mul(up,amount),mul(tangent,std::sqrt(std::max(0.0,1-amount*amount))));
        }
    }
    const V desired_knee=add(add(hip,mul(axis,along)),mul(pole,height));
    turn(skeleton.joints[thigh].world,sub(bend,hip),sub(desired_knee,hip));descendants(skeleton,affected,thigh);
    const V new_knee=position(skeleton.joints[knee].world),new_foot=position(skeleton.joints[ankle].world);
    turn(skeleton.joints[knee].world,sub(new_foot,new_knee),sub(target,new_knee));descendants(skeleton,affected,knee);
}
template<class T> bool read_asset(const World& world,const std::string& id,std::vector<T>& out,std::size_t maximum){
    const auto asset=world.assets.find(id);if(asset==world.assets.end())return false;
    std::ifstream stream(asset->second.source,std::ios::binary|std::ios::ate);if(!stream)return false;
    const auto bytes=stream.tellg();if(bytes<0||static_cast<std::uint64_t>(bytes)%sizeof(T)!=0||static_cast<std::uint64_t>(bytes)/sizeof(T)>maximum)return false;
    out.resize(static_cast<std::size_t>(bytes)/sizeof(T));stream.seekg(0);stream.read(reinterpret_cast<char*>(out.data()),static_cast<std::streamsize>(out.size()*sizeof(T)));return static_cast<bool>(stream);
}

Matrix4 axes(V right,V up,V forward){
    return {right.x,right.y,right.z,0,up.x,up.y,up.z,0,forward.x,forward.y,forward.z,0,0,0,0,1};
}
Matrix4 support_frame(const Transform& t){
    const auto& r=t.rotation;
    auto m=axes(rotated({1,0,0},r),rotated({0,1,0},r),rotated({0,0,1},r));
    m[12]=t.position.x;m[13]=t.position.y;m[14]=t.position.z;
    return m;
}

// The renderer applies scale, roll, pitch, then yaw. Work in metres with
// the root conversion applied and yaw left to the existing locomotion math.
Matrix4 import_basis(const Transform& t){
    const double a=t.rotation.z*.017453292519943295,c=std::cos(a),s=std::sin(a);
    const TcGraphVector3 pitch{t.rotation.x,0,0};
    return axes(mul(rotated({c,s,0},pitch),t.scale.x),mul(rotated({-s,c,0},pitch),t.scale.y),
                mul(rotated({0,0,1},pitch),t.scale.z));
}
Matrix4 inverse_basis(const Matrix4& m){
    const V x{m[0],m[1],m[2]},y{m[4],m[5],m[6]},z{m[8],m[9],m[10]};
    const double det=dot(x,cross(y,z));
    if(!std::isfinite(det)||std::abs(det)<=1e-8*length(x)*length(y)*length(z))return {};
    return inverse_rigid(axes(mul(cross(y,z),1/det),mul(cross(z,x),1/det),mul(cross(x,y),1/det)));
}
struct MetricPose {
    Skeleton& rig;
    Matrix4 restore;
    MetricPose(Skeleton& skeleton,const Matrix4& basis):rig(skeleton),restore(inverse_basis(basis)){
        for(auto& j:rig.joints)j.world=product(j.world,basis);
    }
    ~MetricPose(){
        for(auto& j:rig.joints)j.world=product(j.world,restore);
    }
};

// Derive the foot's forward direction from a direct toe or ball when the
// rig supplies one. Rolled bones have no standard local forward axis.
double foot_heading(const Skeleton& rig,std::size_t ankle,const Matrix4& basis,
                    const std::vector<Matrix4>* rest,double fallback){
    const V origin=position(rest?(*rest)[ankle]:rig.joints[ankle].world);
    std::optional<double> heading;
    for(std::size_t i=ankle+1;i<rig.joints.size();++i){
        const auto& joint=rig.joints[i];
        if(joint.parent_index!=static_cast<int>(ankle))continue;
        std::string name=joint.name;
        std::transform(name.begin(),name.end(),name.begin(),[](unsigned char c){return static_cast<char>(std::tolower(c));});
        if(name.find("toe")==std::string::npos&&name.find("ball")==std::string::npos)continue;
        if(heading)return fallback;
        const V toe=position(rest?(*rest)[i]:joint.world);
        const V direction=point(sub(toe,origin),basis);
        if(std::hypot(direction.x,direction.z)<.45*length(direction))return fallback;
        heading=std::atan2(direction.x,direction.z)*57.29577951308232;
    }
    return heading.value_or(fallback);
}

// Fit the measured contact patch, not a model-space bone axis. A shoe can
// have a heel rise or an animated toe independent of the ankle transform.
V sole_normal(const std::vector<V>& points,V center,V fallback){
    double xx=0,xz=0,zz=0,xy=0,zy=0;
    for(const auto& p:points){
        const auto r=sub(p,center);
        xx+=r.x*r.x;xz+=r.x*r.z;zz+=r.z*r.z;xy+=r.x*r.y;zy+=r.z*r.y;
    }
    const double det=xx*zz-xz*xz;
    if(det<1.e-12)return fallback;
    return unit({(xz*zy-zz*xy)/det,1,(xz*xy-xx*zy)/det});
}

// Reconstruct the imprint from the deformed sole, in the tangent frame of
// the supporting collider. The ankle pivot need not be centered in the boot.
struct Footprint {
    V center{}, normal{}, forward{};
    double width{}, length{};
};

template<class Probe>
std::optional<Footprint> measure_footprint(const std::vector<V>& points, double heading,
                                          const PhysicsRayHit& support, const Probe& surface) {
    const auto basis = foot_basis(heading, support.normal);
    const V right{basis[0], basis[1], basis[2]};
    const V forward{basis[8], basis[9], basis[10]};
    double x0 = std::numeric_limits<double>::infinity(), x1 = -x0;
    double z0 = x0, z1 = -x0;
    for (const V p : points) {
        PhysicsRayHit hit;
        // A sole can straddle a ledge, a gap or two different materials.
        // Exclude points above the lower storey and the lifted toe.
        if (!surface(p, hit) || hit.entity != support.entity || p.y - hit.point.y > .025) continue;
        const V delta = sub(hit.point, support.point);
        const double x = dot(delta, right), z = dot(delta, forward);
        x0 = std::min(x0, x);
        x1 = std::max(x1, x);
        z0 = std::min(z0, z);
        z1 = std::max(z1, z);
    }
    if (x1 - x0 <= 1.e-6 || z1 - z0 <= 1.e-6) return std::nullopt;
    const V center = add(support.point, add(mul(right, .5 * (x0+x1)), mul(forward, .5 * (z0+z1))));
    PhysicsRayHit hit;
    if (!surface(center, hit) || hit.entity != support.entity || std::abs(hit.point.y-center.y) > .025)
        return std::nullopt;
    const auto aligned = foot_basis(heading, hit.normal);
    return Footprint{hit.point, hit.normal, {aligned[8], aligned[9], aligned[10]}, x1-x0, z1-z0};
}

std::string anatomical_name(std::string_view leaf) {
    const auto split = leaf.find_last_of(":|");
    if (split != std::string_view::npos) leaf.remove_prefix(split + 1);
    std::string name;
    for (const unsigned char ch : leaf)
        if (std::isalnum(ch)) name.push_back(static_cast<char>(std::tolower(ch)));
    if (name.starts_with("tc")) name.erase(0, 2);
    return name;
}

bool find_limb_chains(const Skeleton& skeleton, Skeleton::LegChains& chains, bool arms = false) {
    if (!arms && skeleton.foot_lock_chains) {
        chains = *skeleton.foot_lock_chains;
        return skeleton.valid_leg_chains(chains);
    }
    const auto count=skeleton.joints.size();
    for(auto& leg:chains)leg.fill(count);
    for(std::size_t i=0;i<count;++i){
        const auto name = anatomical_name(skeleton.joints[i].name);
        for(std::size_t side=0;side<2;++side){
            const std::string tag=side==0?"l":"r",full=side==0?"left":"right";
            const auto matches=[&](const std::string& joint){
                return name==tag+joint||name==joint+tag||name==full+joint||name==joint+full;
            };
            const int part = arms ?
                (matches("upperarm") || matches("arm") ? 0 :
                 matches("forearm") || matches("lowerarm") || matches("elbow") ? 1 :
                 matches("hand") || matches("wrist") ? 2 : -1) :
                           matches("thigh")||matches("upleg")||matches("upperleg")?0:
                           matches("knee")||matches("leg")||matches("calf")||matches("lowerleg")||matches("shin")?1:
                           matches("ankle")||matches("foot")?2:-1;
            if(part<0)continue;
            auto& slot=chains[side][part];
            if(slot!=count)return false;
            slot=i;
        }
    }
    if (arms) {
        for (const auto& [upper, elbow, hand] : chains)
            if (upper >= elbow || elbow >= hand || hand >= count ||
                skeleton.joints[hand].parent_index != static_cast<int>(elbow) ||
                skeleton.joints[elbow].parent_index != static_cast<int>(upper)) return false;
        return chains[0][0] != chains[1][0];
    }
    return skeleton.valid_leg_chains(chains);
}

// Leg pivots can sit on a separate branch below a spine joint. Translate
// the anatomical pelvis so the torso and legs stay together. A pivot that
// returns to a previous bind position after an offset also identifies this
// hierarchy on rigs with opaque joint names.
std::size_t pelvis_for_legs(const Skeleton& rig, const Skeleton::LegChains& legs,
                            const std::vector<Matrix4>& rest) {
    const int parent = rig.joints[legs[0][0]].parent_index;
    const auto pivot = position(rest[parent]);
    const double tolerance = 0.01 * length(sub(position(rest[legs[0][0]]),position(rest[legs[1][0]])));
    int root = parent;
    bool offset = false;
    for (int i = parent; i >= 0; i = rig.joints[i].parent_index) {
        std::string_view name = rig.joints[i].name;
        const auto split = name.find_last_of(":|");
        if (split != std::string_view::npos) name.remove_prefix(split + 1);
        if (name == "pelvis" || name == "Pelvis" || name == "Hips" || name == "hips" || name == "tc_hips")
            return static_cast<std::size_t>(i);
        if (length(sub(position(rest[i]),pivot)) > tolerance) offset = true;
        else if (offset && root == parent) root = i;
    }
    return static_cast<std::size_t>(root);
}

// Constituent meshes of a posed character share its transform and skeleton.
// Exclude offset props, even if they reference the same rig.
std::vector<std::string> character_skins(const World& world, EntityId actor, const Skeleton& rig) {
    std::vector<std::string> skins;
    for(const auto& [id,render]:world.renderables){
        const auto attachment=world.attachments.find(id);
        if(id!=actor&&(attachment==world.attachments.end()||attachment->second.parent!=actor))continue;
        const auto binding=world.skin_bindings.find(render.skin_binding);
        if(binding==world.skin_bindings.end()||binding->second.skeleton_id!=rig.id)continue;
        if(id!=actor){
            // Offset props have their own model transform, not the body's.
            const auto& local=attachment->second;
            if(!local.inherit_rotation||length(local.local_position)>1.e-6||
               local.local_rotation.x!=0||local.local_rotation.y!=0||local.local_rotation.z!=0)continue;
        }
        skins.push_back(render.skin_binding);
    }
    std::sort(skins.begin(),skins.end());
    skins.erase(std::unique(skins.begin(),skins.end()),skins.end());
    return skins;
}

// A reduced physics rig does not model fingertips, shoes or clothing. Cache
// representative skin points once, in bone space, outside the gameplay tick when authored.
template<class Cache>
bool fit_fallen_skin(const World& world, EntityId actor, const Skeleton& rig,
                           const Matrix4& basis, Cache& cache) {
    Skeleton::LegChains legs, arms;
    if (!find_limb_chains(rig,legs)) return false;
    const bool has_arms = find_limb_chains(rig,arms,true);
    std::vector<Matrix4> rest;
    cache.limbs.resize(rig.joints.size());
    for (const auto& joint : rig.joints) {
        const auto index = rest.size();
        if (joint.parent_index >= static_cast<int>(index)) return false;
        rest.push_back(product(joint.rest_local, joint.parent_index < 0 ? basis : rest[joint.parent_index]));
        if (joint.parent_index >= 0) cache.limbs[index] = cache.limbs[joint.parent_index];
        for (std::size_t leg=0; leg<(has_arms ? 4u : 2u); ++leg) {
            const auto pivot = leg < 2 ? legs[leg][0] : arms[leg-2][0];
            if (index != pivot) continue;
            cache.pivots[leg] = index;
            cache.limbs[index] = static_cast<std::uint8_t>(leg+1);
        }
    }
    const auto pelvis = pelvis_for_legs(rig,legs,rest);
    cache.height = length(sub(position(rest[pelvis]),position(rest[legs[0][2]])));
    if (!std::isfinite(cache.height) || cache.height < 1.e-4) return false;
    std::unordered_set<std::uint64_t> patches;
    std::unordered_map<std::uint64_t,std::size_t> bins;
    for (const auto& key : character_skins(world,actor,rig)) {
        const auto& binding = world.skin_bindings.at(key);
        std::vector<std::size_t> joints;
        for (const auto& id : binding.joint_ids) {
            const auto it = rig.joint_indices.find(id);
            if (it==rig.joint_indices.end() || it->second>=rest.size()) return false;
            joints.push_back(it->second);
        }
        const auto count = binding.vertex_count;
        std::vector<std::uint32_t> indices, offsets;
        std::vector<float> weights, vertices, values;
        if (!read_asset(world,binding.joint_indices_asset,indices,count*binding.maximum_influences) ||
            !read_asset(world,binding.influence_offsets_asset,offsets,count+1) ||
            offsets.size()!=count+1 || offsets.front()!=0 || offsets.back()!=indices.size() ||
            !read_asset(world,binding.weights_asset,weights,indices.size()) || weights.size()!=indices.size() ||
            !read_asset(world,binding.rest_positions_asset,vertices,count*3) || vertices.size()!=count*3 ||
            !read_asset(world,binding.inverse_bind_asset,values,joints.size()*16) || values.size()!=joints.size()*16)
            return false;
        std::vector<Matrix4> inverse(joints.size());
        for (std::size_t i=0; i<inverse.size(); ++i) std::copy_n(values.begin()+16*i,16,inverse[i].begin());
        for (std::size_t v=0; v<count; ++v) {
            const auto start = offsets[v], end = offsets[v+1];
            if (end < start || end > indices.size()) return false;
            const V p{vertices[v*3], vertices[v*3+1], vertices[v*3+2]};
            V bind{};
            double sum=0, peak=0;
            std::size_t owner=0;
            for (auto i=start; i<end; ++i) {
                if (indices[i]>=joints.size() || !std::isfinite(weights[i]) || weights[i]<0) return false;
                const auto j = joints[indices[i]];
                const auto local = point(p,inverse[indices[i]]);
                bind = add(bind,mul(point(local,rest[j]),weights[i]));
                if (weights[i]>peak) { peak=weights[i]; owner=j; }
                sum += weights[i];
            }
            if (!std::isfinite(dot(bind,bind))) return false;
            // Sample in rest space. Keep both sides of a joint boundary.
            const auto cell = [&](double x) {
                return static_cast<std::uint64_t>(std::clamp(std::floor(80*x/(sum*cache.height)) + 32768,0.,65535.));
            };
            if (sum <= 1.e-6) continue;
            // Detached accessories and sections with mismatched bind units
            // must never act as a lever on the body. Test the bind-space
            // distance to the driving joint, independent of clip and pose.
            const auto offset = sub(mul(bind,1.0/sum),position(rest[owner]));
            if (dot(offset,offset)>cache.height*cache.height*4) continue;
            const auto address = [&](unsigned shift) {
                return (cell(bind.x)>>shift) | (cell(bind.y)>>shift)<<16 | (cell(bind.z)>>shift)<<32;
            };
            if (!patches.insert(address(0) | static_cast<std::uint64_t>(owner)<<48).second) continue;
            const auto limb = cache.limbs[owner];
            const auto [where,added] = bins.try_emplace(address(3) | static_cast<std::uint64_t>(limb)<<48,
                                                        cache.clusters.size());
            if (added) cache.clusters.emplace_back().limb = limb;
            auto& cluster = cache.clusters[where->second];
            for (auto i=start; i<end; ++i) {
                const auto j = joints[indices[i]];
                const auto local = point(p,inverse[indices[i]]);
                cluster.influences.push_back({j,local,weights[i]/sum});
                cluster.dependencies |= 1u<<cache.limbs[j];
                auto& spans = cluster.bounds;
                auto found = std::find_if(spans.begin(),spans.end(),[j](const auto& span) { return span.joint==j; });
                if (found==spans.end()) spans.push_back({j,local,local});
                else {
                    auto& a=found->low; auto& b=found->high;
                    a={std::min(a.x,local.x),std::min(a.y,local.y),std::min(a.z,local.z)};
                    b={std::max(b.x,local.x),std::max(b.y,local.y),std::max(b.z,local.z)};
                }
            }
            cluster.patches.push_back({static_cast<std::uint32_t>(cluster.influences.size())});
        }
    }
    return true;
}

// Compile each sampled influence into joint-local coordinates once. The
// per-tick cost then depends on sole samples, not the size of the skeleton
// or the number of render sections. Use the same binding as skin rendering.
template<class Cache> bool prepare_soles(const World& world,EntityId actor,const Skeleton& rig,
                                         const Matrix4& basis,Cache& cache){
    auto& chains=cache.chains;
    if(!find_limb_chains(rig,chains))return false;
    std::vector<int> foot_side(rig.joints.size(),-1);
    std::vector<Matrix4> rest;
    rest.reserve(rig.joints.size());
    for(std::size_t i=0;i<rig.joints.size();++i){
        const auto& j=rig.joints[i];
        if(j.parent_index>=static_cast<int>(i))return false;
        rest.push_back(j.parent_index<0?product(j.rest_local,basis):product(j.rest_local,rest[j.parent_index]));
        if(j.parent_index>=0)foot_side[i]=foot_side[j.parent_index];
        for(int side=0;side<2;++side)if(i==chains[side][2]){
            foot_side[i]=side;
            auto& ankle=cache.ankle_rest_basis[side];
            ankle=rest[i];ankle[12]=ankle[13]=ankle[14]=0;
            if(!inverse_basis(ankle)[15])return false;
        }
    }
    for(int side=0;side<2;++side){
        const auto heading=foot_heading(rig,chains[side][2],yaw(0),&rest,0);
        cache.ankle_rest_basis[side]=product(cache.ankle_rest_basis[side],yaw(-heading));
    }
    const auto skins=character_skins(world,actor,rig);
    using Sample=typename std::remove_reference_t<decltype(cache.soles[0])>::value_type;
    struct Candidate{V point;Sample sample;};
    std::array<std::vector<Candidate>,2> candidates;
    std::array<double,2> bottom;
    bottom.fill(std::numeric_limits<double>::infinity());
    for(const auto& skin:skins){
        const auto& binding=world.skin_bindings.at(skin);
        std::vector<std::size_t> joints;
        for(const auto& id:binding.joint_ids){
            const auto found=rig.joint_indices.find(id);
            if(found==rig.joint_indices.end()||found->second>=rig.joints.size())return false;
            joints.push_back(found->second);
        }
        if(std::none_of(joints.begin(),joints.end(),[&](auto j){return foot_side[j]>=0;}))continue;
        std::vector<float> vertices,weights;
        std::vector<Matrix4> inverse;
        std::vector<std::uint32_t> offsets,indices;
        const auto count=binding.vertex_count;
        if(!read_asset(world,binding.joint_indices_asset,indices,count*binding.maximum_influences))return false;
        // Most clothing and face sections expose the complete skeleton even
        // when no vertex is bound to a foot. Skip their unused buffers.
        if(std::none_of(indices.begin(),indices.end(),[&](auto i){return i>=joints.size()||foot_side[joints[i]]>=0;}))continue;
        if(!read_asset(world,binding.influence_offsets_asset,offsets,count+1)||offsets.size()!=count+1||offsets.front()!=0||
           offsets.back()!=indices.size()||!read_asset(world,binding.weights_asset,weights,indices.size())||
           weights.size()!=indices.size())return false;
        for(std::size_t v=0;v<count;++v){
            if(offsets[v]>offsets[v+1]||offsets[v+1]>indices.size())return false;
            double total=0;std::array<double,2> foot_weights{};
            for(std::size_t i=offsets[v];i<offsets[v+1];++i){
                if(indices[i]>=joints.size()||!std::isfinite(weights[i])||weights[i]<0)return false;
                const auto side=foot_side[joints[indices[i]]];
                if(side>=0)foot_weights[side]+=weights[i];
                total+=weights[i];
            }
            if(total<1e-8||std::max(foot_weights[0],foot_weights[1])<=.7*total)continue;
            const int side=foot_weights[0]>foot_weights[1]?0:1;
            if(inverse.empty()){
                std::vector<float> values;
                if(!read_asset(world,binding.rest_positions_asset,vertices,count*3)||vertices.size()!=count*3||
                   !read_asset(world,binding.inverse_bind_asset,values,joints.size()*16)||values.size()!=joints.size()*16)return false;
                inverse.resize(joints.size());
                for(std::size_t j=0;j<inverse.size();++j)std::copy_n(values.begin()+16*j,16,inverse[j].begin());
            }
            const V source{vertices[v*3],vertices[v*3+1],vertices[v*3+2]};
            Candidate candidate{};
            candidate.sample.influences.reserve(offsets[v+1]-offsets[v]);
            for(std::size_t i=offsets[v];i<offsets[v+1];++i){
                const auto joint=joints[indices[i]];
                const V local=point(source,inverse[indices[i]]);
                const double weight=weights[i]/total;
                candidate.sample.influences.push_back({joint,local,weight});
                candidate.point=add(candidate.point,mul(point(local,rest[joint]),weight));
            }
            if(!std::isfinite(length(candidate.point)))return false;
            if(candidate.point.y>bottom[side]+.015)continue;
            bottom[side]=std::min(bottom[side],candidate.point.y);
            candidates[side].push_back(std::move(candidate));
        }
    }
    // A dense boot can have thousands of nearly coincident sole vertices.
    // Keep the lowest actual vertex in each 2 cm patch across *all* sections.
    for(int side=0;side<2;++side){
        std::map<std::pair<double,double>,Candidate*> patches;
        for(auto& v:candidates[side]){
            if(v.point.y>bottom[side]+.015)continue;
            auto& patch=patches[{std::floor(v.point.x/.02),std::floor(v.point.z/.02)}];
            if(!patch||v.point.y<patch->point.y)patch=&v;
        }
        if(patches.empty())return false;
        cache.ankle_clearance[side]=rest[chains[side][2]][13]-bottom[side];
        for(auto& [key,v]:patches)cache.soles[side].push_back(std::move(v->sample));
    }
    // The validated rig is in parent-first order. Cache just the seven
    // subtrees the leg solver can update. Ankle iterations then visit the
    // foot and toes without allocating or traversing the upper body.
    cache.pelvis=pelvis_for_legs(rig,chains,rest);
    const auto remember_subtree=[&](std::size_t root){
        cache_descendants(rig,cache.affected_joints,root);
    };
    remember_subtree(cache.pelvis);
    for(const auto& chain:chains)for(auto joint:chain)remember_subtree(joint);
    return true;
}

}

// Build only when recovery is requested. Use the authored pose hierarchy,
// rather than a particular bone axis, unit convention or character name.
void Runtime::prepare_stand_up(RagdollState& state, const Skeleton& rig,
                               const Transform& body, std::size_t primary_joint) {
    const auto id = state.diagnostic.character_root;
    const auto& actor = world_.transforms.at(id);
    const auto& motion = character_motion_.at(id);
    if (std::min({actor.scale.x,actor.scale.y,actor.scale.z}) <= 1.e-6 ||
        !world_.animation_clips.contains(motion.active_animation_id_)) return;
    Skeleton::LegChains legs;
    if (!find_limb_chains(rig, legs)) return;
    const auto basis = import_basis(actor);
    std::vector<Matrix4> rest;
    rest.reserve(rig.joints.size());
    for (const auto& j : rig.joints) {
        if (j.parent_index >= static_cast<int>(rest.size())) return;
        rest.push_back(product(j.rest_local, j.parent_index < 0 ? basis : rest[j.parent_index]));
    }
    const auto pelvis = pelvis_for_legs(rig, legs, rest);
    const V left = sub(position(rest[legs[0][0]]), position(rest[legs[1][0]]));
    const V forward = unit(cross(left, {0,1,0}), {0,0,1});
    // Remove the imported rest roll before deciding whether the character's
    // front points into the ground. A pelvis can have any local forward axis.
    const auto inverse = inverse_basis(rest[primary_joint]);
    if (!inverse[15]) return;
    const auto front = rotated(unit(point(forward, inverse)), body.rotation);
    state.diagnostic.face_up = front.y >= 0;
    // A twisted fall can leave the belt facing the floor while the chest
    // is up. Read the last simulated torso plane using the same pose that
    // was rendered. Keep the pelvis fallback on edge-on or collapsed poses.
    Skeleton::LegChains arms;
    const bool has_arms = find_limb_chains(rig, arms, true);
    if (has_arms) {
        const auto current = [&](std::size_t i) { return point(position(rig.joints[i].world), basis); };
        const auto l = current(arms[0][0]);
        const auto r = current(arms[1][0]);
        const auto across = unit(sub(l,r), {});
        const auto spine = unit(sub(mul(add(l,r),0.5),current(pelvis)), {});
        const auto chest = cross(across,spine);
        if (length(chest) > 0.5 && std::abs(chest.y) > 0.25)
            state.diagnostic.face_up = chest.y > 0;
    }
    const auto& clip = state.diagnostic.face_up ? state.face_up_clip : state.face_down_clip;
    if (!clip.empty() || state.get_up_seconds <= 1.e-9) return;

    StandUpPose plan;
    plan.legs = legs;
    plan.forward = forward;
    plan.pelvis = pelvis;
    plan.center = position(rest[pelvis]);
    const auto collider = world_.colliders.find(id);
    if (collider != world_.colliders.end()) {
        plan.ground = collider_world_center(actor,collider->second).y -
            collider_world_half_extents(actor,collider->second).y - actor.position.y;
    } else if (world_.simulation_settings.floor_enabled) {
        plan.ground = -actor.position.y;
    } else {
        plan.ground = std::min(rest[legs[0][2]][13], rest[legs[1][2]][13]);
    }
    plan.height = plan.center.y - plan.ground;
    if (!std::isfinite(plan.height) || plan.height < 1.e-4) return;
    const auto& soles = motion.foot_placement_;
    for (std::size_t i = 0; i < 2; ++i) {
        const auto [thigh, knee, ankle] = legs[i];
        if (length(sub(position(rest[thigh]), position(rest[knee]))) < 1.e-4 ||
            length(sub(position(rest[knee]), position(rest[ankle]))) < 1.e-4) return;
        auto& foot = plan.feet[i];
        foot = rest[ankle];
        // An ankle is above its sole. Preserve either measured clearance or
        // the imported bind height when the rig is used without skin data.
        const double clearance = soles.initialized ? soles.ankle_clearance[i] :
            std::max(0.0, foot[13] - plan.ground);
        foot[13] = plan.ground + clearance;
        plan.foot_bind[i] = foot;
        plan.clearance[i] = clearance;
        plan.foot_ground[i] = foot[13] - clearance;
        for (const auto joint : legs[i]) cache_descendants(rig,plan.descendants,joint);
    }
    cache_descendants(rig,plan.descendants,pelvis);
    for (auto joint : plan.descendants.at(pelvis)) {
        auto name = anatomical_name(rig.joints[joint].name);
        while (!name.empty() && std::isdigit(static_cast<unsigned char>(name.back()))) name.pop_back();
        if (name != "head" && name != "skull") continue;
        if (plan.head) { plan.head.reset(); break; }
        plan.head = joint;
    }
    if (has_arms) {
        const auto& torso = plan.descendants.at(pelvis);
        if (std::all_of(arms.begin(),arms.end(),[&](const auto& arm) {
            return std::find(torso.begin(),torso.end(),arm[0]) != torso.end() &&
                length(sub(position(rest[arm[0]]), position(rest[arm[1]]))) > 1.e-4 &&
                length(sub(position(rest[arm[1]]), position(rest[arm[2]]))) > 1.e-4;
        })) {
            plan.arms = arms;
            for (const auto& arm : arms)
                for (const auto joint : arm) cache_descendants(rig,plan.descendants,joint);
        }
    }
    if (const auto terrain = terrain_characters_.find(id); terrain != terrain_characters_.end())
        plan.minimum_normal = std::max(.5,std::cos(terrain->second.maximum_slope * .017453292519943295));
    plan.fallen.reserve(rig.joints.size());
    for (const auto& j : rig.joints) plan.fallen.push_back(j.world);
    state.stand_up = std::move(plan);
    update_stand_up_support(state);
}

// Attach the destination and each foot to their supporting surfaces.
// Revalidate anchors as the platforms move, rotate, disappear or separate.
void Runtime::update_stand_up_support(RagdollState& state) {
    auto& plan = *state.stand_up;
    auto& diagnostic = state.diagnostic;
    const auto id = diagnostic.character_root;
    auto& actor = world_.transforms.at(id);
    const auto collider = world_.colliders.find(id);
    if (collider == world_.colliders.end()) return;
    const auto follow = [&](StandUpPose::Support& anchor) {
        if (!anchor.id || !world_.transforms.contains(anchor.id) ||
            !world_.colliders.contains(anchor.id) || !world_.entity_active(anchor.id)) {
            anchor.id = 0;
            return yaw(0);
        }
        const auto frame = support_frame(world_.transforms.at(anchor.id));
        const auto delta = product(inverse_rigid(anchor.frame), frame);
        anchor.point = point(anchor.point,delta);
        anchor.frame = frame;
        return delta;
    };
    const auto contact = [&](StandUpPose::Support& anchor, V position, V& normal) {
        PhysicsRayHit hit;
        const double sweep = .40 * plan.height;
        position.y += sweep;
        if (!raycast(position,{0,-1,0},2*sweep,hit,collider->second.mask,id,true) ||
            hit.normal.y < plan.minimum_normal) {
            anchor.id = 0;
            return false;
        }
        anchor.id = hit.entity;
        anchor.frame = support_frame(world_.transforms.at(hit.entity));
        anchor.point = hit.point;
        normal = hit.normal;
        return true;
    };
    const auto delta = follow(plan.base);
    auto& target = diagnostic.recovery_position;
    if (plan.base.id) {
        const auto movement = sub(plan.base.point, add(target,{0,plan.ground,0}));
        target = add(target,movement);
        state.recovery_start = add(state.recovery_start,movement);
        const auto heading = std::atan2(delta[8],delta[10]) * 57.29577951308232;
        state.recovery_start_yaw += heading;
        state.recovery_target_yaw += heading;
    }
    V normal{};
    if (contact(plan.base, add(target,{0,plan.ground,0}), normal)) {
        target.y = plan.base.point.y - plan.ground;
        if (diagnostic.phase == RagdollPhase::getting_up) {
            actor.position = target;
            actor.rotation.y = static_cast<float>(state.recovery_target_yaw);
        }
    }
    const auto rotation = yaw(state.recovery_target_yaw);
    const auto inverse = yaw(-state.recovery_target_yaw);
    for (std::size_t side = 0; side < 2; ++side) {
        auto& anchor = plan.anchors[side];
        auto& foot = plan.feet[side];
        foot = plan.foot_bind[side];
        auto goal = add(target,point(position(foot),rotation));
        goal.y = target.y + plan.ground;
        follow(anchor);
        if (anchor.id && length(sub(anchor.point,goal)) < .42*plan.height) goal = anchor.point;
        if (contact(anchor,goal,normal)) {
            const auto local = point(sub(anchor.point,target),inverse);
            foot[12] = local.x;
            foot[13] = local.y + plan.clearance[side] / normal.y;
            foot[14] = local.z;
            plan.foot_ground[side] = local.y;
            turn(foot,{0,1,0},point(normal,inverse));
        } else {
            plan.foot_ground[side] = plan.ground;
            foot[13] = plan.ground + plan.clearance[side];
        }
    }
}

std::optional<double> Runtime::stand_up_height_ratio(const RagdollDiagnostic& body) const {
    const auto* id = physics_pose_id(body.skeleton_id, body.character_root);
    if (!id) return std::nullopt;
    const auto state = ragdoll_states_.find(*id);
    if (state == ragdoll_states_.end() || !state->second.stand_up ||
        state->second.diagnostic.character_root != body.character_root) return std::nullopt;
    const auto& plan = *state->second.stand_up;
    const auto actor = world_.transforms.find(body.character_root);
    const auto rig = world_.skeletons.find(*id);
    if (actor == world_.transforms.end() || rig == world_.skeletons.end() ||
        plan.pelvis >= rig->second.joints.size()) return std::nullopt;
    const auto pelvis = position(rig->second.joints[plan.pelvis].world);
    return (point(pelvis, import_basis(actor->second)).y - plan.ground) / plan.height;
}

void Runtime::prepare_fall_contacts(CharacterMotion& motion) {
    const auto rig = world_.skeletons.find(motion.skeleton_id_);
    const auto actor = world_.transforms.find(motion.actor_id_);
    if (rig==world_.skeletons.end() || actor==world_.transforms.end()) return;
    auto fit = std::make_shared<FallContacts>();
    if (!fit_fallen_skin(world_,motion.actor_id_,rig->second,import_basis(actor->second),*fit)) *fit = {};
    motion.fall_contacts_ = std::move(fit);
}

// Resolve the last gap between the collision bodies and the displayed pose.
// Swing penetrating limbs about their actual pivots before lifting the torso.
// Only world matrices change. The simulation, local channels and bone lengths
// remain intact, even when a physical chain skips intermediate rig joints.
void Runtime::support_fallen_skin() {
    for (const auto& [id,state] : ragdoll_states_) {
        const auto& body = state.diagnostic;
        if (!body.movement_locked || (body.phase==RagdollPhase::getting_up && body.phase_alpha>=.70)) continue;
        const auto actor = body.character_root;
        const auto motion = character_motion_.find(actor);
        if (motion==character_motion_.end() || !world_.transforms.contains(actor) ||
            !world_.skeletons.contains(id)) continue;
        auto& rig = world_.skeletons.at(id);
        const auto& transform = world_.transforms.at(actor);
        if (!motion->second.fall_contacts_) prepare_fall_contacts(motion->second);
        const auto& cache = motion->second.fall_contacts_;
        if (!cache || cache->clusters.empty() || cache->limbs.size()!=rig.joints.size()) continue;
        const auto& fit = *cache;
        const auto model = product(import_basis(transform),yaw(transform.rotation.y));
        const auto inverse = inverse_basis(model);
        if (!inverse[15]) continue;
        const auto& origin = transform.position;
        const auto self = world_.colliders.find(actor);
        const double base = self==world_.colliders.end() ? origin.y :
            collider_world_center(transform,self->second).y - collider_world_half_extents(transform,self->second).y;
        const double ceiling = base + .62*fit.height;
        std::vector<CrowdFloor> floors;
        for (const auto& [entity,box] : world_.colliders) {
            if (entity==actor || box.trigger || box.physical_binding || box.shape!=ColliderShape::box ||
                (self!=world_.colliders.end() && (!(box.layer & self->second.mask) || !(box.mask & self->second.layer))) ||
                !world_.transforms.contains(entity) || !world_.entity_active(entity)) continue;
            const auto& t = world_.transforms.at(entity);
            const auto center = collider_world_center(t,box);
            const auto extents = collider_world_half_extents(t,box);
            if (std::abs(center.x-origin.x)>extents.x+3*fit.height ||
                std::abs(center.z-origin.z)>extents.z+3*fit.height || center.y-extents.y>ceiling) continue;
            const auto frame = support_frame(t);
            const V normal{frame[4],frame[5],frame[6]};
            if (normal.y<.5) continue;
            floors.push_back({add(center,mul(normal,box.half_extents.y*std::abs(t.scale.y))),normal,
                              {frame[0],frame[1],frame[2]}, {frame[8],frame[9],frame[10]},
                              box.half_extents.x*std::abs(t.scale.x), box.half_extents.z*std::abs(t.scale.z)});
        }
        const bool mesh_terrain = !terrain_meshes_.faces.empty();
        if (floors.empty() && !mesh_terrain && !world_.simulation_settings.floor_enabled) continue;
        const auto accepts_mesh = [&](const CrowdFloor& face) {
            if (face.entity == actor || face.normal.y < .5) return false;
            const auto& mesh = world_.colliders.at(face.entity);
            return !mesh.physical_binding && (self == world_.colliders.end() ||
                ((mesh.layer & self->second.mask) && (mesh.mask & self->second.layer)));
        };
        MetricPose metric(rig,model);
        struct Contact { V point{}; double depth{-std::numeric_limits<double>::infinity()}; };
        const double margin = .003*fit.height;
        // During the brace, the physical pose and the planted crouch can
        // both touch the ground while the interpolated pose floats. Follow
        // the closest skin point down, but never pull a free fall to ground.
        const double settle = body.phase==RagdollPhase::recovering && state.stand_up ?
                              fit.height*.22 : 0.;
        // Positive skin weights make a weighted vertex a convex combination
        // of joint-local points. Reject a cluster only if all its influences
        // clear every candidate plane. Never cull from the rest pose alone.
        std::vector<Contact> minima(fit.clusters.size());
        const auto measure = [&](unsigned changed) {
            std::array<Contact,5> contacts{};
            for (std::size_t k=0; k<fit.clusters.size(); ++k) {
                const auto& cluster = fit.clusters[k];
                auto& best = minima[k];
                if ((std::isfinite(best.depth) && best.depth < 0) || (cluster.dependencies & changed)) {
                    best = {};
                    const auto inf = std::numeric_limits<double>::infinity();
                    V lo{inf,inf,inf},hi{-inf,-inf,-inf};
                    for (const auto& bound : cluster.bounds) {
                        const auto& m = rig.joints[bound.joint].world;
                        const auto c = point(mul(add(bound.low,bound.high),.5),m);
                        const auto h = mul(sub(bound.high,bound.low),.5);
                        const auto extent = [&](int j) {
                            return std::abs(m[j])*h.x+std::abs(m[j+4])*h.y+std::abs(m[j+8])*h.z;
                        };
                        const double x=extent(0), z=extent(2);
                        lo={std::min(lo.x,c.x-x),std::min(lo.y,c.y-extent(1)),std::min(lo.z,c.z-z)};
                        hi.x=std::max(hi.x,c.x+x); hi.z=std::max(hi.z,c.z+z);
                    }
                    // Conservative projected rectangle on each finite face.
                    // A tall box elsewhere in the scene must not defeat culling.
                    double support = world_.simulation_settings.floor_enabled ? 0 : -inf;
                    const double x=origin.x+(lo.x+hi.x)*.5, z=origin.z+(lo.z+hi.z)*.5;
                    const double rx=(hi.x-lo.x)*.5, rz=(hi.z-lo.z)*.5;
                    for (const auto& face : floors) {
                        const double dx=x-face.top.x, dz=z-face.top.z;
                        const auto& normal = face.normal;
                        const double dy=-(dx*normal.x+dz*normal.z)/normal.y;
                        const double ry=(rx*std::abs(normal.x)+rz*std::abs(normal.z))/normal.y;
                        const auto outside = [&](V axis,double size) {
                            return std::abs(dx*axis.x+dy*axis.y+dz*axis.z)>
                                size+1.e-6+rx*std::abs(axis.x)+ry*std::abs(axis.y)+rz*std::abs(axis.z);
                        };
                        if (!outside(face.along,face.half_x) && !outside(face.across,face.half_z))
                            support=std::max(support,std::min(ceiling,face.top.y+dy+ry));
                    }
                    if (mesh_terrain) {
                        // Bound the entire cluster from above, not just its
                        // midpoint. A raised triangle can clip a single toe.
                        terrain_meshes_.visit_bounds(x-rx,z-rz,x+rx,z+rz,[&](const CrowdFloor& face) {
                            if (!accepts_mesh(face)) return;
                            const auto& n = face.normal;
                            const double y = face.top.y - ((x-face.top.x)*n.x + (z-face.top.z)*n.z)/n.y;
                            const double range = (rx*std::abs(n.x)+rz*std::abs(n.z))/n.y;
                            if (y-range <= ceiling) support=std::max(support,std::min(ceiling,y+range));
                        });
                    }
                    const double bottom = origin.y + lo.y;
                    if (bottom > support + margin - std::max(-settle,contacts[cluster.limb].depth) + 1.e-8) {
                        // A previous candidate may move next iteration. Only
                        // retain the rejection if clear of the plane itself.
                        best.depth = bottom>support+margin+settle+1.e-8 ?
                            -std::numeric_limits<double>::infinity() : -1;
                        continue;
                    }
                    std::size_t i=0;
                    for (const auto& patch : cluster.patches) {
                        V p{};
                        for (; i<patch.end; ++i) {
                            const auto& [joint,local,weight] = cluster.influences[i];
                            p = add(p,mul(point(local,rig.joints[joint].world),weight));
                        }
                        const auto sample = add(p,origin);
                        if (sample.y>support+margin-best.depth+1.e-8) continue;
                        double height = world_.simulation_settings.floor_enabled ? 0 : -std::numeric_limits<double>::infinity();
                        for (const auto& face : floors) {
                            double y;
                            if (face.supports(sample.x,sample.z,y) && y<=ceiling) height=std::max(height,y);
                        }
                        if (mesh_terrain) terrain_meshes_.visit(sample.x,sample.z,[&](const CrowdFloor& face) {
                            double y;
                            if (face.supports(sample.x,sample.z,y) && y<=ceiling && y>height && accepts_mesh(face))
                                height=y;
                        });
                        const auto depth = height + margin - sample.y;
                        if (depth>best.depth) best={p,depth};
                    }
                }
                if (best.depth>contacts[cluster.limb].depth) contacts[cluster.limb] = best;
            }
            return contacts;
        };
        auto contacts = measure(~0u);
        for (int pass=0; pass<2; ++pass) {
            unsigned changed = 0;
            for (std::size_t limb=1; limb<contacts.size(); ++limb) {
                const auto extra = contacts[limb].depth-std::max(0.,contacts[0].depth);
                if (extra<.001) continue;
                const auto pivot = position(rig.joints[fit.pivots[limb-1]].world);
                const auto delta = sub(contacts[limb].point,pivot);
                const auto span = length(delta);
                if (span<1.e-5) continue;
                const auto y = std::min(delta.y+extra,span);
                const auto axis = unit({delta.x,0,delta.z},{0,0,1});
                const auto goal = add(mul(axis,std::sqrt(std::max(0.,span*span-y*y))), {0,y,0});
                auto swing = yaw(0);
                turn(swing,delta,goal);
                const auto translation = sub(pivot,point(pivot,swing));
                swing[12]=translation.x; swing[13]=translation.y; swing[14]=translation.z;
                for (std::size_t i=0; i<rig.joints.size(); ++i) {
                    if (fit.limbs[i]==limb) rig.joints[i].world=product(rig.joints[i].world,swing);
                }
                changed |= 1u<<limb;
            }
            if (!changed) break;
            contacts = measure(changed);
        }
        double lift = -std::numeric_limits<double>::infinity();
        for (const auto& contact : contacts) lift = std::max(lift,contact.depth);
        if (lift >= -settle)
            for (auto& joint : rig.joints) joint.world[13] += lift;
    }
}

void Runtime::support_recovering_limbs() {
    // Evaluate the final displayed pose after the controller and moving
    // supports have both advanced. Each landmark probes its own surface.
    for (const auto& [id, state] : ragdoll_states_) {
        if (!state.stand_up) continue;
        auto& rig = world_.skeletons.at(id);
        const auto& plan = *state.stand_up;
        const auto actor_id = state.diagnostic.character_root;
        const auto& actor = world_.transforms.at(actor_id);
        const auto collider = world_.colliders.find(actor_id);
        const bool transition = state.diagnostic.phase == RagdollPhase::recovering;
        const auto basis = import_basis(actor);
        const auto rotation = yaw(actor.rotation.y);
        const auto inverse = yaw(-actor.rotation.y);
        MetricPose metric(rig, basis);
        const auto ground = [&](V p, V* normal = nullptr) {
            const auto anchor = state.diagnostic.recovery_position;
            const auto floor = anchor.y + plan.ground;
            if (collider == world_.colliders.end()) return floor - actor.position.y;
            const double sweep = .45 * plan.height;
            auto from = add(actor.position,point(p,rotation));
            from.y = floor + sweep;
            PhysicsRayHit hit;
            if (raycast(from,{0,-1,0},2*sweep,hit,collider->second.mask,actor_id,true) &&
                hit.normal.y >= plan.minimum_normal) {
                if (normal) *normal = point(hit.normal,inverse);
                return hit.point.y - actor.position.y;
            }
            return floor - actor.position.y;
        };
        auto& pelvis = rig.joints[plan.pelvis].world;
        if (transition && plan.head) {
            const auto head = position(rig.joints[*plan.head].world);
            const V offset = sub(head,position(pelvis));
            const double minimum = ground(head) + .095 * plan.height - pelvis[13];
            if (offset.y < minimum) {
                const double span = length(offset);
                const double y = std::min(minimum, span);
                const V axis = unit({offset.x,0,offset.z},plan.forward);
                const V target = add(mul(axis,std::sqrt(std::max(0.0,span*span-y*y))),{0,y,0});
                turn(pelvis,offset,target);
                descendants(rig,plan.descendants,plan.pelvis);
            }
        }
        const auto motion = character_motion_.find(actor_id);
        const auto* soles = motion == character_motion_.end() ? nullptr : &motion->second.foot_placement_;
        if (!transition && state.diagnostic.phase_alpha >= .70 &&
            soles && soles->initialized && terrain_characters_.contains(actor_id)) {
            // While fading to the real idle, transfer the final pose to
            // the same contact solver used on the next locomotion frame.
            motion->second.locomotion_entity_ = actor_id;
            continue;
        }
        const auto desired = [&](std::size_t i) {
            if (transition) return point(plan.limb_target[i],basis);
            if (i >= 2) return position(rig.joints[(*plan.arms)[i-2][2]].world);
            auto goal = position(plan.feet[i]);
            goal.y += state.diagnostic.recovery_position.y - actor.position.y;
            return goal;
        };
        if (!transition && collider != world_.colliders.end()) {
            // Let the pelvis settle towards the lower surface instead of
            // stretching one leg across a step or losing the downhill foot.
            double drop = 0;
            for (std::size_t i=0;i<2;++i) {
                const auto& leg = plan.legs[i];
                const auto hip = position(rig.joints[leg[0]].world);
                const auto knee = position(rig.joints[leg[1]].world);
                const auto foot = position(rig.joints[leg[2]].world);
                const auto offset = sub(hip,desired(i));
                const double reach = length(sub(knee,hip)) + length(sub(foot,knee));
                const auto vertical = std::sqrt(std::max(0.0,reach*reach-offset.x*offset.x-offset.z*offset.z));
                drop = std::max(drop,offset.y-vertical);
            }
            if (drop > 1.e-4) {
                pelvis[13] -= std::min(drop,plan.height*.22);
                descendants(rig,plan.descendants,plan.pelvis);
            }
        }
        for (std::size_t i = 0; i < (plan.arms ? 4u : 2u); ++i) {
            const bool leg = i < 2;
            const auto& chain = leg ? plan.legs[i] : (*plan.arms)[i-2];
            auto& end = rig.joints[chain[2]].world;
            V target = desired(i);
            V normal{0,1,0};
            const auto floor = ground(target,&normal);
            const double clearance = leg ? std::clamp(plan.clearance[i],0.0,.18*plan.height)
                                         : .045*plan.height;
            auto bend = transition ? point(plan.bend_target[i],basis) : position(rig.joints[chain[1]].world);
            const auto min_bend = ground(bend) + (leg ? .060 : .045) * plan.height;
            if (!transition && !leg && target.y >= floor+clearance && bend.y >= min_bend) continue;
            target.y = std::max(target.y, floor + clearance);
            const auto orientation = !transition && leg ? plan.feet[i] : end;
            const auto hint = sub(bend,position(rig.joints[chain[0]].world));
            const auto solve = [&] {
                double reach{};
                solve_two_bone(rig,plan.descendants,chain,target,reach,hint,min_bend);
                copy_rotation(end,orientation);
                descendants(rig,plan.descendants,chain[2]);
            };
            solve();
            if (!leg || !soles || !soles->initialized || soles->skeleton_id != rig.id) continue;
            // Ground the same weighted vertices used for foot locking.
            // Reuse the measured support plane rather than raycasting per vertex.
            const V origin{target.x,floor,target.z};
            double lowest = std::numeric_limits<double>::infinity();
            for (const auto& sample : soles->soles[i]) {
                V p{};
                for (const auto& [index,local,weight] : sample.influences)
                    p = add(p,mul(point(local,rig.joints[index].world),weight));
                lowest = std::min(lowest,dot(sub(p,origin),normal));
            }
            if (std::isfinite(lowest) && (lowest < -.001 || (!transition && lowest > .001))) {
                target.y -= std::clamp(lowest / normal.y,-.25*plan.height,.12*plan.height);
                solve();
            }
        }
    }
}

void Runtime::pose_stand_up(Skeleton& rig, const StandUpPose& plan, const Transform& actor,
                            bool face_up, double progress) {
    MetricPose metric(rig,import_basis(actor));
    const auto ease = [progress](double a, double b) {
        const double t = std::clamp((progress - a) / (b - a),0.0,1.0);
        return t * t * (3.0 - 2.0 * t);
    };
    // Supine actors rock over planted ankles, prone actors push against
    // the floor. In both cases shift weight over the feet before extending
    // the knees, then let the upper body finish slightly after the pelvis.
    const double brace = ease(0.0,0.36);
    const double rise = ease(0.22,0.92);
    const double settle = ease(0.37,1.0);
    const double lean = std::lerp(face_up ? -18.0 : 68.0, 37.0, brace) * (1.0 - settle);
    const double angle = lean * 0.017453292519943295;
    const V up{0,1,0};
    const V forward = plan.forward;
    const V lateral = cross(up, forward);
    auto& pelvis = rig.joints[plan.pelvis].world;
    V center = plan.center;
    center = sub(center,mul(forward,plan.height * std::lerp(face_up ? 0.37 : 0.24,0.15,brace) * (1.0 - rise)));
    center.y -= plan.height * std::lerp(face_up ? 0.76 : 0.65,0.55,brace) * (1.0 - rise);
    pelvis[12] = center.x; pelvis[13] = center.y; pelvis[14] = center.z;
    turn(pelvis,up,add(mul(up,std::cos(angle)),mul(forward,std::sin(angle))));
    descendants(rig,plan.descendants,plan.pelvis);

    double reach = 0.0;
    for (std::size_t i = 0; i < 2; ++i) {
        const double sign = i == 0 ? 1.0 : -1.0;
        const auto& leg = plan.legs[i];
        solve_two_bone(rig,plan.descendants,leg,position(plan.feet[i]),reach,
                       add(forward,mul(lateral,sign*0.17*(1.0-rise))));
        copy_rotation(rig.joints[leg[2]].world,plan.feet[i]);
        descendants(rig,plan.descendants,leg[2]);

        if (!plan.arms) continue;
        const auto& arm = (*plan.arms)[i];
        const auto shoulder = position(rig.joints[arm[0]].world);
        const auto elbow = position(rig.joints[arm[1]].world);
        const auto hand = position(rig.joints[arm[2]].world);
        const auto length_arm = length(sub(elbow,shoulder)) + length(sub(hand,elbow));
        const auto release = ease(0.03,0.46);
        auto support = add(shoulder,mul(forward,length_arm * (face_up ? -0.18 : 0.1)));
        support.y = plan.ground + 0.09 * length_arm;
        const auto balance = add(shoulder,mul(add(mul(forward,0.76*(1.0-settle)),
                                                mul(up,-0.18-0.71*settle)),length_arm));
        const auto target = add(add(support,mul(sub(balance,support),release)),
                                mul(lateral,sign*0.20*length_arm));
        solve_two_bone(rig,plan.descendants,arm,target,reach,
                       sub(mul(lateral,sign*0.82),add(forward,mul(up,0.45))));
    }
}

void Runtime::prepare_foot_contacts(CharacterMotion& motion){
    const auto actor=world_.transforms.find(motion.actor_id_);
    if(actor==world_.transforms.end())return;
    auto& cache=motion.foot_placement_;
    std::string_view id=motion.skeleton_id_;
    if(id.empty()){
        const auto active=world_.animation_clips.find(motion.active_animation_id_);
        if(active==world_.animation_clips.end())return;
        id=active->second.skeleton_id;
    }
    if(id.empty()||cache.skeleton_id==id)return;
    cache=FootPlacementState{};
    const auto skeleton=world_.skeletons.find(std::string(id));
    const auto& scale=actor->second.scale;
    if(skeleton==world_.skeletons.end()||std::min({scale.x,scale.y,scale.z})<1.e-6||
       std::any_of(world_.physical_animation_bindings.begin(),world_.physical_animation_bindings.end(),
                   [&](const auto& binding){return !binding.character_root && binding.skeleton_id==id;}))return;
    cache.skeleton_id=id;
    cache.initialized=prepare_soles(world_,motion.actor_id_,skeleton->second,import_basis(actor->second),cache);
}

void Runtime::support_terrain_character(EntityId id,double seconds){
    auto& config=terrain_characters_.at(id);
    if(!world_.transforms.contains(id)||!world_.rigid_bodies.contains(id)||!world_.colliders.contains(id))return;
    auto& body=world_.rigid_bodies.at(id);auto& actor=world_.transforms.at(id);const auto& collider=world_.colliders.at(id);
    const bool previously_grounded=config.grounded;config.grounded=false;
    const auto support=config.support;config.support=0;
    if(body.velocity.y>0.5||!body.dynamic||body.kinematic)return;
    const double foot=actor.position.y+collider.center_offset.y-collider.half_extents.y;
    // While rising the stand-up solver owns this same support. Hand it back
    // once, then carry the controller as well as its foot anchors. The ground
    // snap below owns height, including any vertical motion already applied
    // by the capsule sweep. Platform travel must not advance the walk cycle.
    if(previously_grounded&&support&&!platform_drop_through_seconds_.contains(id)&&
       world_.transforms.contains(support)&&world_.colliders.contains(support)&&
       world_.entity_active(support)&&!ragdoll_locks_character(id)){
        const auto next=support_frame(world_.transforms.at(support));
        if(next!=config.support_frame){
            const auto delta=product(inverse_rigid(config.support_frame),next);
            const V anchor{actor.position.x,foot,actor.position.z};
            const auto drift=sub(point(anchor,delta),anchor);
            if(length(drift)<=std::max(1.25,seconds*35)){
                actor.position.x+=drift.x;actor.position.z+=drift.z;
                const auto turn=static_cast<float>(std::atan2(delta[8],delta[10])*57.29577951308232);
                actor.rotation.y+=turn;
                if(auto base=character_base_yaw_degrees_.find(id);base!=character_base_yaw_degrees_.end())
                    base->second+=turn;
                if(auto m=character_motion_.find(id);m!=character_motion_.end()){
                    m->second.step_start_.x+=drift.x;
                    m->second.step_start_.z+=drift.z;
                }
            }
        }
    }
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
            // Ignore the same ledges that the capsule and contact solver released.
            if (pass_through_platform(id, hit.entity, foot, hit.point.y, body.velocity.y * seconds)) continue;
            const double height=hit.point.y+collider.radius*(1/std::max(0.5,hit.normal.y)-1);
            if(ahead==0.0)center_height=height;
            if(ahead>0.0&&std::abs(height-center_height)>.06){step_edge=true;edge_height=std::abs(height-center_height);}
            if(height-foot<=config.step_height+0.01&&height>best){best=height;normal=hit.normal;config.support=hit.entity;}
        }
    }
    if(world_.simulation_settings.floor_enabled&&foot<=0.04&&best<0){best=0;config.support=0;}
    if(!std::isfinite(best))return;
    const double difference=best-foot;
    if(difference < -config.snap_distance || (!previously_grounded&&difference < -0.045)){config.support=0;return;}
    if(step_edge||std::abs(difference)>.055||normal.y<.985){config.terrain_seconds=.4;config.terrain_stride_target=std::max(edge_height,std::abs(difference))>.20?.5:std::clamp(.6-1.8*std::max(0.0,.95-normal.y),.45,.6);}
    else config.terrain_seconds=std::max(0.0,config.terrain_seconds-seconds);
    const double desired_stride=config.terrain_seconds>0?config.terrain_stride_target:1.0;
    config.stride_scale+=(desired_stride-config.stride_scale)*(1-std::exp(-seconds*14));
    if(config.support)config.support_frame=support_frame(world_.transforms.at(config.support));
    actor.position.y+=difference;body.velocity.y=0;config.grounded=true;config.ground_normal=normal;
}

void Runtime::place_locomotion_feet(double seconds,CharacterMotion& motion){
    const auto actor_id=motion.locomotion_entity_;
    const auto controller=terrain_characters_.find(actor_id);
    if(controller==terrain_characters_.end()||!world_.transforms.contains(actor_id))return;
    // A bodyless crowd walker still has a foot-to-root offset. Use it for
    // the sole solver without adding another collider to the physics world.
    Collider walker;
    const auto physical=world_.colliders.find(actor_id);
    if(physical==world_.colliders.end()){
        const auto* route=crowd_navigation(actor_id);
        if(!route||!route->follows_terrain||route->failed)return;
        walker.half_extents.y=route->ground_offset;
    }
    const auto active=world_.animation_clips.find(motion.active_animation_id_);
    if(active==world_.animation_clips.end())return;
    auto found=world_.skeletons.find(motion.skeleton_id_.empty()?active->second.skeleton_id:motion.skeleton_id_);
    if(found==world_.skeletons.end())return;
    auto& skeleton=found->second;
    auto& cache=motion.foot_placement_;
    const auto& actor=world_.transforms.at(actor_id);
    const auto& capsule=physical==world_.colliders.end()?walker:physical->second;
    if(std::min({actor.scale.x,actor.scale.y,actor.scale.z})<1e-6||
       std::any_of(world_.physical_animation_bindings.begin(),world_.physical_animation_bindings.end(),
                   [&](const auto& binding){return !binding.character_root && binding.skeleton_id==skeleton.id;})){
        cache=FootPlacementState{};
        return;
    }
    const auto metric=import_basis(actor);
    if(cache.skeleton_id!=skeleton.id)prepare_foot_contacts(motion);
    if(!cache.initialized)return;
    const auto& chains=cache.chains;
    const auto& affected=cache.affected_joints;
    for(const auto& [thigh,knee,ankle]:chains){
        const auto& j=skeleton.joints;
        if(length(sub(position(j[thigh].world),position(j[knee].world)))<1e-5||
           length(sub(position(j[knee].world),position(j[ankle].world)))<1e-5)return;
    }
    MetricPose pose(skeleton,metric);
    const auto rotation=yaw(actor.rotation.y),inverse_rotation=yaw(-actor.rotation.y);
    const auto samples=[&](std::size_t side){
        std::vector<V> points;
        points.reserve(cache.soles[side].size());
        for(const auto& sample:cache.soles[side]){
            V p{};
            for(const auto& [joint,local,weight]:sample.influences)
                p=add(p,mul(point(local,skeleton.joints[joint].world),weight));
            points.push_back(add(point(p,rotation),actor.position));
        }
        return points;
    };
    const auto to_model=[&](V p){return point(sub(p,actor.position),inverse_rotation);};
    const auto ankle_basis=[&](std::size_t side,const Matrix4& ankle){
        return product(product(inverse_basis(cache.ankle_rest_basis[side]),ankle),rotation);
    };
    std::array<double,2> authored_heading{};
    for(std::size_t side=0;side<2;++side){
        const auto ankle=chains[side][2];
        const auto relative=ankle_basis(side,skeleton.joints[ankle].world);
        const double fallback=std::atan2(relative[8],relative[10])*57.29577951308232;
        authored_heading[side]=foot_heading(skeleton,ankle,rotation,nullptr,fallback);
    }
    const auto orient=[&](std::size_t side,Matrix4& ankle,double heading,V normal){
        // Preserve the source ankle bind axes and scale. Imported feet need
        // not point along local +Z or use unit bone matrices.
        copy_rotation(ankle,product(cache.ankle_rest_basis[side],product(foot_basis(heading,normal),inverse_rotation)));
    };

    // Cache scaled collision geometry once per actor. Probing each sole
    // vertex with an entire-scene raycast dominates the cost on dense rigs.
    struct Obstacle {EntityId id;V center,extents;std::array<V,3> basis;bool axis_aligned;};
    std::vector<Obstacle> obstacles;
    struct Bounds { V center,half; };
    std::vector<Bounds> other_shapes;
    bool mesh_terrain=false, deforming_terrain=false;
    for(const auto& [id,collider]:world_.colliders){
        if(id==actor_id||collider.trigger||world_.belongs_to_character(collider,id,actor_id)||
           !world_.transforms.contains(id)||!world_.entity_active(id)||(collider.layer&capsule.mask)==0U)continue;
        const auto& t=world_.transforms.at(id);
        const auto scaled=[&](V p){return V{p.x*std::abs(t.scale.x),p.y*std::abs(t.scale.y),p.z*std::abs(t.scale.z)};};
        const auto center=collider_world_center(t,collider);
        const auto extents=scaled(collider.half_extents);
        if(collider.shape==ColliderShape::triangle_mesh && collider.cooked){
            mesh_terrain=true;
            deforming_terrain|=static_cast<bool>(collider.terrain_wave);
            continue;
        }
        if(collider.shape!=ColliderShape::box){
            const auto half=collider_world_half_extents(t,collider);
            if(std::abs(actor.position.x-center.x)<=half.x+2&&std::abs(actor.position.z-center.z)<=half.z+2)
                other_shapes.push_back({center,half});
            continue;
        }
        if(platform_drop_through_seconds_.contains(actor_id)){
            const double foot=actor.position.y+capsule.center_offset.y-capsule.half_extents.y;
            if(pass_through_platform(actor_id,id,foot,center.y+extents.y,0.0))continue;
        }
        if(std::hypot(actor.position.x-center.x,actor.position.z-center.z)>length(extents)+2.0)continue;
        obstacles.push_back({id,center,extents,{rotated({1,0,0},t.rotation),rotated({0,1,0},t.rotation),rotated({0,0,1},t.rotation)},
                             t.rotation.x==0 && t.rotation.y==0 && t.rotation.z==0});
    }
    const double slope_cos=std::cos(controller->second.maximum_slope*.017453292519943295);
    const auto surface=[&](V p,PhysicsRayHit& hit){
        // A low pelvis or a swing pose can put the authored toe underneath
        // the floor before IK runs. Keep the known supporting surface inside
        // the probe even then. Airborne poses still use the actual foot.
        if(controller->second.grounded)
            p.y=std::max(p.y,actor.position.y+capsule.center_offset.y-capsule.half_extents.y);
        const double high=controller->second.step_height+.35;
        const V origin{p.x,p.y+high,p.z};
        bool found_hit=false;
        const auto off=sub(p,actor.position);
        if(off.x*off.x+off.z*off.z>4.0||std::any_of(other_shapes.begin(),other_shapes.end(),[&](const Bounds& b){
            return std::abs(p.x-b.center.x)<=b.half.x&&std::abs(p.z-b.center.z)<=b.half.z;
        })){
            found_hit=raycast(origin,{0,-1,0},high+.8,hit,capsule.mask,actor_id,true);
        }else{
            double nearest=high+.8;
            for(const auto& obstacle:obstacles){
                const auto relative=sub(origin,obstacle.center);
                const auto& e=obstacle.extents;
                // Vertical rays against unrotated boxes need only a footprint
                // check and the top plane. Keep the same positive entry, nearest
                // hit and riser limits as the oriented slab intersection below.
                if(obstacle.axis_aligned){
                    if(std::abs(relative.x)>e.x || std::abs(relative.z)>e.z)continue;
                    const double entry=relative.y-e.y;
                    if(entry<=0 || entry>nearest || origin.y-entry>p.y+controller->second.step_height+.06)continue;
                    hit={obstacle.id,{p.x,origin.y-entry,p.z},{0,1,0},entry};
                    nearest=entry;found_hit=true;
                    continue;
                }
                const double extents[]={e.x,e.y,e.z};
                double near=0,far=nearest;
                V normal{};
                for(int i=0;i<3;++i){
                    const auto axis=obstacle.basis[i];
                    const double distance=dot(relative,axis),dy=std::abs(axis.y);
                    if(dy<1e-12){
                        if(std::abs(distance)>extents[i]){far=-1;break;}
                        continue;
                    }
                    const double sign=axis.y>0?1:-1;
                    const double top=(distance*sign-extents[i])/dy;
                    if(top>near){near=top;normal=mul(axis,sign);}
                    far=std::min(far,(distance*sign+extents[i])/dy);
                    if(near>far)break;
                }
                // An overhang or the inside of a wall is not a walkable
                // support. Keep looking for the floor beneath it, otherwise
                // a stride can skip its solve when a toe enters a side face.
                if(near>far||normal.y<slope_cos||origin.y-near>p.y+controller->second.step_height+.06)continue;
                hit={obstacle.id,{p.x,origin.y-near,p.z},normal,near};
                nearest=near;found_hit=true;
            }
        }
        // Probe the actual triangles on the current storey, including holes.
        // Only the local bins are visited for each weighted skin sample.
        if(mesh_terrain) terrain_meshes_.visit(p.x,p.z,[&](const CrowdFloor& face){
            if(face.entity==actor_id || face.normal.y<slope_cos ||
               p.x<face.min_x || p.x>face.max_x || p.z<face.min_z || p.z>face.max_z)return;
            double y;
            if(!face.supports(p.x,p.z,y) || y>p.y+controller->second.step_height+.06 || y<p.y-.8 ||
               (found_hit && y<=hit.point.y))return;
            const auto& mesh=world_.colliders.at(face.entity);
            if(!(mesh.layer&capsule.mask) || !(mesh.mask&capsule.layer) ||
               world_.belongs_to_character(mesh,face.entity,actor_id))return;
            hit={face.entity,{p.x,y,p.z},face.normal,origin.y-y};
            found_hit=true;
        });
        // A stride over a ledge must not reach for an unrelated lower
        // storey. Keep normal slope descent plus the traversable step.
        if(controller->second.grounded){
            const auto& normal=controller->second.ground_normal;
            const double ground=actor.position.y+capsule.center_offset.y-capsule.half_extents.y;
            const double drop=std::max(controller->second.snap_distance,controller->second.step_height)+.06;
            const double fall=std::max(0.0,(off.x*normal.x+off.z*normal.z)/std::max(.5,normal.y));
            if((found_hit?hit.point.y:0)<ground-drop-fall)return false;
        }
        if(found_hit&&hit.normal.y>=slope_cos&&hit.point.y<=p.y+controller->second.step_height+.06)return true;
        if(world_.simulation_settings.floor_enabled&&p.y>-.2){hit={0,{p.x,0,p.z},{0,1,0},p.y};return true;}
        return false;
    };
    // A downward ray cannot see the side of a crate that starts above its
    // origin. Separate the whole deformed sole from steep faces, then let the
    // leg solve move the ankle. Never edit the collision body or skin data.
    const auto side_clearance=[&](const std::vector<V>& points,V center){
        V shift{};
        for(const auto& obstacle:obstacles){
            const auto& e=obstacle.extents;
            // The lowest point in a 2 cm patch can be a cell inward from
            // its edge. Allow one more cell for the rounded heel or toe box
            // above the contact band. Keep the walkable top at its true size.
            constexpr double edge_clearance=2*.02;
            double extents[]={e.x,e.y,e.z};
            for(int i=0;i<3;++i)
                if(std::abs(obstacle.basis[i].y)<slope_cos)extents[i]+=edge_clearance;
            const auto relative=sub(add(center,shift),obstacle.center);
            V best_shift{};
            double best=.45;
            bool overlaps=false;
            for(int axis_index=0;axis_index<3;++axis_index){
                const V axis=obstacle.basis[axis_index];
                if(std::abs(axis.y)>=slope_cos)continue;
                const double signed_distance=dot(relative,axis);
                // A broad floor is never a nearby wall.
                if(std::abs(std::abs(signed_distance)-extents[axis_index])>.6)continue;
                const double sign=signed_distance>=0?1.0:-1.0;
                double depth=0;
                for(const auto& p:points){
                    const auto local=sub(add(p,shift),obstacle.center);
                    const double delta=extents[axis_index]-sign*dot(local,axis);
                    depth=std::max(depth,delta);
                    if(delta<=0||overlaps)continue;
                    overlaps=std::abs(dot(local,obstacle.basis[0]))<extents[0] &&
                             std::abs(dot(local,obstacle.basis[1]))<extents[1] &&
                             std::abs(dot(local,obstacle.basis[2]))<extents[2];
                }
                const auto horizontal=V{axis.x,0,axis.z};
                const double projected=length(horizontal);
                const double travel=(depth+.006)/projected;
                if(depth>0&&travel<best){
                    best=travel;
                    best_shift=mul(horizontal,sign*travel/projected);
                }
            }
            if(overlaps){
                // If the toe can rest on this tread, solve height below.
                // Pushing it sideways here can drop the entire heel off
                // a ledge while the character is still standing on it.
                const bool on_top=std::any_of(points.begin(),points.end(),[&](V p){
                    PhysicsRayHit hit;
                    return surface(add(p,shift),hit)&&hit.entity==obstacle.id;
                });
                if(!on_top)shift=add(shift,best_shift);
            }
        }
        return shift;
    };
    if(active->second.reference_speed>0&&controller->second.stride_scale<.999999){
        for(const auto& chain:chains){
            const auto [thigh,knee,ankle]=chain;(void)knee;
            const V hip=position(skeleton.joints[thigh].world);V target=position(skeleton.joints[ankle].world);
            target.x=hip.x+(target.x-hip.x)*controller->second.stride_scale;
            target.z=hip.z+(target.z-hip.z)*controller->second.stride_scale;
            const auto orientation=skeleton.joints[ankle].world;double unused=0;
            solve_two_bone(skeleton,affected,chain,target,unused);
            auto& foot=skeleton.joints[ankle].world;
            for(int r=0;r<3;++r)for(int c=0;c<3;++c)foot[r*4+c]=orientation[r*4+c];
            descendants(skeleton,affected,ankle);
            for(const auto index:chain){auto& bone=skeleton.joints[index];
                bone.local=sampled_joint_local(bone,skeleton);
            }
        }
    }
    // A teleport invalidates the frame of every old support. Rebase here
    // instead of dragging the rig back to a level's previous spawn.
    const auto actor_delta=sub(actor.position,cache.previous_actor_position);
    if(cache.root_initialized&&length(actor_delta)>std::max(1.25,seconds*35)){
        cache.locked={};cache.previous_planted={};cache.released={};
        cache.release_age={1.0,1.0};cache.previous_sole_points={};
        cache.trails = {};
        cache.pelvis_initialized=cache.root_initialized=false;
        cache.visual_root_offset=cache.pelvis_drop=cache.sole_lift=0;
    }
    cache.previous_actor_position=actor.position;
    // Carry a planted anchor in the physical support's frame. Actor scale
    // does not belong in this frame since the coordinates are in metres.
    std::array<V,2> support_motion{};
    for(int side=0;side<2;++side){
        if(!cache.supports[side])continue;
        const auto support=cache.supports[side];
        if(!world_.transforms.contains(support)||!world_.colliders.contains(support)||!world_.entity_active(support)){
            cache.locked[side]=cache.previous_planted[side]=false;
            cache.previous_sole_points[side].clear();
            continue;
        }
        const auto next=support_frame(world_.transforms.at(support));
        const auto delta=product(inverse_rigid(cache.support_frames[side]),next);
        const V prior_position=sub(actor.position,actor_delta);
        support_motion[side]=sub(point(prior_position,delta),prior_position);
        if(!cache.previous_planted[side])continue;
        cache.anchors[side]=point(cache.anchors[side],delta);
        for(auto& p:cache.previous_sole_points[side])p=point(p,delta);
        cache.plant_normals[side]=unit(sub(point(cache.plant_normals[side],delta),position(delta)));
        cache.plant_yaws[side]+=std::atan2(delta[8],delta[10])*57.29577951308232;
    }
    const double duration=(active->second.end_frame-active->second.start_frame)/active->second.frame_rate;
    const bool allowed=controller->second.grounded;
    const auto landing=character_land_seconds_.find(actor_id);
    // Physics has already advanced, while the graph still reflects the
    // previous tick. Do not mistake the last airborne descent for a stair.
    const auto graph_grounded=character_was_grounded_.find(actor_id);
    const bool touchdown=allowed&&actor_delta.y<0&&graph_grounded!=character_was_grounded_.end()&&!graph_grounded->second;
    const bool touching_down=touchdown||(allowed&&landing!=character_land_seconds_.end()&&landing->second>0);
    // Begin extending the legs before the collision body lands. A target
    // below the character moves with its descent until actual contact.
    // Never pin the feet, move the actor or inhibit takeoff in this phase.
    double descent=0,air_gap=0;
    if(!allowed&&cache.root_initialized&&seconds>0&&actor_delta.y<0){
        PhysicsRayHit floor;
        const double distance=std::clamp(-actor_delta.y*.14/seconds,.06,.78);
        if(surface(actor.position,floor)){
            air_gap=std::max(0.0,actor.position.y+capsule.center_offset.y-capsule.half_extents.y-floor.point.y);
            descent=std::clamp(1-air_gap/distance,0.0,1.0);
        }
    }
    if(cache.root_initialized&&allowed&&!touching_down)cache.visual_root_offset+=cache.previous_root_y-actor.position.y;
    if(touching_down)cache.visual_root_offset=0;
    cache.previous_root_y=actor.position.y;cache.root_initialized=true;
    cache.visual_root_offset=std::clamp(cache.visual_root_offset,-.3,.3)*std::exp(-std::max(0.0,seconds)*10);
    // A thigh helper can sit beneath a spine chain. Compensate at the
    // true pelvis so thick footwear does not shorten the legs or twist the
    // knees. The clip still supplies all hip motion and the knee pole.
    const auto pelvis=cache.pelvis;
    const auto hip_bone=skeleton.joints.begin()+pelvis;
    double needed_lift=0;
    for(std::size_t side=0;side<2;++side){
        const auto& foot=skeleton.joints[chains[side][2]].world;
        needed_lift=std::max(needed_lift,cache.ankle_clearance[side]+.003-foot[13]);
    }
    // Bound the adjustment by footwear depth, not by how fast the clip
    // happens to be moving. Keep it stable through the airborne interval.
    if(allowed){
        const double target=std::min(needed_lift,std::max(cache.ankle_clearance[0],cache.ankle_clearance[1]));
        cache.sole_lift+=cache.pelvis_initialized?(target-cache.sole_lift)*(1-std::exp(-seconds*18)):target;
    }
    hip_bone->world[13]+=cache.visual_root_offset+cache.sole_lift;
    descendants(skeleton,affected,static_cast<std::size_t>(hip_bone-skeleton.joints.begin()));
    bool settling=descent>0||(!touching_down&&allowed&&active->second.reference_speed<=0&&
                        !motion.previous_animation_id_.empty()&&
                        motion.animation_blend_elapsed_seconds_<motion.animation_blend_duration_seconds_);
    std::array<double,2> support_height{.003,.003};
    if(descent>0){
        for(std::size_t side=0;side<2;++side){
            const auto& ankle=skeleton.joints[chains[side][2]].world;
            support_height[side]+=air_gap+std::max(0.0,ankle[13]-cache.ankle_clearance[side])*(1-descent);
        }
    }
    const auto find_support=[&](V p,PhysicsRayHit& hit){
        if(descent>0)p.y=std::min(p.y,actor.position.y-air_gap+.25);
        return surface(p,hit);
    };
    // A tucked airborne pose may put a heel across the centreline. Bring
    // the ankle under its own hip as ground approaches, in the character's
    // actual lateral frame, and use that same target at first contact.
    std::array<V,2> stance_offset{};
    constexpr double release_duration=.16;
    double pelvis_drop=0.0;
    double landing_drop=0.0;
    for(std::size_t side=0;side<2;++side){
        auto points=samples(side);if(points.empty())continue;
        V center{};for(const auto p:points)center=add(center,p);center=mul(center,1.0/static_cast<double>(points.size()));
        const double phase=duration>0?std::fmod(motion.animation_time_seconds_/duration+(side==0?0:.5),1.0):0;
        const bool desired_contact=allowed&&(active->second.reference_speed<=0||phase<active->second.stance_fraction);
        const auto begin_release=[&](){if(cache.locked[side]){cache.release_anchors[side]=cache.anchors[side];cache.release_age[side]=0;}cache.locked[side]=false;};
        // A reversal can exhaust reach early and then bring the foot back
        // under the hip before the clip leaves its stance window. Permit a
        // new contact after the release arc, only inside a stable reach.
        if(cache.released[side]&&desired_contact&&cache.release_age[side]>=release_duration){
            const auto [thigh,knee,ankle]=chains[side];
            const auto hip=position(skeleton.joints[thigh].world);
            const auto foot=position(skeleton.joints[ankle].world);
            const auto upper=length(sub(position(skeleton.joints[knee].world),hip));
            if(std::hypot(foot.x-hip.x,foot.z-hip.z)<upper)cache.released[side]=false;
        }
        if(settling&&!(desired_contact&&cache.previous_planted[side])){
            // Follow a swing into the new stance, but keep supporting the
            // character on a foot that has already reached the ground.
            cache.locked[side]=cache.released[side]=cache.orientation_initialized[side]=false;
            cache.release_age[side]=1;
        }
        else if(!desired_contact){begin_release();cache.released[side]=false;}
        else if((!cache.released[side]||active->second.reference_speed<=0)&&!cache.locked[side]){cache.anchors[side]=add(center,stance_offset[side]);cache.locked[side]=true;cache.orientation_initialized[side]=false;}
        if(cache.locked[side]){
            const auto [thigh,knee,ankle]=chains[side];(void)knee;
            const V hip=add(point(position(skeleton.joints[thigh].world),yaw(actor.rotation.y)),actor.position);
            const V foot=add(point(position(skeleton.joints[ankle].world),yaw(actor.rotation.y)),actor.position);
            const V target=add(foot,{cache.anchors[side].x-center.x,0,cache.anchors[side].z-center.z});
            const auto& j=skeleton.joints;
            const double leg_length=length(sub(position(j[thigh].world),position(j[knee].world)))+
                                    length(sub(position(j[knee].world),position(j[ankle].world)));
            // An imported child's and an adult's stride cannot share a
            // fixed world-space cutoff. Reserve some vertical reach here,
            // then check the actual tilted target after pelvis adjustment.
            if(std::hypot(target.x-hip.x,target.z-hip.z)>.80*leg_length){
                if(cache.previous_planted[side]){begin_release();cache.released[side]=true;}
                else cache.locked[side]=false;
            }
        }
        cache.release_age[side]+=std::max(0.0,seconds);
        const bool anticipate=allowed&&active->second.reference_speed>0.0&&phase>.78;
        if(!cache.locked[side]&&!anticipate&&!settling)continue;
        const V horizontal=cache.locked[side]?V{cache.anchors[side].x-center.x,0,cache.anchors[side].z-center.z}:stance_offset[side];
        double gap=std::numeric_limits<double>::infinity();V predicted_normal{0,1,0};
        for(auto p:points){p=add(p,horizontal);PhysicsRayHit hit;if(find_support(p,hit)&&p.y-hit.point.y<gap){gap=p.y-hit.point.y;predicted_normal=hit.normal;}}
        if(!std::isfinite(gap))continue;
        const auto [thigh,knee,ankle]=chains[side];
        const V hip=position(skeleton.joints[thigh].world),bend=position(skeleton.joints[knee].world),foot=position(skeleton.joints[ankle].world);
        const auto original=skeleton.joints[ankle].world;
        auto& foot_matrix=skeleton.joints[ankle].world;
        if(cache.locked[side]&&cache.orientation_initialized[side]){
            orient(side,foot_matrix,cache.plant_yaws[side],cache.plant_normals[side]);
        }else{
            orient(side,foot_matrix,authored_heading[side],predicted_normal);
        }
        descendants(skeleton,affected,ankle);
        auto tilted=samples(side);V tilted_center{};
        for(const auto p:tilted)tilted_center=add(tilted_center,p);
        tilted_center=mul(tilted_center,1.0/static_cast<double>(tilted.size()));
        const bool acquiring=cache.locked[side]&&!cache.previous_planted[side];
        V planned_horizontal=cache.locked[side]?V{cache.anchors[side].x-tilted_center.x,0,cache.anchors[side].z-tilted_center.z}:
                             (descent>0?V{center.x-tilted_center.x,0,center.z-tilted_center.z}:V{});
        if(descent>0||(acquiring&&touching_down)){
            // Levelling a pointed toe changes the heel's lateral position.
            // Make both the *projected* ankle and boot clear their own hip
            // before planting, independent of roll and bent ankle axes.
            const V other=position(skeleton.joints[chains[1-side][0]].world);
            const V across=point(sub(hip,other),rotation);
            const V outward=unit({across.x,0,across.z},{0,0,0});
            const V hip_world=add(point(hip,rotation),actor.position);
            const V ankle_world=add(point(foot,rotation),actor.position);
            const V from_ankle=sub(hip_world,add(ankle_world,planned_horizontal));
            const V from_boot=sub(hip_world,add(tilted_center,planned_horizontal));
            const double amount=std::max({0.0,dot(from_ankle,outward),dot(from_boot,outward)});
            stance_offset[side]=mul(outward,amount*(touching_down?1.0:descent));
            planned_horizontal=add(planned_horizontal,stance_offset[side]);
            if(acquiring)cache.anchors[side]=add(cache.anchors[side],stance_offset[side]);
        }
        gap=std::numeric_limits<double>::infinity();
        EntityId support{};
        for (const auto p : tilted) {
            PhysicsRayHit hit;
            if (!find_support(add(p, planned_horizontal), hit)) continue;
            if (p.y - hit.point.y < gap) {
                gap = p.y - hit.point.y;
                support = hit.entity;
            }
        }
        skeleton.joints[ankle].world=original;descendants(skeleton,affected,ankle);
        if(!std::isfinite(gap))continue;
        if (cache.locked[side] && allowed && !world_.ground_surfaces.empty()) {
            // On soft surfaces the sole settles into its normal 3 mm air
            // gap. Keep a separation margin above the solid collider.
            const double depth = world_.ground_response(support).depth_m;
            support_height[side] -= std::clamp(depth / world_.simulation_settings.meters_per_world_unit, 0., .0025);
        }
        if(acquiring){
            // Choose a reachable spot beside a blocker *before* reserving
            // the stride. Otherwise every frame can try to advance into
            // the same wall and then be pushed back after the solve.
            const auto down=add(planned_horizontal,{0,support_height[side]-gap,0});
            for(auto& p:tilted)p=add(p,down);
            const V avoid=side_clearance(tilted,add(tilted_center,down));
            if(length(avoid)>1.e-6){
                cache.anchors[side]=add(cache.anchors[side],avoid);
                planned_horizontal=add(planned_horizontal,avoid);
                double adjusted=std::numeric_limits<double>::infinity();
                for(const auto p:tilted){
                    PhysicsRayHit hit;
                    if(surface(add(p,avoid),hit))adjusted=std::min(adjusted,p.y-down.y-hit.point.y);
                }
                if(std::isfinite(adjusted))gap=adjusted;
            }
        }
        const V foot_world=add(point(foot,yaw(actor.rotation.y)),actor.position);
        // Sole vertices can retain a small shin influence. Reserve reach for
        // their measured deformed extent, including the actual ankle tilt.
        const double vertical=(support_height[side]-gap)*(gap>support_height[side]?1.1:1.0);
        const V target=to_model(add(foot_world,add(planned_horizontal,{0,vertical,0})));
        // Reserve only the reach actually needed for the tilted sole.
        // A fixed percentage plus hip drop forces a squat even at rest.
        const double reach=(length(sub(bend,hip))+length(sub(foot,bend)))-.005;
        const double planar=(target.x-hip.x)*(target.x-hip.x)+(target.z-hip.z)*(target.z-hip.z);
        const double down=std::sqrt(std::max(.01,reach*reach-planar));
        const double needed=hip.y-target.y-down+.1*std::sqrt(std::max(0.0,1-predicted_normal.y*predicted_normal.y));
        // Once the torso has climbed onto higher ground, a trailing lock
        // should yield rather than pull the leading leg through the tread.
        // Transfer weight using the same settling solve as a landing.
        const double ground=capsule.center_offset.y-capsule.half_extents.y;
        if(cache.locked[side]&&cache.previous_planted[side]&&active->second.reference_speed>0&&
           needed>.25*reach&&target.y<cache.ankle_clearance[side]+ground-.06){
            settling=true;
            begin_release();
            cache.released[side]=true;
            continue;
        }
        pelvis_drop=std::max(pelvis_drop,needed);
        if(acquiring)landing_drop=std::max(landing_drop,needed);
    }
    const double drop=std::clamp(pelvis_drop,0.0,.42);
    if(touchdown)cache.pelvis_drop=drop;
    else {
        // A new contact needs the estimated reach this tick. Exponential
        // smoothing alone can leave the foot short for its entire stance.
        // Keep the same speed limit on both drop and actual pelvis motion.
        const double smoothed=cache.pelvis_drop+(drop-cache.pelvis_drop)*(1-std::exp(-std::max(0.0,seconds)*35));
        const double next=std::max(smoothed,std::min(drop,landing_drop));
        cache.pelvis_drop+=std::clamp(next-cache.pelvis_drop,-2.4*seconds,2.4*seconds);
    }
    {
        const double prior_height=hip_bone->world[13];
        double height=prior_height+actor.position.y-(cache.pelvis_drop>1e-6?cache.pelvis_drop:0);
        if(allowed&&cache.pelvis_initialized){
            const double previous=cache.previous_pelvis_y+(touching_down?std::min(0.0,actor_delta.y):0);
            height=previous+std::clamp(height-previous,-2.4*seconds,2.4*seconds);
        }
        hip_bone->world[13]=height-actor.position.y;
        if(std::abs(hip_bone->world[13]-prior_height)>1.e-12)
            descendants(skeleton,affected,static_cast<std::size_t>(pelvis));
        cache.previous_pelvis_y=height;cache.pelvis_initialized=true;
    }
    for(std::size_t side=0;side<2;++side){
        auto points=samples(side);if(points.empty())continue;
        V center{};for(const auto p:points)center=add(center,p);center=mul(center,1.0/static_cast<double>(points.size()));
        bool planted=cache.locked[side];
        double release_phase=std::clamp(cache.release_age[side]/release_duration,0.0,1.0);
        double release_weight=1.0-release_phase*release_phase*(3-2*release_phase);
        V horizontal=stance_offset[side];
        if(planted)horizontal={cache.anchors[side].x-center.x,0,cache.anchors[side].z-center.z};
        else if(release_phase<1.0)horizontal=mul({cache.release_anchors[side].x-center.x,0,cache.release_anchors[side].z-center.z},release_weight);
        // Both an existing lock and the first frame of its release refer
        // to the same anchor. Compute support and reach in one probe pass.
        double lowest=std::numeric_limits<double>::infinity(),tilt_margin=0;
        V normal{0,1,0};
        for(auto p:points){
            p=add(p,horizontal);
            PhysicsRayHit hit;
            if(!find_support(p,hit))continue;
            const double gap=p.y-hit.point.y;
            if(gap<lowest){lowest=gap;normal=hit.normal;}
            if(planted&&hit.normal.y<1)tilt_margin=std::max(tilt_margin,.1*std::sqrt(1-hit.normal.y*hit.normal.y));
        }
        const bool grounded=std::isfinite(lowest);
        // Release only an established plant. The authored toe may point
        // down before the ankle is levelled, so its raw reach cannot reject
        // a new contact. The final measured gap decides acquisition.
        if(planted&&cache.previous_planted[side]&&grounded&&!touching_down){
            const auto [thigh,knee,ankle]=chains[side];
            const V hip=position(skeleton.joints[thigh].world),bend=position(skeleton.joints[knee].world),foot=position(skeleton.joints[ankle].world);
            const V target=add(foot,point(add(horizontal,{0,support_height[side]-lowest-tilt_margin,0}),inverse_rotation));
            if(length(sub(target,hip))>length(sub(bend,hip))+length(sub(foot,bend))-.003){
                cache.release_anchors[side]=cache.anchors[side];cache.release_age[side]=0;
                cache.locked[side]=false;cache.released[side]=true;
                planted=false;release_phase=0;release_weight=1;
            }
        }
        double correction=0,reach_limit=0;
        bool refresh_points=false;
        const auto previous_authored=cache.previous_authored_centers[side];
        cache.previous_authored_centers[side]=center;
        if(grounded&&(allowed||settling||lowest<0)){
            const double clearance=(planted||settling)?support_height[side]:(release_phase<1.0?.003+.08*std::sin(3.14159265358979323846*release_phase):.035);
            correction=std::clamp(clearance-lowest,-.35,.35);
            // A grounded transition can be between two very different
            // poses. Release its horizontal anchor, not vertical support.
            if(!planted&&!settling)correction=std::max(0.0,correction);
            const auto [thigh,knee,ankle]=chains[side];
            const auto solve=[&](V target){solve_two_bone(skeleton,affected,chains[side],target,reach_limit);};
            const auto& actor_rotation=rotation;
            const V foot_world=add(point(position(skeleton.joints[ankle].world),actor_rotation),actor.position);
            const auto authored_orientation=skeleton.joints[ankle].world;
            solve(to_model(add(foot_world,add(horizontal,{0,correction,0}))));
            copy_rotation(skeleton.joints[ankle].world,authored_orientation);
            {
                auto& m=skeleton.joints[ankle].world;
                if(planted){
                    if(!cache.orientation_initialized[side]){
                        cache.plant_yaws[side]=authored_heading[side];
                        cache.plant_normals[side]=normal;cache.orientation_initialized[side]=true;
                    }
                    if (deforming_terrain) {
                        // The ankle pivot stays put while the supporting plane
                        // tilts. Track the normal at the locked patch center
                        // rather than whichever toe happens to be lowest.
                        PhysicsRayHit patch;
                        if (find_support(add(center,horizontal),patch) && patch.entity &&
                            world_.colliders.at(patch.entity).terrain_wave &&
                            (!cache.previous_planted[side] || patch.entity==cache.supports[side]))
                            cache.plant_normals[side]=patch.normal;
                    }
                    orient(side,m,cache.plant_yaws[side],cache.plant_normals[side]);
                }else if(settling){
                    orient(side,m,authored_heading[side],normal);
                }else if(allowed&&release_phase<1.0&&cache.orientation_initialized[side]){
                    const auto world_orientation=ankle_basis(side,authored_orientation);
                    const double next_yaw=authored_heading[side];
                    const double blend=1-release_weight;
                    const double heading=cache.plant_yaws[side]+std::remainder(next_yaw-cache.plant_yaws[side],360.0)*blend;
                    const V up=unit(add(mul(cache.plant_normals[side],1-blend),mul(V{world_orientation[4],world_orientation[5],world_orientation[6]},blend)));
                    orient(side,m,heading,up);
                }
                descendants(skeleton,affected,ankle);
                auto orientation=m;
                // Tilt changes the sole pivot; re-solve the leg instead of
                // translating the ankle independently and stretching the shin.
                for(int iteration=0;iteration<4;++iteration){
                    points=samples(side);refresh_points=false;
                    V measured{};double gap=std::numeric_limits<double>::infinity();
                    for(const auto p:points){measured=add(measured,p);PhysicsRayHit hit;if(find_support(p,hit))gap=std::min(gap,p.y-hit.point.y);}
                    if(!std::isfinite(gap))break;
                    measured=mul(measured,1.0/static_cast<double>(points.size()));
                    if((planted||settling)&&iteration==0){
                        const auto support_normal=planted?cache.plant_normals[side]:normal;
                        const auto measured_normal=sole_normal(points,measured,support_normal);
                        if(dot(support_normal,measured_normal)<.999999){
                            turn(m,point(measured_normal,inverse_rotation),point(support_normal,inverse_rotation));
                            orientation=m;
                            descendants(skeleton,affected,ankle);refresh_points=true;
                            continue;
                        }
                    }
                    const V desired_center=planted?cache.anchors[side]:add(center,horizontal);
                    const double vertical=(planted||settling)?clearance-gap:std::max(0.0,clearance-gap);
                    const V shift{desired_center.x-measured.x,std::clamp(vertical,-.15,.15),desired_center.z-measured.z};
                    if(length(shift)<.00025)break;
                    const V current=add(point(position(skeleton.joints[ankle].world),actor_rotation),actor.position);
                    solve(to_model(add(current,shift)));
                    auto& corrected=skeleton.joints[ankle].world;
                    copy_rotation(corrected,orientation);
                    descendants(skeleton,affected,ankle);refresh_points=true;
                }
            }
            if(!cache.previous_sole_points[side].empty()&&seconds>0){
                const auto& previous=cache.previous_sole_points[side];V old_center{};
                for(const auto p:previous)old_center=add(old_center,p);old_center=mul(old_center,1.0/static_cast<double>(previous.size()));
                if(refresh_points){points=samples(side);refresh_points=false;}
                V desired{};for(const auto p:points)desired=add(desired,p);desired=mul(desired,1.0/static_cast<double>(points.size()));
                // The entire stride must fit into the unplanted fraction
                // of the cycle. A smoothstep swing peaks at 1.5 times that
                // average. Measure travel relative to the moving support.
                const auto stride=sub(actor_delta,support_motion[side]);
                const double swing=std::clamp(1-active->second.stance_fraction,.1,1.0);
                const double travel_budget=active->second.reference_speed>0?
                    1.5*std::hypot(stride.x,stride.z)/swing:0;
                const double maximum=std::max(6.0*seconds,travel_budget);
                if(!cache.previous_planted[side])old_center=add(old_center,support_motion[side]);
                if(descent>0||touching_down)old_center.y+=std::min(0.0,actor_delta.y);
                const V travel=sub(desired,old_center);const double distance=length(travel);
                if(distance>maximum&&!(planted&&cache.previous_planted[side])){
                    V limited=add(old_center,mul(travel,maximum/distance));
                    // If a riser blocks the bounded path, lift before advancing
                    // horizontally. Do not teleport the swing foot onto it.
                    double gap=std::numeric_limits<double>::infinity();
                    for(auto p:points){p=add(p,sub(limited,desired));PhysicsRayHit hit;if(find_support(p,hit))gap=std::min(gap,p.y-hit.point.y);}
                    if(gap<.003){
                        const double required=.003-gap;
                        if(limited.y+required-old_center.y>maximum){limited.x=old_center.x;limited.z=old_center.z;limited.y=old_center.y+maximum;}
                        else limited.y+=required;
                    }
                    const auto orientation=skeleton.joints[ankle].world;
                    const V current=add(point(position(skeleton.joints[ankle].world),actor_rotation),actor.position);
                    solve(to_model(add(current,sub(limited,desired))));
                    copy_rotation(skeleton.joints[ankle].world,orientation);descendants(skeleton,affected,ankle);
                    refresh_points=true;
                    if(planted){planted=false;cache.locked[side]=false;cache.released[side]=false;}
                }
            }
        }
        // When the last ray loses support the clip still owns the jump.
        // Fade just the residual IK offset, in actor-relative metres, so it
        // cannot vanish in one tick or slow the character's flight.
        if(!allowed&&descent<=0&&seconds>0&&!cache.previous_sole_points[side].empty()){
            V prior{};
            for(const auto& p:cache.previous_sole_points[side])prior=add(prior,p);
            prior=mul(prior,1.0/static_cast<double>(cache.previous_sole_points[side].size()));
            const V raw_motion=sub(sub(center,previous_authored),actor_delta);
            const V carry=sub(prior,previous_authored);
            const double distance=length(carry);
            const double speed=6.0*seconds;
            if(distance>speed||release_phase<1.0){
                V desired=add(center,mul(carry,distance>speed?1-speed/distance:0.0));
                // A clip switch at takeoff can move the authored foot to the
                // opposite end of the stride. Crossfade that handoff as well.
                const V offset=sub(desired,add(prior,actor_delta));
                if(release_phase<1.0&&length(raw_motion)>speed&&length(offset)>speed)
                    desired=add(add(prior,actor_delta),mul(offset,speed/length(offset)));
                if(refresh_points)points=samples(side);
                V measured{};
                for(const auto& p:points)measured=add(measured,p);
                measured=mul(measured,1.0/static_cast<double>(points.size()));
                V shift=sub(desired,measured);
                for(const auto& p:points){
                    PhysicsRayHit hit;
                    if(surface(add(p,shift),hit))shift.y=std::max(shift.y,hit.point.y+.003-p.y);
                }
                const auto ankle=chains[side][2];
                const auto saved=skeleton.joints[ankle].world;
                solve_two_bone(skeleton,affected,chains[side],add(position(saved),point(shift,inverse_rotation)),reach_limit);
                copy_rotation(skeleton.joints[ankle].world,saved);
                descendants(skeleton,affected,ankle);refresh_points=true;
            }
        }
        // Release interpolation and moving obstacles can both introduce a
        // lateral contact even when the vertical stance target was reached.
        if(refresh_points)points=samples(side);
        V measured_center{};
        for(const auto& p:points)measured_center=add(measured_center,p);
        measured_center=mul(measured_center,1.0/static_cast<double>(points.size()));
        const V avoid=side_clearance(points,measured_center);
        if(length(avoid)>1.e-6){
            const auto ankle=chains[side][2];
            const auto saved=skeleton.joints[ankle].world;
            const V target=add(position(saved),point(avoid,inverse_rotation));
            solve_two_bone(skeleton,affected,chains[side],target,reach_limit);
            copy_rotation(skeleton.joints[ankle].world,saved);
            descendants(skeleton,affected,ankle);
            if(planted)cache.anchors[side]=add(cache.anchors[side],avoid);
            points=samples(side);
        }
        // A horizontal correction or reach-limited step may put the foot
        // back below the floor. Check the actual resulting sole after IK.
        double minimum{},maximum{};
        PhysicsRayHit sole_hit{};
        const auto measure_support=[&](){
            center={};minimum=std::numeric_limits<double>::infinity();maximum=-minimum;
            for(const auto& p:points){
                center=add(center,p);
                PhysicsRayHit hit;
                if(!surface(p,hit))continue;
                const double gap=p.y-hit.point.y;
                if(gap<minimum){minimum=gap;sole_hit=hit;}
                maximum=std::max(maximum,gap);
            }
        };
        measure_support();
        if(std::isfinite(minimum)&&minimum<0){
            const auto ankle=chains[side][2];
            const auto saved=skeleton.joints[ankle].world;
            solve_two_bone(skeleton,affected,chains[side],add(position(saved),{0,.003-minimum,0}),reach_limit);
            copy_rotation(skeleton.joints[ankle].world,saved);
            descendants(skeleton,affected,ankle);
            points=samples(side);
            measure_support();
        }
        center=mul(center,1.0/static_cast<double>(points.size()));
        double vertex_speed=0;
        if(planted&&cache.previous_planted[side]&&seconds>0&&cache.previous_sole_points[side].size()==points.size()){
            for(std::size_t i=0;i<points.size();++i)vertex_speed=std::max(vertex_speed,std::hypot(points[i].x-cache.previous_sole_points[side][i].x,points[i].z-cache.previous_sole_points[side][i].z)/seconds);
        }
        const EntityId support_id=sole_hit.entity;
        double penetration=0;
        if(mesh_terrain && support_id && world_.colliders.at(support_id).shape==ColliderShape::triangle_mesh)
            penetration=std::max(0.,-minimum);
        for(const auto p:points)for(const auto& obstacle:obstacles){const auto relative=sub(p,obstacle.center);
            const double depth=std::min({obstacle.extents.x-std::abs(dot(relative,obstacle.basis[0])),obstacle.extents.y-std::abs(dot(relative,obstacle.basis[1])),obstacle.extents.z-std::abs(dot(relative,obstacle.basis[2]))});
            penetration=std::max(penetration,depth);
        }
        if(!grounded||!std::isfinite(minimum)||std::abs(minimum)>.01||
           (cache.previous_planted[side]&&support_id!=cache.supports[side])){
            planted=false;cache.locked[side]=false;
        }
        if(planted&&!cache.previous_planted[side])++cache.plant_serial[side];
        // Only the first real simulation tick of a confirmed plant can
        // transfer material. Support motion and paused evaluations do not
        // create more prints. Include clean receivers for carried pigment.
        if (planted && seconds > 0. && cache.printed_plant_serial[side] != cache.plant_serial[side]) {
            cache.printed_plant_serial[side] = cache.plant_serial[side];
            if (cache.trails[side].remaining_m > 0. || world_.ground_response(support_id).kind != GroundKind::dry) {
                if (const auto stamp = measure_footprint(points, cache.plant_yaws[side], sole_hit, surface)) {
                    record_foot_plant(actor_id, support_id, side == 0, stamp->center, stamp->normal,
                                      stamp->forward, stamp->width, stamp->length);
                }
            }
        }
        cache.previous_sole_points[side]=std::move(points);cache.previous_planted[side]=planted;
        if(std::isfinite(minimum)){
            cache.supports[side]=support_id;
            const auto frame=support_id?support_frame(world_.transforms.at(support_id)):yaw(0);
            cache.support_frames[side]=frame;
            FootContactDiagnostic contact;
            contact.side=side==0?"left":"right";
            contact.sole_vertices=cache.previous_sole_points[side].size();contact.sole_center=center;
            contact.minimum_gap=minimum;contact.maximum_gap=maximum;contact.planted=planted;
            contact.correction=correction;contact.reach_limit=reach_limit;contact.pelvis_drop=cache.pelvis_drop;
            contact.maximum_vertex_speed=vertex_speed;contact.maximum_penetration=penetration;
            contact.actor_id=actor_id;contact.support_id=support_id;contact.plant_serial=cache.plant_serial[side];
            const auto body=world_.rigid_bodies.find(support_id);
            contact.support_static=!support_id||body==world_.rigid_bodies.end()||(!body->second.dynamic&&!body->second.kinematic);
            contact.support_local_center=point(center,inverse_rigid(frame));
            if (mesh_terrain && support_id) {
                const auto& ground=world_.colliders.at(support_id);
                if (ground.terrain_wave && ground.cooked) {
                    // A wave changes the triangle under the measured sole
                    // without moving the rigid transform. Interpolate its
                    // actual vertex displacement, never a solver target.
                    contact.support_deforming=true;
                    contact.support_static=false;
                    double nearest=std::numeric_limits<double>::infinity();
                    terrain_meshes_.visit(center.x,center.z,[&](const CrowdFloor& face) {
                        double height;
                        if (face.entity!=support_id || !face.supports(center.x,center.z,height) ||
                            face.normal.y<slope_cos || std::abs(height-center.y)>=nearest) return;
                        const auto& mesh=*ground.cooked;
                        const auto& tri=mesh.triangles.at(face.source_triangle);
                        const auto& rest=ground.terrain_wave->rest->vertices;
                        const auto delta=[&](std::size_t i) {
                            return mesh.vertices[tri[i]].y-rest[tri[i]].y;
                        };
                        const double x=center.x-face.top.x,z=center.z-face.top.z;
                        const double u=x*face.along.x+z*face.along.z;
                        const double v=x*face.across.x+z*face.across.z;
                        const double dy=(1.-u-v)*delta(0)+u*delta(1)+v*delta(2);
                        contact.support_deformation_y=dy*world_.transforms.at(support_id).scale.y;
                        nearest=std::abs(height-center.y);
                    });
                }
            }
            foot_contacts_.push_back(std::move(contact));
        }
    }
    // Keep local channels in sync with the evaluated pose, including the
    // centimetre-scaled bind matrices common in FBX characters.
    for(const auto& chain:chains)for(auto index:chain){
        auto& j=skeleton.joints[index];
        j.local=sampled_joint_local(j,skeleton);
    }
    if(hip_bone->parent_index>=0)hip_bone->local=sampled_joint_local(*hip_bone,skeleton);
    else hip_bone->local=product(hip_bone->world,pose.restore);
}
} // namespace tc::runtime
