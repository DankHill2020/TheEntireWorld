#include "tc_runtime_core.h"

#include <emscripten.h>
#include <emscripten/html5.h>

#include <GLES3/gl3.h>

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <string>

namespace {

tc::runtime::Runtime runtime;
EMSCRIPTEN_WEBGL_CONTEXT_HANDLE context{};
int frame_count{};
int pointer_events{};
float pointer_x{};
constexpr int canvas_width = 960;
constexpr int canvas_height = 540;

EM_BOOL on_mouse(int event_type, const EmscriptenMouseEvent* event, void*) {
    if (event_type == EMSCRIPTEN_EVENT_MOUSEDOWN) {
        ++pointer_events;
        pointer_x = static_cast<float>(event->canvasX);
        EM_ASM({ window.techConnectorActivateBrowserServices(); });
    }
    return EM_TRUE;
}

EM_BOOL on_touch(int event_type, const EmscriptenTouchEvent* event, void*) {
    if (event_type == EMSCRIPTEN_EVENT_TOUCHSTART && event->numTouches > 0) {
        ++pointer_events;
        pointer_x = static_cast<float>(event->touches[0].canvasX);
        EM_ASM({ window.techConnectorActivateBrowserServices(); });
    }
    return EM_TRUE;
}

void render_world() {
    const float pulse = static_cast<float>(frame_count % 120) / 120.0F;
    glViewport(0, 0, canvas_width, canvas_height);
    glDisable(GL_SCISSOR_TEST);
    glClearColor(0.015F + pulse * 0.02F, 0.035F, 0.10F + pulse * 0.04F, 1.0F);
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
    glEnable(GL_SCISSOR_TEST);
    int index = 0;
    for (const auto& [entity, transform] : runtime.world().transforms) {
        constexpr int size = 34;
        const int center_x = canvas_width / 2 + static_cast<int>(transform.position.x * 24.0F);
        const int center_y = canvas_height / 2 + static_cast<int>(transform.position.z * 18.0F);
        glScissor(
            std::clamp(center_x - size / 2, 0, canvas_width - size),
            std::clamp(center_y - size / 2, 0, canvas_height - size), size, size);
        const float shade = static_cast<float>((entity + static_cast<std::uint32_t>(index)) % 7U) / 7.0F;
        glClearColor(0.2F + shade * 0.7F, 0.75F - shade * 0.35F, 0.25F + shade * 0.5F, 1.0F);
        glClear(GL_COLOR_BUFFER_BIT);
        ++index;
    }
    glDisable(GL_SCISSOR_TEST);
}

void web_frame() {
    const float axis = pointer_events > 0
        ? std::clamp((pointer_x / static_cast<float>(canvas_width)) * 2.0F - 1.0F, -1.0F, 1.0F)
        : (frame_count < 90 ? 1.0F : 0.0F);
    runtime.set_input_axis(axis, 0.0F);
    runtime.set_jump_pressed(frame_count == 30);
    runtime.tick(1.0F / 60.0F);
    render_world();
    ++frame_count;
    if (frame_count == 180) {
        const int entities = static_cast<int>(runtime.world().transforms.size());
        const int events = static_cast<int>(runtime.world().events.size());
        const GLenum graphics_error = glGetError();
        EM_ASM({
            const result = {};
            result.schema = 'tech_connector.web_runtime.v1';
            result.status = $3 === 0 ? 'passed' : 'failed';
            result.frames = $0;
            result.entities = $1;
            result.events = $2;
            result.renderer = 'webgl2';
            result.pointer_events = $4;
            result.width = 960;
            result.height = 540;
            result.gl_error = $3;
            const canvas = document.getElementById('canvas');
            const webgl = canvas.getContext('webgl2');
            const debugInfo = webgl.getExtension('WEBGL_debug_renderer_info');
            result.webgl_vendor = debugInfo ? webgl.getParameter(debugInfo.UNMASKED_VENDOR_WEBGL) : String();
            result.webgl_renderer = debugInfo ? webgl.getParameter(debugInfo.UNMASKED_RENDERER_WEBGL) : String();
            const services = window.techConnectorBrowserServices || {};
            result.browser_service_activations = services.activation_count || 0;
            result.audio_callbacks = services.audio_callbacks || 0;
            result.audio_state = services.audio_state || 'not_started';
            result.local_storage_roundtrip = services.local_storage_roundtrip === true;
            result.indexeddb_roundtrip = services.indexeddb_roundtrip === true;
            result.browser_service_error = services.error || String();
            window.techConnectorResult = result;
            document.getElementById('status').textContent = JSON.stringify(result);
            document.title = result.status === 'passed' ? 'TC_WEB_OK' : 'TC_WEB_FAILED';
            document.body.dataset.tcStatus = result.status;
        }, frame_count, entities, events, static_cast<int>(graphics_error), pointer_events);
        emscripten_cancel_main_loop();
    }
}

}  // namespace

int main() {
    std::string error;
    if (!runtime.load_manifest("/Content/main.tcruntime", error)) {
        std::fprintf(stderr, "TC_WEB_FAILED manifest=%s\n", error.c_str());
        EM_ASM({
            document.getElementById('status').textContent = 'TC_WEB_FAILED manifest';
            document.title = 'TC_WEB_FAILED';
            document.body.dataset.tcStatus = 'failed';
        });
        return 2;
    }
    runtime.begin_play();
    emscripten_set_canvas_element_size("#canvas", canvas_width, canvas_height);
    EmscriptenWebGLContextAttributes attributes;
    emscripten_webgl_init_context_attributes(&attributes);
    attributes.alpha = EM_TRUE;
    attributes.depth = EM_TRUE;
    attributes.majorVersion = 2;
    attributes.minorVersion = 0;
    context = emscripten_webgl_create_context("#canvas", &attributes);
    if (context <= 0 || emscripten_webgl_make_context_current(context) != EMSCRIPTEN_RESULT_SUCCESS) {
        std::fprintf(stderr, "TC_WEB_FAILED webgl2\n");
        return 3;
    }
    emscripten_set_mousedown_callback("#canvas", nullptr, EM_TRUE, on_mouse);
    emscripten_set_touchstart_callback("#canvas", nullptr, EM_TRUE, on_touch);
    EM_ASM({ window.techConnectorInputReady = true; });
    emscripten_set_main_loop(web_frame, 0, EM_TRUE);
    return 0;
}
