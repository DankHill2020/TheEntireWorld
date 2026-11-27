#include "tc_runtime_core.h"

#include <aaudio/AAudio.h>
#include <android/asset_manager.h>
#include <android/input.h>
#include <android/log.h>
#include <android/looper.h>
#include <android/native_activity.h>
#include <android/native_window.h>
#include <EGL/egl.h>
#include <GLES3/gl3.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <string>
#include <thread>

namespace {

constexpr const char* kLogTag = "TechConnector";

struct AndroidAppState {
    ANativeActivity* activity{};
    std::atomic<bool> runtime_started{false};
    std::atomic<bool> destroying{false};
    std::mutex window_mutex;
    std::condition_variable window_ready;
    ANativeWindow* window{};
    std::thread runtime_thread;
    std::mutex input_mutex;
    std::condition_variable input_ready;
    ALooper* input_looper{};
    AInputQueue* input_queue{};
    std::thread input_thread;
    std::atomic<int> touch_events{0};
    std::atomic<float> touch_x{0.0F};
    std::atomic<float> touch_y{0.0F};
};

void log_lifecycle(const char* event) {
    __android_log_print(ANDROID_LOG_INFO, kLogTag, "TC_ANDROID_LIFECYCLE event=%s", event);
}

bool copy_asset(AAssetManager* manager, const char* asset_name,
                const std::filesystem::path& destination, std::string& error) {
    AAsset* asset = AAssetManager_open(manager, asset_name, AASSET_MODE_STREAMING);
    if (asset == nullptr) {
        error = std::string("missing packaged asset: ") + asset_name;
        return false;
    }
    std::error_code directory_error;
    std::filesystem::create_directories(destination.parent_path(), directory_error);
    if (directory_error) {
        AAsset_close(asset);
        error = "cannot create application content directories: " + directory_error.message();
        return false;
    }
    std::ofstream output(destination, std::ios::binary | std::ios::trunc);
    if (!output) {
        AAsset_close(asset);
        error = "cannot create runtime manifest in application storage";
        return false;
    }
    char buffer[64 * 1024];
    for (;;) {
        const int count = AAsset_read(asset, buffer, sizeof(buffer));
        if (count < 0) {
            AAsset_close(asset);
            error = "failed while reading packaged runtime manifest";
            return false;
        }
        if (count == 0) break;
        output.write(buffer, count);
        if (!output) {
            AAsset_close(asset);
            error = "failed while writing runtime manifest to application storage";
            return false;
        }
    }
    AAsset_close(asset);
    return true;
}

bool unpack_content(AAssetManager* manager, const std::filesystem::path& storage,
                    std::string& error) {
    const auto index_path = storage / "content-files.index";
    if (!copy_asset(manager, "Content/files.index", index_path, error)) return false;
    std::ifstream index(index_path);
    if (!index) {
        error = "cannot read packaged content index";
        return false;
    }
    std::string relative;
    while (std::getline(index, relative)) {
        if (!relative.empty() && relative.back() == '\r') relative.pop_back();
        if (relative.empty()) continue;
        const std::filesystem::path safe_relative(relative);
        if (safe_relative.is_absolute() || relative.find("..") != std::string::npos) {
            error = "packaged content index contains an unsafe path";
            return false;
        }
        const std::string asset_name = "Content/" + safe_relative.generic_string();
        if (!copy_asset(manager, asset_name.c_str(), storage / safe_relative, error)) return false;
    }
    return true;
}

void write_result(const std::filesystem::path& result_path, const char* status,
                  int frames, std::size_t entities, std::size_t events,
                  const std::string& error, const char* renderer = "none",
                  int rendered_frames = 0, int width = 0, int height = 0,
                  int touch_events = 0, bool storage_roundtrip = false,
                  int audio_callbacks = 0, std::int64_t audio_frames = 0) {
    std::ofstream output(result_path, std::ios::trunc);
    output << "{\n"
           << "  \"schema\": \"tech_connector.android_app_runtime.v1\",\n"
           << "  \"status\": \"" << status << "\",\n"
           << "  \"frames\": " << frames << ",\n"
           << "  \"entities\": " << entities << ",\n"
           << "  \"events\": " << events << ",\n"
           << "  \"renderer\": \"" << renderer << "\",\n"
           << "  \"rendered_frames\": " << rendered_frames << ",\n"
           << "  \"surface_width\": " << width << ",\n"
           << "  \"surface_height\": " << height << ",\n"
           << "  \"touch_events\": " << touch_events << ",\n"
           << "  \"storage_roundtrip\": " << (storage_roundtrip ? "true" : "false") << ",\n"
           << "  \"audio_callbacks\": " << audio_callbacks << ",\n"
           << "  \"audio_frames\": " << audio_frames << ",\n"
           << "  \"error\": \"";
    for (const char value : error) {
        if (value == '\\' || value == '"') output << '\\';
        if (value == '\n') output << "\\n";
        else if (value != '\r') output << value;
    }
    output << "\"\n}\n";
}

bool verify_scoped_storage(const std::filesystem::path& storage, std::string& error) {
    const auto save_directory = storage / "Saves";
    std::error_code filesystem_error;
    std::filesystem::create_directories(save_directory, filesystem_error);
    if (filesystem_error) {
        error = "could not create app-scoped save directory: " + filesystem_error.message();
        return false;
    }
    const std::string checkpoint =
        "{\"schema\":\"tech_connector.android_checkpoint.v1\",\"frame\":240}\n";
    const auto temporary = save_directory / "qualification-checkpoint.tmp";
    const auto destination = save_directory / "qualification-checkpoint.json";
    {
        std::ofstream output(temporary, std::ios::binary | std::ios::trunc);
        output.write(checkpoint.data(), static_cast<std::streamsize>(checkpoint.size()));
        if (!output) {
            error = "could not write app-scoped checkpoint";
            return false;
        }
    }
    std::filesystem::rename(temporary, destination, filesystem_error);
    if (filesystem_error) {
        error = "could not atomically activate app-scoped checkpoint: " + filesystem_error.message();
        return false;
    }
    std::ifstream input(destination, std::ios::binary);
    const std::string restored((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>());
    if (!input || restored != checkpoint) {
        error = "app-scoped checkpoint roundtrip did not preserve content";
        return false;
    }
    return true;
}

struct AudioProbe {
    std::atomic<int> callbacks{0};
    std::atomic<std::int64_t> frames{0};
    double phase{};
};

aaudio_data_callback_result_t audio_callback(
    AAudioStream*, void* user_data, void* audio_data, std::int32_t frame_count) {
    auto* probe = static_cast<AudioProbe*>(user_data);
    auto* samples = static_cast<float*>(audio_data);
    constexpr double two_pi = 6.28318530717958647692;
    for (std::int32_t frame = 0; frame < frame_count; ++frame) {
        const float sample = static_cast<float>(std::sin(probe->phase) * 0.025);
        probe->phase += two_pi * 220.0 / 48000.0;
        if (probe->phase >= two_pi) probe->phase -= two_pi;
        samples[frame * 2] = sample;
        samples[frame * 2 + 1] = sample;
    }
    probe->callbacks.fetch_add(1);
    probe->frames.fetch_add(frame_count);
    return AAUDIO_CALLBACK_RESULT_CONTINUE;
}

bool verify_mobile_audio(AudioProbe& probe, std::string& error) {
    AAudioStreamBuilder* builder = nullptr;
    AAudioStream* stream = nullptr;
    if (AAudio_createStreamBuilder(&builder) != AAUDIO_OK || builder == nullptr) {
        error = "could not create AAudio stream builder";
        return false;
    }
    AAudioStreamBuilder_setDirection(builder, AAUDIO_DIRECTION_OUTPUT);
    AAudioStreamBuilder_setFormat(builder, AAUDIO_FORMAT_PCM_FLOAT);
    AAudioStreamBuilder_setChannelCount(builder, 2);
    AAudioStreamBuilder_setSampleRate(builder, 48000);
    AAudioStreamBuilder_setPerformanceMode(builder, AAUDIO_PERFORMANCE_MODE_LOW_LATENCY);
    AAudioStreamBuilder_setDataCallback(builder, audio_callback, &probe);
    const aaudio_result_t open_result = AAudioStreamBuilder_openStream(builder, &stream);
    AAudioStreamBuilder_delete(builder);
    if (open_result != AAUDIO_OK || stream == nullptr) {
        error = "could not open AAudio output stream";
        return false;
    }
    if (AAudioStream_requestStart(stream) != AAUDIO_OK) {
        AAudioStream_close(stream);
        error = "could not start AAudio output stream";
        return false;
    }
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(3);
    while (probe.callbacks.load() < 3 && std::chrono::steady_clock::now() < deadline)
        std::this_thread::sleep_for(std::chrono::milliseconds(25));
    AAudioStream_requestStop(stream);
    AAudioStream_close(stream);
    if (probe.callbacks.load() < 3 || probe.frames.load() <= 0) {
        error = "AAudio output callback did not receive frames";
        return false;
    }
    return true;
}

void run_input(AndroidAppState* state) {
    ALooper* looper = ALooper_prepare(ALOOPER_PREPARE_ALLOW_NON_CALLBACKS);
    {
        std::lock_guard lock(state->input_mutex);
        state->input_looper = looper;
        if (state->input_queue != nullptr)
            AInputQueue_attachLooper(state->input_queue, looper, 1, nullptr, nullptr);
    }
    state->input_ready.notify_all();
    while (!state->destroying.load()) {
        int events = 0;
        void* data = nullptr;
        const int identifier = ALooper_pollOnce(100, nullptr, &events, &data);
        if (identifier != 1) continue;
        AInputQueue* queue = nullptr;
        {
            std::lock_guard lock(state->input_mutex);
            queue = state->input_queue;
        }
        if (queue == nullptr) continue;
        AInputEvent* event = nullptr;
        while (AInputQueue_getEvent(queue, &event) >= 0) {
            if (AInputQueue_preDispatchEvent(queue, event) != 0) continue;
            int handled = 0;
            if (AInputEvent_getType(event) == AINPUT_EVENT_TYPE_MOTION) {
                const int action = AMotionEvent_getAction(event) & AMOTION_EVENT_ACTION_MASK;
                if (action == AMOTION_EVENT_ACTION_DOWN || action == AMOTION_EVENT_ACTION_MOVE ||
                    action == AMOTION_EVENT_ACTION_UP) {
                    state->touch_x.store(AMotionEvent_getX(event, 0));
                    state->touch_y.store(AMotionEvent_getY(event, 0));
                    if (action == AMOTION_EVENT_ACTION_DOWN) {
                        const int count = state->touch_events.fetch_add(1) + 1;
                        __android_log_print(
                            ANDROID_LOG_INFO, kLogTag,
                            "TC_ANDROID_TOUCH count=%d x=%.1f y=%.1f", count,
                            state->touch_x.load(), state->touch_y.load());
                    }
                    handled = 1;
                }
            }
            AInputQueue_finishEvent(queue, event, handled);
        }
    }
}

struct EglSurface {
    EGLDisplay display{EGL_NO_DISPLAY};
    EGLSurface surface{EGL_NO_SURFACE};
    EGLContext context{EGL_NO_CONTEXT};
    int width{};
    int height{};

    ~EglSurface() {
        if (display != EGL_NO_DISPLAY) {
            eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
            if (context != EGL_NO_CONTEXT) eglDestroyContext(display, context);
            if (surface != EGL_NO_SURFACE) eglDestroySurface(display, surface);
            eglTerminate(display);
        }
    }
};

bool initialize_gles(ANativeWindow* window, EglSurface& target, std::string& error) {
    target.display = eglGetDisplay(EGL_DEFAULT_DISPLAY);
    EGLint major = 0, minor = 0;
    if (target.display == EGL_NO_DISPLAY || eglInitialize(target.display, &major, &minor) != EGL_TRUE) {
        error = "could not initialize EGL display";
        return false;
    }
    const EGLint config_attributes[] = {
        EGL_SURFACE_TYPE, EGL_WINDOW_BIT, EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT,
        EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8,
        EGL_DEPTH_SIZE, 16, EGL_NONE,
    };
    EGLConfig config{};
    EGLint count = 0;
    if (eglChooseConfig(target.display, config_attributes, &config, 1, &count) != EGL_TRUE || count < 1) {
        error = "could not choose an EGL window configuration";
        return false;
    }
    EGLint format = 0;
    eglGetConfigAttrib(target.display, config, EGL_NATIVE_VISUAL_ID, &format);
    ANativeWindow_setBuffersGeometry(window, 0, 0, format);
    const EGLint context_attributes[] = {EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE};
    target.context = eglCreateContext(target.display, config, EGL_NO_CONTEXT, context_attributes);
    target.surface = eglCreateWindowSurface(target.display, config, window, nullptr);
    if (target.context == EGL_NO_CONTEXT || target.surface == EGL_NO_SURFACE ||
        eglMakeCurrent(target.display, target.surface, target.surface, target.context) != EGL_TRUE) {
        error = "could not create the GLES 3 activity surface";
        return false;
    }
    eglQuerySurface(target.display, target.surface, EGL_WIDTH, &target.width);
    eglQuerySurface(target.display, target.surface, EGL_HEIGHT, &target.height);
    if (target.width <= 0 || target.height <= 0) {
        error = "Android activity returned an empty rendering surface";
        return false;
    }
    return true;
}

bool render_world_frame(const tc::runtime::World& world, EglSurface& target, int frame) {
    const float pulse = static_cast<float>(frame % 120) / 120.0F;
    glViewport(0, 0, target.width, target.height);
    glDisable(GL_SCISSOR_TEST);
    glClearColor(0.015F + pulse * 0.02F, 0.035F, 0.10F + pulse * 0.04F, 1.0F);
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
    glEnable(GL_SCISSOR_TEST);
    int index = 0;
    for (const auto& [entity, transform] : world.transforms) {
        const int size = std::max(12, std::min(target.width, target.height) / 18);
        const int center_x = target.width / 2 + static_cast<int>(transform.position.x * 24.0F);
        const int center_y = target.height / 2 + static_cast<int>(transform.position.z * 18.0F);
        glScissor(
            std::clamp(center_x - size / 2, 0, std::max(0, target.width - size)),
            std::clamp(center_y - size / 2, 0, std::max(0, target.height - size)),
            std::min(size, target.width), std::min(size, target.height));
        const float shade = static_cast<float>((entity + static_cast<std::uint32_t>(index)) % 7U) / 7.0F;
        glClearColor(0.2F + shade * 0.7F, 0.75F - shade * 0.35F, 0.25F + shade * 0.5F, 1.0F);
        glClear(GL_COLOR_BUFFER_BIT);
        ++index;
    }
    glDisable(GL_SCISSOR_TEST);
    return glGetError() == GL_NO_ERROR && eglSwapBuffers(target.display, target.surface) == EGL_TRUE;
}

void run_runtime(AndroidAppState* state) {
    ANativeActivity* activity = state->activity;
    const std::filesystem::path storage(activity->internalDataPath);
    const auto manifest = storage / "main.tcruntime";
    const auto result = storage / "android-runtime-result.json";
    std::string error;
    if (!unpack_content(activity->assetManager, storage, error)) {
        write_result(result, "failed", 0, 0, 0, error);
        __android_log_print(ANDROID_LOG_ERROR, kLogTag, "TC_ANDROID_APP_FAILED error=%s", error.c_str());
        return;
    }

    tc::runtime::Runtime runtime;
    runtime.set_success_trace_enabled(false);
    if (!runtime.load_manifest(manifest, error)) {
        write_result(result, "failed", 0, 0, 0, error);
        __android_log_print(ANDROID_LOG_ERROR, kLogTag, "TC_ANDROID_APP_FAILED error=%s", error.c_str());
        return;
    }
    runtime.begin_play();
    ANativeWindow* window = nullptr;
    {
        std::unique_lock lock(state->window_mutex);
        state->window_ready.wait_for(lock, std::chrono::seconds(10), [&] {
            return state->window != nullptr || state->destroying.load();
        });
        if (state->window != nullptr) {
            window = state->window;
            ANativeWindow_acquire(window);
        }
    }
    EglSurface renderer;
    if (window == nullptr || !initialize_gles(window, renderer, error)) {
        if (window != nullptr) ANativeWindow_release(window);
        write_result(result, "failed", 0, runtime.world().transforms.size(),
                     runtime.world().events.size(), error.empty() ? "activity surface was not created" : error);
        __android_log_print(ANDROID_LOG_ERROR, kLogTag, "TC_ANDROID_APP_FAILED error=%s", error.c_str());
        return;
    }
    // This debug qualification activity remains alive long enough for adb and
    // real touch input to traverse the Android input queue during cold launch.
    constexpr int frame_count = 240;
    int rendered_frames = 0;
    for (int frame = 0; frame < frame_count; ++frame) {
        const bool touched = state->touch_events.load() > 0;
        const float touch_axis = renderer.width > 0
            ? std::clamp((state->touch_x.load() / static_cast<float>(renderer.width)) * 2.0F - 1.0F,
                         -1.0F, 1.0F)
            : 0.0F;
        runtime.set_input_axis(touched ? touch_axis : (frame < frame_count / 2 ? 1.0F : 0.0F), 0.0F);
        runtime.set_jump_pressed(frame == 30);
        runtime.tick(1.0F / 60.0F);
        if (!render_world_frame(runtime.world(), renderer, frame)) {
            error = "GLES frame presentation failed";
            break;
        }
        ++rendered_frames;
    }
    const auto entity_count = runtime.world().transforms.size();
    const auto event_count = runtime.world().events.size();
    const bool storage_roundtrip = verify_scoped_storage(storage, error);
    AudioProbe audio_probe;
    const bool audio_output = storage_roundtrip && verify_mobile_audio(audio_probe, error);
    const bool passed = rendered_frames == frame_count && storage_roundtrip && audio_output;
    write_result(result, passed ? "passed" : "failed", passed ? frame_count : rendered_frames,
                 entity_count, event_count, error, "gles3", rendered_frames,
                 renderer.width, renderer.height, state->touch_events.load(), storage_roundtrip,
                 audio_probe.callbacks.load(), audio_probe.frames.load());
    ANativeWindow_release(window);
    if (!passed) {
        __android_log_print(ANDROID_LOG_ERROR, kLogTag, "TC_ANDROID_APP_FAILED error=%s", error.c_str());
        return;
    }
    __android_log_print(
        ANDROID_LOG_INFO, kLogTag,
        "TC_ANDROID_APP_OK frames=%d entities=%zu events=%zu renderer=gles3 rendered_frames=%d surface=%dx%d touch_events=%d storage=1 audio_callbacks=%d audio_frames=%lld",
        frame_count, entity_count, event_count, rendered_frames, renderer.width, renderer.height,
        state->touch_events.load(), audio_probe.callbacks.load(),
        static_cast<long long>(audio_probe.frames.load()));
}

void on_start(ANativeActivity*) { log_lifecycle("start"); }
void on_resume(ANativeActivity* activity) {
    log_lifecycle("resume");
    auto* state = static_cast<AndroidAppState*>(activity->instance);
    if (state != nullptr && !state->runtime_started.exchange(true))
        state->runtime_thread = std::thread(run_runtime, state);
}
void on_pause(ANativeActivity*) { log_lifecycle("pause"); }
void on_stop(ANativeActivity*) { log_lifecycle("stop"); }
void on_destroy(ANativeActivity* activity) {
    log_lifecycle("destroy");
    auto* state = static_cast<AndroidAppState*>(activity->instance);
    if (state == nullptr) return;
    state->destroying.store(true);
    state->window_ready.notify_all();
    state->input_ready.notify_all();
    {
        std::lock_guard lock(state->input_mutex);
        if (state->input_looper != nullptr) ALooper_wake(state->input_looper);
    }
    if (state->runtime_thread.joinable()) state->runtime_thread.join();
    if (state->input_thread.joinable()) state->input_thread.join();
    {
        std::lock_guard lock(state->window_mutex);
        if (state->window != nullptr) ANativeWindow_release(state->window);
        state->window = nullptr;
    }
    activity->instance = nullptr;
    delete state;
}
void on_input_queue_created(ANativeActivity* activity, AInputQueue* queue) {
    auto* state = static_cast<AndroidAppState*>(activity->instance);
    if (state == nullptr) return;
    std::unique_lock lock(state->input_mutex);
    state->input_ready.wait_for(lock, std::chrono::seconds(2), [&] {
        return state->input_looper != nullptr || state->destroying.load();
    });
    state->input_queue = queue;
    if (state->input_looper != nullptr)
        AInputQueue_attachLooper(queue, state->input_looper, 1, nullptr, nullptr);
    log_lifecycle("input_queue_created");
}
void on_input_queue_destroyed(ANativeActivity* activity, AInputQueue* queue) {
    auto* state = static_cast<AndroidAppState*>(activity->instance);
    if (state == nullptr) return;
    std::lock_guard lock(state->input_mutex);
    if (state->input_queue == queue) {
        AInputQueue_detachLooper(queue);
        state->input_queue = nullptr;
    }
    log_lifecycle("input_queue_destroyed");
}
void on_window_focus(ANativeActivity*, int focused) {
    log_lifecycle(focused != 0 ? "window_focus_gained" : "window_focus_lost");
}
void on_native_window_created(ANativeActivity* activity, ANativeWindow* window) {
    auto* state = static_cast<AndroidAppState*>(activity->instance);
    if (state == nullptr) return;
    {
        std::lock_guard lock(state->window_mutex);
        if (state->window != nullptr) ANativeWindow_release(state->window);
        state->window = window;
        ANativeWindow_acquire(window);
    }
    state->window_ready.notify_all();
    log_lifecycle("window_created");
}
void on_native_window_destroyed(ANativeActivity* activity, ANativeWindow* window) {
    auto* state = static_cast<AndroidAppState*>(activity->instance);
    if (state == nullptr) return;
    {
        std::lock_guard lock(state->window_mutex);
        if (state->window == window) {
            ANativeWindow_release(state->window);
            state->window = nullptr;
        }
    }
    log_lifecycle("window_destroyed");
}

}  // namespace

extern "C" void ANativeActivity_onCreate(ANativeActivity* activity, void*, std::size_t) {
    auto* state = new AndroidAppState{};
    state->activity = activity;
    activity->instance = state;
    state->input_thread = std::thread(run_input, state);
    activity->callbacks->onStart = on_start;
    activity->callbacks->onResume = on_resume;
    activity->callbacks->onPause = on_pause;
    activity->callbacks->onStop = on_stop;
    activity->callbacks->onDestroy = on_destroy;
    activity->callbacks->onWindowFocusChanged = on_window_focus;
    activity->callbacks->onNativeWindowCreated = on_native_window_created;
    activity->callbacks->onNativeWindowDestroyed = on_native_window_destroyed;
    activity->callbacks->onInputQueueCreated = on_input_queue_created;
    activity->callbacks->onInputQueueDestroyed = on_input_queue_destroyed;
    log_lifecycle("create");
}
