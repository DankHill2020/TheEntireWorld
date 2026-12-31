#include "tc_runtime_core.h"
#include "tc_audio_mixer.h"
#include "tc_crypto.h"
#include "tc_gamepad_input.h"
#include "tc_gpu_renderer.h"

#include <algorithm>
#include <array>
#include <bit>
#include <chrono>
#include <cstdint>
#include <cctype>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <iterator>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#if defined(_WIN32)
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <Xinput.h>
#include <mmsystem.h>
#include <psapi.h>
#include <shellapi.h>
#include "tc_editor_preview.h"
#elif defined(__ANDROID__) || defined(__linux__) || defined(__APPLE__)
#include <arpa/inet.h>
#include <cerrno>
#include <fcntl.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>
#endif

#if defined(_WIN32) || defined(__ANDROID__) || defined(__linux__) || defined(__APPLE__)
#define TC_UDP_NETWORK_SUPPORTED 1
#endif

using Clock = std::chrono::steady_clock;
using tc::runtime::EntityId;
using tc::runtime::Runtime;

std::filesystem::path sidecar_path(std::filesystem::path path, const char* suffix) {
    path += suffix;
    return path;
}

std::filesystem::path argument_path(const std::string& value) {
#if defined(_WIN32)
    // wWinMain converts UTF-16 arguments to UTF-8; path(string) interprets
    // those bytes as the local ANSI code page and corrupts non-ASCII names.
    return std::filesystem::path(std::u8string(value.begin(), value.end()));
#else
    return std::filesystem::path(value);
#endif
}

std::string path_utf8(const std::filesystem::path& path) {
#if defined(_WIN32)
    const auto text = path.u8string();
    return std::string(text.begin(), text.end());
#else
    return path.string();
#endif
}

struct RootMotionClientEndpoint {
    std::string address{"127.0.0.1"};
    int port{0};
    std::string owner;
};

struct Options {
    std::filesystem::path scene;
    std::filesystem::path preview_frame;
    std::string preview_stream;
    std::filesystem::path screenshot;
    std::filesystem::path log;
    std::filesystem::path verify_save_roundtrip;
    std::filesystem::path debug_snapshot;
    std::filesystem::path vehicle_trace;
    std::filesystem::path debug_paused_screenshot;
    std::filesystem::path input_profile;
    std::filesystem::path input_replay;
    std::filesystem::path audio_profile;
    std::filesystem::path save_dir;
    int frames{0};
    double soak_seconds{0.0};
    int screenshot_frame{2};
    int capture_every{0};
    bool mesh_contacts{false};
    bool all_mesh_frames{false};
    mutable std::uint64_t logged_ground_track{};
    std::filesystem::path capture_directory;
    int break_frame{-1};
    std::optional<double> break_player_x;
    int window_width{1280};
    int window_height{720};
    float ui_scale{1.0F};
    bool headless{false};
    bool pie{false};
    bool trace_graph{false};
    bool scripted_mode{false};
    bool scripted_input{false};
    bool scripted_template_tasks{false};
    bool scripted_ragdoll{false};
    bool scripted_replicated_entity_lifecycle{false};
    bool scripted_dpi_change{false};
    bool scripted_motion_demo{false};
    bool scripted_animation_baseline{false};
    bool scripted_terrain_review{false};
    bool scripted_reverse_into_canopy{false};
    bool scripted_motion_soak{false};
    bool scripted_debug_step{false};
    bool scripted_minimize_restore{false};
    bool scripted_gamepad_demo{false};
    bool scripted_gamepad_ui{false};
    bool scripted_gamepad_load_ui{false};
    bool scripted_gamepad_disconnect_ui{false};
    bool scripted_gamepad_disconnect_rebind{false};
    bool scripted_gamepad_switch_ui{false};
    bool scripted_keyboard_ui{false};
    bool scripted_focus_loss_rebind{false};
    bool scripted_rebind_ui{false};
    bool scripted_profile_check{false};
    bool scripted_audio_mute_ui{false};
    bool scripted_audio_mute_once{false};
    bool scripted_audio_profile_check{false};
    bool scripted_audio_restart{false};
    bool scripted_save_load{false};
    bool scripted_load_only{false};
    bool scripted_load_then_save{false};
    std::string scripted_rebind_action{"jump"};
    bool show_help{false};
    bool renderer_capabilities{false};
    bool require_renderer{false};
    bool benchmark_unsynced{false};
    bool cpu_skinning_diagnostic{false};
    bool borderless{false};
    int root_motion_server_target_port{0};
    std::vector<RootMotionClientEndpoint> root_motion_server_clients;
    std::string root_motion_bind_address{"127.0.0.1"};
    std::filesystem::path network_session_token_file;
    int root_motion_client_port{0};
    int network_frame_pacing_ms{0};
    double network_minimum_delivery_ratio{0.9};
    std::filesystem::path network_travel_scene;
    int network_travel_frame{-1};
    std::vector<std::string> replicated_variables;
    std::vector<std::string> allowed_client_variable_adds;
    std::vector<std::string> replicated_entities;
    std::vector<std::string> client_owned_entities;
    double replication_relevancy_radius{0.0};
    tc::runtime::RenderBackend renderer{tc::runtime::RenderBackend::automatic};
    std::string option_error;
};

bool parse_renderer(const std::string& value, tc::runtime::RenderBackend& backend) {
    if (value == "automatic" || value == "auto") backend = tc::runtime::RenderBackend::automatic;
    else if (value == "d3d11") backend = tc::runtime::RenderBackend::d3d11;
    else if (value == "d3d12") backend = tc::runtime::RenderBackend::d3d12;
    else if (value == "vulkan") backend = tc::runtime::RenderBackend::vulkan;
    else if (value == "metal") backend = tc::runtime::RenderBackend::metal;
    else if (value == "null") backend = tc::runtime::RenderBackend::null_backend;
    else return false;
    return true;
}

Options parse_options(const std::vector<std::string>& args) {
    Options options;
    for (std::size_t index = 1; index < args.size(); ++index) {
        const auto& value = args[index];
        if (value.rfind("--scripted-", 0) == 0) options.scripted_mode = true;
        if (value == "--scene" && index + 1 < args.size()) options.scene = argument_path(args[++index]);
        else if (value == "--frames" && index + 1 < args.size()) options.frames = std::stoi(args[++index]);
        else if (value == "--soak-seconds" && index + 1 < args.size()) {
            try {
                options.soak_seconds = std::stod(args[++index]);
                if (!std::isfinite(options.soak_seconds) || options.soak_seconds < 0.0)
                    options.option_error = "--soak-seconds requires a finite non-negative number.";
            } catch (const std::exception&) {
                options.option_error = "--soak-seconds requires a finite non-negative number.";
            }
        }
        else if (value == "--preview-stream") {
#if defined(_WIN32)
            if(index+1<args.size())options.preview_stream=args[++index];
            const auto& name=options.preview_stream;
            constexpr std::string_view prefix="Local\\GardenPreview_";
            if(!name.starts_with(prefix)||name.size()<=prefix.size()||name.size()>128||
               name.find_first_not_of("0123456789abcdefABCDEF-",prefix.size())!=std::string::npos)
                options.option_error="Invalid editor preview mapping.";
#else
            options.option_error="Live editor preview requires the Windows player.";
#endif
        }
        else if (value == "--preview-frame") {
#if defined(_WIN32)
            if (index + 1 < args.size()) options.preview_frame = argument_path(args[++index]);
            if (options.preview_frame.extension() != L".bmp")
                options.option_error = "--preview-frame requires a .bmp output path.";
#else
            options.option_error = "Native frame preview requires the Windows renderer.";
#endif
        }
        else if (value == "--screenshot" && index + 1 < args.size()) options.screenshot = argument_path(args[++index]);
        else if (value == "--screenshot-frame" && index + 1 < args.size()) options.screenshot_frame = std::max(1, std::stoi(args[++index]));
        else if (value == "--mesh-contacts" || value == "--mesh-contacts-all") {
            options.mesh_contacts = true;
            options.all_mesh_frames = value == "--mesh-contacts-all";
        }
        else if (value == "--capture-every" && index + 1 < args.size()) options.capture_every = std::max(0,std::stoi(args[++index]));
        else if (value == "--capture-dir" && index + 1 < args.size()) options.capture_directory = argument_path(args[++index]);
        else if (value == "--break-frame" && index + 1 < args.size()) options.break_frame = std::max(1, std::stoi(args[++index]));
        else if (value == "--break-player-x" && index + 1 < args.size()) {
            try {
                const auto threshold = std::stod(args[++index]);
                if (!std::isfinite(threshold)) options.option_error = "--break-player-x requires a finite number.";
                else options.break_player_x = threshold;
            } catch (const std::exception&) {
                options.option_error = "--break-player-x requires a finite number.";
            }
        }
        else if (value == "--window-width" && index + 1 < args.size()) options.window_width = std::clamp(std::stoi(args[++index]), 320, 7680);
        else if (value == "--window-height" && index + 1 < args.size()) options.window_height = std::clamp(std::stoi(args[++index]), 240, 4320);
        else if (value == "--borderless") options.borderless = true;
        else if (value == "--root-motion-server-target-port" && index + 1 < args.size())
            options.root_motion_server_target_port = std::stoi(args[++index]);
        else if (value == "--root-motion-server-client" && index + 2 < args.size()) {
            const int port = std::stoi(args[++index]);
            options.root_motion_server_clients.push_back({"127.0.0.1", port, args[++index]});
            if (options.root_motion_server_target_port == 0)
                options.root_motion_server_target_port = port;
        }
        else if (value == "--root-motion-server-client-endpoint" && index + 3 < args.size()) {
            const std::string address = args[++index];
            const int port = std::stoi(args[++index]);
            options.root_motion_server_clients.push_back({address, port, args[++index]});
            if (options.root_motion_server_target_port == 0)
                options.root_motion_server_target_port = port;
        }
        else if (value == "--root-motion-bind-address" && index + 1 < args.size())
            options.root_motion_bind_address = args[++index];
        else if (value == "--network-session-token-file" && index + 1 < args.size())
            options.network_session_token_file = argument_path(args[++index]);
        else if (value == "--root-motion-client-port" && index + 1 < args.size())
            options.root_motion_client_port = std::stoi(args[++index]);
        else if (value == "--network-frame-pacing-ms" && index + 1 < args.size())
            options.network_frame_pacing_ms = std::clamp(std::stoi(args[++index]), 0, 1000);
        else if (value == "--network-minimum-delivery-ratio" && index + 1 < args.size())
            options.network_minimum_delivery_ratio = std::stod(args[++index]);
        else if (value == "--network-travel-scene" && index + 1 < args.size())
            options.network_travel_scene = argument_path(args[++index]);
        else if (value == "--network-travel-frame" && index + 1 < args.size())
            options.network_travel_frame = std::stoi(args[++index]);
        else if (value == "--replicate-variable" && index + 1 < args.size())
            options.replicated_variables.push_back(args[++index]);
        else if (value == "--allow-client-variable-add" && index + 1 < args.size())
            options.allowed_client_variable_adds.push_back(args[++index]);
        else if (value == "--replicate-entity" && index + 1 < args.size())
            options.replicated_entities.push_back(args[++index]);
        else if (value == "--replication-relevancy-radius" && index + 1 < args.size()) {
            try {
                options.replication_relevancy_radius = std::stod(args[++index]);
            } catch (const std::exception&) {
                options.option_error = "--replication-relevancy-radius requires a finite non-negative number.";
            }
        }
        else if (value == "--client-owned-entity" && index + 1 < args.size())
            options.client_owned_entities.push_back(args[++index]);
        else if (value == "--ui-scale" && index + 1 < args.size()) {
            try {
                const auto scale = std::stof(args[++index]);
                if (!std::isfinite(scale) || scale < 0.75F || scale > 2.0F)
                    options.option_error = "--ui-scale must be between 0.75 and 2.0.";
                else options.ui_scale = scale;
            } catch (const std::exception&) {
                options.option_error = "--ui-scale requires a number between 0.75 and 2.0.";
            }
        }
        else if (value == "--log" && index + 1 < args.size())
            options.log = tc::runtime::save_io_path(argument_path(args[++index]));
        else if (value == "--verify-save-roundtrip" && index + 1 < args.size())
            options.verify_save_roundtrip = tc::runtime::save_io_path(argument_path(args[++index]));
        else if (value == "--vehicle-trace" && index + 1 < args.size()) options.vehicle_trace = argument_path(args[++index]);
        else if (value == "--debug-snapshot" && index + 1 < args.size()) options.debug_snapshot = argument_path(args[++index]);
        else if (value == "--debug-paused-screenshot" && index + 1 < args.size()) options.debug_paused_screenshot = argument_path(args[++index]);
        else if (value == "--input-profile" && index + 1 < args.size()) options.input_profile = argument_path(args[++index]);
        else if (value == "--audio-profile" && index + 1 < args.size()) options.audio_profile = argument_path(args[++index]);
        else if (value == "--save-dir" && index + 1 < args.size()) options.save_dir = argument_path(args[++index]);
        else if (value == "--headless") options.headless = true;
        else if (value == "--input-replay" && index + 1 < args.size()) options.input_replay = argument_path(args[++index]);
        else if (value == "--scripted-input") options.scripted_input = true;
        else if (value == "--scripted-template-tasks") options.scripted_template_tasks = true;
        else if (value == "--scripted-ragdoll") options.scripted_ragdoll = true;
        else if (value == "--scripted-replicated-entity-lifecycle")
            options.scripted_replicated_entity_lifecycle = true;
        else if (value == "--scripted-dpi-change") options.scripted_dpi_change = true;
        else if (value == "--scripted-motion-demo") options.scripted_motion_demo = true;
        else if (value == "--scripted-animation-baseline") options.scripted_animation_baseline = true;
        else if (value == "--scripted-terrain-review") options.scripted_terrain_review = true;
        else if (value == "--scripted-reverse-into-canopy") options.scripted_reverse_into_canopy = true;
        else if (value == "--scripted-motion-soak") options.scripted_motion_soak = true;
        else if (value == "--scripted-debug-step") options.scripted_debug_step = true;
        else if (value == "--scripted-minimize-restore") options.scripted_minimize_restore = true;
        else if (value == "--scripted-gamepad-demo") options.scripted_gamepad_demo = true;
        else if (value == "--scripted-gamepad-ui") options.scripted_gamepad_ui = true;
        else if (value == "--scripted-gamepad-load-ui") options.scripted_gamepad_load_ui = true;
        else if (value == "--scripted-gamepad-disconnect-ui") options.scripted_gamepad_disconnect_ui = true;
        else if (value == "--scripted-gamepad-disconnect-rebind") options.scripted_gamepad_disconnect_rebind = true;
        else if (value == "--scripted-gamepad-switch-ui") options.scripted_gamepad_switch_ui = true;
        else if (value == "--scripted-keyboard-ui") options.scripted_keyboard_ui = true;
        else if (value == "--scripted-focus-loss-rebind") options.scripted_focus_loss_rebind = true;
        else if (value == "--scripted-rebind-ui") options.scripted_rebind_ui = true;
        else if (value == "--scripted-profile-check") options.scripted_profile_check = true;
        else if (value == "--scripted-audio-mute-ui") options.scripted_audio_mute_ui = true;
        else if (value == "--scripted-audio-mute-once") {
            options.scripted_audio_mute_ui = true;
            options.scripted_audio_mute_once = true;
        }
        else if (value == "--scripted-audio-profile-check") options.scripted_audio_profile_check = true;
        else if (value == "--scripted-audio-restart") options.scripted_audio_restart = true;
        else if (value == "--scripted-save-load") options.scripted_save_load = true;
        else if (value == "--scripted-load-only") options.scripted_load_only = true;
        else if (value == "--scripted-load-then-save") options.scripted_load_then_save = true;
        else if (value == "--scripted-rebind-action" && index + 1 < args.size()) {
            options.scripted_rebind_action = args[++index];
            if (options.scripted_rebind_action != "jump" && options.scripted_rebind_action != "crouch" &&
                options.scripted_rebind_action != "crawl")
                options.option_error = "--scripted-rebind-action must be jump, crouch, or crawl.";
        }
        else if (value == "--pie") options.pie = true;
        else if (value == "--trace-graph") options.trace_graph = true;
        else if (value == "--help" || value == "-h") options.show_help = true;
        else if (value == "--renderer" && index + 1 < args.size()) {
            const auto renderer_name = args[++index];
            if (!parse_renderer(renderer_name, options.renderer)) {
                options.option_error = "Unsupported renderer '" + renderer_name +
                    "'. Choose automatic, d3d11, d3d12, vulkan, metal, or null.";
            }
        }
        else if (value == "--renderer") options.option_error = "--renderer requires a backend name.";
        else if (value == "--renderer-capabilities") options.renderer_capabilities = true;
        else if (value == "--require-renderer") options.require_renderer = true;
        else if (value == "--benchmark-unsynced") options.benchmark_unsynced = true;
        else if (value == "--cpu-skinning-diagnostic") options.cpu_skinning_diagnostic = true;
        else if (options.scene.empty() && !value.starts_with("--")) options.scene = argument_path(value);
        else if (value.starts_with("--")) options.option_error = "Unknown option '" + value + "'.";
    }
    if(!options.preview_stream.empty() &&
       (!options.preview_frame.empty()||options.window_width!=1280||options.window_height!=720))
        options.option_error="The live preview requires a 1280 x 720 target and no screenshot output.";
    if ((!options.preview_frame.empty()||!options.preview_stream.empty()) &&
        (options.scene.empty() || options.pie || options.headless || options.renderer_capabilities ||
         !options.screenshot.empty() || options.capture_every || options.frames || options.soak_seconds))
        options.option_error = "Use --preview-frame <output.bmp> with --scene and no other run mode.";
    if (options.mesh_contacts && (options.capture_every <= 0 || options.log.empty()))
        options.option_error = "Mesh contact profiling requires --capture-every and --log.";
    if (options.capture_every > 0 && (options.capture_directory.empty() ||
        (options.headless && options.input_replay.empty())))
        options.option_error = "Frame capture requires --capture-dir and a windowed player or input replay.";
#if !defined(_WIN32)
    if (options.headless && options.capture_every > 0)
        options.option_error = "Offscreen rendered replays require the Windows player.";
#endif
    if (options.benchmark_unsynced && (options.frames <= 0 || options.headless))
        options.option_error = "--benchmark-unsynced requires a finite windowed --frames run.";
    if (options.cpu_skinning_diagnostic && (options.frames <= 0 || options.headless))
        options.option_error = "--cpu-skinning-diagnostic requires a finite windowed --frames run.";
    if (!options.input_replay.empty() && (!options.headless || options.soak_seconds > 0.0 || options.frames > 0))
        options.option_error = "--input-replay requires --headless and defines its own frame count.";
    if (options.scripted_audio_restart && (options.frames < 3 || options.headless || options.log.empty()))
        options.option_error = "--scripted-audio-restart requires a windowed --frames run of at least 3 frames and --log.";
    if (options.scripted_dpi_change && (!options.scripted_input || options.headless || options.frames < 8))
        options.option_error = "--scripted-dpi-change requires a windowed --scripted-input run of at least 8 frames.";
    if (options.scripted_template_tasks &&
        (options.headless || (options.frames < 80 && options.soak_seconds <= 0.0)))
        options.option_error = "--scripted-template-tasks requires a windowed run of at least 80 frames or a timed soak.";
    if (options.scripted_ragdoll && options.frames < 150)
        options.option_error = "--scripted-ragdoll requires a run of at least 150 frames.";
    if (options.scripted_replicated_entity_lifecycle &&
        (options.frames < 120 || options.replicated_entities.empty()))
        options.option_error =
            "--scripted-replicated-entity-lifecycle requires at least 120 frames and --replicate-entity.";
    if (options.scripted_load_then_save && (options.headless || options.frames < 8))
        options.option_error = "--scripted-load-then-save requires a windowed run of at least 8 frames.";
    if (options.scripted_keyboard_ui && (options.headless || options.frames < 8))
        options.option_error = "--scripted-keyboard-ui requires a windowed run of at least 8 frames.";
    if (options.scripted_focus_loss_rebind && (options.headless || options.frames < 10))
        options.option_error = "--scripted-focus-loss-rebind requires a windowed run of at least 10 frames.";
    if (options.scripted_minimize_restore && (options.headless || options.frames < 8))
        options.option_error = "--scripted-minimize-restore requires a windowed run of at least 8 frames.";
    if ((options.root_motion_server_target_port < 0 || options.root_motion_server_target_port > 65535) ||
        (options.root_motion_client_port < 0 || options.root_motion_client_port > 65535))
        options.option_error = "Root-motion network ports must be between 1 and 65535.";
    if (options.root_motion_server_clients.size() > 16U || std::any_of(
        options.root_motion_server_clients.begin(), options.root_motion_server_clients.end(),
        [](const auto& client) { return client.port <= 0 || client.port > 65535 ||
            client.address.empty() || client.address.size() > 45U ||
            client.owner.empty() || client.owner.size() > 64U; }))
        options.option_error =
            "Server client bindings support at most 16 valid ADDRESS PORT ENTITY endpoints.";
    if (options.root_motion_bind_address.empty() || options.root_motion_bind_address.size() > 45U)
        options.option_error = "--root-motion-bind-address requires a numeric IPv4 address.";
    if (!std::isfinite(options.network_minimum_delivery_ratio) ||
        options.network_minimum_delivery_ratio < 0.1 ||
        options.network_minimum_delivery_ratio > 1.0)
        options.option_error = "--network-minimum-delivery-ratio must be between 0.1 and 1.0.";
    if (options.network_travel_frame >= 0 && options.network_travel_scene.empty())
        options.option_error = "--network-travel-frame requires --network-travel-scene.";
    if (!options.network_travel_scene.empty() &&
        options.root_motion_server_target_port == 0 && options.root_motion_client_port == 0)
        options.option_error = "--network-travel-scene requires a multiplayer server or client.";
    const bool non_loopback_network =
        (options.root_motion_client_port > 0 && options.root_motion_bind_address != "127.0.0.1") ||
        std::any_of(
            options.root_motion_server_clients.begin(), options.root_motion_server_clients.end(),
            [](const auto& client) { return client.address != "127.0.0.1"; });
    if (non_loopback_network && options.network_session_token_file.empty())
        options.option_error =
            "Non-loopback multiplayer requires --network-session-token-file.";
    std::sort(
        options.root_motion_server_clients.begin(), options.root_motion_server_clients.end(),
        [](const auto& left, const auto& right) {
            return left.address < right.address ||
                (left.address == right.address && left.port < right.port);
        });
    if (std::adjacent_find(
            options.root_motion_server_clients.begin(), options.root_motion_server_clients.end(),
            [](const auto& left, const auto& right) {
                return left.address == right.address && left.port == right.port;
            }) !=
        options.root_motion_server_clients.end())
        options.option_error = "Server client endpoint address and port pairs must be unique.";
    if (options.root_motion_server_target_port > 0 && options.root_motion_client_port > 0)
        options.option_error = "A packaged player process must be either a root-motion server or client.";
    if ((options.root_motion_server_target_port > 0 || options.root_motion_client_port > 0) && !options.headless)
        options.option_error = "Root-motion multiplayer qualification currently requires --headless.";
    if (options.replicated_variables.size() > 16U || std::any_of(
        options.replicated_variables.begin(), options.replicated_variables.end(),
        [](const std::string& name) { return name.empty() || name.size() > 64U; }))
        options.option_error = "Replication supports at most 16 non-empty variable names of 64 characters each.";
    std::sort(options.replicated_variables.begin(), options.replicated_variables.end());
    options.replicated_variables.erase(
        std::unique(options.replicated_variables.begin(), options.replicated_variables.end()),
        options.replicated_variables.end());
    if (options.allowed_client_variable_adds.size() > 16U || std::any_of(
        options.allowed_client_variable_adds.begin(), options.allowed_client_variable_adds.end(),
        [](const std::string& name) { return name.empty() || name.size() > 64U; }))
        options.option_error = "Client RPC allow-lists support at most 16 variable names of 64 characters each.";
    std::sort(options.allowed_client_variable_adds.begin(), options.allowed_client_variable_adds.end());
    options.allowed_client_variable_adds.erase(
        std::unique(options.allowed_client_variable_adds.begin(), options.allowed_client_variable_adds.end()),
        options.allowed_client_variable_adds.end());
    if (!std::includes(
        options.replicated_variables.begin(), options.replicated_variables.end(),
        options.allowed_client_variable_adds.begin(), options.allowed_client_variable_adds.end()))
        options.option_error = "Client variable-add RPC targets must also be replicated variables.";
    if (options.replicated_entities.size() > 16U || std::any_of(
        options.replicated_entities.begin(), options.replicated_entities.end(),
        [](const std::string& name) { return name.empty() || name.size() > 64U; }))
        options.option_error = "Entity replication supports at most 16 non-empty names of 64 characters each.";
    std::sort(options.replicated_entities.begin(), options.replicated_entities.end());
    options.replicated_entities.erase(
        std::unique(options.replicated_entities.begin(), options.replicated_entities.end()),
        options.replicated_entities.end());
    if (!std::isfinite(options.replication_relevancy_radius) ||
        options.replication_relevancy_radius < 0.0 || options.replication_relevancy_radius > 1000000.0)
        options.option_error = "--replication-relevancy-radius must be between zero and 1000000.";
    if (options.client_owned_entities.size() > 16U || std::any_of(
        options.client_owned_entities.begin(), options.client_owned_entities.end(),
        [](const std::string& name) { return name.empty() || name.size() > 64U; }))
        options.option_error = "Connection ownership supports at most 16 non-empty entity names.";
    std::sort(options.client_owned_entities.begin(), options.client_owned_entities.end());
    options.client_owned_entities.erase(
        std::unique(options.client_owned_entities.begin(), options.client_owned_entities.end()),
        options.client_owned_entities.end());
    if (!options.allowed_client_variable_adds.empty() && options.client_owned_entities.empty())
        options.option_error = "Client RPC allow-lists require at least one --client-owned-entity.";
    return options;
}

void print_usage() {
    std::cout
        << "TC Player\n"
        << "Usage: tc_player --scene <file.tcruntime> [options]\n\n"
        << "  --headless                     Run without a window.\n"
#if defined(_WIN32)
        << "  --preview-stream <mapping>     Serve the live Garden viewport using shared memory and stdin.\n"
        << "  --preview-frame <output.bmp>   Render the game camera without HUD, input, sound or a visible window.\n"
#endif
        << "  --input-replay <path>          Headless rows: frames x y jump interact [actions...] [aim_x=N aim_y=N].\n"
        << "  --frames <count>               Stop after a fixed number of frames.\n"
        << "  --soak-seconds <seconds>       Stop a windowed stability run after real elapsed time.\n"
        << "  --log <path>                   Write frame profiles and diagnostics.\n"
        << "  --window-width/--window-height Set window size for responsive UI checks.\n"
        << "  --borderless                   Use an exact-client-size borderless window.\n"
        << "  --ui-scale <0.75..2.0>       Scale HUD controls, text, and hit targets.\n"
        << "  --verify-save-roundtrip <path> Save and reload headless Player state.\n"
        << "  --save-dir <path>              Override the user save-game directory.\n"
        << "  --scripted-save-load           Exercise F5 save and F6 load in the window.\n"
        << "  --scripted-load-only           Exercise F6 load in a fresh player process.\n"
        << "  --vehicle-trace <path>        Stream chassis, wheel and mesh measurements per headless tick.\n"
        << "  --debug-snapshot <path>       Write an F9 world-inspection JSON snapshot.\n"
        << "  --debug-paused-screenshot <path> Capture the paused in-app inspector.\n"
        << "  --scripted-input               Drive the windowed Player for acceptance testing.\n"
        << "  --scripted-template-tasks      Exercise every authored template action binding.\n"
        << "  --scripted-ragdoll            Exercise ragdoll entry, recovery warp, get-up, and handoff.\n"
        << "  --scripted-dpi-change          Simulate a DPI change during scripted input.\n"
        << "  --scripted-load-then-save      Load an existing save, then save the restored state.\n"
        << "  --scripted-animation-baseline  Exercise all default locomotion directions and jump phases.\n"
        << "  --mesh-contacts              Include skinned vertex distances to floor and box tops in --log on captures.\n"
        << "  --capture-every N --capture-dir <path> Capture gameplay BMPs, including Windows headless input replays.\n"
        << "  --scripted-motion-demo         Exercise traversal, jump, and extended reverse travel.\n"
        << "  --scripted-reverse-into-canopy Probe reverse collision after the motion demo.\n"
        << "  --scripted-motion-soak         Repeat bounded movement and stance actions after the motion demo.\n"
        << "  --scripted-gamepad-demo        Exercise the same path through simulated Xbox controls.\n"
        << "  --scripted-gamepad-ui          Exercise runtime UI focus with simulated Xbox controls.\n"
        << "  --scripted-gamepad-load-ui     Exercise runtime Load button with simulated Xbox controls.\n"
        << "  --scripted-gamepad-disconnect-ui Exercise keyboard fallback after gamepad UI disconnect.\n"
        << "  --scripted-gamepad-disconnect-rebind Exercise pending rebind cancellation on disconnect.\n"
        << "  --scripted-gamepad-switch-ui   Exercise UI ownership handoff between simulated pads.\n"
        << "  --scripted-keyboard-ui         Exercise Tab/Enter/Escape UI navigation.\n"
        << "  --scripted-focus-loss-rebind   Verify focus loss cancels pending UI rebinding.\n"
        << "  --scripted-debug-step        Exercise pause, snapshot, single-step, and resume.\n"
        << "  --scripted-minimize-restore Exercise suspended simulation and renderer recovery.\n"
        << "  F9 snapshot, F10 pause/resume, F11 single-step while paused.\n"
        << "  PC controls: WASD walk, Shift run/sprint, Space jump, C crouch, V prone, F melee.\n"
        << "  Drag the world with left, middle, or right mouse to orbit the follow camera.\n"
        << "  Tab/Shift+Tab focus UI, Enter activate, Esc dismiss or exit, F5 save, F6 load.\n"
        << "  --break-frame <n>            Pause before simulation frame n+1 for inspection.\n"
        << "  --break-player-x <n>         Pause when Player reaches x >= n.\n"
        << "  --scripted-rebind-ui           Exercise in-game Jump rebinding with simulated input.\n"
        << "  --input-profile <path>         Override the per-user gamepad binding profile.\n"
        << "  --scripted-profile-check       Verify a saved binding with simulated input.\n"
        << "  --scripted-audio-restart       Exercise output restart after the first audio event.\n"
        << "  --renderer <backend>           automatic, d3d11, d3d12, vulkan, metal, or null.\n"
        << "  --renderer-capabilities        Print selected backend capabilities as JSON.\n"
        << "  --require-renderer             Fail instead of using the software fallback.\n"
        << "  --benchmark-unsynced          Fixed-frame GPU-work probe; disables vsync, not a gameplay pacing test.\n"
        << "  --cpu-skinning-diagnostic      Force CPU skin fallback for graphical correctness testing.\n"
        << "  --root-motion-server-target-port N Send authoritative Player roots over UDP.\n"
        << "  --root-motion-server-client N ENTITY  Add a client endpoint with connection-owned entity.\n"
        << "  --root-motion-server-client-endpoint IP N ENTITY  Add a remote IPv4 client endpoint.\n"
        << "  --root-motion-bind-address IP Bind a client receiver; use 0.0.0.0 for LAN clients.\n"
        << "  --network-session-token-file PATH Authenticate multiplayer datagrams with HMAC-SHA256.\n"
        << "  --root-motion-client-port N   Receive, reconcile, and replay packaged Player roots.\n"
        << "  --network-frame-pacing-ms N   Pace multiplayer qualification frames.\n"
        << "  --network-minimum-delivery-ratio N  Required fresh snapshot ratio (0.1 through 1.0).\n"
        << "  --network-travel-scene PATH  Packaged destination scene for authoritative session travel.\n"
        << "  --network-travel-frame N     Server frame that initiates session travel.\n"
        << "  --replicate-variable NAME     Replicate a named numeric world variable; repeat up to 16.\n"
        << "  --allow-client-variable-add NAME  Allow bounded authoritative add RPCs for a replicated variable.\n"
        << "  --replicate-entity NAME       Replicate authoritative entity lifetime and transform; repeat up to 16.\n"
        << "  --scripted-replicated-entity-lifecycle  Qualify authoritative spawn, motion, and destroy.\n"
        << "  --replication-relevancy-radius N  Cull replicated entities outside the player-centered radius.\n"
        << "  --client-owned-entity NAME    Bind an entity to this connection for client RPC authority.\n"
        << "  --help                         Show this help.\n";
}

#if defined(TC_UDP_NETWORK_SUPPORTED)
#if defined(_WIN32)
using TcSocket = SOCKET;
using TcSocketLength = int;
constexpr TcSocket tc_invalid_socket = INVALID_SOCKET;
constexpr int tc_socket_error = SOCKET_ERROR;

bool start_socket_runtime() {
    WSADATA data{};
    return WSAStartup(MAKEWORD(2, 2), &data) == 0;
}

void stop_socket_runtime() { WSACleanup(); }
void close_socket(TcSocket socket) { closesocket(socket); }
bool set_socket_nonblocking(TcSocket socket) {
    u_long enabled = 1;
    return ioctlsocket(socket, FIONBIO, &enabled) == 0;
}
bool socket_would_block() { return WSAGetLastError() == WSAEWOULDBLOCK; }
#else
using TcSocket = int;
using TcSocketLength = socklen_t;
constexpr TcSocket tc_invalid_socket = -1;
constexpr int tc_socket_error = -1;

bool start_socket_runtime() { return true; }
void stop_socket_runtime() {}
void close_socket(TcSocket socket) { close(socket); }
bool set_socket_nonblocking(TcSocket socket) {
    const int flags = fcntl(socket, F_GETFL, 0);
    return flags >= 0 && fcntl(socket, F_SETFL, flags | O_NONBLOCK) == 0;
}
bool socket_would_block() { return errno == EWOULDBLOCK || errno == EAGAIN; }
#endif

struct RootMotionNetworkProbe {
    static constexpr std::size_t max_datagram = 4095U;
    bool snapshot_failed{false};
    bool trace_snapshots{false};
    TcSocket socket{tc_invalid_socket};
    bool socket_runtime_started{false};
    sockaddr_in target{};
    std::vector<sockaddr_in> server_targets;
    std::unordered_map<std::string,std::string> server_connection_owners;
    sockaddr_in peer{};
    bool peer_known{false};
    bool server{false};
    int packets{0};
    int corrections{0};
    int latest_frame{-1};
    double worst_error{0.0};
    int latest_ragdoll_phase{-1};
    int ragdoll_phase_changes{0};
    int replicated_values{0};
    int variable_corrections{0};
    int rpc_datagrams_sent{0};
    int rpc_retries_sent{0};
    int rpc_acknowledgements{0};
    int rpc_requests_received{0};
    int rpc_requests_accepted{0};
    int rpc_duplicates_rejected{0};
    int rpc_unauthorized_rejected{0};
    int rpc_unowned_rejected{0};
    int rpc_invalid_rejected{0};
    int rpc_reconnects_accepted{0};
    int authentication_rejected{0};
    int replicated_entity_spawns{0};
    int replicated_entity_despawns{0};
    int replicated_entity_authoritative_despawns{0};
    int replicated_entity_relevancy_despawns{0};
    int replicated_entity_transforms{0};
    int travel_generation{0};
    int pending_travel_generation{0};
    int applied_travel_generation{0};
    int travel_events{0};
    std::string pending_travel_scene_id;
    std::unordered_set<std::string> accepted_rpc_sequences;
    std::unordered_map<std::string, std::string> active_rpc_epochs;
    std::unordered_set<std::string> retired_rpc_epochs;
    std::unordered_map<std::string, int> replicated_entity_states;
    std::string session_token;
    std::string client_rpc_epoch;
    struct PendingRpc {
        std::uint64_t sequence{0U};
        std::string owner;
        std::string variable;
        double amount{0.0};
        int last_sent_frame{-1000000};
        int attempts{0};
        bool acknowledged{false};
    };
    std::vector<PendingRpc> pending_rpcs;
    bool scripted_rpc_initialized{false};

    static std::string endpoint_key(const sockaddr_in& endpoint) {
        std::array<char, INET_ADDRSTRLEN> address{};
        if (inet_ntop(AF_INET, &endpoint.sin_addr, address.data(),
                      static_cast<TcSocketLength>(address.size())) == nullptr)
            return {};
        return std::string(address.data()) + ":" +
            std::to_string(static_cast<int>(ntohs(endpoint.sin_port)));
    }

    static std::optional<std::array<unsigned char, 32>> hmac_sha256(
        std::string_view key, std::string_view payload) {
        return tc::runtime::hmac_sha256(key, payload);
    }

    static std::string digest_hex(const std::array<unsigned char, 32>& digest) {
        return tc::runtime::digest_hex(digest);
    }

    static std::optional<std::string> random_epoch() {
        std::array<unsigned char, 16> bytes{};
        if (!tc::runtime::secure_random_bytes(bytes))
            return std::nullopt;
        constexpr char digits[] = "0123456789abcdef";
        std::string value(bytes.size() * 2U, '0');
        for (std::size_t index = 0U; index < bytes.size(); ++index) {
            value[index * 2U] = digits[bytes[index] >> 4U];
            value[index * 2U + 1U] = digits[bytes[index] & 0x0fU];
        }
        return value;
    }

    std::string authenticated_payload(const std::string& payload) const {
        if (session_token.empty()) return payload;
        const auto digest = hmac_sha256(session_token, payload);
        if (!digest.has_value()) return {};
        return "TCAUTH1 " + digest_hex(*digest) + " " + payload;
    }

    bool unwrap_authenticated(std::string_view datagram, std::string& payload) {
        if (session_token.empty()) {
            if (datagram.starts_with("TCAUTH1 ")) {
                ++authentication_rejected;
                return false;
            }
            payload.assign(datagram);
            return true;
        }
        constexpr std::string_view prefix = "TCAUTH1 ";
        if (!datagram.starts_with(prefix) || datagram.size() <= prefix.size() + 65U) {
            ++authentication_rejected;
            return false;
        }
        const auto supplied = datagram.substr(prefix.size(), 64U);
        if (datagram[prefix.size() + 64U] != ' ') {
            ++authentication_rejected;
            return false;
        }
        payload.assign(datagram.substr(prefix.size() + 65U));
        const auto digest = hmac_sha256(session_token, payload);
        if (!digest.has_value()) {
            ++authentication_rejected;
            return false;
        }
        const auto expected = digest_hex(*digest);
        unsigned char mismatch = 0U;
        for (std::size_t index = 0U; index < expected.size(); ++index)
            mismatch |= static_cast<unsigned char>(expected[index] ^ supplied[index]);
        if (mismatch != 0U) {
            ++authentication_rejected;
            payload.clear();
            return false;
        }
        return true;
    }

    static std::uint64_t replicated_state_hash(
        const tc::runtime::World& world, const std::vector<std::string>& variable_names,
        const std::vector<std::string>& entity_names) {
        std::uint64_t hash = 1469598103934665603ULL;
        const auto mix = [&hash](std::uint8_t value) {
            hash ^= value;
            hash *= 1099511628211ULL;
        };
        for (const auto& name : variable_names) {
            for (const unsigned char character : name) mix(character);
            mix(0U);
            const auto found = world.variables.find(name);
            const double value = found == world.variables.end() ? 0.0 : found->second;
            const auto bits = std::bit_cast<std::uint64_t>(value);
            for (unsigned int shift = 0U; shift < 64U; shift += 8U)
                mix(static_cast<std::uint8_t>((bits >> shift) & 0xffU));
        }
        const auto mix_double = [&mix](double value) {
            const auto bits = std::bit_cast<std::uint64_t>(value);
            for (unsigned int shift = 0U; shift < 64U; shift += 8U)
                mix(static_cast<std::uint8_t>((bits >> shift) & 0xffU));
        };
        for (const auto& name : entity_names) {
            for (const unsigned char character : name) mix(character);
            mix(0U);
            const auto entity = world.find_entity(name);
            const bool alive = entity != 0U && world.transforms.contains(entity);
            mix(alive ? 1U : 0U);
            if (!alive) continue;
            const auto& transform = world.transforms.at(entity);
            for (const double value : {
                     transform.position.x, transform.position.y, transform.position.z,
                     static_cast<double>(transform.rotation.x), static_cast<double>(transform.rotation.y),
                     static_cast<double>(transform.rotation.z), static_cast<double>(transform.scale.x),
                     static_cast<double>(transform.scale.y), static_cast<double>(transform.scale.z)})
                mix_double(value);
        }
        if (!world.fractures.pieces.empty()) {
            std::ostringstream snapshot;
            if (!tc::runtime::fracture::write_snapshot(world, snapshot)) return 0U;
            for (const unsigned char byte : snapshot.str()) mix(byte);
        }
        return hash;
    }

    bool configure_fractures(tc::runtime::World& world, const Options& options) {
        if (world.fractures.pieces.empty() || socket == tc_invalid_socket) return true;
        // The fracture stream owns its bindings and state. Relevancy despawns,
        // scalar RPCs and scripted test mutations must never overwrite them.
        if (session_token.empty() || !world.find_entity("Player") || !options.network_travel_scene.empty())
            return false;
        for (const auto& name : options.replicated_variables)
            if (name.starts_with("fracture:")) return false;
        for (const auto& [id, piece] : world.fractures.pieces) {
            const auto name = world.name(id);
            if (name == "Player" ||
                std::find(options.replicated_entities.begin(), options.replicated_entities.end(), name) !=
                    options.replicated_entities.end()) return false;
        }
        std::ostringstream initial;
        if (!tc::runtime::fracture::write_snapshot(world, initial)) return false;
        world.fractures.remote_authority = !server;
        trace_snapshots = options.trace_graph;
        return true;
    }

    void trace_fractures(const tc::runtime::World& world, int frame) const {
        if (!trace_snapshots || world.fractures.pieces.empty()) return;
        std::size_t released = 0, moving = 0;
        for (const auto& [id, piece] : world.fractures.pieces) {
            if (!piece.released) continue;
            ++released;
            const auto& v = world.rigid_bodies.at(id).velocity;
            if (std::hypot(v.x, v.y, v.z) > 1.e-4) ++moving;
        }
        std::cout << "TC_FRACTURE_STATE frame=" << frame << " released=" << released << " moving=" << moving
                  << " hash=" << replicated_state_hash(world, {}, {}) << '\n';
    }

    bool initialize(const Options& options, std::string& error) {
        server = options.root_motion_server_target_port > 0;
        const int port = server ? options.root_motion_server_target_port : options.root_motion_client_port;
        if (port <= 0) return true;
        if (!options.network_session_token_file.empty()) {
            std::ifstream stream(options.network_session_token_file, std::ios::binary);
            if (!stream) {
                error = "Could not read the multiplayer session token file.";
                return false;
            }
            session_token.assign(
                std::istreambuf_iterator<char>(stream), std::istreambuf_iterator<char>());
            while (!session_token.empty() && std::isspace(
                       static_cast<unsigned char>(session_token.back())))
                session_token.pop_back();
            if (session_token.size() < 16U || session_token.size() > 256U) {
                error = "Multiplayer session tokens must contain 16 to 256 bytes.";
                return false;
            }
        }
        if (!start_socket_runtime()) {
            error = "Could not initialize the root-motion socket runtime.";
            return false;
        }
        socket_runtime_started = true;
        socket = ::socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
        if (socket == tc_invalid_socket) {
            error = "Could not create root-motion UDP socket.";
            return false;
        }
        if (!set_socket_nonblocking(socket)) {
            error = "Could not make the root-motion UDP socket nonblocking.";
            return false;
        }
        target.sin_family = AF_INET;
        target.sin_port = htons(static_cast<std::uint16_t>(port));
        const std::string target_address = server ? "127.0.0.1" : options.root_motion_bind_address;
        if (inet_pton(AF_INET, target_address.c_str(), &target.sin_addr) != 1) {
            error = "Root-motion bind address must be a numeric IPv4 address.";
            return false;
        }
        if (server) {
            if (options.root_motion_server_clients.empty()) {
                server_targets.push_back(target);
            } else {
                for (const auto& client : options.root_motion_server_clients) {
                    sockaddr_in endpoint{};
                    endpoint.sin_family = AF_INET;
                    endpoint.sin_port = htons(static_cast<std::uint16_t>(client.port));
                    if (inet_pton(AF_INET, client.address.c_str(), &endpoint.sin_addr) != 1) {
                        error = "Root-motion client endpoints must use numeric IPv4 addresses.";
                        return false;
                    }
                    server_targets.push_back(endpoint);
                    server_connection_owners.emplace(endpoint_key(endpoint), client.owner);
                }
            }
        }
        if (!server && ::bind(socket, reinterpret_cast<const sockaddr*>(&target), sizeof(target)) == tc_socket_error) {
            error = "Could not bind root-motion UDP client port.";
            return false;
        }
        if (!server) {
            const auto epoch = random_epoch();
            if (!epoch.has_value()) {
                error = "Could not create a secure multiplayer client epoch.";
                return false;
            }
            client_rpc_epoch = *epoch;
        }
        return true;
    }

    void send_authoritative(int frame, const tc::runtime::Transform& transform,
                            const tc::runtime::World& world,
                            const std::vector<std::string>& variable_names,
                            const std::vector<std::string>& entity_names,
                            double relevancy_radius,
                            const tc::runtime::RagdollDiagnostic* ragdoll = nullptr) {
        if (!server || socket == tc_invalid_socket) return;
        const int phase = ragdoll == nullptr ? -1 : static_cast<int>(ragdoll->phase);
        if (phase != latest_ragdoll_phase) {
            latest_ragdoll_phase = phase;
            ++ragdoll_phase_changes;
        }
        std::ostringstream payload;
        payload << std::setprecision(17) << "TCRN5 " << travel_generation << ' '
                << std::quoted(world.scene_id) << ' ' << frame << ' '
                << transform.position.x << ' ' << transform.position.y << ' ' << transform.position.z
                << ' ' << phase << ' ' << variable_names.size();
        for (const auto& name : variable_names) {
            const auto found = world.variables.find(name);
            payload << ' ' << std::quoted(name) << ' '
                    << (found == world.variables.end() ? 0.0 : found->second);
        }
        payload << ' ' << entity_names.size();
        for (const auto& name : entity_names) {
            const auto entity = world.find_entity(name);
            const bool exists = entity != 0U && world.transforms.contains(entity);
            bool relevant = exists;
            if (relevant && relevancy_radius > 0.0) {
                const auto& entity_position = world.transforms.at(entity).position;
                relevant = std::hypot(
                    entity_position.x - transform.position.x,
                    entity_position.z - transform.position.z) <= relevancy_radius;
            }
            const int state = !exists ? 0 : relevant ? 1 : 2;
            payload << ' ' << std::quoted(name) << ' ' << state;
            if (!relevant) continue;
            const auto& entity_transform = world.transforms.at(entity);
            payload << ' ' << entity_transform.position.x << ' ' << entity_transform.position.y << ' '
                    << entity_transform.position.z << ' ' << entity_transform.rotation.x << ' '
                    << entity_transform.rotation.y << ' ' << entity_transform.rotation.z << ' '
                    << entity_transform.scale.x << ' ' << entity_transform.scale.y << ' '
                    << entity_transform.scale.z;
        }
        if (!tc::runtime::fracture::write_snapshot(world, payload)) {
            snapshot_failed = true;
            return;
        }
        const auto text = authenticated_payload(payload.str());
        if (text.empty() || text.size() > max_datagram) {
            snapshot_failed = true;
            return;
        }
        trace_fractures(world, frame);
        for (const auto& endpoint : server_targets) {
            if (sendto(socket, text.data(), static_cast<int>(text.size()), 0,
                       reinterpret_cast<const sockaddr*>(&endpoint), sizeof(endpoint)) != tc_socket_error)
                ++packets;
        }
    }

    void reconcile(tc::runtime::Transform& transform, tc::runtime::World& world,
                   const std::vector<std::string>& variable_names,
                   const std::vector<std::string>& entity_names) {
        if (server || socket == tc_invalid_socket) return;
        std::array<char, max_datagram + 2> buffer{};
        while (true) {
            sockaddr_in source{};
            TcSocketLength source_length = sizeof(source);
            const int received = recvfrom(
                socket, buffer.data(), static_cast<int>(buffer.size() - 1), 0,
                reinterpret_cast<sockaddr*>(&source), &source_length);
            if (received == tc_socket_error) {
                if (socket_would_block()) break;
                break;
            }
            if (static_cast<std::size_t>(received) > max_datagram) continue;
            buffer[static_cast<std::size_t>(received)] = '\0';
            std::string authenticated;
            if (!unwrap_authenticated(
                    std::string_view(buffer.data(), static_cast<std::size_t>(received)),
                    authenticated))
                continue;
            {
                std::istringstream acknowledgement(authenticated);
                std::string acknowledgement_schema;
                std::string acknowledgement_epoch;
                std::uint64_t acknowledgement_sequence = 0U;
                if ((acknowledgement >> acknowledgement_schema) &&
                    acknowledgement_schema == "TCRPCA1") {
                    if ((acknowledgement >> acknowledgement_epoch >> acknowledgement_sequence) &&
                        acknowledgement_epoch == client_rpc_epoch) {
                        for (auto& pending : pending_rpcs) {
                            if (pending.sequence == acknowledgement_sequence && !pending.acknowledged) {
                                pending.acknowledged = true;
                                ++rpc_acknowledgements;
                                break;
                            }
                        }
                    }
                    continue;
                }
            }
            std::istringstream packet(authenticated);
            std::string schema;
            int received_travel_generation = 0;
            std::string received_scene_id;
            int frame = -1;
            double x = 0.0, y = 0.0, z = 0.0;
            int ragdoll_phase = -1;
            std::size_t variable_count = 0U;
            if (!(packet >> schema >> received_travel_generation >> std::quoted(received_scene_id) >>
                  frame >> x >> y >> z >> ragdoll_phase >> variable_count) ||
                schema != "TCRN5" || received_travel_generation < applied_travel_generation ||
                frame <= latest_frame || variable_count > 16U ||
                !std::isfinite(x) || !std::isfinite(y) || !std::isfinite(z)) continue;
            if (received_travel_generation > applied_travel_generation) {
                if (!world.fractures.pieces.empty()) continue;
                pending_travel_generation = received_travel_generation;
                pending_travel_scene_id = received_scene_id;
                continue;
            }
            if (received_scene_id != world.scene_id) continue;
            std::vector<std::pair<std::string, double>> received_variables;
            received_variables.reserve(variable_count);
            if (variable_count != variable_names.size()) continue;
            bool variables_valid = true;
            for (std::size_t index = 0U; index < variable_count; ++index) {
                std::string name;
                double value = 0.0;
                if (!(packet >> std::quoted(name) >> value) || !std::isfinite(value) ||
                    name != variable_names[index]) {
                    variables_valid = false;
                    break;
                }
                received_variables.emplace_back(std::move(name), value);
            }
            if (!variables_valid || received_variables.size() != variable_count) continue;
            struct EntitySnapshot {
                std::string name;
                int state{0};
                tc::runtime::Transform transform{};
            };
            std::size_t entity_count = 0U;
            if (!(packet >> entity_count) || entity_count != entity_names.size() || entity_count > 16U)
                continue;
            std::vector<EntitySnapshot> received_entities;
            received_entities.reserve(entity_count);
            bool entities_valid = true;
            for (std::size_t index = 0U; index < entity_count; ++index) {
                EntitySnapshot snapshot;
                if (!(packet >> std::quoted(snapshot.name) >> snapshot.state) ||
                    snapshot.name != entity_names[index] ||
                    snapshot.state < 0 || snapshot.state > 2) {
                    entities_valid = false;
                    break;
                }
                if (snapshot.state == 1) {
                    double rotation_x = 0.0, rotation_y = 0.0, rotation_z = 0.0;
                    double scale_x = 1.0, scale_y = 1.0, scale_z = 1.0;
                    if (!(packet >> snapshot.transform.position.x >> snapshot.transform.position.y >>
                          snapshot.transform.position.z >> rotation_x >> rotation_y >> rotation_z >>
                          scale_x >> scale_y >> scale_z) ||
                        !std::isfinite(snapshot.transform.position.x) ||
                        !std::isfinite(snapshot.transform.position.y) ||
                        !std::isfinite(snapshot.transform.position.z) || !std::isfinite(rotation_x) ||
                        !std::isfinite(rotation_y) || !std::isfinite(rotation_z) ||
                        !std::isfinite(scale_x) || !std::isfinite(scale_y) || !std::isfinite(scale_z) ||
                        std::abs(scale_x) > 10000.0 || std::abs(scale_y) > 10000.0 ||
                        std::abs(scale_z) > 10000.0) {
                        entities_valid = false;
                        break;
                    }
                    snapshot.transform.rotation = {
                        static_cast<float>(rotation_x), static_cast<float>(rotation_y),
                        static_cast<float>(rotation_z)};
                    snapshot.transform.scale = {
                        static_cast<float>(scale_x), static_cast<float>(scale_y),
                        static_cast<float>(scale_z)};
                }
                received_entities.push_back(std::move(snapshot));
            }
            if (!entities_valid || received_entities.size() != entity_count ||
                !tc::runtime::fracture::apply_snapshot(world, packet, latest_frame < 0)) continue;
            peer = source;
            peer_known = true;
            trace_fractures(world, frame);
            const double dx = transform.position.x - x;
            const double dy = transform.position.y - y;
            const double dz = transform.position.z - z;
            const double error = std::sqrt(dx * dx + dy * dy + dz * dz);
            worst_error = std::max(worst_error, error);
            if (error > 1.0e-6) ++corrections;
            transform.position = {x, y, z};
            if (ragdoll_phase != latest_ragdoll_phase) {
                latest_ragdoll_phase = ragdoll_phase;
                ++ragdoll_phase_changes;
            }
            for (const auto& [name, value] : received_variables) {
                auto& current = world.variables[name];
                if (std::abs(current - value) > 1.0e-9) ++variable_corrections;
                current = value;
                ++replicated_values;
            }
            for (const auto& snapshot : received_entities) {
                auto entity = world.find_entity(snapshot.name);
                auto [state, inserted] = replicated_entity_states.try_emplace(snapshot.name, -1);
                static_cast<void>(inserted);
                if (snapshot.state != state->second) {
                    if (snapshot.state == 0 && state->second >= 1)
                        ++replicated_entity_authoritative_despawns;
                    if (snapshot.state == 2 && state->second == 1)
                        ++replicated_entity_relevancy_despawns;
                    state->second = snapshot.state;
                }
                if (snapshot.state != 1) {
                    if (entity != 0U && world.destroy_entity(entity)) ++replicated_entity_despawns;
                    continue;
                }
                if (entity == 0U) {
                    entity = world.create_entity(snapshot.name);
                    ++replicated_entity_spawns;
                }
                world.transforms[entity] = snapshot.transform;
                ++replicated_entity_transforms;
            }
            latest_frame = frame;
            ++packets;
        }
    }

    void advance_scripted_rpcs(
        int frame, const std::vector<std::string>& allowed_variable_adds,
        const std::vector<std::string>& owned_entities) {
        if (server || socket == tc_invalid_socket || !peer_known || allowed_variable_adds.empty() ||
            owned_entities.empty())
            return;
        const auto send_request = [&](PendingRpc& request, bool retry) {
            std::ostringstream payload;
            payload << std::setprecision(17) << "TCRPC3 " << client_rpc_epoch << ' '
                    << request.sequence << ' ' << latest_frame
                    << ' ' << std::quoted(request.owner) << ' ' << std::quoted(request.variable)
                    << ' ' << request.amount;
            const auto text = authenticated_payload(payload.str());
            if (text.empty()) return;
            if (sendto(socket, text.data(), static_cast<int>(text.size()), 0,
                       reinterpret_cast<const sockaddr*>(&peer), sizeof(peer)) != tc_socket_error) {
                ++rpc_datagrams_sent;
                if (retry) ++rpc_retries_sent;
            }
        };
        bool initialized_now = false;
        if (!scripted_rpc_initialized) {
            std::uint64_t sequence = 1U;
            for (const auto& name : allowed_variable_adds)
                pending_rpcs.push_back(PendingRpc{
                    sequence++, owned_entities.front(), name, 5.0,
                });
            scripted_rpc_initialized = true;
            initialized_now = true;
        }
        for (auto& request : pending_rpcs) {
            if (request.acknowledged || request.attempts >= 10 ||
                (request.attempts > 0 && frame - request.last_sent_frame < 12))
                continue;
            const bool retry = request.attempts > 0;
            send_request(request, retry);
            send_request(request, retry);
            request.last_sent_frame = frame;
            ++request.attempts;
        }
        if (initialized_now) {
            PendingRpc unauthorized{1000000U, owned_entities.front(), "Network.unauthorized", 5.0};
            PendingRpc unowned{1000001U, "Network.NotOwned", allowed_variable_adds.front(), 5.0};
            send_request(unauthorized, false);
            send_request(unowned, false);
        }
    }

    void send_rpc_acknowledgement(
        const sockaddr_in& endpoint, const std::string& epoch, std::uint64_t sequence) {
        std::ostringstream payload;
        payload << "TCRPCA1 " << epoch << ' ' << sequence;
        const auto text = authenticated_payload(payload.str());
        if (!text.empty())
            sendto(socket, text.data(), static_cast<int>(text.size()), 0,
                   reinterpret_cast<const sockaddr*>(&endpoint), sizeof(endpoint));
    }

    void receive_client_rpcs(
        int frame, tc::runtime::World& world,
        const std::vector<std::string>& allowed_variable_adds,
        const std::vector<std::string>& owned_entities) {
        if (!server || socket == tc_invalid_socket) return;
        std::array<char, 1024> buffer{};
        while (true) {
            sockaddr_in source{};
            TcSocketLength source_length = sizeof(source);
            const int received = recvfrom(
                socket, buffer.data(), static_cast<int>(buffer.size() - 1), 0,
                reinterpret_cast<sockaddr*>(&source), &source_length);
            if (received == tc_socket_error) {
                if (socket_would_block()) break;
                break;
            }
            ++rpc_requests_received;
            buffer[static_cast<std::size_t>(received)] = '\0';
            std::string authenticated;
            if (!unwrap_authenticated(
                    std::string_view(buffer.data(), static_cast<std::size_t>(received)),
                    authenticated))
                continue;
            std::istringstream packet(authenticated);
            std::string schema;
            std::string rpc_epoch;
            std::uint64_t sequence = 0U;
            int request_frame = -1;
            std::string owner;
            std::string variable;
            double amount = 0.0;
            if (!(packet >> schema >> rpc_epoch >> sequence >> request_frame >> std::quoted(owner) >>
                  std::quoted(variable) >> amount) ||
                schema != "TCRPC3" || rpc_epoch.size() != 32U ||
                !std::all_of(rpc_epoch.begin(), rpc_epoch.end(), [](unsigned char character) {
                    return std::isxdigit(character) != 0;
                }) || sequence == 0U || !std::isfinite(amount) ||
                std::abs(amount) > 100.0 || request_frame < frame - 120 || request_frame > frame + 120) {
                ++rpc_invalid_rejected;
                continue;
            }
            if (!std::binary_search(
                    allowed_variable_adds.begin(), allowed_variable_adds.end(), variable)) {
                ++rpc_unauthorized_rejected;
                continue;
            }
            const std::string connection_id = endpoint_key(source);
            const auto connection_owner = server_connection_owners.find(connection_id);
            const bool connection_owns_entity = connection_owner != server_connection_owners.end()
                ? connection_owner->second == owner
                : std::binary_search(owned_entities.begin(), owned_entities.end(), owner);
            if (!connection_owns_entity || world.find_entity(owner) == 0U) {
                ++rpc_unowned_rejected;
                continue;
            }
            const std::string connection_epoch = connection_id + ":" + rpc_epoch;
            auto active_epoch = active_rpc_epochs.find(connection_id);
            if (active_epoch == active_rpc_epochs.end()) {
                active_rpc_epochs.emplace(connection_id, rpc_epoch);
            } else if (active_epoch->second != rpc_epoch) {
                if (retired_rpc_epochs.contains(connection_epoch)) {
                    ++rpc_duplicates_rejected;
                    continue;
                }
                retired_rpc_epochs.insert(connection_id + ":" + active_epoch->second);
                active_epoch->second = rpc_epoch;
                ++rpc_reconnects_accepted;
            }
            const std::string connection_sequence = connection_epoch + ":" + std::to_string(sequence);
            if (!accepted_rpc_sequences.insert(connection_sequence).second) {
                ++rpc_duplicates_rejected;
                send_rpc_acknowledgement(source, rpc_epoch, sequence);
                continue;
            }
            world.variables[variable] += amount;
            ++rpc_requests_accepted;
            send_rpc_acknowledgement(source, rpc_epoch, sequence);
        }
    }

    ~RootMotionNetworkProbe() {
        if (socket != tc_invalid_socket) close_socket(socket);
        if (socket_runtime_started) stop_socket_runtime();
    }
};
#endif

void append_json_string(std::ostream& stream, const std::string& value) {
    constexpr char hex[] = "0123456789abcdef";
    stream << '"';
    for (const unsigned char character : value) {
        if (character == '"' || character == '\\') stream << '\\' << static_cast<char>(character);
        else if (character < 0x20U) stream << "\\u00" << hex[character >> 4U] << hex[character & 0x0fU];
        else stream << static_cast<char>(character);
    }
    stream << '"';
}

int print_renderer_capabilities(const Options& options) {
    tc::runtime::GpuRenderer renderer(options.renderer);
    const auto capabilities = renderer.capabilities();
    std::cout << "{\"backend\":\"" << capabilities.name
              << "\",\"available\":" << (capabilities.available ? "true" : "false")
              << ",\"presentation\":" << (capabilities.presentation ? "true" : "false")
              << ",\"gpu_skinning\":" << (capabilities.gpu_skinning ? "true" : "false")
              << ",\"compute\":" << (capabilities.compute ? "true" : "false")
              << ",\"ray_tracing\":" << (capabilities.ray_tracing ? "true" : "false") << "}\n";
    return capabilities.available ? 0 : 4;
}

void append_mesh_contact(std::ostream& stream, const tc::runtime::MeshContactSummary& sample) {
    stream << ",\"mesh_contact\":{\"sections\":" << sample.sections
           << ",\"vertices\":" << sample.vertices << ",\"supported_vertices\":" << sample.supported_vertices
           << ",\"contact_vertices\":" << sample.contact_vertices
           << ",\"penetrating_vertices\":" << sample.penetrating_vertices
           << ",\"tolerance_m\":" << sample.tolerance_m;
    if (sample.supported_vertices) {
        const auto& p = sample.worst_point;
        const auto& origin = sample.support_position;
        stream << ",\"min_clearance_m\":" << sample.min_clearance_m
               << ",\"max_penetration_m\":" << std::max(0.0, -sample.min_clearance_m)
               << ",\"support_id\":" << sample.support_id
               << ",\"support_position\":[" << origin.x << ',' << origin.y << ',' << origin.z << ']'
               << ",\"worst_point\":[" << p.x << ',' << p.y << ',' << p.z << ']';
    } else {
        stream << ",\"min_clearance_m\":null,\"max_penetration_m\":null,"
                  "\"support_id\":null,\"support_position\":null,\"worst_point\":null";
    }
    stream << ",\"worst_joint\":";
    append_json_string(stream, sample.worst_joint);
    stream << ",\"joint_min_m\":{";
    bool first = true;
    for (const auto& [joint, distance] : sample.joint_min_m) {
        if (!first) stream << ',';
        first = false;
        append_json_string(stream, joint);
        stream << ':' << distance;
    }
    stream << "}}";
}

void append_ground_tracks(std::ostream& out, const Options& options, const tc::runtime::World& world) {
    if (world.ground_surfaces.empty() && world.ground_tracks.empty()) return;
    if (world.ground_track_sequence < options.logged_ground_track) options.logged_ground_track = 0;
    out << ",\"ground_track_count\":" << world.ground_tracks.size()
        << ",\"ground_track_sequence\":" << world.ground_track_sequence << ",\"new_ground_tracks\":[";
    constexpr const char* kinds[]{"dry", "mud", "dirt", "snow", "ice", "wet_paint", "sand"};
    constexpr const char* shapes[]{"left_foot", "right_foot", "tire"};
    bool first = true;
    auto it = world.ground_tracks.end();
    while (it != world.ground_tracks.begin() && std::prev(it)->sequence > options.logged_ground_track) --it;
    for (; it != world.ground_tracks.end(); ++it) {
        const auto& mark = *it;
        if (!first) out << ',';
        first = false;
        out << "{\"sequence\":" << mark.sequence << ",\"source\":" << mark.source
            << ",\"receiver\":" << mark.receiver << ",\"surface\":\"" << kinds[static_cast<unsigned>(mark.kind)]
            << "\",\"shape\":\"" << shapes[static_cast<unsigned>(mark.shape)] << "\",\"transfer\":"
            << (mark.transfer ? "true" : "false") << ",\"receiver_name\":";
        append_json_string(out, world.name(mark.receiver));
        out << ",\"center\":[" << mark.center.x << ',' << mark.center.y << ',' << mark.center.z
            << "],\"normal\":[" << mark.normal.x << ',' << mark.normal.y << ',' << mark.normal.z
            << "],\"forward\":[" << mark.forward.x << ',' << mark.forward.y << ',' << mark.forward.z
            << "],\"width\":" << mark.width << ",\"length\":" << mark.length
            << ",\"depth_m\":" << mark.depth_m << ",\"opacity\":" << mark.opacity
            << ",\"lifetime\":" << mark.lifetime << ",\"slip\":" << mark.slip << '}';
    }
    out << ']';
    options.logged_ground_track = world.ground_track_sequence;
}

void record_water(std::ostream& out, const Runtime& runtime, int frame, bool profile) {
    bool first=true;
    for (const auto& water:runtime.water_contacts()) {
        const auto& world=runtime.world();
        const auto pose=world.transforms.find(water.body);
        if (pose==world.transforms.end()) continue;
        const auto waves=world.water_ripples.find(water.surface);
        const auto& position=pose->second.position;
        if(profile) out << (first?",\"water_contacts\":[":",");
        else out << "TC_WATER ";
        first=false;
        out << "{\"frame\":" << frame+1 << ",\"seconds\":" << world.environment_seconds
                  << ",\"body\":";
        append_json_string(out,world.name(water.body));
        out << ",\"surface\":";
        append_json_string(out,world.name(water.surface));
        out << ",\"position\":[" << position.x << ',' << position.y << ',' << position.z
                  << "],\"surface_y\":" << water.surface_y << ",\"submerged\":" << water.submerged
                  << ",\"displaced_m3\":" << water.displaced_m3 << ",\"lift_newtons\":" << water.lift_newtons
                  << ",\"relative_speed_m_s\":" << water.relative_speed << ",\"wake_count\":"
                  << (waves==world.water_ripples.end()?0:waves->second.size()) << '}';
        if(!profile) out << '\n';
    }
    if(profile && !first) out << ']';
}

void append_profile(const Options& options, const Runtime& runtime, int frame,
                    const tc::runtime::GpuRenderer* gpu = nullptr, double frame_interval_ms = 0.0,
                    double simulation_delta_seconds = 0.0, double render_wall_ms = 0.0) {
    if (options.log.empty()) return;
    std::ofstream stream(options.log, std::ios::app);
    stream << std::setprecision(9);
    const auto& profile = runtime.profile();
    stream << "{\"type\":\"frame\",\"frame\":" << frame
           << ",\"frame_ms\":" << profile.frame_ms
           << ",\"graph_ms\":" << profile.graph_ms
           << ",\"foot_placement_ms\":" << profile.foot_placement_ms
           << ",\"facial_joint_ms\":" << profile.facial_joint_ms
           << ",\"facial_gaze_ms\":" << profile.facial_gaze_ms
           << ",\"facial_gaze_solves\":" << profile.facial_gaze_solves
           << ",\"facial_driver_candidates\":" << profile.facial_driver_candidates
           << ",\"facial_active_drivers\":" << profile.facial_active_drivers
           << ",\"facial_lod_level\":" << profile.facial_lod_level
           << ",\"facial_oral_contact_profiles\":" << profile.facial_oral_contact_profiles
           << ",\"facial_oral_contact_corrections\":" << profile.facial_oral_contact_corrections
           << ",\"groom_simulation_ms\":" << profile.groom_simulation_ms
           << ",\"groom_simulated_entities\":" << profile.groom_simulated_entities
           << ",\"groom_collision_corrections\":" << profile.groom_collision_corrections
           << ",\"groom_collision_sdf_fields\":" << profile.groom_collision_sdf_fields
           << ",\"groom_collision_sdf_bytes\":" << profile.groom_collision_sdf_bytes
           << ",\"event_backlog\":" << profile.event_backlog
           << ",\"event_log_pruned\":" << profile.event_log_pruned
           << ",\"event_compaction_ms\":" << profile.event_compaction_ms
           << ",\"physics_ms\":" << profile.physics_ms
           << ",\"physics_integration_ms\":" << profile.physics_integration_ms
           << ",\"physics_joint_ms\":" << profile.physics_joint_ms
           << ",\"physics_collision_ms\":" << profile.physics_collision_ms
           << ",\"physics_joint_iterations\":" << profile.physics_joint_iterations
           << ",\"maximum_joint_position_error\":" << profile.maximum_joint_position_error
           << ",\"meters_per_world_unit\":" << runtime.world().simulation_settings.meters_per_world_unit
           << ",\"entities\":" << profile.entities
           << ",\"draw_calls\":" << profile.draw_calls
           << ",\"broadphase_pairs\":" << profile.broadphase_pairs
           << ",\"collision_contacts\":" << profile.collision_contacts
           << ",\"solver_islands\":" << profile.solver_islands
           << ",\"sleeping_bodies\":" << profile.sleeping_bodies
           << ",\"job_worker_count\":" << profile.job_worker_count
           << ",\"job_tasks_submitted\":" << profile.job_tasks_submitted
           << ",\"job_tasks_completed\":" << profile.job_tasks_completed
           << ",\"job_peak_queued\":" << profile.job_peak_queued
           << ",\"parallel_collider_count\":" << profile.parallel_collider_count;
    stream << ",\"streaming_ms\":" << profile.streaming_ms
           << ",\"streaming_resident_cells\":" << profile.streaming_resident_cells
           << ",\"streaming_queued_cells\":" << profile.streaming_queued_cells
           << ",\"streaming_loaded_cells\":" << profile.streaming_loaded_cells
           << ",\"streaming_unloaded_cells\":" << profile.streaming_unloaded_cells
           << ",\"streaming_dropped_requests\":" << profile.streaming_dropped_requests
           << ",\"streaming_resident_memory_mb\":" << profile.streaming_resident_memory_mb
           << ",\"streaming_io_pending\":" << profile.streaming_io_pending
           << ",\"streaming_io_completed\":" << profile.streaming_io_completed
           << ",\"streaming_io_failed\":" << profile.streaming_io_failed
           << ",\"streaming_io_cancelled\":" << profile.streaming_io_cancelled
           << ",\"streaming_io_bytes\":" << profile.streaming_io_bytes;
    if (frame_interval_ms > 0.0) stream << ",\"frame_interval_ms\":" << frame_interval_ms;
    if (render_wall_ms > 0.0) stream << ",\"render_wall_ms\":" << render_wall_ms;
    if (simulation_delta_seconds > 0.0)
        stream << ",\"simulation_delta_seconds\":" << simulation_delta_seconds;
    const auto player = runtime.world().find_entity("Player");
    if (const auto found = runtime.world().transforms.find(player); player != 0U && found != runtime.world().transforms.end()) {
        stream << ",\"player_x\":" << found->second.position.x
               << ",\"player_y\":" << found->second.position.y
               << ",\"player_z\":" << found->second.position.z;
        const auto& clips = runtime.world().animation_clips;
        const auto active = clips.find(runtime.active_animation_id());
        if (active != clips.end()) {
            const auto skeleton = runtime.world().skeletons.find(active->second.skeleton_id);
            if (skeleton != runtime.world().skeletons.end()) {
                stream << ",\"ankle_model_positions\":{";
                // Imported rigs can namespace the same canonical joint. Don't
                // silently sample a different limb when names are ambiguous.
                const auto& joints = skeleton->second.joints;
                const auto find_joint = [&](std::string_view name) {
                    auto match = joints.end();
                    for (auto it = joints.begin(); it != joints.end(); ++it) {
                        std::string_view leaf = it->name;
                        const auto split = leaf.find_last_of(":|");
                        if (split != std::string_view::npos) leaf.remove_prefix(split + 1);
                        if (leaf.substr(0, 3) == "tc_") leaf.remove_prefix(3);
                        if (leaf != name) continue;
                        if (match != joints.end()) return joints.end();
                        match = it;
                    }
                    return match;
                };
                bool first_ankle = true;
                for (const auto name : {"l_ankle", "r_ankle"}) {
                    const auto joint = find_joint(name);
                    if (joint == joints.end()) continue;
                    if (!first_ankle) stream << ',';
                    first_ankle = false;
                    append_json_string(stream, name);
                    stream << ":[" << joint->world[12] << ',' << joint->world[13] << ',' << joint->world[14] << ']';
                }
                const auto hips = find_joint("hips");
                stream << '}';
                if(hips!=skeleton->second.joints.end())stream << ",\"pelvis_world_y\":" << hips->world[13]*found->second.scale.y+found->second.position.y;
                stream << ",\"player_visual_scale\":[" << found->second.scale.x << ','
                       << found->second.scale.y << ',' << found->second.scale.z << ']'
                       << ",\"player_visual_rotation_degrees\":[" << found->second.rotation.x << ','
                       << found->second.rotation.y << ',' << found->second.rotation.z << ']';
            }
        }
    }
    stream << ",\"active_animation\":";
    append_json_string(stream, runtime.active_animation_id());
    const auto foot_events=std::count_if(runtime.world().events.begin(),runtime.world().events.end(),[](const auto& event){return event.find(":foot_contact_")!=std::string::npos;});
    const auto land_events=std::count_if(runtime.world().events.begin(),runtime.world().events.end(),[](const auto& event){return event.find(":land_contact")!=std::string::npos;});
    stream << ",\"foot_contact_events\":" << foot_events << ",\"landing_contact_events\":" << land_events
           << ",\"animation_blend_alpha\":" << runtime.animation_blend_alpha();
    stream << ",\"locomotion_world_heading_degrees\":" << runtime.locomotion_heading_degrees();
    stream << ",\"animation_time_seconds\":" << runtime.animation_time_seconds()
           << ",\"animation_playback_speed\":" << runtime.animation_playback_speed();
    const tc::runtime::MeshContactReport* contacts = nullptr;
#if defined(_WIN32)
    if (gpu && options.mesh_contacts) contacts = gpu->mesh_contacts();
#endif
    if (contacts) stream << ",\"mesh_contact_ms\":" << contacts->elapsed_ms;
    stream << ",\"character_motion\":[";
    bool first_actor = true;
    for (const auto& actor : runtime.character_playback()) {
        if (!first_actor) stream << ',';
        first_actor = false;
        stream << "{\"actor_id\":" << actor.actor_id << ",\"clip\":";
        append_json_string(stream, actor.clip);
        stream << ",\"pose\":";
        append_json_string(stream, actor.skeleton_id);
        if (contacts) {
            const auto pose = contacts->poses.find(actor.skeleton_id);
            if (pose != contacts->poses.end()) append_mesh_contact(stream, pose->second);
        }
        const auto& world = runtime.world();
        if (const auto face = world.facial_poses.find(actor.skeleton_id);
            face != world.facial_poses.end() && face->second.actor == actor.actor_id) {
            stream << ",\"face_lod\":" << face->second.lod_level << ",\"face_controls\":[";
            const auto& controls = face->second.controls;
            for (std::size_t i = 0; i < controls.size() && i < world.facial_controls.size(); ++i) {
                if (i) stream << ',';
                stream << '[';
                append_json_string(stream, world.facial_controls[i].rig_id);
                stream << ',';
                append_json_string(stream, world.facial_controls[i].id);
                stream << ',' << controls[i] << ']';
            }
            stream << ']';
        }
        if (const auto* walk = runtime.crowd_navigation(actor.actor_id)) {
            const auto origin = world.transforms.find(actor.actor_id);
            const auto target = world.transforms.find(walk->target);
            if (origin != world.transforms.end() && target != world.transforms.end()) {
                const auto& p = origin->second.position;
                const auto& g = walk->goal_position;
                stream << ",\"navigation\":{\"position\":[" << p.x << ',' << p.z
                       << "],\"goal\":[" << g.x << ',' << g.z << "],\"radius\":" << walk->radius
                       << ",\"height\":" << p.y << ",\"goal_height\":" << g.y
                       << ",\"follows_terrain\":" << (walk->follows_terrain ? "true" : "false")
                       << ",\"ground_height\":" << walk->ground_height
                       << ",\"ground_offset\":" << walk->ground_offset
                       << ",\"slope_degrees\":" << walk->slope_degrees
                       << ",\"agent_height\":" << walk->agent_height;
                if (walk->follows_terrain) {
                    const auto xyz = [&](const auto& v){ stream << '[' << v.x << ',' << v.y << ',' << v.z << ']'; };
                    stream << ",\"support_id\":" << walk->support_id << ",\"support\":";
                    append_json_string(stream, walk->support_id ? world.name(walk->support_id) : "");
                    stream << ",\"carried_distance\":" << walk->carried_distance << ",\"support_local_position\":";
                    xyz(walk->support_local_position);
                    if (walk->waiting_for_deck) stream << ",\"waiting_for_deck\":true";
                    if (walk->moving_ground_goal)
                        stream << ",\"terrain_goal_height\":" << walk->authored_height;
                    if (walk->support_id && world.rigid_bodies.contains(walk->support_id) &&
                        world.rigid_bodies.at(walk->support_id).shuttle) {
                        stream << ",\"shuttle_position\":";
                        xyz(world.transforms.at(walk->support_id).position);
                    }
                    if (walk->goal_platform && world.transforms.contains(walk->goal_platform)) {
                        const auto& platform=world.transforms.at(walk->goal_platform);
                        stream << ",\"goal_platform\":";
                        append_json_string(stream,world.name(walk->goal_platform));
                        stream << ",\"goal_local_position\":";
                        xyz(walk->goal_local_position);
                        stream << ",\"initial_platform_position\":";
                        xyz(walk->initial_platform.position);
                        stream << ",\"initial_platform_yaw\":" << walk->initial_platform.rotation.y
                               << ",\"platform_yaw\":" << platform.rotation.y << ",\"platform_position\":";
                        xyz(platform.position);
                        stream << ",\"platform_rotation\":";
                        xyz(platform.rotation);
                        stream << ",\"initial_platform_rotation\":";
                        xyz(walk->initial_platform.rotation);
                    }
                }
                stream << ",\"plans\":" << walk->path_plans
                       << ",\"avoidance_steps\":" << walk->avoidance_steps
                       << ",\"arrived\":" << (walk->arrived ? "true" : "false")
                       << ",\"failed\":" << (walk->failed ? "true" : "false") << '}';
            }
        }
        if (const auto* body = runtime.ragdoll_diagnostic(actor.skeleton_id, actor.actor_id)) {
            using Phase = tc::runtime::RagdollPhase;
            const char* phase = "unknown";
            switch (body->phase) {
            case Phase::active: phase = "active"; break;
            case Phase::entering: phase = "entering"; break;
            case Phase::ragdoll: phase = "ragdoll"; break;
            case Phase::recovering: phase = "recovering"; break;
            case Phase::getting_up: phase = "getting_up"; break;
            }
            stream << ",\"ragdoll\":{\"phase\":\"" << phase << "\",\"blend\":" << body->effective_physics_blend
                   << ",\"locked\":" << (body->movement_locked ? "true" : "false")
                   << ",\"face_up\":" << (body->face_up ? "true" : "false")
                   << ",\"procedural\":" << (body->procedural_get_up ? "true" : "false");
            if (!body->selected_get_up_clip.empty()) {
                stream << ",\"get_up_clip\":";
                append_json_string(stream, body->selected_get_up_clip);
            }
            if (const auto height = runtime.stand_up_height_ratio(*body))
                stream << ",\"standing_height_ratio\":" << *height;
            stream << '}';
        }
        if (actor.terrain_controller)
            stream << ",\"grounded\":" << (actor.grounded ? "true" : "false")
                   << ",\"soles_fitted\":" << (actor.soles_fitted ? "true" : "false");
        stream << ",\"time_seconds\":" << actor.time_seconds
               << ",\"playback_speed\":" << (actor.playing ? actor.playback_speed : 0.0)
               << ",\"playing\":" << (actor.playing ? "true" : "false") << ",\"markers\":[";
        for (std::size_t i = 0; i < actor.markers.size(); ++i) {
            if (i) stream << ',';
            append_json_string(stream, actor.markers[i]);
        }
        stream << "]}";
    }
    stream << ']';
    append_ground_tracks(stream, options, runtime.world());
    const auto& fx = runtime.world().fx_stats;
    if (fx.systems) {
        stream << ",\"effects\":{\"systems\":" << fx.systems << ",\"active\":" << fx.active
               << ",\"accepted\":" << fx.accepted << ",\"rejected\":" << fx.rejected
               << ",\"spawned\":" << fx.spawned << ",\"dropped\":" << fx.dropped
               << ",\"render_overflow\":" << fx.render_overflow << ",\"live\":" << fx.live
               << ",\"buffer_bytes\":" << fx.bytes << ",\"simulation_ms\":" << fx.simulation_ms
               << ",\"render_entries\":" << runtime.world().fx_particles.size();
        if (!runtime.world().fx_particles.empty()) {
            const auto& first = runtime.world().fx_particles.front();
            stream << ",\"sample_instance\":" << first.instance
                   << ",\"sample_position\":[" << first.position.x << ',' << first.position.y
                   << ',' << first.position.z << ']';
        }
        stream << ",\"traces\":[";
        bool comma = false;
        for (const auto& trace : runtime.world().fx_traces) {
            if (comma) stream << ',';
            comma = true;
            const auto& ev = trace.event;
            stream << "{\"event\":"; append_json_string(stream, ev.id);
            stream << ",\"source\":"; append_json_string(stream, ev.source);
            stream << ",\"target\":"; append_json_string(stream, ev.target);
            stream << ",\"surface\":"; append_json_string(stream, ev.surface);
            stream << ",\"material\":"; append_json_string(stream, ev.material);
            stream << ",\"system\":"; append_json_string(stream, trace.system);
            stream << ",\"result\":"; append_json_string(stream, trace.result);
            stream << ",\"point\":[" << ev.point.x << ',' << ev.point.y << ',' << ev.point.z
                   << "],\"normal\":[" << ev.normal.x << ',' << ev.normal.y << ',' << ev.normal.z
                   << "],\"impulse\":" << ev.impulse << ",\"tick\":" << trace.tick
                   << ",\"seed\":" << trace.seed << ",\"instance\":" << trace.instance
                   << ",\"spawned\":" << trace.spawned << ",\"dropped\":" << trace.dropped
                   << ",\"submitted\":" << trace.submitted << '}';
        }
        stream << "]}";
    }
    stream << ",\"sole_contacts\":[";
    bool first_sole=true;
    for(const auto& sole:runtime.foot_contacts()){
        if(!first_sole)stream << ',';first_sole=false;
        stream << "{\"side\":";append_json_string(stream,sole.side);
        stream << ",\"actor_id\":" << sole.actor_id << ",\"plant_serial\":" << sole.plant_serial;
        if (sole.support_id || sole.support_static) {
            stream << ",\"support_id\":" << sole.support_id
                   << ",\"support_static\":" << (sole.support_static ? "true" : "false");
        }
        if (sole.support_deforming) {
            stream << ",\"support_deforming\":true";
            if (sole.support_deformation_y)
                stream << ",\"support_deformation_y\":" << *sole.support_deformation_y;
        }
        if (sole.support_local_center) {
            const auto& center = *sole.support_local_center;
            stream << ",\"support_local_center\":[" << center.x << ',' << center.y << ',' << center.z << ']';
        }
        stream << ",\"vertices\":" << sole.sole_vertices << ",\"center\":[" << sole.sole_center.x << ',' << sole.sole_center.y << ',' << sole.sole_center.z << ']'
               << ",\"minimum_gap\":" << sole.minimum_gap << ",\"maximum_gap\":" << sole.maximum_gap << ",\"planted\":" << (sole.planted?"true":"false") << ",\"maximum_penetration\":" << sole.maximum_penetration << ",\"maximum_vertex_speed\":" << sole.maximum_vertex_speed << ",\"reach_limit\":" << sole.reach_limit << ",\"pelvis_drop\":" << sole.pelvis_drop << ",\"ik_correction\":" << sole.correction << '}';
    }
    stream << ']';
    stream << ",\"motion_match_searches\":" << runtime.motion_match_searches();
    stream << ",\"contact_pairs\":[";
    bool first_contact=true;
    for(const auto& contact:runtime.physics_contacts()){
        if(first_contact)first_contact=false;else stream << ',';
        append_json_string(stream,runtime.world().name(contact.first)+":"+runtime.world().name(contact.second));
    }
    stream << ']';
    if (gpu && gpu->ready()) {
        if(options.trace_graph) record_water(stream,runtime,frame,true);
        const auto render = gpu->profile();
        const auto adapter = gpu->adapter_info();
        const auto backend = gpu->backend();
        const char* backend_name = backend == tc::runtime::RenderBackend::d3d12 ? "d3d12"
            : backend == tc::runtime::RenderBackend::d3d11 ? "d3d11"
            : backend == tc::runtime::RenderBackend::vulkan ? "vulkan"
            : backend == tc::runtime::RenderBackend::metal ? "metal"
            : backend == tc::runtime::RenderBackend::null_backend ? "null" : "automatic";
        stream << ",\"renderer_backend\":";
        append_json_string(stream, backend_name);
        stream << ",\"fx_draws\":" << render.fx_draws << ",\"fx_particles\":" << render.fx_particles
               << ",\"gpu_ms\":" << render.gpu_ms
               << ",\"present_wall_ms\":" << render.present_wall_ms
               << ",\"cpu_skin_wall_ms\":" << render.cpu_skin_wall_ms
               << ",\"shadow_wall_ms\":" << render.shadow_wall_ms
               << ",\"geometry_wall_ms\":" << render.geometry_wall_ms
               << ",\"post_wall_ms\":" << render.post_wall_ms
               << ",\"inverse_bind_reads\":" << render.inverse_bind_reads
               << ",\"inverse_bind_cache_hits\":" << render.inverse_bind_cache_hits
               << ",\"render_scale\":" << render.render_scale
               << ",\"render_width\":" << render.render_width
               << ",\"render_height\":" << render.render_height
               << ",\"temporal\":" << (render.temporal ? "true" : "false")
               << ",\"dynamic_resolution\":" << (render.dynamic_resolution ? "true" : "false");
        stream << ",\"vsync\":" << (render.vsync ? "true" : "false");
        stream << ",\"gpu_samples_ms\":[";
        for (std::size_t index = 0; index < render.gpu_sample_count; ++index) {
            if (index) stream << ',';
            stream << render.gpu_samples_ms[index];
        }
        stream << ']';
        stream << ",\"gpu_skinned_draws\":" << render.gpu_skinned_draws
               << ",\"gpu_morphed_draws\":" << render.gpu_morphed_draws
               << ",\"gpu_morph_channels\":" << render.gpu_morph_channels
               << ",\"gpu_morph_influences\":" << render.gpu_morph_influences
               << ",\"gpu_morph_weight_updates\":" << render.gpu_morph_weight_updates
               << ",\"gpu_morph_buffer_bytes\":" << render.gpu_morph_buffer_bytes
               << ",\"cpu_skinned_draws\":" << render.cpu_skinned_draws
               << ",\"gpu_skin_stream_sets\":" << render.gpu_skin_stream_sets
               << ",\"gpu_skin_palette_sets\":" << render.gpu_skin_palette_sets
               << ",\"fiber_instances\":" << render.fiber_instances
               << ",\"fiber_fallbacks\":" << render.fiber_fallbacks
               << ",\"fiber_culled\":" << render.fiber_culled
               << ",\"fiber_uploads\":" << render.fiber_uploads
               << ",\"submitted_geometry_draws\":" << render.submitted_geometry_draws
               << ",\"submitted_shadow_draws\":" << render.submitted_shadow_draws
               << ",\"transparent_draws\":" << render.transparent_draws
               << ",\"render_job_worker_count\":" << render.render_job_worker_count
               << ",\"render_jobs_submitted\":" << render.render_jobs_submitted
               << ",\"render_jobs_completed\":" << render.render_jobs_completed
               << ",\"visible_draws\":" << render.visible_draws
               << ",\"culled_draws\":" << render.culled_draws
               << ",\"visibility_preparation_ms\":" << render.visibility_preparation_ms
               << ",\"cpu_skin_jobs_submitted\":" << render.cpu_skin_jobs_submitted
               << ",\"cpu_skin_jobs_completed\":" << render.cpu_skin_jobs_completed
               << ",\"cpu_skin_source_vertices\":" << render.cpu_skin_source_vertices
               << ",\"cpu_skin_render_vertices\":" << render.cpu_skin_render_vertices
               << ",\"temporal_transform_cache_entries\":" << render.temporal_transform_cache_entries
               << ",\"ui_compositions\":" << render.ui_compositions
               << ",\"ui_texture_creations\":" << render.ui_texture_creations
               << ",\"ui_image_decodes\":" << render.ui_image_decodes
               << ",\"ui_bitmap_ms\":" << render.ui_bitmap_ms
               << ",\"ui_draw_ms\":" << render.ui_draw_ms
               << ",\"ui_copy_ms\":" << render.ui_copy_ms
               << ",\"ui_text_ms\":" << render.ui_text_ms
               << ",\"ui_blend_ms\":" << render.ui_blend_ms
               << ",\"ui_upload_ms\":" << render.ui_upload_ms;
        stream << ",\"gpu_work_estimate_ms\":" << render.gpu_work_estimate_ms;
        stream << ",\"history_allocations\":" << render.history_allocations;
        stream << ",\"gpu_adapter_name\":";
        append_json_string(stream, adapter.name);
        stream << ",\"gpu_vendor_id\":" << adapter.vendor_id
               << ",\"gpu_device_id\":" << adapter.device_id
               << ",\"gpu_dedicated_video_memory_bytes\":" << adapter.dedicated_video_memory_bytes
               << ",\"gpu_software_adapter\":" << (adapter.software ? "true" : "false");
    }
#if defined(_WIN32)
    if (frame % 60 == 0) {
        PROCESS_MEMORY_COUNTERS_EX memory{};
        memory.cb = sizeof(memory);
        if (GetProcessMemoryInfo(GetCurrentProcess(),
            reinterpret_cast<PROCESS_MEMORY_COUNTERS*>(&memory), sizeof(memory))) {
            stream << ",\"working_set_bytes\":" << memory.WorkingSetSize
                   << ",\"private_bytes\":" << memory.PrivateUsage;
        }
    }
#endif
    stream << "}\n";
}

// Optional measurements for headless input replays only. The first sample
// is frame zero before input. Every subsequent sample follows a world tick.
// The runtime periodically prunes old events. Keep absolute sequence numbers
// for the replay, trace and live player so a trim never silences later events.
std::size_t event_count(const Runtime& runtime) {
    return runtime.profile().event_log_pruned + runtime.world().events.size();
}

const std::string* next_player_event(const Runtime& runtime, std::size_t& cursor) {
    const auto start = runtime.profile().event_log_pruned;
    const auto end = event_count(runtime);
    if (cursor < start || cursor > end) cursor = start;
    if (cursor == end) return nullptr;
    return &runtime.world().events[cursor++ - start];
}

// Stream only on request. A long take with many vehicles should not retain
// wheel histories in the player. Measure the driven mesh separately from the solver.
void write_vehicle_sample(std::ostream& out, const Runtime& runtime, EntityId id, int frame) {
    const auto& world = runtime.world();
    const auto& transform = world.transforms.at(id);
    const auto vector = [&out](const auto& v) {
        out << '[' << v.x << ',' << v.y << ',' << v.z << ']';
    };
    const auto previous_precision = out.precision();
    out << std::setprecision(16) << "{\"frame\":" << frame << ",\"chassis\":";
    append_json_string(out, world.name(id));
    out << ",\"position\":";
    vector(transform.position);
    out << ",\"rotation\":";
    vector(transform.rotation);
    const auto& rig = world.vehicle_rigs.at(id);
    if (rig.linkage) out << ",\"steering\":" << rig.steering;
    if (rig.drivetrain) {
        out << ",\"throttle\":" << rig.throttle << ",\"brake\":" << rig.brake
            << ",\"handbrake\":" << rig.handbrake << ",\"step_seconds\":" << rig.step_seconds
            << ",\"gearbox\":{"
            << "\"gear\":" << rig.gearbox.gear
            << ",\"rpm\":" << rig.gearbox.rpm
            << ",\"shift_remaining\":" << rig.gearbox.shift_remaining
            << ",\"mean_omega\":" << rig.gearbox.mean_omega
            << ",\"output_torque\":" << rig.gearbox.output_torque
            << ",\"raw_output_torque\":" << rig.gearbox.raw_output_torque
            << ",\"traction_before\":" << rig.gearbox.traction_before
            << ",\"traction_multiplier\":" << rig.gearbox.traction_multiplier
            << ",\"traction_slip\":" << rig.gearbox.traction_slip << '}';
    }
    const auto mesh_state = [&](EntityId entity) {
        const auto& mesh = world.transforms.at(entity);
        out << "\"mesh_binding\":";
        append_json_string(out, world.name(entity));
        out << ",\"mesh_position\":";
        vector(mesh.position);
        out << ",\"mesh_rotation\":";
        vector(mesh.rotation);
        out << ",\"mesh_scale\":";
        vector(mesh.scale);
    };
    out << ",\"wheels\":[";
    bool first = true;
    for (const auto& wheel : rig.wheels) {
        if (!first) out << ',';
        first = false;
        out << "{\"wheel_id\":";
        append_json_string(out, wheel.wheel_id);
        out << ",\"mount_world\":";
        vector(wheel.mount_world);
        out << ",\"center_world\":";
        vector(wheel.center_world);
        out << ",\"grounded\":" << (wheel.grounded ? "true" : "false")
            << ",\"contact_entity\":" << wheel.contact_entity << ",\"contact_point\":";
        vector(wheel.contact_point);
        out << ",\"contact_normal\":";
        vector(wheel.contact_normal);
        out << ",\"radius\":" << wheel.radius << ",\"suspension_length\":" << wheel.suspension_length
            << ",\"compression\":" << wheel.compression << ",\"suspension_force\":" << wheel.suspension_force
            << ",\"drive_force\":" << wheel.drive_force << ",\"brake_force\":" << wheel.brake_force
            << ",\"steering_angle\":" << wheel.steering_angle << ",\"spin_angle\":" << wheel.spin_angle
            << ",\"angular_velocity\":" << wheel.angular_velocity;
        if (wheel.radial_stiffness > 0.)
            out << ",\"deflection\":" << wheel.deflection << ",\"force_radius\":" << wheel.force_radius;
        if (!world.ground_surfaces.empty()) {
            out << ",\"ground_grip\":" << wheel.ground_grip << ",\"force_surface\":";
            append_json_string(out, wheel.force_ground ? world.name(wheel.force_ground) : "");
        }
        if (wheel.pressure_kpa > 0.)
            out << ",\"pressure_kpa\":" << wheel.pressure_kpa
                << ",\"force_load_n\":" << wheel.footprint.load
                << ",\"patch_hits\":" << wheel.patch_hits << ",\"force_patch_hits\":" << wheel.force_patch_hits
                << ",\"patch_width_m\":" << wheel.footprint.width << ",\"patch_length_m\":" << wheel.footprint.length
                << ",\"patch_area_m2\":" << wheel.footprint.area;
        if (rig.abs) out << ",\"abs_pressure\":" << wheel.abs_pressure
                         << ",\"abs_input_pressure\":" << wheel.abs_input_pressure;
        if (rig.linkage) out << ",\"camber\":" << wheel.camber;
        if (rig.drivetrain) {
            out << ",\"tire\":{"
                << "\"input_omega\":" << wheel.tire.input_omega
                << ",\"omega\":" << wheel.tire.omega
                << ",\"free_omega\":" << wheel.tire.free_omega
                << ",\"lock_torque\":" << wheel.tire.lock_torque
                << ",\"drive_torque\":" << wheel.tire.drive_torque
                << ",\"brake_torque\":" << wheel.tire.brake_torque
                << ",\"slip_ratio\":" << wheel.tire.slip_ratio
                << ",\"slip_angle\":" << wheel.tire.slip_angle
                << ",\"longitudinal_force\":" << wheel.tire.longitudinal_force
                << ",\"lateral_force\":" << wheel.tire.lateral_force
                << ",\"longitudinal_speed\":" << wheel.tire.longitudinal_speed
                << ",\"lateral_speed\":" << wheel.tire.lateral_speed
                << ",\"normal_load\":" << wheel.tire.normal_load
                << ",\"camber\":" << wheel.tire.camber << '}';
        }
        if (wheel.mesh_entity) {
            out << ',';
            mesh_state(wheel.mesh_entity);
        }
        if (rig.linkage) {
            out << ",\"rack_offset\":" << wheel.rack_offset << ",\"links\":{";
            bool first_link = true;
            for (const auto& link : wheel.links) {
                if (!link.mesh_entity) continue;
                if (!first_link) out << ',';
                first_link = false;
                append_json_string(out, tc::runtime::VehicleLink::names[link.kind]);
                out << ":{";
                mesh_state(link.mesh_entity);
                out << '}';
            }
            out << '}';
        }
        out << '}';
    }
    out << "]}" << std::setprecision(previous_precision);
}

struct ReplayTracks {
    struct Sample {
        tc::runtime::WorldVector3 position;
        float yaw;
        EntityId support;
    };
    struct Track {
        EntityId entity;
        std::vector<Sample> samples;
    };
    std::vector<Track> tracks;
    std::vector<std::size_t> event_counts;
    bool complete{true};

    void begin(const Runtime& runtime, int frames) {
        // The input parser bounds replay duration, including five-minute matches. Never grow
        // the sample buffer with the number of actors in a large level.
        const auto& world = runtime.world();
        for (const auto id : world.entities()) {
            const auto role = world.roles.find(id);
            const bool player = role != world.roles.end() &&
                (role->second == "player" || role->second == "player_vehicle");
            const auto camera = world.cameras.find(id);
            if (!player && (camera == world.cameras.end() || !camera->second.active)) continue;
            if (tracks.size() >= 8U) { complete = false; break; }
            tracks.push_back({id, {}});
            tracks.back().samples.reserve(frames + 1);
        }
        event_counts.reserve(frames + 1);
        capture(runtime);
    }

    void capture(const Runtime& runtime) {
        event_counts.push_back(event_count(runtime));
        for (auto& track : tracks) {
            const auto id = track.entity;
            const auto it = runtime.world().transforms.find(id);
            if (it == runtime.world().transforms.end()) { complete = false; continue; }
            EntityId support = 0;
            for (const auto& hit : runtime.physics_contacts()) {
                if (hit.trigger) continue;
                // Normals point from first to second, as in character support.
                if (hit.first == id && hit.normal.y < -0.45) { support = hit.second; break; }
                if (hit.second == id && hit.normal.y > 0.45) { support = hit.first; break; }
            }
            // The terrain controller can settle exactly on the surface,
            // leaving no penetration to report in the final physics step.
            const auto collider = runtime.world().colliders.find(id);
            if (!support && collider != runtime.world().colliders.end() &&
                collider->second.shape == tc::runtime::ColliderShape::capsule &&
                (collider->second.world_up || (it->second.rotation.x == 0 && it->second.rotation.z == 0))) {
                const auto& c = collider->second;
                const auto& scale = it->second.scale;
                auto foot = it->second.position;
                const double vertical_scale = c.world_up ? 1.0 : std::abs(scale.y);
                const double radial_scale = c.world_up ? 1.0 : std::max(std::abs(scale.x), std::abs(scale.z));
                foot.y += (c.center_offset.y - c.half_height) * vertical_scale - c.radius * radial_scale;
                foot.y += 0.02;
                tc::runtime::PhysicsRayHit hit{};
                if (c.center_offset.x == 0 && c.center_offset.z == 0 &&
                    runtime.raycast(foot, {0, -1, 0}, 0.05, hit, c.mask, id, true) && hit.normal.y > 0.45)
                    support = hit.entity;
            }
            track.samples.push_back({it->second.position, it->second.rotation.y, support});
        }
    }

    void write(std::ostream& stream) const {
        if (event_counts.empty()) return;
        stream << ",\"replay\":{\"complete\":" << (complete ? "true" : "false")
               << ",\"fields\":[\"x\",\"y\",\"z\",\"yaw\",\"support_id\"],\"event_counts\":[";
        bool first = true;
        for (const auto count : event_counts) {
            if (!first) stream << ',';
            first = false;
            stream << count;
        }
        stream << "],\"tracks\":[";
        first = true;
        for (const auto& track : tracks) {
            if (!first) stream << ',';
            first = false;
            stream << "{\"id\":" << track.entity << ",\"samples\":[";
            bool first_point = true;
            for (const auto& sample : track.samples) {
                if (!first_point) stream << ',';
                first_point = false;
                const auto& p = sample.position;
                stream << '[' << p.x << ',' << p.y << ',' << p.z << ','
                       << sample.yaw << ',' << sample.support << ']';
            }
            stream << "]}";
        }
        stream << "]}";
    }
};

bool write_debug_snapshot(const Options& options, const Runtime& runtime, int frame,
                          const ReplayTracks* replay = nullptr) {
    const auto path = options.debug_snapshot.empty() ? options.scene.parent_path() / "debug-snapshot.json" : options.debug_snapshot;
    std::ofstream output(path, std::ios::binary | std::ios::trunc);
    if (!output) return false;
    output << "{\"schema\":\"tech_connector.runtime_debug_snapshot.v1\",\"frame\":" << frame
           << ",\"active_animation\":";
    append_json_string(output, runtime.active_animation_id());
    output << ",\"variables\":{";
    std::vector<std::string> variable_names;
    variable_names.reserve(runtime.world().variables.size());
    for(const auto& [name,value]:runtime.world().variables){
        static_cast<void>(value);variable_names.push_back(name);
    }
    std::sort(variable_names.begin(),variable_names.end());
    for(std::size_t index=0;index<variable_names.size();++index){
        if(index>0)output<<',';append_json_string(output,variable_names[index]);
        const double value=runtime.world().variables.at(variable_names[index]);
        output<<':'<<(std::isfinite(value)?value:0.0);
    }
    std::unordered_map<std::string,std::uint64_t> operation_counts;
    for(const auto& trace:runtime.debug_trace()){
        if(!trace.starts_with("OK "))continue;
        const auto separator=trace.find(' ',3);
        if(separator!=std::string::npos&&separator+1<trace.size())++operation_counts[trace.substr(separator+1)];
    }
    std::vector<std::string> operation_names;
    operation_names.reserve(operation_counts.size());
    for(const auto& [name,count]:operation_counts){static_cast<void>(count);operation_names.push_back(name);}
    std::sort(operation_names.begin(),operation_names.end());
    output<<"},\"operation_counts\":{";
    for(std::size_t index=0;index<operation_names.size();++index){
        if(index>0)output<<',';append_json_string(output,operation_names[index]);
        output<<':'<<operation_counts.at(operation_names[index]);
    }
    output << "},\"entities\":[";
    bool first = true;
    for (const auto entity : runtime.world().entities()) {
        if (!first) output << ',';
        first = false;
        output << "{\"id\":" << entity << ",\"name\":";
        append_json_string(output, runtime.world().name(entity));
        if (const auto found = runtime.world().transforms.find(entity); found != runtime.world().transforms.end()) {
            output << ",\"position\":[" << found->second.position.x << ',' << found->second.position.y
                   << ',' << found->second.position.z << ']'
                   << ",\"rotation\":[" << found->second.rotation.x << ',' << found->second.rotation.y
                   << ',' << found->second.rotation.z << ']';
        }
        if (runtime.world().vehicle_rigs.contains(entity)) {
            output << ",\"vehicle\":";
            write_vehicle_sample(output, runtime, entity, frame);
        }
        output << '}';
    }
    output << "],\"hud_text\":";
    append_json_string(output, runtime.world().hud_text);
    output << ",\"hud_widgets\":[";
    first = true;
    for (const auto& widget : runtime.world().ui_widgets) {
        if (!first) output << ',';
        first = false;
        output << "{\"id\":";
        append_json_string(output, widget.id);
        output << ",\"text\":";
        append_json_string(output, widget.text);
        output << '}';
    }
    output << ']';
    if (replay) replay->write(output);
    output << "}\n";
    return bool(output);
}

void append_traces(const Options& options, const Runtime& runtime, std::size_t& consumed) {
    if (options.log.empty()) return;
    const auto& traces = runtime.debug_trace();
    const auto start = runtime.debug_trace_start_index();
    if (consumed < start || consumed > start + traces.size()) consumed = start;
    if (consumed == start + traces.size()) return;
    std::ofstream stream;
    while (consumed < start + traces.size()) {
        const auto& trace = traces[consumed++ - start];
        if (options.trace_graph || !trace.starts_with("OK ")) {
            if (!stream.is_open()) stream.open(options.log, std::ios::app);
            stream << trace << '\n';
        }
    }
}

void append_audio_result(const Options& options, const std::string& source,
                         std::string_view status, const std::string& error,
                         std::size_t active_voices = 0) {
    if (options.log.empty()) return;
    std::ofstream stream(options.log, std::ios::app);
    stream << "{\"type\":\"audio_event\",\"status\":\"" << status << "\",\"source\":";
    append_json_string(stream, source);
    stream << ",\"error\":";
    append_json_string(stream, error);
    stream << ",\"active_voices\":" << active_voices << "}\n";
}

void append_audio_restart_result(const Options& options, std::string_view phase,
                                 bool succeeded, const std::string& error,
                                 std::size_t active_voices, bool muted,
                                 bool endpoint_monitoring) {
    if (options.log.empty()) return;
    std::ofstream stream(options.log, std::ios::app);
    stream << "{\"type\":\"audio_restart\",\"phase\":\"" << phase
           << "\",\"succeeded\":" << (succeeded ? "true" : "false") << ",\"error\":";
    append_json_string(stream, error);
    stream << ",\"active_voices\":" << active_voices
           << ",\"muted\":" << (muted ? "true" : "false")
           << ",\"endpoint_monitoring\":" << (endpoint_monitoring ? "true" : "false")
           << "}\n";
}

#if defined(_WIN32)
// No activation or desktop input. Destroy the renderer before its target.
struct HiddenTarget {
    HWND window;
    HiddenTarget(int width, int height, HINSTANCE instance)
        : window(CreateWindowExW(WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW, L"STATIC", L"", WS_POPUP,
                                 0, 0, width, height, nullptr, nullptr, instance, nullptr)) {}
    ~HiddenTarget() { if (window) DestroyWindow(window); }
    HiddenTarget(const HiddenTarget&) = delete;
    HiddenTarget& operator=(const HiddenTarget&) = delete;
};

std::filesystem::path capture_path_for_frame(const Options& options, int frame) {
    std::ostringstream name;
    name << "frame_" << std::setw(6) << std::setfill('0') << frame << ".bmp";
    return options.capture_directory / name.str();
}
#endif

int run_headless(const Options& options) {
    // Keep the original five columns. Optional controls use the same runtime
    // setters as windowed play. Never accept state assignments in a recording.
    struct ReplaySegment {
        int frames, jump, interact;
        float x, y, aim_x{}, aim_y{};
        int group{};
        std::unordered_set<std::string> actions;
        bool held(const char* key) const { return actions.contains(key); }
        bool add(std::string action) {
            static const std::unordered_set<std::string> buttons = {
                "attack", "sprint", "reload", "aim", "guard", "throw", "melee",
                "walk", "flashlight", "target_lock", "dodge", "dash", "drop_through",
                "handbrake", "headlights", "reset_vehicle", "reverse", "teleport", "grab",
                "place_object", "reset_ar_session", "assign", "secondary"
            };
            if (action == "restart") action = "reload";
            const auto pos = action.find('=');
            if (pos == std::string::npos)
                return buttons.contains(action) && actions.insert(action).second;
            const auto key = action.substr(0, pos);
            if (!actions.insert(key).second) return false;
            std::istringstream value(action.substr(pos + 1));
            if (key == "group")
                return (value >> group) && value.eof() && group >= 1 && group <= 9;
            if (key != "aim_x" && key != "aim_y") return false;
            auto& axis = key == "aim_x" ? aim_x : aim_y;
            return (value >> axis) && value.eof() && std::isfinite(axis) && std::abs(axis) <= 1;
        }
        void apply(Runtime& runtime) const {
            runtime.set_input_axis(x, y);
            runtime.set_jump_pressed(jump != 0);
            runtime.set_interaction_actions(held("flashlight"), interact != 0);
            runtime.set_combat_actions(held("attack"), held("reload"), held("aim"));
            runtime.set_fighting_actions(held("attack"), held("guard"), held("throw"));
            runtime.set_gait_pressed(held("walk"), held("sprint"));
            runtime.set_melee_pressed(held("melee"));
            runtime.set_combat_mobility_actions(held("target_lock"), held("dodge"));
            runtime.set_platforming_actions(held("dash"), held("drop_through"));
            runtime.set_strategy_actions(held("secondary"));
            runtime.set_strategy_control_group(group, held("assign"));
            runtime.set_aim_axis(aim_x, aim_y);
            runtime.set_vehicle_controls(held("reverse") ? -1.0F : std::max(0.0F, y), std::max(0.0F, -y), x);
            runtime.set_vehicle_actions(held("handbrake"), held("headlights"), held("reset_vehicle"));
            runtime.set_xr_actions(held("teleport"), held("grab"));
            runtime.set_ar_actions(held("place_object"), held("reset_ar_session"));
        }
    };
    std::vector<ReplaySegment> replay;
    int replay_frames = 0;
    if (!options.input_replay.empty()) {
        std::error_code file_error;
        if (std::filesystem::file_size(options.input_replay, file_error) > 65536 || file_error) return 4;
        std::ifstream stream(options.input_replay);
        if (!stream) return 4;
        for (std::string line; std::getline(stream, line);) {
            ReplaySegment row{};
            std::string action;
            std::istringstream input(line);
            if (line.size() > 512 || replay.size() >= 512 ||
                !(input >> row.frames >> row.x >> row.y >> row.jump >> row.interact) ||
                row.frames < 1 || row.frames > 21600 - replay_frames ||
                !std::isfinite(row.x) || !std::isfinite(row.y) ||
                std::abs(row.x) > 1 || std::abs(row.y) > 1 || row.jump < 0 || row.jump > 1 ||
                row.interact < 0 || row.interact > 1) {
                std::cerr << "error: invalid native player input replay row\n";
                return 4;
            }
            while (input >> action) {
                if (!row.add(action)) {
                    std::cerr << "error: invalid or repeated native player input replay action\n";
                    return 4;
                }
            }
            replay_frames += row.frames;
            replay.push_back(row);
        }
        if (!replay_frames) return 4;
    }
    if (!options.log.empty()) {
        std::ofstream log_probe(options.log, std::ios::app);
        if (!log_probe) {
            std::cerr << "error: cannot write headless profile log: " << path_utf8(options.log) << '\n';
            return 4;
        }
    }
    Runtime runtime;
    runtime.set_success_trace_enabled(options.trace_graph);
    std::string error;
    if (!runtime.load_manifest(options.scene, error)) {
        std::cerr << path_utf8(options.scene) << ":1: error TC0001: " << error << '\n';
        return 2;
    }
    runtime.begin_play();
    for (const auto& name : options.replicated_variables)
        runtime.world().variables.try_emplace(name, 0.0);
    for (const auto& name : options.client_owned_entities)
        if (runtime.world().find_entity(name) == 0U) {
            std::cerr << "error: client-owned entity was not found in the runtime world: " << name << '\n';
            return 6;
        }
#if defined(TC_UDP_NETWORK_SUPPORTED)
    RootMotionNetworkProbe root_motion_network;
    if (!root_motion_network.initialize(options, error)) {
        std::cerr << "error: " << error << '\n';
        return 6;
    }
    if (!root_motion_network.configure_fractures(runtime.world(), options)) {
        std::cerr << "error: fracture replication requires authenticated play, Player, up to 8 fixed pieces, "
                     "no overlapping replicated entities or variables and no scene travel.\n";
        return 6;
    }
    root_motion_network.trace_fractures(runtime.world(), -1);
    const auto apply_network_travel = [&](const std::filesystem::path& scene_path,
                                          const std::string& expected_scene_id) {
        std::unordered_map<std::string, double> preserved_variables;
        for (const auto& name : options.replicated_variables) {
            const auto found = runtime.world().variables.find(name);
            preserved_variables[name] = found == runtime.world().variables.end() ? 0.0 : found->second;
        }
        if (!runtime.load_manifest(scene_path, error)) return false;
        if (!runtime.world().fractures.pieces.empty()) {
            error = "Travel into a replicated fracture scene requires a fresh session.";
            return false;
        }
        if (!expected_scene_id.empty() && runtime.world().scene_id != expected_scene_id) {
            error = "Network travel destination scene identity did not match authority.";
            return false;
        }
        runtime.begin_play();
        for (const auto& [name, value] : preserved_variables)
            runtime.world().variables[name] = value;
        for (const auto& name : options.client_owned_entities) {
            if (runtime.world().find_entity(name) == 0U) {
                error = "Network travel destination is missing client-owned entity: " + name;
                return false;
            }
        }
        return true;
    };
#endif
    std::size_t consumed_traces = 0;
    std::size_t consumed_events = 0;
    const int requested_frame_count = replay_frames ? replay_frames : (options.frames > 0 ? options.frames : 120);
    const bool timed_soak = options.soak_seconds > 0.0;
    const auto started = Clock::now();
    int completed_frames = 0;
    std::size_t replay_index = 0;
    int segment_end_frame = replay.empty() ? 0 : replay.front().frames;
    ReplayTracks tracks;
    const bool sample_replay = replay_frames > 0 && options.trace_graph && !options.debug_snapshot.empty();
    if (sample_replay) tracks.begin(runtime, replay_frames);
    std::ofstream vehicle_trace;
    if (!options.vehicle_trace.empty()) {
        if (runtime.world().vehicle_rigs.empty() || std::filesystem::exists(options.vehicle_trace)) {
            std::cerr << "Vehicle capture requires a physical vehicle rig and a new output path.\n";
            return 4;
        }
        vehicle_trace.open(options.vehicle_trace, std::ios::binary);
        if (!vehicle_trace) return 4;
    }
#if defined(_WIN32)
    std::optional<HiddenTarget> target;
    std::optional<tc::runtime::GpuRenderer> replay_renderer;
    if (options.capture_every > 0) {
        std::error_code ec;
        std::filesystem::create_directories(options.capture_directory, ec);
        if (ec) { std::cerr << "Cannot create replay capture directory: " << ec.message() << '\n'; return 4; }
        const int width = options.window_width, height = options.window_height;
        target.emplace(width, height, GetModuleHandleW(nullptr));
        replay_renderer.emplace(options.renderer);
        replay_renderer->set_vsync(false);
        replay_renderer->set_mesh_contact_diagnostic(options.mesh_contacts, options.all_mesh_frames);
        if (!target->window || !replay_renderer->initialize(target->window, width, height, error)) {
            std::cerr << "Cannot initialize replay renderer: " << error << '\n';
            return 4;
        }
    }
#endif
    while (timed_soak
               ? std::chrono::duration<double>(Clock::now() - started).count() < options.soak_seconds
               : completed_frames < requested_frame_count) {
        const int frame = completed_frames;
        if (!replay.empty()) {
            if (frame == segment_end_frame) segment_end_frame += replay[++replay_index].frames;
            replay[replay_index].apply(runtime);
        } else {
            runtime.set_input_axis(
            timed_soak ? ((frame / 120) % 2 == 0 ? 1.0F : 0.0F)
                       : (frame < requested_frame_count / 2 ? 1.0F : 0.0F),
            0.0F);
            runtime.set_jump_pressed(false);
        }
#if defined(TC_UDP_NETWORK_SUPPORTED)
        if (options.root_motion_server_target_port > 0 && options.network_travel_frame >= 0 &&
            frame == options.network_travel_frame) {
            if (!apply_network_travel(options.network_travel_scene, {})) {
                std::cerr << "error: authoritative network travel failed: " << error << '\n';
                return 6;
            }
            ++root_motion_network.travel_generation;
            ++root_motion_network.travel_events;
            root_motion_network.replicated_entity_states.clear();
        }
#endif
        const auto& physical_bindings = runtime.world().physical_animation_bindings;
        if (options.scripted_ragdoll && options.root_motion_client_port == 0 && !physical_bindings.empty()) {
            const auto player = runtime.world().find_entity("Player");
            if (frame == 30) runtime.enter_ragdoll(
                physical_bindings.front().skeleton_id, player, 0.2, 0.0);
            if (frame == 78) {
                const std::string clip = runtime.active_animation_id();
                runtime.recover_ragdoll(
                    physical_bindings.front().skeleton_id, 0.35, 0.45, clip, clip);
            }
        }
        runtime.tick(1.0F / 60.0F);
#if defined(TC_UDP_NETWORK_SUPPORTED)
        if (options.scripted_replicated_entity_lifecycle &&
            options.root_motion_server_target_port > 0) {
            for (std::size_t index = 0U; index < options.replicated_entities.size(); ++index) {
                const auto& name = options.replicated_entities[index];
                auto entity = runtime.world().find_entity(name);
                if (frame == 30 && entity == 0U) {
                    entity = runtime.world().create_entity(name);
                    const auto player = runtime.world().find_entity("Player");
                    const auto origin = player != 0U && runtime.world().transforms.contains(player)
                        ? runtime.world().transforms.at(player).position : tc::runtime::WorldVector3{};
                    runtime.world().transforms.at(entity).position = {
                        origin.x + 1.0 + static_cast<double>(index), 1.0, origin.z};
                }
                if (((frame > 30 && frame < 60) || (frame > 75 && frame < 90)) && entity != 0U)
                    runtime.world().transforms.at(entity).position.x += 0.05;
                if (frame == 60 && entity != 0U) {
                    const auto player = runtime.world().find_entity("Player");
                    const auto origin = player != 0U && runtime.world().transforms.contains(player)
                        ? runtime.world().transforms.at(player).position : tc::runtime::WorldVector3{};
                    runtime.world().transforms.at(entity).position = {
                        origin.x + std::max(25.0, options.replication_relevancy_radius + 10.0),
                        1.0, origin.z};
                }
                if (frame == 75 && entity != 0U) {
                    const auto player = runtime.world().find_entity("Player");
                    const auto origin = player != 0U && runtime.world().transforms.contains(player)
                        ? runtime.world().transforms.at(player).position : tc::runtime::WorldVector3{};
                    runtime.world().transforms.at(entity).position = {
                        origin.x + 1.0 + static_cast<double>(index), 1.0, origin.z};
                }
                if (frame == 90 && entity != 0U) runtime.world().destroy_entity(entity);
            }
        }
        if (options.root_motion_client_port > 0 && frame == 60) {
            const auto player = runtime.world().find_entity("Player");
            if (player != 0U) runtime.world().transforms.at(player).position.x += 3.0;
            for (const auto& name : options.replicated_variables)
                runtime.world().variables[name] += 25.0;
        }
        if (options.root_motion_server_target_port > 0) {
            const auto player = runtime.world().find_entity("Player");
            const tc::runtime::RagdollDiagnostic* diagnostic = physical_bindings.empty()
                ? nullptr : runtime.ragdoll_diagnostic(physical_bindings.front().skeleton_id);
            if (player != 0U) root_motion_network.send_authoritative(
                frame, runtime.world().transforms.at(player), runtime.world(),
                options.replicated_variables, options.replicated_entities,
                options.replication_relevancy_radius, diagnostic);
            if (root_motion_network.snapshot_failed) {
                std::cerr << "error: invalid authoritative snapshot or datagram larger than 4095 bytes.\n";
                return 6;
            }
            root_motion_network.receive_client_rpcs(
                frame, runtime.world(), options.allowed_client_variable_adds,
                options.client_owned_entities);
        } else if (options.root_motion_client_port > 0) {
            const auto player = runtime.world().find_entity("Player");
            if (player != 0U) root_motion_network.reconcile(
                runtime.world().transforms.at(player), runtime.world(), options.replicated_variables,
                options.replicated_entities);
            if (root_motion_network.pending_travel_generation >
                root_motion_network.applied_travel_generation) {
                if (options.network_travel_scene.empty() || !apply_network_travel(
                        options.network_travel_scene, root_motion_network.pending_travel_scene_id)) {
                    std::cerr << "error: client network travel failed: "
                              << (error.empty() ? "No matching packaged destination scene." : error) << '\n';
                    return 6;
                }
                root_motion_network.applied_travel_generation =
                    root_motion_network.pending_travel_generation;
                ++root_motion_network.travel_events;
                root_motion_network.replicated_entity_states.clear();
            }
            if (frame >= 60)
                root_motion_network.advance_scripted_rpcs(
                    frame, options.allowed_client_variable_adds, options.client_owned_entities);
        }
#endif
        if (sample_replay) tracks.capture(runtime);
        if (vehicle_trace.is_open()) {
            for (const auto& entry : runtime.world().vehicle_rigs) {
                write_vehicle_sample(vehicle_trace, runtime, entry.first, frame + 1);
                vehicle_trace << '\n';
            }
            if (!vehicle_trace) return 4;
        }
        // Render every simulated tick so history, camera, HUD, FX and skinning
        // follow the same sequence as play. Only requested samples read back.
        const tc::runtime::GpuRenderer* rendered = nullptr;
        double render_ms = 0.0;
#if defined(_WIN32)
        if (replay_renderer) {
            const bool capture = (frame + 1) % options.capture_every == 0 || frame + 1 == replay_frames;
            std::filesystem::path path;
            if (capture) path = capture_path_for_frame(options, frame + 1);
            const auto before_render = Clock::now();
            if (IsWindowVisible(target->window) ||
                !replay_renderer->render(runtime.world(), error, capture ? &path : nullptr)) {
                std::cerr << "Render failed at replay frame " << frame + 1 << ": " << error << '\n';
                return 4;
            }
            render_ms = std::chrono::duration<double, std::milli>(Clock::now() - before_render).count();
            rendered = &*replay_renderer;
        }
#endif
        append_profile(options, runtime, frame, rendered, 0.0, 1.0 / 60.0, render_ms);
        append_traces(options, runtime, consumed_traces);
        if (options.trace_graph) {
            record_water(std::cout,runtime,frame,false);
            while (const auto* event = next_player_event(runtime, consumed_events))
                std::cout << "TC_EVENT " << *event << '\n';
        }
        if (options.network_frame_pacing_ms > 0)
            std::this_thread::sleep_for(std::chrono::milliseconds(options.network_frame_pacing_ms));
        ++completed_frames;
    }
    const double elapsed_seconds = std::chrono::duration<double>(Clock::now() - started).count();
    if (vehicle_trace.is_open()) {
        vehicle_trace.close();
        if (!vehicle_trace) return 4;
    }
    if (!options.debug_snapshot.empty() && !write_debug_snapshot(options, runtime, completed_frames, &tracks))
        return 4;
#if defined(TC_UDP_NETWORK_SUPPORTED)
    if (options.root_motion_server_target_port > 0) {
        std::cout << "TC_ROOT_MOTION_SERVER_OK packets=" << root_motion_network.packets
                  << " latest_ragdoll_phase=" << root_motion_network.latest_ragdoll_phase
                  << " replicated_variables=" << options.replicated_variables.size()
                  << " rpc_requests=" << root_motion_network.rpc_requests_received
                  << " rpc_accepted=" << root_motion_network.rpc_requests_accepted
                  << " rpc_duplicate_rejected=" << root_motion_network.rpc_duplicates_rejected
                  << " rpc_unauthorized_rejected=" << root_motion_network.rpc_unauthorized_rejected
                  << " rpc_unowned_rejected=" << root_motion_network.rpc_unowned_rejected
                  << " rpc_invalid_rejected=" << root_motion_network.rpc_invalid_rejected
                  << " rpc_reconnects_accepted=" << root_motion_network.rpc_reconnects_accepted
                  << " authenticated=" << (!root_motion_network.session_token.empty() ? 1 : 0)
                  << " auth_rejected=" << root_motion_network.authentication_rejected
                  << " travel_events=" << root_motion_network.travel_events
                  << " travel_generation=" << root_motion_network.travel_generation
                  << " scene_id=" << std::quoted(runtime.world().scene_id)
                  << " replicated_state_hash=" << RootMotionNetworkProbe::replicated_state_hash(
                         runtime.world(), options.replicated_variables,
                         options.replicated_entities) << '\n';
        if (root_motion_network.packets < completed_frames) return 6;
        if (!options.allowed_client_variable_adds.empty() &&
            (root_motion_network.rpc_requests_accepted <
                 static_cast<int>(options.allowed_client_variable_adds.size()) ||
             root_motion_network.rpc_duplicates_rejected <
                 static_cast<int>(options.allowed_client_variable_adds.size()) ||
             root_motion_network.rpc_unauthorized_rejected < 1 ||
             root_motion_network.rpc_unowned_rejected < 1))
            return 6;
        if (!options.network_travel_scene.empty() &&
            (root_motion_network.travel_events < 1 || root_motion_network.travel_generation < 1))
            return 6;
    }
    if (options.root_motion_client_port > 0) {
        const int minimum_delivery_frames = static_cast<int>(
            static_cast<double>(completed_frames) * options.network_minimum_delivery_ratio);
        std::cout << "TC_ROOT_MOTION_CLIENT_OK packets=" << root_motion_network.packets
                  << " corrections=" << root_motion_network.corrections
                  << " latest_frame=" << root_motion_network.latest_frame
                  << " worst_error=" << root_motion_network.worst_error
                  << " ragdoll_phase_changes=" << root_motion_network.ragdoll_phase_changes
                  << " latest_ragdoll_phase=" << root_motion_network.latest_ragdoll_phase
                  << " replicated_values=" << root_motion_network.replicated_values
                  << " variable_corrections=" << root_motion_network.variable_corrections
                  << " rpc_datagrams_sent=" << root_motion_network.rpc_datagrams_sent
                  << " rpc_retries_sent=" << root_motion_network.rpc_retries_sent
                  << " rpc_acknowledgements=" << root_motion_network.rpc_acknowledgements
                  << " authenticated=" << (!root_motion_network.session_token.empty() ? 1 : 0)
                  << " auth_rejected=" << root_motion_network.authentication_rejected
                  << " minimum_delivery_ratio=" << options.network_minimum_delivery_ratio
                  << " travel_events=" << root_motion_network.travel_events
                  << " travel_generation=" << root_motion_network.applied_travel_generation
                  << " scene_id=" << std::quoted(runtime.world().scene_id)
                  << " replicated_entity_spawns=" << root_motion_network.replicated_entity_spawns
                  << " replicated_entity_transforms=" << root_motion_network.replicated_entity_transforms
                  << " replicated_entity_despawns=" << root_motion_network.replicated_entity_despawns
                  << " replicated_entity_authoritative_despawns="
                  << root_motion_network.replicated_entity_authoritative_despawns
                  << " replicated_entity_relevancy_despawns="
                  << root_motion_network.replicated_entity_relevancy_despawns
                  << " replicated_state_hash=" << RootMotionNetworkProbe::replicated_state_hash(
                         runtime.world(), options.replicated_variables,
                         options.replicated_entities) << '\n';
        if (root_motion_network.packets < minimum_delivery_frames || root_motion_network.corrections < 1 ||
            root_motion_network.latest_frame < minimum_delivery_frames) return 6;
        if (options.scripted_ragdoll &&
            (root_motion_network.ragdoll_phase_changes < 4 || root_motion_network.latest_ragdoll_phase != 0))
            return 6;
        if (!options.replicated_variables.empty() &&
            (root_motion_network.replicated_values < minimum_delivery_frames ||
             root_motion_network.variable_corrections < 1))
            return 6;
        if (!options.allowed_client_variable_adds.empty() &&
            (root_motion_network.rpc_datagrams_sent <
                 static_cast<int>(options.allowed_client_variable_adds.size() * 2U + 2U) ||
             root_motion_network.rpc_acknowledgements <
                 static_cast<int>(options.allowed_client_variable_adds.size())))
            return 6;
        if (!options.network_travel_scene.empty() &&
            (root_motion_network.travel_events < 1 ||
             root_motion_network.applied_travel_generation < 1))
            return 6;
        if (options.scripted_replicated_entity_lifecycle &&
            (root_motion_network.replicated_entity_spawns <
                 static_cast<int>(options.replicated_entities.size()) ||
             root_motion_network.replicated_entity_despawns <
                 static_cast<int>(options.replicated_entities.size()) ||
             root_motion_network.replicated_entity_transforms <
                 static_cast<int>(options.replicated_entities.size() * 10U)))
            return 6;
        if (options.scripted_replicated_entity_lifecycle &&
            options.replication_relevancy_radius > 0.0 &&
            (root_motion_network.replicated_entity_spawns <
                 static_cast<int>(options.replicated_entities.size() * 2U) ||
             root_motion_network.replicated_entity_authoritative_despawns <
                 static_cast<int>(options.replicated_entities.size()) ||
             root_motion_network.replicated_entity_relevancy_despawns <
                 static_cast<int>(options.replicated_entities.size())))
            return 6;
    }
#endif
    if (!options.verify_save_roundtrip.empty()) {
        const auto player = runtime.world().find_entity("Player");
        const auto original = runtime.world().transforms.find(player);
        if (player == 0U || original == runtime.world().transforms.end()) {
            std::cerr << "error: save roundtrip requires a Player transform\n";
            return 5;
        }
        if (!runtime.save(options.verify_save_roundtrip, error)) {
            std::cerr << "error: " << error << '\n';
            return 5;
        }
        Runtime restored;
        if (!restored.load_manifest(options.scene, error)) {
            std::cerr << "error: save roundtrip could not load scene: " << error << '\n';
            return 5;
        }
        restored.begin_play();
        if (!restored.load_save(options.verify_save_roundtrip, error)) {
            std::cerr << "error: save roundtrip could not load save: " << error << '\n';
            return 5;
        }
        const auto restored_player = restored.world().find_entity("Player");
        const auto loaded = restored.world().transforms.find(restored_player);
        const auto expected = original->second.position;
        if (restored_player == 0U || loaded == restored.world().transforms.end()
            || std::abs(loaded->second.position.x - expected.x) > 1.0e-9
            || std::abs(loaded->second.position.y - expected.y) > 1.0e-9
            || std::abs(loaded->second.position.z - expected.z) > 1.0e-9) {
            std::cerr << "error: Player position changed during save roundtrip\n";
            return 5;
        }
        std::cout << "TC_SAVE_ROUNDTRIP_OK player=" << restored.world().name(restored_player) << '\n';
        const auto legacy_path = sidecar_path(options.verify_save_roundtrip, ".legacy-v1");
        {
            std::ofstream legacy(legacy_path, std::ios::binary | std::ios::trunc);
            legacy << std::setprecision(17) << "TCSAVE\t1\nPOS\tPlayer\t"
                   << expected.x << '\t' << expected.y << '\t' << expected.z << '\n';
            if (!legacy) {
                std::cerr << "error: could not write legacy save fixture\n";
                return 5;
            }
        }
        Runtime migrated;
        if (!migrated.load_manifest(options.scene, error)) {
            std::cerr << "error: legacy migration could not load scene: " << error << '\n';
            return 5;
        }
        migrated.begin_play();
        if (!migrated.load_save(legacy_path, error)) {
            std::cerr << "error: legacy migration could not load v1 save: " << error << '\n';
            return 5;
        }
        const auto migrated_player = migrated.world().find_entity("Player");
        const auto migrated_position = migrated.world().transforms.find(migrated_player);
        if (migrated_player == 0U || migrated_position == migrated.world().transforms.end()
            || std::abs(migrated_position->second.position.x - expected.x) > 1.0e-9
            || std::abs(migrated_position->second.position.y - expected.y) > 1.0e-9
            || std::abs(migrated_position->second.position.z - expected.z) > 1.0e-9) {
            std::cerr << "error: legacy save changed Player position\n";
            return 5;
        }
        const auto migrated_path = sidecar_path(options.verify_save_roundtrip, ".migrated-v3");
        if (!migrated.save(migrated_path, error)) {
            std::cerr << "error: legacy migration could not write v3 save: " << error << '\n';
            return 5;
        }
        std::ifstream upgraded(migrated_path, std::ios::binary);
        std::string header;
        if (!std::getline(upgraded, header) || header != "TCSAVE\t3") {
            std::cerr << "error: legacy save did not upgrade to v3\n";
            return 5;
        }
        std::cout << "TC_SAVE_LEGACY_MIGRATION_OK from=1 to=3\n";
        const auto legacy_v2_path = sidecar_path(options.verify_save_roundtrip, ".legacy-v2");
        {
            std::ofstream legacy_v2(legacy_v2_path, std::ios::binary | std::ios::trunc);
            legacy_v2 << std::setprecision(17) << "TCSAVE\t2\nBODY\tPlayer\t"
                      << expected.x << '\t' << expected.y << '\t' << expected.z
                      << "\t0\t0\t0\t1\t1\t1\t0\t0\t0\t0\t0\t0\n";
        }
        Runtime migrated_v2;
        if (!migrated_v2.load_manifest(options.scene, error)) {
            std::cerr << "error: v2 migration could not load scene: " << error << '\n';
            return 5;
        }
        migrated_v2.begin_play();
        if (!migrated_v2.load_save(legacy_v2_path, error)
            || std::abs(migrated_v2.world().transforms.at(migrated_v2.world().find_entity("Player")).position.x - expected.x) > 1.0e-9) {
            std::cerr << "error: v2 migration could not restore Player state\n";
            return 5;
        }
        const auto upgraded_v2_path = sidecar_path(options.verify_save_roundtrip, ".v2-migrated-v3");
        if (!migrated_v2.save(upgraded_v2_path, error)) {
            std::cerr << "error: v2 migration could not write v3 save: " << error << '\n';
            return 5;
        }
        std::cout << "TC_SAVE_LEGACY_MIGRATION_OK from=2 to=3\n";
        const auto malformed_legacy_path = sidecar_path(options.verify_save_roundtrip, ".legacy-malformed");
        std::filesystem::remove(sidecar_path(malformed_legacy_path, ".tmp"));
        std::filesystem::remove(sidecar_path(malformed_legacy_path, ".bak"));
        for (const auto& payload : std::array<std::string_view, 3>{
                 "TCSAVE\t1\nPOS\tPlayer\tnan\t0\t0\n",
                 "TCSAVE\t2\nUNKNOWN\tPlayer\t0\n",
                 "TCSAVE\t2\nBODY\tPlayer\t0"}) {
            {
                std::ofstream invalid(malformed_legacy_path, std::ios::binary | std::ios::trunc);
                invalid << payload;
                if (!invalid) return 5;
            }
            Runtime legacy_probe;
            if (!legacy_probe.load_manifest(options.scene, error)) return 5;
            legacy_probe.begin_play();
            const auto probe_id = legacy_probe.world().find_entity("Player");
            const double original_x = legacy_probe.world().transforms.at(probe_id).position.x;
            if (legacy_probe.load_save(malformed_legacy_path, error) ||
                std::abs(legacy_probe.world().transforms.at(probe_id).position.x - original_x) > 1.0e-9) {
                std::cerr << "error: malformed legacy save was accepted or changed Player state\n";
                return 5;
            }
        }
        std::cout << "TC_SAVE_LEGACY_MALFORMED_REJECTED cases=3\n";
        std::filesystem::copy_file(options.verify_save_roundtrip,
            sidecar_path(malformed_legacy_path, ".bak"),
            std::filesystem::copy_options::overwrite_existing);
        Runtime legacy_backup_probe;
        if (!legacy_backup_probe.load_manifest(options.scene, error)) return 5;
        legacy_backup_probe.begin_play();
        if (!legacy_backup_probe.load_save(malformed_legacy_path, error) ||
            error != "Recovered previous TC save game from backup" ||
            std::abs(legacy_backup_probe.world().transforms.at(
                legacy_backup_probe.world().find_entity("Player")).position.x - expected.x) > 1.0e-9) {
            std::cerr << "error: malformed legacy primary did not recover valid backup\n";
            return 5;
        }
        std::cout << "TC_SAVE_LEGACY_BACKUP_RECOVERED\n";
        const auto corrupt_path = sidecar_path(options.verify_save_roundtrip, ".corrupt");
        {
            std::ofstream corrupt(corrupt_path, std::ios::binary | std::ios::trunc);
            corrupt << "TCSAVE\t999\nPOS\tPlayer\t0\t0\t0\n";
        }
        std::string corrupt_error;
        if (migrated.load_save(corrupt_path, corrupt_error)
            || std::abs(migrated.world().transforms.at(migrated_player).position.x - expected.x) > 1.0e-9) {
            std::cerr << "error: malformed save was accepted or changed Player state\n";
            return 5;
        }
        std::cout << "TC_SAVE_CORRUPTION_REJECTED\n";
        const auto recovery_path = sidecar_path(options.verify_save_roundtrip, ".recovery");
        if (!runtime.save(recovery_path, error)) {
            std::cerr << "error: recovery fixture could not write initial save: " << error << '\n';
            return 5;
        }
        runtime.world().transforms.at(player).position.x += 3.0;
        if (!runtime.save(recovery_path, error)) {
            std::cerr << "error: recovery fixture could not write replacement save: " << error << '\n';
            return 5;
        }
        std::string semantic_body;
        {
            std::ifstream source(recovery_path, std::ios::binary);
            semantic_body.assign(std::istreambuf_iterator<char>(source), std::istreambuf_iterator<char>());
        }
        const auto checksum_start = semantic_body.rfind("CHECKSUM\t");
        const auto player_body_start = semantic_body.find("BODY\tPlayer\t");
        if (checksum_start == std::string::npos || player_body_start == std::string::npos) {
            std::cerr << "error: recovery fixture has no checksummed Player body\n";
            return 5;
        }
        semantic_body.resize(checksum_start);
        const auto number_start = player_body_start + std::string("BODY\tPlayer\t").size();
        const auto number_end = semantic_body.find('\t', number_start);
        semantic_body.replace(number_start, number_end - number_start, "nan");
        std::uint64_t semantic_checksum = 1469598103934665603ULL;
        for (const unsigned char byte : semantic_body)
            semantic_checksum = (semantic_checksum ^ byte) * 1099511628211ULL;
        std::ostringstream semantic_checksum_text;
        semantic_checksum_text << std::hex << std::setw(16) << std::setfill('0') << semantic_checksum;
        const std::string semantic_payload = semantic_body + "CHECKSUM\t" + semantic_checksum_text.str() + '\n';
        {
            std::ofstream malformed(corrupt_path, std::ios::binary | std::ios::trunc);
            malformed << semantic_payload;
        }
        if (migrated.load_save(corrupt_path, error)
            || std::abs(migrated.world().transforms.at(migrated_player).position.x - expected.x) > 1.0e-9) {
            std::cerr << "error: checksummed non-finite save was accepted or changed Player state\n";
            return 5;
        }
        std::cout << "TC_SAVE_SEMANTIC_REJECTED\n";
        {
            std::ofstream malformed(recovery_path, std::ios::binary | std::ios::trunc);
            malformed << semantic_payload;
        }
        Runtime semantic_recovered;
        if (!semantic_recovered.load_manifest(options.scene, error)) return 5;
        semantic_recovered.begin_play();
        if (!semantic_recovered.load_save(recovery_path, error)
            || error != "Recovered previous TC save game from backup"
            || std::abs(semantic_recovered.world().transforms.at(
                semantic_recovered.world().find_entity("Player")).position.x - expected.x) > 1.0e-9) {
            std::cerr << "error: checksummed malformed save did not recover prior Player state\n";
            return 5;
        }
        std::cout << "TC_SAVE_SEMANTIC_RECOVERED\n";
        {
            std::ofstream torn(recovery_path, std::ios::binary | std::ios::trunc);
            torn << "TCSAVE\t3\nBODY\tPlayer\t0\n";
        }
        Runtime recovered;
        if (!recovered.load_manifest(options.scene, error)) {
            std::cerr << "error: recovery fixture could not load scene: " << error << '\n';
            return 5;
        }
        recovered.begin_play();
        if (!recovered.load_save(recovery_path, error)
            || error != "Recovered previous TC save game from backup"
            || std::abs(recovered.world().transforms.at(recovered.world().find_entity("Player")).position.x - expected.x) > 1.0e-9) {
            std::cerr << "error: incomplete save did not recover prior Player state\n";
            return 5;
        }
        std::cout << "TC_SAVE_PARTIAL_WRITE_RECOVERED\n";
        const auto pending_path = sidecar_path(options.verify_save_roundtrip, ".pending");
        std::filesystem::remove(pending_path);
        std::filesystem::remove(sidecar_path(pending_path, ".bak"));
        std::filesystem::copy_file(options.verify_save_roundtrip,
            sidecar_path(pending_path, ".tmp"),
            std::filesystem::copy_options::overwrite_existing);
        Runtime pending_recovered;
        if (!pending_recovered.load_manifest(options.scene, error)) return 5;
        pending_recovered.begin_play();
        if (!pending_recovered.load_save(pending_path, error) ||
            error != "Recovered pending TC save game from temporary file" ||
            std::abs(pending_recovered.world().transforms.at(
                pending_recovered.world().find_entity("Player")).position.x - expected.x) > 1.0e-9) {
            std::cerr << "error: valid pending save was not recovered\n";
            return 5;
        }
        std::cout << "TC_SAVE_PENDING_WRITE_RECOVERED\n";
        const auto rotation_path = sidecar_path(options.verify_save_roundtrip, ".rotation");
        std::filesystem::remove(rotation_path);
        std::filesystem::remove(sidecar_path(rotation_path, ".bak"));
        runtime.world().variables["save_rotation_marker"] = 1.0F;
        if (!runtime.save(rotation_path, error)) return 5;
        runtime.world().variables["save_rotation_marker"] = 2.0F;
        if (!runtime.save(rotation_path, error)) return 5;
        {
            std::ofstream damaged(rotation_path, std::ios::binary | std::ios::trunc);
            damaged << semantic_payload;
        }
        runtime.world().variables["save_rotation_marker"] = 3.0F;
        if (!runtime.save(rotation_path, error)) return 5;
        Runtime rotation_probe;
        if (!rotation_probe.load_manifest(options.scene, error)) return 5;
        rotation_probe.begin_play();
        if (!rotation_probe.load_save(sidecar_path(rotation_path, ".bak"), error) ||
            rotation_probe.world().variables["save_rotation_marker"] != 1.0F ||
            !rotation_probe.load_save(rotation_path, error) ||
            rotation_probe.world().variables["save_rotation_marker"] != 3.0F) {
            std::cerr << "error: checksum-valid malformed primary replaced the valid save backup\n";
            return 5;
        }
        std::cout << "TC_SAVE_BACKUP_PRESERVED\n";
    }
    for (const auto& trace : runtime.debug_trace()) std::cout << trace << '\n';
    if (options.trace_graph) {
        const auto player = runtime.world().find_entity("Player");
        const auto player_transform = runtime.world().transforms.find(player);
        if (player != 0U && player_transform != runtime.world().transforms.end()) {
            const auto& position = player_transform->second.position;
            std::cout << "TC_PLAYER_FINAL_PLAYER x=" << position.x
                      << " y=" << position.y
                      << " z=" << position.z
                      << " yaw=" << player_transform->second.rotation.y << '\n';
        }
    }
    if (timed_soak)
        std::cout << "TC_SOAK_COMPLETE seconds=" << elapsed_seconds
                  << " requested_seconds=" << options.soak_seconds
                  << " frames=" << completed_frames << '\n';
    std::cout << "TC_PLAYER_OK frames=" << completed_frames
              << " entities=" << runtime.world().entities().size()
              << " events=" << runtime.world().events.size() << '\n';
    return 0;
}

#if defined(_WIN32)

struct WindowState {
    explicit WindowState(tc::runtime::RenderBackend backend):gpu(backend){}
    Runtime runtime;
    Options options;
    float ui_scale{1.0F};
    Clock::time_point previous{Clock::now()};
    Clock::time_point started{Clock::now()};
    int frame{0};
    int debug_timer_count{0};
    bool debug_paused{false};
    bool window_minimized{false};
    bool debug_step_pending{false};
    bool debug_breakpoint_fired{false};
    int debug_presented_frame{-1};
    bool debug_paused_screenshot_written{false};
    std::size_t played_events{0};
    std::size_t logged_traces{0};
    bool screenshot_written{false};
    bool render_failed{false};
    int gamepad_index{-1};
    int second_gamepad_index{-1};
    bool second_player_joined{false};
    int focused_ui_button{-1};
    std::string pending_rebind_action;
    std::filesystem::path input_profile;
    std::filesystem::path audio_profile;
    std::filesystem::path save_dir;
    std::string ui_status_original;
    int ui_status_expires_at{-1};
    std::uint16_t previous_gamepad_buttons{0};
    std::uint16_t suppressed_owner_buttons{0};
    bool awaiting_owner_stick_neutral{false};
    bool gamepad_was_connected{false};
    bool gamepad_input_was_lost{false};
    bool mouse_look_active{false};
    bool primary_action_pressed{false};
    bool secondary_action_pressed{false};
    bool target_lock_pressed{false};
    float mouse_wheel_delta{0.0F};
    int mouse_last_x{0};
    int mouse_last_y{0};
    float camera_yaw_degrees{0.0F};
    float camera_pitch_degrees{0.0F};
    std::array<bool, 256> pressed_keys{};
    std::array<bool, 256> previous_pressed_keys{};
    bool crouch_toggled{false};
    bool crawl_toggled{false};
    tc::runtime::AudioMixer audio;
    std::string restart_audio_source;
    bool audio_restart_requested{false};
    bool audio_restart_replayed{false};
    tc::runtime::GpuRenderer gpu;
};

bool present_debug_inspector(WindowState& state, HWND window, std::string& error) {
    if (!state.gpu.ready()) return true;
    auto& world = state.runtime.world();
    std::ostringstream details;
    details << "PAUSED  |  Frame " << state.frame << "  |  F10 resume  F11 step  F9 snapshot\n"
            << "Entities: " << world.entities().size() << "   Events: " << world.events.size();
    const auto player = world.find_entity("Player");
    if (const auto found = world.transforms.find(player); player != 0U && found != world.transforms.end()) {
        details << std::fixed << std::setprecision(2) << "\nPlayer: "
                << found->second.position.x << ", " << found->second.position.y << ", "
                << found->second.position.z;
    }
    const auto original_size = world.ui_widgets.size();
    RECT client{};
    GetClientRect(window, &client);
    const float panel_width = std::max(200.0F, std::min(500.0F, static_cast<float>(client.right - 40)));
    tc::runtime::World::UiWidget panel;
    panel.id = "__tc_debug_inspector_panel";
    panel.type = "panel";
    panel.responsive_layout = true;
    panel.anchor_x = panel.anchor_y = 1.0F;
    panel.pivot_x = panel.pivot_y = 1.0F;
    panel.offset_x = panel.offset_y = -20.0F;
    panel.layout_width = panel_width;
    panel.layout_height = 150.0F;
    world.ui_widgets.push_back(panel);
    tc::runtime::World::UiWidget label;
    label.id = "__tc_debug_inspector_text";
    label.type = "text";
    label.text = details.str();
    label.accessible_name = "Paused runtime inspector";
    label.responsive_layout = true;
    label.parent_id = panel.id;
    label.offset_x = 18.0F;
    label.offset_y = 15.0F;
    label.layout_width = panel_width - 36.0F;
    label.layout_height = 125.0F;
    world.ui_widgets.push_back(label);
    const auto* capture = state.debug_paused_screenshot_written ||
        state.options.debug_paused_screenshot.empty() ? nullptr : &state.options.debug_paused_screenshot;
    const bool rendered = state.gpu.render(world, error, capture);
    world.ui_widgets.resize(original_size);
    if (rendered && capture != nullptr) state.debug_paused_screenshot_written = true;
    return rendered;
}

std::filesystem::path default_input_profile(const std::filesystem::path& scene) {
    wchar_t local_data[32768]{};
    const DWORD length = GetEnvironmentVariableW(L"LOCALAPPDATA", local_data, 32768);
    if (length == 0 || length >= 32768) return {};
    const auto utf8_key = std::filesystem::absolute(scene).lexically_normal().generic_u8string();
    std::string key(utf8_key.begin(), utf8_key.end());
    std::transform(key.begin(), key.end(), key.begin(), [](unsigned char value) {
        return static_cast<char>(value >= 'A' && value <= 'Z' ? value + ('a' - 'A') : value);
    });
    std::uint64_t hash = 1469598103934665603ULL;
    for (const unsigned char value : key) hash = (hash ^ value) * 1099511628211ULL;
    std::ostringstream name;
    name << std::hex << std::setw(16) << std::setfill('0') << hash << ".tcinput";
    return std::filesystem::path(local_data) / L"TechConnector" / L"TCPlayer" /
           L"profiles" / name.str();
}

std::filesystem::path default_scene_profile(const std::filesystem::path& scene,
                                            const std::string& scene_id,
                                            const std::string& extension) {
    auto legacy = default_input_profile(scene);
    if (legacy.empty()) return {};
    if (scene_id.empty()) {
        legacy.replace_extension(extension);
        return legacy;
    }
    return legacy.parent_path() / (scene_id + extension);
}

std::filesystem::path default_save_dir(const std::filesystem::path& scene,
                                       const std::string& scene_id) {
    const auto profile = default_input_profile(scene);
    if (profile.empty()) return {};
    return profile.parent_path().parent_path() / L"saves" /
           (scene_id.empty() ? profile.stem() : std::filesystem::path(scene_id));
}

std::filesystem::path windowed_save_path(const WindowState& state) {
    const auto& slot = state.runtime.world().save_slot;
    if (state.save_dir.empty() || slot.empty() || slot.size() > 64 ||
        !std::all_of(slot.begin(), slot.end(), [](unsigned char character) {
            return std::isalnum(character) || character == '_' || character == '-';
        })) return {};
    std::string upper = slot;
    std::transform(upper.begin(), upper.end(), upper.begin(), [](unsigned char character) {
        return static_cast<char>(std::toupper(character));
    });
    if (upper == "CON" || upper == "PRN" || upper == "AUX" || upper == "NUL" ||
        (upper.size() == 4 && (upper.starts_with("COM") || upper.starts_with("LPT")) &&
         upper[3] >= '1' && upper[3] <= '9')) return {};
    return state.save_dir / (slot + ".tcsave");
}

void set_ui_status(WindowState& state, std::string_view message) {
    for (auto& widget : state.runtime.world().ui_widgets) {
        if (widget.id != "objective" || widget.type != "text") continue;
        if (state.ui_status_original.empty()) state.ui_status_original = widget.text;
        widget.text = std::string(message);
        state.ui_status_expires_at = state.frame + 180;
        std::cout << "TC_UI_STATUS text=" << message << '\n';
        break;
    }
}

bool save_windowed_game(WindowState& state, std::string_view source) {
    const auto path = windowed_save_path(state);
    if (path.empty()) {
        std::cerr << "TC_SAVE_FAILED source=" << source << " reason=invalid_save_location\n";
        set_ui_status(state, "Save failed");
        return false;
    }
    std::error_code filesystem_error;
    std::filesystem::create_directories(tc::runtime::save_io_path(path.parent_path()), filesystem_error);
    if (filesystem_error) {
        std::cerr << "TC_SAVE_FAILED source=" << source << " reason=create_directory_failed\n";
        set_ui_status(state, "Save failed");
        return false;
    }
    std::string error;
    if (!state.runtime.save(path, error)) {
        std::cerr << "TC_SAVE_FAILED source=" << source << " reason=" << error << '\n';
        set_ui_status(state, "Save failed");
        return false;
    }
    std::cout << "TC_SAVE_WRITTEN source=" << source << " path=" << path_utf8(path) << '\n';
    set_ui_status(state, "Saved");
    return true;
}

void update_rebind_labels(WindowState& state);

bool load_windowed_game(WindowState& state, std::string_view source) {
    const auto path = windowed_save_path(state);
    if (path.empty()) {
        std::cerr << "TC_LOAD_FAILED source=" << source << " reason=invalid_save_location\n";
        set_ui_status(state, "Load failed");
        return false;
    }
    std::string error;
    bool migration_failed = false;
    if (!state.runtime.load_save(path, error)) {
        const auto io_path = tc::runtime::save_io_path(path);
        const bool new_save_exists = std::filesystem::exists(io_path) ||
            std::filesystem::exists(sidecar_path(io_path, ".tmp")) ||
            std::filesystem::exists(sidecar_path(io_path, ".bak"));
        if (new_save_exists || !state.options.save_dir.empty() ||
            state.runtime.world().scene_id.empty()) {
            std::cerr << "TC_LOAD_FAILED source=" << source << " reason=" << error << '\n';
            set_ui_status(state, "Load failed");
            return false;
        }
        const auto legacy_directory = default_save_dir(state.options.scene, "");
        const auto legacy_path = legacy_directory / path.filename();
        const auto content_path = state.options.scene.parent_path() / path.filename();
        std::filesystem::path migrated_from;
        for (const auto& candidate : {legacy_path, content_path}) {
            if (candidate == path || !std::filesystem::exists(tc::runtime::save_io_path(candidate))) continue;
            if (state.runtime.load_save(candidate, error)) { migrated_from = candidate; break; }
        }
        if (migrated_from.empty()) {
            std::cerr << "TC_LOAD_FAILED source=" << source << " reason=" << error << '\n';
            set_ui_status(state, "Load failed");
            return false;
        }
        if (!save_windowed_game(state, "migration")) {
            migration_failed = true;
            std::cerr << "TC_SAVE_MIGRATION_FAILED from=" << path_utf8(migrated_from) << '\n';
        } else {
            std::cout << "TC_SAVE_MIGRATED from=" << path_utf8(migrated_from) << '\n';
        }
    } else if (!error.empty()) {
        std::cout << "TC_SAVE_RECOVERED source=" << source << " reason=" << error << '\n';
    }
    std::cout << "TC_SAVE_LOADED source=" << source << " path=" << path_utf8(path) << '\n';
    update_rebind_labels(state);
    set_ui_status(state, migration_failed ? "Upgrade failed" : "Loaded");
    return true;
}

bool write_input_profile(const std::filesystem::path& path,
                         const tc::runtime::GamepadBindings& bindings, std::string& error) {
    if (path.empty()) { error = "No writable input-profile path is configured."; return false; }
    const auto payload = tc::runtime::encode_gamepad_profile(bindings);
    if (payload.empty()) { error = "Gamepad bindings are invalid."; return false; }
    const auto io_path = tc::runtime::save_io_path(path);
    std::error_code filesystem_error;
    std::filesystem::create_directories(io_path.parent_path(), filesystem_error);
    if (filesystem_error) { error = "Could not create input-profile directory."; return false; }
    const auto temporary = sidecar_path(io_path, ".tmp");
    {
        std::ofstream stream(temporary, std::ios::binary | std::ios::trunc);
        stream << payload;
        stream.flush();
        if (!stream) { error = "Could not write temporary input profile."; return false; }
    }
    const auto backup = sidecar_path(io_path, ".bak");
    if (std::filesystem::is_regular_file(io_path, filesystem_error)) {
        std::ifstream existing(io_path, std::ios::binary);
        const std::string previous(std::istreambuf_iterator<char>{existing}, std::istreambuf_iterator<char>{});
        tc::runtime::GamepadBindings previous_bindings{};
        if (previous.size() <= 16384 && tc::runtime::decode_gamepad_profile(previous, previous_bindings)) {
            std::filesystem::copy_file(io_path, backup,
                std::filesystem::copy_options::overwrite_existing, filesystem_error);
            if (filesystem_error) {
                std::filesystem::remove(temporary);
                error = "Could not preserve previous input profile: " + filesystem_error.message();
                return false;
            }
        }
    }
    if (!MoveFileExW(temporary.c_str(), io_path.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) {
        std::filesystem::remove(temporary, filesystem_error);
        error = "Could not atomically replace input profile.";
        return false;
    }
    error.clear();
    return true;
}

bool read_input_profile(const std::filesystem::path& path,
                        tc::runtime::GamepadBindings& bindings, std::string& error) {
    const auto io_path = tc::runtime::save_io_path(path);
    auto read_candidate = [&bindings](const std::filesystem::path& candidate) {
        std::error_code filesystem_error;
        const auto size = std::filesystem::file_size(candidate, filesystem_error);
        if (filesystem_error || size == 0 || size > 16384) return false;
        std::ifstream stream(candidate, std::ios::binary);
        std::string payload(static_cast<std::size_t>(size), '\0');
        stream.read(payload.data(), static_cast<std::streamsize>(size));
        return static_cast<bool>(stream) && tc::runtime::decode_gamepad_profile(payload, bindings);
    };
    if (read_candidate(io_path)) {
        error.clear();
        return true;
    }
    if (read_candidate(sidecar_path(io_path, ".tmp"))) {
        error = "Recovered pending input profile from temporary file";
        return true;
    }
    if (read_candidate(sidecar_path(io_path, ".bak"))) {
        error = "Recovered previous input profile from backup";
        return true;
    }
    error = "Input profile is missing, malformed, or failed checksum validation.";
    return false;
}

std::string encode_audio_profile(bool muted) {
    std::string payload = std::string("TCAUDIO\t1\nMUTED\t") + (muted ? "1\n" : "0\n");
    std::uint64_t checksum = 1469598103934665603ULL;
    for (const unsigned char byte : payload) checksum = (checksum ^ byte) * 1099511628211ULL;
    std::ostringstream footer;
    footer << "CHECKSUM\t" << std::hex << std::setw(16) << std::setfill('0') << checksum << '\n';
    return payload + footer.str();
}

bool write_audio_profile(const std::filesystem::path& path, bool muted, std::string& error) {
    if (path.empty()) { error = "No writable audio-profile path is configured."; return false; }
    const auto io_path = tc::runtime::save_io_path(path);
    std::error_code filesystem_error;
    std::filesystem::create_directories(io_path.parent_path(), filesystem_error);
    if (filesystem_error) { error = "Could not create audio-profile directory."; return false; }
    const auto temporary = sidecar_path(io_path, ".tmp");
    {
        std::ofstream stream(temporary, std::ios::binary | std::ios::trunc);
        stream << encode_audio_profile(muted);
        stream.flush();
        if (!stream) { error = "Could not write temporary audio profile."; return false; }
    }
    const auto backup = sidecar_path(io_path, ".bak");
    if (std::filesystem::is_regular_file(io_path, filesystem_error)) {
        std::ifstream existing(io_path, std::ios::binary);
        const std::string previous(std::istreambuf_iterator<char>{existing}, std::istreambuf_iterator<char>{});
        if (previous == encode_audio_profile(false) || previous == encode_audio_profile(true)) {
            std::filesystem::copy_file(io_path, backup,
                std::filesystem::copy_options::overwrite_existing, filesystem_error);
            if (filesystem_error) {
                std::filesystem::remove(temporary);
                error = "Could not preserve previous audio profile: " + filesystem_error.message();
                return false;
            }
        }
    }
    if (!MoveFileExW(temporary.c_str(), io_path.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) {
        std::filesystem::remove(temporary, filesystem_error);
        error = "Could not atomically replace audio profile.";
        return false;
    }
    error.clear();
    return true;
}

bool read_audio_profile(const std::filesystem::path& path, bool& muted, std::string& error) {
    const auto io_path = tc::runtime::save_io_path(path);
    auto read_candidate = [&muted](const std::filesystem::path& candidate) {
        std::error_code filesystem_error;
        const auto size = std::filesystem::file_size(candidate, filesystem_error);
        if (filesystem_error || size == 0 || size > 1024) return false;
        std::ifstream stream(candidate, std::ios::binary);
        std::string payload(static_cast<std::size_t>(size), '\0');
        stream.read(payload.data(), static_cast<std::streamsize>(size));
        if (!stream || (payload != encode_audio_profile(false) && payload != encode_audio_profile(true)))
            return false;
        muted = payload == encode_audio_profile(true);
        return true;
    };
    if (read_candidate(io_path)) {
        error.clear();
        return true;
    }
    if (read_candidate(sidecar_path(io_path, ".tmp"))) {
        error = "Recovered pending audio profile from temporary file";
        return true;
    }
    if (read_candidate(sidecar_path(io_path, ".bak"))) {
        error = "Recovered previous audio profile from backup";
        return true;
    }
    error = "Audio profile is missing, malformed, or failed checksum validation.";
    return false;
}

tc::runtime::GamepadSnapshot scripted_gamepad_snapshot(int frame,
                                                        const tc::runtime::GamepadBindings& bindings) {
    tc::runtime::GamepadSnapshot snapshot{};
    snapshot.connected = true;
    if (frame < 230) snapshot.left_y = 32767;
    if (frame >= 40 && frame < 80) snapshot.buttons = bindings.crouch;
    if (frame >= 80 && frame < 225) snapshot.buttons = bindings.crawl;
    if (frame == 250) snapshot.buttons = bindings.jump;
    return snapshot;
}

tc::runtime::GamepadSnapshot scripted_gamepad_ui_snapshot(int frame,
                                                           const tc::runtime::GamepadBindings& bindings,
                                                           bool load_button = false) {
    tc::runtime::GamepadSnapshot snapshot{};
    snapshot.connected = true;
    if (frame == 0 || (!load_button && frame == 4)) snapshot.buttons = bindings.ui_menu;
    if (load_button && frame == 2) snapshot.buttons = tc::runtime::gamepad_dpad_down;
    if (frame == (load_button ? 4 : 2)) snapshot.buttons = bindings.ui_confirm;
    return snapshot;
}

tc::runtime::GamepadSnapshot scripted_gamepad_disconnect_snapshot(int frame,
                                                                   const tc::runtime::GamepadBindings& bindings,
                                                                   bool rebind) {
    tc::runtime::GamepadSnapshot snapshot{};
    snapshot.connected = rebind ? (frame < 8 || frame >= 22) : (frame < 2 || frame >= 16);
    if (frame == 0 || (rebind ? (frame >= 22 && frame <= 23) || frame == 26 :
                      (frame >= 16 && frame <= 18) || frame == 24))
        snapshot.buttons = bindings.ui_menu;
    if (!rebind && frame >= 16 && frame <= 19) snapshot.left_y = 32767;
    if (!rebind && frame >= 21 && frame <= 22) snapshot.left_y = 32767;
    if (rebind && (frame == 2 || frame == 4)) snapshot.buttons = tc::runtime::gamepad_dpad_down;
    if (rebind && frame == 6) snapshot.buttons = bindings.ui_confirm;
    return snapshot;
}

tc::runtime::GamepadSnapshot scripted_gamepad_switch_snapshot(int frame,
                                                               const tc::runtime::GamepadBindings& bindings) {
    tc::runtime::GamepadSnapshot snapshot{};
    snapshot.connected = true;
    if (frame == 0 || (frame >= 2 && frame <= 4) || frame == 16)
        snapshot.buttons = bindings.ui_menu;
    if (frame >= 2 && frame <= 5) {
        snapshot.buttons |= bindings.crouch;
        snapshot.left_y = 32767;
    }
    if (frame >= 10 && frame <= 12) snapshot.left_y = 32767;
    return snapshot;
}

tc::runtime::GamepadSnapshot scripted_rebind_snapshot(int frame) {
    tc::runtime::GamepadSnapshot snapshot{};
    snapshot.connected = true;
    if (frame == 5 || frame == 7) snapshot.buttons = tc::runtime::gamepad_face_south;
    return snapshot;
}

tc::runtime::GamepadSnapshot scripted_focus_loss_rebind_snapshot(int frame) {
    tc::runtime::GamepadSnapshot snapshot{};
    snapshot.connected = true;
    if (frame == 7) snapshot.buttons = tc::runtime::gamepad_face_south;
    return snapshot;
}

void focus_ui_button(WindowState& state, HWND window, int direction) {
    state.mouse_look_active = false;
    if (GetCapture() == window) ReleaseCapture();
    auto& widgets = state.runtime.world().ui_widgets;
    RECT client{};
    GetClientRect(window, &client);
    const auto layout = tc::runtime::layout_ui_widgets(
        state.runtime.world(), static_cast<float>(client.right), static_cast<float>(client.bottom),
        state.ui_scale);
    std::vector<int> buttons;
    for (std::size_t index = 0; index < widgets.size(); ++index)
        if (layout[index].visible && widgets[index].type == "button" && !widgets[index].on_activate.empty())
            buttons.push_back(static_cast<int>(index));
    if (buttons.empty()) return;
    const auto current = std::find(buttons.begin(), buttons.end(), state.focused_ui_button);
    const int position = current == buttons.end() ? (direction >= 0 ? 0 : static_cast<int>(buttons.size()) - 1)
        : (static_cast<int>(current - buttons.begin()) + direction + static_cast<int>(buttons.size())) %
          static_cast<int>(buttons.size());
    state.focused_ui_button = buttons[static_cast<std::size_t>(position)];
    for (std::size_t index = 0; index < widgets.size(); ++index)
        widgets[index].focused = static_cast<int>(index) == state.focused_ui_button;
    std::cout << "TC_UI_FOCUS id=" << widgets[static_cast<std::size_t>(state.focused_ui_button)].id << '\n';
}

void close_ui_focus(WindowState& state) {
    state.focused_ui_button = -1;
    for (auto& widget : state.runtime.world().ui_widgets) widget.focused = false;
}

bool focused_ui_visible(const WindowState& state, HWND window) {
    if (state.focused_ui_button < 0) return false;
    RECT client{};
    GetClientRect(window, &client);
    const auto layout = tc::runtime::layout_ui_widgets(
        state.runtime.world(), static_cast<float>(client.right), static_cast<float>(client.bottom),
        state.ui_scale);
    const auto index = static_cast<std::size_t>(state.focused_ui_button);
    return index < layout.size() && layout[index].visible;
}

void activate_ui_widget(WindowState& state, const tc::runtime::World::UiWidget& widget) {
    // Loading a save replaces World (and its widget vector); do not retain a
    // reference into that vector across an action that may restore the world.
    const std::string widget_id = widget.id;
    const std::string action = widget.on_activate;
    std::cout << "TC_UI_ACTIVATED id=" << widget_id << " event=" << action << '\n';
    if (action == "rebind_jump" || action == "rebind_crouch" ||
        action == "rebind_crawl") {
        if (!state.gamepad_was_connected) {
            for (auto& item : state.runtime.world().ui_widgets)
                if (item.id == widget_id) item.text = "Connect gamepad";
            std::cout << "TC_GAMEPAD_REBIND_UNAVAILABLE action=" << action.substr(7)
                      << " reason=no_controller\n";
        } else {
            state.pending_rebind_action = action.substr(7);
            for (auto& item : state.runtime.world().ui_widgets)
                if (item.id == widget_id) item.text = "Press gamepad button";
            std::cout << "TC_GAMEPAD_REBIND_PENDING action=" << state.pending_rebind_action << '\n';
        }
    }
    if (action == "save_game") {
        save_windowed_game(state, "ui");
    }
    if (action == "load_game") load_windowed_game(state, "ui");
    if (action == "audio_toggle") {
        std::string audio_error;
        const bool previous = state.audio.muted();
        if (!state.audio.set_muted(!previous, audio_error)) {
            std::cerr << "TC_AUDIO_MUTE_FAILED reason=" << audio_error << '\n';
        } else if (!state.audio_profile.empty() &&
                   !write_audio_profile(state.audio_profile, state.audio.muted(), audio_error)) {
            std::string rollback_error;
            if (!state.audio.set_muted(previous, rollback_error))
                std::cerr << "TC_AUDIO_MUTE_ROLLBACK_FAILED reason=" << rollback_error << '\n';
            std::cerr << "TC_AUDIO_MUTE_FAILED reason=" << audio_error << '\n';
        } else {
            for (auto& item : state.runtime.world().ui_widgets) if (item.id == widget_id) {
                item.text = state.audio.muted() ? "Audio: Muted" : "Audio: On";
                item.accessible_name = state.audio.muted() ? "Unmute audio" : "Mute audio";
            }
            if (!state.audio_profile.empty())
                std::cout << "TC_AUDIO_PROFILE_SAVED muted=" << (state.audio.muted() ? 1 : 0) << '\n';
            std::cout << "TC_AUDIO_MUTED muted=" << (state.audio.muted() ? 1 : 0) << '\n';
        }
    }
}

const char* gamepad_button_name(std::uint16_t mask) {
    using namespace tc::runtime;
    if (mask == gamepad_face_south) return "SOUTH";
    if (mask == gamepad_face_east) return "EAST";
    if (mask == gamepad_face_west) return "WEST";
    if (mask == gamepad_face_north) return "NORTH";
    if (mask == gamepad_left_shoulder) return "LEFT_SHOULDER";
    if (mask == gamepad_right_shoulder) return "RIGHT_SHOULDER";
    if (mask == gamepad_menu) return "MENU";
    return "UNKNOWN";
}

std::string keyboard_button_name(int key) {
    if (key == VK_SPACE) return "SPACE";
    if (key == VK_CONTROL) return "CTRL";
    if (key == VK_SHIFT) return "SHIFT";
    if (key == VK_MENU) return "ALT";
    if (key == VK_TAB) return "TAB";
    if (key == VK_RETURN) return "ENTER";
    if ((key >= 'A' && key <= 'Z') || (key >= '0' && key <= '9'))
        return std::string(1, static_cast<char>(key));
    return "KEY " + std::to_string(key);
}

void update_rebind_labels(WindowState& state) {
    const auto& world = state.runtime.world();
    const auto& bindings = world.gamepad_bindings;
    const auto display_name = [](std::uint16_t mask) -> const char* {
        if (mask == tc::runtime::gamepad_left_shoulder) return "LB/L1";
        if (mask == tc::runtime::gamepad_right_shoulder) return "RB/R1";
        return gamepad_button_name(mask);
    };
    for (auto& widget : state.runtime.world().ui_widgets) {
        std::uint16_t mask = 0;
        const char* label = nullptr;
        const char* action = nullptr;
        if (widget.on_activate == "rebind_jump") { mask = bindings.jump; label = "Jump"; action = "jump"; }
        else if (widget.on_activate == "rebind_crouch") { mask = bindings.crouch; label = "Crouch"; action = "crouch"; }
        else if (widget.on_activate == "rebind_crawl") { mask = bindings.crawl; label = "Crawl"; action = "crawl"; }
        if (label == nullptr) continue;
        const auto keyboard = world.input_bindings.find(action);
        const std::string key_name = keyboard == world.input_bindings.end() ? "UNBOUND" :
            keyboard_button_name(keyboard->second);
        // A controller-only rebind must not masquerade as an actionable
        // keyboard control when no controller is connected.
        widget.type = state.gamepad_was_connected ? "button" : "text";
        widget.text = std::string(label) + ": " +
            (state.gamepad_was_connected ? display_name(mask) : key_name);
        widget.accessible_name = state.gamepad_was_connected ?
            "Rebind controller " + std::string(label) + "; keyboard " + key_name :
            "Controller disconnected; keyboard " + std::string(label) + " uses " + key_name;
    }
}

tc::runtime::GamepadSnapshot poll_xbox_controller(int& selected_index, int excluded_index = -1) {
    const auto read = [](DWORD index, tc::runtime::GamepadSnapshot& snapshot) {
        XINPUT_STATE state{};
        if (XInputGetState(index, &state) != ERROR_SUCCESS) return false;
        snapshot = {true, state.Gamepad.sThumbLX, state.Gamepad.sThumbLY,
                    state.Gamepad.wButtons, state.Gamepad.sThumbRX, state.Gamepad.sThumbRY,
                    state.Gamepad.bLeftTrigger, state.Gamepad.bRightTrigger};
        return true;
    };
    tc::runtime::GamepadSnapshot snapshot{};
    if (selected_index >= 0 && selected_index != excluded_index &&
        read(static_cast<DWORD>(selected_index), snapshot))
        return snapshot;
    selected_index = -1;
    for (DWORD index = 0; index < XUSER_MAX_COUNT; ++index) {
        if (static_cast<int>(index) == excluded_index) continue;
        if (read(index, snapshot)) {
            selected_index = static_cast<int>(index);
            return snapshot;
        }
    }
    return {};
}

COLORREF color(float red, float green, float blue, float exposure = 1.0F) {
    auto channel = [exposure](float value) {
        const float mapped = 1.0F - std::exp(-std::max(0.0F, value) * exposure);
        return static_cast<BYTE>(std::clamp(std::pow(mapped, 1.0F / 2.2F) * 255.0F, 0.0F, 255.0F));
    };
    return RGB(channel(red), channel(green), channel(blue));
}

struct Vec3 { float x; float y; float z; };

Vec3 add(Vec3 a, Vec3 b) { return {a.x + b.x, a.y + b.y, a.z + b.z}; }
Vec3 subtract(Vec3 a, Vec3 b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
Vec3 multiply(Vec3 value, float scale) { return {value.x * scale, value.y * scale, value.z * scale}; }
float dot(Vec3 a, Vec3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
Vec3 cross(Vec3 a, Vec3 b) { return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x}; }
Vec3 normalize(Vec3 value) {
    const float length = std::sqrt(std::max(1.0e-8F, dot(value, value)));
    return multiply(value, 1.0F / length);
}
Vec3 rotate_euler(Vec3 value, const TcGraphVector3& degrees) {
    constexpr float radians = 3.14159265358979323846F / 180.0F;
    const float cx = std::cos(degrees.x * radians), sx = std::sin(degrees.x * radians);
    const float cy = std::cos(degrees.y * radians), sy = std::sin(degrees.y * radians);
    const float cz = std::cos(degrees.z * radians), sz = std::sin(degrees.z * radians);
    const Vec3 x_rotated{value.x, value.y * cx - value.z * sx, value.y * sx + value.z * cx};
    const Vec3 y_rotated{
        x_rotated.x * cy + x_rotated.z * sy, x_rotated.y,
        -x_rotated.x * sy + x_rotated.z * cy,
    };
    return {
        y_rotated.x * cz - y_rotated.y * sz,
        y_rotated.x * sz + y_rotated.y * cz,
        y_rotated.z,
    };
}

struct ViewProjection {
    Vec3 camera;
    Vec3 right;
    Vec3 up;
    Vec3 forward;
    float focal;
    int width;
    int height;
};

ViewProjection active_view(const tc::runtime::World& world, int width, int height) {
    Vec3 camera{0.0F, 4.0F, -14.0F};
    Vec3 target{0.0F, 1.0F, 0.0F};
    float field_of_view = 55.0F;
    for (const auto& [entity, component] : world.cameras) {
        if (!component.active || !world.transforms.contains(entity)) continue;
        const auto position = world.transforms.at(entity).position;
        camera = {static_cast<float>(position.x), static_cast<float>(position.y), static_cast<float>(position.z)};
        target = {static_cast<float>(component.look_at.x), static_cast<float>(component.look_at.y), static_cast<float>(component.look_at.z)};
        field_of_view = component.field_of_view_degrees;
        break;
    }
    const Vec3 forward = normalize(subtract(target, camera));
    // Keep the software fallback aligned with the D3D player's XMMatrixLookAtLH.
    const Vec3 right = normalize(cross({0.0F, 1.0F, 0.0F}, forward));
    const Vec3 up = normalize(cross(forward, right));
    const float radians = std::clamp(field_of_view, 10.0F, 150.0F) * 3.14159265F / 180.0F;
    return {camera, right, up, forward, static_cast<float>(height) * 0.5F / std::tan(radians * 0.5F), width, height};
}

bool project(Vec3 point, const ViewProjection& view, POINT& screen, float& depth) {
    const Vec3 relative = subtract(point, view.camera);
    depth = dot(relative, view.forward);
    if (depth <= 0.05F) return false;
    screen = {
        static_cast<LONG>(view.width * 0.5F + dot(relative, view.right) * view.focal / depth),
        static_cast<LONG>(view.height * 0.5F - dot(relative, view.up) * view.focal / depth),
    };
    return true;
}

Vec3 pbr_face_color(
    const tc::runtime::Renderable& material,
    Vec3 normal,
    Vec3 world_position,
    Vec3 camera,
    const tc::runtime::World& world
) {
    const Vec3 base{material.base_color.x, material.base_color.y, material.base_color.z};
    Vec3 result = multiply(base, 0.035F);
    const Vec3 view_direction = normalize(subtract(camera, world_position));
    const float roughness = std::clamp(material.roughness, 0.045F, 1.0F);
    const float metallic = std::clamp(material.metallic, 0.0F, 1.0F);
    for (const auto& [entity, source] : world.lights) {
        if (!source.enabled || source.intensity <= 0.0F) continue;
        Vec3 light_direction{};
        float attenuation = 1.0F;
        if (source.type == tc::runtime::LightType::directional) {
            light_direction = normalize({
                -source.direction.x, -source.direction.y, -source.direction.z,
            });
        } else {
            const auto transform = world.transforms.find(entity);
            if (transform == world.transforms.end()) continue;
            const Vec3 light_position{
                static_cast<float>(transform->second.position.x),
                static_cast<float>(transform->second.position.y),
                static_cast<float>(transform->second.position.z),
            };
            const Vec3 delta = subtract(light_position, world_position);
            const float distance = std::sqrt(std::max(1.0e-8F, dot(delta, delta)));
            if (distance >= source.range) continue;
            light_direction = multiply(delta, 1.0F / distance);
            const float range_falloff = std::clamp(1.0F - distance / source.range, 0.0F, 1.0F);
            attenuation = range_falloff * range_falloff /
                std::max(1.0F, distance * distance * 0.05F);
            if (source.type == tc::runtime::LightType::spot) {
                const Vec3 forward = normalize(rotate_euler(
                    {source.direction.x, source.direction.y, source.direction.z},
                    transform->second.rotation));
                const float cone = dot(multiply(light_direction, -1.0F), forward);
                constexpr float degrees_to_radians = 3.14159265358979323846F / 180.0F;
                const float inner = std::cos(source.inner_cone_degrees * degrees_to_radians);
                const float outer = std::cos(source.outer_cone_degrees * degrees_to_radians);
                attenuation *= std::clamp((cone - outer) / std::max(1.0e-5F, inner - outer), 0.0F, 1.0F);
                if (attenuation <= 0.0F) continue;
            }
        }
        const Vec3 half_direction = normalize(add(view_direction, light_direction));
        const float ndotl = std::max(0.0F, dot(normal, light_direction));
        const float ndotv = std::max(0.001F, dot(normal, view_direction));
        const float ndoth = std::max(0.0F, dot(normal, half_direction));
        const float vdoth = std::max(0.0F, dot(view_direction, half_direction));
        const float alpha = roughness * roughness;
        const float denominator = ndoth * ndoth * (alpha * alpha - 1.0F) + 1.0F;
        const float distribution = alpha * alpha / std::max(0.001F, 3.14159265F * denominator * denominator);
        const float k = (roughness + 1.0F) * (roughness + 1.0F) / 8.0F;
        const float geometry = (ndotv / (ndotv * (1.0F - k) + k)) * (ndotl / (ndotl * (1.0F - k) + k));
        const float fresnel_power = std::pow(1.0F - vdoth, 5.0F);
        const Vec3 f0 = add(multiply({0.04F, 0.04F, 0.04F}, 1.0F - metallic), multiply(base, metallic));
        const Vec3 fresnel = add(f0, multiply(subtract({1.0F, 1.0F, 1.0F}, f0), fresnel_power));
        const Vec3 specular = multiply(fresnel, distribution * geometry / std::max(0.004F, 4.0F * ndotv * ndotl));
        const Vec3 diffuse = multiply(base, (1.0F - metallic) / 3.14159265F);
        const float energy = source.intensity * attenuation * ndotl;
        result = add(result, multiply({
            (diffuse.x + specular.x) * source.color.x,
            (diffuse.y + specular.y) * source.color.y,
            (diffuse.z + specular.z) * source.color.z,
        }, energy));
    }
    return result;
}

void draw_world(HDC target, RECT client, WindowState& state) {
    const int width = client.right - client.left;
    const int height = client.bottom - client.top;
    HDC buffer = CreateCompatibleDC(target);
    HBITMAP bitmap = CreateCompatibleBitmap(target, width, height);
    const HGDIOBJ old_bitmap = SelectObject(buffer, bitmap);

    HBRUSH background = CreateSolidBrush(RGB(9, 14, 20));
    FillRect(buffer, &client, background);
    DeleteObject(background);

    HPEN grid_pen = CreatePen(PS_SOLID, 1, RGB(28, 43, 54));
    const HGDIOBJ old_pen = SelectObject(buffer, grid_pen);
    for (int index = -12; index <= 12; ++index) {
        const int x = width / 2 + index * width / 24;
        MoveToEx(buffer, width / 2, height / 2, nullptr);
        LineTo(buffer, x, height);
    }
    for (int row = 0; row < 9; ++row) {
        const float t = static_cast<float>(row) / 8.0F;
        const int y = static_cast<int>(height * (0.55F + 0.43F * t * t));
        MoveToEx(buffer, 0, y, nullptr);
        LineTo(buffer, width, y);
    }
    SelectObject(buffer, old_pen);
    DeleteObject(grid_pen);

    const auto& world = state.runtime.world();
    const auto view = active_view(world, width, height);
    for (const auto& [entity, renderable] : world.renderables) {
        const auto transform_it = world.transforms.find(entity);
        if (transform_it == world.transforms.end()) continue;
        const auto& transform = transform_it->second;
        const Vec3 center{static_cast<float>(transform.position.x), static_cast<float>(transform.position.y), static_cast<float>(transform.position.z)};
        const Vec3 extent{transform.scale.x * 0.5F, transform.scale.y * 0.5F, transform.scale.z * 0.5F};
        const Vec3 vertices[8] = {
            add(center, {-extent.x, -extent.y, -extent.z}), add(center, {extent.x, -extent.y, -extent.z}),
            add(center, {extent.x, extent.y, -extent.z}), add(center, {-extent.x, extent.y, -extent.z}),
            add(center, {-extent.x, -extent.y, extent.z}), add(center, {extent.x, -extent.y, extent.z}),
            add(center, {extent.x, extent.y, extent.z}), add(center, {-extent.x, extent.y, extent.z}),
        };

        if (renderable.casts_shadow) {
            HBRUSH shadow = CreateSolidBrush(RGB(2, 4, 5));
            const HGDIOBJ prior = SelectObject(buffer, shadow);
            POINT shadow_center{};
            float shadow_depth = 0.0F;
            if (project({center.x + 0.7F, 0.01F, center.z + 0.45F}, view, shadow_center, shadow_depth)) {
                const int radius = std::max(3, static_cast<int>(view.focal * std::max(extent.x, extent.z) / shadow_depth));
                Ellipse(buffer, shadow_center.x - radius, shadow_center.y - radius / 4,
                        shadow_center.x + radius, shadow_center.y + radius / 4);
            }
            SelectObject(buffer, prior);
            DeleteObject(shadow);
        }

        struct Face { int indices[4]; Vec3 normal; float depth; };
        Face faces[6] = {
            {{0, 3, 2, 1}, {0.0F, 0.0F, -1.0F}, 0.0F}, {{4, 5, 6, 7}, {0.0F, 0.0F, 1.0F}, 0.0F},
            {{0, 4, 7, 3}, {-1.0F, 0.0F, 0.0F}, 0.0F}, {{1, 2, 6, 5}, {1.0F, 0.0F, 0.0F}, 0.0F},
            {{0, 1, 5, 4}, {0.0F, -1.0F, 0.0F}, 0.0F}, {{3, 7, 6, 2}, {0.0F, 1.0F, 0.0F}, 0.0F},
        };
        for (auto& face : faces) {
            face.depth = 0.0F;
            for (const int index : face.indices) face.depth += dot(subtract(vertices[index], view.camera), view.forward) * 0.25F;
        }
        std::sort(std::begin(faces), std::end(faces), [](const Face& left, const Face& right) { return left.depth > right.depth; });
        for (const auto& face_data : faces) {
            if (dot(face_data.normal, subtract(view.camera, center)) <= 0.0F) continue;
            POINT polygon[4]{};
            bool visible = true;
            for (int corner = 0; corner < 4; ++corner) {
                float projected_depth = 0.0F;
                visible = visible && project(vertices[face_data.indices[corner]], view, polygon[corner], projected_depth);
            }
            if (!visible) continue;
            const Vec3 shaded = pbr_face_color(renderable, face_data.normal, center, view.camera, world);
            HBRUSH face_brush = CreateSolidBrush(color(shaded.x, shaded.y, shaded.z, 0.62F));
            HPEN edge = CreatePen(PS_SOLID, 1, RGB(71, 155, 178));
            const HGDIOBJ prior_brush = SelectObject(buffer, face_brush);
            const HGDIOBJ prior_pen = SelectObject(buffer, edge);
            Polygon(buffer, polygon, 4);
            SelectObject(buffer, prior_brush);
            SelectObject(buffer, prior_pen);
            DeleteObject(face_brush);
            DeleteObject(edge);
        }
    }

    SetBkMode(buffer, TRANSPARENT);
    SetTextColor(buffer, RGB(220, 238, 241));
    const auto& profile = state.runtime.profile();
    const std::wstring title(state.runtime.world().hud_text.begin(), state.runtime.world().hud_text.end());
    TextOutW(buffer, 18, 16, title.c_str(), static_cast<int>(title.size()));
    std::wostringstream stats;
    stats << L"Frame " << state.frame << L"  " << std::fixed << std::setprecision(2)
          << profile.frame_ms << L" ms  Entities " << profile.entities << L"  Draws " << profile.draw_calls;
    const auto stats_text = stats.str();
    TextOutW(buffer, 18, 40, stats_text.c_str(), static_cast<int>(stats_text.size()));
    const auto key_name = [&state](const char* action) {
        const auto found = state.runtime.world().input_bindings.find(action);
        return found == state.runtime.world().input_bindings.end() ? std::string("?") : keyboard_button_name(found->second);
    };
    const std::string help_ascii = "Move " + key_name("move_forward") + key_name("move_left") +
        key_name("move_backward") + key_name("move_right") + "  Jump " + key_name("jump") +
        "  Mouse Drag Look  Tab UI  F5 Save  Esc Exit";
    const std::wstring help(help_ascii.begin(), help_ascii.end());
    TextOutW(buffer, 18, height - 32, help.c_str(), static_cast<int>(help.size()));

    BitBlt(target, 0, 0, width, height, buffer, 0, 0, SRCCOPY);

    if (!state.options.screenshot.empty() && !state.screenshot_written && state.frame >= 2) {
        BITMAPINFOHEADER header{};
        header.biSize = sizeof(header);
        header.biWidth = width;
        header.biHeight = height;
        header.biPlanes = 1;
        header.biBitCount = 24;
        header.biCompression = BI_RGB;
        const DWORD row_size = static_cast<DWORD>((width * 3 + 3) & ~3);
        std::vector<unsigned char> pixels(static_cast<std::size_t>(row_size) * height);
        BITMAPINFO info{};
        info.bmiHeader = header;
        GetDIBits(buffer, bitmap, 0, static_cast<UINT>(height), pixels.data(), &info, DIB_RGB_COLORS);
        BITMAPFILEHEADER file{};
        file.bfType = 0x4D42;
        file.bfOffBits = sizeof(file) + sizeof(header);
        file.bfSize = file.bfOffBits + static_cast<DWORD>(pixels.size());
        std::ofstream output(state.options.screenshot, std::ios::binary | std::ios::trunc);
        output.write(reinterpret_cast<const char*>(&file), sizeof(file));
        output.write(reinterpret_cast<const char*>(&header), sizeof(header));
        output.write(reinterpret_cast<const char*>(pixels.data()), static_cast<std::streamsize>(pixels.size()));
        state.screenshot_written = true;
    }

    SelectObject(buffer, old_bitmap);
    DeleteObject(bitmap);
    DeleteDC(buffer);
}

LRESULT CALLBACK window_proc(HWND window, UINT message, WPARAM wparam, LPARAM lparam) {
    auto* state = reinterpret_cast<WindowState*>(GetWindowLongPtrW(window, GWLP_USERDATA));
    try {
    if (message == WM_CREATE) {
        auto* create = reinterpret_cast<CREATESTRUCTW*>(lparam);
        auto* created_state = static_cast<WindowState*>(create->lpCreateParams);
        SetWindowLongPtrW(window, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(created_state));
        const UINT dpi = GetDpiForWindow(window);
        created_state->ui_scale = std::clamp(created_state->options.ui_scale *
            static_cast<float>(dpi == 0 ? 96U : dpi) / 96.0F, 0.75F, 10.0F);
        created_state->gpu.set_ui_scale(created_state->ui_scale);
        created_state->gpu.set_cpu_skinning_diagnostic(created_state->options.cpu_skinning_diagnostic);
        created_state->gpu.set_mesh_contact_diagnostic(created_state->options.mesh_contacts, created_state->options.all_mesh_frames);
        const bool per_monitor_v2 = AreDpiAwarenessContextsEqual(
            GetWindowDpiAwarenessContext(window), DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        std::cout << "TC_DPI_INITIAL dpi=" << dpi << " ui_scale=" << created_state->ui_scale
                  << " awareness=" << (per_monitor_v2 ? "per_monitor_v2" : "other") << '\n';
        RECT client{};
        GetClientRect(window, &client);
        std::string renderer_error;
        bool initialized = false;
        try {
            initialized = created_state->gpu.initialize(window, client.right, client.bottom, renderer_error);
        } catch (const std::exception& exception) {
            renderer_error = "Renderer initialization failed: " + std::string(exception.what());
        } catch (...) {
            renderer_error = "Renderer initialization failed with an unknown exception.";
        }
        if (!initialized) {
            OutputDebugStringA(("TC GPU fallback: " + renderer_error + "\n").c_str());
            std::cerr << renderer_error << '\n' << std::flush;
            if (created_state->options.require_renderer) return -1;
        }
        // Present(1) paces D3D11 frames; a second 16 ms timer delay skips refreshes.
        SetTimer(window, 1, 1, nullptr);
        return 0;
    }
    if (message == WM_TIMER && state != nullptr) {
        const bool trace_capture_frame = !state->options.screenshot.empty() &&
            !state->screenshot_written && state->frame + 1 == state->options.screenshot_frame &&
            GetEnvironmentVariableA("TC_CAPTURE_TRACE", nullptr, 0) > 0;
        const auto capture_stage = [trace_capture_frame](const char* stage) {
            if (trace_capture_frame) std::cerr << "TC_CAPTURE_STAGE " << stage << '\n' << std::flush;
        };
        capture_stage("timer_begin");
        const auto now = Clock::now();
        const double frame_interval_ms = std::chrono::duration<double, std::milli>(
            now - state->previous).count();
        const bool deterministic_motion_demo = state->options.scripted_motion_demo ||
            state->options.scripted_motion_soak || state->options.scripted_gamepad_demo;
        // Scripted acceptance routes must cover the same world path even when
        // Present pacing differs between the vsynced and GPU-work probes.
        const float delta = (state->options.scripted_input || state->options.scripted_terrain_review || state->options.scripted_animation_baseline) ? (1.0F / 60.0F) :
            deterministic_motion_demo ? (state->frame == 0 ? 0.066F : 0.025F) :
            std::clamp(static_cast<float>(frame_interval_ms / 1000.0), 0.0F, 0.066F);
        state->previous = now;
        ++state->debug_timer_count;
        if (state->options.scripted_minimize_restore) {
            if (state->debug_timer_count == 3) ShowWindow(window, SW_MINIMIZE);
            if (state->debug_timer_count == 6) ShowWindow(window, SW_RESTORE);
        }
        if (state->window_minimized) {
            state->audio.update();
            return 0;
        }
        if (state->options.break_frame == state->frame && !state->debug_breakpoint_fired) {
            state->debug_breakpoint_fired = true;
            state->debug_paused = true;
            std::cout << "TC_DEBUG_BREAK frame=" << state->frame << '\n';
        }
        if (state->options.scripted_debug_step) {
            if (state->debug_timer_count == 2 && state->options.break_frame < 0 &&
                !state->options.break_player_x && !state->debug_breakpoint_fired)
                SendMessageW(window, WM_KEYDOWN, VK_F10, 0);
            if (state->debug_timer_count == 5) SendMessageW(window, WM_KEYDOWN, VK_F9, 0);
            if (state->debug_timer_count == 6) SendMessageW(window, WM_KEYDOWN, VK_F11, 0);
            if (state->debug_timer_count == 9) SendMessageW(window, WM_KEYDOWN, VK_F10, 0);
        }
        if (state->debug_paused && !state->debug_step_pending) {
            state->audio.update();
            if (state->debug_presented_frame != state->frame) {
                std::string inspector_error;
                if (!present_debug_inspector(*state, window, inspector_error)) {
                    std::cerr << "error: paused inspector render failed: " << inspector_error << '\n';
                    state->render_failed = true;
                    DestroyWindow(window);
                    return 0;
                }
                state->debug_presented_frame = state->frame;
                std::cout << "TC_DEBUG_INSPECTOR frame=" << state->frame << '\n';
            }
            return 0;
        }
        // A UI load can replace World during this timer callback. Keep the
        // bindings used by the current frame independent of that replacement.
        const auto bindings = state->runtime.world().input_bindings;
        const auto bound_key = [&bindings](const char* action) {
            const auto found = bindings.find(action);
            return found == bindings.end() ? 0 : found->second;
        };
        if (state->options.scripted_template_tasks) {
            // Exercise the first combat action while the character is grounded.
            // The generic corpus jumps at frame 4 and remains airborne when its
            // later primary-action slot arrives, which would send a correct
            // forward ray above starter enemies instead of testing a real hit.
            if (state->frame == 0) state->primary_action_pressed = true;
            if (state->frame == 1) state->primary_action_pressed = false;
            static constexpr std::array<const char*,35> actions{
                "move_forward","move_right","jump","crouch","crawl","walk","sprint","melee",
                "attack","guard","throw","handbrake","headlights","reset_vehicle","teleport",
                "grab","place_object","reset_ar_session","reload","flashlight","interact","dodge",
                "dash","drop_through","control_group_1","control_group_assign","primary_action",
                "secondary_action","target_lock","mouse_wheel","player2_move_right","player2_jump",
                "player2_attack","player2_guard","player2_throw"};
            const auto action_index=static_cast<std::size_t>(state->frame/2)%actions.size();
            {
                const bool down=(state->frame%2)==0;const std::string_view action=actions[action_index];
                bool dispatched=false;
                if(action=="primary_action"){state->primary_action_pressed=down;dispatched=true;}
                else if(action=="secondary_action"){state->secondary_action_pressed=down;dispatched=true;}
                else if(action=="target_lock"){state->target_lock_pressed=down;dispatched=true;}
                else if(action=="mouse_wheel"){state->mouse_wheel_delta=down?1.0F:0.0F;dispatched=true;}
                else if(const int key=bound_key(actions[action_index]);key>0){
                    SendMessageW(window,down?WM_KEYDOWN:WM_KEYUP,static_cast<WPARAM>(key),0);dispatched=true;
                }
                if(down&&dispatched)std::cout<<"TC_TEMPLATE_TASK_INPUT action="<<action
                    <<" frame="<<state->frame<<'\n';
            }
        }
        if (state->options.scripted_input && state->frame == 0)
            SendMessageW(window, WM_KEYDOWN, static_cast<WPARAM>(bound_key("move_right")), 0);
        if (state->options.scripted_dpi_change && state->frame == 1) {
            RECT suggested{};
            GetWindowRect(window, &suggested);
            SendMessageW(window, WM_DPICHANGED, MAKEWPARAM(144, 144),
                         reinterpret_cast<LPARAM>(&suggested));
        }
        if (state->options.scripted_input && state->frame == state->options.frames / 2)
            SendMessageW(window, WM_KEYUP, static_cast<WPARAM>(bound_key("move_right")), 0);
        if (state->options.scripted_input && !state->options.scripted_debug_step && state->frame == 4)
            SendMessageW(window, WM_KEYDOWN, VK_F9, 0);
        if (state->options.scripted_motion_demo || state->options.scripted_motion_soak) {
            const auto key_event = [window](bool down, int key) {
                SendMessageW(window, down ? WM_KEYDOWN : WM_KEYUP, static_cast<WPARAM>(key), 0);
            };
            if (state->frame == 0) key_event(true, bound_key("move_forward"));
            if (state->frame == 40) key_event(true, bound_key("crouch"));
            if (state->frame == 80) {
                key_event(false, bound_key("crouch"));
                key_event(true, bound_key("crawl"));
            }
            if (state->frame == 225) {
                key_event(false, bound_key("crawl"));
            }
            if (state->frame == 230) {
                key_event(false, bound_key("move_forward"));
            }
            if (state->frame == 250) key_event(true, bound_key("jump"));
            if (state->frame == 251) key_event(false, bound_key("jump"));
            // An extended demo run moves clear of the low canopy before
            // reversing, without changing the original 380-frame baseline.
            if (state->options.scripted_motion_demo && state->options.scripted_reverse_into_canopy) {
                if (state->frame == 380) key_event(true, bound_key("move_backward"));
                if (state->frame == 410) key_event(false, bound_key("move_backward"));
            } else if (state->options.scripted_motion_demo) {
                if (state->frame == 380) key_event(true, bound_key("move_forward"));
                if (state->frame == 400) {
                    key_event(false, bound_key("move_forward"));
                    key_event(true, bound_key("move_backward"));
                }
                if (state->frame == 430) key_event(false, bound_key("move_backward"));
            }
            if (state->options.scripted_motion_soak && state->frame >= 380) {
                const int phase = (state->frame - 380) % 240;
                const int right = bound_key("move_right");
                const int left = bound_key("move_left");
                const bool lead_right = ((state->frame - 380) / 240) % 2 == 0;
                const int lead = lead_right ? right : left;
                const int trail = lead_right ? left : right;
                const int crouch = bound_key("crouch");
                const int crawl = bound_key("crawl");
                if (phase == 0) key_event(true, lead);
                if (phase == 30) { key_event(false, lead); key_event(true, trail); }
                if (phase == 60) {
                    key_event(false, trail); key_event(true, lead); key_event(true, crouch);
                }
                if (phase == 90) { key_event(false, lead); key_event(true, trail); }
                if (phase == 120) {
                    key_event(false, trail); key_event(false, crouch);
                    key_event(true, lead); key_event(true, crawl);
                }
                if (phase == 150) { key_event(false, lead); key_event(true, trail); }
                if (phase == 180) {
                    key_event(false, trail); key_event(false, crawl);
                    key_event(true, bound_key("jump"));
                }
                if (phase == 181) key_event(false, bound_key("jump"));
            }
        }
        if (state->options.scripted_save_load) {
            if (state->frame == 0) SendMessageW(window, WM_KEYDOWN, static_cast<WPARAM>(bound_key("move_right")), 0);
            if (state->frame == 4) SendMessageW(window, WM_KEYDOWN, VK_F5, 0);
            if (state->frame == 8) SendMessageW(window, WM_KEYDOWN, VK_F6, 0);
            if (state->frame == 9) SendMessageW(window, WM_KEYUP, static_cast<WPARAM>(bound_key("move_right")), 0);
        }
        if (state->options.scripted_load_only && state->frame == 2)
            SendMessageW(window, WM_KEYDOWN, VK_F6, 0);
        if (state->options.scripted_load_then_save) {
            if (state->frame == 2) SendMessageW(window, WM_KEYDOWN, VK_F6, 0);
            if (state->frame == 5) SendMessageW(window, WM_KEYDOWN, VK_F5, 0);
        }
        if (state->options.scripted_keyboard_ui) {
            if (state->frame == 0 || state->frame == 2)
                SendMessageW(window, WM_KEYDOWN, VK_TAB, 0);
            if (state->frame == 1 || state->frame == 3)
                SendMessageW(window, WM_KEYDOWN, VK_RETURN, 0);
            if (state->frame == 4) SendMessageW(window, WM_KEYDOWN, VK_ESCAPE, 0);
            if (state->frame == 5) SendMessageW(window, WM_KEYDOWN, VK_RETURN, 0);
        }
        if (state->options.scripted_focus_loss_rebind) {
            if (state->frame <= 2) SendMessageW(window, WM_KEYDOWN, VK_TAB, 0);
            if (state->frame == 3 || state->frame == 5)
                SendMessageW(window, WM_KEYDOWN, VK_RETURN, 0);
            if (state->frame == 4) SendMessageW(window, WM_KILLFOCUS, 0, 0);
        }
        if (state->options.scripted_gamepad_disconnect_ui ||
            state->options.scripted_gamepad_disconnect_rebind ||
            state->options.scripted_gamepad_switch_ui) {
            const int key_down = state->options.scripted_gamepad_disconnect_rebind ? 10 : 4;
            const int key_up = state->options.scripted_gamepad_disconnect_rebind ? 20 : 14;
            if (state->frame == key_down)
                SendMessageW(window, WM_KEYDOWN, static_cast<WPARAM>(bound_key("move_right")), 0);
            if (state->frame == key_up)
                SendMessageW(window, WM_KEYUP, static_cast<WPARAM>(bound_key("move_right")), 0);
        }
        const auto held = [state](int key) { return key >= 0 && key < 256 && state->pressed_keys[static_cast<std::size_t>(key)]; };
        tc::runtime::GamepadSnapshot gamepad_snapshot{};
        const int previous_pad_index = state->gamepad_index;
        if (state->options.scripted_gamepad_demo || state->options.scripted_gamepad_ui ||
            state->options.scripted_gamepad_load_ui ||
            state->options.scripted_gamepad_disconnect_ui ||
            state->options.scripted_gamepad_disconnect_rebind ||
            state->options.scripted_gamepad_switch_ui ||
            state->options.scripted_rebind_ui || state->options.scripted_profile_check ||
            state->options.scripted_focus_loss_rebind) {
            gamepad_snapshot = state->options.scripted_focus_loss_rebind ?
                scripted_focus_loss_rebind_snapshot(state->frame) :
                state->options.scripted_gamepad_switch_ui ?
                scripted_gamepad_switch_snapshot(state->frame, state->runtime.world().gamepad_bindings) :
                (state->options.scripted_gamepad_disconnect_ui ||
                                state->options.scripted_gamepad_disconnect_rebind) ?
                scripted_gamepad_disconnect_snapshot(state->frame, state->runtime.world().gamepad_bindings,
                                                     state->options.scripted_gamepad_disconnect_rebind) :
                (state->options.scripted_rebind_ui || state->options.scripted_profile_check) ?
                scripted_rebind_snapshot(state->frame) :
                (state->options.scripted_gamepad_ui || state->options.scripted_gamepad_load_ui ?
                    scripted_gamepad_ui_snapshot(state->frame, state->runtime.world().gamepad_bindings,
                                                 state->options.scripted_gamepad_load_ui) :
                    scripted_gamepad_snapshot(state->frame, state->runtime.world().gamepad_bindings));
            state->gamepad_index = state->options.scripted_gamepad_switch_ui && state->frame >= 2 ? 1 : 0;
            if (state->options.scripted_gamepad_switch_ui) gamepad_snapshot.connected = true;
        } else if (!state->options.scripted_input && !state->options.scripted_keyboard_ui &&
                   !state->options.scripted_motion_demo &&
                   !state->options.scripted_motion_soak &&
                   !state->options.scripted_save_load && !state->options.scripted_load_only &&
                   !state->options.scripted_load_then_save &&
                   !state->options.scripted_audio_mute_ui &&
                   !state->options.scripted_audio_profile_check &&
                   !state->options.scripted_audio_restart &&
                   GetForegroundWindow() == window) {
            const int previous_index = state->gamepad_index;
            gamepad_snapshot = poll_xbox_controller(state->gamepad_index);
            if (state->gamepad_index != previous_index)
                std::cout << "TC_GAMEPAD_" << (gamepad_snapshot.connected ? "CONNECTED" : "DISCONNECTED")
                          << " index=" << (gamepad_snapshot.connected ? state->gamepad_index : previous_index) << '\n';
        } else {
            state->gamepad_index = -1;
        }
        const bool owner_changed = state->gamepad_was_connected && gamepad_snapshot.connected &&
            previous_pad_index >= 0 && state->gamepad_index != previous_pad_index;
        const bool reconnected = !state->gamepad_was_connected && gamepad_snapshot.connected &&
            state->gamepad_input_was_lost;
        const std::uint16_t owner_buttons_on_switch = gamepad_snapshot.buttons;
        if (owner_changed || reconnected) {
            state->suppressed_owner_buttons = owner_buttons_on_switch;
            state->awaiting_owner_stick_neutral =
                std::hypot(static_cast<float>(gamepad_snapshot.left_x),
                           static_cast<float>(gamepad_snapshot.left_y)) > tc::runtime::gamepad_left_deadzone;
        }
        if ((state->gamepad_was_connected && !gamepad_snapshot.connected) || owner_changed || reconnected) {
            close_ui_focus(*state);
            if (!state->pending_rebind_action.empty()) {
                state->pending_rebind_action.clear();
                update_rebind_labels(*state);
            }
            if (owner_changed || reconnected) {
                if (owner_changed)
                    std::cout << "TC_GAMEPAD_OWNER_CHANGED from=" << previous_pad_index
                              << " to=" << state->gamepad_index << "\n";
                else
                    std::cout << "TC_GAMEPAD_RECONNECTED neutral_guard=1\n";
                gamepad_snapshot.left_x = 0;
                gamepad_snapshot.left_y = 0;
                gamepad_snapshot.buttons = 0;
            } else {
                state->suppressed_owner_buttons = 0;
                state->awaiting_owner_stick_neutral = false;
                state->gamepad_input_was_lost = true;
                std::cout << "TC_GAMEPAD_INPUT_LOST keyboard_fallback=1\n";
            }
        }
        if (reconnected) state->gamepad_input_was_lost = false;
        const bool connection_changed = state->gamepad_was_connected != gamepad_snapshot.connected;
        state->gamepad_was_connected = gamepad_snapshot.connected;
        if (connection_changed && state->pending_rebind_action.empty()) update_rebind_labels(*state);
        const std::uint16_t buttons = gamepad_snapshot.connected ? gamepad_snapshot.buttons : 0;
        std::uint16_t newly_pressed = buttons & ~state->previous_gamepad_buttons;
        state->previous_gamepad_buttons = (owner_changed || reconnected) ? owner_buttons_on_switch : buttons;
        state->suppressed_owner_buttons &= (owner_changed || reconnected) ? owner_buttons_on_switch : buttons;
        gamepad_snapshot.buttons &= static_cast<std::uint16_t>(~state->suppressed_owner_buttons);
        if (state->awaiting_owner_stick_neutral) {
            if (!owner_changed && !reconnected &&
                std::hypot(static_cast<float>(gamepad_snapshot.left_x),
                           static_cast<float>(gamepad_snapshot.left_y)) <= tc::runtime::gamepad_left_deadzone)
                state->awaiting_owner_stick_neutral = false;
            else {
                gamepad_snapshot.left_x = 0;
                gamepad_snapshot.left_y = 0;
            }
        }
        if (!state->pending_rebind_action.empty() && newly_pressed != 0) {
            const std::uint16_t candidate = static_cast<std::uint16_t>(
                newly_pressed & (static_cast<unsigned>(~newly_pressed) + 1U));
            auto proposed_bindings = state->runtime.world().gamepad_bindings;
            if (tc::runtime::try_rebind_gamepad(proposed_bindings,
                                                state->pending_rebind_action, candidate)) {
                bool persisted = true;
                if (!state->input_profile.empty()) {
                    std::string profile_error;
                    persisted = write_input_profile(state->input_profile, proposed_bindings, profile_error);
                    if (persisted)
                        std::cout << "TC_GAMEPAD_PROFILE_SAVED path=" << path_utf8(state->input_profile) << '\n';
                    else
                        std::cerr << "TC_GAMEPAD_PROFILE_SAVE_FAILED reason=" << profile_error << '\n';
                }
                if (persisted) {
                    state->runtime.world().gamepad_bindings = proposed_bindings;
                    std::cout << "TC_GAMEPAD_REBOUND action=" << state->pending_rebind_action
                              << " button=" << gamepad_button_name(candidate) << '\n';
                    update_rebind_labels(*state);
                    state->pending_rebind_action.clear();
                    close_ui_focus(*state);
                } else {
                    std::cout << "TC_GAMEPAD_REBIND_REJECTED action=" << state->pending_rebind_action
                              << " button=" << gamepad_button_name(candidate)
                              << " reason=profile_save_failed\n";
                    update_rebind_labels(*state);
                    state->pending_rebind_action.clear();
                    close_ui_focus(*state);
                }
            } else {
                std::cout << "TC_GAMEPAD_REBIND_REJECTED action=" << state->pending_rebind_action
                          << " button=" << gamepad_button_name(candidate) << '\n';
            }
            newly_pressed = 0;
        }
        const auto gamepad_bindings = state->runtime.world().gamepad_bindings;
        if (newly_pressed & gamepad_bindings.ui_menu) {
            if (state->focused_ui_button >= 0) close_ui_focus(*state);
            else focus_ui_button(*state, window, 1);
        }
        if (state->focused_ui_button >= 0) {
            if (newly_pressed & tc::runtime::gamepad_dpad_down) focus_ui_button(*state, window, 1);
            if (newly_pressed & tc::runtime::gamepad_dpad_up) focus_ui_button(*state, window, -1);
            if (newly_pressed & gamepad_bindings.ui_cancel) close_ui_focus(*state);
            else if ((newly_pressed & gamepad_bindings.ui_confirm) &&
                     focused_ui_visible(*state, window)) {
                capture_stage("ui_activate_begin");
                activate_ui_widget(*state, state->runtime.world().ui_widgets[
                    static_cast<std::size_t>(state->focused_ui_button)]);
                capture_stage("ui_activate_complete");
            }
        }
        capture_stage("input_complete");
        const auto gamepad = tc::runtime::map_gamepad(gamepad_snapshot, gamepad_bindings);
        if (!state->options.scripted_mode && state->focused_ui_button < 0) {
            if (newly_pressed & gamepad_bindings.crouch) {
                state->crouch_toggled = !state->crouch_toggled;
                if (state->crouch_toggled) state->crawl_toggled = false;
            }
            if (newly_pressed & gamepad_bindings.crawl) {
                state->crawl_toggled = !state->crawl_toggled;
                if (state->crawl_toggled) state->crouch_toggled = false;
            }
        }
        const bool scripted_action_held =
            (state->options.scripted_rebind_action == "jump" && gamepad.jump) ||
            (state->options.scripted_rebind_action == "crouch" && gamepad.crouch) ||
            (state->options.scripted_rebind_action == "crawl" && gamepad.crawl);
        if (state->frame == 7 && scripted_action_held && state->options.scripted_rebind_ui)
            std::cout << "TC_GAMEPAD_REBIND_USED action=" << state->options.scripted_rebind_action
                      << " button=SOUTH\n";
        if (state->frame == 7 && scripted_action_held && state->options.scripted_profile_check)
            std::cout << "TC_GAMEPAD_PROFILE_USED action=" << state->options.scripted_rebind_action
                      << " button=SOUTH\n";
        // An acceptance-script route is frame-driven, not a physical held key:
        // WM_KILLFOCUS may clear key state when another test window appears.
        const bool scripted_move_right = state->options.scripted_input &&
            state->frame < state->options.frames / 2;
        const float keyboard_x = ((scripted_move_right || held(bound_key("move_right"))) ? 1.0F : 0.0F) -
                                 (held(bound_key("move_left")) ? 1.0F : 0.0F);
        const float keyboard_y = (held(bound_key("move_forward")) ? 1.0F : 0.0F) -
                                 (held(bound_key("move_backward")) ? 1.0F : 0.0F);
        const bool has_weapon_inventory = std::any_of(
            state->runtime.world().tick.begin(), state->runtime.world().tick.end(),
            [](const auto& node) { return node.operation == "combat.weapon_inventory"; });
        float x = std::abs(gamepad.move_x) > 0.001F ? gamepad.move_x : keyboard_x;
        const float y = std::abs(gamepad.move_y) > 0.001F ? gamepad.move_y : keyboard_y;
        // Arena-style D-pad weapon cycling is an action, not a locomotion axis.
        // Preserve simultaneous left-stick movement, but do not let a neutral
        // stick inherit the generic D-pad movement fallback on the switch frame.
        if (has_weapon_inventory && (gamepad.dpad_left || gamepad.dpad_right) &&
            std::abs(gamepad_snapshot.left_x) < 4096) x = keyboard_x;
        const bool ui_active = state->focused_ui_button >= 0;
        if (!ui_active && std::hypot(gamepad.aim_x, gamepad.aim_y) > 0.001F) {
            state->runtime.set_aim_axis(gamepad.aim_x, gamepad.aim_y);
            const bool independent_aim = std::any_of(
                state->runtime.world().tick.begin(), state->runtime.world().tick.end(),
                [](const auto& node) { return node.operation == "character.aim"; });
            if (!independent_aim) {
                state->camera_yaw_degrees = std::remainder(
                    state->camera_yaw_degrees + gamepad.aim_x * 120.0F * delta, 360.0F);
                state->camera_pitch_degrees = std::clamp(
                    state->camera_pitch_degrees - gamepad.aim_y * 90.0F * delta, -60.0F, 60.0F);
                state->runtime.set_camera_orbit(
                    state->camera_yaw_degrees, state->camera_pitch_degrees);
            }
        }
        if (gamepad.connected && state->frame == 0 && state->options.scripted_gamepad_demo)
            std::cout << "TC_GAMEPAD_INPUT source=simulated index=0\n";
        if(state->options.scripted_terrain_review){
            const int frame=state->frame;
            // Walk up, settle, walk down, settle, then reverse at a jog.
            const float axis=(frame>=60&&frame<600)?0.3F:(frame>=660&&frame<1200)?-0.3F:(frame>=1260&&frame<1320)?0.7F:(frame>=1320&&frame<1380)?-0.7F:0.0F;
            state->runtime.set_input_axis(0.0F,axis);
            state->runtime.set_stance_pressed(false,false);
            state->runtime.set_jump_pressed(false);
        }else if(state->options.scripted_animation_baseline){
            const int frame=state->frame;
            float test_x=0.0F,test_y=0.0F;
            if(frame>=120&&frame<2040){
                const bool run=frame>=1080;
                const int sector=(frame-(run?1080:120))/120;
                const double angle=sector*3.14159265358979323846/4.0;
                const double magnitude=run?1.0:0.3;
                test_x=static_cast<float>(std::sin(angle)*magnitude);
                test_y=static_cast<float>(std::cos(angle)*magnitude);
            }
            if(frame>=2280&&frame<2400)test_y=0.6F;
            if(frame>=2520&&frame<2640)test_y=1.0F;
            if(frame>=2880&&frame<2940)test_y=1.0F;
            if(frame>=2940&&frame<3000)test_y=-1.0F;
            if(frame>=3120&&frame<3240){test_x=0.3F*0.3826834324F;test_y=0.3F*0.9238795325F;}
            if(frame>=3240&&frame<3360){test_x=0.9238795325F;test_y=0.3826834324F;}
            if(frame>=3360&&frame<3480)test_x=0.6F;
            if(frame>=3480&&frame<3600)test_x=1.0F;
            if(frame==3660)state->runtime.set_camera_orbit(45.0F,0.0F);
            state->runtime.set_input_axis(test_x,test_y);
            state->runtime.set_jump_pressed(frame==2760);
            state->runtime.set_stance_pressed((frame>=2160&&frame<2400)||(frame>=3360&&frame<3480),(frame>=2400&&frame<2640)||(frame>=3480&&frame<3600));
            state->runtime.set_gait_pressed(frame>=120&&frame<480,frame>=1080&&frame<2040);
            state->runtime.set_melee_pressed(frame==330||frame==3630);
        }else{
        state->runtime.set_input_axis(ui_active ? 0.0F : x, ui_active ? 0.0F : y);
        state->runtime.set_jump_pressed(!ui_active && (held(bound_key("jump")) || gamepad.jump));
        const bool crouch_active = state->options.scripted_mode ?
            (held(bound_key("crouch")) || gamepad.crouch) : state->crouch_toggled;
        const bool crawl_active = state->options.scripted_mode ?
            (held(bound_key("crawl")) || gamepad.crawl) : state->crawl_toggled;
        state->runtime.set_stance_pressed(!ui_active && crouch_active,
                                          !ui_active && crawl_active);
        state->runtime.set_gait_pressed(!ui_active && held(bound_key("walk")),
                                        !ui_active && held(bound_key("sprint")));
        state->runtime.set_melee_pressed(
            !ui_active && (held(bound_key("melee")) || gamepad.right_shoulder));
        state->runtime.set_fighting_actions(
            !ui_active && (state->primary_action_pressed || gamepad.primary_action || held(bound_key("attack"))),
            !ui_active && (state->secondary_action_pressed || gamepad.secondary_action ||
                           gamepad.left_shoulder || held(bound_key("guard"))),
            !ui_active && (gamepad.right_shoulder || held(bound_key("throw"))));
        const bool fighting_template = std::any_of(
            state->runtime.world().tick.begin(), state->runtime.world().tick.end(),
            [](const auto& node) { return node.operation == "fighting.versus"; });
        if (fighting_template) {
            const auto second_snapshot = poll_xbox_controller(
                state->second_gamepad_index, state->gamepad_index);
            const auto second_gamepad = tc::runtime::map_gamepad(
                second_snapshot, state->runtime.world().gamepad_bindings);
            const float second_keyboard_x =
                (held(bound_key("player2_move_right")) ? 1.0F : 0.0F) -
                (held(bound_key("player2_move_left")) ? 1.0F : 0.0F);
            const bool second_keyboard_active = std::abs(second_keyboard_x) > 0.001F ||
                held(bound_key("player2_jump")) || held(bound_key("player2_attack")) ||
                held(bound_key("player2_guard")) || held(bound_key("player2_throw"));
            if (second_gamepad.connected || second_keyboard_active) {
                if (!state->second_player_joined)
                    std::cout << "TC_LOCAL_PLAYER_JOINED slot=2 source="
                              << (second_gamepad.connected ? "gamepad" : "keyboard") << '\n';
                state->second_player_joined = true;
            }
            const float second_x = std::abs(second_gamepad.move_x) > 0.001F ?
                second_gamepad.move_x : second_keyboard_x;
            state->runtime.set_fighting_opponent_controls(
                !ui_active ? second_x : 0.0F,
                !ui_active && (second_gamepad.jump || held(bound_key("player2_jump"))),
                !ui_active && (second_gamepad.primary_action || held(bound_key("player2_attack"))),
                !ui_active && (second_gamepad.secondary_action || second_gamepad.left_shoulder ||
                               held(bound_key("player2_guard"))),
                !ui_active && (second_gamepad.right_shoulder || held(bound_key("player2_throw"))),
                state->second_player_joined);
        } else {
            state->runtime.set_fighting_opponent_controls(0.0F, false, false, false, false, false);
        }
        state->runtime.set_vehicle_controls(
            !ui_active && bindings.contains("reverse") && held(bound_key("reverse")) ? -1.0F :
            !ui_active ? std::max(gamepad.right_trigger, held(bound_key("move_forward")) ? 1.0F : 0.0F) : 0.0F,
            !ui_active ? std::max(gamepad.left_trigger, held(bound_key("move_backward")) ? 1.0F : 0.0F) : 0.0F,
            !ui_active ? x : 0.0F);
        state->runtime.set_vehicle_actions(
            !ui_active && (held(bound_key("handbrake")) || gamepad.face_south),
            !ui_active && (held(bound_key("headlights")) || gamepad.dpad_up),
            !ui_active && (held(bound_key("reset_vehicle")) || gamepad.face_west));
        state->runtime.set_xr_actions(
            !ui_active && (held(bound_key("teleport")) || gamepad.primary_action),
            !ui_active && (held(bound_key("grab")) || gamepad.left_shoulder || gamepad.right_shoulder));
        state->runtime.set_ar_actions(
            !ui_active && (held(bound_key("place_object")) || gamepad.face_south),
            !ui_active && (held(bound_key("reset_ar_session")) || gamepad.face_north));
        state->runtime.set_combat_actions(
            !ui_active && (state->primary_action_pressed || gamepad.primary_action ||
                           held(bound_key("attack")) || held(bound_key("fire"))),
            !ui_active && (held(bound_key("reload")) || gamepad.face_west),
            !ui_active && (state->secondary_action_pressed || gamepad.secondary_action));
        int weapon_switch_direction = state->mouse_wheel_delta > 0.0F ? 1 :
            (state->mouse_wheel_delta < 0.0F ? -1 : 0);
        if (newly_pressed & tc::runtime::gamepad_dpad_right) weapon_switch_direction = 1;
        if (newly_pressed & tc::runtime::gamepad_dpad_left) weapon_switch_direction = -1;
        state->runtime.set_combat_weapon_switch(ui_active ? 0 : weapon_switch_direction);
        state->runtime.set_interaction_actions(
            !ui_active && (held(bound_key("flashlight")) || gamepad.dpad_up),
            !ui_active && (held(bound_key("interact")) || gamepad.face_west));
        state->runtime.set_combat_mobility_actions(
            !ui_active && (state->target_lock_pressed || gamepad.right_stick_press),
            !ui_active && (held(bound_key("dodge")) || gamepad.face_east));
        state->runtime.set_platforming_actions(
            !ui_active && (held(bound_key("dash")) || gamepad.face_east),
            !ui_active && (held(bound_key("drop_through")) || gamepad.dpad_down));
        state->runtime.set_strategy_actions(
            !ui_active && (state->secondary_action_pressed || held(bound_key("guard"))),
            !ui_active ? state->mouse_wheel_delta : 0.0F);
        int control_group = 0;
        if (!ui_active) {
            for (int candidate = 1; candidate <= 9; ++candidate) {
                const std::string action = "control_group_" + std::to_string(candidate);
                const int key = bound_key(action.c_str());
                if (key > 0 && held(key) &&
                    !state->previous_pressed_keys[static_cast<std::size_t>(key)]) {
                    control_group = candidate;
                    break;
                }
            }
        }
        state->runtime.set_strategy_control_group(
            control_group, control_group != 0 && held(bound_key("control_group_assign")));
        state->mouse_wheel_delta = 0.0F;
        }
        if (state->options.scripted_ragdoll) {
            const auto& physical_bindings = state->runtime.world().physical_animation_bindings;
            if (!physical_bindings.empty() && state->frame == 30) {
                auto root = state->runtime.world().find_entity("Character");
                if (root == 0U) root = physical_bindings.front().body;
                const bool entered = state->runtime.enter_ragdoll(
                    physical_bindings.front().skeleton_id, root, 0.2, 0.0);
                std::cout << (entered ? "TC_RAGDOLL_SCRIPT_ENTER_OK" : "TC_RAGDOLL_SCRIPT_ENTER_FAILED") << '\n';
            }
            if (!physical_bindings.empty() && state->frame == 78) {
                const std::string clip = state->runtime.active_animation_id();
                const bool recovered = state->runtime.recover_ragdoll(
                    physical_bindings.front().skeleton_id, 0.35, 0.45, clip, clip);
                std::cout << (recovered ? "TC_RAGDOLL_SCRIPT_RECOVER_OK" : "TC_RAGDOLL_SCRIPT_RECOVER_FAILED") << '\n';
            }
        }
        state->runtime.tick(delta);
        state->previous_pressed_keys = state->pressed_keys;
        if (state->debug_step_pending) {
            state->debug_step_pending = false;
            std::cout << "TC_DEBUG_STEP frame=" << state->frame + 1 << '\n';
        }
        capture_stage("runtime_tick_complete");
        state->audio.update();
        capture_stage("audio_update_complete");
        for (const auto& completion : state->audio.take_completions())
            append_audio_result(state->options, completion.source,
                                completion.completed ? "completed" : "failed", completion.error);
        if (state->options.scripted_audio_restart && state->audio_restart_requested &&
            !state->audio_restart_replayed) {
            std::string audio_error;
            const bool replayed = state->audio.play(argument_path(state->restart_audio_source),
                                                    1.0F, audio_error);
            append_audio_restart_result(state->options, "replay", replayed, audio_error,
                                        state->audio.active_voices(), state->audio.muted(),
                                        state->audio.monitoring_default_output());
            state->audio_restart_replayed = true;
        }
        ++state->frame;
        if (state->options.break_player_x && !state->debug_breakpoint_fired) {
            const auto& world = state->runtime.world();
            const auto player = world.find_entity("Player");
            const auto found = world.transforms.find(player);
            if (player != 0U && found != world.transforms.end() &&
                found->second.position.x >= *state->options.break_player_x) {
                state->debug_breakpoint_fired = true;
                state->debug_paused = true;
                state->debug_presented_frame = -1;
                std::cout << "TC_DEBUG_BREAK condition=player_x frame=" << state->frame
                          << " player_x=" << found->second.position.x << '\n';
            }
        }
        if (state->ui_status_expires_at >= 0 && state->frame >= state->ui_status_expires_at) {
            for (auto& widget : state->runtime.world().ui_widgets)
                if (widget.id == "objective" && widget.type == "text") {
                    widget.text = state->ui_status_original;
                    break;
                }
            state->ui_status_expires_at = -1;
        }
        append_traces(state->options, state->runtime, state->logged_traces);
        capture_stage("event_trace_complete");
        while (const auto* pending = next_player_event(state->runtime, state->played_events)) {
            const auto& event = *pending;
            if (event.starts_with("Audio:")) {
                std::string source = event.substr(6);
                if (const auto asset = state->runtime.world().assets.find(source); asset != state->runtime.world().assets.end()) {
                    source = path_utf8(asset->second.source);
                }
                std::string audio_error;
                const bool submitted = state->audio.play(argument_path(source), 1.0F, audio_error);
                append_audio_result(state->options, source, submitted ? "submitted" : "failed",
                                    audio_error, state->audio.active_voices());
                if (state->options.scripted_audio_restart && submitted &&
                    state->restart_audio_source.empty()) state->restart_audio_source = source;
                if (!submitted) {
                    OutputDebugStringA(("TC Audio: " + audio_error + "\n").c_str());
                }
            } else if (event == "SaveRequested") {
                save_windowed_game(*state, "event");
            } else if (event.starts_with("Ragdoll")) {
                std::cout << "TC_RAGDOLL_EVENT " << event << '\n';
            }
        }
        if (state->options.scripted_audio_restart && !state->audio_restart_requested &&
            !state->restart_audio_source.empty()) {
            const auto active = state->audio.active_voices();
            std::string audio_error;
            const bool mute_applied = state->audio.set_muted(true, audio_error);
            state->audio.request_output_restart();
            append_audio_restart_result(state->options, "requested", active > 0 && mute_applied,
                                        audio_error, active,
                                        state->audio.muted(),
                                        state->audio.monitoring_default_output());
            state->audio_restart_requested = true;
        }
        std::string renderer_error;
        capture_stage("render_call_begin");
        const auto render_start = Clock::now();
        if (state->gpu.ready()) {
            const bool capture_this_frame = !state->options.screenshot.empty() &&
                !state->screenshot_written && state->frame >= state->options.screenshot_frame;
            std::filesystem::path periodic_capture;
            const std::filesystem::path* capture_path = capture_this_frame ? &state->options.screenshot : nullptr;
            if(!capture_path&&state->options.capture_every>0&&!state->options.capture_directory.empty()&&state->frame%state->options.capture_every==0){
                std::error_code directory_error;
                std::filesystem::create_directories(state->options.capture_directory,directory_error);
                if(directory_error){state->render_failed=true;DestroyWindow(window);return 0;}
                periodic_capture = capture_path_for_frame(state->options, state->frame);
                capture_path = &periodic_capture;
            }
            bool rendered = false;
            try {
                rendered = state->gpu.render(state->runtime.world(), renderer_error, capture_path);
            } catch (const std::exception& exception) {
                renderer_error = "Renderer frame failed: " + std::string(exception.what());
            } catch (...) {
                renderer_error = "Renderer frame failed with an unknown exception.";
            }
            if (!rendered) {
                std::cerr << "error: renderer frame failed: " << renderer_error << '\n';
                state->render_failed = true;
                DestroyWindow(window);
                return 0;
            }
            if (capture_this_frame) state->screenshot_written = true;
        } else {
            InvalidateRect(window, nullptr, FALSE);
        }
        const double render_wall_ms = std::chrono::duration<double, std::milli>(
            Clock::now() - render_start).count();
        if ((state->options.scripted_input || state->options.scripted_rebind_ui ||
             state->options.scripted_audio_mute_ui) &&
            (state->frame == 3 || (state->options.scripted_audio_mute_ui &&
                                   !state->options.scripted_audio_mute_once && state->frame == 10))) {
            const auto& world = state->runtime.world();
            RECT client{};
            GetClientRect(window, &client);
            const auto layout = tc::runtime::layout_ui_widgets(
                world, static_cast<float>(client.right), static_cast<float>(client.bottom),
                state->ui_scale);
            for (std::size_t index = 0; index < world.ui_widgets.size(); ++index) {
                const auto& widget = world.ui_widgets[index];
                if (!layout[index].visible || widget.type != "button" || widget.on_activate.empty() ||
                    (state->options.scripted_rebind_ui &&
                     widget.on_activate != "rebind_" + state->options.scripted_rebind_action) ||
                    (state->options.scripted_audio_mute_ui && widget.on_activate != "audio_toggle")) continue;
                const auto& bounds = layout[index];
                const int click_x = static_cast<int>(bounds.x + bounds.width * 0.5F);
                const int click_y = static_cast<int>(bounds.y + bounds.height * 0.5F);
                PostMessageW(window, WM_LBUTTONUP, 0, MAKELPARAM(click_x, click_y));
                break;
            }
        }
        try {
            append_profile(state->options, state->runtime, state->frame, &state->gpu,
                           frame_interval_ms, delta, render_wall_ms);
        } catch (const std::exception& exception) {
            std::cerr << "error: frame profile failed: " << exception.what() << '\n';
            state->render_failed = true;
            DestroyWindow(window);
            return 0;
        } catch (...) {
            std::cerr << "error: frame profile failed with an unknown exception.\n";
            state->render_failed = true;
            DestroyWindow(window);
            return 0;
        }
        if (state->options.frames > 0 && state->frame >= state->options.frames) {
            DestroyWindow(window);
        } else if (state->options.soak_seconds > 0.0 &&
                   std::chrono::duration<double>(Clock::now() - state->started).count() >=
                       state->options.soak_seconds) {
            std::cout << "TC_SOAK_COMPLETE seconds=" << state->options.soak_seconds
                      << " frames=" << state->frame << '\n';
            DestroyWindow(window);
        }
        return 0;
    }
    if (message == WM_KEYDOWN && state != nullptr) {
        if (wparam == VK_TAB) {
            if ((lparam & (1LL << 30)) == 0)
                focus_ui_button(*state, window, (GetKeyState(VK_SHIFT) & 0x8000) ? -1 : 1);
            return 0;
        }
        if (state->focused_ui_button >= 0 && (wparam == VK_RETURN || wparam == VK_SPACE)) {
            if ((lparam & (1LL << 30)) == 0 && focused_ui_visible(*state, window))
                activate_ui_widget(*state, state->runtime.world().ui_widgets[
                    static_cast<std::size_t>(state->focused_ui_button)]);
            return 0;
        }
        const bool first_press = (lparam & (1LL << 30)) == 0;
        if (first_press && !state->options.scripted_mode && state->focused_ui_button < 0) {
            const auto& bindings = state->runtime.world().input_bindings;
            if (const auto crouch = bindings.find("crouch");
                crouch != bindings.end() && static_cast<int>(wparam) == crouch->second) {
                state->crouch_toggled = !state->crouch_toggled;
                if (state->crouch_toggled) state->crawl_toggled = false;
            } else if (const auto crawl = bindings.find("crawl");
                       crawl != bindings.end() && static_cast<int>(wparam) == crawl->second) {
                state->crawl_toggled = !state->crawl_toggled;
                if (state->crawl_toggled) state->crouch_toggled = false;
            }
        }
        if (wparam < state->pressed_keys.size()) state->pressed_keys[static_cast<std::size_t>(wparam)] = true;
        if (state->options.scripted_input || state->options.scripted_gamepad_disconnect_ui ||
            state->options.scripted_gamepad_disconnect_rebind ||
            state->options.scripted_gamepad_switch_ui) {
            const auto& bindings = state->runtime.world().input_bindings;
            const auto move_right = bindings.find("move_right");
            if (move_right != bindings.end() && static_cast<int>(wparam) == move_right->second)
                std::cout << "TC_INPUT_BINDING_USED action=move_right key=" << wparam << '\n';
        }
        if (wparam == VK_ESCAPE) {
            // One physical press performs one dismissal; key auto-repeat must
            // not immediately turn a mouse-look cancel into an app exit.
            if ((lparam & (1LL << 30)) != 0) return 0;
            if (state->mouse_look_active) {
                state->mouse_look_active = false;
                if (GetCapture() == window) ReleaseCapture();
            } else if (state->focused_ui_button >= 0) close_ui_focus(*state);
            else PostMessageW(window, WM_CLOSE, 0, 0);
        }
        if (wparam == VK_F5) {
            save_windowed_game(*state, "hotkey");
        }
        if (wparam == VK_F6) load_windowed_game(*state, "hotkey");
        if (wparam == VK_F9) {
            if (write_debug_snapshot(state->options, state->runtime, state->frame))
                std::cout << "TC_DEBUG_SNAPSHOT_OK frame=" << state->frame << '\n';
            else
                std::cerr << "error: could not write runtime debug snapshot\n";
        }
        if (wparam == VK_F10 && (lparam & (1LL << 30)) == 0) {
            state->debug_paused = !state->debug_paused;
            state->debug_step_pending = false;
            state->debug_presented_frame = -1;
            state->previous = Clock::now();
            std::cout << (state->debug_paused ? "TC_DEBUG_PAUSED frame=" : "TC_DEBUG_RESUMED frame=")
                      << state->frame << '\n';
        }
        if (wparam == VK_F11 && state->debug_paused && (lparam & (1LL << 30)) == 0)
            state->debug_step_pending = true;
        return 0;
    }
    if (message == WM_KEYUP && state != nullptr) {
        if (wparam < state->pressed_keys.size()) state->pressed_keys[static_cast<std::size_t>(wparam)] = false;
        return 0;
    }
    if ((message == WM_LBUTTONDOWN || message == WM_MBUTTONDOWN || message == WM_RBUTTONDOWN) &&
        state != nullptr && !state->options.scripted_mode &&
        state->focused_ui_button < 0) {
        RECT client{};
        GetClientRect(window, &client);
        const float x = static_cast<float>(static_cast<short>(LOWORD(lparam)));
        const float y = static_cast<float>(static_cast<short>(HIWORD(lparam)));
        const auto layout = tc::runtime::layout_ui_widgets(
            state->runtime.world(), static_cast<float>(client.right),
            static_cast<float>(client.bottom), state->ui_scale);
        for (const auto& bounds : layout) {
            if (bounds.visible && x >= bounds.x && x <= bounds.x + bounds.width &&
                y >= bounds.y && y <= bounds.y + bounds.height)
                return 0;
        }
        if (message == WM_LBUTTONDOWN) state->primary_action_pressed = true;
        if (message == WM_RBUTTONDOWN) state->secondary_action_pressed = true;
        if (message == WM_MBUTTONDOWN) state->target_lock_pressed = true;
        state->mouse_look_active = true;
        state->mouse_last_x = static_cast<short>(LOWORD(lparam));
        state->mouse_last_y = static_cast<short>(HIWORD(lparam));
        SetCapture(window);
        return 0;
    }
    if (message == WM_MOUSEMOVE && state != nullptr) {
        RECT client{};
        GetClientRect(window, &client);
        if (client.right > 0 && client.bottom > 0) {
            const float aim_x = std::clamp(
                (2.0F * static_cast<float>(static_cast<short>(LOWORD(lparam))) / client.right) - 1.0F,
                -1.0F, 1.0F);
            const float aim_y = std::clamp(
                1.0F - (2.0F * static_cast<float>(static_cast<short>(HIWORD(lparam))) / client.bottom),
                -1.0F, 1.0F);
            state->runtime.set_aim_axis(aim_x, aim_y);
        }
    }
    if (message == WM_MOUSEMOVE && state != nullptr && state->mouse_look_active) {
        const int x = static_cast<short>(LOWORD(lparam));
        const int y = static_cast<short>(HIWORD(lparam));
        const int dx = std::clamp(x - state->mouse_last_x, -50, 50);
        const int dy = std::clamp(y - state->mouse_last_y, -50, 50);
        state->mouse_last_x = x;
        state->mouse_last_y = y;
        state->camera_yaw_degrees = std::remainder(state->camera_yaw_degrees + 0.18F * dx, 360.0F);
        state->camera_pitch_degrees = std::clamp(state->camera_pitch_degrees + 0.18F * dy, -60.0F, 60.0F);
        state->runtime.set_camera_orbit(state->camera_yaw_degrees, state->camera_pitch_degrees);
        return 0;
    }
    if (message == WM_LBUTTONUP && state != nullptr) state->primary_action_pressed = false;
    if (message == WM_RBUTTONUP && state != nullptr) state->secondary_action_pressed = false;
    if (message == WM_MBUTTONUP && state != nullptr) state->target_lock_pressed = false;
    if (message == WM_MOUSEWHEEL && state != nullptr)
        state->mouse_wheel_delta += static_cast<float>(GET_WHEEL_DELTA_WPARAM(wparam)) / WHEEL_DELTA;
    if ((message == WM_LBUTTONUP || message == WM_MBUTTONUP || message == WM_RBUTTONUP) &&
        state != nullptr && state->mouse_look_active) {
        state->mouse_look_active = false;
        if (GetCapture() == window) ReleaseCapture();
        return 0;
    }
    if (message == WM_CAPTURECHANGED && state != nullptr) {
        state->mouse_look_active = false;
        return 0;
    }
    if (message == WM_KILLFOCUS && state != nullptr) {
        // Automation opens many short-lived Player windows. Only the explicit
        // focus-loss scenario should let an external focus switch interrupt a
        // frame-scripted UI sequence; ordinary play keeps the safety behavior.
        if (state->options.scripted_mode && !state->options.scripted_focus_loss_rebind)
            return 0;
        state->pressed_keys.fill(false);
        state->previous_pressed_keys.fill(false);
        state->mouse_look_active = false;
        state->primary_action_pressed = false;
        state->secondary_action_pressed = false;
        state->target_lock_pressed = false;
        state->mouse_wheel_delta = 0.0F;
        if (GetCapture() == window) ReleaseCapture();
        state->previous_gamepad_buttons = 0;
        if (state->focused_ui_button >= 0 || !state->pending_rebind_action.empty()) {
            const bool cancelled_rebind = !state->pending_rebind_action.empty();
            state->pending_rebind_action.clear();
            update_rebind_labels(*state);
            close_ui_focus(*state);
            std::cout << "TC_UI_FOCUS_LOST pending_rebind_cancelled="
                      << (cancelled_rebind ? 1 : 0) << '\n';
        }
        return 0;
    }
    if (message == WM_LBUTTONUP && state != nullptr) {
        RECT client{};
        GetClientRect(window, &client);
        const auto& world = state->runtime.world();
        if (client.right > 0 && client.bottom > 0) {
            const float x = static_cast<float>(static_cast<short>(LOWORD(lparam)));
            const float y = static_cast<float>(static_cast<short>(HIWORD(lparam)));
            const auto layout = tc::runtime::layout_ui_widgets(
                world, static_cast<float>(client.right), static_cast<float>(client.bottom),
                state->ui_scale);
            for (std::size_t index = world.ui_widgets.size(); index-- > 0;) {
                const auto& bounds = layout[index];
                const auto& widget = world.ui_widgets[index];
                if (!bounds.visible || widget.type != "button" || x < bounds.x || x > bounds.x + bounds.width ||
                    y < bounds.y || y > bounds.y + bounds.height) continue;
                state->mouse_look_active = false;
                if (GetCapture() == window) ReleaseCapture();
                activate_ui_widget(*state, widget);
                return 0;
            }
        }
        return 0;
    }
    if (message == WM_PAINT && state != nullptr) {
        PAINTSTRUCT paint{};
        HDC dc = BeginPaint(window, &paint);
        RECT client{};
        GetClientRect(window, &client);
        if (!state->gpu.ready()) draw_world(dc, client, *state);
        EndPaint(window, &paint);
        return 0;
    }
    if (message == WM_DPICHANGED && state != nullptr) {
        const UINT dpi = HIWORD(wparam);
        state->ui_scale = std::clamp(state->options.ui_scale *
            static_cast<float>(dpi == 0 ? 96U : dpi) / 96.0F, 0.75F, 10.0F);
        state->gpu.set_ui_scale(state->ui_scale);
        const auto* suggested = reinterpret_cast<const RECT*>(lparam);
        if (suggested != nullptr)
            SetWindowPos(window, nullptr, suggested->left, suggested->top,
                         suggested->right - suggested->left,
                         suggested->bottom - suggested->top, SWP_NOZORDER | SWP_NOACTIVATE);
        if (state->focused_ui_button >= 0 && !focused_ui_visible(*state, window))
            close_ui_focus(*state);
        std::cout << "TC_DPI_CHANGED dpi=" << dpi << " ui_scale=" << state->ui_scale << '\n';
        return 0;
    }
    if (message == WM_SIZE && state != nullptr && wparam != SIZE_MINIMIZED &&
        state->focused_ui_button >= 0 && !focused_ui_visible(*state, window))
        close_ui_focus(*state);
    if (message == WM_SIZE && state != nullptr) {
        const bool minimized = wparam == SIZE_MINIMIZED;
        if (minimized != state->window_minimized) {
            state->window_minimized = minimized;
            state->previous = Clock::now();
            std::cout << (minimized ? "TC_WINDOW_MINIMIZED frame=" : "TC_WINDOW_RESTORED frame=")
                      << state->frame << '\n';
            std::string audio_error;
            if (state->audio.set_suspended(minimized, audio_error))
                std::cout << (minimized ? "TC_AUDIO_SUSPENDED frame=" : "TC_AUDIO_RESUMED frame=")
                          << state->frame << '\n';
            else
                std::cerr << "error: audio window lifecycle failed: " << audio_error << '\n';
        }
    }
    if (message == WM_SIZE && state != nullptr && state->gpu.ready() && wparam != SIZE_MINIMIZED) {
        std::string resize_error;
        if (!state->gpu.resize(LOWORD(lparam), HIWORD(lparam), resize_error)) {
            std::cerr << "error: renderer resize failed: " << resize_error << '\n';
            state->render_failed = true;
            DestroyWindow(window);
        }
        state->debug_presented_frame = -1;
        return 0;
    }
    if (message == WM_DESTROY) {
        KillTimer(window, 1);
        PostQuitMessage(0);
        return 0;
    }
        return DefWindowProcW(window, message, wparam, lparam);
    } catch (const std::exception& exception) {
        std::cerr << "error: window frame failed: " << exception.what() << '\n' << std::flush;
    } catch (...) {
        std::cerr << "error: window frame failed with an unknown exception.\n" << std::flush;
    }
    if (state != nullptr) state->render_failed = true;
    if (message != WM_DESTROY && IsWindow(window)) DestroyWindow(window);
    return -1;
}

int run_windowed(const Options& options, HINSTANCE instance) {
    WindowState state(options.renderer);
    state.options = options;
    state.runtime.set_success_trace_enabled(options.trace_graph);
    state.ui_scale = options.ui_scale;
    state.gpu.set_vsync(!options.benchmark_unsynced);
    state.gpu.set_ui_scale(options.ui_scale);
    std::string error;
    if (!state.runtime.load_manifest(options.scene, error)) {
        std::cerr << path_utf8(options.scene) << ":1: error TC0001: " << error << '\n';
        if (options.frames <= 0)
            MessageBoxA(nullptr, error.c_str(), "TC Player", MB_ICONERROR | MB_OK);
        return 2;
    }
    if (!options.save_dir.empty()) state.save_dir = std::filesystem::absolute(options.save_dir);
    else if (options.scripted_input || options.scripted_keyboard_ui ||
             options.scripted_focus_loss_rebind ||
             options.scripted_motion_demo || options.scripted_terrain_review || options.scripted_animation_baseline || options.scripted_motion_soak ||
             options.scripted_gamepad_demo || options.scripted_gamepad_ui ||
             options.scripted_gamepad_load_ui ||
             options.scripted_gamepad_disconnect_ui ||
             options.scripted_gamepad_disconnect_rebind ||
             options.scripted_gamepad_switch_ui ||
             options.scripted_rebind_ui || options.scripted_profile_check ||
             options.scripted_audio_mute_ui || options.scripted_audio_profile_check ||
             options.scripted_audio_restart)
        state.save_dir = options.scene.parent_path();
    else state.save_dir = default_save_dir(options.scene, state.runtime.world().scene_id);
    if (!options.input_profile.empty()) state.input_profile = std::filesystem::absolute(options.input_profile);
    else if (!options.scripted_input && !options.scripted_keyboard_ui &&
             !options.scripted_focus_loss_rebind &&
             !options.scripted_motion_demo && !options.scripted_terrain_review && !options.scripted_animation_baseline &&
             !options.scripted_motion_soak &&
             !options.scripted_gamepad_demo && !options.scripted_gamepad_ui &&
             !options.scripted_gamepad_load_ui &&
             !options.scripted_gamepad_disconnect_ui &&
             !options.scripted_gamepad_disconnect_rebind &&
             !options.scripted_gamepad_switch_ui &&
             !options.scripted_rebind_ui && !options.scripted_profile_check &&
             !options.scripted_audio_mute_ui && !options.scripted_audio_profile_check &&
             !options.scripted_audio_restart)
        state.input_profile = default_scene_profile(options.scene, state.runtime.world().scene_id, ".tcinput");
    if (options.input_profile.empty() && !state.runtime.world().scene_id.empty() &&
        !state.input_profile.empty() && !std::filesystem::exists(state.input_profile) &&
        !std::filesystem::exists(sidecar_path(state.input_profile, ".tmp")) &&
        !std::filesystem::exists(sidecar_path(state.input_profile, ".bak"))) {
        const auto legacy = default_input_profile(options.scene);
        if (std::filesystem::exists(legacy) ||
            std::filesystem::exists(sidecar_path(legacy, ".bak"))) {
            auto bindings = state.runtime.world().gamepad_bindings;
            std::string migration_error;
            if (read_input_profile(legacy, bindings, migration_error) &&
                write_input_profile(state.input_profile, bindings, migration_error))
                std::cout << "TC_GAMEPAD_PROFILE_MIGRATED from=" << path_utf8(legacy) << '\n';
            else
                std::cerr << "TC_GAMEPAD_PROFILE_MIGRATION_FAILED reason=" << migration_error << '\n';
        }
    }
    if (!state.input_profile.empty() &&
        (std::filesystem::exists(state.input_profile) ||
         std::filesystem::exists(sidecar_path(state.input_profile, ".tmp")) ||
         std::filesystem::exists(sidecar_path(state.input_profile, ".bak")))) {
        if (read_input_profile(state.input_profile, state.runtime.world().gamepad_bindings, error)) {
            std::cout << "TC_GAMEPAD_PROFILE_LOADED path=" << path_utf8(state.input_profile) << '\n';
            if (!error.empty()) std::cout << "TC_GAMEPAD_PROFILE_RECOVERED source="
                                          << (error.find("pending") != std::string::npos ? "pending" : "backup") << '\n';
        } else
            std::cerr << "TC_GAMEPAD_PROFILE_REJECTED reason=" << error << '\n';
    }
    update_rebind_labels(state);
    state.runtime.begin_play();
    if (!options.audio_profile.empty()) state.audio_profile = std::filesystem::absolute(options.audio_profile);
    else if (!options.scripted_input && !options.scripted_keyboard_ui &&
             !options.scripted_focus_loss_rebind &&
             !options.scripted_motion_demo && !options.scripted_terrain_review && !options.scripted_animation_baseline &&
             !options.scripted_motion_soak &&
             !options.scripted_gamepad_demo && !options.scripted_gamepad_ui &&
             !options.scripted_gamepad_load_ui &&
             !options.scripted_gamepad_disconnect_ui &&
             !options.scripted_gamepad_disconnect_rebind &&
             !options.scripted_gamepad_switch_ui &&
             !options.scripted_rebind_ui && !options.scripted_profile_check &&
             !options.scripted_audio_mute_ui && !options.scripted_audio_profile_check &&
             !options.scripted_audio_restart) {
        state.audio_profile = default_scene_profile(options.scene, state.runtime.world().scene_id, ".tcaudio");
    }
    if (options.audio_profile.empty() && !state.runtime.world().scene_id.empty() &&
        !state.audio_profile.empty() && !std::filesystem::exists(state.audio_profile) &&
        !std::filesystem::exists(sidecar_path(state.audio_profile, ".tmp")) &&
        !std::filesystem::exists(sidecar_path(state.audio_profile, ".bak"))) {
        auto legacy = default_input_profile(options.scene);
        if (!legacy.empty()) legacy.replace_extension(L".tcaudio");
        if (std::filesystem::exists(legacy) ||
            std::filesystem::exists(sidecar_path(legacy, ".bak"))) {
            bool muted = false;
            std::string migration_error;
            if (read_audio_profile(legacy, muted, migration_error) &&
                write_audio_profile(state.audio_profile, muted, migration_error))
                std::cout << "TC_AUDIO_PROFILE_MIGRATED from=" << path_utf8(legacy) << '\n';
            else
                std::cerr << "TC_AUDIO_PROFILE_MIGRATION_FAILED reason=" << migration_error << '\n';
        }
    }
    if (!state.audio_profile.empty() &&
        (std::filesystem::exists(state.audio_profile) ||
         std::filesystem::exists(sidecar_path(state.audio_profile, ".tmp")) ||
         std::filesystem::exists(sidecar_path(state.audio_profile, ".bak")))) {
        bool persisted_muted = false;
        if (read_audio_profile(state.audio_profile, persisted_muted, error)) {
            const bool recovered_profile = !error.empty();
            const bool recovered_pending_profile = error.find("pending") != std::string::npos;
            if (state.audio.set_muted(persisted_muted, error)) {
                std::cout << "TC_AUDIO_PROFILE_LOADED muted=" << (persisted_muted ? 1 : 0) << '\n';
                if (recovered_profile) std::cout << "TC_AUDIO_PROFILE_RECOVERED source="
                                                 << (recovered_pending_profile ? "pending" : "backup") << '\n';
            } else
                std::cerr << "TC_AUDIO_PROFILE_REJECTED reason=" << error << '\n';
        } else {
            std::cerr << "TC_AUDIO_PROFILE_REJECTED reason=" << error << '\n';
        }
    }
    for (auto& widget : state.runtime.world().ui_widgets) if (widget.on_activate == "audio_toggle") {
        widget.text = state.audio.muted() ? "Audio: Muted" : "Audio: On";
        widget.accessible_name = state.audio.muted() ? "Unmute audio" : "Mute audio";
    }
    std::cout << "TC_AUDIO_PROFILE_STATE muted=" << (state.audio.muted() ? 1 : 0) << '\n';
    const wchar_t* class_name = L"TheEntireWorldTcPlayer";
    WNDCLASSW window_class{};
    window_class.lpfnWndProc = window_proc;
    window_class.hInstance = instance;
    window_class.hCursor = LoadCursor(nullptr, IDC_ARROW);
    window_class.lpszClassName = class_name;
    RegisterClassW(&window_class);
    const std::wstring title = options.pie ? L"TC Play In Editor" : L"The Entire World Player";
    // PIE is a companion window, not a mode switch for the editor. Creating
    // it visible lets Windows activate the new process immediately, which can
    // minimize a fullscreen/maximized Tech Connector window. Realize it
    // hidden, then reveal it without activation; a user click activates it
    // normally when they are ready to play.
    const DWORD extended_style = options.pie ? WS_EX_APPWINDOW : 0;
    HWND window = CreateWindowExW(extended_style, class_name, title.c_str(),
                                  options.borderless ? WS_POPUP : WS_OVERLAPPEDWINDOW,
                                  options.borderless ? 0 : CW_USEDEFAULT,
                                  options.borderless ? 0 : CW_USEDEFAULT,
                                  options.window_width, options.window_height,
                                  nullptr, nullptr, instance, &state);
    if (window == nullptr) return 3;
    if (options.pie) {
        ShowWindow(window, SW_SHOWNOACTIVATE);
        SetWindowPos(window, HWND_TOP, 0, 0, 0, 0,
                     SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW);
    } else {
        ShowWindow(window, SW_SHOW);
    }
    MSG message{};
    while (GetMessageW(&message, nullptr, 0, 0) > 0) {
        TranslateMessage(&message);
        DispatchMessageW(&message);
    }
    for (const auto& trace : state.runtime.debug_trace()) {
        OutputDebugStringA((trace + "\n").c_str());
    }
    if(!options.debug_snapshot.empty()){
        if(write_debug_snapshot(options,state.runtime,state.frame)) {
            std::cout << (options.scripted_template_tasks
                ? "TC_TEMPLATE_TASK_SNAPSHOT_OK frame="
                : "TC_DEBUG_SNAPSHOT_OK frame=") << state.frame << '\n';
        } else {
            std::cerr << "error: could not write debug snapshot\n";
        }
    }
    return state.render_failed ? 4 : 0;
}

// The editor uses a separate process and a non-activating render target. Do
// not initialize the normal player's input, audio, settings or save profiles.
int render_preview_frame(const Options& options, HINSTANCE instance) {
    try {
        std::string error;
        const int width = options.window_width, height = options.window_height;
        HiddenTarget target(width, height, instance);
        if (!target.window) throw std::runtime_error("Could not create the preview render target.");
        tc::runtime::GpuRenderer renderer(options.renderer);
        renderer.set_vsync(false);
        if (!renderer.initialize(target.window, width, height, error)) throw std::runtime_error(error);
        if (options.require_renderer) {
            // Report the initialized device, rather than repeating the requested backend.
            using tc::runtime::RenderBackend;
            const auto backend = renderer.backend();
            const auto adapter = renderer.adapter_info();
            if (adapter.software || (options.renderer != RenderBackend::automatic && options.renderer != backend))
                throw std::runtime_error("Could not start the requested hardware renderer.");
            const char* api = backend == RenderBackend::d3d11 ? "d3d11"
                : backend == RenderBackend::d3d12 ? "d3d12"
                : backend == RenderBackend::vulkan ? "vulkan"
                : backend == RenderBackend::metal ? "metal" : "unknown";
            std::cout << "TC_PREVIEW_DEVICE {\"renderer_backend\":\"" << api << "\",\"gpu_adapter_name\":";
            append_json_string(std::cout, adapter.name);
            std::cout << ",\"gpu_software_adapter\":false}\n" << std::flush;
        }
        if(!options.preview_stream.empty()){
            tc::runtime::EditorPreview preview(renderer,options.preview_stream,options.screenshot_frame);
            preview.serve(options.scene);
            return 0;
        }
        Runtime runtime;
        if (!runtime.load_manifest(options.scene, error)) throw std::runtime_error(error);
        runtime.begin_play();
        // Fixed frame stepping makes successive lighting edits comparable and
        // lets temporal effects accumulate history before capture.
        for (int frame = 0; frame < options.screenshot_frame; ++frame) {
            runtime.tick(1.0F / 60.0F);
            const auto* capture = frame + 1 == options.screenshot_frame ? &options.preview_frame : nullptr;
            if (IsWindowVisible(target.window)) throw std::runtime_error("Preview window became visible.");
            auto& world = runtime.world();
            auto overlay = std::exchange(world.ui_widgets, {});
            const auto focus = std::exchange(world.hud_focus, EntityId{});
            if (!renderer.render(world, error, capture)) throw std::runtime_error(error);
            world.ui_widgets = std::move(overlay);
            world.hud_focus = focus;
        }
        std::cout << "TC_PREVIEW_FRAME_OK " << width << "x" << height << '\n';
        return 0;
    } catch (const std::exception& exc) {
        std::cerr << "Preview failed: " << exc.what() << '\n';
        return 4;
    }
}

std::vector<std::string> windows_arguments() {
    int count = 0;
    LPWSTR* values = CommandLineToArgvW(GetCommandLineW(), &count);
    std::vector<std::string> result;
    for (int index = 0; index < count; ++index) {
        const int size = WideCharToMultiByte(CP_UTF8, 0, values[index], -1, nullptr, 0, nullptr, nullptr);
        std::string text(static_cast<std::size_t>(size), '\0');
        WideCharToMultiByte(CP_UTF8, 0, values[index], -1, text.data(), size, nullptr, nullptr);
        text.pop_back();
        result.push_back(std::move(text));
    }
    LocalFree(values);
    return result;
}

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE, PWSTR, int) {
    const auto options = parse_options(windows_arguments());
    if (options.show_help) { print_usage(); return 0; }
    if (!options.option_error.empty()) { std::cerr << options.option_error << '\n'; return 1; }
    if (options.renderer_capabilities) return print_renderer_capabilities(options);
    if (!options.headless &&
        !SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2) &&
        !AreDpiAwarenessContextsEqual(GetThreadDpiAwarenessContext(),
                                      DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2))
        std::cerr << "TC_DPI_AWARENESS_UNAVAILABLE error=" << GetLastError() << '\n';
    if (options.scene.empty()) {
        std::cerr << "Pass --scene <file.tcruntime>.\n";
        if (options.frames <= 0)
            MessageBoxW(nullptr, L"Pass --scene <file.tcruntime>.", L"TC Player", MB_ICONINFORMATION | MB_OK);
        return 1;
    }
    if (!options.preview_frame.empty() || !options.preview_stream.empty()) return render_preview_frame(options, instance);
    return options.headless ? run_headless(options) : run_windowed(options, instance);
}

#else

int main(int argc, char** argv) {
    std::vector<std::string> arguments(argv, argv + argc);
    const auto options = parse_options(arguments);
    if (options.show_help) { print_usage(); return 0; }
    if (!options.option_error.empty()) { std::cerr << options.option_error << '\n'; return 1; }
    if (options.renderer_capabilities) return print_renderer_capabilities(options);
    if (options.scene.empty()) {
        std::cerr << "Pass --scene <file.tcruntime>.\n";
        return 1;
    }
    return run_headless(options);
}

#endif
