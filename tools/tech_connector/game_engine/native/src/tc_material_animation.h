#pragma once

#include "tc_runtime_core.h"
#include <algorithm>
#include <charconv>
#include <cmath>
#include <stdexcept>

namespace tc::runtime {
struct MaterialAnimation {
    struct Key { double time; TcGraphVector3 value; };
    struct Track {
        std::string channel;
        int mask_id{}; // One-based public parameter, zero for a material property.
        float Renderable::*base{};
        float SurfaceDetail::*detail{};
        TcGraphVector3 SurfaceDetail::*color{};
        std::vector<Key> keys;
    };
    double duration{};
    double playback_rate{1}, offset{};
    bool loop{}, ping_pong{};
    std::string interpolation;
    std::vector<Track> tracks;
    std::shared_ptr<SurfaceDetail> output;

    static double scalar(const std::string& token, double low, double high) {
        double v{};
        const auto end=token.data()+token.size();
        const auto result=std::from_chars(token.data(),end,v);
        if (result.ec!=std::errc{} || result.ptr!=end || !std::isfinite(v) || v<low || v>high)
            throw std::runtime_error("Invalid material key value or time.");
        return v;
    }

    void add(const std::vector<std::string>& row, const Renderable& material, bool mask=false) {
        const bool remap=!row.empty() && row[0].ends_with("_V2");
        const std::size_t first=remap?9:6;
        if (row.size()<first+2 || (row[4]!="0" && row[4]!="1") ||
            (row[5]!="step" && row[5]!="linear" && row[5]!="smooth") ||
            (remap && row[8]!="0" && row[8]!="1"))
            throw std::runtime_error("Malformed material animation.");
        const double seconds=scalar(row[3],.01,86400.);
        const double rate=remap?scalar(row[6],-16.,16.):1.;
        const double start=remap?scalar(row[7],0.,86400.):0.;
        const bool reflect=remap && row[8]=="1";
        if (!tracks.empty() && (duration!=seconds || loop!=(row[4]=="1") || interpolation!=row[5] ||
                                playback_rate!=rate || offset!=start || ping_pong!=reflect))
            throw std::runtime_error("Inconsistent material clip settings.");
        duration=seconds;
        loop=row[4]=="1";
        interpolation=row[5];
        playback_rate=rate;
        offset=start;
        ping_pong=reflect;
        Track tr;
        tr.channel=row[2];
        double low=0, high=1;
        const auto& name=tr.channel;
        if (mask) {
            const double index=scalar(name,1.,64.);
            if (std::floor(index)!=index) throw std::runtime_error("Expected a whole mask parameter index.");
            tr.mask_id=static_cast<int>(index);
            tr.channel=std::to_string(tr.mask_id);
            low=-1.e8;
            high=1.e8;
        } else if (name=="roughness") tr.base=&Renderable::roughness;
        else if (name=="metalness") tr.base=&Renderable::metallic;
        else if (name=="clear_coat") tr.base=&Renderable::clear_coat;
        else if (name=="anisotropy") { tr.base=&Renderable::anisotropy; low=-1; }
        else if (name!="base_color") {
            if (!material.surface_detail || !name.starts_with("surface_detail."))
                throw std::runtime_error("A surface key needs a corresponding surface definition.");
            const auto field=name.substr(15);
            const float family=material.surface_detail->pattern;
            const bool pile=family==4 || family==5;
            if (field=="secondary_color") tr.color=&SurfaceDetail::accent;
            else if (field=="shadow_color") tr.color=&SurfaceDetail::shadow;
            else if (field=="scale") { tr.detail=&SurfaceDetail::scale; low=.1; high=4096; }
            else if (field=="detail") tr.detail=&SurfaceDetail::detail;
            else if (field=="variation") tr.detail=&SurfaceDetail::variation;
            else if (field=="wear") tr.detail=&SurfaceDetail::wear;
            else if (field=="wetness") tr.detail=&SurfaceDetail::wetness;
            else if (field=="toon") tr.detail=&SurfaceDetail::toon;
            else if (field=="rim") tr.detail=&SurfaceDetail::rim;
            else if (field=="ink") tr.detail=&SurfaceDetail::ink;
            else if (field=="halftone") tr.detail=&SurfaceDetail::halftone;
            else if (field=="highlight") tr.detail=&SurfaceDetail::highlight;
            else if (field=="fuzz" && (pile || family==1 || family==3)) tr.detail=&SurfaceDetail::fuzz;
            else if (field=="pile" && pile) tr.detail=&SurfaceDetail::pile;
            else if (field=="compression" && pile) tr.detail=&SurfaceDetail::compression;
            else if (field=="thickness" && family==1) tr.detail=&SurfaceDetail::thickness;
            else if (field=="scatter" && family==1) tr.detail=&SurfaceDetail::scatter;
            else if (field=="freckles" && family==1) tr.detail=&SurfaceDetail::freckles;
            else if (field=="intensity" && family>=9) { tr.detail=&SurfaceDetail::intensity; high=16; }
            else if (field=="width" && family>=9) tr.detail=&SurfaceDetail::width;
            else if (field=="phase" && (family==9 || family==10 || family==11 || family==14))
                tr.detail=&SurfaceDetail::phase;
            else throw std::runtime_error("Invalid material channel: "+name);
        }
        for (const auto& prior:tracks) if (prior.channel==tr.channel)
            throw std::runtime_error("Duplicate material animation channel.");
        const bool rgb=tr.color || name=="base_color";
        const std::size_t stride=rgb?4:2;
        if ((row.size()-first)%stride) throw std::runtime_error("Invalid material key arity.");
        for (std::size_t i=first;i<row.size();i+=stride) {
            Key key{scalar(row[i],0,duration),{}};
            if (!tr.keys.empty() && tr.keys.back().time>=key.time)
                throw std::runtime_error("Material key times must increase.");
            key.value.x=static_cast<float>(scalar(row[i+1],low,high));
            if (rgb) {
                key.value.y=static_cast<float>(scalar(row[i+2],low,high));
                key.value.z=static_cast<float>(scalar(row[i+3],low,high));
            }
            tr.keys.push_back(key);
        }
        tracks.push_back(std::move(tr));
    }

    // Map from world time once per clip. Reverse starts at the end of the
    // forward leg, so a non-looping reverse clip always ends on its first key.
    double position(double now) const noexcept {
        return offset+now*playback_rate+(playback_rate<0 ? duration : 0.);
    }

    double local_time(double now) const noexcept {
        const double span=ping_pong ? duration*2 : duration;
        if (span<=0.) return 0.;
        double time=position(now);
        if (loop) {
            time=std::fmod(time,span);
            if (time<0.) time+=span;
            if (!ping_pong && playback_rate<0 && time==0.) return duration;
        } else time=std::clamp(time,0.,span);
        return time>duration ? span-time : time;
    }

    bool playing(double now) const noexcept {
        if (playback_rate==0.) return false;
        const double elapsed=position(now);
        for (const auto& track:tracks) {
            if (track.keys.size()<2) continue;
            if (loop) return true;
            const double first=track.keys.front().time;
            if (playback_rate<0) {
                if (elapsed>first) return true;
            } else if (elapsed<(ping_pong ? 2*duration-first : track.keys.back().time)) return true;
        }
        return false;
    }

    TcGraphVector3 sample(const Track& tr, double time) const {
        if (time<=tr.keys.front().time) return tr.keys.front().value;
        if (time>=tr.keys.back().time) return tr.keys.back().value;
        const auto b=std::upper_bound(tr.keys.begin(),tr.keys.end(),time,
            [](double t,const Key& k){return t<k.time;});
        const auto& a=*(b-1);
        if (interpolation=="step") return a.value;
        float t=static_cast<float>((time-a.time)/(b->time-a.time));
        if (interpolation=="smooth") t=t*t*(3-2*t);
        return {std::lerp(a.value.x,b->value.x,t),std::lerp(a.value.y,b->value.y,t),
                std::lerp(a.value.z,b->value.z,t)};
    }

    void apply(Renderable& material, double now) {
        const double time=local_time(now);
        for (const auto& tr:tracks) {
            if (tr.mask_id) continue;
            const auto v=sample(tr,time);
            if (tr.base) material.*tr.base=v.x;
            else if (tr.detail || tr.color) {
                if (!material.surface_detail) continue;
                // One mutable copy per keyed actor. A copied world keeps its own pose.
                if (output!=material.surface_detail || output.use_count()>2) {
                    output=std::make_shared<SurfaceDetail>(*material.surface_detail);
                    material.surface_detail=output;
                }
                if (tr.detail) (*output).*tr.detail=v.x;
                else (*output).*tr.color=v;
            } else material.base_color=v;
        }
    }
};

inline void sample_materials(World& world) {
    for (auto& [id,clip]:world.material_animations) {
        if (auto it=world.renderables.find(id);it!=world.renderables.end()) {
            if (clip.use_count()>1) clip=std::make_shared<MaterialAnimation>(*clip);
            clip->apply(it->second,world.environment_seconds);
        }
    }
}
} // namespace tc::runtime
