#pragma once

#include "tc_gpu_renderer.h"

#include <windows.h>
#include <algorithm>
#include <charconv>
#include <chrono>
#include <cmath>
#include <cstring>
#include <fstream>
#include <iostream>
#include <memory>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <string_view>
#include <vector>

namespace tc::runtime {

// The editor owns a single BGRA frame. Each command transfers ownership to
// the renderer until its acknowledgement. There is no queue of stale frames.
class EditorPreview {
    using Clock = std::chrono::steady_clock;
    static constexpr std::size_t frame_bytes = 1280 * 720 * 4;
    struct Unmap { void operator()(void* value) const noexcept { UnmapViewOfFile(value); } };
    GpuRenderer& renderer_;
    std::unique_ptr<void, Unmap> pixels_;
    int warmup_;
    std::unique_ptr<Runtime> runtime_;
    std::filesystem::path scene_;
    // Created only while looking through the game camera, never tick the
    // live editor state. The two worlds share one set of renderer resources.
    std::unique_ptr<Runtime> editor_;
    bool playing_{};
    std::optional<Clock::time_point> last_frame_;
    double fx_remainder_{};
    std::uint64_t fx_tick_{};
    bool fx_paused_{};
    bool animate_surfaces_{};
    bool dynamic_fields_{};
    std::vector<EntityId> wave_surfaces_;

    void seek_effects(std::uint64_t target) {
        if (!runtime_->world().fx_stats.accepted)
            throw std::runtime_error("No attached editor effects.");
        if (target < fx_tick_) {
            runtime_->preview_effects(0.);
            fx_tick_ = 0;
        }
        // Preview only attached emitters. The first tick births time-zero
        // particles. Delayed bursts stay active until their scheduled tick.
        while (fx_tick_ < target && (!fx_tick_ || runtime_->world().fx_stats.active)) {
            runtime_->preview_effects(1.0F/60.0F);
            ++fx_tick_;
        }
        fx_tick_ = target;
        fx_remainder_ = 0.;
    }

    void load(const std::filesystem::path& path) {
        // An invalid edit must leave the last good scene available.
        std::string error;
        auto fresh = std::make_unique<Runtime>();
        if (!fresh->load_manifest(path, error)) throw std::runtime_error(error);
        // Match the first game capture for attached emitters, without running
        // player input, physics, audio, graph events or save operations.
        fresh->preview_effects(0.);
        if (fresh->world().fx_stats.accepted)
            for (int i = 0; i < warmup_; ++i) fresh->preview_effects(1.0F/60.0F);
        fx_remainder_ = 0.;
        fx_tick_ = fresh->world().fx_stats.accepted ? warmup_ : 0;
        fx_paused_ = false;
        const auto& renderables = fresh->world().renderables;
        // Sample time zero from the same rest mesh as begin_play. Cache only
        // active renderable waves so subsequent draws need no collider scan.
        std::vector<EntityId> waves;
        bool animate=false, dynamic=false;
        for (const auto& actor:renderables) {
            if (fresh->world().sample_preview_wave(actor.first)) waves.push_back(actor.first);
            const auto& surface=actor.second.surface_detail;
            if (surface && surface->animated()) animate=true;
            const auto& stack=actor.second.material_layers;
            if (!stack) continue;
            for (const auto& layer:stack->layers) {
                const auto& detail=layer.material.surface_detail;
                if (layer.state || layer.custom_animated) dynamic=true;
                if (detail && detail->animated()) animate=true;
                for (const auto& instruction:layer.mask)
                    if (instruction[0]==3) animate=true; // elapsed time
            }
        }
        wave_surfaces_=std::move(waves);
        dynamic_fields_=dynamic;
        animate_surfaces_=animate || dynamic || !wave_surfaces_.empty();
        editor_.reset();
        scene_ = path;
        runtime_ = std::move(fresh);
        playing_ = false;
        last_frame_.reset();
        renderer_.reset_scene();
    }

    void update_volume(const std::string& name) {
        auto& world=runtime_->world();
        const auto& grid=world.scientific_volume;
        if (!grid) throw std::runtime_error("Place a volume in this level first.");
        if (name=="restore") {
            world.restore_baked_volume();
            if (editor_) editor_->world().restore_baked_volume();
            return;
        }
        // Only the caller's local, transient read-only frame. No file paths or
        // untrusted lengths are used to map or allocate the destination.
        constexpr std::string_view prefix="Local\\GardenVolume_";
        if (!name.starts_with(prefix) || name.size()!=prefix.size()+32 ||
            name.find_first_not_of("0123456789abcdefABCDEF",prefix.size())!=std::string::npos)
            throw std::runtime_error("Invalid live volume mapping name.");
        const auto& d=grid->dimensions;
        const auto cells=std::size_t(d[0])*d[1]*d[2];
        constexpr std::size_t header=20; // TCVLIVE1 + XYZ little-endian uint32
        const auto payload=header+cells*8;
        HANDLE mapping=OpenFileMappingA(FILE_MAP_READ,FALSE,name.c_str());
        if (!mapping) throw std::runtime_error("Could not open the live volume frame.");
        std::unique_ptr<void,Unmap> view(MapViewOfFile(mapping,FILE_MAP_READ,0,0,payload+8));
        CloseHandle(mapping);
        if (!view) throw std::runtime_error("Could not read a complete live volume frame.");
        const auto* bytes=static_cast<const char*>(view.get());
        if (std::memcmp(bytes,"TCVLIVE1",8)!=0 || std::memcmp(bytes+8,d.data(),12)!=0)
            throw std::runtime_error("Live volume header or XYZ dimensions differ from this level.");
        // Win32 can map zero-filled bytes through the end of a page even
        // when the producer stopped after writing only part of the planes.
        if (std::memcmp(bytes+payload,"TCVEND01",8)!=0)
            throw std::runtime_error("Incomplete live volume payload.");
        const auto* planes=reinterpret_cast<const float*>(bytes+header);
        world.set_live_volume({planes,cells},{planes+cells,cells});
        if (editor_) editor_->world().live_volume=world.live_volume;
    }

    static void apply_lights(const World& source, World& target) {
        if (source.render_settings.environment_texture != target.render_settings.environment_texture ||
            source.lights.size() != target.lights.size())
            throw std::runtime_error("Lighting assets changed. Reload the level.");
        for (const auto& [id, light] : source.lights) {
            if (!target.lights.contains(target.find_entity(source.name(id))))
                throw std::runtime_error("The light set changed. Reload the level.");
        }
        for (const auto& [id, light] : source.lights)
            target.lights.at(target.find_entity(source.name(id))) = light;
        if (target.render_settings.initial_snow_cover != source.render_settings.initial_snow_cover ||
            target.render_settings.snow_accumulation_seconds != source.render_settings.snow_accumulation_seconds)
            target.accumulated_snow=0;
        target.render_settings = source.render_settings;
    }

    void update_look(const std::filesystem::path& path) {
        std::ifstream input(path, std::ios::binary);
        std::string line;
        int settings = 0;
        while (std::getline(input, line)) {
            if (line.starts_with("RENDERSETTINGS\t")) ++settings;
            else if (!line.starts_with("LIGHT\t") && !line.starts_with("TCRUNTIME\t"))
                throw std::runtime_error("Unexpected data in lighting preview.");
        }
        if (settings != 1) throw std::runtime_error("Missing or duplicate rendering settings.");
        std::string error;
        auto patch = std::make_unique<Runtime>();
        if (!patch->load_manifest(path, error)) throw std::runtime_error(error);
        auto& destination = editor_ ? editor_->world() : runtime_->world();
        apply_lights(patch->world(), destination);
        if (editor_) {
            // Restart only the simulation copy after a change. Begin Play
            // may itself change the lights, so preserve that order.
            runtime_ = std::move(editor_);
            playing_ = false;
        }
        last_frame_.reset();
        renderer_.reset_scene();
    }

    static EditorCamera parse_camera(const std::string& request) {
        EditorCamera c{};
        std::istringstream stream(request.substr(7));
        for (auto* vector : {&c.eye, &c.target, &c.up}) {
            if (!(stream >> vector->x >> vector->y >> vector->z) ||
                !std::isfinite(vector->x) || !std::isfinite(vector->y) || !std::isfinite(vector->z))
                throw std::runtime_error("Invalid camera coordinates.");
        }
        std::string extra;
        if (!(stream >> c.vertical_fov) || !(c.vertical_fov > 0 && c.vertical_fov < 180) || stream >> extra)
            throw std::runtime_error("Invalid camera field of view.");
        const auto x = c.target.x-c.eye.x, y = c.target.y-c.eye.y, z = c.target.z-c.eye.z;
        const auto length = std::hypot(x, y, z);
        const auto up = std::hypot(c.up.x, c.up.y, c.up.z);
        const auto cross = std::hypot(y*c.up.z-z*c.up.y, z*c.up.x-x*c.up.z, x*c.up.y-y*c.up.x);
        if (!(length > 1e-7 && up > 1e-7 && cross > 1e-6*length*up) ||
            !std::isfinite(cross) || length > 1e20 || up > 1e10)
            throw std::runtime_error("Camera direction and up vector must form a valid basis.");
        return c;
    }

    void draw() {
        auto& world = runtime_->world();
        world.ui_widgets.clear();
        world.hud_focus = {};
        std::string error;
        if (!renderer_.render(world, error)) throw std::runtime_error(error);
    }

    void frame(const EditorCamera* camera, std::optional<std::uint64_t> seek = {}) {
        if (camera && playing_) {
            runtime_ = std::move(editor_);
            playing_ = false;
            last_frame_.reset();
        }
        renderer_.set_editor_camera(camera);
        if (!camera && !playing_) {
            auto game = std::make_unique<Runtime>();
            std::string load_error;
            if (!game->load_manifest(scene_, load_error)) throw std::runtime_error(load_error);
            apply_lights(runtime_->world(), game->world());
            // Both cameras display one immutable snapshot, including current
            // solver data. Reuse the existing GPU textures across the switch.
            game->world().scientific_volume=runtime_->world().scientific_volume;
            game->world().live_volume=runtime_->world().live_volume;
            editor_ = std::move(runtime_);
            runtime_ = std::move(game);
            // Match the fixed-step game capture, then freeze the simulation.
            // The editor camera never runs a graph, physics or gameplay input.
            runtime_->begin_play();
            playing_ = true;
            for (int tick = 0; tick < warmup_; ++tick) {
                runtime_->tick(1.0F/60.0F);
                draw();
            }
        } else {
            const auto now = Clock::now();
            if (last_frame_) {
                const double dt = std::chrono::duration<double>(now - *last_frame_).count();
                // Dynamic layers integrate fixed 30 Hz feedback. As with FX,
                // never replay a minimized window's entire history on restore.
                runtime_->world().advance_environment(dynamic_fields_ ? std::min(dt,.25) : dt);
                for (const auto id:wave_surfaces_) runtime_->world().sample_preview_wave(id);
                // Never replay an entire period spent minimized on the UI thread.
                if (camera && !seek && !fx_paused_ &&
                    (runtime_->world().fx_stats.active || (!fx_tick_ && runtime_->world().fx_stats.accepted))) {
                    fx_remainder_ += std::min(dt, .25);
                    while (fx_remainder_ >= 1./60.) {
                        runtime_->preview_effects(1.0F/60.0F);
                        ++fx_tick_;
                        fx_remainder_ -= 1./60.;
                        if (!runtime_->world().fx_stats.active) break;
                    }
                }
            }
            if (seek) seek_effects(*seek);
            if (camera) fx_paused_ = seek.has_value();
            last_frame_ = now;
            draw();
        }
        if (!last_frame_) last_frame_ = Clock::now();
        std::string error;
        if (!renderer_.read_bgra(pixels_.get(), frame_bytes, error)) throw std::runtime_error(error);
    }

public:
    EditorPreview(GpuRenderer& renderer, const std::string& name, int warmup)
        : renderer_(renderer), warmup_(warmup) {
        HANDLE mapping = OpenFileMappingA(FILE_MAP_WRITE, FALSE, name.c_str());
        if (!mapping) throw std::runtime_error("Could not open the editor frame.");
        pixels_.reset(MapViewOfFile(mapping, FILE_MAP_WRITE, 0, 0, frame_bytes));
        CloseHandle(mapping);
        if (!pixels_) throw std::runtime_error("Could not map the editor frame.");
    }

    void serve(const std::filesystem::path& scene) {
        load(scene);
        std::cout << "TC_PREVIEW_READY" << std::endl;
        std::string request;
        while (std::getline(std::cin, request)) {
            if (request == "quit") break;
            try {
                if (request.starts_with("volume ")) {
                    update_volume(request.substr(7));
                    std::cout << "TC_PREVIEW_READY" << std::endl;
                    continue;
                }
                if (request.starts_with("look ")) {
                    update_look(std::filesystem::path(std::u8string(request.begin()+5, request.end())));
                    std::cout << "TC_PREVIEW_READY" << std::endl;
                    continue;
                }
                if (request.starts_with("scene ")) {
                    load(std::filesystem::path(std::u8string(request.begin()+6, request.end())));
                    std::cout << "TC_PREVIEW_READY" << std::endl;
                    continue;
                }
                if (request.starts_with("fxseek ")) {
                    const auto split = request.find(' ', 7);
                    if (split == std::string::npos || request.compare(split+1, 7, "camera ") != 0)
                        throw std::runtime_error("Seek requires an editor camera.");
                    std::uint32_t target{};
                    const auto end = request.data()+split;
                    const auto value = std::from_chars(request.data()+7, end, target);
                    if (value.ec != std::errc{} || value.ptr != end)
                        throw std::runtime_error("Invalid effect frame.");
                    const auto camera = parse_camera(request.substr(split+1));
                    frame(&camera, target);
                }
                else if (request == "game") frame(nullptr);
                else if (request.starts_with("camera ")) {
                    const auto camera = parse_camera(request);
                    frame(&camera);
                } else throw std::runtime_error("Unknown editor preview command.");
                // Advisory line keeps old frame acknowledgements intact. Stops
                // viewport readbacks as soon as the last one-shot has expired.
                if (!playing_ && runtime_->world().fx_stats.accepted) {
                    std::cout << "TC_PREVIEW_FX_CLOCK " << fx_tick_ << '\n';
                    if (!fx_paused_ && (!fx_tick_ || runtime_->world().fx_stats.active))
                        std::cout << "TC_PREVIEW_FX_ACTIVE\n";
                }
                const auto& world=runtime_->world();
                const auto& volume=world.scientific_volume;
                const bool playing_volume=volume && !world.live_volume &&
                    (volume->visible || world.materials_sample_volume) &&
                    !volume->times.empty() && world.environment_seconds<volume->times.back();
                if (animate_surfaces_ || playing_volume || world.has_animated_materials())
                    std::cout << "TC_PREVIEW_SURFACE_ACTIVE\n";
                std::cout << "TC_PREVIEW_FRAME" << std::endl;
            } catch (const std::exception& exc) {
                std::string message = exc.what();
                for (auto& ch : message) if (ch == '\n' || ch == '\r') ch = ' ';
                std::cout << "TC_PREVIEW_ERROR " << message << std::endl;
            }
        }
    }
};
}  // namespace tc::runtime
