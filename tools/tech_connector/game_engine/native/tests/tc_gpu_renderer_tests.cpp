#include "tc_gpu_renderer.h"

#include <cassert>

#if defined(_WIN32)
#define NOMINMAX
#include <windows.h>

#include <cmath>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <set>
#include <string_view>

namespace {

// Exercise depth reconstruction on a shiny floor. Opaque motion, same-frame
// reflections and the optional diffuse pass all share the same render targets.
void check_reflection_restoration(tc::runtime::GpuRenderer& renderer) {
    using namespace tc::runtime;
    renderer.reset_scene();
    constexpr int width = 1280, height = 720;
    std::string error;
    if (!renderer.resize(width, height, error)) throw std::runtime_error(error);
    World world;
    auto& lighting = world.render_settings;
    lighting.atmosphere_enabled = lighting.motion_blur = false;
    lighting.sky_lighting = lighting.dynamic_diffuse_gi = true;
    lighting.tone_mapper = "filmic";
    const auto camera = world.create_entity("Camera");
    world.transforms[camera].position = {0, 3.2, -8};
    world.cameras[camera].look_at = {0, 0.4, 0};
    world.cameras[camera].field_of_view_degrees = 44;
    const auto floor = world.create_entity("Floor");
    world.transforms[floor].position = {0, -0.25, 0};
    world.transforms[floor].scale = {32, 0.5F, 28};
    auto& receiver = world.renderables[floor];
    receiver.roughness = 0.08F;
    receiver.metallic = 0.88F;
    receiver.casts_shadow = false;
    const auto panel = world.create_entity("Panel");
    world.transforms[panel].position = {-1.25, 1.5, 0};
    world.transforms[panel].scale = {2, 3, 0.5F};
    world.renderables[panel].base_color = {0.03F, 0.65F, 0.18F};
    world.renderables[panel].casts_shadow = false;
    const auto lamp = world.create_entity("Lamp");
    world.transforms[lamp].position = {0, 2.5, -2};
    world.lights[lamp].type = LightType::point;
    world.lights[lamp].intensity = 6;
    world.lights[lamp].casts_shadow = false;
    auto capture = [&] {
        std::vector<unsigned char> pixels(4 * width * height);
        if (!renderer.render(world, error) || !renderer.read_bgra(pixels.data(), pixels.size(), error))
            throw std::runtime_error(error);
        return pixels;
    };
    for (bool bounce : {false, true}) {
        lighting.screen_space_bounce = bounce;
        lighting.screen_space_reflections = false;
        const auto probe = capture();
        lighting.screen_space_reflections = true;
        const auto initial = capture();
        if (initial == probe) throw std::runtime_error("No visible reflection on the floor.");
        const auto expect_repeat = [&](const char* phase, int iteration) {
            const auto actual = capture();
            if (actual == initial) return;
            std::size_t changed = 0, worst = 0;
            int maximum = 0;
            for (std::size_t i = 0; i < initial.size(); ++i) {
                if (initial[i] == actual[i]) continue;
                ++changed;
                const auto delta = std::abs(int(initial[i]) - int(actual[i]));
                if (delta > maximum) { worst = i; maximum = delta; }
            }
            std::cerr << phase << " iteration=" << iteration << " bounce=" << bounce
                      << " changed_channels=" << changed << " largest_delta=" << maximum
                      << " pixel=(" << (worst / 4) % width << "," << worst / (4 * width) << ")"
                      << " channel=" << worst % 4 << " expected=" << int(initial[worst])
                      << " observed=" << int(actual[worst]) << '\n';
            throw std::runtime_error(phase);
        };
        for (int i = 0; i < 8; ++i) {
            // Include queued, uncaptured frames as in a normal viewport.
            for (int queued = 0; queued < 3; ++queued)
                if (!renderer.render(world, error)) throw std::runtime_error(error);
            expect_repeat("Idle glossy frame did not repeat.", i);
            world.transforms[panel].position.x = 1.25;
            if (capture() == initial) throw std::runtime_error("Moving geometry left a stale frame.");
            world.transforms[panel].position.x = -1.25;
            expect_repeat("Restoring geometry changed the reflection.", i);
        }
    }
}

// A visible, morphable quad shared by independent poses. Expected distances
// come from the authored coordinates and ramp angle, not solver contacts.
// The test draws a compiled mesh ID, as a saved Garden level does. A preview
// that merely checked the literal "builtin:sphere" used to render this as a cube.
void check_surface_finishes(tc::runtime::GpuRenderer& renderer) {
    using namespace tc::runtime;
    renderer.reset_scene();
    constexpr int width = 480, height = 270;
    std::string error;
    if (!renderer.resize(width, height, error)) throw std::runtime_error(error);
    World world;
    auto& lighting = world.render_settings;
    lighting.atmosphere_enabled = lighting.motion_blur = false;
    lighting.sky_lighting = true;
    lighting.tone_mapper = "filmic";
    const auto camera = world.create_entity("Camera");
    world.transforms[camera].position = {0, 0, -3};
    world.cameras[camera].look_at = {0, 0, 0};
    world.cameras[camera].field_of_view_degrees = 44;
    const auto sample = world.create_entity("Material");
    world.transforms[sample].scale = {2, 2, 2};
    auto& material = world.renderables[sample];
    material.mesh_asset = "builtin:sphere";
    material.base_color = {0.5F, 0.6F, 0.7F};
    material.metallic = 1;
    material.roughness = 0.34F;
    material.casts_shadow = false;
    const auto lamp = world.create_entity("Local light");
    world.transforms[lamp].position = {0.4, 0.5, -3};
    world.lights[lamp].type = LightType::point;
    world.lights[lamp].intensity = 4;
    world.lights[lamp].casts_shadow = false;
    const auto capture = [&] {
        std::vector<unsigned char> pixels(4 * width * height);
        if (!renderer.render(world, error) || !renderer.read_bgra(pixels.data(), pixels.size(), error))
            throw std::runtime_error(error);
        return pixels;
    };
    const auto reference = capture();
    material.mesh_asset = stable_asset_id("mesh", "builtin:sphere");
    if (capture() != reference) throw std::runtime_error("Compiled material sphere differs from editor mesh.");
    material.anisotropy = 0.75F;
    const auto u = capture();
    material.anisotropy = -0.75F;
    if (u == reference || capture() == u) throw std::runtime_error("Brush direction did not change the highlight.");
    material.anisotropy = 0;
    material.metallic = 0;
    material.shading_model = "clear_coat";
    material.clear_coat = 1;
    material.clear_coat_roughness = 0.16F;
    const auto gloss = capture();
    material.clear_coat_roughness = 0.8F;
    if (capture() == gloss) throw std::runtime_error("Coat roughness did not change the highlight.");
    material.shading_model = "pbr";
    material.clear_coat = 0;
    const auto rubber = capture();
    material.ior = 1.15F;
    if (capture() == rubber) throw std::runtime_error("Base IOR did not change reflection.");
    lighting.integer_scale = true;
    lighting.output_width = width;
    lighting.output_height = height;
    const auto pixel = capture();
    material.anisotropy = -0.6F;
    material.ior = 1.9F;
    if (capture() != pixel) throw std::runtime_error("Hard-surface shading changed the retro path.");
    lighting.integer_scale = false;
    material.anisotropy = 0;
    material.ior = 1.52F;
    material.shading_model = "thin_translucent";
    material.transmission = 0.3F;
    const auto tinted = capture();
    if (renderer.profile().transparent_draws != 1)
        throw std::runtime_error("Window glass bypassed the transparent pass.");
    material.transmission = 0.83F;
    if (capture() == tinted) throw std::runtime_error("Glass transmission did not change the image.");

    material.shading_model = "pbr";
    material.transmission = 0;
    const auto unloaded = capture();
    material.tire_up = {0, 1, 0};
    material.tire_radius = 1;
    material.tire_deflection = 0.13;
    if (capture() == unloaded) throw std::runtime_error("Tire load did not deform the contact patch.");
    material.tire_deflection = 0;
    if (capture() != unloaded) throw std::runtime_error("Unloaded tire did not recover its original shape.");

    // Keep the same mesh, camera and lighting. Every material family must
    // affect actual pixels in both the forward and reflection receiver paths.
    SurfaceDetail detail{
        0,31,.85F,0, {0.03F,0.08F,0.23F},.73F, 0,0,.4F,.8F, .67F,.1F,.3F,.2F,
        0,3,.05F,0, {.12F,.05F,.08F},0, 0,.4F,.83F,0, 1,0,0,0
    };
    auto expect_change=[&](const auto& a,const auto& b,const char* control){
        unsigned changes=0;
        for(std::size_t i=0;i<a.size();i+=4)
            for(std::size_t c=0;c<3;++c) if(std::abs(int(a[i+c])-int(b[i+c]))>3){
                ++changes;
                break;
            }
        if(changes<24) throw std::runtime_error(std::string("Surface control had no measurable effect: ")+control);
    };
    for(bool reflections:{false,true}){
        lighting.screen_space_reflections=reflections;
        material.surface_detail.reset();
        const auto clean=capture();
        auto evaluate=[&](const SurfaceDetail& d){
            material.surface_detail=std::make_shared<SurfaceDetail>(d);
            return capture();
        };
        const auto neutral=evaluate(detail);
        for(int kind=1;kind<=8;kind++){
            auto layer=detail;
            layer.pattern=static_cast<float>(kind);
            const auto pattern=evaluate(layer);
            expect_change(pattern,neutral,"surface pattern");
            if(kind==1){
                layer.freckles=0;
                expect_change(pattern,evaluate(layer),"freckles");
            } else if(kind==2){
                layer.wear=.7F;
                expect_change(pattern,evaluate(layer),"wear");
            } else if(kind==3){
                layer.thread_width=.1F;
                expect_change(pattern,evaluate(layer),"thread width");
            } else if(kind==5){
                const auto nearProfile=renderer.profile();
                if(!nearProfile.fiber_instances || nearProfile.fiber_instances>16384 || nearProfile.fiber_fallbacks)
                    throw std::runtime_error("Missing or unbounded carpet geometry.");
                if(evaluate(layer)!=pattern || renderer.profile().fiber_uploads!=0)
                    throw std::runtime_error("Stable carpet resampled its surface.");
                layer.compression=.32F;
                expect_change(pattern,evaluate(layer),"compression");
                if(renderer.profile().fiber_instances>=nearProfile.fiber_instances)
                    throw std::runtime_error("Compressed carpet retained full geometry.");
                layer.compression=detail.compression;
                world.transforms[camera].position.z=-48;
                evaluate(layer);
                if(renderer.profile().fiber_instances || renderer.profile().fiber_culled!=1)
                    throw std::runtime_error("Distant carpet retained subpixel ribbons.");
                world.transforms[camera].position.z=-3;
                const auto restored=evaluate(layer);
                if(restored!=pattern){
                    int delta=0;
                    std::size_t different=0,first=0;
                    for(std::size_t i=0;i<restored.size();++i){
                        if(restored[i]==pattern[i])continue;
                        const int change=std::abs(int(restored[i])-int(pattern[i]));
                        if(change>delta){delta=change;first=i;}
                        ++different;
                    }
                    std::cerr<<"fibers "<<renderer.profile().fiber_instances<<" of "<<nearProfile.fiber_instances
                        <<" reflections="<<reflections<<" different="<<different<<" delta="<<delta
                        <<" coords="<<(first/4)%width<<","<<first/(width*4)<<'\n';
                    throw std::runtime_error("Carpet moved after camera restoration.");
                }
                material.shading_model="thin_translucent";
                evaluate(layer);
                if(renderer.profile().fiber_instances || renderer.profile().fiber_fallbacks!=1)
                    throw std::runtime_error("Unsupported pile pass was not reported.");
                material.shading_model="pbr";
            }
        }
        // Exercise actual shaded pixels with SSR on and off. Compare
        // frozen, reversed, and advancing samples against the same clock.
        const auto saved=material;
        const auto clock=world.environment_seconds;
        world.lights[lamp].casts_shadow=true;
        material.casts_shadow=true;
        for(int kind=9;kind<=14;++kind){
            const bool card=kind==11 || kind==14;
            const bool transparent=card || kind==9 || kind==13;
            auto layer=detail;
            layer.pattern=static_cast<float>(kind);
            layer.scale=5;
            layer.speed=1;
            layer.intensity=2.4F;
            layer.width=0.37F;
            layer.fuzz=0;
            layer.scatter=0;
            layer.accent={1,.46F,.08F};
            material.shading_model=transparent?"thin_translucent":"pbr";
            material.transmission=card?1.0F:transparent?.54F:0;
            material.metallic=0;
            world.environment_seconds=0;
            const auto origin=evaluate(layer);
            if(renderer.profile().transparent_draws!=(transparent?1U:0U))
                throw std::runtime_error("Element drawn in wrong pass.");
            if((renderer.profile().submitted_shadow_draws>0)==card)
                throw std::runtime_error("Light projected the wrong surface silhouette.");
            layer.width=.87F;
            expect_change(origin,evaluate(layer),"element width");
            layer.width=.37F;
            world.environment_seconds=.5;
            const auto advanced=evaluate(layer);
            if(kind==12 || kind==13){
                if(advanced!=origin) throw std::runtime_error("Static mineral moved with clock.");
            } else {
                expect_change(origin,advanced,"element animation");
                layer.speed=0;
                if(evaluate(layer)!=origin) throw std::runtime_error("Frozen surface drifted.");
                layer.phase=.5F;
                layer.speed=-1;
                if(evaluate(layer)!=origin) throw std::runtime_error("Reverse surface phase mismatch.");
            }
            if(card){
                layer.intensity=0;
                const auto dark=evaluate(layer);
                expect_change(origin,dark,"card emission");
                world.transforms[sample].position.z=-12;
                if(capture()!=dark) throw std::runtime_error("Zero-strength card left visible backing.");
                world.transforms[sample].position.z=0;
            }
        }
        world.environment_seconds=clock;
        world.lights[lamp].casts_shadow=false;
        material=saved;
        auto water=detail;
        water.wetness=.9F;
        expect_change(neutral,evaluate(water),"wetness");
        auto art=detail;
        art.toon=1;
        const auto cartoon=evaluate(art);
        expect_change(neutral,cartoon,"lighting ramp");
        art.halftone=.9F;
        expect_change(cartoon,evaluate(art),"halftone");
        art.halftone=0;
        art.ink=1;
        expect_change(cartoon,evaluate(art),"ink");
        material.surface_detail.reset();
        if(capture()!=clean) throw std::runtime_error("Surface detail survived material removal.");
        // Reuse a single mesh. A zero coverage overlay must leave the
        // original pixels intact including the reflection receiver.
        // Compare exact spatial boundaries before screen-wide filters.
        // Sharpening and bloom purposely sample neighboring pixels.
        const auto previousSettings=lighting;
        lighting.sharpness=lighting.bloom_intensity=0;
        lighting.texture_filter="nearest";
        const auto substrate=capture();
        material.material_layers=std::make_shared<MaterialLayerStack>();
        auto& layers=material.material_layers->layers;
        layers.resize(2);
        auto& paint=layers[0];
        auto& film=layers[1];
        paint.material.shading_model="unlit";
        paint.material.base_color={.9F,.02F,.01F};
        paint.mask={{0,0,0,0}};
        film.material.shading_model="unlit";
        film.material.base_color={.02F,.02F,.9F};
        film.mask={{0,0,0,0}};
        if(capture()!=substrate) throw std::runtime_error("Empty coverage modified the base material.");
        paint.mask={{0,1,0,0}};
        const auto red=capture();
        expect_change(red,substrate,"base coat coverage");
        paint.material.emissive_radiance={.12F,1.4F,.16F};
        expect_change(red,capture(),"layer emission");
        paint.material.emissive_radiance={};
        if(renderer.profile().transparent_draws!=2 || renderer.profile().submitted_shadow_draws)
            throw std::runtime_error("Overlay draw or shadow count incorrect.");
        film.mask={{0,1,0,0}};
        const auto blue=capture();
        expect_change(red,blue,"layer order");
        paint.mask={{0,0,0,0}};
        if(capture()!=blue) throw std::runtime_error("Opaque top coat leaked underlying layer.");
        // step(0, world.x) overlays only the right side.
        film.mask={{0,0,0,0},{4,0,0,0},{25,0,1,0}};
        const auto half=capture();
        expect_change(half,blue,"world coordinates");
        expect_change(half,substrate,"spatial mask");
        for(int y=0;y<height;++y) for(int x=0;x<width;++x){
            const auto index=std::size_t(y*width+x)*4;
            const auto& expected=x<width/2?substrate:blue;
            if(!std::equal(half.begin()+index,half.begin()+index+3,expected.begin()+index))
                throw std::runtime_error("Wrong side of material boundary at "+std::to_string(x)+","+std::to_string(y));
        }
        film.mask={{0,0,0,0},{4,0,0,0},{25,0,1,0},{26,2,0,0}};
        film.field_side=2;
        film.field={0,1,0,1};
        if(capture()!=half) throw std::runtime_error("Mask field orientation mismatch.");
        film.field={0,0,0,0};
        ++film.field_revision;
        if(capture()!=substrate) throw std::runtime_error("Edited field retained stale coverage.");
        film.mask={{3,0,0,0},{0,.5F,0,0},{25,1,0,0}};
        world.environment_seconds=0;
        if(capture()!=substrate) throw std::runtime_error("Timed coverage started early.");
        world.environment_seconds=.5;
        if(capture()!=blue) throw std::runtime_error("Timed coverage did not advance.");
        film.material.shading_model="thin_translucent";
        film.material.transmission=.65F;
        auto waves=std::make_shared<SurfaceDetail>(detail);
        waves->pattern=9;
        waves->speed=1;
        waves->scale=5;
        film.material.surface_detail=waves;
        const auto pool=capture();
        world.environment_seconds=.875;
        expect_change(pool,capture(),"animated translucent layer");
        world.environment_seconds=.5;
        paint.mask={{0,1,0,0}};
        expect_change(pool,capture(),"base beneath translucent layer");
        material.material_layers.reset();
        lighting=previousSettings;
        world.environment_seconds=clock;
        if(capture()!=clean) throw std::runtime_error("Material layers survived their removal.");
        material.emissive_radiance={1.3F,.19F,.03F};
        expect_change(clean,capture(),"base emission");
        material.emissive_radiance={};
    }
}

void check_volume_sampling(tc::runtime::GpuRenderer& renderer) {
    using namespace tc::runtime;
    renderer.reset_scene();
    constexpr int width=320, height=180;
    std::string error;
    if(!renderer.resize(width,height,error)) throw std::runtime_error(error);
    World world;
    auto& lighting=world.render_settings;
    lighting.atmosphere_enabled=lighting.motion_blur=false;
    lighting.sharpness=lighting.bloom_intensity=0;
    lighting.texture_filter="nearest";
    const auto camera=world.create_entity("Camera");
    world.transforms[camera].position={0,0,-3};
    world.cameras[camera].look_at={0,0,0};
    world.cameras[camera].field_of_view_degrees=44;
    const auto sample=world.create_entity("Volume probe");
    world.transforms[sample].scale={2,2,.1F};
    auto& material=world.renderables[sample];
    material.mesh_asset="cube";
    material.shading_model="unlit";
    material.base_color={.01F,.03F,.1F};
    material.casts_shadow=false;
    material.material_layers=std::make_shared<MaterialLayerStack>();
    auto& layer=material.material_layers->layers.emplace_back();
    layer.material.shading_model="unlit";
    layer.material.base_color={1,.1F,0};
    auto capture=[&] {
        std::vector<unsigned char> pixels(width*height*4);
        if(!renderer.render(world,error) || !renderer.read_bgra(pixels.data(),pixels.size(),error))
            throw std::runtime_error(error);
        return pixels;
    };
    // Independent, constant-mask controls should match a spatially uniform
    // two-key field exactly, without drawing any visible medium around it.
    layer.mask={{0,0,0,0}};
    const auto empty=capture();
    layer.mask={{0,.5F,0,0}};
    const auto middle=capture();
    layer.mask={{0,1,0,0}};
    const auto full=capture();
    if(empty==middle || middle==full || empty==full) throw std::runtime_error("Invisible volume probe.");
    auto field=std::make_shared<ScientificVolume>();
    field->dimensions={1,1,1};
    field->channels=2;
    field->size={4,4,3};
    field->extinction=2;
    field->times={0,2};
    field->samples={0,65535,65535,0};
    field->visible=false;
    world.scientific_volume=field;
    world.materials_sample_volume=true;
    layer.mask={{27,0,0,0}};
    if(capture()!=empty) throw std::runtime_error("Density at start.");
    world.environment_seconds=1;
    if(capture()!=middle) throw std::runtime_error("Density interpolation.");
    const std::array<float,1> zero{0}, one{1};
    world.set_live_volume(zero,one);
    if(capture()!=empty || capture()!=empty) throw std::runtime_error("Solver density over sequence.");
    layer.mask={{28,0,0,0}};
    if(capture()!=full) throw std::runtime_error("Solver heat over sequence.");
    world.set_live_volume(one,zero);
    if(capture()!=empty) throw std::runtime_error("Stale heat after solver step.");
    layer.mask={{27,0,0,0}};
    if(capture()!=full) throw std::runtime_error("Stale density after solver step.");
    world.restore_baked_volume();
    if(capture()!=middle) throw std::runtime_error("Sequence interpolation did not resume.");
    world.environment_seconds=2;
    if(capture()!=full) throw std::runtime_error("Density at end.");
    field->center.x=20;
    if(capture()!=empty) throw std::runtime_error("Volume mask leaked outside bounds.");
    field->center.x=0;
    layer.mask={{28,0,0,0}};
    if(capture()!=empty) throw std::runtime_error("Heat at end.");
    world.environment_seconds=0;
    if(capture()!=full) throw std::runtime_error("Heat after rewind.");
    // Two cell centres at x=-0.5 and x=0.5 define an independent analytic
    // gradient. Filter weights in texture hardware have limited precision.
    auto gradient=std::make_shared<ScientificVolume>();
    gradient->size={2,4,3};
    gradient->extinction=1;
    gradient->dimensions={2,1,1};
    gradient->channels=1;
    gradient->samples={0,65535};
    gradient->visible=false;
    world.scientific_volume=gradient;
    layer.mask={{4,0,0,0},{0,.5F,0,0},{10,0,1,0}};
    const auto analytic=capture();
    layer.mask={{27,0,0,0}};
    const auto sampled=capture();
    for(std::size_t i=0;i<sampled.size();++i) {
        if(std::abs(int(sampled[i])-int(analytic[i]))>2)
            throw std::runtime_error("Spatial volume mask differs from world-space ramp.");
    }
    const std::array<float,2> none{0,0}, both{1,1};
    world.set_live_volume(none,both);
    if(capture()!=empty) throw std::runtime_error("Solver density over legacy texture.");
    layer.mask={{28,0,0,0}};
    if(capture()!=full) throw std::runtime_error("Solver heat over legacy texture.");
    world.restore_baked_volume();
    layer.mask={{27,0,0,0}};
    if(capture()!=sampled) throw std::runtime_error("Legacy scalar source did not restore.");
    world.scientific_volume=field;
    world.renderables.erase(sample);
    world.materials_sample_volume=false;
    world.environment_seconds=2;
    const auto background=capture();
    field->visible=true;
    const VolumeTransfer red{false,0,1,{1,0,0},1,0}, blue{false,0,1,{0,0,1},1,0};
    constexpr int center=4*((height/2)*width+width/2);
    field->transfer_layers={red,blue};
    const auto cool=capture();
    field->transfer_layers={blue,red};
    const auto warm=capture();
    if(cool[center]<=cool[center+2] || warm[center]>=warm[center+2])
        throw std::runtime_error("Volume transfer layer ordering.");
    field->transfer_layers={{true,0,1,{1,0,0},1,0}};
    if(capture()!=background) throw std::runtime_error("Zero heat emitted or absorbed radiance.");
    world.set_live_volume(zero,one);
    if(capture()!=warm) throw std::runtime_error("Solver heat did not reach ray samples.");
    world.restore_baked_volume();
    if(capture()!=background) throw std::runtime_error("Live heat persisted after bake reset.");
    field->transfer_layers={{false,0,1,{1,0,0},0,2}};
    if(capture()==background) throw std::runtime_error("Zero opacity suppressed emission.");
    field->transfer_layers.resize(17);
    if(renderer.render(world,error) || error.find("transfer layers")==std::string::npos)
        throw std::runtime_error("Cached GPU volume accepted oversized transfer stack.");
    renderer.reset_scene();
}

void check_mesh_contacts(tc::runtime::GpuRenderer& renderer, const std::filesystem::path& output) {
    using namespace tc::runtime;
    World world;
    world.render_settings.atmosphere_enabled = world.render_settings.motion_blur = false;
    world.simulation_settings.meters_per_world_unit = 0.5;
    const auto camera = world.create_entity("Contact camera");
    world.transforms[camera].position = {0, 1, -6};
    world.cameras[camera].look_at = {0, 1, 0};
    const auto mesh = output / "contact.obj";
    std::ofstream(mesh) << "v .25 -.05 0\nv -.25 -.05 0\nv -.25 .5 0\nv .25 .5 0\n"
                           "vt 0 0\nvt 0 1\nf 1/1 2/2 3/2 4/2\n";
    world.assets["mesh"].source = mesh;
    auto attribute = [&]<typename T>(const char* id, const std::vector<T>& values) {
        const auto path = output / id;
        std::ofstream file(path, std::ios::binary);
        file.write(reinterpret_cast<const char*>(values.data()), std::streamsize(values.size()*sizeof(T)));
        if (!file) throw std::runtime_error("Failed to write test skin.");
        world.assets[id].source = path;
    };
    attribute("positions", std::vector<float>{.25F,-.05F,0, -.25F,-.05F,0, -.25F,.5F,0, .25F,.5F,0});
    attribute("offsets", std::vector<std::uint32_t>{0,1,2,3,4});
    attribute("joints", std::vector<std::uint32_t>{0,0,1,1});
    attribute("weights", std::vector<float>{1,1,1,1});
    std::vector<float> inverse(32);
    for (std::size_t i=0; i<4; ++i) inverse[i*5] = inverse[16+i*5] = 1;
    attribute("inverse", inverse);
    for (const std::string pose : {"a","b"}) {
        auto& rig = world.skeletons[pose];
        rig.id = pose;
        for (const std::string id : {"sole","crown"}) {
            rig.joint_indices[id] = rig.joints.size();
            auto& joint = rig.joints.emplace_back();
            joint.id = joint.name = id;
            for (std::size_t i=0; i<4; ++i) joint.world[i*5] = 1;
        }
        rig.joints[0].world[13] = pose == "a" ? 0.1 : 0.05;
        auto& skin = world.skin_bindings[pose];
        skin.id = skin.skeleton_id = pose;
        skin.mesh_id = "mesh";
        skin.joint_ids = {"sole","crown"};
        skin.vertex_count = 4;
        skin.maximum_influences = 1;
        skin.inverse_bind_asset = "inverse";
        skin.rest_positions_asset = "positions";
        skin.influence_offsets_asset = "offsets";
        skin.joint_indices_asset = "joints";
        skin.weights_asset = "weights";
    }
    auto section = [&](const char* name, const char* pose, double x, double y, float scale) {
        const auto id = world.create_entity(name);
        world.transforms[id].position = {x,y,0};
        world.transforms[id].scale = {scale,scale,1};
        auto& surface = world.renderables[id];
        surface.mesh_asset = "mesh";
        surface.shading_model = "unlit";
        surface.skin_binding = pose;
        return id;
    };
    const auto front = section("Lower","a",0,0,2);
    section("Upper","a",0,1,2);
    const auto neighbour = section("Neighbour","b",2,0,1);
    const auto culled = section("Distance culled","a",0,-0.5,1);
    world.renderables.at(culled).maximum_draw_distance = 0.01F;
    const auto ramp = world.create_entity("Ramp");
    constexpr double angle = 0.10471975511965977; // 6 degrees in radians
    auto& transform = world.transforms[ramp];
    transform.position = {0,0.1-0.2/std::cos(angle),0};
    transform.rotation.z = 6.0F;
    transform.scale = {2,2,2};
    world.colliders[ramp].half_extents = {0.5,0.1,1};
    auto& morph = world.morph_targets.emplace_back();
    morph.id = "bend";
    morph.mesh_id = "mesh";
    morph.vertex_count = 4;
    morph.frames.push_back({1.0, {{0,{0,0.2F,0}}}});
    renderer.reset_scene();
    renderer.set_mesh_contact_diagnostic(true);
    std::string error;
    auto capture = [&](const char* name) -> const MeshContactReport& {
        const auto path = output / name;
        if (!renderer.render(world, error, &path)) throw std::runtime_error(error);
        const auto* report = renderer.mesh_contacts();
        if (!report || report->poses.size() != 2) throw std::runtime_error("Missing visible skin contact report.");
        return *report;
    };
    auto require_distance = [](double actual, double expected) {
        if (!std::isfinite(actual) || std::abs(actual-expected) > 1e-5)
            throw std::runtime_error("Measured skin contact " + std::to_string(actual) + " expected " + std::to_string(expected));
    };
    const auto& first = capture("contact-first.bmp");
    const auto& a = first.poses.at("a");
    const auto& b = first.poses.at("b");
    if (!renderer.profile().gpu_skinned_draws || a.vertices != 8 || a.sections != 2 ||
        a.penetrating_vertices != 1 || a.worst_joint != "sole" || a.support_id != ramp ||
        b.vertices != 4 || b.contact_vertices != 2 || b.support_id != 0)
        throw std::runtime_error("Incorrect skinned sections, contacts or pose attribution.");
    require_distance(a.worst_point.y,0.1);
    require_distance(a.min_clearance_m,-0.25*std::tan(angle));
    require_distance(a.joint_min_m.at("crown"),0.45-0.25*std::tan(angle));
    require_distance(b.min_clearance_m,0);
    if (!renderer.render(world,error) || renderer.mesh_contacts()) throw std::runtime_error("Stale contact on unsampled tick.");

    transform.position.y += 0.2;
    morph.weight = 1;
    world.skeletons.at("b").joints[0].world[13] += 0.5;
    const auto& moved = capture("contact-moved.bmp");
    if (!renderer.profile().gpu_morphed_draws) throw std::runtime_error("Skin probe missed GPU morph path.");
    require_distance(moved.poses.at("b").min_clearance_m,0.25);
    require_distance(moved.poses.at("a").worst_point.x,-0.5);
    require_distance(moved.poses.at("a").support_position.y,transform.position.y);
    require_distance(moved.poses.at("a").min_clearance_m,-0.1+0.25*std::tan(angle));
    renderer.set_cpu_skinning_diagnostic(true);
    require_distance(capture("contact-cpu.bmp").poses.at("a").min_clearance_m,-0.1+0.25*std::tan(angle));
    if (!renderer.profile().cpu_skinned_draws) throw std::runtime_error("CPU skinning control was not active.");
    renderer.set_cpu_skinning_diagnostic(false);
    auto& material = world.renderables.at(front);
    material.surface_role = "hair";
    material.groom_displacement = {0,-0.3F,0};
    require_distance(capture("contact-groom.bmp").poses.at("a").min_clearance_m,-0.2-0.25*std::tan(angle));
    // A valid measurement must refer to a real frame with the same pose.
    // Allow a few edge pixels of raster rounding between CPU and GPU skinning.
    auto image = [&](const char* name) {
        std::ifstream file(output / name,std::ios::binary);
        return std::vector<char>(std::istreambuf_iterator<char>{file}, {});
    };
    const auto gpu = image("contact-moved.bmp");
    const auto cpu = image("contact-cpu.bmp");
    if (gpu.empty() || gpu.size() != cpu.size() || gpu == image("contact-first.bmp") ||
        gpu == image("contact-groom.bmp") || renderer.profile().gpu_skinned_draws == 0)
        throw std::runtime_error("Submitted skin or groom changes missing from the frame.");
    std::size_t different = 0;
    for (std::size_t i=0; i<gpu.size(); ++i) different += gpu[i] != cpu[i];
    if (different > 48) throw std::runtime_error("CPU and GPU contact frames diverged.");
    world.simulation_settings.floor_enabled = false;
    transform.position.x = 20;
    const auto& empty = capture("contact-unsupported.bmp");
    if (empty.poses.at("a").supported_vertices || empty.poses.at("b").supported_vertices)
        throw std::runtime_error("Unreachable ground counted as evidence.");
    // Two poses at the same XZ under a low bridge. The front body's upper
    // section overlaps the bridge, but its support remains the bottom deck.
    // Mixed winding, nonuniform scale and tilt rule out a bounds-only hit.
    material.groom_displacement = {};
    morph.weight = 0;
    world.skeletons.at("b").joints[0].world[13] = .05;
    world.transforms.at(neighbour).position = {0,.75,0};
    transform = {};
    transform.position.y = .7;
    world.colliders.at(ramp).half_extents = {1,.05,1};
    const auto incline = world.create_entity("Triangle incline");
    auto& frame = world.transforms.at(incline);
    frame.position = {0,.1,0};
    frame.rotation.z = 6;
    frame.scale = {2,1,1};
    auto mesh_ground = std::make_shared<CookedCollisionAsset>();
    mesh_ground->vertices = {{-.5,0,-1},{-.5,0,1},{.5,0,0}};
    mesh_ground->triangles = {{0,2,1}};
    mesh_ground->bounds_min = {-.5,0,-1};
    mesh_ground->bounds_max = {.5,0,1};
    auto& terrain = world.colliders[incline];
    terrain.shape = ColliderShape::triangle_mesh;
    terrain.cooked = mesh_ground;
    const auto& decks = capture("contact-decks.bmp");
    if (decks.poses.at("a").support_id != incline || decks.poses.at("a").supported_vertices != 8 ||
        decks.poses.at("b").support_id != ramp || decks.poses.at("b").contact_vertices != 2)
        throw std::runtime_error("Character contact used a different storey.");
    require_distance(decks.poses.at("a").min_clearance_m,-.25*std::tan(angle));
    require_distance(decks.poses.at("b").min_clearance_m,0);
    frame.position.y += .12;
    const auto& carried = capture("contact-lift.bmp");
    require_distance(carried.poses.at("a").min_clearance_m,-.06-.25*std::tan(angle));
    require_distance(carried.poses.at("a").support_position.y,.22);
    require_distance(carried.poses.at("b").min_clearance_m,0);
    // A second mesh can have both layers in one cooked asset. Moving the
    // original box aside leaves only the triangle under the upper pose.
    world.transforms.at(ramp).position.x = 20;
    frame = {};
    auto stacked = std::make_shared<CookedCollisionAsset>();
    stacked->vertices = {{-1,.1,-1},{-1,.1,1},{1,.1,0},{-1,.75,-1},{-1,.75,1},{1,.75,0}};
    stacked->triangles = {{0,1,2},{3,5,4}};
    stacked->bounds_min = {-1,.1,-1};
    stacked->bounds_max = {1,.75,1};
    terrain.cooked = stacked;
    const auto& combined = capture("contact-layers.bmp");
    if (combined.poses.at("a").contact_vertices != 2 || combined.poses.at("b").contact_vertices != 2 ||
        combined.poses.at("a").penetrating_vertices || combined.poses.at("b").penetrating_vertices)
        throw std::runtime_error("Lost a stacked triangle layer.");
    world.transforms.at(neighbour).position.z = .9;
    const auto& hole = capture("contact-hole.bmp");
    if (hole.poses.at("b").supported_vertices || hole.poses.at("a").supported_vertices != 8)
        throw std::runtime_error("Mesh bounds filled a gap in triangle support.");
    terrain.trigger = true;
    if (capture("contact-trigger.bmp").poses.at("a").supported_vertices)
        throw std::runtime_error("Stale trigger mesh counted as support.");
    renderer.set_mesh_contact_diagnostic(false);
    if (renderer.mesh_contacts()) throw std::runtime_error("Disabled contact diagnostics retained stale evidence.");
}

void check_gameplay_fx(tc::runtime::GpuRenderer& renderer, const std::filesystem::path& output) {
    using namespace tc::runtime;
    renderer.reset_scene();
    constexpr int width=640, height=360;
    constexpr int center=(width*(height/2)+width/2)*4;
    std::string error;
    if (!renderer.resize(width,height,error)) throw std::runtime_error(error);
    World world;
    auto& s=world.render_settings;
    s.atmosphere_enabled=s.motion_blur=s.dynamic_resolution=false;
    s.bloom_intensity=s.vignette_intensity=0;
    s.upscaler="native";
    const auto camera=world.create_entity("Particle camera");
    world.transforms[camera].position={0,0,-4};
    world.cameras[camera].look_at={0,0,0};
    world.cameras[camera].field_of_view_degrees=45;
    const auto wall=world.create_entity("Opaque occluder");
    world.transforms[wall].position={0,0,.1};
    world.transforms[wall].scale={12,6,.2F};
    world.renderables[wall].base_color={.014F,.03F,.11F};
    world.renderables[wall].shading_model="unlit";
    world.renderables[wall].casts_shadow=false;
    auto capture=[&] {
        std::vector<unsigned char> pixels(4*width*height);
        if (!renderer.render(world,error)||!renderer.read_bgra(pixels.data(),pixels.size(),error))
            throw std::runtime_error(error);
        return pixels;
    };
    const auto blank=capture();
    auto& fx=world.fx_particles;
    const FxParticle spark{{0,0,-1},{},{1,.01,.01},.55,.9,FxRenderer::sprite,false,true};
    fx.push_back(spark);
    const auto sprite=capture();
    if (sprite[center+2]<=blank[center+2]+40) throw std::runtime_error("Particle sprite missing.");
    fx[0].position.z=.3;
    if (capture()!=blank) throw std::runtime_error("Particle appeared through opaque geometry.");
    fx[0].position.z=-.02;
    const auto contact=capture();
    if (contact[center+2]>=sprite[center+2]||contact[center+2]<=blank[center+2])
        throw std::runtime_error("Soft intersection failed.");
    fx[0]=spark;
    fx[0].additive=true;
    const auto additive=capture();
    if (additive[center]<=sprite[center]) throw std::runtime_error("Additive sprite erased the background.");
    fx[0].renderer=FxRenderer::light;
    if (capture()==additive) throw std::runtime_error("Light falloff missing.");
    fx[0].renderer=FxRenderer::streak;
    fx[0].velocity={32,0,0};
    fx[0].size=.12;
    const auto horizontal=capture();
    fx[0].velocity={0,32,0};
    const auto vertical=capture();
    if (horizontal[center-4*48+2]<=vertical[center-4*48+2] ||
        vertical[center+4*width*48+2]<=horizontal[center+4*width*48+2])
        throw std::runtime_error("Streak did not follow projected velocity.");
    fx[0]=spark;
    fx[0].renderer=FxRenderer::vignette;
    const auto vignette=capture();
    if (vignette[center+2]!=blank[center+2] || vignette[2]<=blank[2])
        throw std::runtime_error("Vignette did not isolate the screen edges.");
    fx[0].renderer=FxRenderer::flash;
    if (capture()[center+2]<=blank[center+2] || renderer.profile().fx_draws!=0)
        throw std::runtime_error("Screen flash missing or issued a separate draw.");
    fx[0]=spark;
    fx.push_back(spark);
    fx[1].position.z=-.5;
    fx[1].color={0,.1,1};
    const auto overlapped=capture();
    std::swap(fx[0],fx[1]);
    if (capture()!=overlapped || overlapped[center+2]<=overlapped[center])
        throw std::runtime_error("Particle layering depends on spawn order.");
    fx.clear();
    fx.push_back({{0,0,-1},{},{.1,.48,1.8},2.3,.8,FxRenderer::light,true,true});
    for (int i=0;i<240;++i) {
        const double angle=i*2.39996323;
        const double radius=.015+.01*(i%91);
        const double dx=std::cos(angle), dy=std::sin(angle);
        fx.push_back({{dx*radius*1.7,dy*radius,-1},{dx*18,dy*10,0},
                      i%5?WorldVector3{.15,.61,1.7}:WorldVector3{2,.45,.07},
                      .012+.003*(i%8),.9,i%3?FxRenderer::streak:FxRenderer::sprite,true,true});
    }
    fx.push_back({{100,0,-1},{},{1,1,1},.1,1});
    fx.push_back({{0,0,-8},{},{1,1,1},.1,1});
    if (capture()==blank||renderer.profile().fx_draws!=1||renderer.profile().fx_particles!=241)
        throw std::runtime_error("Particle culling or batching failed.");
    if (!renderer.capture_bmp(output/"gameplay-fx.bmp",error)) throw std::runtime_error(error);
    fx.clear();
    if (capture()!=blank||renderer.profile().fx_particles!=0)
        throw std::runtime_error("Stale particle data after removal.");
}

void check_ground_tracks(tc::runtime::GpuRenderer& renderer, const std::filesystem::path& output) {
    using namespace tc::runtime;
    renderer.reset_scene();
    constexpr int width = 640, height = 360;
    std::string error;
    if (!renderer.resize(width, height, error)) throw std::runtime_error(error);
    World world;
    auto& settings = world.render_settings;
    settings.atmosphere_enabled = settings.motion_blur = false;
    settings.upscaler = "native";
    settings.sky_lighting = true;
    const auto camera = world.create_entity("Trail camera");
    world.transforms[camera].position = {0, 1.3, -.95};
    world.cameras[camera].look_at = {0, 0, 0};
    world.cameras[camera].field_of_view_degrees = 44;
    const auto floor = world.create_entity("Trail receiver");
    world.transforms[floor].position = {0, -.1, 0};
    world.transforms[floor].scale = {3, .2F, 3};
    world.renderables[floor].base_color = {.62F, .65F, .68F};
    world.renderables[floor].casts_shadow = false;
    const auto capture = [&] {
        std::vector<unsigned char> pixels(4 * width * height);
        if (!renderer.render(world, error) || !renderer.read_bgra(pixels.data(), pixels.size(), error))
            throw std::runtime_error(error);
        return pixels;
    };
    GroundTrack stamp{};
    stamp.receiver = floor;
    stamp.center = {0, 0, 0};
    stamp.normal = {0, 1, 0};
    stamp.forward = {0, 0, 1};
    stamp.width = .12;
    stamp.length = .30;
    stamp.opacity = .92;
    stamp.color = {.95, .02, .01};
    stamp.kind = GroundKind::wet_paint;
    stamp.shape = TrackShape::left_foot;
    stamp.transfer = true;
    for (bool indirect : {false, true}) {
        settings.screen_space_reflections = indirect;
        world.ground_tracks.clear();
        const auto blank = capture();
        world.ground_tracks.push_back(stamp);
        const auto left = capture();
        auto& mark = world.ground_tracks.front();
        std::size_t red = 0;
        for (std::size_t i = 0; i < left.size(); i += 4)
            if (left[i+2] > left[i]+25 && left[i+2] > left[i+1]+25 && left[i] < blank[i]) ++red;
        if (red < 120) throw std::runtime_error("A transferred footprint lost its pigment.");
        mark.shape = TrackShape::right_foot;
        const auto full = capture();
        if (full == left) throw std::runtime_error("Boot silhouettes are not mirrored.");
        mark.opacity = .2;
        const auto faded = capture();
        if (faded == blank || faded == full) throw std::runtime_error("No partial footprint opacity.");
        mark.opacity = 0.;
        if (capture() != blank) throw std::runtime_error("Zero opacity left a footprint.");
        mark.opacity = 1.;
        for (double y : {-.12, .12}) {
            mark.center.y = y;
            if (capture() != blank) throw std::runtime_error("Track leaked onto a different depth layer.");
        }
        mark = stamp;
        mark.center = {-.25, 0, -.14};
        auto right = stamp;
        right.shape = TrackShape::right_foot;
        right.center = {-.07, 0, .19};
        world.ground_tracks.push_back(right);
        auto tread = stamp;
        tread.kind = GroundKind::mud;
        tread.transfer = false;
        tread.color = {.12, .055, .025};
        tread.depth_m = .024;
        tread.shape = TrackShape::tire;
        tread.width = .20;
        tread.length = .09;
        for (int i = 0; i < 12; ++i) {
            tread.center = {.32, 0, (i - 5.5) * tread.length};
            tread.tread_phase = std::fmod(i * tread.length / (.55 * tread.width), 1.);
            world.ground_tracks.push_back(tread);
        }
        const auto rolling = capture();
        if (renderer.profile().transparent_draws != 1)
            throw std::runtime_error("More than one draw for a single ground track batch.");
        if (!renderer.capture_bmp(output / "ground-tracks.bmp", error)) throw std::runtime_error(error);
        for (auto& row : world.ground_tracks) if (row.shape == TrackShape::tire) row.slip = 1.;
        if (capture() == rolling) throw std::runtime_error("Tire slip left identical tread.");
        world.ground_tracks.clear();
        if (capture() != blank) throw std::runtime_error("Removed tracks left stale color or state.");
    }
}

void check_deforming_terrain(tc::runtime::GpuRenderer& renderer) {
    using namespace tc::runtime;
    renderer.reset_scene();
    constexpr int width=640,height=360;
    std::string error;
    if (!renderer.resize(width,height,error)) throw std::runtime_error(error);
    Runtime runtime;
    auto& world=runtime.world();
    world.render_settings.atmosphere_enabled=world.render_settings.motion_blur=false;
    const auto camera=world.create_entity("View");
    world.transforms[camera].position={0,3,-6};
    world.cameras[camera].look_at={0,0,0};
    const auto id=world.create_entity("Wave");
    auto rest=std::make_shared<CookedCollisionAsset>();
    rest->vertices={{-2,0,-1},{-2,0,1},{2,0,-1},{2,0,1}};
    rest->triangles={{0,1,2},{2,1,3}};
    rest->bounds_min={-2,0,-1}; rest->bounds_max={2,0,1};
    auto& surface=world.colliders[id];
    surface.shape=ColliderShape::triangle_mesh;
    surface.cooked=rest;
    surface.terrain_wave=std::make_shared<TerrainWave>(TerrainWave{.75,8.,1.,1.,0.,0.,rest});
    auto& material=world.renderables[id];
    material.shading_model="unlit";
    material.base_color={1,.05F,.08F};
    auto draw=[&](){
        std::vector<unsigned char> pixels(4*width*height);
        if(!renderer.render(world,error) || !renderer.read_bgra(pixels.data(),pixels.size(),error))
            throw std::runtime_error(error);
        return pixels;
    };
    runtime.begin_play();
    const auto initial=draw();
    for (int i=0;i<8;++i) runtime.tick(1.f/16);
    const auto tilted=draw();
    std::size_t changes=0;
    for(std::size_t i=0;i<initial.size();i+=4)
        if(std::abs(int(initial[i+2])-int(tilted[i+2]))>32) ++changes;
    if(changes<500) throw std::runtime_error("The simulated surface did not visibly deform.");
    runtime.begin_play();
    if(draw()!=initial) throw std::runtime_error("Deforming terrain did not return to its rest phase.");

    // A shared crest changes normals without changing the physical triangles.
    auto sheet=std::make_shared<CookedCollisionAsset>(*rest);
    sheet->vertices.insert(sheet->vertices.end(),{{0,0,-1},{0,0,1}});
    sheet->triangles={{0,1,4},{4,1,5},{4,5,2},{2,5,3}};
    world.renderables.at(id).shading_model="pbr";
    world.renderables.at(id).base_color={.83F,.62F,.33F};
    auto wave=TerrainWave{.65,4.,1.,1.,0.,90.,sheet};
    world.colliders.at(id).terrain_wave=std::make_shared<TerrainWave>(wave);
    runtime.begin_play();
    const auto flat=draw();
    wave.surface_grid=true;
    world.colliders.at(id).terrain_wave=std::make_shared<TerrainWave>(wave);
    runtime.begin_play();
    const auto smooth=draw();
    if (flat==smooth || std::abs(world.colliders.at(id).cooked->vertices[4].y-.65)>1.e-6)
        throw std::runtime_error("Shared normals must smooth the rendered crest without moving the collider.");
    for (int i=0;i<4;++i) runtime.tick(1.f/16);
    if (smooth==draw() || std::abs(world.colliders.at(id).cooked->vertices[4].y)>1.e-6)
        throw std::runtime_error("Wave rendering and contact vertices did not advance together.");
}

// Opt in with --render-check <empty-directory> on a Windows graphics worker.
// Use the production draw path with a non-visible target. No input or audio.
int check_rendered_surfaces(const std::filesystem::path& output) {
    if (!std::filesystem::is_directory(output) || !std::filesystem::is_empty(output)) {
        std::cerr << "Specify an empty directory for renderer evidence.\n";
        return 1;
    }
    constexpr int width = 640, height = 360;
    HWND target = CreateWindowExW(WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW, L"STATIC", L"", WS_POPUP,
                                  0, 0, width, height, nullptr, nullptr, GetModuleHandleW(nullptr), nullptr);
    if (!target) return 2;
    int status = 0;
    try {
        tc::runtime::GpuRenderer renderer;
        renderer.set_vsync(false);
        std::string error;
        if (!renderer.initialize(target, width, height, error)) throw std::runtime_error(error);
        tc::runtime::World world;
        world.render_settings.atmosphere_enabled = false;
        world.render_settings.motion_blur = false;
        auto slab = world.create_entity("Surface");
        world.transforms[slab].scale = {20.0F, 1.0F, 20.0F};
        auto& surface = world.renderables[slab];
        surface.shading_model = "unlit";
        auto frame = [&](const char* name) {
            const auto path = output / name;
            if (IsWindowVisible(target)) throw std::runtime_error("Capture target became visible.");
            if (!renderer.render(world, error, &path)) throw std::runtime_error(error);
            std::ifstream file(path, std::ios::binary);
            std::vector<char> bytes(std::istreambuf_iterator<char>{file}, {});
            if (bytes.size() < width * height * 3) throw std::runtime_error("Incomplete rendered bitmap.");
            return bytes;
        };
        const auto plain = frame("plain.bmp");
        surface.surface_role = "paint";
        if (frame("paint.bmp") != plain) throw std::runtime_error("Unrelated material changed.");
        surface.surface_role = "metric_grid";
        const auto grid = frame("grid.bmp");
        if (grid == plain) throw std::runtime_error("No visible grid.");
        world.simulation_settings.meters_per_world_unit = 0.5;
        const auto half_scale = frame("half-scale.bmp");
        if (half_scale == grid) throw std::runtime_error("Physical scale ignored.");

        // Exercise the actual post shader and the transition away from and back
        // to a temporal camera. UI and selection overlays are deliberately absent.
        const auto original = world.render_settings;
        if(renderer.profile().history_allocations != 0)
            throw std::runtime_error("Native view allocated unused temporal buffers.");
        world.render_settings.upscaler = "tc_temporal";
        frame("temporal.bmp");
        if(!renderer.profile().temporal)throw std::runtime_error("Temporal view inactive.");
        auto& settings = world.render_settings;
        settings.output_width = width/2;
        settings.output_height = height/2;
        settings.integer_scale = true;
        settings.texture_filter = "nearest";
        settings.palette_limit = 32;
        settings.ordered_dithering = true;
        settings.pixel_sky = true;
        settings.tone_mapper = "filmic";
        settings.sharpness = settings.bloom_intensity = settings.vignette_intensity = 0;
        const auto pixels = frame("pixel.bmp");
        if(renderer.profile().temporal || renderer.profile().render_width != width/2 ||
           renderer.profile().render_height != height/2 || pixels != frame("repeat.bmp"))
            throw std::runtime_error("Pixel view jittered or used the wrong render size.");
        constexpr size_t header = sizeof(BITMAPFILEHEADER)+sizeof(BITMAPINFOHEADER);
        if(pixels.size() != header+3*width*height)throw std::runtime_error("Invalid bitmap size.");
        auto color = [&](int x,int y) {
            const auto index = header+3*(x+y*width);
            return std::string_view(pixels.data()+index,3);
        };
        std::set<std::string_view> colors;
        for(int y=0;y<height;y+=2){
            for(int x=0;x<width;x+=2){
                const auto cell = color(x,y);
                if(cell!=color(x+1,y)||cell!=color(x,y+1)||cell!=color(x+1,y+1))
                    throw std::runtime_error("Subpixel changes within one logical pixel.");
                colors.insert(cell);
            }
        }
        if(colors.size()<3||colors.size()>32)throw std::runtime_error("Palette missing or empty.");
        settings.ordered_dithering = false;
        if(pixels==frame("undithered.bmp"))throw std::runtime_error("Dithering control ignored.");
        settings = original;
        if(frame("restored.bmp")!=half_scale)
            throw std::runtime_error("Post settings leaked across views.");

        // Use a real decoded BMP made by this run, independently of any
        // project assets. A visible sky must work with procedural sky off.
        world.assets["test-panorama"]={"test-panorama","texture",output/"grid.bmp","grid",false};
        settings.environment_texture="test-panorama";
        const auto panorama=frame("panorama.bmp");
        if(panorama==half_scale)throw std::runtime_error("Panorama did not reach the backdrop.");
        settings.skybox_rotation=147;
        if(frame("rotated.bmp")==panorama)throw std::runtime_error("Panorama did not rotate.");
        settings.skybox_visible=false;
        if(frame("probe-only.bmp")!=half_scale)throw std::runtime_error("Hidden panorama is still visible.");
        settings=original;
        settings.atmosphere_enabled=true;
        settings.cloud_coverage=0;
        const auto clear=frame("clear.bmp");
        settings.cloud_density=0;
        if(frame("zero-cloud.bmp")!=clear)throw std::runtime_error("Zero coverage left clouds visible.");
        settings.weather="rain";
        settings.weather_intensity=0;
        if(frame("dry.bmp")!=clear)throw std::runtime_error("Zero strength weather changed the frame.");
        settings.weather_intensity=1;
        for (const char* kind : {"rain","snow"}) {
            settings.weather=kind;
            const auto still=frame("weather.bmp");
            if(frame("frozen-weather.bmp")!=still)throw std::runtime_error("Paused weather drifted.");
            world.environment_seconds+=0.25;
            if(frame("moving-weather.bmp")==still)throw std::runtime_error("Precipitation failed to move.");
        }
        settings.weather="mist";
        if(frame("mist.bmp")==clear)throw std::runtime_error("No atmospheric change.");
        settings=original;
        if(frame("clear-again.bmp")!=half_scale)throw std::runtime_error("Weather leaked into the next view.");

        // Check the actual overhead depth map, including a roof above the
        // camera that would be culled by the normal forward pass.
        auto courtyard = [&]() {
            world.simulation_settings.meters_per_world_unit=1;
            surface.shading_model="standard";
            surface.surface_role="paint";
            surface.base_color={0.12F,0.14F,0.15F};
            auto roof=world.create_entity("Canopy");
            world.transforms[roof].position={0.0,10.0,-6.0};
            world.transforms[roof].scale={40,0.25F,40};
            world.renderables[roof].casts_shadow=false;
            settings.weather_shelter=true;
            settings.sky_lighting=true;
            settings.snow_accumulation_seconds=8;
            settings.weather="snow";
            settings.weather_intensity=0.5F;
            world.advance_environment(4);
            if(world.accumulated_snow!=0.25)throw std::runtime_error("Snow ignored elapsed time or intensity.");
            world.advance_environment(0);
            settings.weather="clear";
            world.advance_environment(2);
            if(world.accumulated_snow!=0.25)throw std::runtime_error("Snow vanished when precipitation stopped.");
            const auto covered=frame("canopy.bmp");
            world.transforms[roof].position.x=50;
            const auto outside=frame("outside.bmp");
            if(outside==covered)throw std::runtime_error("Roof failed to keep the floor dry.");
            world.transforms[roof].position.x=0;
            if(frame("under-cover.bmp")!=covered)throw std::runtime_error("Moving roof left stale occlusion.");
            world.accumulated_snow=0;
            if(frame("canopy-dry.bmp")!=covered)throw std::runtime_error("Snow passed through an opaque roof.");
            settings.weather="rain";
            const auto sheltered=frame("sheltered.bmp");
            world.advance_environment(0.45);
            if(frame("sheltered-again.bmp")!=sheltered)throw std::runtime_error("Rain passed through a roof.");
            settings.weather_shelter=false;
            if(frame("open-rain.bmp")==sheltered)throw std::runtime_error("Switching off shelter had no effect.");
        };
        courtyard();
        settings=original;
        const auto regular=frame("regular.bmp");
        settings.screen_space_bounce=settings.screen_space_reflections=true;
        frame("lighting-on.bmp");
        settings=original;
        if(frame("regular-again.bmp")!=regular)throw std::runtime_error("Lighting targets leaked across frames.");
        std::vector<unsigned char> bytes(4*width*height);
        if(renderer.read_bgra(bytes.data(),bytes.size()-1,error))
            throw std::runtime_error("Readback wrote into a short buffer.");
        if(!renderer.read_bgra(bytes.data(),bytes.size(),error))throw std::runtime_error(error);
        for(int y=0;y<height;y++)for(int x=0;x<width;x++){
            const auto bmp=header+3*(x+(height-y-1)*width);
            const auto index=4*(x+y*width);
            for(int channel=0;channel<3;channel++)
                if(bytes[index+channel]!=static_cast<unsigned char>(regular[bmp+channel]))
                    throw std::runtime_error("Shared frame differs from native capture.");
        }
        auto& label = world.ui_widgets.emplace_back();
        label.type = "panel";
        label.responsive_layout = true;
        label.layout_width = 240;
        label.layout_height = 34;
        label.text = "Camera mode / switch view / press X";
        // At 640 px, these panels overlap unless the passive HUD fits to the safe area.
        auto& right = world.ui_widgets.emplace_back();
        right.type = "panel";
        right.responsive_layout = true;
        right.layout_width = 410;
        right.layout_height = 34;
        right.anchor_x = right.pivot_x = 1;
        right.text = "Speed 42";
        const auto hint = frame("hint.bmp");
        world.ui_widgets.front().text.back() = 'Z';
        if (frame("changed-hint.bmp") == hint) throw std::runtime_error("Final key is clipped.");

        // Compare a partial UI upload to the same view rebuilt from scratch.
        // A changing number must not erase another label or retain old glyphs.
        auto capture_hud = [&] {
            if (!renderer.render(world, error) || !renderer.read_bgra(bytes.data(), bytes.size(), error))
                throw std::runtime_error(error);
            return bytes;
        };
        auto compare_refresh = [&](const char* message) {
            const auto damage = capture_hud();
            renderer.set_ui_scale(1.0F); // Drop the layout cache without changing visible scale.
            if (capture_hud() != damage) throw std::runtime_error(message);
            return damage;
        };
        const auto original_hud = capture_hud();
        right.text = "5";
        if (compare_refresh("Shorter HUD text left stale pixels.") == original_hud)
            throw std::runtime_error("HUD number did not change.");
        right.text = "Speed 42";
        if (capture_hud() != original_hud) throw std::runtime_error("Restored HUD text changed.");
        // Cross the edge of the right panel's dirty rectangle with a static
        // label. Its text must wrap and clip exactly as in a full redraw.
        auto& overlap = world.ui_widgets.emplace_back();
        overlap.type = "label";
        overlap.responsive_layout = true;
        overlap.layout_width = 340;
        overlap.layout_height = 42;
        overlap.offset_x = 165;
        overlap.offset_y = 13;
        overlap.text = "A second line across the panel";
        const auto layered = capture_hud();
        world.ui_widgets[1].text = "02";
        if (compare_refresh("Overlapping labels changed after partial redraw.") == layered)
            throw std::runtime_error("Overlapping HUD number did not change.");
        world.ui_widgets[1].text.clear();
        compare_refresh("Emptying a passive panel failed to reflow the HUD.");
        overlap.offset_y = 100;
        compare_refresh("Moved text left stale pixels.");
        check_deforming_terrain(renderer);
        check_reflection_restoration(renderer);
        check_surface_finishes(renderer);
        check_volume_sampling(renderer);
        check_ground_tracks(renderer, output);
        check_gameplay_fx(renderer, output);
        check_mesh_contacts(renderer, output);
    } catch (const std::exception& failure) {
        std::cerr << failure.what() << '\n';
        status = 3;
    }
    DestroyWindow(target);
    return status;
}
}  // namespace
#endif

int main([[maybe_unused]] int argc, [[maybe_unused]] char** argv) {
#if defined(_WIN32)
    if (argc == 3 && std::string_view(argv[1]) == "--render-check") return check_rendered_surfaces(argv[2]);
#endif
    using tc::runtime::GpuRenderer;
    using tc::runtime::RenderBackend;

#if defined(_WIN32)
    const GpuRenderer automatic;
    const auto automatic_capabilities = automatic.capabilities();
    assert(automatic.backend() == RenderBackend::d3d11);
    assert(automatic_capabilities.available);
    assert(automatic_capabilities.presentation);
    assert(automatic_capabilities.gpu_skinning);
    assert(automatic_capabilities.compute);

    const GpuRenderer d3d12(RenderBackend::d3d12);
    assert(d3d12.backend() == RenderBackend::d3d12);
    const auto d3d12_capabilities = d3d12.capabilities();
    assert(d3d12_capabilities.available);
    assert(d3d12_capabilities.presentation);
    assert(d3d12_capabilities.gpu_skinning);
    assert(d3d12_capabilities.compute);
#else
    const GpuRenderer automatic;
    assert(automatic.backend() == RenderBackend::null_backend);
    assert(automatic.capabilities().available);
    assert(!automatic.capabilities().presentation);
#endif

    const GpuRenderer vulkan(RenderBackend::vulkan);
    assert(vulkan.backend() == RenderBackend::vulkan);
    const auto vk=vulkan.capabilities();
    assert(vk.available==vk.presentation);
    assert(vk.available==vk.gpu_skinning && vk.available==vk.compute);
    assert(!vk.ray_tracing);
#if !defined(_WIN32)
    assert(!vk.available);
#endif

    const GpuRenderer metal(RenderBackend::metal);
    assert(metal.backend() == RenderBackend::metal);
    assert(!metal.capabilities().available);
    assert(!metal.capabilities().ray_tracing);
    return 0;
}
