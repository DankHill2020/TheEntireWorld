#pragma once

#include "tc_material_animation.h"

// The same numeric instruction stream drives pixel coverage and the optional
// persistent UV source. Field programs cannot read the camera or their own output.
namespace tc::runtime {
using MaskProgram = std::vector<std::array<float,4>>;

inline std::size_t mask_integer(const std::string& text, int low, int high) {
    const double v=MaterialAnimation::scalar(text,low,high);
    if (std::floor(v)!=v) throw std::runtime_error("Expected a whole mask index.");
    return static_cast<std::size_t>(v);
}

inline MaskProgram read_mask(const std::vector<std::string>& row, std::size_t start,
                             std::size_t length, bool source=false) {
    if (length<4 || length%4 || length>256 || row.size()<start+length)
        throw std::runtime_error("Expected 1 to 64 mask instructions.");
    MaskProgram program;
    for (std::size_t i=start; i<start+length; i+=4) {
        const int op=static_cast<int>(mask_integer(row[i],0,28));
        if (source && ((op>=4 && op<=9) || op>=26))
            throw std::runtime_error("UV fields cannot sample scene inputs or themselves.");
        const int count=(op<10 || op>=27) ? 0 : (op==20 || op==21) ? 3 :
            (op==16 || op==17 || op==18 || op==19 || op==23 || op==24) ? 1 : 2;
        std::array<float,4> item{static_cast<float>(op)};
        if (op==0) {
            item[1]=static_cast<float>(MaterialAnimation::scalar(row[i+1],-1e8,1e8));
            item[2]=static_cast<float>(mask_integer(row[i+2],0,64));
        }
        for (int a=1; a<=count; ++a)
            item[a]=static_cast<float>(mask_integer(row[i+a],0,static_cast<int>(program.size())-1));
        program.push_back(item);
    }
    return program;
}

inline void sample_mask_inputs(MaskProgram& code, const MaterialAnimation& animation, double seconds) {
    const auto time=animation.local_time(seconds);
    std::array<float,65> values{};
    for (const auto& track:animation.tracks) values[track.mask_id]=animation.sample(track,time).x;
    for (auto& row:code) if (row[0]==0 && row[2]>0) row[1]=values[static_cast<unsigned>(row[2])];
}

struct MaterialFieldState {
    MaskProgram source;
    std::vector<float> seed, next, injection;
    double remaining{};
    std::uint64_t tick{};
    float flow_u{},flow_v{},decay{};
    bool dynamic{}, changing_source{};

    static float unit(float v) { return std::clamp(v,0.f,1.f); }
    static float ease(float t) { return t*t*(3.f-2.f*t); }
    static float hash(std::uint32_t x,std::uint32_t y) {
        auto h=x*0x8da6b343U+y*0xd8163841U+0x9e3779b9U;
        h=(h^(h>>16))*0x7feb352dU;
        h=(h^(h>>15))*0x846ca68bU;
        return float((h^(h>>16))>>8)/16777216.f;
    }
    static float noise(float x,float y) {
        const auto ix=static_cast<std::uint32_t>(static_cast<int>(std::clamp(std::floor(x),-1e9f,1e9f)));
        const auto iy=static_cast<std::uint32_t>(static_cast<int>(std::clamp(std::floor(y),-1e9f,1e9f)));
        const float a=ease(x-std::floor(x)), b=ease(y-std::floor(y));
        return std::lerp(std::lerp(hash(ix,iy),hash(ix+1,iy),a),
                         std::lerp(hash(ix,iy+1),hash(ix+1,iy+1),a),b);
    }

    // Evaluate short contiguous strips. Each opcode dispatch covers a full
    // strip of texels, so arithmetic can vectorize and the scratch fits L1.
    void evaluate_source(unsigned side) {
        constexpr unsigned width=32;
        alignas(64) float values[64][width];
        injection.resize(side*side);
        const float seconds=float(tick)/30.f;
        for (unsigned row=0;row<side;++row) {
            const float v=float(row)/(side-1);
            for (unsigned start=0;start<side;start+=width) {
                const unsigned count=std::min(width,side-start);
                unsigned index=0;
                for (const auto& r:source) {
                    const int op=static_cast<int>(r[0]);
                    const auto* x=values[op>=10 ? int(r[1]):0];
                    const auto* y=values[op>=10 ? int(r[2]):0];
                    const auto* z=values[op>=10 ? int(r[3]):0];
                    auto* dst=values[index++];
                    auto fill=[&](auto compute) {
                        for (unsigned i=0;i<count;++i) {
                            const float f=compute(i);
                            dst[i]=std::isfinite(f)?f:0.f;
                        }
                    };
                    switch(op) {
                    case 0: std::fill_n(dst,count,r[1]); break;
                    case 1: fill([&](auto i){return float(start+i)/(side-1);});break;
                    case 2: std::fill_n(dst,count,v); break;
                    case 3: std::fill_n(dst,count,seconds); break;
                    case 10: fill([&](auto i){return x[i]+y[i];});break;
                    case 11: fill([&](auto i){return x[i]-y[i];});break;
                    case 12: fill([&](auto i){return x[i]*y[i];});break;
                    case 13: fill([&](auto i){return std::abs(y[i])<1.e-6f ? 0.f : x[i]/y[i];});break;
                    case 14: fill([&](auto i){return std::min(x[i],y[i]);});break;
                    case 15: fill([&](auto i){return std::max(x[i],y[i]);});break;
                    case 16: fill([&](auto i){return std::abs(x[i]);});break;
                    case 17: fill([&](auto i){return std::sin(x[i]);});break;
                    case 18: fill([&](auto i){return std::cos(x[i]);});break;
                    case 19: fill([&](auto i){return unit(x[i]);});break;
                    case 20: fill([&](auto i){return x[i]==y[i] ? float(z[i]>=x[i]) :
                                ease(unit((z[i]-x[i])/(y[i]-x[i])));});break;
                    case 21: fill([&](auto i){return x[i]+(y[i]-x[i])*z[i];});break;
                    case 22: fill([&](auto i){return noise(x[i],y[i]);});break;
                    case 23: fill([&](auto i){return std::floor(x[i]);});break;
                    case 24: fill([&](auto i){return x[i]-std::floor(x[i]);});break;
                    case 25: fill([&](auto i){return float(y[i]>=x[i]);});break;
                    }
                }
                for (unsigned i=0;i<count;++i) injection[row*side+start+i]=unit(values[index-1][i]);
            }
        }
    }

    static float sample(const MaterialLayer& layer, float u,float v) {
        const unsigned n=layer.field_side;
        if (u<0 || v<0 || u>1 || v>1) return 0;
        const float x=u*(n-1), y=v*(n-1);
        const auto i=std::min(n-2,unsigned(x)), j=std::min(n-2,unsigned(y));
        const auto* data=&layer.field[j*n+i];
        return std::lerp(std::lerp(data[0],data[1],x-i),std::lerp(data[n],data[n+1],x-i),y-j);
    }

    // Fixed 30 Hz feedback is independent of the display cadence. Read old
    // values during the entire sweep so transport has no directional bias.
    void step(MaterialLayer& layer, bool reset) {
        const auto n=layer.field_side;
        if (reset) {
            tick=0;remaining=0;
            layer.field=seed;
            if (seed.empty()) layer.field.resize(n*n,0);
        } else ++tick;
        if (reset || changing_source) {
            if (layer.mask_motion) sample_mask_inputs(source,*layer.mask_motion,double(tick)/30.);
            evaluate_source(n);
        }
        next.resize(n*n);
        const float dt=reset?0.f:1.f/30.f;
        const float keep=std::exp(-decay*dt);
        bool dirty=reset;
        for (unsigned j=0;j<n;++j) for (unsigned i=0;i<n;++i) {
            const float u=float(i)/(n-1),v=float(j)/(n-1);
            const unsigned idx=j*n+i;
            const float prior=(reset || (flow_u==0 && flow_v==0)) ? layer.field[idx] :
                              sample(layer,u-flow_u*dt,v-flow_v*dt);
            next[idx]=std::max(prior*keep,injection[idx]);
            dirty|=next[idx]!=layer.field[idx];
        }
        if (dirty) {
            layer.field.swap(next);
            ++layer.field_revision;
        }
    }
};

inline MaterialLayer& last_layer(Renderable& owner) {
    if (!owner.material_layers || owner.material_layers->layers.empty())
        throw std::runtime_error("Material layer data requires a preceding layer render.");
    return owner.material_layers->layers.back();
}

inline void read_field(MaterialLayer& layer,const std::vector<std::string>& row) {
    if (layer.field_side || row.size()<11) throw std::runtime_error("Invalid surface field record.");
    const auto side=mask_integer(row[2],2,256), size=4*mask_integer(row[6],1,64);
    if (row.size()!=7+size && row.size()!=7+size+side*side)
        throw std::runtime_error("Expected a square field matching the mask resolution.");
    auto state=std::make_shared<MaterialFieldState>();
    state->decay=float(MaterialAnimation::scalar(row[3],0,1000));
    state->flow_u=float(MaterialAnimation::scalar(row[4],-100,100));
    state->flow_v=float(MaterialAnimation::scalar(row[5],-100,100));
    state->source=read_mask(row,7,size,true);
    for (auto i=7+size; i<row.size(); ++i)
        state->seed.push_back(float(MaterialAnimation::scalar(row[i],0,1)));
    state->changing_source=std::any_of(state->source.begin(),state->source.end(),[](const auto& row){
        return row[0]==3 || (row[0]==0 && row[2]!=0);
    });
    state->dynamic=state->changing_source || state->decay || state->flow_u || state->flow_v;
    layer.field_side=static_cast<std::uint32_t>(side);
    state->step(layer,true);
    if (state->dynamic) layer.state=std::move(state);
}

inline void advance_layers(World& world,double elapsed,bool reset=false) {
    for (const auto id:world.layered_renderables) {
        const auto actor=world.renderables.find(id);
        if (actor==world.renderables.end()) continue;
        auto& stack=actor->second.material_layers;
        if (!stack) continue;
        if (stack.use_count()>1) stack=std::make_shared<MaterialLayerStack>(*stack);
        for (auto& layer:stack->layers) {
            if (layer.mask_motion) sample_mask_inputs(layer.mask,*layer.mask_motion,world.environment_seconds);
            if (layer.motion) {
                if (layer.motion.use_count()>1) layer.motion=std::make_shared<MaterialAnimation>(*layer.motion);
                layer.motion->apply(layer.material,world.environment_seconds);
            }
            if (layer.state) {
                if (layer.state.use_count()>1) layer.state=std::make_shared<MaterialFieldState>(*layer.state);
                auto& state=*layer.state;
                if (reset) state.step(layer,true);
                state.remaining+=elapsed;
                while (state.remaining+1.e-10>=1./30.) {
                    state.step(layer,false);
                    state.remaining-=1./30.;
                }
            }
        }
    }
}
} // namespace tc::runtime
