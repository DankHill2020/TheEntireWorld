#include "tc_gpu_renderer.h"
#include "tc_job_system.h"
#include "tc_skin_source_validation.h"

#include <algorithm>
#include <array>
#include <cctype>
#include <chrono>
#include <charconv>
#include <string_view>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <deque>
#include <fstream>
#include <iostream>
#include <limits>
#include <sstream>
#include <thread>
#include <unordered_map>
#include <vector>

#if defined(_WIN32)
#include <d3d11.h>
#include <d3d11on12.h>
#include "tc_vulkan_device.h"
#include <d3d12.h>
#if defined(TC_BAKED_SHADERS)
#include "tc_baked_shaders.h"
#else
#include "tc_runtime_shaders.h"
#endif
#include <d2d1_1.h>
#include <DirectXMath.h>
#include <dxgi1_6.h>
#include <wincodec.h>
#include <wrl/client.h>
#endif

namespace tc::runtime {

#if defined(_WIN32)
using Microsoft::WRL::ComPtr;
using namespace DirectX;

namespace {

std::string path_utf8(const std::filesystem::path& path) {
    const auto text = path.u8string();
    return std::string(text.begin(), text.end());
}

bool status_panel(const World::UiWidget& widget) {
    return widget.type == "panel" && widget.responsive_layout && !widget.text.empty() &&
           widget.parent_id.empty() && widget.on_activate.empty() &&
           (widget.anchor_x == 0 || widget.anchor_x == 1) && widget.anchor_x == widget.pivot_x &&
           (widget.anchor_y == 0 || widget.anchor_y == 1) && widget.anchor_y == widget.pivot_y;
}

// A passive HUD may outgrow its safe area on a narrow or high-DPI display.
// Preserve authored sizes when they fit. Leave menus, hierarchies and hit boxes alone.
float fit_status_panels(const World& world, std::vector<UiRect>& layout, float width, float height, float scale) {
    const float left = world.ui_safe_left * scale, right = width - world.ui_safe_right * scale;
    const float top = world.ui_safe_top * scale, bottom = height - world.ui_safe_bottom * scale;
    float leftWidth = 0, rightWidth = 0, topHeight = 0, bottomHeight = 0;
    for (std::size_t i = 0; i < layout.size(); ++i) {
        const auto& widget = world.ui_widgets[i];
        if (!widget.parent_id.empty() || !widget.on_activate.empty() || widget.type == "button") return scale;
        const auto& r = layout[i];
        if (!r.visible || !status_panel(widget)) continue;
        if (widget.anchor_x == 0) leftWidth = std::max(leftWidth, r.x + r.width - left);
        else rightWidth = std::max(rightWidth, right - r.x);
        if (widget.anchor_y == 0) topHeight = std::max(topHeight, r.y + r.height - top);
        else bottomHeight = std::max(bottomHeight, bottom - r.y);
    }
    const float gutter = 8 * scale;
    const float sx = std::clamp((right - left) / (leftWidth + rightWidth + gutter), 0.0F, 1.0F);
    const float sy = std::clamp((bottom - top) / (topHeight + bottomHeight + gutter), 0.0F, 1.0F);
    if (sx == 1 && sy == 1) return scale;
    for (std::size_t i = 0; i < layout.size(); ++i) {
        const auto& widget = world.ui_widgets[i];
        auto& r = layout[i];
        if (!r.visible || !status_panel(widget)) continue;
        const float x = widget.anchor_x == 0 ? left : right, y = widget.anchor_y == 0 ? top : bottom;
        r.x = x + (r.x - x) * sx;
        r.y = y + (r.y - y) * sy;
        r.width *= sx;
        r.height *= sy;
    }
    return std::max(0.75F, scale * std::min(sx, sy));
}

// Retain one top-down glyph surface per renderer. The DC and selected font
// remain local to the drawing thread. A changing clock should not recreate
// a full-screen DIB or walk the space between opposite corners of the HUD.
struct UiGlyphSurface {
    struct Span { LONG left, right; };
    std::vector<Span> rows;
    HBITMAP bitmap{};
    void* data{};
    UiGlyphSurface() = default;
    UiGlyphSurface(const UiGlyphSurface&) = delete;
    UiGlyphSurface& operator=(const UiGlyphSurface&) = delete;
    ~UiGlyphSurface() { reset(); }

    void reset() {
        if (bitmap) DeleteObject(bitmap);
        bitmap = nullptr;
        data = nullptr;
        rows.clear();
    }
    bool prepare(HDC dc, LONG width, LONG height) {
        rows.assign(height, {width, 0});
        if (bitmap) return true;  // Renderer resize resets this alongside the UI target.
        BITMAPINFO info{};
        info.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
        info.bmiHeader.biWidth = width;
        info.bmiHeader.biHeight = -height;
        info.bmiHeader.biPlanes = 1;
        info.bmiHeader.biBitCount = 32;
        info.bmiHeader.biCompression = BI_RGB;
        bitmap = CreateDIBSection(dc, &info, DIB_RGB_COLORS, &data, nullptr, 0);
        if (!bitmap || !data) { reset(); return false; }
        std::memset(data, 0, static_cast<std::size_t>(width) * height * 4U);
        return true;
    }
    void include(RECT rect, LONG width, LONG height) {
        const auto left = std::clamp(rect.left, 0L, width);
        const auto right = std::clamp(rect.right, 0L, width);
        if (left >= right) return;
        for (LONG y = std::max(0L, rect.top); y < std::min(height, rect.bottom); ++y) {
            rows[y].left = std::min(rows[y].left, left);
            rows[y].right = std::max(rows[y].right, right);
        }
    }
};

// The UI bitmap is reused until the document changes. Measure text with the
// font that actually rasterizes it, and share each size across this composition.
class UiLabelFonts {
public:
    explicit UiLabelFonts(float scale) : scale_(scale) {}
    UiLabelFonts(const UiLabelFonts&) = delete;
    UiLabelFonts& operator=(const UiLabelFonts&) = delete;
    ~UiLabelFonts() {
        for (HFONT font : fonts_) if (font) DeleteObject(font);
    }

    HFONT normal() { return font_at(0); }

    void draw(HDC dc, const std::wstring& text, RECT bounds, bool panel) {
        const LONG inset = panel ? std::min(std::lround(12.0F * scale_), (bounds.right - bounds.left) / 8) : 0;
        bounds.left += inset;
        bounds.right -= inset;
        if (bounds.left >= bounds.right || bounds.top >= bounds.bottom) return;
        constexpr UINT flags = DT_LEFT | DT_TOP | DT_WORDBREAK | DT_NOPREFIX;
        const int length = static_cast<int>(text.size());
        for (std::size_t index = 0; index < fonts_.size(); ++index) {
            HFONT font = font_at(index);
            if (!font) continue;
            SelectObject(dc, font);
            RECT measure = bounds;
            const int height = DrawTextW(dc, text.c_str(), length, &measure, flags | DT_CALCRECT);
            if (measure.right <= bounds.right && height <= bounds.bottom - bounds.top) {
                if (panel) bounds.top += (bounds.bottom - bounds.top - height) / 2;
                DrawTextW(dc, text.c_str(), length, &bounds, flags);
                return;
            }
        }
        // Preserve the authored hit area for exceptionally small widgets.
        DrawTextW(dc, text.c_str(), length, &bounds, flags | DT_END_ELLIPSIS);
    }

private:
    HFONT font_at(std::size_t index) {
        auto& font = fonts_[index];
        if (!font) {
            const int size = 22 - 2 * static_cast<int>(index);
            font = CreateFontW(-std::lround(static_cast<float>(size) * scale_), 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE,
                               DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
                               ANTIALIASED_QUALITY, DEFAULT_PITCH | FF_DONTCARE, L"Segoe UI");
        }
        return font;
    }

    float scale_;
    std::array<HFONT, 6> fonts_{};
};

struct Vertex { XMFLOAT3 position; XMFLOAT3 normal; XMFLOAT2 uv; };
struct Constants {
    XMFLOAT4X4 world;
    XMFLOAT4X4 view_projection;
    XMFLOAT4X4 light_view_projection;
    std::array<XMFLOAT4X4,4> spot_shadow_view_projection;
    std::array<XMFLOAT4X4,6> point_shadow_view_projection;
    XMFLOAT4X4 previous_world;
    XMFLOAT4X4 previous_view_projection;
    XMFLOAT4 base_metallic;
    XMFLOAT4 light_roughness;
    XMFLOAT4 sun_color_intensity;
    XMFLOAT4 camera;
    XMFLOAT4 environment;
    XMFLOAT4 sky;
    XMFLOAT4 ground;
    XMFLOAT4 style;
    XMFLOAT4 material_surface;
    XMFLOAT4 subsurface_color;
    XMFLOAT4 character_surface0;
    XMFLOAT4 character_surface1;
    XMFLOAT4 character_surface2;
    XMFLOAT4 character_surface3;
    std::array<XMFLOAT4,8> bounce_position_radius;
    std::array<XMFLOAT4,8> bounce_color_intensity;
    XMFLOAT4 bounce_settings;
    std::array<XMFLOAT4,8> local_light_position_range;
    std::array<XMFLOAT4,8> local_light_direction_type;
    std::array<XMFLOAT4,8> local_light_color_intensity;
    std::array<XMFLOAT4,8> local_light_cone;
    XMFLOAT4 local_light_settings;
    XMFLOAT4 point_shadow_position_range;
    XMFLOAT4 point_shadow_settings;
    XMFLOAT4 groom_displacement;
    XMFLOAT4 groom_previous_displacement;
    XMFLOAT4 grid_origin;
    XMFLOAT4 hard_surface; // roughness aspect ratio, dielectric F0, coat weight and roughness
    XMFLOAT4 tire_plane;  // unit ground normal and loaded radius in world units
    XMFLOAT4 tire_load;   // deflection in world units, inverse unloaded radius
    XMFLOAT4 emissive_radiance;
};

struct PostConstants {
    XMFLOAT4 temporal;
    XMFLOAT4 display;
    XMFLOAT4 grading;
    XMFLOAT4 focus_ring;
    XMFLOAT4 look;
    XMFLOAT4 camera_depth;
    XMFLOAT4 flash;
    XMFLOAT4 vignette;
};

struct SkyConstants {
    XMFLOAT4X4 inverse_view_projection;
    XMFLOAT4 camera;
    XMFLOAT4 sun_direction_radius;
    XMFLOAT4 sun_color_intensity;
    XMFLOAT4 sky;
    XMFLOAT4 ground;
    XMFLOAT4 atmosphere;
    XMFLOAT4 clouds;
    XMFLOAT4 horizon;
    XMFLOAT4 sky_map;     // visible, rotation in turns, brightness, reflected strength
    XMFLOAT4 air;         // extinction per metre, weather weight, wetness, snow
    XMFLOAT4 precipitation; // displacement X/Y, metres per world unit, footprint
    XMFLOAT4 weather_origin;
    XMFLOAT4X4 weather_view_projection;
    XMFLOAT4 shelter;
    XMFLOAT4 ground_snow;
    XMFLOAT4 transport;
    XMFLOAT4 view_size;
    XMFLOAT4 fx_projection;
};

struct GpuGroundMark {
    XMFLOAT4 center_width, forward_length, normal_phase, color_opacity, pattern;
};
static_assert(sizeof(GpuGroundMark) == 80);

struct GpuFxParticle {
    XMFLOAT4 clip;
    XMFLOAT2 motion;
    float radius;
    std::uint32_t flags;
    XMFLOAT4 color;
};
static_assert(sizeof(GpuFxParticle) == 48);

struct SkinConstants {
    std::uint32_t enabled{0};
    std::uint32_t morph_enabled{0};
    std::uint32_t padding[2]{};
};
struct GpuSkinVertex {
    XMFLOAT4 rest_position{};
    XMUINT4 metadata{};
};
struct GpuSkinInfluence { std::uint32_t joint{}; float weight{}; };
struct GpuMorphInfluence { XMFLOAT3 offset{}; std::uint32_t weight_index{}; };
static_assert(sizeof(GpuSkinVertex)==32 && sizeof(GpuSkinInfluence)==8 && sizeof(GpuMorphInfluence)==16,
              "GPU skin buffers must match their HLSL structured-buffer layouts.");

constexpr Vertex vertices[] = {
    {{-0.5F,-0.5F,-0.5F},{0,0,-1},{0,1}},{{0.5F,-0.5F,-0.5F},{0,0,-1},{1,1}},{{0.5F,0.5F,-0.5F},{0,0,-1},{1,0}},{{-0.5F,0.5F,-0.5F},{0,0,-1},{0,0}},
    {{-0.5F,-0.5F,0.5F},{0,0,1},{0,1}},{{0.5F,-0.5F,0.5F},{0,0,1},{1,1}},{{0.5F,0.5F,0.5F},{0,0,1},{1,0}},{{-0.5F,0.5F,0.5F},{0,0,1},{0,0}},
    {{-0.5F,-0.5F,-0.5F},{-1,0,0},{0,1}},{{-0.5F,0.5F,-0.5F},{-1,0,0},{1,1}},{{-0.5F,0.5F,0.5F},{-1,0,0},{1,0}},{{-0.5F,-0.5F,0.5F},{-1,0,0},{0,0}},
    {{0.5F,-0.5F,-0.5F},{1,0,0},{0,1}},{{0.5F,0.5F,-0.5F},{1,0,0},{1,1}},{{0.5F,0.5F,0.5F},{1,0,0},{1,0}},{{0.5F,-0.5F,0.5F},{1,0,0},{0,0}},
    {{-0.5F,-0.5F,-0.5F},{0,-1,0},{0,1}},{{-0.5F,-0.5F,0.5F},{0,-1,0},{1,1}},{{0.5F,-0.5F,0.5F},{0,-1,0},{1,0}},{{0.5F,-0.5F,-0.5F},{0,-1,0},{0,0}},
    {{-0.5F,0.5F,-0.5F},{0,1,0},{0,1}},{{-0.5F,0.5F,0.5F},{0,1,0},{1,1}},{{0.5F,0.5F,0.5F},{0,1,0},{1,0}},{{0.5F,0.5F,-0.5F},{0,1,0},{0,0}},
};
constexpr std::uint16_t indices[] = {0,2,1,0,3,2,4,5,6,4,6,7,8,10,9,8,11,10,12,13,14,12,14,15,16,18,17,16,19,18,20,21,22,20,22,23};

}  // namespace

class GpuRenderer::Implementation {
public:
    explicit Implementation(RenderBackend requested):requested_backend_(requested){}
    void set_vsync(bool enabled) noexcept { vsync_=enabled; }
    void set_cpu_skinning_diagnostic(bool enabled) noexcept { cpu_skinning_diagnostic_=enabled; }
    void set_ui_scale(float scale) noexcept { ui_scale_=std::clamp(scale,0.75F,10.0F);ui_content_key_.clear(); }
    RenderBackend backend()const noexcept{return requested_backend_==RenderBackend::automatic?RenderBackend::d3d11:requested_backend_;}
    RenderBackendCapabilities capabilities() const {
        switch(backend()){
        case RenderBackend::d3d11:
            return {backend(),"Direct3D 11",true,true,true,true,false};
        case RenderBackend::d3d12:
            return {backend(),"Direct3D 12 via D3D11On12",true,true,true,true,false};
        case RenderBackend::vulkan:{
            const bool ready=vulkan::installed();
            return {backend(),"Vulkan via DXVK",ready,ready,ready,ready,false};
        }
        case RenderBackend::metal:
            return {backend(),"Metal",false,false,false,false,false};
        default:
            return {RenderBackend::null_backend,"Null",true,false,false,false,false};
        }
    }
    bool initialize(void* window, int width, int height, std::string& error) {
        if(requested_backend_!=RenderBackend::automatic&&requested_backend_!=RenderBackend::d3d11&&requested_backend_!=RenderBackend::d3d12&&requested_backend_!=RenderBackend::vulkan){error="Requested renderer backend is not available in this build.";return false;}
        if(backend()==RenderBackend::vulkan && !vulkan::activate(error)) return false;
        const HRESULT com_status=CoInitializeEx(nullptr,COINIT_APARTMENTTHREADED);
        com_lifetime_.initialized=SUCCEEDED(com_status);
        D3D_FEATURE_LEVEL level{};
        HRESULT status=S_OK;
        if(backend()==RenderBackend::d3d12){
            status=D3D12CreateDevice(nullptr,D3D_FEATURE_LEVEL_11_0,IID_PPV_ARGS(&d3d12_device_));
            if(FAILED(status)){error="D3D12 hardware device creation failed (HRESULT "+std::to_string(static_cast<unsigned long>(status))+").";return false;}
            D3D12_COMMAND_QUEUE_DESC queue_description{};
            queue_description.Type=D3D12_COMMAND_LIST_TYPE_DIRECT;
            queue_description.Priority=D3D12_COMMAND_QUEUE_PRIORITY_NORMAL;
            status=d3d12_device_->CreateCommandQueue(&queue_description,IID_PPV_ARGS(&d3d12_queue_));
            if(FAILED(status)){error="D3D12 command queue creation failed.";return false;}
            IUnknown* queues[]={d3d12_queue_.Get()};
            const D3D_FEATURE_LEVEL requested_levels[]={D3D_FEATURE_LEVEL_11_1,D3D_FEATURE_LEVEL_11_0};
            status=D3D11On12CreateDevice(
                d3d12_device_.Get(),D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                requested_levels,static_cast<UINT>(std::size(requested_levels)),
                queues,1,0,&device_,&context_,&level);
            if(FAILED(status)||FAILED(device_.As(&d3d11on12_device_))){error="D3D11-on-12 interop device creation failed.";return false;}
            ComPtr<IDXGIFactory2> factory;
            status=CreateDXGIFactory2(0,IID_PPV_ARGS(&factory));
            if(FAILED(status)){error="DXGI factory creation failed for D3D12 presentation.";return false;}
            DXGI_SWAP_CHAIN_DESC1 description{};
            description.Width=static_cast<UINT>(std::max(1,width));
            description.Height=static_cast<UINT>(std::max(1,height));
            description.Format=DXGI_FORMAT_B8G8R8A8_UNORM;
            description.BufferUsage=DXGI_USAGE_RENDER_TARGET_OUTPUT;
            description.BufferCount=2;
            description.SampleDesc.Count=1;
            description.SwapEffect=DXGI_SWAP_EFFECT_FLIP_DISCARD;
            ComPtr<IDXGISwapChain1> swap_chain1;
            status=factory->CreateSwapChainForHwnd(
                d3d12_queue_.Get(),static_cast<HWND>(window),&description,nullptr,nullptr,&swap_chain1);
            if(FAILED(status)||FAILED(swap_chain1.As(&swap_chain_))){error="D3D12 swap chain creation failed.";return false;}
            factory->MakeWindowAssociation(static_cast<HWND>(window),DXGI_MWA_NO_ALT_ENTER);
        }else{
            DXGI_SWAP_CHAIN_DESC description{}; description.BufferCount=2; description.BufferDesc.Width=width; description.BufferDesc.Height=height;
            description.BufferDesc.Format=DXGI_FORMAT_B8G8R8A8_UNORM; description.BufferUsage=DXGI_USAGE_RENDER_TARGET_OUTPUT;
            description.OutputWindow=static_cast<HWND>(window); description.SampleDesc.Count=1; description.Windowed=TRUE; description.SwapEffect=DXGI_SWAP_EFFECT_FLIP_DISCARD;
            status=D3D11CreateDeviceAndSwapChain(nullptr,D3D_DRIVER_TYPE_HARDWARE,nullptr,D3D11_CREATE_DEVICE_BGRA_SUPPORT,nullptr,0,D3D11_SDK_VERSION,&description,&swap_chain_,&device_,&level,&context_);
            if(FAILED(status)){
                error=backend()==RenderBackend::vulkan ? "Vulkan device or swap chain creation failed in DXVK."
                                                       : "D3D11 hardware device creation failed.";
                return false;
            }
            if((backend()==RenderBackend::vulkan)!=vulkan::is_device(device_.Get())){
                error="The active graphics device does not match the requested renderer.";
                return false;
            }
        }
        ComPtr<IDXGIDevice> dxgi_device;
        ComPtr<IDXGIAdapter> adapter;
        ComPtr<IDXGIAdapter1> adapter1;
        DXGI_ADAPTER_DESC1 adapter_description{};
        if(SUCCEEDED(device_.As(&dxgi_device))&&
           SUCCEEDED(dxgi_device->GetAdapter(&adapter))&&
           SUCCEEDED(adapter.As(&adapter1))&&
           SUCCEEDED(adapter1->GetDesc1(&adapter_description))){
            const int utf8_size=WideCharToMultiByte(CP_UTF8,0,adapter_description.Description,-1,nullptr,0,nullptr,nullptr);
            if(utf8_size>1){
                std::vector<char> utf8(static_cast<std::size_t>(utf8_size));
                if(WideCharToMultiByte(CP_UTF8,0,adapter_description.Description,-1,utf8.data(),utf8_size,nullptr,nullptr)>0)
                    adapter_info_.name=utf8.data();
            }
            adapter_info_.vendor_id=adapter_description.VendorId;
            adapter_info_.device_id=adapter_description.DeviceId;
            adapter_info_.dedicated_video_memory_bytes=adapter_description.DedicatedVideoMemory;
            adapter_info_.software=(adapter_description.Flags&DXGI_ADAPTER_FLAG_SOFTWARE)!=0;
        }
        D2D1CreateFactory(D2D1_FACTORY_TYPE_SINGLE_THREADED,__uuidof(ID2D1Factory1),nullptr,
                          reinterpret_cast<void**>(d2d_factory_.GetAddressOf()));
        // Native Windows builds link the exact shader bytes produced by CMake.
        // Cross builds cannot execute the Windows compiler on the build host.
#if defined(TC_BAKED_SHADERS)
        using namespace tc::runtime::shaders;
        auto code=[](const auto& bytes){ return std::pair{std::data(bytes),std::size(bytes)}; };
#else
        std::unordered_map<std::string,ComPtr<ID3DBlob>> compiled;
        if(!shaders::compile_all([&](const char* name,const auto& blob){compiled.emplace(name,blob);},error))return false;
        auto code=[&](const char* name){
            const auto& blob=compiled.at(name);
            return std::pair{blob->GetBufferPointer(),blob->GetBufferSize()};
        };
#endif
        D3D11_INPUT_ELEMENT_DESC layout[]={{"POSITION",0,DXGI_FORMAT_R32G32B32_FLOAT,0,0,D3D11_INPUT_PER_VERTEX_DATA,0},{"NORMAL",0,DXGI_FORMAT_R32G32B32_FLOAT,0,12,D3D11_INPUT_PER_VERTEX_DATA,0},{"TEXCOORD",0,DXGI_FORMAT_R32G32_FLOAT,0,24,D3D11_INPUT_PER_VERTEX_DATA,0}};
        auto load=[&](const auto& entry,auto create,const char* name){
            auto [bytes,size]=code(entry);
            if(SUCCEEDED(create(bytes,size)))return true;
            error=std::string("Could not create D3D shader or vertex layout for ")+name;
            return false;
        };
#if defined(TC_BAKED_SHADERS)
#define TC_SHADER_CODE(name) name
#else
#define TC_SHADER_CODE(name) #name
#endif
#define TC_LOAD_STAGE(kind,name,member) \
        if(!load(TC_SHADER_CODE(name),[&](auto bytes,auto size){ \
            return device_->Create##kind##Shader(bytes,size,nullptr,&member); \
        },#name))return false
        TC_LOAD_STAGE(Vertex,VSMain,vertex_shader_);
        TC_LOAD_STAGE(Vertex,VSFiber,fiber_shader_);
        TC_LOAD_STAGE(Pixel,PSMain,pixel_shader_);
        TC_LOAD_STAGE(Pixel,PSReceiver,receiver_shader_);
        TC_LOAD_STAGE(Pixel,PSSurface,surface_shader_);
        TC_LOAD_STAGE(Pixel,PSSurfaceReceiver,surface_receiver_shader_);
        TC_LOAD_STAGE(Pixel,PSLayer,layer_shader_);
        TC_LOAD_STAGE(Pixel,PSLightTransfer,transfer_shader_);
        TC_LOAD_STAGE(Vertex,VSShadow,shadow_shader_);
        TC_LOAD_STAGE(Vertex,VSPointShadow,point_shadow_vertex_shader_);
        TC_LOAD_STAGE(Geometry,GSPointShadow,point_shadow_geometry_shader_);
        TC_LOAD_STAGE(Vertex,VSPost,post_vertex_shader_);
        TC_LOAD_STAGE(Pixel,PSTemporal,temporal_shader_);
        TC_LOAD_STAGE(Pixel,PSDisplay,display_shader_);
        TC_LOAD_STAGE(Pixel,PSUi,ui_shader_);
        TC_LOAD_STAGE(Pixel,PSAtmosphere,atmosphere_shader_);
        TC_LOAD_STAGE(Vertex,VSPrecipitation,precipitation_vertex_shader_);
        TC_LOAD_STAGE(Pixel,PSPrecipitation,precipitation_shader_);
        TC_LOAD_STAGE(Vertex,VSGroundMark,track_vertex_shader_);
        TC_LOAD_STAGE(Pixel,PSGroundMark,track_shader_);
        TC_LOAD_STAGE(Vertex,VSParticle,fx_vertex_shader_);
        TC_LOAD_STAGE(Pixel,PSParticle,fx_shader_);
        if(!load(TC_SHADER_CODE(VSMain),[&](auto bytes,auto size){
            return device_->CreateInputLayout(layout,3,bytes,size,&layout_);
        },"VSMain"))return false;
#undef TC_LOAD_STAGE
#undef TC_SHADER_CODE
        D3D11_BUFFER_DESC buffer{};buffer.Usage=D3D11_USAGE_IMMUTABLE;buffer.BindFlags=D3D11_BIND_VERTEX_BUFFER;buffer.ByteWidth=sizeof(vertices);D3D11_SUBRESOURCE_DATA data{vertices};device_->CreateBuffer(&buffer,&data,&vertex_buffer_);
        buffer.BindFlags=D3D11_BIND_INDEX_BUFFER;buffer.ByteWidth=sizeof(indices);data.pSysMem=indices;device_->CreateBuffer(&buffer,&data,&index_buffer_);
        buffer.Usage=D3D11_USAGE_DYNAMIC;buffer.CPUAccessFlags=D3D11_CPU_ACCESS_WRITE;buffer.BindFlags=D3D11_BIND_CONSTANT_BUFFER;buffer.ByteWidth=sizeof(Constants);device_->CreateBuffer(&buffer,nullptr,&constants_);
        buffer.ByteWidth=sizeof(SurfaceDetail);
        if(FAILED(device_->CreateBuffer(&buffer,nullptr,&surface_constants_))){
            error="Could not allocate the material surface buffer.";
            return false;
        }
        buffer.ByteWidth=sizeof(LayerParameters);
        if(FAILED(device_->CreateBuffer(&buffer,nullptr,&layer_constants_))){
            error="Could not allocate the material mask buffer.";
            return false;
        }
        buffer.ByteWidth=sizeof(PostConstants);device_->CreateBuffer(&buffer,nullptr,&post_constants_);
        buffer.ByteWidth=sizeof(SkyConstants);device_->CreateBuffer(&buffer,nullptr,&sky_constants_);
        // Skin mode has three fixed values. Joint palettes and morph weights
        // remain per binding, but geometry and shadow draws need no flag upload.
        buffer.ByteWidth=sizeof(SkinConstants);
        buffer.Usage=D3D11_USAGE_IMMUTABLE;
        buffer.CPUAccessFlags=0;
        for(std::size_t mode=0;mode<skin_modes_.size();++mode){
            const SkinConstants flags{mode>0?1U:0U,mode==2?1U:0U,{}};
            const D3D11_SUBRESOURCE_DATA initial{&flags,0,0};
            if(FAILED(device_->CreateBuffer(&buffer,&initial,&skin_modes_[mode]))){
                error="Could not create the skinning mode buffer.";return false;
            }
        }
        D3D11_SAMPLER_DESC sampler{};sampler.Filter=D3D11_FILTER_COMPARISON_MIN_MAG_LINEAR_MIP_POINT;sampler.AddressU=sampler.AddressV=sampler.AddressW=D3D11_TEXTURE_ADDRESS_BORDER;sampler.ComparisonFunc=D3D11_COMPARISON_LESS_EQUAL;sampler.BorderColor[0]=sampler.BorderColor[1]=sampler.BorderColor[2]=sampler.BorderColor[3]=1;device_->CreateSamplerState(&sampler,&shadow_sampler_);
        sampler={};sampler.Filter=D3D11_FILTER_ANISOTROPIC;sampler.AddressU=sampler.AddressV=sampler.AddressW=D3D11_TEXTURE_ADDRESS_WRAP;sampler.MaxAnisotropy=8;sampler.MaxLOD=D3D11_FLOAT32_MAX;device_->CreateSamplerState(&sampler,&material_sampler_);
        // Equirectangular skies wrap east/west but never across their poles.
        sampler.Filter=D3D11_FILTER_MIN_MAG_MIP_LINEAR;
        sampler.AddressV=D3D11_TEXTURE_ADDRESS_CLAMP;
        if(FAILED(device_->CreateSamplerState(&sampler,&panorama_sampler_))){
            error="Cannot create the sky texture sampler.";return false;
        }
        sampler={};sampler.Filter=D3D11_FILTER_MIN_MAG_MIP_POINT;sampler.AddressU=sampler.AddressV=sampler.AddressW=D3D11_TEXTURE_ADDRESS_WRAP;sampler.MaxLOD=D3D11_FLOAT32_MAX;device_->CreateSamplerState(&sampler,&point_sampler_);
        D3D11_RASTERIZER_DESC raster{};raster.FillMode=D3D11_FILL_SOLID;raster.CullMode=D3D11_CULL_BACK;raster.DepthClipEnable=TRUE;device_->CreateRasterizerState(&raster,&default_rasterizer_);
        raster.DepthBias=600;raster.SlopeScaledDepthBias=1.5F;raster.DepthBiasClamp=0.01F;device_->CreateRasterizerState(&raster,&shadow_rasterizer_);
        D3D11_BLEND_DESC ui_blend{};ui_blend.RenderTarget[0].BlendEnable=TRUE;
        ui_blend.RenderTarget[0].SrcBlend=D3D11_BLEND_ONE;
        ui_blend.RenderTarget[0].DestBlend=D3D11_BLEND_INV_SRC_ALPHA;
        ui_blend.RenderTarget[0].BlendOp=D3D11_BLEND_OP_ADD;
        ui_blend.RenderTarget[0].SrcBlendAlpha=D3D11_BLEND_ONE;
        ui_blend.RenderTarget[0].DestBlendAlpha=D3D11_BLEND_INV_SRC_ALPHA;
        ui_blend.RenderTarget[0].BlendOpAlpha=D3D11_BLEND_OP_ADD;
        ui_blend.RenderTarget[0].RenderTargetWriteMask=D3D11_COLOR_WRITE_ENABLE_ALL;
        device_->CreateBlendState(&ui_blend,&ui_blend_state_);
        auto card_raster=raster;
        card_raster.CullMode=D3D11_CULL_NONE;
        card_raster.DepthBias=0;
        card_raster.SlopeScaledDepthBias=0;
        if(FAILED(device_->CreateRasterizerState(&card_raster,&card_rasterizer_))){
            error="Could not create a two-sided card state.";return false;
        }
        D3D11_BLEND_DESC transparent_blend{};transparent_blend.RenderTarget[0].BlendEnable=TRUE;
        transparent_blend.RenderTarget[0].SrcBlend=D3D11_BLEND_SRC_ALPHA;
        transparent_blend.RenderTarget[0].DestBlend=D3D11_BLEND_INV_SRC_ALPHA;
        transparent_blend.RenderTarget[0].BlendOp=D3D11_BLEND_OP_ADD;
        transparent_blend.RenderTarget[0].SrcBlendAlpha=D3D11_BLEND_ONE;
        transparent_blend.RenderTarget[0].DestBlendAlpha=D3D11_BLEND_INV_SRC_ALPHA;
        transparent_blend.RenderTarget[0].BlendOpAlpha=D3D11_BLEND_OP_ADD;
        transparent_blend.RenderTarget[0].RenderTargetWriteMask=D3D11_COLOR_WRITE_ENABLE_ALL;
        device_->CreateBlendState(&transparent_blend,&transparent_blend_state_);
        D3D11_DEPTH_STENCIL_DESC transparent_depth{};transparent_depth.DepthEnable=TRUE;
        transparent_depth.DepthWriteMask=D3D11_DEPTH_WRITE_MASK_ZERO;
        transparent_depth.DepthFunc=D3D11_COMPARISON_LESS_EQUAL;
        device_->CreateDepthStencilState(&transparent_depth,&transparent_depth_state_);
        if(FAILED(CoCreateInstance(CLSID_WICImagingFactory2,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&wic_)))){
            error="Could not initialize Windows Imaging Component for UI and textures.";return false;
        }
        create_solid(0xFFFFFFFF,white_texture_);create_solid(0xFFFF8080,normal_texture_);create_solid(0xFF000000,black_texture_);
        if(!create_shadow(error)||!create_gpu_timers(error))return false;return resize(width,height,error);
    }
    bool resize(int width,int height,std::string& error){
        if(!swap_chain_){error="Cannot resize before the swap chain is initialized.";return false;}
        // Restoring a minimized window can send WM_SIZE with the unchanged client size.
        // The offscreen targets and UI texture are still valid; rebuilding them here
        // introduces a visible redraw/upload hitch for no change in presentation size.
        if(width>0&&height>0&&width==width_&&height==height_&&ready()){
            error.clear();return true;
        }
        context_->OMSetRenderTargets(0,nullptr,nullptr);
        release_wrapped_back_buffer();
        render_target_.Reset();
        staging_.Reset();back_buffer_.Reset();display_target_.Reset();display_texture_.Reset();
        wrapped_back_buffers_.clear();wrapped_back_textures_.clear();wrapped_back_targets_.clear();
        for(auto& [path,image]:ui_image_cache_)image.bitmap.Reset();
        ui_glyphs_.reset();
        ui_labels_.clear();
        ui_target_.Reset();ui_bitmap_.Reset();ui_brush_.Reset();ui_resource_.Reset();ui_texture_.Reset();
        ui_content_key_.clear();
        const HRESULT resize_status=swap_chain_->ResizeBuffers(0,width,height,DXGI_FORMAT_UNKNOWN,0);
        if(FAILED(resize_status)){
            error="Could not resize the swap chain (HRESULT "+std::to_string(static_cast<unsigned long>(resize_status))+"; device reason "+
                  std::to_string(static_cast<unsigned long>(device_->GetDeviceRemovedReason()))+").";
            return false;
        }
        ComPtr<ID3D11Texture2D> back;
        if(backend()==RenderBackend::d3d12){
            constexpr UINT buffer_count=2;
            wrapped_back_buffers_.reserve(buffer_count);wrapped_back_textures_.reserve(buffer_count);wrapped_back_targets_.reserve(buffer_count);
            for(UINT index=0;index<buffer_count;++index){
                ComPtr<ID3D12Resource> native_back;
                if(FAILED(swap_chain_->GetBuffer(index,IID_PPV_ARGS(&native_back)))){error="Could not read a D3D12 swap-chain buffer.";return false;}
                D3D11_RESOURCE_FLAGS flags{};flags.BindFlags=D3D11_BIND_RENDER_TARGET;
                ComPtr<ID3D11Resource> wrapped;
                if(FAILED(d3d11on12_device_->CreateWrappedResource(
                    native_back.Get(),&flags,D3D12_RESOURCE_STATE_COPY_DEST,D3D12_RESOURCE_STATE_PRESENT,
                    IID_PPV_ARGS(&wrapped)))){error="Could not wrap a D3D12 display buffer for renderer interop.";return false;}
                ComPtr<ID3D11Texture2D> texture;
                ComPtr<ID3D11RenderTargetView> target;
                if(FAILED(wrapped.As(&texture))||FAILED(device_->CreateRenderTargetView(texture.Get(),nullptr,&target))){error="Could not create a D3D12 interop display target.";return false;}
                wrapped_back_buffers_.push_back(wrapped);wrapped_back_textures_.push_back(texture);wrapped_back_targets_.push_back(target);
            }
            back=wrapped_back_textures_.front();render_target_=wrapped_back_targets_.front();
        }else if(FAILED(swap_chain_->GetBuffer(0,IID_PPV_ARGS(&back)))||FAILED(device_->CreateRenderTargetView(back.Get(),nullptr,&render_target_))){error="Could not create the display target.";return false;}
        D3D11_TEXTURE2D_DESC display_desc{};
        back->GetDesc(&display_desc);
        display_desc.BindFlags=D3D11_BIND_RENDER_TARGET;
        display_desc.MiscFlags=0;
        if(FAILED(device_->CreateTexture2D(&display_desc,nullptr,&display_texture_))||
           FAILED(device_->CreateRenderTargetView(display_texture_.Get(),nullptr,&display_target_))){
            error="Could not create the offscreen display target.";return false;
        }
        back_buffer_=back;
        if(wic_&&(d2d_factory_||backend()==RenderBackend::vulkan)){
            if(FAILED(wic_->CreateBitmap(width,height,GUID_WICPixelFormat32bppPBGRA,
                                         WICBitmapCacheOnLoad,&ui_bitmap_))){
                error="Could not create the UI bitmap.";return false;
            }
            const auto properties=D2D1::RenderTargetProperties(D2D1_RENDER_TARGET_TYPE_SOFTWARE,
                D2D1::PixelFormat(DXGI_FORMAT_B8G8R8A8_UNORM,D2D1_ALPHA_MODE_PREMULTIPLIED),96.0F,96.0F);
            if(!d2d_factory_ || FAILED(d2d_factory_->CreateWicBitmapRenderTarget(ui_bitmap_.Get(),properties,&ui_target_)) ||
               FAILED(ui_target_->CreateSolidColorBrush(D2D1::ColorF(D2D1::ColorF::White),&ui_brush_))){
                if (backend()!=RenderBackend::vulkan) {
                    error="Could not create the UI software render target.";return false;
                }
                // Direct2D can require native D3D even for a software WIC target.
                // Vulkan keeps the same document, glyphs and GPU compositing pass.
                ui_target_.Reset();
                ui_brush_.Reset();
            } else ui_target_->SetTextAntialiasMode(D2D1_TEXT_ANTIALIAS_MODE_GRAYSCALE);
        }
        width_=width;height_=height;
        return create_frame_resources(current_render_scale_,error);
    }
    struct ConstantUploadFailure { const char* stage; HRESULT status; };

    template<class Block>
    Block* map_constants(ID3D11Buffer* buffer,const char* stage){
        D3D11_MAPPED_SUBRESOURCE mapped{};
        const HRESULT status=context_->Map(buffer,0,D3D11_MAP_WRITE_DISCARD,0,&mapped);
        if(FAILED(status) || !mapped.pData) throw ConstantUploadFailure{stage,status};
        return static_cast<Block*>(mapped.pData);
    }

    bool render(const World& world,std::string& error,const std::filesystem::path* capture_before_present){
        try {
            return render_frame(world,error,capture_before_present);
        } catch(const ConstantUploadFailure& failure) {
            end_gpu_timing();
            history_valid_=false;
            context_->OMSetRenderTargets(0,nullptr,nullptr);
            error=std::string("Failed to upload ")+failure.stage+" constants (HRESULT "+
                  std::to_string(failure.status)+").";
            return false;
        }
    }

    bool render_frame(const World& world,std::string& error,const std::filesystem::path* capture_before_present){
        if(!ready()){error="D3D11 renderer is not ready.";return false;}
        // PIE travel and editor hot reload keep the renderer alive while the
        // package asset set changes. Probe at a low cadence and release every
        // asset-derived CPU/GPU cache as one transaction when that happens;
        // otherwise repeated scene travel would retain old meshes, textures,
        // skin streams and decoded sidecars indefinitely.
        if(frame_index_>=next_asset_cache_probe_frame_){
            // A hot reload can replace only the mask graph, leaving the asset
            // signature unchanged. Drop programs with no live layer owners.
            std::erase_if(custom_layer_shaders_,[](const auto& item){
                return item.first.use_count()==1;
            });
            std::erase_if(layer_fields_,[this](const auto& item){
                return item.second.owner.expired() || item.second.frame+120U<frame_index_;
            });
            std::size_t signature=world.assets.size();
            const auto mix_signature=[&signature](std::size_t row){
                signature^=row+0x9e3779b97f4a7c15ULL+(signature<<6U)+(signature>>2U);
            };
            for(const auto& [id,asset]:world.assets){
                const auto row=std::hash<std::string>{}(id+"\x1f"+asset.content_hash+"\x1f"+asset.type);
                mix_signature(row);
            }
            // Morphs and joint mappings are authored in the runtime manifest,
            // not separate ASSET records. Include their immutable structure
            // and values so PIE reload cannot reuse a buffer built for an old
            // face merely because the mesh files stayed the same. Deliberately
            // exclude live weights and animation_weight: those change every
            // frame and are uploaded through the compact dynamic buffer.
            mix_signature(world.skin_bindings.size());
            for(const auto& [id,skin]:world.skin_bindings){
                mix_signature(std::hash<std::string>{}(
                    id+"\x1f"+skin.mesh_id+"\x1f"+std::to_string(skin.vertex_count)+"\x1f"+
                    std::to_string(skin.maximum_influences)+"\x1f"+skin.rest_positions_asset+"\x1f"+
                    skin.influence_offsets_asset+"\x1f"+skin.joint_indices_asset+"\x1f"+
                    skin.weights_asset));
                for(const auto& joint:skin.joint_ids)mix_signature(std::hash<std::string>{}(joint));
            }
            mix_signature(world.morph_targets.size());
            for(const auto& target:world.morph_targets){
                mix_signature(std::hash<std::string>{}(
                    target.deformer_id+"\x1f"+target.id+"\x1f"+target.mesh_id+"\x1f"+
                    std::to_string(target.vertex_count)));
                mix_signature(std::hash<double>{}(target.minimum));
                mix_signature(std::hash<double>{}(target.maximum));
                mix_signature(target.frames.size());
                for(const auto& frame:target.frames){
                    mix_signature(std::hash<double>{}(frame.weight));
                    mix_signature(frame.deltas.size());
                    for(const auto& delta:frame.deltas){
                        mix_signature(delta.vertex);
                        mix_signature(std::hash<double>{}(delta.offset.x));
                        mix_signature(std::hash<double>{}(delta.offset.y));
                        mix_signature(std::hash<double>{}(delta.offset.z));
                    }
                }
            }
            if(asset_cache_signature_valid_&&signature!=asset_cache_signature_){
                reset_scene();
                for(auto& textures:texture_cache_) textures.clear();
                formation_faces_.clear();
                mesh_cache_.clear();cpu_skin_cache_.clear();
                inverse_bind_frame_cache_.clear();gpu_skin_stream_cache_.clear();gpu_skin_cache_.clear();
            }
            asset_cache_signature_=signature;asset_cache_signature_valid_=true;
            next_asset_cache_probe_frame_=frame_index_+120U;
        }
        const bool trace_capture=capture_before_present&&GetEnvironmentVariableA("TC_CAPTURE_TRACE",nullptr,0)>0;
        const auto capture_stage=[trace_capture](const char* stage){
            if(trace_capture)std::cerr<<"TC_CAPTURE_STAGE "<<stage<<'\n'<<std::flush;
        };
        capture_stage("render_begin");
        gpu_skinned_draws_=cpu_skinned_draws_=0;
        gpu_morphed_draws_=gpu_morph_channels_=gpu_morph_influences_=gpu_morph_weight_updates_=0;
        gpu_morph_buffer_bytes_=0;
        cpu_skin_wall_ms_=0.0F;
        cpu_skin_jobs_submitted_=cpu_skin_jobs_completed_=0;
        cpu_skin_source_vertices_=cpu_skin_render_vertices_=0;
        skinning_error_.clear();
        // Inverse-bind data is immutable package content.  Keep the decoded
        // matrices across frames instead of reopening and reallocating the
        // same sidecar for every skinned draw.  The cache key includes the
        // packaged content hash below, so a rebuilt/hot-reloaded asset cannot
        // reuse stale bytes.
        frame_palettes_.clear();
        inverse_bind_reads_=inverse_bind_cache_hits_=0;
        submitted_geometry_draws_=submitted_shadow_draws_=transparent_draws_=0;
        fibers_drawn_=fiber_fallbacks_=fiber_culled_=fiber_uploads_=0;
        fx_draws_=fx_count_=0;
        fx_flash_=fx_vignette_={};
        // Runtime effects and detached parts are intentionally short-lived.
        // Drop their temporal records as soon as the world removes them so a
        // long editor/PIE session cannot accumulate one transform per spawn.
        std::erase_if(previous_transforms_, [&world](const auto& row) {
            return !world.transforms.contains(row.first) || !world.renderables.contains(row.first);
        });
        resolve_gpu_timing(world.render_settings);
        if(world.render_settings.dynamic_resolution&&!dynamic_resolution_active_){
            adaptive_render_scale_=std::clamp(world.render_settings.render_scale,world.render_settings.minimum_render_scale,world.render_settings.maximum_render_scale);
        }
        // Integer pixel grids must not jitter or accumulate subpixel samples.
        const bool pixel_grid=world.render_settings.integer_scale;
        dynamic_resolution_active_=!pixel_grid&&world.render_settings.dynamic_resolution;
        temporal_enabled_=!pixel_grid&&world.render_settings.upscaler!="native";
        if(world.render_settings.palette_limit==32&&!ensure_pixel_palette(error))return false;
        const float requested_scale=dynamic_resolution_active_?adaptive_render_scale_:std::clamp(world.render_settings.render_scale,0.25F,1.0F);
        const int authored_width=world.render_settings.integer_scale?std::min(width_,world.render_settings.output_width):0;
        const int authored_height=world.render_settings.integer_scale?std::min(height_,world.render_settings.output_height):0;
        const int desired_width=authored_width>0?authored_width:std::max(1,static_cast<int>(std::lround(width_*requested_scale)));
        const int desired_height=authored_height>0?authored_height:std::max(1,static_cast<int>(std::lround(height_*requested_scale)));
        if((desired_width!=render_width_||desired_height!=render_height_||
            bool(motion_target_)!=temporal_enabled_||!depth_resource_)&&
           !create_frame_resources(requested_scale,error,authored_width,authored_height))return false;
        begin_gpu_timing();
        const WorldVector3 camera_world=active_camera(world);
        const WorldVector3 camera_target_world=active_camera_target(world);
        current_render_origin_=render_origin_for(camera_world,world.simulation_settings);
        // Keep the one- and five-metre marks aligned across surfaces and origin shifts.
        const double metres=world.simulation_settings.meters_per_world_unit;
        grid_origin_={static_cast<float>(std::fmod(current_render_origin_.x*metres,5.0)),
                      static_cast<float>(std::fmod(current_render_origin_.y*metres,5.0)),
                      static_cast<float>(std::fmod(current_render_origin_.z*metres,5.0)),
                      static_cast<float>(metres)};
        if(!previous_render_origin_valid_)previous_render_origin_=current_render_origin_;
        const XMVECTOR eye=XMVectorSet(static_cast<float>(camera_world.x-current_render_origin_.x),
                                      static_cast<float>(camera_world.y-current_render_origin_.y),
                                      static_cast<float>(camera_world.z-current_render_origin_.z),world.render_settings.exposure);
        const XMVECTOR camera_target=XMVectorSet(static_cast<float>(camera_target_world.x-current_render_origin_.x),
                                                static_cast<float>(camera_target_world.y-current_render_origin_.y),
                                                static_cast<float>(camera_target_world.z-current_render_origin_.z),1);
        const auto& up=editor_camera_.up;
        const XMVECTOR camera_up=use_editor_camera_?
            XMVectorSet(float(up.x),float(up.y),float(up.z),0):XMVectorSet(0,1,0,0);
        const XMMATRIX view=XMMatrixLookAtLH(eye,camera_target,camera_up);
        XMMATRIX projection=XMMatrixPerspectiveFovLH(XMConvertToRadians(active_fov(world)),float(render_width_)/float(std::max(1,render_height_)),near_clip_,far_clip_);
        if(temporal_enabled_){
            const float jitter_x=halton(frame_index_+1,2)-0.5F,jitter_y=halton(frame_index_+1,3)-0.5F;
            projection.r[2]=XMVectorAdd(projection.r[2],XMVectorSet(jitter_x*2.0F/render_width_,-jitter_y*2.0F/render_height_,0,0));
        }
        const XMMATRIX view_projection=view*projection;
        current_sun_=active_sun(world);current_render_settings_=world.render_settings;
        if(current_render_settings_.weather!="clear"){
            const float overcast=std::clamp(current_render_settings_.weather_intensity,0.0F,1.0F);
            current_sun_.intensity*=1.0F-0.68F*overcast;
        }
        const auto& lighting=world.render_settings;
        const bool physical=!pixel_grid && lighting_model_code(lighting.lighting_model)<1.5F &&
            gi_mode_code(lighting.global_illumination)>0 && lighting.indirect_intensity>0;
        trace_reflections_=physical && lighting.screen_space_reflections && lighting.reflection_strength>0;
        trace_bounce_=physical && lighting.screen_space_bounce && lighting.dynamic_gi_intensity>0 &&
            lighting.maximum_dynamic_gi_sources>0 && lighting.dynamic_gi_distance>0;
        if(!prepare_light_transfer(error))return false;
        build_local_lights(world,view,active_fov(world),float(render_width_)/float(std::max(1,render_height_)));
        build_dynamic_gi_sources(world);
        const XMVECTOR light_direction=XMVector3Normalize(XMVectorSet(current_sun_.direction.x,current_sun_.direction.y,current_sun_.direction.z,0));
        const XMVECTOR light_target=camera_target,light_position=XMVectorSubtract(light_target,XMVectorScale(light_direction,45.0F));
        const XMVECTOR world_up=std::abs(XMVectorGetY(light_direction))>0.98F?XMVectorSet(0,0,1,0):XMVectorSet(0,1,0,0);
        const XMMATRIX light_view=XMMatrixLookAtLH(light_position,light_target,world_up);
        const XMMATRIX light_projection=XMMatrixOrthographicLH(60,60,0.1F,100);
        const float camera_fov=active_fov(world);
        const float camera_aspect=float(render_width_)/float(std::max(1,render_height_));
        std::vector<PreparedDraw> prepared_draws;
        try{
            prepared_draws=prepare_draw_items(world,view,light_view,camera_fov,camera_aspect);
        }catch(const std::exception& exception){
            error="Renderer visibility preparation failed: "+std::string(exception.what());
            return false;
        }catch(...){
            error="Renderer visibility preparation failed with an unknown exception.";
            return false;
        }
        const auto shadow_start=std::chrono::steady_clock::now();
        ID3D11ShaderResourceView* no_spot_shadow=nullptr;
        context_->PSSetShaderResources(13,1,&no_spot_shadow);
        context_->PSSetShaderResources(14,1,&no_spot_shadow);
        const float snowfall=lighting.weather=="snow" && lighting.snow_accumulation_seconds<=0?
            lighting.weather_intensity:0.0F;
        snow_cover_=std::clamp(std::max(snowfall,lighting.initial_snow_cover+float(world.accumulated_snow)),0.0F,1.0F);
        if(!prepare_weather_shelter(world,prepared_draws,eye,error))return false;
        draw_shadow(world,light_view*light_projection,prepared_draws);
        draw_spot_shadow(world,prepared_draws);
        draw_point_shadow(world,prepared_draws);
        if(!skinning_error_.empty()){error=skinning_error_;return false;}
        shadow_wall_ms_=std::chrono::duration<float,std::milli>(std::chrono::steady_clock::now()-shadow_start).count();
        capture_stage("shadow_complete");
        const auto geometry_start=std::chrono::steady_clock::now();
        const float clear[]={world.render_settings.sky_color.x*world.render_settings.exposure,
                             world.render_settings.sky_color.y*world.render_settings.exposure,
                             world.render_settings.sky_color.z*world.render_settings.exposure,1};
        context_->ClearRenderTargetView(scene_target_.Get(),clear);
        if(temporal_enabled_){
            const float clear_motion[]={0,0,0,0};
            context_->ClearRenderTargetView(motion_target_.Get(),clear_motion);
        }
        context_->ClearDepthStencilView(depth_view_.Get(),D3D11_CLEAR_DEPTH|D3D11_CLEAR_STENCIL,1,0);
        D3D11_VIEWPORT viewport{0,0,float(render_width_),float(render_height_),0,1};context_->RSSetViewports(1,&viewport);
        const auto& settings=world.render_settings;
        auto* panorama=material_texture(world,settings.environment_texture,nullptr,true);
        const bool draw_panorama=panorama && settings.skybox_visible && !settings.pixel_sky;
        context_->PSSetSamplers(2,1,panorama_sampler_.GetAddressOf());
        update_sky_constants(view_projection,eye,world.environment_seconds,draw_panorama,projection);
        if(roof_resource_){
            context_->VSSetShaderResources(24,1,roof_resource_.GetAddressOf());
            context_->PSSetShaderResources(24,1,roof_resource_.GetAddressOf());
        }
        ID3D11RenderTargetView* scene_targets[]={scene_target_.Get(),motion_target_.Get(),
            receivers_.target.Get(),gloss_.target.Get()};
        context_->OMSetRenderTargets(trace_reflections_?4:trace_bounce_?3:temporal_enabled_?2:1,
                                     scene_targets,depth_view_.Get());
        bind_geometry();context_->VSSetShader(vertex_shader_.Get(),nullptr,0);
        context_->PSSetShaderResources(0,1,shadow_srv_.GetAddressOf());context_->PSSetSamplers(0,1,shadow_sampler_.GetAddressOf());
        context_->PSSetShaderResources(13,1,spot_shadow_srv_.GetAddressOf());
        context_->PSSetShaderResources(14,1,point_shadow_srv_.GetAddressOf());
        ID3D11SamplerState* active_sampler=world.render_settings.texture_filter=="nearest"?point_sampler_.Get():material_sampler_.Get();
        context_->PSSetSamplers(1,1,&active_sampler);
        if(!world.scientific_volume && volume_.slots[0].view) volume_={};
        for(int transparency_pass=0;transparency_pass<2;++transparency_pass){
          if(transparency_pass && (receivers_.target || !world.ground_tracks.empty())){
              if(receivers_.target) resolve_light_transfer();
              if(!world.ground_tracks.empty() && !draw_ground_marks(world,error)) return false;
              scene_targets[0]=scene_target_.Get();
              context_->OMSetRenderTargets(temporal_enabled_?2:1,scene_targets,depth_view_.Get());
              context_->VSSetShader(vertex_shader_.Get(),nullptr,0);
              context_->PSSetShader(pixel_shader_.Get(),nullptr,0);
          }
          // Fill only pixels that opaque geometry left at the far plane.
          // A transparent surface must still blend against the completed sky.
          if(transparency_pass && (settings.atmosphere_enabled || settings.pixel_sky || draw_panorama)){
              context_->OMSetRenderTargets(1,scene_target_.GetAddressOf(),depth_view_.Get());
              context_->OMSetDepthStencilState(transparent_depth_state_.Get(),0);
              context_->IASetInputLayout(nullptr);
              context_->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
              context_->VSSetShader(post_vertex_shader_.Get(),nullptr,0);
              context_->PSSetShader(atmosphere_shader_.Get(),nullptr,0);
              context_->PSSetShaderResources(6,1,&panorama);
              context_->Draw(3,0);
              context_->OMSetRenderTargets(temporal_enabled_?2:1,scene_targets,depth_view_.Get());
              context_->VSSetShader(vertex_shader_.Get(),nullptr,0);
              context_->PSSetShader(pixel_shader_.Get(),nullptr,0);
          }
          if(transparency_pass && world.scientific_volume){
              if(!draw_volume(world.scientific_volume,world.live_volume,world.environment_seconds,error))return false;
              context_->OMSetRenderTargets(temporal_enabled_?2:1,scene_targets,depth_view_.Get());
              context_->VSSetShader(vertex_shader_.Get(),nullptr,0);
              context_->PSSetShader(pixel_shader_.Get(),nullptr,0);
          }
          context_->OMSetBlendState(transparency_pass?transparent_blend_state_.Get():nullptr,nullptr,0xFFFFFFFF);
          context_->OMSetDepthStencilState(transparency_pass?transparent_depth_state_.Get():nullptr,0);
          // Keep the base pixel shaders free of procedural branches. A change
          // to a material parameter only updates a small constant buffer.
          const bool use_receiver=!transparency_pass && receivers_.target;
          ID3D11PixelShader* active_shader=nullptr;
          const SurfaceDetail* active_detail=nullptr;
          for(const auto& prepared:prepared_draws){
            const auto entity=prepared.entity;
            const auto& owner=*prepared.material;
            const auto& stack=owner.material_layers;
            const bool draw_base=prepared.transparent==(transparency_pass!=0);
            const auto overlays=transparency_pass && stack ? stack->layers.size() : 0;
            if(!draw_base && !overlays)continue;
            const auto& transform=*prepared.transform;
            GpuMesh* render_mesh=prepared.mesh;
            if(!prepared.camera_visible){
                previous_transforms_[entity]=transform;
                continue;
            }
            const auto environment=reflection_environment(world,transform.position);
            current_environment_intensity_=environment.second;
            bind_skinning(world,owner.skin_binding,render_mesh);
            if(!skinning_error_.empty()){error=skinning_error_;return false;}
            const UINT index_count=bind_geometry(render_mesh);
            const auto previous=previous_transforms_.find(entity);
            const Transform& previous_transform=previous==previous_transforms_.end()?transform:previous->second;
            // Opaque owners keep their depth, shadows and receiver pass.
            // The transparent pass shades each layer over the same deformed
            // geometry with LESS_EQUAL, preserving authored stack order.
            for(std::size_t pass=draw_base?0:1;pass<=overlays;++pass){
                const auto* layer=pass?&stack->layers[pass-1]:nullptr;
                const auto& material=layer?layer->material:owner;
                if(layer && !bind_layer(*layer,stack,world.environment_seconds,error)){
                    unbind_skinning();return false;
                }
                auto* shader=layer?layer_shader_.Get():material.surface_detail
                    ? (use_receiver ? surface_receiver_shader_.Get() : surface_shader_.Get())
                    : (use_receiver ? receiver_shader_.Get() : pixel_shader_.Get());
                if(layer && layer->custom_shader){
                    const auto& code=*layer->custom_shader;
                    auto& program=custom_layer_shaders_[layer->custom_shader];
                    if(!program && FAILED(device_->CreatePixelShader(code.data(),code.size(),nullptr,&program))){
                        error="The graphics device rejected the authored layer. Recompile the material for this player.";
                        unbind_skinning();
                        return false;
                    }
                    shader=program.Get();
                }
                if(shader!=active_shader){
                    context_->PSSetShader(shader,nullptr,0);
                    active_shader=shader;
                }
                if(material.surface_detail && material.surface_detail.get()!=active_detail){
                    D3D11_MAPPED_SUBRESOURCE mapped{};
                    if(FAILED(context_->Map(surface_constants_.Get(),0,D3D11_MAP_WRITE_DISCARD,0,&mapped))){
                        error="Could not upload the material surface controls.";
                        return false;
                    }
                    active_detail=material.surface_detail.get();
                    // Resolve elapsed time in double precision before conversion for the
                    // shader. No mutation of shared source controls or per-tick allocations.
                    auto detail=*active_detail;
                    if(detail.animated()) detail.phase=static_cast<float>(detail.phase+world.environment_seconds*detail.speed);
                    std::memcpy(mapped.pData,&detail,sizeof(detail));
                    context_->Unmap(surface_constants_.Get(),0);
                    context_->PSSetConstantBuffers(5,1,surface_constants_.GetAddressOf());
                }
                ID3D11ShaderResourceView* maps[]={
                    material_texture(world,material.base_color_texture,white_texture_.Get(),true),
                    material_texture(world,material.normal_texture,normal_texture_.Get(),false),
                    material_texture(world,material.roughness_texture,white_texture_.Get(),false),
                    material_texture(world,material.metallic_texture,white_texture_.Get(),false),
                    material_texture(world,material.emission_texture,black_texture_.Get(),true),
                    environment.first==settings.environment_texture ? (panorama ? panorama : black_texture_.Get())
                        : material_texture(world,environment.first,black_texture_.Get(),true),
                };
                current_probe_available_=maps[5]!=black_texture_.Get();
                current_global_probe_=environment.first==settings.environment_texture;
                context_->PSSetShaderResources(1,6,maps);
                ID3D11ShaderResourceView* wrinkle_maps[]={
                    material_texture(world,material.wrinkle_forehead_texture,normal_texture_.Get(),false),
                    material_texture(world,material.wrinkle_eye_texture,normal_texture_.Get(),false),
                    material_texture(world,material.wrinkle_mouth_texture,normal_texture_.Get(),false),
                };
                context_->PSSetShaderResources(15,3,wrinkle_maps);
                update_constants(transform,previous_transform,material,view_projection,
                                 previous_view_projection_valid_?previous_view_projection_:view_projection,light_view*light_projection,eye,&owner);
                const bool card=material.surface_detail && material.surface_detail->luminous_card();
                if(card) context_->RSSetState(card_rasterizer_.Get());
                context_->DrawIndexed(index_count,0,0);
                if(card) context_->RSSetState(default_rasterizer_.Get());
                ++submitted_geometry_draws_;
                if(transparency_pass)++transparent_draws_;
                if(!layer && material.surface_detail && material.surface_detail->pattern==5)
                    draw_carpet(world,prepared,eye,render_height_*0.5F*XMVectorGetY(projection.r[1]));
                if(layer && layer->field_side){
                    ID3D11ShaderResourceView* none=nullptr;
                    context_->PSSetShaderResources(26,1,&none);
                }
            }
            unbind_skinning();
            if(transparency_pass || !stack || stack->layers.empty())previous_transforms_[entity]=transform;
          }
        }
        context_->OMSetBlendState(nullptr,nullptr,0xFFFFFFFF);
        context_->OMSetDepthStencilState(nullptr,0);
        if(world.scientific_volume)unbind_volume();
        if((settings.weather=="rain"||settings.weather=="snow") && settings.weather_intensity>0){
            // One procedural draw, depth-tested against the actual world. Never
            // touch motion vectors, the HUD, or the fullscreen sky's depth.
            context_->OMSetRenderTargets(1,scene_target_.GetAddressOf(),depth_view_.Get());
            context_->OMSetBlendState(transparent_blend_state_.Get(),nullptr,0xffffffff);
            context_->OMSetDepthStencilState(transparent_depth_state_.Get(),0);
            context_->IASetInputLayout(nullptr);
            context_->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
            context_->VSSetShader(precipitation_vertex_shader_.Get(),nullptr,0);
            context_->VSSetConstantBuffers(2,1,sky_constants_.GetAddressOf());
            context_->PSSetShader(precipitation_shader_.Get(),nullptr,0);
            context_->Draw(6*static_cast<UINT>(std::ceil(4096*std::clamp(settings.weather_intensity,0.0F,1.0F))),0);
            context_->OMSetBlendState(nullptr,nullptr,0xffffffff);
            context_->OMSetDepthStencilState(nullptr,0);
        }
        if(!world.fx_particles.empty() && !draw_particles(world,prepared_draws,view_projection,projection,error)) return false;
        capture_stage("geometry_complete");
        geometry_wall_ms_=std::chrono::duration<float,std::milli>(std::chrono::steady_clock::now()-geometry_start).count();
        if(roof_resource_){
            ID3D11ShaderResourceView* empty=nullptr;
            context_->VSSetShaderResources(24,1,&empty);
            context_->PSSetShaderResources(24,1,&empty);
        }
        const auto post_start=std::chrono::steady_clock::now();
        ID3D11ShaderResourceView* none[10]={};context_->PSSetShaderResources(0,10,none);
        context_->PSSetShaderResources(13,1,&no_spot_shadow);
        context_->PSSetShaderResources(14,1,&no_spot_shadow);
        const D3D11_VIEWPORT display_viewport{0,0,float(width_),float(height_),0,1};
        D3D11_VIEWPORT output_viewport=display_viewport;
        if(pixel_grid){
            const int scale=std::max(1,std::min(width_/render_width_,height_/render_height_));
            const int scaled_width=render_width_*scale,scaled_height=render_height_*scale;
            output_viewport.TopLeftX=float((width_-scaled_width)/2);output_viewport.TopLeftY=float((height_-scaled_height)/2);
            output_viewport.Width=float(scaled_width);output_viewport.Height=float(scaled_height);
        }
        context_->IASetInputLayout(nullptr);context_->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        context_->VSSetShader(post_vertex_shader_.Get(),nullptr,0);
        update_post_constants(world,project_focus(world,view_projection,output_viewport));
        ID3D11ShaderResourceView* display_input=scene_resource_.Get();
        if(temporal_enabled_){
            const int write_history=1-history_index_;
            context_->OMSetRenderTargets(1,history_target_[write_history].GetAddressOf(),nullptr);
            context_->RSSetViewports(1,&display_viewport);
            context_->PSSetShader(temporal_shader_.Get(),nullptr,0);
            ID3D11ShaderResourceView* inputs[]={scene_resource_.Get(),motion_resource_.Get(),history_resource_[history_index_].Get()};
            context_->PSSetShaderResources(7,3,inputs);context_->Draw(3,0);
            context_->PSSetShaderResources(7,3,none);
            history_index_=write_history;
            display_input=history_resource_[write_history].Get();
        }
        history_valid_=temporal_enabled_;
        context_->OMSetRenderTargets(1,display_target_.GetAddressOf(),nullptr);
        context_->RSSetViewports(1,&output_viewport);
        if(pixel_grid){
            const float black[]={0,0,0,1};
            context_->ClearRenderTargetView(display_target_.Get(),black);
            context_->PSSetSamplers(1,1,point_sampler_.GetAddressOf());
        }
        context_->PSSetShader(display_shader_.Get(),nullptr,0);
        context_->PSSetShaderResources(9,1,&display_input);
        ID3D11ShaderResourceView* look_inputs[]={depth_resource_.Get(),palette_resource_.Get()};
        context_->PSSetShaderResources(20,2,look_inputs);
        context_->Draw(3,0);
        context_->PSSetShaderResources(9,1,none);
        context_->PSSetShaderResources(20,2,none);
        if(pixel_grid){
            context_->RSSetViewports(1,&display_viewport);
            context_->PSSetSamplers(1,1,material_sampler_.GetAddressOf());
        }
        ui_bitmap_ms_=ui_draw_ms_=ui_copy_ms_=ui_text_ms_=ui_blend_ms_=ui_upload_ms_=0.0F;
        if(!world.ui_widgets.empty()){
            capture_stage("ui_begin");
            if(!draw_ui(world,error))return false;
            capture_stage("ui_complete");
            context_->PSSetShader(ui_shader_.Get(),nullptr,0);
            context_->PSSetShaderResources(12,1,ui_resource_.GetAddressOf());
            context_->OMSetBlendState(ui_blend_state_.Get(),nullptr,0xFFFFFFFF);
            context_->Draw(3,0);
            context_->OMSetBlendState(nullptr,nullptr,0xFFFFFFFF);
            ID3D11ShaderResourceView* no_ui=nullptr;
            context_->PSSetShaderResources(12,1,&no_ui);
        }
        previous_view_projection_=view_projection;previous_view_projection_valid_=true;
        post_wall_ms_=std::chrono::duration<float,std::milli>(std::chrono::steady_clock::now()-post_start).count();
        previous_render_origin_=current_render_origin_;previous_render_origin_valid_=true;
        context_->OMSetRenderTargets(0,nullptr,nullptr);
        end_gpu_timing();
        // The GPU work query ends before copying into the vsynced swap-chain buffer.
        // Wall-clock frame pacing separately measures the display synchronization.
        if(!acquire_current_back_buffer(error))return false;
        context_->CopyResource(back_buffer_.Get(),display_texture_.Get());
        capture_stage("back_buffer_copy_queued");
        if(capture_before_present&&!capture(*capture_before_present,error)){
            release_wrapped_back_buffer();
            return false;
        }
        capture_stage("capture_complete");
        const auto present_start=std::chrono::steady_clock::now();
        release_wrapped_back_buffer();
        const HRESULT present_status=swap_chain_->Present(vsync_?1:0,0);
        present_wall_ms_=std::chrono::duration<float,std::milli>(std::chrono::steady_clock::now()-present_start).count();
        if(timing_present_cursor_<gpu_timing_.size()){
            gpu_timing_[timing_present_cursor_].present_wall_ms=present_wall_ms_;
            gpu_timing_[timing_present_cursor_].vsync=vsync_;
            timing_present_cursor_=gpu_timing_.size();
        }
        capture_stage("present_complete");
        if(FAILED(present_status)){
            error="Could not present the rendered frame (HRESULT "+std::to_string(static_cast<unsigned long>(present_status))+"; device reason "+
                  std::to_string(static_cast<unsigned long>(device_->GetDeviceRemovedReason()))+").";
            return false;
        }
        if (measure_contacts_) {
            mesh_contacts_.reset();
            if ((capture_before_present || measure_every_frame_) &&
                !measure_mesh_contacts(world, prepared_draws, mesh_contacts_.emplace(), error))
                return false;
        }
        const auto final_job_stats=render_jobs_.stats();
        render_job_worker_count_=final_job_stats.worker_count;
        render_jobs_submitted_=final_job_stats.submitted;
        render_jobs_completed_=final_job_stats.completed;
        ++frame_index_;error.clear();return true;
    }
    void set_mesh_contact_diagnostic(bool enabled, bool every_frame) noexcept {
        measure_contacts_ = enabled;
        measure_every_frame_ = every_frame;
        if (!enabled) {
            mesh_contacts_.reset();
            contact_meshes_.clear();
        }
    }
    const MeshContactReport* mesh_contacts() const noexcept {
        return mesh_contacts_ ? &*mesh_contacts_ : nullptr;
    }
    void set_editor_camera(const EditorCamera* camera) noexcept {
        if(use_editor_camera_!=(camera!=nullptr)){
            previous_view_projection_valid_=previous_render_origin_valid_=history_valid_=false;
        }
        use_editor_camera_=camera!=nullptr;
        if(camera)editor_camera_=*camera;
    }
    void reset_scene() noexcept {
        volume_={};
        layer_fields_.clear();
        custom_layer_shaders_.clear();
        fx_data_.Reset();
        fx_resource_.Reset();
        fx_capacity_=fx_draws_=fx_count_=0;
        fx_rows_={};
        fx_order_={};
        formation_faces_=std::vector<FormationFace>{};
        fiber_patches_={};
        frame_palettes_.clear();
        terrain_draws_.clear();
        mesh_contacts_.reset();
        contact_meshes_.clear();
        previous_view_projection_valid_=previous_render_origin_valid_=history_valid_=false;
        previous_transforms_.clear();
        next_asset_cache_probe_frame_=0;
        roof_valid_=false;
        dynamic_resolution_active_=false;
    }
    bool capture(const std::filesystem::path& path,std::string& error,
                 void* bgra=nullptr,std::size_t size=0){
        if(!ready()){error="Cannot capture a frame before the D3D11 renderer is ready.";return false;}
        const bool trace_capture=GetEnvironmentVariableA("TC_CAPTURE_TRACE",nullptr,0)>0;
        const auto capture_stage=[trace_capture](const char* stage){
            if(trace_capture)std::cerr<<"TC_CAPTURE_STAGE "<<stage<<'\n'<<std::flush;
        };
        capture_stage("capture_begin");
        // The resolved display texture is backend-neutral and contains the
        // exact frame copied to the swap chain. Reading it avoids a backend-
        // specific swap-chain resource query (D3D12 buffers are ID3D12Resource).
        ComPtr<ID3D11Texture2D> back=display_texture_;
        if(!back){error="Could not acquire the resolved GPU frame for capture.";return false;}
        D3D11_TEXTURE2D_DESC desc{};back->GetDesc(&desc);
        desc.Usage=D3D11_USAGE_STAGING;desc.BindFlags=0;desc.CPUAccessFlags=D3D11_CPU_ACCESS_READ;desc.MiscFlags=0;
        if(bgra&&size!=static_cast<std::size_t>(desc.Width)*desc.Height*4){
            error="Preview dimensions do not match the shared frame.";return false;
        }
        auto& staging=staging_;
        if(!staging && FAILED(device_->CreateTexture2D(&desc,nullptr,&staging))){
            error="Could not allocate the GPU capture staging texture.";return false;
        }
        context_->CopyResource(staging.Get(),back.Get());
        capture_stage("staging_copy_queued");
        context_->Flush();
        capture_stage("staging_flush_complete");
        D3D11_MAPPED_SUBRESOURCE mapped{};
        const auto deadline=std::chrono::steady_clock::now()+std::chrono::seconds(5);
        HRESULT map_status=DXGI_ERROR_WAS_STILL_DRAWING;
        do{
            // The isolated editor worker has a parent watchdog. Let the
            // driver signal completion rather than rounding a 1 ms sleep
            // up to the system timer interval on every streamed frame.
            map_status=context_->Map(staging.Get(),0,D3D11_MAP_READ,
                                     bgra?0:D3D11_MAP_FLAG_DO_NOT_WAIT,&mapped);
            if(map_status!=DXGI_ERROR_WAS_STILL_DRAWING)break;
            if(std::chrono::steady_clock::now()>=deadline){
                error="GPU capture readback timed out after 5 seconds (device reason "+
                    std::to_string(static_cast<unsigned long>(device_->GetDeviceRemovedReason()))+").";
                return false;
            }
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
        }while(true);
        if(FAILED(map_status)){
            error="Could not read the GPU back buffer (HRESULT "+
                std::to_string(static_cast<unsigned long>(map_status))+"; device reason "+
                std::to_string(static_cast<unsigned long>(device_->GetDeviceRemovedReason()))+").";
            return false;
        }
        capture_stage("staging_map_complete");
        if(bgra){
            const std::size_t pitch=static_cast<std::size_t>(desc.Width)*4;
            for(UINT y=0;y<desc.Height;++y)
                std::memcpy(static_cast<unsigned char*>(bgra)+y*pitch,
                            static_cast<const unsigned char*>(mapped.pData)+y*mapped.RowPitch,pitch);
            context_->Unmap(staging.Get(),0);
            return true;
        }
        const DWORD row=(desc.Width*3+3)&~3U;
        std::vector<unsigned char> pixels(static_cast<std::size_t>(row)*desc.Height);
        for(UINT y=0;y<desc.Height;++y){
            const auto* source=static_cast<const unsigned char*>(mapped.pData)+(desc.Height-1-y)*mapped.RowPitch;
            auto* target=pixels.data()+y*row;
            for(UINT x=0;x<desc.Width;++x){
                target[x*3]=source[x*4];target[x*3+1]=source[x*4+1];target[x*3+2]=source[x*4+2];
            }
        }
        context_->Unmap(staging.Get(),0);
        capture_stage("pixels_copied");
        BITMAPFILEHEADER file{};BITMAPINFOHEADER info{};
        file.bfType=0x4D42;file.bfOffBits=sizeof(file)+sizeof(info);
        file.bfSize=file.bfOffBits+static_cast<DWORD>(pixels.size());
        info.biSize=sizeof(info);info.biWidth=static_cast<LONG>(desc.Width);
        info.biHeight=static_cast<LONG>(desc.Height);info.biPlanes=1;
        info.biBitCount=24;info.biCompression=BI_RGB;
        std::ofstream stream(path,std::ios::binary);
        if(!stream){error="Could not open the GPU capture destination.";return false;}
        stream.write(reinterpret_cast<char*>(&file),sizeof(file));
        stream.write(reinterpret_cast<char*>(&info),sizeof(info));
        stream.write(reinterpret_cast<char*>(pixels.data()),static_cast<std::streamsize>(pixels.size()));
        if(!stream){error="Could not write the GPU capture bitmap.";return false;}
        capture_stage("bitmap_written");
        error.clear();return true;
    }
    bool ready()const noexcept{return device_&&swap_chain_&&render_target_&&display_target_&&back_buffer_&&
        (backend()!=RenderBackend::d3d12||(d3d12_device_&&d3d12_queue_&&d3d11on12_device_&&!wrapped_back_buffers_.empty()));}
    GpuRenderProfile profile()const noexcept{
        const float latest_gpu_ms=resolved_gpu_sample_count_?
            resolved_gpu_samples_ms_[resolved_gpu_sample_count_-1]:0.0F;
        return {fx_draws_,fx_count_,latest_gpu_ms,current_render_scale_,render_width_,render_height_,temporal_enabled_,dynamic_resolution_active_,gpu_skinned_draws_,cpu_skinned_draws_,submitted_geometry_draws_,submitted_shadow_draws_,transparent_draws_,resolved_gpu_samples_ms_,resolved_gpu_sample_count_,vsync_,gpu_skin_stream_cache_.size(),gpu_skin_cache_.size(),present_wall_ms_,cpu_skin_wall_ms_,shadow_wall_ms_,geometry_wall_ms_,post_wall_ms_,inverse_bind_reads_,inverse_bind_cache_hits_,ui_compositions_,ui_texture_creations_,ui_image_decodes_,ui_bitmap_ms_,ui_draw_ms_,ui_copy_ms_,ui_text_ms_,ui_blend_ms_,ui_upload_ms_,average_gpu_work_ms_,history_allocations_,render_job_worker_count_,render_jobs_submitted_,render_jobs_completed_,visible_draws_,culled_draws_,visibility_preparation_ms_,cpu_skin_jobs_submitted_,cpu_skin_jobs_completed_,cpu_skin_source_vertices_,cpu_skin_render_vertices_,previous_transforms_.size(),gpu_morphed_draws_,gpu_morph_channels_,gpu_morph_influences_,gpu_morph_weight_updates_,gpu_morph_buffer_bytes_,fibers_drawn_,fiber_fallbacks_,fiber_culled_,fiber_uploads_};
    }
    GpuAdapterInfo adapter_info()const{return adapter_info_;}
private:
    bool acquire_current_back_buffer(std::string& error){
        if(backend()!=RenderBackend::d3d12)return true;
        if(wrapped_back_acquired_)return true;
        ComPtr<IDXGISwapChain3> swap_chain3;
        if(FAILED(swap_chain_.As(&swap_chain3))){error="D3D12 presentation requires IDXGISwapChain3.";return false;}
        const UINT index=swap_chain3->GetCurrentBackBufferIndex();
        if(index>=wrapped_back_buffers_.size()){error="D3D12 swap-chain buffer index is out of range.";return false;}
        ID3D11Resource* resource=wrapped_back_buffers_[index].Get();
        d3d11on12_device_->AcquireWrappedResources(&resource,1);
        wrapped_back_index_=index;
        wrapped_back_acquired_=true;
        back_buffer_=wrapped_back_textures_[index];
        render_target_=wrapped_back_targets_[index];
        return true;
    }
    void release_wrapped_back_buffer()noexcept{
        if(backend()!=RenderBackend::d3d12||!wrapped_back_acquired_||
           wrapped_back_index_>=wrapped_back_buffers_.size())return;
        ID3D11Resource* resource=wrapped_back_buffers_[wrapped_back_index_].Get();
        d3d11on12_device_->ReleaseWrappedResources(&resource,1);
        context_->Flush();
        wrapped_back_acquired_=false;
    }
    bool draw_ui(const World& world,std::string& error){
        if(!ui_bitmap_ || ((!ui_target_||!ui_brush_) && backend()!=RenderBackend::vulkan)){
            error="UI Document renderer is unavailable.";return false;
        }
        std::ostringstream key;
        key<<width_<<'x'<<height_<<'/'<<world.ui_canvas_width<<'x'<<world.ui_canvas_height
           <<"/scale="<<ui_scale_
           <<'/'<<world.ui_safe_left<<','<<world.ui_safe_top<<','
           <<world.ui_safe_right<<','<<world.ui_safe_bottom;
        for(const auto& widget:world.ui_widgets){
            key<<'\n'<<widget.id<<'\t'<<widget.type<<'\t'<<widget.x<<'\t'<<widget.y
               <<'\t'<<widget.width<<'\t'<<widget.height<<'\t'<<widget.focused
               <<'\t'<<widget.image_asset_id<<'\t'<<widget.text.empty()
               <<'\t'<<widget.accessible_name<<'\t'<<widget.parent_id
               <<'\t'<<widget.anchor_x<<'\t'<<widget.anchor_y
               <<'\t'<<widget.pivot_x<<'\t'<<widget.pivot_y
               <<'\t'<<widget.offset_x<<'\t'<<widget.offset_y
               <<'\t'<<widget.layout_width<<'\t'<<widget.layout_height
               <<'\t'<<widget.min_viewport_width<<'\t'<<widget.responsive_layout<<'\t'<<widget.on_activate;
            if(widget.type=="image"){
                const auto asset=world.assets.find(widget.image_asset_id);
                if(asset==world.assets.end()||asset->second.type!="texture"){
                    key<<"\tmissing-image-asset";
                }else{
                    key<<'\t'<<path_utf8(asset->second.source);
                    std::error_code file_error;
                    const auto modified=std::filesystem::last_write_time(asset->second.source,file_error);
                    if(file_error){key<<"\tmissing-image-file";continue;}
                    const auto size=std::filesystem::file_size(asset->second.source,file_error);
                    if(file_error){key<<"\tmissing-image-size";continue;}
                    key<<'\t'<<modified.time_since_epoch().count()<<'\t'<<size;
                }
            }
        }
        // Display text alone does not affect layout except when a passive
        // panel becomes empty. Its unlettered background stays in ui_bitmap_.
        const std::string content_key=key.str();
        const bool same_layout=ui_resource_ && content_key==ui_content_key_ &&
                               ui_labels_.size()==world.ui_widgets.size();
        if(same_layout && std::equal(ui_labels_.begin(),ui_labels_.end(),world.ui_widgets.begin(),
           [](const auto& text,const auto& widget){return text==widget.text;}))return true;
        const auto ui_probe_start=std::chrono::steady_clock::now();
        const float ui_width=static_cast<float>(width_),ui_height=static_cast<float>(height_);
        auto layout=layout_ui_widgets(world,ui_width,ui_height,ui_scale_);
        const float panel_scale=fit_status_panels(world,layout,ui_width,ui_height,ui_scale_);
        const auto text_rect=[&](std::size_t index){
            const auto& bounds=layout[index];
            RECT rect{std::lround(bounds.x),std::lround(bounds.y),
                      std::lround(bounds.x+bounds.width),std::lround(bounds.y+bounds.height)};
            if(world.ui_widgets[index].responsive_layout){
                rect.left=std::max(0L,rect.left);
                rect.top=std::max(0L,rect.top);
                rect.right=std::min(static_cast<LONG>(width_),rect.right);
                rect.bottom=std::min(static_cast<LONG>(height_),rect.bottom);
            }
            return rect;
        };
        const RECT canvas{0,0,width_,height_};
        RECT dirty=canvas;
        // Invalidate before touching the cached background so a failed draw
        // cannot leave an old key pointing at a partially updated surface.
        ui_content_key_.clear();
        if(same_layout){
            dirty={};
            for(std::size_t i=0;i<layout.size();++i){
                const auto& widget=world.ui_widgets[i];
                if(!layout[i].visible||widget.type=="image"||ui_labels_[i]==widget.text)continue;
                RECT rect=text_rect(i),visible{};
                if(IntersectRect(&visible,&rect,&canvas))UnionRect(&dirty,&dirty,&visible);
            }
        }else if(!draw_ui_background(world,layout,error))return false;
        ui_labels_.resize(layout.size());
        for(std::size_t i=0;i<layout.size();++i)ui_labels_[i]=world.ui_widgets[i].text;
        if(IsRectEmpty(&dirty)){
            ui_content_key_=content_key;
            return true;
        }
        const auto ui_probe_draw=std::chrono::steady_clock::now();
        const WICRect area{dirty.left,dirty.top,dirty.right-dirty.left,dirty.bottom-dirty.top};
        const UINT stride=static_cast<UINT>(area.Width)*4U;
        ui_pixels_.resize(static_cast<std::size_t>(stride)*area.Height);
        if(FAILED(ui_bitmap_->CopyPixels(&area,stride,static_cast<UINT>(ui_pixels_.size()),ui_pixels_.data()))){
            error="Could not read the UI bitmap.";return false;
        }
        const auto ui_probe_bitmap=std::chrono::steady_clock::now();
        HDC text_dc=CreateCompatibleDC(nullptr);
        UiLabelFonts fonts(ui_scale_),panel_fonts(panel_scale);
        HFONT text_font=fonts.normal();
        if(!text_dc || !text_font || !ui_glyphs_.prepare(text_dc, width_, height_)){
            if(text_dc)DeleteDC(text_dc);
            error="Could not rasterize UI text.";return false;
        }
        HGDIOBJ old_bitmap=SelectObject(text_dc,ui_glyphs_.bitmap);
        if (!old_bitmap || IntersectClipRect(text_dc,dirty.left,dirty.top,dirty.right,dirty.bottom)==ERROR) {
            DeleteDC(text_dc);
            error="Could not bind UI text surface.";return false;
        }
        HGDIOBJ old_font=SelectObject(text_dc,text_font);
        SetBkMode(text_dc,TRANSPARENT);
        SetTextColor(text_dc,RGB(255,255,255));
        for(std::size_t index=0;index<world.ui_widgets.size();++index){
            const auto& widget=world.ui_widgets[index];
            if(!layout[index].visible||widget.type=="image"||widget.text.empty())continue;
            // Repaint overlapping labels in their original order. Measure at
            // full widget size, then clip only the rasterized pixels.
            RECT rect=text_rect(index),overlap{};
            if(!IntersectRect(&overlap,&rect,&dirty))continue;
            const auto& label=widget.text;
            const int length=MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,label.c_str(),
                                                 static_cast<int>(label.size()),nullptr,0);
            if(length<=0)continue;
            std::wstring wide(static_cast<std::size_t>(length),L'\0');
            MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,label.c_str(),
                                static_cast<int>(label.size()),wide.data(),length);
            auto& selected_fonts=panel_scale!=ui_scale_&&status_panel(widget)?panel_fonts:fonts;
            selected_fonts.draw(text_dc,wide,rect,widget.type=="panel");
            ui_glyphs_.include(overlap, width_, height_);
        }
        const bool drawn = GdiFlush() != 0;
        SelectObject(text_dc,old_font);
        SelectObject(text_dc,old_bitmap);
        DeleteDC(text_dc);
        if(!drawn){
            ui_glyphs_.reset();
            error="Could not complete UI text rasterization.";return false;
        }
        const auto ui_probe_gdi=std::chrono::steady_clock::now();
        auto* glyphs=static_cast<std::uint8_t*>(ui_glyphs_.data);
        for(LONG y=dirty.top;y<dirty.bottom;++y){
            const auto span = ui_glyphs_.rows[y];
            if (span.left >= span.right) continue;
            for(LONG x=span.left;x<span.right;++x){
                const auto src=(static_cast<std::size_t>(y)*width_+x)*4U;
                const auto offset=static_cast<std::size_t>(y-dirty.top)*stride+(x-dirty.left)*4U;
                const unsigned alpha=std::max({glyphs[src],glyphs[src+1],glyphs[src+2]});
                if(alpha==0U)continue;
                const unsigned inverse=255U-alpha;
                ui_pixels_[offset]=static_cast<std::uint8_t>((255U*alpha+ui_pixels_[offset]*inverse+127U)/255U);
                ui_pixels_[offset+1]=static_cast<std::uint8_t>((247U*alpha+ui_pixels_[offset+1]*inverse+127U)/255U);
                ui_pixels_[offset+2]=static_cast<std::uint8_t>((240U*alpha+ui_pixels_[offset+2]*inverse+127U)/255U);
                ui_pixels_[offset+3]=static_cast<std::uint8_t>(alpha+(ui_pixels_[offset+3]*inverse+127U)/255U);
            }
            // DrawTextW clips to its rectangle. Clear the union once so
            // overlapping labels blend once and shorter replacements leave no ink.
            std::memset(glyphs + (static_cast<std::size_t>(y) * width_ + span.left) * 4U, 0,
                        static_cast<std::size_t>(span.right - span.left) * 4U);
        }
        const auto ui_probe_blend=std::chrono::steady_clock::now();
        D3D11_TEXTURE2D_DESC texture_desc{};
        texture_desc.Width=static_cast<UINT>(width_);texture_desc.Height=static_cast<UINT>(height_);
        texture_desc.MipLevels=texture_desc.ArraySize=1;
        texture_desc.Format=DXGI_FORMAT_B8G8R8A8_UNORM;
        texture_desc.SampleDesc.Count=1;texture_desc.Usage=D3D11_USAGE_DEFAULT;
        texture_desc.BindFlags=D3D11_BIND_SHADER_RESOURCE;
        if(!ui_texture_||!ui_resource_){
            ComPtr<ID3D11Texture2D> next_texture;
            ComPtr<ID3D11ShaderResourceView> next_resource;
            if(FAILED(device_->CreateTexture2D(&texture_desc,nullptr,&next_texture))||
               FAILED(device_->CreateShaderResourceView(next_texture.Get(),nullptr,&next_resource))){
                error="Could not create the UI composition texture.";return false;
            }
            ui_texture_=std::move(next_texture);
            ui_resource_=std::move(next_resource);
            ++ui_texture_creations_;
        }
        const D3D11_BOX box{static_cast<UINT>(dirty.left),static_cast<UINT>(dirty.top),0,
                            static_cast<UINT>(dirty.right),static_cast<UINT>(dirty.bottom),1};
        context_->UpdateSubresource(ui_texture_.Get(),0,&box,ui_pixels_.data(),stride,0);
        const auto ui_probe_end=std::chrono::steady_clock::now();
        const auto elapsed=[](auto start,auto end){return std::chrono::duration<float,std::milli>(end-start).count();};
        ui_bitmap_ms_=elapsed(ui_probe_start,ui_probe_bitmap);
        ui_draw_ms_=elapsed(ui_probe_start,ui_probe_draw);
        ui_copy_ms_=elapsed(ui_probe_draw,ui_probe_bitmap);
        ui_text_ms_=elapsed(ui_probe_bitmap,ui_probe_gdi);
        ui_blend_ms_=elapsed(ui_probe_gdi,ui_probe_blend);
        ui_upload_ms_=elapsed(ui_probe_blend,ui_probe_end);
        ++ui_compositions_;
        ui_content_key_=content_key;
        return true;
    }

    // Scope both read and write locks to a layout change. WIC stores premultiplied
    // BGRA, as do the existing glyph overlay and GPU upload routines.
    struct WicSurface {
        ComPtr<IWICBitmapLock> lock;
        UINT width{}, height{}, stride{};
        BYTE* data{};
        using Pixel = std::array<float, 4>;

        bool open(IWICBitmap* bitmap, WICBitmapLockFlags flags) {
            UINT size{};
            if (!bitmap || FAILED(bitmap->GetSize(&width, &height)) || !width || !height ||
                FAILED(bitmap->Lock(nullptr, flags, &lock)) || FAILED(lock->GetStride(&stride)) ||
                FAILED(lock->GetDataPointer(&size, &data)) || !data || width > stride/4U ||
                static_cast<std::uint64_t>(stride)*(height-1U) + 4ULL*width > size) return false;
            if (flags == WICBitmapLockWrite) std::memset(data, 0, size);
            return true;
        }

        BYTE* pixel(UINT x, UINT y) const { return data + static_cast<std::size_t>(y)*stride + 4U*x; }

        template<class Paint>
        void draw(D2D1_RECT_F rect, Paint paint) const {
            if (!(rect.right > rect.left && rect.bottom > rect.top)) return;
            const UINT x0=static_cast<UINT>(std::max(0.0F, std::min(rect.left, static_cast<float>(width))));
            const UINT y0=static_cast<UINT>(std::max(0.0F, std::min(rect.top, static_cast<float>(height))));
            for (UINT y=y0; y<height && static_cast<float>(y)<rect.bottom; ++y) {
                for (UINT x=x0; x<width && static_cast<float>(x)<rect.right; ++x) {
                    BYTE* dest=pixel(x,y);
                    const auto source=paint(static_cast<float>(x)+0.5F,static_cast<float>(y)+0.5F);
                    const float inverse=1.0F-source[3]/255.0F;
                    for (std::size_t k=0;k<4;++k)
                        dest[k]=static_cast<BYTE>(std::clamp(source[k]+dest[k]*inverse+0.5F,0.0F,255.0F));
                }
            }
        }

        void panel(D2D1_RECT_F rect, float radius, D2D1_COLOR_F color) const {
            const float half_x=(rect.right-rect.left)*0.5F, half_y=(rect.bottom-rect.top)*0.5F;
            const float r=std::min({radius,half_x,half_y});
            draw(rect, [=](float x,float y) {
                const float dx=std::abs(x-rect.left-half_x)-half_x+r;
                const float dy=std::abs(y-rect.top-half_y)-half_y+r;
                const float dist=dx>0.0F && dy>0.0F ? std::sqrt(dx*dx+dy*dy) : std::max(dx,dy);
                const float a=255.0F*color.a*std::clamp(r+0.5F-dist,0.0F,1.0F);
                return Pixel{a*color.b,a*color.g,a*color.r,a};
            });
        }

        void draw_image(D2D1_RECT_F rect, const WicSurface& src) const {
            draw(rect, [&](float x,float y) {
                const float u=std::clamp((x-rect.left)/(rect.right-rect.left)*static_cast<float>(src.width)-0.5F,
                                         0.0F,static_cast<float>(src.width-1U));
                const float v=std::clamp((y-rect.top)/(rect.bottom-rect.top)*static_cast<float>(src.height)-0.5F,
                                         0.0F,static_cast<float>(src.height-1U));
                const UINT i=static_cast<UINT>(u), j=static_cast<UINT>(v);
                const UINT next_i=std::min(i+1U,src.width-1U), next_j=std::min(j+1U,src.height-1U);
                const float tx=u-static_cast<float>(i), ty=v-static_cast<float>(j);
                Pixel output{};
                for (std::size_t k=0;k<4;++k) {
                    const float top=src.pixel(i,j)[k]*(1.0F-tx)+src.pixel(next_i,j)[k]*tx;
                    const float bottom=src.pixel(i,next_j)[k]*(1.0F-tx)+src.pixel(next_i,next_j)[k]*tx;
                    output[k]=top*(1.0F-ty)+bottom*ty;
                }
                return output;
            });
        }
    };

    bool draw_ui_background(const World& world,const std::vector<UiRect>& layout,std::string& error){
        WicSurface canvas;
        if (ui_target_) {
            ui_target_->BeginDraw();
            ui_target_->Clear(D2D1::ColorF(0.0F,0.0F,0.0F,0.0F));
        } else if (!canvas.open(ui_bitmap_.Get(), WICBitmapLockWrite)) {
            error="Could not lock the UI bitmap.";return false;
        }
        for(std::size_t index=0;index<world.ui_widgets.size();++index){
            const auto& widget=world.ui_widgets[index];
            const auto& bounds=layout[index];
            if(!bounds.visible)continue;
            const auto rect=D2D1::RectF(bounds.x,bounds.y,bounds.x+bounds.width,bounds.y+bounds.height);
            if(widget.type=="panel"||widget.type=="button"){
                const auto color=widget.type=="button"?
                    (widget.focused?D2D1::ColorF(0.22F,0.62F,0.86F,0.98F):
                                    D2D1::ColorF(0.08F,0.38F,0.57F,0.88F)):
                    D2D1::ColorF(0.02F,0.08F,0.13F,0.72F);
                if (ui_target_) {
                    ui_brush_->SetColor(color);
                    ui_target_->FillRoundedRectangle(D2D1::RoundedRect(rect,8.0F*ui_scale_,8.0F*ui_scale_),ui_brush_.Get());
                } else canvas.panel(rect, 8.0F*ui_scale_, color);
            }
            if(widget.type=="image"){
                const auto asset=world.assets.find(widget.image_asset_id);
                if(asset==world.assets.end()||asset->second.type!="texture"){
                    if (ui_target_) ui_target_->EndDraw();
                    error="UI image has no packaged texture asset: "+widget.image_asset_id;return false;
                }
                const auto image_key=asset->second.source.wstring();
                std::error_code file_error;
                const auto modified=std::filesystem::last_write_time(asset->second.source,file_error);
                if(file_error){
                    if (ui_target_) ui_target_->EndDraw();
                    error="Could not stat UI image: "+path_utf8(asset->second.source);return false;
                }
                const auto size=std::filesystem::file_size(asset->second.source,file_error);
                if(file_error){
                    if (ui_target_) ui_target_->EndDraw();
                    error="Could not stat UI image: "+path_utf8(asset->second.source);return false;
                }
                auto& cached=ui_image_cache_[image_key];
                if(!cached.decoded||cached.modified!=modified||cached.size!=size){
                    ComPtr<IWICBitmapDecoder> decoder;
                    ComPtr<IWICBitmapFrameDecode> frame;
                    ComPtr<IWICFormatConverter> converter;
                    ComPtr<IWICBitmap> decoded;
                    if(FAILED(wic_->CreateDecoderFromFilename(asset->second.source.c_str(),nullptr,GENERIC_READ,
                        WICDecodeMetadataCacheOnLoad,&decoder))||FAILED(decoder->GetFrame(0,&frame))||
                       FAILED(wic_->CreateFormatConverter(&converter))||
                       FAILED(converter->Initialize(frame.Get(),GUID_WICPixelFormat32bppPBGRA,
                           WICBitmapDitherTypeNone,nullptr,0.0,WICBitmapPaletteTypeCustom))||
                       FAILED(wic_->CreateBitmapFromSource(converter.Get(),WICBitmapCacheOnLoad,&decoded))){
                        if (ui_target_) ui_target_->EndDraw();
                        error="Could not decode UI image: "+path_utf8(asset->second.source);return false;
                    }
                    cached.decoded=std::move(decoded);
                    cached.bitmap.Reset();
                    cached.modified=modified;
                    cached.size=size;
                    ++ui_image_decodes_;
                }
                if (!ui_target_) {
                    WicSurface image;
                    if (!image.open(cached.decoded.Get(), WICBitmapLockRead)) {
                        error="Could not read UI image: "+path_utf8(asset->second.source);return false;
                    }
                    canvas.draw_image(rect, image);
                    continue;
                }
                if(!cached.bitmap&&FAILED(ui_target_->CreateBitmapFromWicBitmap(cached.decoded.Get(),nullptr,&cached.bitmap))){
                    if (ui_target_) ui_target_->EndDraw();
                    error="Could not create UI bitmap: "+path_utf8(asset->second.source);return false;
                }
                ui_target_->DrawBitmap(cached.bitmap.Get(),rect,1.0F,D2D1_BITMAP_INTERPOLATION_MODE_LINEAR);
            }
        }
        if(ui_target_ && FAILED(ui_target_->EndDraw())){error="UI Document draw failed.";return false;}
        return true;
    }
    struct CpuSkinFrame{std::vector<Vertex> vertices;std::vector<XMFLOAT3> skinned_positions;std::vector<std::uint8_t> has_skin;ComPtr<ID3D11Buffer> gpu_vertices;std::uint64_t frame{std::numeric_limits<std::uint64_t>::max()};std::uint64_t gpu_frame{std::numeric_limits<std::uint64_t>::max()};};
    struct GpuMesh{ComPtr<ID3D11Buffer> vertices;ComPtr<ID3D11Buffer> indices;UINT index_count{};std::vector<Vertex> source_vertices;std::vector<std::uint32_t> source_position_indices,contact_corners;XMFLOAT3 bounds_center{};float bounds_radius{};bool bounds_valid{false};std::uint64_t skin_frame{std::numeric_limits<std::uint64_t>::max()};std::string skin_binding_id;bool cpu_skin_active{false};std::unordered_map<std::string,CpuSkinFrame> cpu_skin_frames;
        std::vector<std::uint32_t> fiber_indices;
        std::vector<double> formation_areas;
        std::uint32_t formation_max_index{};
    };
    struct LayerParameters {
        UINT count;
        float uniform_value;
        float field_side;
        UINT detailed;
        XMFLOAT3 origin;
        float mask_time;
        std::array<std::array<float,4>,64> program;

        // Inline draw-uniform values where they are consumed. Each operation
        // still fits in one cbuffer row. Bits 5..7 mark literal operands.
        void pack(const MaterialLayer& layer,float seconds) noexcept {
            if(layer.compiled_mask){
                // The compiled program addresses the original rows. Animated
                // literals are updated in place, with no repacking or recompilation.
                count=static_cast<UINT>(layer.mask.size());
                uniform_value=0;
                std::copy(layer.mask.begin(),layer.mask.end(),program.begin());
                return;
            }
            struct Input { int slot{-1}; float value{}; };
            std::array<Input,64> inputs{};
            UINT n=0;
            for(std::size_t i=0;i<layer.mask.size();++i){
                const auto& row=layer.mask[i];
                const UINT op=static_cast<UINT>(row[0]);
                auto& result=inputs[i];
                if(op==0 || op==3){
                    result.value=op==0?row[1]:seconds;
                    continue;
                }
                std::array<float,4> inst{};
                UINT bits=op;
                if(op>=10 && op<=26){
                    for(unsigned j=1;j<=3;++j){
                        const auto src=inputs[std::min(63U,static_cast<UINT>(row[j]))];
                        if(src.slot<0){
                            bits|=16u<<j;
                            inst[j]=src.value;
                        } else inst[j]=static_cast<float>(src.slot);
                    }
                    if(op<=12 && (bits&96u)==96u){
                        const float a=inst[1],b=inst[2];
                        const float v=op==10?a+b:op==11?a-b:a*b;
                        result.value=std::isfinite(v)?v:0;
                        continue;
                    }
                }
                inst[0]=static_cast<float>(bits);
                result.slot=static_cast<int>(n);
                program[n++]=inst;
            }
            const auto last=inputs[layer.mask.size()-1];
            count=last.slot<0?0:n;
            uniform_value=last.value;
        }
    };
    static_assert(sizeof(LayerParameters)==66*16);
    struct LayerField {
        std::weak_ptr<MaterialLayerStack> owner;
        ComPtr<ID3D11Texture2D> texture;
        ComPtr<ID3D11ShaderResourceView> view;
        std::uint64_t revision{},frame{};
        UINT side{};
    };

    // A field remains resident while its stack is used. Painting and simulation
    // change the revision. Multiple draws sharing a stack reuse the same upload.
    bool bind_layer(const MaterialLayer& layer,const std::shared_ptr<MaterialLayerStack>& owner,
                    double seconds,std::string& error) {
        if(layer.mask.empty() || layer.mask.size()>64 ||
           layer.field_side>D3D11_REQ_TEXTURE2D_U_OR_V_DIMENSION ||
           layer.field.size()!=std::size_t(layer.field_side)*layer.field_side) {
            error="Invalid material mask program or field dimensions.";return false;
        }
        ID3D11ShaderResourceView* field=nullptr;
        if(layer.field_side){
            auto& cached=layer_fields_[&layer];
            const UINT side=layer.field_side;
            const UINT pitch=side*sizeof(float);
            if(cached.side!=side || cached.owner.lock()!=owner){
                D3D11_TEXTURE2D_DESC desc{};
                desc.Width=desc.Height=side;
                desc.ArraySize=desc.MipLevels=desc.SampleDesc.Count=1;
                desc.Format=DXGI_FORMAT_R32_FLOAT;
                desc.Usage=D3D11_USAGE_DEFAULT;
                desc.BindFlags=D3D11_BIND_SHADER_RESOURCE;
                const D3D11_SUBRESOURCE_DATA initial{layer.field.data(),pitch,0};
                LayerField fresh;
                if(FAILED(device_->CreateTexture2D(&desc,&initial,&fresh.texture)) ||
                   FAILED(device_->CreateShaderResourceView(fresh.texture.Get(),nullptr,&fresh.view))){
                    error="Could not upload the material mask field.";return false;
                }
                fresh.side=side;
                fresh.owner=owner;
                fresh.revision=layer.field_revision;
                cached=std::move(fresh);
            } else if(cached.revision!=layer.field_revision){
                context_->UpdateSubresource(cached.texture.Get(),0,nullptr,layer.field.data(),pitch,0);
                cached.revision=layer.field_revision;
            }
            cached.frame=frame_index_;
            field=cached.view.Get();
        }
        context_->PSSetShaderResources(26,1,&field);
        D3D11_MAPPED_SUBRESOURCE mapped{};
        if(FAILED(context_->Map(layer_constants_.Get(),0,D3D11_MAP_WRITE_DISCARD,0,&mapped))){
            error="Could not upload the material mask.";return false;
        }
        auto* data=static_cast<LayerParameters*>(mapped.pData);
        data->mask_time=static_cast<float>(seconds);
        data->pack(layer,static_cast<float>(seconds));
        data->field_side=static_cast<float>(layer.field_side);
        data->detailed=layer.material.surface_detail?1U:0U;
        data->origin={float(current_render_origin_.x),float(current_render_origin_.y),float(current_render_origin_.z)};
        context_->Unmap(layer_constants_.Get(),0);
        context_->PSSetConstantBuffers(6,1,layer_constants_.GetAddressOf());
        return true;
    }

    struct PreparedDraw{
        EntityId entity{0};
        const Renderable* material{nullptr};
        const Transform* transform{nullptr};
        GpuMesh* mesh{nullptr};
        bool camera_visible{true};
        bool shadow_visible{true};
        bool transparent{false};

        [[nodiscard]] bool casts_shadow() const noexcept {
            // Mesh-only shadow passes cannot see the flame/beam alpha profile.
            return material->casts_shadow &&
                !(material->surface_detail && material->surface_detail->luminous_card());
        }
    };
    struct CpuSkinData{std::vector<XMFLOAT3> rest_positions;std::vector<std::uint32_t> offsets,joint_indices;std::vector<float> weights;bool valid{false};};
    struct GpuSkinData{
        ComPtr<ID3D11Buffer> vertices,palette,influences,morph_influences,morph_weights;
        ComPtr<ID3D11ShaderResourceView> vertex_srv,palette_srv,influence_srv,
            morph_influence_srv,morph_weight_srv;
        // Borrowed from a skin cache entry during this frame only.
        ID3D11ShaderResourceView* frame_palette{};
        std::vector<GpuSkinVertex> base_vertices;
        std::vector<std::pair<std::size_t,std::size_t>> morph_channels;
        std::vector<float> morph_weight_values;
        std::size_t joint_count{};
        std::size_t morph_influence_count{};
        std::size_t morph_buffer_bytes{};
        std::uint64_t frame{std::numeric_limits<std::uint64_t>::max()};
        bool morph_active{false};
        bool valid{false};
    };
    struct GpuSkinStreams{ComPtr<ID3D11Buffer> influences;ComPtr<ID3D11ShaderResourceView> influence_srv;};
    struct GpuTimingFrame{ComPtr<ID3D11Query> disjoint,start,end;bool pending{false},vsync{true};float present_wall_ms{0.0F};};
    static float halton(std::uint64_t index,std::uint32_t base){float result=0,fraction=1.0F;while(index){fraction/=base;result+=fraction*(index%base);index/=base;}return result;}
    GpuMesh* unit_sphere(bool projectile) {
        // Match the unit cube's diameter. All instances share one indexed mesh.
        static const std::string full = "builtin:sphere", compact = "builtin:sphere:projectile";
        const auto& id = projectile ? compact : full;
        if (const auto found = mesh_cache_.find(id); found != mesh_cache_.end()) return &found->second;
        const unsigned rings = projectile ? 10 : 32, slices = projectile ? 16 : 64;
        std::vector<Vertex> sphere_vertices;
        std::vector<std::uint32_t> sphere_indices, sources;
        sphere_vertices.reserve((rings + 1) * (slices + 1));
        for (unsigned row = 0; row <= rings; ++row) {
            const float v = float(row) / rings;
            const float radial = std::sin(v * XM_PI);
            for (unsigned col = 0; col <= slices; ++col) {
                const float u = float(col) / slices;
                const XMFLOAT3 n{radial * std::cos(u * XM_2PI), std::cos(v * XM_PI),
                                 radial * std::sin(u * XM_2PI)};
                const auto i = row * (slices + 1) + col;
                sphere_vertices.push_back({{0.5F*n.x, 0.5F*n.y, 0.5F*n.z}, n, {u,v}});
                sources.push_back(i);
                if (row == rings || col == slices) continue;
                const auto next = i + slices + 1;
                if (row) sphere_indices.insert(sphere_indices.end(), {i, i+1, next});
                if (row+1 < rings) sphere_indices.insert(sphere_indices.end(), {next, i+1, next+1});
            }
        }
        auto* mesh=upload_mesh(id, sphere_vertices, sphere_indices, sources);
        if(mesh)mesh->fiber_indices=std::move(sphere_indices);
        return mesh;
    }
    // One prefix of object-space roots per mesh. A camera move can grow or
    // shorten the prefix, but never resamples the rest of the surface.
    struct FiberPatch {
        const GpuMesh* owner{};
        ComPtr<ID3D11ShaderResourceView> roots;
        std::uint64_t used{};
    };
    static constexpr UINT patch_capacity=16384, fiber_frame_limit=65536;
    static_assert(sizeof(Vertex)==32);
    std::array<FiberPatch,8> fiber_patches_{}; // Up to 4 MiB of resident root buffers.
    std::size_t fibers_drawn_{},fiber_fallbacks_{},fiber_culled_{},fiber_uploads_{};

    bool create_fiber_patch(FiberPatch& patch,const GpuMesh* mesh) {
        const std::size_t corners=mesh ? mesh->index_count : std::size(indices);
        if(!corners || corners%3 || corners>3*262144)return false;
        const auto corner=[&](std::size_t i)->const Vertex&{
            if(!mesh)return vertices[indices[i]];
            return mesh->source_vertices[mesh->fiber_indices.empty()?i:mesh->fiber_indices[i]];
        };
        if(mesh && (mesh->fiber_indices.empty()?mesh->source_vertices.size():mesh->fiber_indices.size())!=corners)
            return false;
        // Area weighting avoids bunching at poles and on tessellated seams.
        std::vector<double> areas;
        areas.reserve(corners/3);
        double area=0;
        for(std::size_t i=0;i<corners;i+=3) {
            const auto a=XMLoadFloat3(&corner(i).position);
            const auto ab=XMVectorSubtract(XMLoadFloat3(&corner(i+1).position),a);
            const auto ac=XMVectorSubtract(XMLoadFloat3(&corner(i+2).position),a);
            area+=XMVectorGetX(XMVector3Length(XMVector3Cross(ab,ac)));
            areas.push_back(area);
        }
        if(!(area>0) || !std::isfinite(area))return false;
        // Independently mix triangle selection and both barycentric axes.
        // Correlated sequences form visible rows on regular tessellations.
        auto phase=[](UINT i,UINT salt){
            UINT h=i^salt;
            h=(h^(h>>16))*0x7feb352du;
            h=(h^(h>>15))*0x846ca68bu;
            return double(h^(h>>16))*(1.0/4294967296.0);
        };
        std::vector<Vertex> roots;
        roots.reserve(patch_capacity);
        for(UINT i=1;i<=patch_capacity;++i) {
            const auto it=std::upper_bound(areas.begin(),areas.end(),phase(i,0xd1b54a33u)*area);
            auto face=static_cast<std::size_t>(it-areas.begin())*3;
            const Vertex& a=corner(face);
            const Vertex& b=corner(face+1);
            const Vertex& c=corner(face+2);
            const auto r=std::sqrt(static_cast<float>(phase(i,0xabc98389u)));
            const auto s=static_cast<float>(phase(i,0x8cb92ba7u));
            const float u=r*(1-s),v=r*s,w=1-r;
            auto mix=[&](const XMFLOAT3& x,const XMFLOAT3& y,const XMFLOAT3& z){
                return XMFLOAT3{w*x.x+u*y.x+v*z.x,w*x.y+u*y.y+v*z.y,w*x.z+u*y.z+v*z.z};
            };
            const auto normal=mix(a.normal,b.normal,c.normal);
            if(!(XMVectorGetX(XMVector3LengthSq(XMLoadFloat3(&normal)))>1.e-12F))return false;
            roots.push_back({mix(a.position,b.position,c.position),normal,
                {w*a.uv.x+u*b.uv.x+v*c.uv.x,w*a.uv.y+u*b.uv.y+v*c.uv.y}});
        }
        ComPtr<ID3D11Buffer> buffer;
        ComPtr<ID3D11ShaderResourceView> resource;
        if(!create_structured_buffer(roots,false,buffer,resource))return false;
        patch={mesh,std::move(resource),frame_index_};
        ++fiber_uploads_;
        return true;
    }

    void draw_carpet(const World& world,const PreparedDraw& draw,XMVECTOR eye,float focal_pixels) {
        const auto& material=*draw.material;
        const auto& d=*material.surface_detail;
        if(d.pile<=0 || d.compression>=1)return;
        const auto& transform=*draw.transform;
        const auto* mesh=draw.mesh;
        // Moving/deformed vertex positions, transparent passes and the retro
        // rasterizer keep analytic detail. Report those as explicit fallbacks.
        if(draw.transparent || !material.skin_binding.empty() || material.tire_deflection>0 ||
           normalized_name(material.surface_role)=="hair" || world.render_settings.integer_scale ||
           terrain_draws_.contains(draw.entity) || (!mesh && !is_builtin_cube(world,material))){
            ++fiber_fallbacks_;
            return;
        }
        XMVECTOR center;
        float radius;
        if(!render_sphere(transform,mesh,center,radius)){
            center=transform_matrix(transform,current_render_origin_).r[3];
            radius=0.866026F*std::max({std::abs(transform.scale.x),std::abs(transform.scale.y),
                                       std::abs(transform.scale.z)});
        }
        const float nearest=std::max(0.001F,XMVectorGetX(XMVector3Length(XMVectorSubtract(eye,center)))-radius);
        const float pixels=0.028F*d.pile*(1-d.compression)*focal_pixels/(nearest*grid_origin_.w);
        const float fade=std::clamp((pixels-0.58F)/2.67F,0.0F,1.0F);
        if(!(fade>0)){++fiber_culled_;return;}
        const float density=std::clamp(d.scale*d.scale*6,64.0F,float(patch_capacity));
        const auto wanted=static_cast<UINT>(density*(1-0.68F*d.compression)*fade);
        if(!wanted){++fiber_culled_;return;}
        const auto count=std::min(wanted,fiber_frame_limit-static_cast<UINT>(fibers_drawn_));
        if(count<wanted)++fiber_fallbacks_;
        if(!count)return;
        auto* patch=&fiber_patches_.front();
        for(auto& item:fiber_patches_){
            if(item.roots && item.owner==mesh){patch=&item;break;}
            if(!item.roots || item.used<patch->used)patch=&item;
        }
        if(!patch->roots || patch->owner!=mesh){
            // Cap both cache churn and upload latency during a scene change.
            if(fiber_uploads_>=2 || (patch->roots && patch->used+1>=frame_index_) ||
               !create_fiber_patch(*patch,mesh)){
                ++fiber_fallbacks_;
                return;
            }
        }
        patch->used=frame_index_;
        context_->IASetInputLayout(nullptr);
        context_->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLESTRIP);
        context_->VSSetConstantBuffers(2,1,sky_constants_.GetAddressOf());
        context_->VSSetConstantBuffers(5,1,surface_constants_.GetAddressOf());
        context_->VSSetShaderResources(25,1,patch->roots.GetAddressOf());
        context_->VSSetShader(fiber_shader_.Get(),nullptr,0);
        context_->DrawInstanced(4,count,0,0);
        ++submitted_geometry_draws_;
        fibers_drawn_+=count;
        ID3D11ShaderResourceView* empty=nullptr;
        context_->VSSetShaderResources(25,1,&empty);
        context_->VSSetShader(vertex_shader_.Get(),nullptr,0);
    }

    GpuMesh* imported_mesh(const World& world,const std::string& id){
        if(id.empty())return nullptr;
        if(const auto found=mesh_cache_.find(id);found!=mesh_cache_.end())return &found->second;
        const auto asset=world.assets.find(id);if(asset==world.assets.end()||asset->second.source.extension()!=L".obj")return nullptr;
        std::ifstream stream(asset->second.source,std::ios::binary);
        if(!stream)return nullptr;
        std::vector<XMFLOAT3> positions,normals;
        std::vector<XMFLOAT2> uvs;
        std::vector<Vertex> output;
        std::vector<std::uint32_t> output_indices,source_position_indices;
        // Parse in place. Constructing a locale-aware stream per vertex and
        // face corner dominated the first frame of imported characters.
        auto token=[](std::string_view& text){
            const auto first=text.find_first_not_of(" \t\r");
            if(first==text.npos){text={};return text;}
            text.remove_prefix(first);
            const auto part=text.substr(0,text.find_first_of(" \t\r"));
            text.remove_prefix(part.size());
            return part;
        };
        auto component=[&](std::string_view& text){
            auto field=token(text);
            if(field.empty())return 0.0F;
            if(field.front()=='+')field.remove_prefix(1);
            float number=0;
            const auto result=std::from_chars(field.data(),field.data()+field.size(),number);
            return result.ec==std::errc{} && std::isfinite(number)?number:0.0F;
        };
        auto index_of=[](std::string_view& text,std::size_t count){
            auto field=text.substr(0,text.find('/'));
            text.remove_prefix(field.size()+(field.size()<text.size()?1:0));
            if(field.empty())return count;
            if(field.front()=='+')field.remove_prefix(1);
            int value=0;
            const auto parsed=std::from_chars(field.data(),field.data()+field.size(),value);
            if(parsed.ec!=std::errc{}||parsed.ptr!=field.data()+field.size()||!value)return count;
            return value>0?std::size_t(value-1):std::size_t(std::int64_t(count)+value);
        };
        std::string line;
        while(std::getline(stream,line)){
            std::string_view row=line;
            const auto type=token(row);
            if(type=="v")positions.push_back({component(row),component(row),component(row)});
            else if(type=="vn")normals.push_back({component(row),component(row),component(row)});
            else if(type=="vt")uvs.push_back({component(row),1-component(row)});
            else if(type=="f"){
                // Fan triangulation keeps original position indices for skinning.
                // Empty UVs in a v//vn face must not consume the normal index.
                using Corner=std::pair<Vertex,std::uint32_t>;
                Corner first{},previous{};
                std::size_t corners=0;
                while(!row.empty()){
                    auto face=token(row);
                    if(face.empty()||face.front()=='#')break;
                    const auto p=index_of(face,positions.size());
                    if(p>=positions.size())continue;
                    const auto t=index_of(face,uvs.size()),normal=index_of(face,normals.size());
                    Corner current{{positions[p],normal<normals.size()?normals[normal]:XMFLOAT3{0,1,0},
                                    t<uvs.size()?uvs[t]:XMFLOAT2{}},static_cast<std::uint32_t>(p)};
                    if(!corners)first=current;
                    if(corners>=2){
                        if(output.size()>9999997)return nullptr;
                        for(const auto* corner:{&first,&previous,&current}){
                            output_indices.push_back(static_cast<std::uint32_t>(output.size()));
                            output.push_back(corner->first);
                            source_position_indices.push_back(corner->second);
                        }
                    }
                    previous=current;
                    ++corners;
                }
            }
        }
        if(output.empty()||output_indices.empty()||output.size()>10000000)return nullptr;
        return upload_mesh(id, output, output_indices, source_position_indices);
    }
    GpuMesh* upload_mesh(const std::string& id, std::vector<Vertex>& output,
                         const std::vector<std::uint32_t>& output_indices,
                         std::vector<std::uint32_t>& source_position_indices, GpuMesh* instance=nullptr) {
        GpuMesh mesh;
        XMFLOAT3 low{std::numeric_limits<float>::max(),std::numeric_limits<float>::max(),std::numeric_limits<float>::max()};
        XMFLOAT3 high{std::numeric_limits<float>::lowest(),std::numeric_limits<float>::lowest(),std::numeric_limits<float>::lowest()};
        bool finite_vertices=true;
        for(const auto& vertex:output){
            const auto& point=vertex.position;
            finite_vertices=finite_vertices&&std::isfinite(point.x)&&std::isfinite(point.y)&&std::isfinite(point.z);
            if(!finite_vertices)break;
            low.x=std::min(low.x,point.x);low.y=std::min(low.y,point.y);low.z=std::min(low.z,point.z);
            high.x=std::max(high.x,point.x);high.y=std::max(high.y,point.y);high.z=std::max(high.z,point.z);
        }
        if(finite_vertices){
            const double cx=(double(low.x)+double(high.x))*0.5,cy=(double(low.y)+double(high.y))*0.5,cz=(double(low.z)+double(high.z))*0.5;
            if(std::abs(cx)<=std::numeric_limits<float>::max()&&
               std::abs(cy)<=std::numeric_limits<float>::max()&&
               std::abs(cz)<=std::numeric_limits<float>::max()){
                mesh.bounds_center={float(cx),float(cy),float(cz)};
                double radius_squared=0;
                for(const auto& vertex:output){
                    const double dx=double(vertex.position.x)-mesh.bounds_center.x;
                    const double dy=double(vertex.position.y)-mesh.bounds_center.y;
                    const double dz=double(vertex.position.z)-mesh.bounds_center.z;
                    radius_squared=std::max(radius_squared,dx*dx+dy*dy+dz*dz);
                }
                const double radius=std::sqrt(radius_squared);
                if(radius<std::numeric_limits<float>::max()){
                    mesh.bounds_radius=std::nextafter(float(radius),std::numeric_limits<float>::infinity());
                    mesh.bounds_valid=std::isfinite(mesh.bounds_radius);
                }
            }
        }
        D3D11_BUFFER_DESC desc{};desc.Usage=D3D11_USAGE_DYNAMIC;desc.CPUAccessFlags=D3D11_CPU_ACCESS_WRITE;desc.BindFlags=D3D11_BIND_VERTEX_BUFFER;desc.ByteWidth=static_cast<UINT>(output.size()*sizeof(Vertex));D3D11_SUBRESOURCE_DATA data{output.data()};if(FAILED(device_->CreateBuffer(&desc,&data,&mesh.vertices)))return nullptr;desc.Usage=D3D11_USAGE_IMMUTABLE;desc.CPUAccessFlags=0;desc.BindFlags=D3D11_BIND_INDEX_BUFFER;desc.ByteWidth=static_cast<UINT>(output_indices.size()*sizeof(std::uint32_t));data.pSysMem=output_indices.data();if(FAILED(device_->CreateBuffer(&desc,&data,&mesh.indices)))return nullptr;mesh.index_count=static_cast<UINT>(output_indices.size());mesh.source_vertices=std::move(output);mesh.source_position_indices=std::move(source_position_indices);
        if (instance) { *instance=std::move(mesh); return instance; }
        mesh_cache_[id]=std::move(mesh);return &mesh_cache_[id];
    }
    // Mesh assets are shared. Keep vertex updates local to this instance so
    // different wave phases never overwrite each other's draws or shadows.
    struct TerrainDraw {
        std::shared_ptr<const CookedCollisionAsset> rest;
        std::weak_ptr<const CookedCollisionAsset> surface;
        const GpuMesh* source{};
        std::vector<XMFLOAT3> rest_normals;
        bool surface_grid{};
        GpuMesh mesh;
    };
    std::unordered_map<EntityId,TerrainDraw> terrain_draws_;

    GpuMesh* terrain_mesh(EntityId entity,const Collider& collider,const GpuMesh* model) {
        auto& draw=terrain_draws_[entity];
        const auto& rest=collider.terrain_wave ? collider.terrain_wave->rest : collider.mesh_deformers->rest;
        if (!rest || !collider.cooked || rest->triangles.empty() ||
            rest->triangles.size()>10000000U/3U)
            throw std::runtime_error("Missing or oversized deformable triangle mesh.");
        auto& mesh=draw.mesh;
        const bool grid=collider.terrain_wave && collider.terrain_wave->surface_grid;
        if (draw.rest!=rest || draw.source!=model || draw.surface_grid!=grid) {
            if (grid && (model || rest->bounds_max.x<=rest->bounds_min.x || rest->bounds_max.z<=rest->bounds_min.z))
                throw std::runtime_error("Wave grids require a generated surface with width and depth.");
            const auto corners=rest->triangles.size()*3;
            if (model && (model->source_vertices.size()!=corners ||
                          model->source_position_indices.size()!=corners))
                throw std::runtime_error("Deformer render and collision triangle counts differ.");
            std::vector<Vertex> stream_vertices;
            std::vector<std::uint32_t> stream_indices, sources;
            stream_vertices.reserve(corners);
            stream_indices.reserve(corners);
            sources.reserve(corners);
            for (const auto& triangle:rest->triangles) for (const auto index:triangle) {
                const auto& p=rest->vertices.at(index);
                const auto corner=stream_vertices.size();
                XMFLOAT2 uv{float(p.x),float(p.z)};
                if (grid) {
                    const auto& lo=rest->bounds_min;
                    const auto& hi=rest->bounds_max;
                    uv={float((p.x-lo.x)/(hi.x-lo.x)),float((p.z-lo.z)/(hi.z-lo.z))};
                }
                if (model) {
                    const auto& authored=model->source_vertices[corner];
                    const auto& q=authored.position;
                    if (std::abs(p.x-q.x)>1.e-4 || std::abs(p.y-q.y)>1.e-4 || std::abs(p.z-q.z)>1.e-4)
                        throw std::runtime_error("Deformable OBJ triangles must match the cooked surface in order and position.");
                    uv=authored.uv;
                }
                stream_vertices.push_back({{float(p.x),float(p.y),float(p.z)}, {0,1,0}, uv});
                stream_indices.push_back(static_cast<std::uint32_t>(corner));
                sources.push_back(index);
            }
            draw.rest_normals.clear();
            if (collider.mesh_deformers) {
                draw.rest_normals.resize(corners);
                for (std::size_t i=0;i<corners;i+=3) {
                    const auto a=XMLoadFloat3(&stream_vertices[i].position);
                    const auto u=XMVectorSubtract(XMLoadFloat3(&stream_vertices[i+1].position),a);
                    const auto v=XMVectorSubtract(XMLoadFloat3(&stream_vertices[i+2].position),a);
                    const auto face=XMVector3Normalize(XMVector3Cross(u,v));
                    for (auto j=i;j<i+3;++j) {
                        const auto normal=model ? XMLoadFloat3(&model->source_vertices[j].normal) : face;
                        XMStoreFloat3(&draw.rest_normals[j],normal);
                    }
                }
            }
            if (!upload_mesh({},stream_vertices,stream_indices,sources,&mesh))
                throw std::runtime_error("Could not allocate deformable mesh buffers.");
            if (collider.terrain_wave) mesh.bounds_radius+=float(collider.terrain_wave->amplitude);
            draw.source=model;
            draw.rest=rest;
            draw.surface_grid=grid;
            draw.surface.reset();
        }
        if (draw.surface.lock()==collider.cooked) return &mesh;
        auto& stream_vertices=mesh.source_vertices;
        const auto& points=collider.cooked->vertices;
        if (grid) draw.rest_normals.assign(points.size(),XMFLOAT3{});
        if (collider.mesh_deformers) {
            const auto& e=collider.half_extents;
            mesh.bounds_center={};
            mesh.bounds_radius=float(std::hypot(e.x,e.y,e.z));
            mesh.bounds_valid=std::isfinite(mesh.bounds_radius);
        }
        for (std::size_t i=0;i<stream_vertices.size();i+=3) {
            for (auto j=i;j<i+3;++j) {
                const auto& p=points.at(mesh.source_position_indices[j]);
                stream_vertices[j].position={float(p.x),float(p.y),float(p.z)};
                if (collider.mesh_deformers) {
                    const auto& n=draw.rest_normals[j];
                    const auto d=deformers::surface_normal(collider,mesh.source_position_indices[j],{n.x,n.y,n.z});
                    const auto direction=XMVectorSet(float(d.x),float(d.y),float(d.z),0.F);
                    XMStoreFloat3(&stream_vertices[j].normal,XMVector3Normalize(direction));
                }
            }
            if (collider.mesh_deformers) continue;
            const auto a=XMLoadFloat3(&stream_vertices[i].position);
            const auto ab=XMVectorSubtract(XMLoadFloat3(&stream_vertices[i+1].position),a);
            const auto ac=XMVectorSubtract(XMLoadFloat3(&stream_vertices[i+2].position),a);
            auto normal=XMVector3Cross(ab,ac);
            if (XMVectorGetY(normal)<0) normal=XMVectorNegate(normal);
            if (grid) {
                // Use the actual displaced contact faces. Unnormalized cross products
                // weight each neighbor by area, including along the sheet boundary.
                for (auto j=i;j<i+3;++j) {
                    auto& sum=draw.rest_normals[mesh.source_position_indices[j]];
                    XMStoreFloat3(&sum,XMVectorAdd(XMLoadFloat3(&sum),normal));
                }
            } else {
                XMStoreFloat3(&stream_vertices[i].normal,XMVector3Normalize(normal));
                stream_vertices[i+1].normal=stream_vertices[i+2].normal=stream_vertices[i].normal;
            }
        }
        if (grid) {
            for (auto& n:draw.rest_normals)
                XMStoreFloat3(&n,XMVector3Normalize(XMLoadFloat3(&n)));
            for (std::size_t i=0;i<stream_vertices.size();++i)
                stream_vertices[i].normal=draw.rest_normals[mesh.source_position_indices[i]];
        }
        D3D11_MAPPED_SUBRESOURCE map{};
        if (FAILED(context_->Map(mesh.vertices.Get(),0,D3D11_MAP_WRITE_DISCARD,0,&map)))
            throw std::runtime_error("Could not upload deformable mesh vertices.");
        std::memcpy(map.pData,stream_vertices.data(),stream_vertices.size()*sizeof(Vertex));
        context_->Unmap(mesh.vertices.Get(),0);
        draw.surface=collider.cooked;
        return &mesh;
    }
    std::vector<PreparedDraw> prepare_draw_items(
        const World& world,XMMATRIX view,XMMATRIX light_view,float fov,float aspect){
        const auto started=std::chrono::steady_clock::now();
        std::vector<EntityId> entities;entities.reserve(world.renderables.size());
        for(const auto& [entity,material]:world.renderables){
            static_cast<void>(material);
            if(world.transforms.contains(entity)&&world.entity_render_resident(entity))entities.push_back(entity);
        }
        std::sort(entities.begin(),entities.end());
        std::vector<PreparedDraw> prepared;prepared.reserve(entities.size());
        const auto camera_position = active_camera(world);
        projectile_transforms_.clear();
        std::erase_if(terrain_draws_,[&](const auto& item) {
            const auto entry=world.colliders.find(item.first);
            return entry==world.colliders.end() || (!entry->second.terrain_wave && !entry->second.mesh_deformers) ||
                   !world.renderables.contains(item.first) || !world.entity_render_resident(item.first);
        });
        for(const EntityId entity:entities){
            const auto& material=world.renderables.at(entity);
            const auto role = world.roles.find(entity);
            // Compiled actors carry the same stable asset ID as their manifest
            // entry. Runtime-spawned projectiles still use the literal source.
            static const auto sphere_id = stable_asset_id("mesh","builtin:sphere");
            const bool sphere = material.mesh_asset == "builtin:sphere" || material.mesh_asset == sphere_id;
            const bool projectile = sphere && role != world.roles.end() && (role->second == "projectile" ||
                    role->second == "throwable_projectile" || role->second == "item_projectile" ||
                    role->second == "enemy_projectile");
            GpuMesh* mesh = sphere ? unit_sphere(projectile) :
                (is_builtin_cube(world,material) ? nullptr : imported_mesh(world,material.mesh_asset));
            if (const auto entry=world.colliders.find(entity);
                entry!=world.colliders.end() && (entry->second.terrain_wave || entry->second.mesh_deformers)) {
                if (sphere || !material.skin_binding.empty() || (!mesh && !is_builtin_cube(world,material)))
                    throw std::runtime_error("Use a matching static OBJ or default geometry for a deformable surface.");
                mesh=terrain_mesh(entity,entry->second,mesh);
            }
            const auto* pose = &world.transforms.at(entity);
            if (projectile) {
                // Physical radii are already in local units. Rescaling the
                // simulation transform here would shrink the collider as well.
                const auto shape = world.colliders.find(entity);
                if (shape != world.colliders.end() && shape->second.shape == ColliderShape::sphere) {
                    auto& visual = projectile_transforms_.emplace_back(*pose);
                    const float diameter = static_cast<float>(2.0 * shape->second.radius);
                    visual.scale = {pose->scale.x * diameter, pose->scale.y * diameter, pose->scale.z * diameter};
                    pose = &visual;
                }
            }
            const auto& transform = *pose;
            const bool is_player = role != world.roles.end() && role->second == "player";
            const bool xr_origin = role != world.roles.end() && (
                role->second == "xr_origin" || role->second == "ar_session");
            const double camera_dx = transform.position.x - camera_position.x;
            const double camera_dy = transform.position.y - camera_position.y;
            const double camera_dz = transform.position.z - camera_position.z;
            const double camera_distance_squared = camera_dx * camera_dx + camera_dy * camera_dy + camera_dz * camera_dz;
            // Hide first-person character surfaces only when the gameplay camera
            // enters the owner. A portrait camera can be close without being inside.
            bool inside_camera_owner = false;
            if (!use_editor_camera_ && camera_distance_squared < 2.25 * 2.25) {
                EntityId owner = entity;
                bool player_surface = is_player;
                if (!is_player && (material.hide_inside_camera_owner || !material.skin_binding.empty())) {
                    if (const auto link = world.attachments.find(entity); link != world.attachments.end()) {
                        const auto parent_role = world.roles.find(link->second.parent);
                        player_surface = parent_role != world.roles.end() && parent_role->second == "player";
                        if (player_surface) owner = link->second.parent;
                    }
                }
                if (player_surface) {
                    const auto& root = world.transforms.at(owner);
                    const auto collider = world.colliders.find(owner);
                    const double radius = collider == world.colliders.end() ? 0.4 :
                        std::max(0.1, collider->second.radius);
                    const double dx = root.position.x - camera_position.x;
                    const double dz = root.position.z - camera_position.z;
                    inside_camera_owner = dx * dx + dz * dz < (radius + 0.05) * (radius + 0.05);
                } else {
                    inside_camera_owner = xr_origin || material.hide_inside_camera_owner;
                }
            }
            const bool beyond_draw_distance = material.maximum_draw_distance > 0.0F &&
                camera_distance_squared > static_cast<double>(material.maximum_draw_distance) * material.maximum_draw_distance;
            const bool before_draw_distance = material.minimum_draw_distance > 0.0F &&
                camera_distance_squared < static_cast<double>(material.minimum_draw_distance) * material.minimum_draw_distance;
            const double shadow_distance = static_cast<double>(material.maximum_draw_distance) * 1.5;
            const bool beyond_shadow_distance = material.maximum_draw_distance > 0.0F &&
                camera_distance_squared > shadow_distance * shadow_distance;
            const auto shading=normalized_name(material.shading_model);
            prepared.push_back({entity,&material,&transform,mesh,!inside_camera_owner&&!beyond_draw_distance&&!before_draw_distance,
                                material.casts_shadow&&!beyond_shadow_distance&&!before_draw_distance,
                                shading=="eye_cornea" || shading=="cornea" || shading=="thin_translucent" ||
                                (material.surface_detail && material.surface_detail->luminous_card())});
        }
        // Visibility tests are intentionally lightweight.  Submitting one future for every
        // 32 draws made queue/future management dominate large scenes (625 jobs for 20k
        // draws).  Keep enough batches to balance uneven imported-mesh work without
        // overwhelming the workers with scheduler overhead.
        const auto visibility_workers=std::max<std::size_t>(1,render_jobs_.worker_count());
        const auto visibility_grain=std::max<std::size_t>(256,
            (prepared.size()+visibility_workers*4-1)/(visibility_workers*4));
        render_jobs_.parallel_for(prepared.size(),visibility_grain,[&](std::size_t begin,std::size_t end){
            for(std::size_t index=begin;index<end;++index){
                auto& item=prepared[index];const auto& transform=*item.transform;
                if(item.camera_visible){
                    XMVECTOR center{};float radius{};
                    item.camera_visible=item.mesh?
                        (!render_sphere(transform,item.mesh,center,radius)||
                         sphere_intersects_camera_frustum(center,radius,view,fov,aspect)):
                        cube_intersects_camera_frustum(transform,view,fov,aspect);
                    if(item.shadow_visible){
                        item.shadow_visible=item.mesh?
                            (!render_sphere(transform,item.mesh,center,radius)||
                             sphere_intersects_shadow_volume(center,radius,light_view)):
                            cube_intersects_shadow_volume(transform,light_view);
                    }
                }
            }
        });
        const auto stats=render_jobs_.stats();
        render_job_worker_count_=stats.worker_count;
        render_jobs_submitted_=stats.submitted;
        render_jobs_completed_=stats.completed;
        visible_draws_=static_cast<std::size_t>(std::count_if(
            prepared.begin(),prepared.end(),[](const PreparedDraw& item){return item.camera_visible;}));
        culled_draws_=prepared.size()-visible_draws_;
        visibility_preparation_ms_=std::chrono::duration<float,std::milli>(
            std::chrono::steady_clock::now()-started).count();
        return prepared;
    }
    template<typename Value>static bool read_binary(const std::filesystem::path& path,std::size_t count,std::vector<Value>& output){if(count>320000000U)return false;std::ifstream stream(path,std::ios::binary|std::ios::ate);if(!stream)return false;const auto size=stream.tellg();if(size<0||static_cast<std::uint64_t>(size)<count*sizeof(Value))return false;stream.seekg(0);output.resize(count);stream.read(reinterpret_cast<char*>(output.data()),static_cast<std::streamsize>(count*sizeof(Value)));return bool(stream);}
    bool build_skin_matrix_palette(const World& world,const std::string& skin_id,std::vector<Matrix4>& palette,std::string& error){
        palette.clear();
        const auto skin=world.skin_bindings.find(skin_id);
        if(skin==world.skin_bindings.end()){error="Unknown skin binding: "+skin_id;return false;}
        if(skin->second.joint_ids.size()>65535U){error="Skin palette exceeds the native joint limit.";return false;}
        const auto asset=world.assets.find(skin->second.inverse_bind_asset);
        if(asset==world.assets.end()){error="Inverse-bind asset is unavailable: "+skin->second.inverse_bind_asset;return false;}
        const std::size_t float_count=skin->second.joint_ids.size()*16U;
        const std::string key=skin->second.inverse_bind_asset+"\x1f"+asset->second.content_hash+
                              "\x1f"+std::to_string(float_count);
        auto found=inverse_bind_frame_cache_.find(key);
        if(found==inverse_bind_frame_cache_.end()){
            std::vector<float> values;
            if(!read_binary(asset->second.source,float_count,values)){error="Could not read inverse-bind asset: "+path_utf8(asset->second.source);return false;}
            found=inverse_bind_frame_cache_.emplace(key,std::move(values)).first;
            ++inverse_bind_reads_;
        }else{
            ++inverse_bind_cache_hits_;
        }
        return tc::runtime::build_skin_matrix_palette_from_values(world,skin_id,found->second,palette,error);
    }
    static std::string skin_source_key(const SkinBinding& skin){
        return std::to_string(skin.vertex_count)+"\x1f"+std::to_string(skin.maximum_influences)+"\x1f"+
               std::to_string(skin.joint_ids.size())+"\x1f"+skin.rest_positions_asset+"\x1f"+skin.influence_offsets_asset+"\x1f"+
               skin.joint_indices_asset+"\x1f"+skin.weights_asset;
    }
    CpuSkinData& cpu_skin_data(const World& world,const SkinBinding& skin){
        const std::string key=skin_source_key(skin);
        if(const auto found=cpu_skin_cache_.find(key);found!=cpu_skin_cache_.end())return found->second;CpuSkinData data;const auto asset_path=[&world](const std::string& id){const auto found=world.assets.find(id);return found==world.assets.end()?std::filesystem::path{}:found->second.source;};
        std::vector<float> rest;if(!read_binary(asset_path(skin.rest_positions_asset),skin.vertex_count*3U,rest)||!read_binary(asset_path(skin.influence_offsets_asset),skin.vertex_count+1U,data.offsets)){cpu_skin_cache_[key]=std::move(data);return cpu_skin_cache_[key];}
        const std::size_t influence_count=data.offsets.empty()?0U:static_cast<std::size_t>(data.offsets.back());if(influence_count>skin.vertex_count*std::max<std::size_t>(1U,skin.maximum_influences)||!read_binary(asset_path(skin.joint_indices_asset),influence_count,data.joint_indices)||!read_binary(asset_path(skin.weights_asset),influence_count,data.weights)){cpu_skin_cache_[key]=std::move(data);return cpu_skin_cache_[key];}
        data.valid=detail::valid_skin_source(skin.vertex_count,skin.maximum_influences,
                                             skin.joint_ids.size(),rest,data.offsets,
                                             data.joint_indices,data.weights);
        if(data.valid){
            data.rest_positions.resize(skin.vertex_count);
            for(std::size_t index=0;index<skin.vertex_count;++index)
                data.rest_positions[index]={rest[index*3],rest[index*3+1],rest[index*3+2]};
        }
        cpu_skin_cache_[key]=std::move(data);return cpu_skin_cache_[key];
    }
    static std::vector<XMFLOAT3> morph_offsets(const World& world,const SkinBinding& skin,std::size_t vertex_count,
                                               bool skip_inactive=false){
        std::vector<XMFLOAT3> offsets(skip_inactive ? 0 : vertex_count);
        const auto add_frame=[&offsets,vertex_count](const MorphFrame& frame,double scale){
            if(std::abs(scale)<=1.0e-12)return;
            if(offsets.empty())offsets.resize(vertex_count);
            for(const auto& delta:frame.deltas)if(delta.vertex<vertex_count){
                auto& output=offsets[delta.vertex];
                output.x+=static_cast<float>(double(delta.offset.x)*scale);
                output.y+=static_cast<float>(double(delta.offset.y)*scale);
                output.z+=static_cast<float>(double(delta.offset.z)*scale);
            }
        };
        for(std::size_t i=0;i<world.morph_targets.size();++i){
            const auto& target=world.morph_targets[i];
            if(target.mesh_id!=skin.mesh_id||target.vertex_count!=vertex_count||target.frames.empty())continue;
            const double weight=world.morph_weight(skin.skeleton_id,i);
            if(std::abs(weight)<=1.0e-12)continue;
            const auto& first=target.frames.front();const auto& last=target.frames.back();
            if(weight<=first.weight){
                add_frame(first,weight/first.weight);continue;
            }
            if(weight>=last.weight){
                add_frame(last,weight/last.weight);continue;
            }
            bool applied=false;
            for(std::size_t index=0;index+1<target.frames.size();++index){
                const auto& lower=target.frames[index];const auto& upper=target.frames[index+1];
                if(lower.weight<=weight&&weight<=upper.weight){
                    const double alpha=(weight-lower.weight)/(upper.weight-lower.weight);
                    add_frame(lower,1.0-alpha);add_frame(upper,alpha);applied=true;break;
                }
            }
            if(applied)continue;
            // Zero is an implicit in-between when all authored frames are on
            // one side of the neutral face.
            if(weight>0.0&&first.weight>0.0)add_frame(first,weight/first.weight);
            else if(weight<0.0&&last.weight<0.0)add_frame(last,weight/last.weight);
        }
        return offsets;
    }
    static bool update_gpu_morph_weights(
        const World& world,const std::string& skeleton_id,
        const std::vector<std::pair<std::size_t,std::size_t>>& channels,
        std::vector<float>& values){
        if(values.size()!=channels.size())return false;
        std::fill(values.begin(),values.end(),0.0F);
        bool active=false;
        std::size_t begin=0U;
        while(begin<channels.size()){
            const std::size_t target_index=channels[begin].first;
            if(target_index>=world.morph_targets.size())return false;
            const auto& target=world.morph_targets[target_index];
            std::size_t end=begin;
            while(end<channels.size()&&channels[end].first==target_index)++end;
            if(end-begin!=target.frames.size())return false;
            const double weight=world.morph_weight(skeleton_id,target_index);
            if(std::abs(weight)>1.0e-12){
                const auto& first=target.frames.front();
                const auto& last=target.frames.back();
                if(weight<=first.weight){
                    values[begin]=static_cast<float>(weight/first.weight);
                }else if(weight>=last.weight){
                    values[end-1U]=static_cast<float>(weight/last.weight);
                }else{
                    bool applied=false;
                    for(std::size_t frame=0;frame+1U<target.frames.size();++frame){
                        const auto& lower=target.frames[frame];
                        const auto& upper=target.frames[frame+1U];
                        if(lower.weight<=weight&&weight<=upper.weight){
                            const double alpha=(weight-lower.weight)/(upper.weight-lower.weight);
                            values[begin+frame]=static_cast<float>(1.0-alpha);
                            values[begin+frame+1U]=static_cast<float>(alpha);
                            applied=true;break;
                        }
                    }
                    if(!applied){
                        if(weight>0.0&&first.weight>0.0)
                            values[begin]=static_cast<float>(weight/first.weight);
                        else if(weight<0.0&&last.weight<0.0)
                            values[end-1U]=static_cast<float>(weight/last.weight);
                    }
                }
            }
            begin=end;
        }
        for(const float value:values)active=active||std::abs(value)>1.0e-12F;
        return active;
    }
    // Shared with diagnostic CPU skinning. OBJ corners can reference the
    // same imported position, including across a UV or material seam.
    static bool skin_position(const CpuSkinData& data, std::size_t source, const XMFLOAT3& morph,
                              const std::vector<Matrix4>& palette, XMFLOAT3& result,
                              std::size_t* dominant = nullptr) {
        const auto& rest = data.rest_positions[source];
        const XMFLOAT3 point{rest.x + morph.x, rest.y + morph.y, rest.z + morph.z};
        XMFLOAT3 position{};
        double total = 0.0, strongest = 0.0;
        for (auto i = data.offsets[source]; i < data.offsets[source + 1]; ++i) {
            const auto joint = data.joint_indices[i];
            const double weight = data.weights[i];
            if (dominant && weight > strongest) {
                strongest = weight;
                *dominant = joint;
            }
            const auto& m = palette[joint];
            position.x += static_cast<float>((point.x*m[0]+point.y*m[4]+point.z*m[8]+m[12])*weight);
            position.y += static_cast<float>((point.x*m[1]+point.y*m[5]+point.z*m[9]+m[13])*weight);
            position.z += static_cast<float>((point.x*m[2]+point.y*m[6]+point.z*m[10]+m[14])*weight);
            total += weight;
        }
        // Match ResolveSkin in the vertex shader, including zero-weight corners.
        if (total <= 1.0e-6F) return false;
        const float divisor = static_cast<float>(total);
        result = {position.x/divisor, position.y/divisor, position.z/divisor};
        return true;
    }

    // Measure the drawn surface independently of the contact solver. Project
    // vertically onto actual oriented box tops, not the tops of their AABBs.
    struct ContactSurface {
        EntityId id;
        WorldVector3 center, half;
        XMFLOAT3 x, y, z;
        double width, height, depth;
        bool height_at(const WorldVector3& point, double& value) const {
            const double dx = point.x-center.x, dz = point.z-center.z;
            if (std::abs(dx) > half.x || std::abs(dz) > half.z) return false;
            const double dy = (height - dx*y.x - dz*y.z) / y.y;
            if (std::abs(dx*x.x + dy*x.y + dz*x.z) > width ||
                std::abs(dx*z.x + dy*z.y + dz*z.z) > depth) return false;
            value = center.y + dy;
            return true;
        }
    };

    static std::vector<ContactSurface> contact_surfaces(const World& world) {
        std::vector<ContactSurface> boxes;
        for (const auto& [id, c] : world.colliders) {
            if (c.trigger || c.physical_binding || c.shape != ColliderShape::box ||
                !world.entity_active(id) || !world.transforms.contains(id)) continue;
            const auto& t = world.transforms.at(id);
            // Collision shapes apply XYZ rotations, independent of the camera convention.
            const auto rot = XMMatrixRotationX(XMConvertToRadians(t.rotation.x)) *
                             XMMatrixRotationY(XMConvertToRadians(t.rotation.y)) *
                             XMMatrixRotationZ(XMConvertToRadians(t.rotation.z));
            ContactSurface box{};
            XMStoreFloat3(&box.x, rot.r[0]);
            XMStoreFloat3(&box.y, rot.r[1]);
            XMStoreFloat3(&box.z, rot.r[2]);
            if (box.y.y <= 1.0e-5F) continue;
            box.id = id;
            box.center = collider_world_center(t, c);
            box.half = collider_world_half_extents(t, c);
            box.width = c.half_extents.x * std::abs(t.scale.x);
            box.height = c.half_extents.y * std::abs(t.scale.y);
            box.depth = c.half_extents.z * std::abs(t.scale.z);
            boxes.push_back(box);
        }
        std::sort(boxes.begin(), boxes.end(), [](const auto& a, const auto& b) { return a.id < b.id; });
        return boxes;
    }

    bool measure_mesh_contacts(const World& world, const std::vector<PreparedDraw>& draws,
                               MeshContactReport& report, std::string& error) {
        const auto start = std::chrono::steady_clock::now();
        const auto boxes = contact_surfaces(world);
        // Build from the colliders present at draw time. Neither navigation
        // support ids nor the IK solution can stand in for rendered contact.
        contact_meshes_.refresh_meshes(world);
        constexpr double inf = std::numeric_limits<double>::infinity();
        // Select a storey once per pose. A helmet, an outstretched hand and
        // the boots must sample the same layer even underneath a low bridge.
        // For skins with no capsule use the center of the largest body part
        // as a downward cast origin, independent of the posed vertex heights.
        struct Layer { double center_y{std::numeric_limits<double>::infinity()}; float radius{}; };
        std::unordered_map<std::string,Layer> layers;
        for (const auto& draw : draws) {
            if (!draw.camera_visible || draw.material->skin_binding.empty()) continue;
            const auto skin = world.skin_bindings.find(draw.material->skin_binding);
            if (skin == world.skin_bindings.end()) continue;
            auto& layer = layers[skin->second.skeleton_id];
            const auto attachment = world.attachments.find(draw.entity);
            const auto actor = attachment == world.attachments.end() ? draw.entity : attachment->second.parent;
            const auto body = world.colliders.find(actor);
            if (body != world.colliders.end() && body->second.shape == ColliderShape::capsule &&
                world.transforms.contains(actor)) {
                layer.center_y = collider_world_center(world.transforms.at(actor),body->second).y;
                layer.radius = std::numeric_limits<float>::infinity();
                continue;
            }
            XMVECTOR center;
            float radius;
            if (!render_sphere(*draw.transform,draw.mesh,center,radius)) continue;
            const double y = current_render_origin_.y + XMVectorGetY(center);
            if (radius > layer.radius || (radius == layer.radius && y < layer.center_y))
                layer = {y, radius};
        }
        // Keep capture scratch at 16 bytes per vertex. The render origin is
        // restored in double precision only when querying the collider.
        struct Sample { XMFLOAT3 position; std::uint32_t dominant; };
        const auto absolute_point = [origin=current_render_origin_](const XMFLOAT3& p) {
            return WorldVector3{p.x + origin.x, p.y + origin.y, p.z + origin.z};
        };
        std::vector<Sample> samples;
        std::vector<const ContactSurface*> candidates;
        std::vector<double> minima;
        std::vector<Matrix4> palette;
        for (const auto& draw : draws) {
            if (!draw.camera_visible || draw.material->skin_binding.empty()) continue;
            const auto& key = draw.material->skin_binding;
            const auto skin_it = world.skin_bindings.find(key);
            if (!draw.mesh || skin_it == world.skin_bindings.end()) {
                error = "Missing captured mesh or skin binding for " + key;
                return false;
            }
            const auto& skin = skin_it->second;
            const auto& data = cpu_skin_data(world, skin);
            auto& mesh = *draw.mesh;
            if (!data.valid || mesh.source_vertices.size() != mesh.source_position_indices.size() ||
                mesh.source_vertices.empty() || !world.skeletons.contains(skin.skeleton_id)) {
                error = "Incomplete captured mesh streams for " + key;
                return false;
            }
            if (!build_skin_matrix_palette(world, key, palette, error)) return false;
            if (mesh.contact_corners.empty()) {
                std::vector<bool> used(data.rest_positions.size());
                for (std::size_t corner = 0; corner < mesh.source_position_indices.size(); ++corner) {
                    const auto src = mesh.source_position_indices[corner];
                    if (src >= used.size()) { error = "Invalid captured vertex index for " + key; return false; }
                    if (!used[src]) mesh.contact_corners.push_back(static_cast<std::uint32_t>(corner));
                    used[src] = true;
                }
            }
            // Skip dense zero-filled morph arrays on poses with no active channels.
            const auto morphs = morph_offsets(world, skin, data.rest_positions.size(), true);
            const auto model = transform_matrix(*draw.transform, current_render_origin_);
            // A hair tip's final displacement depends on its UV. Two corners
            // sharing a rest position may therefore end up in different places.
            const auto& groom = draw.material->groom_displacement;
            const bool hair = (groom.x != 0 || groom.y != 0 || groom.z != 0) &&
                              normalized_name(draw.material->surface_role) == "hair";
            const auto count = hair ? mesh.source_vertices.size() : mesh.contact_corners.size();
            samples.clear();
            samples.reserve(count);
            double min_x=inf, max_x=-inf, min_z=inf, max_z=-inf, max_y=-inf;
            for (std::size_t i = 0; i < count; ++i) {
                const auto corner = hair ? i : mesh.contact_corners[i];
                const auto src = mesh.source_position_indices[corner];
                if (src >= data.rest_positions.size()) { error = "Incompatible captured vertex mapping for " + key; return false; }
                auto position = mesh.source_vertices[corner].position;
                std::size_t joint = palette.size();
                const auto delta = morphs.empty() ? XMFLOAT3{} : morphs[src];
                if (!skin_position(data, src, delta, palette, position, &joint)) joint = palette.size();
                if (hair) {
                    const float v = std::clamp(mesh.source_vertices[corner].uv.y, 0.0F, 1.0F);
                    const float weight = v * v;
                    position.x += groom.x * weight;
                    position.y += groom.y * weight;
                    position.z += groom.z * weight;
                }
                XMStoreFloat3(&position, XMVector3TransformCoord(XMLoadFloat3(&position), model));
                const auto p = absolute_point(position);
                if (!std::isfinite(p.x) || !std::isfinite(p.y) || !std::isfinite(p.z)) {
                    error = "Nonfinite captured position for " + key;
                    return false;
                }
                samples.push_back({position, static_cast<std::uint32_t>(joint)});
                min_x=std::min(min_x,p.x); max_x=std::max(max_x,p.x);
                min_z=std::min(min_z,p.z); max_z=std::max(max_z,p.z);
                max_y=std::max(max_y,p.y);
            }
            // Cull unrelated terrain once per visible section, never per vertex.
            candidates.clear();
            const auto attachment = world.attachments.find(draw.entity);
            const auto actor = attachment == world.attachments.end() ? draw.entity : attachment->second.parent;
            const auto collider = world.colliders.find(actor);
            const double ceiling = layers.at(skin.skeleton_id).center_y;
            for (const auto& box : boxes) {
                if (box.id == actor || box.id == draw.entity || box.center.y-box.half.y > std::min(max_y,ceiling) ||
                    box.center.x+box.half.x < min_x || box.center.x-box.half.x > max_x ||
                    box.center.z+box.half.z < min_z || box.center.z-box.half.z > max_z) continue;
                if (collider != world.colliders.end()) {
                    const auto& other = world.colliders.at(box.id);
                    if (!(other.layer & collider->second.mask) || !(other.mask & collider->second.layer)) continue;
                }
                candidates.push_back(&box);
            }
            auto& stats = report.poses[skin.skeleton_id];
            ++stats.sections;
            stats.vertices += samples.size();
            minima.assign(palette.size()+1, inf);
            const auto& rig = world.skeletons.at(skin.skeleton_id);
            auto joint_name = [&](std::size_t joint) -> std::string {
                if (joint >= skin.joint_ids.size()) return "<unweighted>";
                const auto& id = skin.joint_ids[joint];
                const auto match = rig.joint_indices.find(id);
                if (match == rig.joint_indices.end()) return id;
                const auto& name = rig.joints[match->second].name;
                return name.empty() ? id : name;
            };
            for (const auto& [position, dominant] : samples) {
                const auto point = absolute_point(position);
                EntityId support{};
                double height = world.simulation_settings.floor_enabled ? 0.0 : -inf;
                for (const auto* box : candidates) {
                    double y;
                    if (box->height_at(point, y) && y <= ceiling && (y > height || (!support && y == height))) {
                        height = y;
                        support = box->id;
                    }
                }
                if (!contact_meshes_.faces.empty()) contact_meshes_.visit(point.x, point.z, [&](const CrowdFloor& face) {
                    if (face.entity == actor || face.entity == draw.entity || face.normal.y <= 1.e-5 ||
                        point.x < face.min_x || point.x > face.max_x ||
                        point.z < face.min_z || point.z > face.max_z) return;
                    double y;
                    if (!face.supports(point.x,point.z,y) || y > ceiling || y < height ||
                        (y == height && support && face.entity >= support)) return;
                    const auto& other = world.colliders.at(face.entity);
                    if (other.physical_binding || (collider != world.colliders.end() &&
                        (!(other.layer & collider->second.mask) || !(other.mask & collider->second.layer)))) return;
                    height = y;
                    support = face.entity;
                });
                if (!std::isfinite(height)) continue;
                const double gap = (point.y - height) * world.simulation_settings.meters_per_world_unit;
                minima[dominant] = std::min(minima[dominant], gap);
                if (!stats.supported_vertices || gap < stats.min_clearance_m) {
                    stats.min_clearance_m = gap;
                    stats.worst_joint = joint_name(dominant);
                    stats.worst_point = point;
                    stats.support_id = support;
                    stats.support_position = support ? world.transforms.at(support).position : WorldVector3{};
                }
                ++stats.supported_vertices;
                if (std::abs(gap) <= stats.tolerance_m) ++stats.contact_vertices;
                if (gap < -stats.tolerance_m) ++stats.penetrating_vertices;
            }
            for (std::size_t i = 0; i < minima.size(); ++i) {
                if (!std::isfinite(minima[i])) continue;
                auto [it, added] = stats.joint_min_m.try_emplace(joint_name(i), minima[i]);
                if (!added) it->second = std::min(it->second, minima[i]);
            }
        }
        report.elapsed_ms = std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count();
        return true;
    }

    bool update_skinned_mesh(const World& world,const std::string& skin_id,GpuMesh& mesh){
        struct SkinTimer{float& total;std::chrono::steady_clock::time_point start{std::chrono::steady_clock::now()};~SkinTimer(){total+=std::chrono::duration<float,std::milli>(std::chrono::steady_clock::now()-start).count();}} timer{cpu_skin_wall_ms_};
        if(const auto cached=mesh.cpu_skin_frames.find(skin_id);
           cached!=mesh.cpu_skin_frames.end()&&cached->second.gpu_vertices&&cached->second.gpu_frame==frame_index_){
            mesh.skin_frame=frame_index_;mesh.skin_binding_id=skin_id;return true;
        }
        if(mesh.skin_frame==frame_index_&&mesh.skin_binding_id==skin_id)return true;
        const std::vector<Vertex>* upload=nullptr;
        std::vector<Vertex> fresh;
        if(const auto cached=mesh.cpu_skin_frames.find(skin_id);
           cached!=mesh.cpu_skin_frames.end()&&cached->second.frame==frame_index_)
            upload=&cached->second.vertices;
        if(!upload){
            const auto skin_found=world.skin_bindings.find(skin_id);if(skin_found==world.skin_bindings.end())return false;auto& data=cpu_skin_data(world,skin_found->second);if(!data.valid||mesh.source_vertices.size()!=mesh.source_position_indices.size())return false;std::vector<Matrix4> palette;std::string error;if(!build_skin_matrix_palette(world,skin_id,palette,error))return false;const auto morphs=morph_offsets(world,skin_found->second,data.rest_positions.size());
            constexpr std::size_t cache_budget=64U*1024U*1024U;
            const std::size_t next_count=mesh.cpu_skin_frames.size()+1U;
            const bool cache_this=mesh.cpu_skin_frames.contains(skin_id)||
                (next_count<=8U&&mesh.source_vertices.size()<=cache_budget/(sizeof(Vertex)*2U*next_count));
            auto* deformed=&fresh;
            CpuSkinFrame* cache=nullptr;
            if(cache_this){cache=&mesh.cpu_skin_frames[skin_id];deformed=&cache->vertices;}
            // Mesh source vertices are immutable after upload. A cached entry
            // already retains every unskinned corner at rest; only the
            // influenced positions need refreshing on subsequent frames.
            if(!cache||deformed->empty())*deformed=mesh.source_vertices;
            // OBJ face corners duplicate source positions. Skin each source
            // position once, then scatter to render vertices.
            std::vector<XMFLOAT3> fresh_positions;
            std::vector<std::uint8_t> fresh_has_skin;
            auto& skinned_positions=cache?cache->skinned_positions:fresh_positions;
            auto& has_skin=cache?cache->has_skin:fresh_has_skin;
            skinned_positions.resize(data.rest_positions.size());
            has_skin.assign(data.rest_positions.size(),0);
            if(std::any_of(mesh.source_position_indices.begin(),mesh.source_position_indices.end(),
                           [&](std::uint32_t source){return source>=skinned_positions.size();}))return false;
            const auto jobs_before=render_jobs_.stats();
            render_jobs_.parallel_for(data.rest_positions.size(),256,[&](std::size_t begin,std::size_t end){
                for(std::size_t source_index=begin;source_index<end;++source_index){
                    has_skin[source_index] = skin_position(data,source_index,morphs[source_index],palette,
                                                           skinned_positions[source_index]) ? 1 : 0;
                }
            });
            render_jobs_.parallel_for(deformed->size(),512,[&](std::size_t begin,std::size_t end){
                for(std::size_t render_index=begin;render_index<end;++render_index){
                    const std::size_t source_index=mesh.source_position_indices[render_index];
                    if(has_skin[source_index])(*deformed)[render_index].position=skinned_positions[source_index];
                }
            });
            const auto jobs_after=render_jobs_.stats();
            cpu_skin_jobs_submitted_+=jobs_after.submitted-jobs_before.submitted;
            cpu_skin_jobs_completed_+=jobs_after.completed-jobs_before.completed;
            cpu_skin_source_vertices_+=data.rest_positions.size();
            cpu_skin_render_vertices_+=deformed->size();
            if(cache)cache->frame=frame_index_;
            upload=deformed;
        }
        ID3D11Buffer* target=mesh.vertices.Get();
        if(auto cached=mesh.cpu_skin_frames.find(skin_id);cached!=mesh.cpu_skin_frames.end()){
            auto& entry=cached->second;
            if(!entry.gpu_vertices){D3D11_BUFFER_DESC desc{};mesh.vertices->GetDesc(&desc);device_->CreateBuffer(&desc,nullptr,&entry.gpu_vertices);}
            if(entry.gpu_vertices)target=entry.gpu_vertices.Get();
        }
        D3D11_MAPPED_SUBRESOURCE mapped{};if(FAILED(context_->Map(target,0,D3D11_MAP_WRITE_DISCARD,0,&mapped)))return false;std::memcpy(mapped.pData,upload->data(),upload->size()*sizeof(Vertex));context_->Unmap(target,0);
        if(target!=mesh.vertices.Get())mesh.cpu_skin_frames[skin_id].gpu_frame=frame_index_;
        mesh.skin_frame=frame_index_;mesh.skin_binding_id=skin_id;return true;
    }
    template<typename Value>bool create_structured_buffer(const std::vector<Value>& values,bool dynamic,ComPtr<ID3D11Buffer>& buffer,ComPtr<ID3D11ShaderResourceView>& view){if(values.empty()||values.size()>10000000U)return false;D3D11_BUFFER_DESC desc{};desc.ByteWidth=static_cast<UINT>(values.size()*sizeof(Value));desc.Usage=dynamic?D3D11_USAGE_DYNAMIC:D3D11_USAGE_IMMUTABLE;desc.CPUAccessFlags=dynamic?D3D11_CPU_ACCESS_WRITE:0;desc.BindFlags=D3D11_BIND_SHADER_RESOURCE;desc.MiscFlags=D3D11_RESOURCE_MISC_BUFFER_STRUCTURED;desc.StructureByteStride=sizeof(Value);D3D11_SUBRESOURCE_DATA initial{values.data()};if(FAILED(device_->CreateBuffer(&desc,dynamic?nullptr:&initial,&buffer)))return false;D3D11_SHADER_RESOURCE_VIEW_DESC srv{};srv.Format=DXGI_FORMAT_UNKNOWN;srv.ViewDimension=D3D11_SRV_DIMENSION_BUFFER;srv.Buffer.NumElements=static_cast<UINT>(values.size());return SUCCEEDED(device_->CreateShaderResourceView(buffer.Get(),&srv,&view));}
    GpuSkinData& gpu_skin_data(const World& world,const std::string& skin_id,GpuMesh& mesh){
        const std::string key=skin_id+":"+std::to_string(reinterpret_cast<std::uintptr_t>(&mesh));
        if(const auto found=gpu_skin_cache_.find(key);found!=gpu_skin_cache_.end())return found->second;
        GpuSkinData gpu;
        const auto skin_found=world.skin_bindings.find(skin_id);
        if(skin_found==world.skin_bindings.end()||skin_found->second.maximum_influences>32U){
            gpu_skin_cache_[key]=std::move(gpu);return gpu_skin_cache_[key];
        }
        auto& cpu=cpu_skin_data(world,skin_found->second);
        if(!cpu.valid||mesh.source_position_indices.size()!=mesh.source_vertices.size()||
           std::any_of(cpu.joint_indices.begin(),cpu.joint_indices.end(),
                       [&skin=skin_found->second](std::uint32_t joint){return joint>=skin.joint_ids.size();})){
            gpu_skin_cache_[key]=std::move(gpu);return gpu_skin_cache_[key];
        }
        const std::string stream_key=std::to_string(reinterpret_cast<std::uintptr_t>(&mesh))+"\x1f"+
                                     skin_source_key(skin_found->second);
        auto streams=gpu_skin_stream_cache_.find(stream_key);
        if(streams==gpu_skin_stream_cache_.end()){
            std::vector<GpuSkinVertex> vertices_data(mesh.source_vertices.size());
            std::vector<GpuSkinInfluence> influences_data;
            for(std::size_t render_index=0;render_index<vertices_data.size();++render_index){
                const std::size_t source=mesh.source_position_indices[render_index];
                if(source>=cpu.rest_positions.size()){
                    gpu_skin_cache_[key]=std::move(gpu);return gpu_skin_cache_[key];
                }
                auto& target=vertices_data[render_index];
                target.rest_position={cpu.rest_positions[source].x,cpu.rest_positions[source].y,cpu.rest_positions[source].z,1};
                const auto begin=cpu.offsets[source],end=cpu.offsets[source+1];
                if(end-begin>32U){
                    gpu_skin_cache_[key]=std::move(gpu);return gpu_skin_cache_[key];
                }
                target.metadata.x=end-begin;
                target.metadata.y=static_cast<std::uint32_t>(influences_data.size());
                for(std::uint32_t influence=begin;influence<end;++influence){
                    influences_data.push_back({cpu.joint_indices[influence],cpu.weights[influence]});
                }
            }
            if(influences_data.empty())influences_data.push_back({});
            GpuSkinStreams created;
            if(!create_structured_buffer(influences_data,false,created.influences,created.influence_srv)){
                gpu_skin_cache_[key]=std::move(gpu);return gpu_skin_cache_[key];
            }
            gpu.base_vertices=std::move(vertices_data);
            streams=gpu_skin_stream_cache_.emplace(stream_key,std::move(created)).first;
        }else{
            gpu.base_vertices.resize(mesh.source_vertices.size());
            std::uint32_t influence_offset=0U;
            for(std::size_t render_index=0;render_index<gpu.base_vertices.size();++render_index){
                const std::size_t source=mesh.source_position_indices[render_index];
                if(source>=cpu.rest_positions.size()){gpu_skin_cache_[key]=std::move(gpu);return gpu_skin_cache_[key];}
                auto& target=gpu.base_vertices[render_index];target.rest_position={cpu.rest_positions[source].x,cpu.rest_positions[source].y,cpu.rest_positions[source].z,1};
                const auto begin=cpu.offsets[source],end=cpu.offsets[source+1];target.metadata.x=end-begin;target.metadata.y=influence_offset;
                influence_offset+=target.metadata.x;
            }
        }
        std::vector<std::size_t> morph_source_counts(skin_found->second.vertex_count,0U);
        for(std::size_t target_index=0;target_index<world.morph_targets.size();++target_index){
            const auto& target=world.morph_targets[target_index];
            if(target.mesh_id!=skin_found->second.mesh_id||
               target.vertex_count!=skin_found->second.vertex_count)continue;
            for(std::size_t frame_index=0;frame_index<target.frames.size();++frame_index){
                if(gpu.morph_channels.size()>=4096U){
                    gpu_skin_cache_[key]=std::move(gpu);return gpu_skin_cache_[key];
                }
                gpu.morph_channels.emplace_back(target_index,frame_index);
                for(const auto& delta:target.frames[frame_index].deltas){
                    if(delta.vertex>=morph_source_counts.size()||
                       morph_source_counts[delta.vertex]>=256U){
                        gpu_skin_cache_[key]=std::move(gpu);return gpu_skin_cache_[key];
                    }
                    ++morph_source_counts[delta.vertex];
                }
            }
        }
        std::vector<std::size_t> morph_source_offsets(morph_source_counts.size()+1U,0U);
        for(std::size_t source=0;source<morph_source_counts.size();++source)
            morph_source_offsets[source+1U]=morph_source_offsets[source]+morph_source_counts[source];
        if(morph_source_offsets.back()>10000000U){
            gpu_skin_cache_[key]=std::move(gpu);return gpu_skin_cache_[key];
        }
        std::vector<GpuMorphInfluence> source_morphs(morph_source_offsets.back());
        auto morph_source_cursors=morph_source_offsets;
        for(std::size_t channel=0;channel<gpu.morph_channels.size();++channel){
            const auto [target_index,frame_index]=gpu.morph_channels[channel];
            for(const auto& delta:world.morph_targets[target_index].frames[frame_index].deltas){
                auto& output=source_morphs[morph_source_cursors[delta.vertex]++];
                output.offset={delta.offset.x,delta.offset.y,delta.offset.z};
                output.weight_index=static_cast<std::uint32_t>(channel);
            }
        }
        std::size_t render_morph_count=0U;
        for(const auto source:mesh.source_position_indices){
            if(source>=morph_source_counts.size()||
               render_morph_count>10000000U-morph_source_counts[source]){
                gpu_skin_cache_[key]=std::move(gpu);return gpu_skin_cache_[key];
            }
            render_morph_count+=morph_source_counts[source];
        }
        std::vector<GpuMorphInfluence> render_morphs;
        render_morphs.reserve(render_morph_count);
        for(std::size_t render_index=0;render_index<gpu.base_vertices.size();++render_index){
            const auto source=mesh.source_position_indices[render_index];
            auto& vertex=gpu.base_vertices[render_index];
            vertex.metadata.z=static_cast<std::uint32_t>(morph_source_counts[source]);
            vertex.metadata.w=static_cast<std::uint32_t>(render_morphs.size());
            render_morphs.insert(
                render_morphs.end(),source_morphs.begin()+morph_source_offsets[source],
                source_morphs.begin()+morph_source_offsets[source+1U]);
        }
        if(!create_structured_buffer(gpu.base_vertices,false,gpu.vertices,gpu.vertex_srv)){
            gpu_skin_cache_[key]=std::move(gpu);return gpu_skin_cache_[key];
        }
        gpu.influences=streams->second.influences;gpu.influence_srv=streams->second.influence_srv;
        std::vector<XMFLOAT4X4> empty_palette(skin_found->second.joint_ids.size());
        if(!create_structured_buffer(empty_palette,true,gpu.palette,gpu.palette_srv)){
            gpu_skin_cache_[key]=std::move(gpu);return gpu_skin_cache_[key];
        }
        if(!render_morphs.empty()){
            gpu.morph_weight_values.assign(gpu.morph_channels.size(),0.0F);
            if(!create_structured_buffer(render_morphs,false,gpu.morph_influences,gpu.morph_influence_srv)||
               !create_structured_buffer(gpu.morph_weight_values,true,gpu.morph_weights,gpu.morph_weight_srv)){
                gpu_skin_cache_[key]=std::move(gpu);return gpu_skin_cache_[key];
            }
            gpu.morph_influence_count=render_morphs.size();
            gpu.morph_buffer_bytes=
                render_morphs.size()*sizeof(GpuMorphInfluence)+
                gpu.morph_weight_values.size()*sizeof(float);
        }
        gpu.joint_count=empty_palette.size();gpu.valid=true;
        gpu_skin_cache_[key]=std::move(gpu);return gpu_skin_cache_[key];
    }
    // A multi-section character can have dozens of draws but only one
    // set of joint matrices. Never share across poses, bind spaces or
    // permutations of the joints. Morph weights remain section-specific.
    struct UploadedPalette {
        const SkinBinding* binding;
        ID3D11ShaderResourceView* resource;
        std::vector<Matrix4> matrices;
    };
    const UploadedPalette* uploaded_palette(const SkinBinding& binding) const {
        const auto [first,last]=frame_palettes_.equal_range(binding.skeleton_id);
        for(auto it=first;it!=last;++it){
            const auto& other=*it->second.binding;
            if(other.inverse_bind_asset==binding.inverse_bind_asset && other.joint_ids==binding.joint_ids)
                return &it->second;
        }
        return nullptr;
    }
    ID3D11ShaderResourceView* palette_for_frame(const World& world,const std::string& skin_id,GpuSkinData& gpu){
        const auto skin=world.skin_bindings.find(skin_id);
        if(skin==world.skin_bindings.end() || skin->second.joint_ids.size()!=gpu.joint_count)return nullptr;
        const auto& binding=skin->second;
        if(const auto* cached=uploaded_palette(binding))return cached->resource;
        std::vector<Matrix4> palette;
        std::string error;
        if(!build_skin_matrix_palette(world,skin_id,palette,error) || palette.size()!=gpu.joint_count)return nullptr;
        D3D11_MAPPED_SUBRESOURCE mapped{};
        if(FAILED(context_->Map(gpu.palette.Get(),0,D3D11_MAP_WRITE_DISCARD,0,&mapped)))return nullptr;
        auto* output=static_cast<XMFLOAT4X4*>(mapped.pData);
        for(std::size_t index=0;index<palette.size();++index)
            for(std::size_t row=0;row<4;++row)for(std::size_t column=0;column<4;++column)
                output[index].m[column][row]=static_cast<float>(palette[index][row*4+column]);
        context_->Unmap(gpu.palette.Get(),0);
        // Preserve the pre-upload precision for sampled skin positions only while
        // particles are active. The palette is discarded at the next frame.
        frame_palettes_.emplace(binding.skeleton_id,UploadedPalette{&binding,gpu.palette_srv.Get(),
            world.fx_particles.empty() ? std::vector<Matrix4>{} : std::move(palette)});
        return gpu.palette_srv.Get();
    }
    bool bind_skinning(const World& world,const std::string& skin_id,GpuMesh* mesh){
        SkinConstants constants{};if(mesh)mesh->cpu_skin_active=false;
        if(mesh&&!skin_id.empty()){
            if(!cpu_skinning_diagnostic_){
                auto& gpu=gpu_skin_data(world,skin_id,*mesh);
                if(gpu.valid){
                    if(gpu.frame!=frame_index_){
                        gpu.frame_palette=palette_for_frame(world,skin_id,gpu);
                        if(gpu.frame_palette){
                            D3D11_MAPPED_SUBRESOURCE mapped{};
                            bool morph_update_ok=true;
                            gpu.morph_active=false;
                            if(gpu.morph_weights&&gpu.morph_weight_srv){
                                gpu.morph_active=update_gpu_morph_weights(
                                    world,world.skin_bindings.at(skin_id).skeleton_id,gpu.morph_channels,gpu.morph_weight_values);
                            }
                            // ResolveSkin skips the weight buffer for neutral faces.
                            // Re-enable only after uploading the entire active vector.
                            if(gpu.morph_active){
                                if(SUCCEEDED(context_->Map(
                                    gpu.morph_weights.Get(),0,D3D11_MAP_WRITE_DISCARD,0,&mapped))){
                                    std::memcpy(mapped.pData,gpu.morph_weight_values.data(),
                                                gpu.morph_weight_values.size()*sizeof(float));
                                    context_->Unmap(gpu.morph_weights.Get(),0);
                                    ++gpu_morph_weight_updates_;
                                }else morph_update_ok=false;
                            }
                            if(morph_update_ok)gpu.frame=frame_index_;
                        }
                    }
                    if(gpu.frame==frame_index_){
                        ID3D11ShaderResourceView* resources[]={gpu.vertex_srv.Get(),gpu.frame_palette,gpu.influence_srv.Get()};
                        context_->VSSetShaderResources(10,3,resources);
                        ID3D11ShaderResourceView* morph_resources[]={
                            gpu.morph_influence_srv.Get(),gpu.morph_weight_srv.Get()};
                        context_->VSSetShaderResources(18,2,morph_resources);
                        constants.enabled=1;constants.morph_enabled=gpu.morph_active?1U:0U;
                        ++gpu_skinned_draws_;
                        if(gpu.morph_active){
                            ++gpu_morphed_draws_;
                            gpu_morph_channels_=std::max(gpu_morph_channels_,gpu.morph_channels.size());
                            gpu_morph_influences_=std::max(
                                gpu_morph_influences_,gpu.morph_influence_count);
                            gpu_morph_buffer_bytes_=std::max(
                                gpu_morph_buffer_bytes_,gpu.morph_buffer_bytes);
                        }
                    }
                }
            }
            if(constants.enabled==0&&update_skinned_mesh(world,skin_id,*mesh)){
                mesh->cpu_skin_active=true;++cpu_skinned_draws_;
            }
        }
        if(!skin_id.empty()&&(!mesh||(constants.enabled==0&&!mesh->cpu_skin_active)))
            skinning_error_="Could not render skin binding: "+skin_id;
        const auto mode=constants.enabled+constants.morph_enabled;
        context_->VSSetConstantBuffers(3,1,skin_modes_[mode].GetAddressOf());
        return constants.enabled!=0;
    }
    void unbind_skinning(){
        ID3D11ShaderResourceView* none[3]={};context_->VSSetShaderResources(10,3,none);
        ID3D11ShaderResourceView* no_morphs[2]={};context_->VSSetShaderResources(18,2,no_morphs);
    }
    void create_solid(std::uint32_t rgba,ComPtr<ID3D11ShaderResourceView>& output){D3D11_TEXTURE2D_DESC desc{};desc.Width=desc.Height=1;desc.MipLevels=desc.ArraySize=1;desc.Format=DXGI_FORMAT_R8G8B8A8_UNORM;desc.SampleDesc.Count=1;desc.BindFlags=D3D11_BIND_SHADER_RESOURCE;D3D11_SUBRESOURCE_DATA data{&rgba,4,0};ComPtr<ID3D11Texture2D> texture;device_->CreateTexture2D(&desc,&data,&texture);device_->CreateShaderResourceView(texture.Get(),nullptr,&output);}
    ID3D11ShaderResourceView* material_texture(
        const World& world,
        const std::string& id,
        ID3D11ShaderResourceView* fallback,
        bool srgb) {
        if (id.empty()) return fallback;
        // A single source may supply sRGB albedo and a linear data channel.
        auto& cache=texture_cache_[srgb ? 1 : 0];
        if (const auto cached = cache.find(id); cached != cache.end()) return cached->second.Get();
        const auto asset = world.assets.find(id);
        if (asset == world.assets.end() || !wic_) return fallback;

        ComPtr<IWICBitmapDecoder> decoder;
        if (FAILED(wic_->CreateDecoderFromFilename(
                asset->second.source.c_str(), nullptr, GENERIC_READ, WICDecodeMetadataCacheOnDemand, &decoder))) {
            return fallback;
        }
        ComPtr<IWICBitmapFrameDecode> frame;
        ComPtr<IWICFormatConverter> converter;
        if (FAILED(decoder->GetFrame(0, &frame)) || FAILED(wic_->CreateFormatConverter(&converter)) ||
            FAILED(converter->Initialize(
                frame.Get(), GUID_WICPixelFormat32bppRGBA, WICBitmapDitherTypeNone, nullptr, 0,
                WICBitmapPaletteTypeCustom))) {
            return fallback;
        }

        UINT width = 0;
        UINT height = 0;
        converter->GetSize(&width, &height);
        if (width == 0 || height == 0 || width > 16384 || height > 16384) return fallback;
        std::vector<std::uint8_t> pixels(static_cast<std::size_t>(width) * height * 4);
        if (FAILED(converter->CopyPixels(nullptr, width * 4, static_cast<UINT>(pixels.size()), pixels.data()))) {
            return fallback;
        }

        D3D11_TEXTURE2D_DESC desc{};
        desc.Width = width;
        desc.Height = height;
        desc.MipLevels = 0;
        desc.ArraySize = 1;
        desc.Format = srgb ? DXGI_FORMAT_R8G8B8A8_UNORM_SRGB : DXGI_FORMAT_R8G8B8A8_UNORM;
        desc.SampleDesc.Count = 1;
        desc.Usage = D3D11_USAGE_DEFAULT;
        desc.BindFlags = D3D11_BIND_SHADER_RESOURCE | D3D11_BIND_RENDER_TARGET;
        desc.MiscFlags = D3D11_RESOURCE_MISC_GENERATE_MIPS;
        ComPtr<ID3D11Texture2D> texture;
        if (FAILED(device_->CreateTexture2D(&desc, nullptr, &texture))) return fallback;
        context_->UpdateSubresource(texture.Get(), 0, nullptr, pixels.data(), width * 4, 0);

        D3D11_SHADER_RESOURCE_VIEW_DESC view_desc{};
        view_desc.Format = desc.Format;
        view_desc.ViewDimension = D3D11_SRV_DIMENSION_TEXTURE2D;
        view_desc.Texture2D.MostDetailedMip = 0;
        view_desc.Texture2D.MipLevels = UINT(-1);
        ComPtr<ID3D11ShaderResourceView> view;
        if (FAILED(device_->CreateShaderResourceView(texture.Get(), &view_desc, &view))) return fallback;
        context_->GenerateMips(view.Get());
        cache[id] = view;
        return view.Get();
    }
    bool create_render_texture(
        UINT width,UINT height,DXGI_FORMAT format,ComPtr<ID3D11Texture2D>& texture,
        ComPtr<ID3D11RenderTargetView>& target,ComPtr<ID3D11ShaderResourceView>& resource){
        D3D11_TEXTURE2D_DESC desc{};desc.Width=width;desc.Height=height;desc.MipLevels=desc.ArraySize=1;
        desc.Format=format;desc.SampleDesc.Count=1;desc.BindFlags=D3D11_BIND_RENDER_TARGET|D3D11_BIND_SHADER_RESOURCE;
        return SUCCEEDED(device_->CreateTexture2D(&desc,nullptr,&texture))&&
               SUCCEEDED(device_->CreateRenderTargetView(texture.Get(),nullptr,&target))&&
               SUCCEEDED(device_->CreateShaderResourceView(texture.Get(),nullptr,&resource));
    }
    bool create_gpu_timers(std::string& error){
        for(auto& frame:gpu_timing_){
            D3D11_QUERY_DESC desc{D3D11_QUERY_TIMESTAMP_DISJOINT,0};
            if(FAILED(device_->CreateQuery(&desc,&frame.disjoint))){error="GPU timing query allocation failed.";return false;}
            desc.Query=D3D11_QUERY_TIMESTAMP;
            if(FAILED(device_->CreateQuery(&desc,&frame.start))||FAILED(device_->CreateQuery(&desc,&frame.end))){error="GPU timestamp allocation failed.";return false;}
        }
        return true;
    }
    void begin_gpu_timing(){
        timing_started_=false;auto& frame=gpu_timing_[timing_cursor_];if(frame.pending)return;
        context_->Begin(frame.disjoint.Get());context_->End(frame.start.Get());timing_started_=true;
    }
    void end_gpu_timing(){
        if(!timing_started_)return;auto& frame=gpu_timing_[timing_cursor_];
        context_->End(frame.end.Get());context_->End(frame.disjoint.Get());frame.pending=true;
        timing_present_cursor_=timing_cursor_;
        timing_cursor_=(timing_cursor_+1)%gpu_timing_.size();timing_started_=false;
    }
    void resolve_gpu_timing(const RenderSettings& settings){
        resolved_gpu_sample_count_=0;
        for(auto& frame:gpu_timing_){
            if(!frame.pending)continue;D3D11_QUERY_DATA_TIMESTAMP_DISJOINT disjoint{};
            if(context_->GetData(frame.disjoint.Get(),&disjoint,sizeof(disjoint),D3D11_ASYNC_GETDATA_DONOTFLUSH)!=S_OK)continue;
            UINT64 start=0,end=0;const bool valid=!disjoint.Disjoint&&
                context_->GetData(frame.start.Get(),&start,sizeof(start),D3D11_ASYNC_GETDATA_DONOTFLUSH)==S_OK&&
                context_->GetData(frame.end.Get(),&end,sizeof(end),D3D11_ASYNC_GETDATA_DONOTFLUSH)==S_OK;
            frame.pending=false;if(!valid||end<=start)continue;
            const float milliseconds=static_cast<float>((end-start)*1000.0/static_cast<double>(disjoint.Frequency));
            if(resolved_gpu_sample_count_<resolved_gpu_samples_ms_.size())
                resolved_gpu_samples_ms_[resolved_gpu_sample_count_++]=milliseconds;
            average_gpu_ms_=gpu_timing_samples_==0?milliseconds:average_gpu_ms_*0.9F+milliseconds*0.1F;++gpu_timing_samples_;
            // A vsynced timestamp span can include display pacing between queued draws.
            // Do not reduce image quality based on time spent waiting in Present.
            const float work_estimate=detail::pacing_adjusted_gpu_ms(milliseconds,frame.present_wall_ms,frame.vsync);
            average_gpu_work_ms_=gpu_work_estimate_initialized_?
                average_gpu_work_ms_*0.9F+work_estimate*0.1F:work_estimate;
            gpu_work_estimate_initialized_=true;
        }
        if(!settings.dynamic_resolution||gpu_timing_samples_<15)return;
        const float minimum=std::clamp(std::min(settings.minimum_render_scale,settings.maximum_render_scale),0.25F,1.0F);
        const float maximum=std::clamp(std::max(settings.minimum_render_scale,settings.maximum_render_scale),minimum,1.0F);
        const float target=std::max(1.0F,settings.target_frame_ms);
        if(average_gpu_work_ms_>target*1.05F)adaptive_render_scale_=std::max(minimum,adaptive_render_scale_-0.05F);
        else if(average_gpu_work_ms_<target*0.82F)adaptive_render_scale_=std::min(maximum,adaptive_render_scale_+0.025F);
        gpu_timing_samples_=0;
    }
    // Build a small 5:5:5 lookup only when a 32-color project first needs it.
    // The display shader then needs a single point load instead of 32 distances.
    bool ensure_pixel_palette(std::string& error){
        if(palette_resource_)return true;
        constexpr std::uint32_t colors[]={
            0x111323,0x24233b,0x383750,0x57586a,0x80899b,0xaab7be,0xd5dedb,0xfff8df,
            0x222956,0x324674,0x426693,0x5694bf,0x83c4dd,0xb5e6ed,0x215366,0x298796,
            0x45c6c1,0x214636,0x397456,0x67a765,0x9bc877,0xd8e89c,0x613828,0x986044,
            0xd99255,0xf7bf67,0xffe497,0x8c364a,0xdd5352,0xff907e,0x74468c,0xc182c2,
        };
        std::vector<std::uint32_t> lut(32*32*32);
        for(int i=0;i<32*32*32;++i){
            const int r=(i&31)*255/31,g=((i>>5)&31)*255/31,b=(i>>10)*255/31;
            int best=std::numeric_limits<int>::max();
            for(auto rgb:colors){
                const int dr=r-int(rgb>>16),dg=g-int((rgb>>8)&255),db=b-int(rgb&255);
                const int distance=3*dr*dr+4*dg*dg+2*db*db;
                if(distance<best){
                    best=distance;
                    lut[i]=0xff000000u|((rgb&255)<<16)|(rgb&0xff00)|(rgb>>16);
                }
            }
        }
        D3D11_TEXTURE3D_DESC desc{};
        desc.Width=desc.Height=desc.Depth=32;desc.MipLevels=1;
        desc.Format=DXGI_FORMAT_R8G8B8A8_UNORM;desc.Usage=D3D11_USAGE_IMMUTABLE;
        desc.BindFlags=D3D11_BIND_SHADER_RESOURCE;
        D3D11_SUBRESOURCE_DATA pixels{lut.data(),32*4,32*32*4};
        ComPtr<ID3D11Texture3D> texture;
        if(FAILED(device_->CreateTexture3D(&desc,&pixels,&texture))||
           FAILED(device_->CreateShaderResourceView(texture.Get(),nullptr,&palette_resource_))){
            error="Could not allocate the 32-color display palette.";return false;
        }
        return true;
    }
    struct LightingBuffer {
        ComPtr<ID3D11Texture2D> texture;
        ComPtr<ID3D11RenderTargetView> target;
        ComPtr<ID3D11ShaderResourceView> resource;
    };
    LightingBuffer receivers_,gloss_,lit_;
    bool trace_reflections_{},trace_bounce_{};

    bool prepare_light_transfer(std::string& error){
        const auto ensure=[this](LightingBuffer& buffer,bool enabled,DXGI_FORMAT format){
            if(!enabled){if(buffer.texture)buffer={};return true;}
            if(buffer.resource)return true;
            LightingBuffer fresh;
            if(!create_render_texture(render_width_,render_height_,format,
                                      fresh.texture,fresh.target,fresh.resource))return false;
            buffer=std::move(fresh);
            return true;
        };
        const bool enabled=trace_bounce_||trace_reflections_;
        if(!ensure(receivers_,enabled,DXGI_FORMAT_R8G8B8A8_UNORM) ||
           !ensure(gloss_,trace_reflections_,DXGI_FORMAT_R11G11B10_FLOAT) ||
           !ensure(lit_,enabled,DXGI_FORMAT_R16G16B16A16_FLOAT)){
            error="Could not allocate screen-space lighting textures.";return false;
        }
        return true;
    }

    struct VolumeConstants {
        XMFLOAT4 lower_extinction, inverse_size_heat, cells;
        UINT count{};
        UINT padding[3]{};
        struct Layer { XMFLOAT4 channel_edges_opacity, tint_emission; };
        std::array<Layer,ScientificVolume::max_layers> layers{};
    };
    static_assert(sizeof(VolumeConstants)==36*16);
    struct VolumeSlot {
        ComPtr<ID3D11Texture3D> texture;
        ComPtr<ID3D11ShaderResourceView> view;
        std::size_t frame{std::size_t(-1)};
        unsigned channels{};
    };
    struct VolumeResources {
        std::weak_ptr<const ScientificVolume> source;
        std::weak_ptr<const LiveVolumeFrame> live;
        VolumeSlot slots[2];
        ComPtr<ID3D11SamplerState> sampler;
        ComPtr<ID3D11PixelShader> shader;
        ComPtr<ID3D11Buffer> constants;
    } volume_;

    bool prepare_volume(const std::shared_ptr<const ScientificVolume>& source,std::string& error) {
        // Appearance can change without replacing the cached texture.
        if(source->transfer_layers.size()>ScientificVolume::max_layers){
            error="Too many scientific volume transfer layers.";
            return false;
        }
        if(volume_.source.lock()==source) return true;
        // Static grids upload once. A sequence keeps only its two adjacent grids resident.
        volume_={};
        const auto& d=source->dimensions;
        if((source->channels!=1 && source->channels!=2) ||
           std::any_of(d.begin(),d.end(),[](auto n){return !n || n>2048;}) ||
           std::size_t(d[0])*d[1]*d[2]*source->channels*std::max<std::size_t>(1,source->times.size())!=source->samples.size()){
            error="Invalid 3D volume texture dimensions.";
            return false;
        }
        VolumeResources fresh;
        fresh.source=source;
#if defined(TC_BAKED_SHADERS)
        const auto& code=shaders::PSVolume;
        const void* bytes=std::data(code);
        const auto length=std::size(code);
#else
        ComPtr<ID3DBlob> code;
        if(!shaders::compile_shader("PSVolume","ps_5_0",code,error))return false;
        const void* bytes=code->GetBufferPointer();
        const auto length=code->GetBufferSize();
#endif
        D3D11_BUFFER_DESC cb{};
        cb.ByteWidth=sizeof(VolumeConstants);
        cb.Usage=D3D11_USAGE_DEFAULT;
        cb.BindFlags=D3D11_BIND_CONSTANT_BUFFER;
        D3D11_SAMPLER_DESC sampler{};
        sampler.Filter=D3D11_FILTER_MIN_MAG_LINEAR_MIP_POINT;
        sampler.AddressU=sampler.AddressV=sampler.AddressW=D3D11_TEXTURE_ADDRESS_CLAMP;
        if(FAILED(device_->CreatePixelShader(bytes,length,nullptr,&fresh.shader)) ||
           FAILED(device_->CreateBuffer(&cb,nullptr,&fresh.constants)) ||
           FAILED(device_->CreateSamplerState(&sampler,&fresh.sampler))){
            error="Cannot create D3D11 scientific volume resources.";
            return false;
        }
        volume_=std::move(fresh);
        return true;
    }

    // The solver and baked sequence take turns occupying the same texture.
    // Reallocate only at first use or when switching a legacy scalar grid to RG.
    bool upload_volume_frame(VolumeSlot& slot,const std::array<std::uint32_t,3>& d,
                             unsigned channels,const std::uint16_t* cells,std::string& error) {
        const UINT pitch=d[0]*channels*sizeof(std::uint16_t);
        if(slot.channels==channels){
            context_->UpdateSubresource(slot.texture.Get(),0,nullptr,cells,pitch,pitch*d[1]);
            return true;
        }
        D3D11_TEXTURE3D_DESC texture{};
        texture.Width=d[0]; texture.Height=d[1]; texture.Depth=d[2];
        texture.MipLevels=1;
        texture.Format=channels==2 ? DXGI_FORMAT_R16G16_UNORM : DXGI_FORMAT_R16_UNORM;
        texture.Usage=D3D11_USAGE_DEFAULT;
        texture.BindFlags=D3D11_BIND_SHADER_RESOURCE;
        const D3D11_SUBRESOURCE_DATA data{cells,pitch,pitch*d[1]};
        VolumeSlot fresh;
        fresh.channels=channels;
        if(FAILED(device_->CreateTexture3D(&texture,&data,&fresh.texture)) ||
           FAILED(device_->CreateShaderResourceView(fresh.texture.Get(),nullptr,&fresh.view))){
            error="Cannot allocate scientific volume texture.";
            return false;
        }
        slot=std::move(fresh);
        return true;
    }

    bool draw_volume(const std::shared_ptr<const ScientificVolume>& source,
                     const std::shared_ptr<const LiveVolumeFrame>& live,double time,std::string& error) {
        if(!prepare_volume(source,error)) return false;
        const auto& center=source->center;
        const auto& size=source->size;
        const auto& d=source->dimensions;
        const auto& origin=current_render_origin_;
        auto& slots=volume_.slots;
        const auto& times=source->times;
        float blend=0;
        if(live) {
            if(live->dimensions!=d || live->samples.size()!=std::size_t(d[0])*d[1]*d[2]*2){
                error="Live volume does not match the scene grid.";
                return false;
            }
            if(volume_.live.lock()!=live) {
                if(!upload_volume_frame(slots[0],d,2,live->samples.data(),error))return false;
                slots[0].frame=std::size_t(-1);
                volume_.live=live;
            }
        } else {
            volume_.live.reset();
            std::size_t first=0,last=0;
            if(times.size()>1) {
                const auto upper=std::upper_bound(times.begin(),times.end(),time);
                first=std::size_t(std::max<std::ptrdiff_t>(1,upper-times.begin())-1);
                last=std::min(first+1,times.size()-1);
                if(first!=last) blend=std::clamp(float((time-times[first])/(times[last]-times[first])),0.F,1.F);
                if(slots[1].frame==first || (first!=last && slots[0].frame==last)) std::swap(slots[0],slots[1]);
            }
            for(auto frame=first; frame<=last; ++frame) {
                auto& slot=slots[frame-first];
                if(slot.frame==frame) continue;
                const auto base=frame*d[0]*d[1]*d[2]*source->channels;
                if(!upload_volume_frame(slot,d,source->channels,source->samples.data()+base,error))return false;
                slot.frame=frame;
            }
        }
        VolumeConstants constants{
            {float(center.x-origin.x-size.x*.5),float(center.y-origin.y-size.y*.5),
             float(center.z-origin.z-size.z*.5),source->extinction},
            {float(1./size.x),float(1./size.y),float(1./size.z),live || source->channels==2 ? 1.F : 0.F},
            {float(d[0]),float(d[1]),float(d[2]),blend}
        };
        for(const auto& layer:source->transfer_layers) {
            constants.layers[constants.count++]={{layer.heat?1.F:0.F,layer.low,layer.high,layer.opacity},
                                                {layer.tint.x,layer.tint.y,layer.tint.z,layer.emission}};
        }
        // Keep the same 3D samplers bound for all following layer draws,
        // including a hidden volume used only as a material data source.
        context_->UpdateSubresource(volume_.constants.Get(),0,nullptr,&constants,0,0);
        context_->PSSetConstantBuffers(4,1,volume_.constants.GetAddressOf());
        context_->PSSetSamplers(3,1,volume_.sampler.GetAddressOf());
        ID3D11ShaderResourceView* fields[]{slots[0].view.Get(),slots[1].view.Get()};
        context_->PSSetShaderResources(27,2,fields);
        if(!source->visible)return true;
        context_->OMSetRenderTargets(1,scene_target_.GetAddressOf(),nullptr);
        context_->OMSetBlendState(ui_blend_state_.Get(),nullptr,0xffffffff);
        context_->IASetInputLayout(nullptr);
        context_->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        context_->VSSetShader(post_vertex_shader_.Get(),nullptr,0);
        context_->PSSetShader(volume_.shader.Get(),nullptr,0);
        context_->PSSetShaderResources(20,1,depth_resource_.GetAddressOf());
        context_->Draw(3,0);
        ++submitted_geometry_draws_;
        ++transparent_draws_;
        ID3D11ShaderResourceView* empty=nullptr;
        context_->PSSetShaderResources(20,1,&empty);
        return true;
    }
    void unbind_volume(){
        ID3D11SamplerState* no_sampler=nullptr;
        ID3D11Buffer* no_constants=nullptr;
        ID3D11ShaderResourceView* clear_fields[]{nullptr,nullptr};
        context_->PSSetShaderResources(27,2,clear_fields);
        context_->PSSetSamplers(3,1,&no_sampler);
        context_->PSSetConstantBuffers(4,1,&no_constants);
    }

    // Premultiplied source-over with alpha=0 for additive light.
    static void blend_screen_fx(XMFLOAT4& layer, const FxParticle& p, float opacity) {
        const float alpha=p.additive?0.f:opacity;
        const float keep=1.f-alpha;
        layer={float(p.color.x)*opacity+layer.x*keep, float(p.color.y)*opacity+layer.y*keep,
               float(p.color.z)*opacity+layer.z*keep, alpha+layer.w*keep};
    }

    // The OBJ importer expands faces to consecutive corners. Select a face
    // in rest space once per seed, so animation cannot reassign a particle
    // to a different limb. Mesh eviction also frees the cumulative areas.
    static bool prepare_formation_areas(GpuMesh& mesh) {
        if (!mesh.formation_areas.empty()) return true;
        const auto& corners=mesh.source_vertices;
        if (corners.empty() || corners.size()%3 || corners.size()!=mesh.index_count ||
            corners.size()!=mesh.source_position_indices.size()) return false;
        std::vector<double> areas;
        areas.reserve(corners.size()/3);
        double total=0.;
        for (std::size_t i=0; i<corners.size(); i+=3) {
            const auto a=XMLoadFloat3(&corners[i].position);
            const auto u=XMVectorSubtract(XMLoadFloat3(&corners[i+1].position),a);
            const auto v=XMVectorSubtract(XMLoadFloat3(&corners[i+2].position),a);
            total+=XMVectorGetX(XMVector3Length(XMVector3Cross(u,v)));
            areas.push_back(total);
        }
        if (!(total>0.) || !std::isfinite(total)) return false;
        mesh.formation_max_index=*std::max_element(mesh.source_position_indices.begin(),mesh.source_position_indices.end());
        mesh.formation_areas=std::move(areas);
        return true;
    }

    // This cache lasts for one draw pass. Distinct actor instances may share
    // one OBJ but have independent skin palettes and facial morph weights.
    struct FormationPose {
        const GpuMesh* rest{};
        const std::vector<Vertex>* vertices{};
        const CpuSkinData* skin{};
        const std::vector<Matrix4>* palette{};
        std::vector<Matrix4> fallback_palette;
        std::vector<XMFLOAT3> morphs;
        XMMATRIX model{};
        XMFLOAT3 groom{};
    };

    bool prepare_formation(const World& world, const std::vector<PreparedDraw>& draws,
                           EntityId id, FormationPose& pose, std::string& error) {
        const auto draw=std::lower_bound(draws.begin(),draws.end(),id,
            [](const PreparedDraw& row, EntityId target){ return row.entity<target; });
        if (draw==draws.end() || draw->entity!=id || !draw->mesh) {
            error="Particle formation target has no resident OBJ mesh: "+std::to_string(id);
            return false;
        }
        const auto& material=*draw->material;
        const auto asset=world.assets.find(material.mesh_asset);
        auto rest=mesh_cache_.find(material.mesh_asset);
        if (asset==world.assets.end() || asset->second.source.extension()!=L".obj" ||
            rest==mesh_cache_.end() || !prepare_formation_areas(rest->second) ||
            draw->mesh->source_vertices.size()!=rest->second.source_vertices.size()) {
            error="Particle formation needs a nondegenerate OBJ surface: "+material.mesh_asset;
            return false;
        }
        pose.rest=&rest->second;
        pose.vertices=&draw->mesh->source_vertices;
        pose.model=transform_matrix(*draw->transform,current_render_origin_);
        if (normalized_name(material.surface_role)=="hair") {
            const auto& v=material.groom_displacement;
            pose.groom={v.x,v.y,v.z};
        }
        const auto& binding=material.skin_binding;
        if (binding.empty()) return true;
        const auto frame=draw->mesh->cpu_skin_frames.find(binding);
        if (frame!=draw->mesh->cpu_skin_frames.end() && frame->second.frame==frame_index_ &&
            frame->second.vertices.size()==pose.vertices->size()) {
            pose.vertices=&frame->second.vertices;
            return true;
        }
        const auto found=world.skin_bindings.find(binding);
        if (found==world.skin_bindings.end()) {
            error="Unknown skin binding: "+binding;
            return false;
        }
        const auto& skin=found->second;
        if (const auto* uploaded=uploaded_palette(skin); uploaded && !uploaded->matrices.empty()) {
            pose.palette=&uploaded->matrices;
        } else if (!build_skin_matrix_palette(world,binding,pose.fallback_palette,error)) return false;
        pose.skin=&cpu_skin_data(world,skin);
        if (!pose.skin->valid || rest->second.formation_max_index>=pose.skin->rest_positions.size() ||
            (pose.palette ? pose.palette->size() : pose.fallback_palette.size())!=skin.joint_ids.size() ||
            draw->mesh!=pose.rest) {
            error="Particle formation has incompatible skin data: "+binding;
            return false;
        }
        pose.morphs=morph_offsets(world,skin,pose.skin->rest_positions.size(),true);
        return true;
    }

    struct FormationSurface {
        std::vector<FormationPose> parts;
        std::vector<double> areas;
    };

    bool prepare_surface(const World& world,const std::vector<PreparedDraw>& draws,EntityId target,
                         FormationSurface& surface,std::string& error) {
        auto add=[&](EntityId part) {
            auto& pose=surface.parts.emplace_back();
            if (!prepare_formation(world,draws,part,pose,error)) return false;
            const auto prior=surface.areas.empty()?0.:surface.areas.back();
            surface.areas.push_back(prior+pose.rest->formation_areas.back());
            return true;
        };
        if (!add(target)) return false;
        // Character sections can have separate skin bindings and material slots.
        // Use stable draw order and rest areas. Never collect unrelated held items.
        if (world.renderables.at(target).skin_binding.empty()) return true;
        for (const auto& draw:draws) {
            const auto attachment=world.attachments.find(draw.entity);
            if (attachment==world.attachments.end() || attachment->second.parent!=target) continue;
            const auto role=world.roles.find(draw.entity);
            if (role!=world.roles.end() && role->second=="character_surface_component" &&
                !draw.material->skin_binding.empty() && draw.mesh && !add(draw.entity)) return false;
        }
        return true;
    }

    // Cache only the immutable rest triangle, never a pose or particle lifetime.
    // Mesh eviction clears these identities. Reordering particles, sections or
    // targets simply causes a miss whenever their distribution or pick changes.
    struct FormationFace {
        const std::vector<double>* distribution{};
        double pick{};
        std::size_t corner{};
        std::array<std::uint32_t,3> source{};
        XMFLOAT4 position{};
    };
    std::vector<FormationFace> formation_faces_;

    static XMVECTOR sample_formation(const FormationSurface& surface, std::uint32_t seed, FormationFace& sample) {
        // Hash independent draws from the particle seed. Half-bin offsets
        // keep the area query strictly below the final cumulative value.
        auto random=[&seed]() {
            std::uint32_t x=(seed+=0x9e3779b9u);
            x=(x^(x>>16))*0x7feb352du;
            x=(x^(x>>15))*0x846ca68bu;
            return (double(x^(x>>16))+.5)/4294967296.;
        };
        const auto pick=random()*surface.areas.back();
        const auto part=std::size_t(std::upper_bound(surface.areas.begin(),surface.areas.end(),pick)-surface.areas.begin());
        const auto& pose=surface.parts[part];
        const auto& areas=pose.rest->formation_areas;
        const auto local=pick-(part ? surface.areas[part-1] : 0.);
        if (sample.distribution!=&areas || sample.pick!=local) {
            const auto end=std::min(local,std::nextafter(areas.back(),0.));
            const auto face=std::upper_bound(areas.begin(),areas.end(),end);
            sample.distribution=&areas;
            sample.pick=local;
            sample.corner=3*std::size_t(face-areas.begin());
            for (std::size_t i=0;i<3;++i)
                sample.source[i]=pose.rest->source_position_indices[sample.corner+i];
        }
        const auto point=[&pose,&sample](std::size_t i) {
            const auto& vertex=(*pose.vertices)[sample.corner+i];
            XMFLOAT3 p;
            if (pose.skin) {
                const auto source=sample.source[i];
                const auto delta=pose.morphs.empty()?XMFLOAT3{}:pose.morphs[source];
                const auto& matrices=pose.palette?*pose.palette:pose.fallback_palette;
                if (!skin_position(*pose.skin,source,delta,matrices,p)) p=vertex.position;
            } else p=vertex.position;
            if (!pose.groom.x && !pose.groom.y && !pose.groom.z) return XMLoadFloat3(&p);
            const float v=std::clamp(vertex.uv.y,0.f,1.f);
            return XMVectorMultiplyAdd(XMVectorReplicate(v*v),XMLoadFloat3(&pose.groom),XMLoadFloat3(&p));
        };
        // Reflect the upper half of the unit square for uniform barycentrics.
        float u=float(random()),v=float(random());
        if (u+v>1.f) {u=1.f-u;v=1.f-v;}
        return XMVector3TransformCoord(XMVectorBaryCentric(point(0),point(1),point(2),u,v),pose.model);
    }

    bool draw_particles(const World& world, const std::vector<PreparedDraw>& draws,
                        XMMATRIX vp, XMMATRIX projection, std::string& error) {
        std::optional<std::unordered_map<EntityId,FormationSurface>> formations;
        std::size_t sampled_end=0;
        const float sx=XMVectorGetX(projection.r[0]), sy=XMVectorGetY(projection.r[1]);
        const auto& origin=current_render_origin_;
        const std::size_t limit=std::min(maximum_fx_particles,world.fx_particles.size());
        fx_rows_.clear();
        fx_order_.clear();
        bool needs_sort=false;
        for (std::size_t i=0; i<limit; ++i) {
            const auto& p=world.fx_particles[i];
            const float opacity=float(std::clamp(p.opacity,0.,1.));
            if (!(opacity>0)) continue;
            if (p.renderer==FxRenderer::flash || p.renderer==FxRenderer::vignette) {
                blend_screen_fx(p.renderer==FxRenderer::flash?fx_flash_:fx_vignette_,p,opacity);
                continue;
            }
            const float radius=float(p.size)*.5f;
            if (!(radius>0)) continue;
            GpuFxParticle row{};
            const auto& pos=p.position;
            auto relative=XMVectorSet(float(pos.x-origin.x),float(pos.y-origin.y),float(pos.z-origin.z),1.f);
            if (p.form_weight!=0.f) {
                if (!p.form_target || !(p.form_weight>0.f && p.form_weight<=1.f)) {
                    error="Invalid particle formation weight or missing target.";
                    return false;
                }
                if (i>=sampled_end) {
                    if (!formations) formations.emplace();
                    auto [pose,inserted]=formations->try_emplace(p.form_target);
                    if (inserted && !prepare_surface(world,draws,p.form_target,pose->second,error)) return false;
                    // Evaluate contiguous particles against one immutable pose in
                    // parallel. Keep culling, blending and draw order sequential.
                    sampled_end=i+1;
                    while (sampled_end<limit && world.fx_particles[sampled_end].form_target==p.form_target &&
                           world.fx_particles[sampled_end].form_weight>0.f) ++sampled_end;
                    if (formation_faces_.size()<sampled_end) formation_faces_.resize(sampled_end);
                    const auto& surface=pose->second;
                    render_jobs_.parallel_for(sampled_end-i,512,[&](std::size_t begin,std::size_t end) {
                        for (auto j=i+begin;j<i+end;++j) {
                            auto& sample=formation_faces_[j];
                            XMStoreFloat4(&sample.position,sample_formation(surface,world.fx_particles[j].form_seed,sample));
                        }
                    });
                }
                const auto target=XMLoadFloat4(&formation_faces_[i].position);
                if (XMVector3IsNaN(target) || XMVector3IsInfinite(target)) {
                    error="Nonfinite particle formation position on entity "+std::to_string(p.form_target);
                    return false;
                }
                relative=XMVectorLerp(relative,target,p.form_weight);
            }
            XMStoreFloat4(&row.clip,XMVector4Transform(relative,vp));
            const auto& c=row.clip;
            if (!(c.w>near_clip_ && c.w<far_clip_)) continue;
            const bool streak=p.renderer==FxRenderer::streak;
            const bool beam=p.renderer==FxRenderer::beam;
            const float extent=beam ? radius+float(std::hypot(p.segment.x,p.segment.y,p.segment.z))*.5f :
                                radius*(streak?14.f:1.f);
            if (std::abs(c.x)>c.w+extent*sx || std::abs(c.y)>c.w+extent*sy) continue;
            if (streak || beam) {
                const auto& v=beam ? p.segment : p.velocity;
                XMFLOAT4 d;
                XMStoreFloat4(&d,XMVector4Transform(XMVectorSet(float(v.x),float(v.y),float(v.z),0),vp));
                // Project the tangent of the path, including motion towards the camera.
                row.motion={(d.x-c.x*d.w/c.w)/sx,(d.y-c.y*d.w/c.w)/sy};
            } else if (p.rotation!=0.) {
                row.motion={float(std::cos(p.rotation)),float(std::sin(p.rotation))};
            }
            row.radius=radius;
            row.flags=(streak?1U:0U)|(p.renderer==FxRenderer::light?2U:0U)|
                      (p.additive?4U:0U)|(p.soft?8U:0U)|(beam?16U:0U)|(p.rotation!=0.?32U:0U);
            row.color={float(p.color.x),float(p.color.y),float(p.color.z),opacity};
            needs_sort|=!p.additive;
            fx_rows_.push_back(row);
        }
        if (fx_rows_.empty()) return true;
        if (needs_sort && fx_rows_.size()>1) {
            // Sort compact keys. Source order breaks ties at identical depth.
            fx_order_.reserve(fx_rows_.size());
            for (UINT i=0; i<fx_rows_.size(); ++i) fx_order_.emplace_back(-fx_rows_[i].clip.w,i);
            std::sort(fx_order_.begin(),fx_order_.end());
        }
        if (fx_capacity_<fx_rows_.size()) {
            std::size_t capacity=256;
            while (capacity<fx_rows_.size()) capacity*=2;
            ComPtr<ID3D11Buffer> buffer;
            ComPtr<ID3D11ShaderResourceView> resource;
            if (!create_structured_buffer(std::vector<GpuFxParticle>(capacity),true,buffer,resource)) {
                error="Failed to allocate particle buffer.";
                return false;
            }
            fx_data_=std::move(buffer);
            fx_resource_=std::move(resource);
            fx_capacity_=capacity;
        }
        D3D11_MAPPED_SUBRESOURCE mapped{};
        if (FAILED(context_->Map(fx_data_.Get(),0,D3D11_MAP_WRITE_DISCARD,0,&mapped))) {
            error="Failed to upload particle batch.";
            return false;
        }
        if (fx_order_.empty()) {
            std::memcpy(mapped.pData,fx_rows_.data(),fx_rows_.size()*sizeof(GpuFxParticle));
        } else {
            auto* dst=static_cast<GpuFxParticle*>(mapped.pData);
            for (auto key:fx_order_) *dst++=fx_rows_[key.second];
        }
        context_->Unmap(fx_data_.Get(),0);
        context_->OMSetRenderTargets(1,scene_target_.GetAddressOf(),nullptr);
        context_->OMSetBlendState(ui_blend_state_.Get(),nullptr,0xffffffff);
        context_->IASetInputLayout(nullptr);
        context_->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        context_->VSSetShader(fx_vertex_shader_.Get(),nullptr,0);
        context_->VSSetConstantBuffers(2,1,sky_constants_.GetAddressOf());
        context_->VSSetShaderResources(26,1,fx_resource_.GetAddressOf());
        context_->PSSetShader(fx_shader_.Get(),nullptr,0);
        context_->PSSetShaderResources(20,1,depth_resource_.GetAddressOf());
        context_->Draw(UINT(fx_rows_.size())*6,0);
        ++submitted_geometry_draws_;
        ++transparent_draws_;
        ++fx_draws_;
        fx_count_=fx_rows_.size();
        ID3D11ShaderResourceView* empty=nullptr;
        context_->VSSetShaderResources(26,1,&empty);
        context_->PSSetShaderResources(20,1,&empty);
        context_->OMSetBlendState(nullptr,nullptr,0xffffffff);
        return true;
    }

    bool draw_ground_marks(const World& world, std::string& error) {
        // Allocate on first contact only. One discard upload keeps the transient
        // batch independent of entity meshes, shadows and temporal velocities.
        if (!track_data_) {
            ComPtr<ID3D11Buffer> buffer;
            ComPtr<ID3D11ShaderResourceView> resource;
            if (!create_structured_buffer(std::vector<GpuGroundMark>(maximum_ground_tracks),
                                          true, buffer, resource)) {
                error = "Failed to allocate ground track buffer.";
                return false;
            }
            track_data_ = std::move(buffer);
            track_resource_ = std::move(resource);
        }
        D3D11_MAPPED_SUBRESOURCE upload{};
        if (FAILED(context_->Map(track_data_.Get(), 0, D3D11_MAP_WRITE_DISCARD, 0, &upload))) {
            error = "Failed to upload ground tracks.";
            return false;
        }
        auto* rows = static_cast<GpuGroundMark*>(upload.pData);
        const auto& tracks = world.ground_tracks;
        UINT count = 0;
        // Preserve creation order so fresh pigment covers old impressions.
        const std::size_t first = tracks.size() - std::min(tracks.size(), maximum_ground_tracks);
        for (std::size_t i = first; i < tracks.size(); ++i) {
            const auto& mark = tracks[i];
            if (!(mark.width > 0. && mark.length > 0. && mark.opacity > 0.)) continue;
            const float sign = mark.shape == TrackShape::tire ? 0.f :
                               mark.shape == TrackShape::left_foot ? 1.f : -1.f;
            const float depth = mark.transfer ? 0.f : float(std::clamp(mark.depth_m / .035, 0., 1.));
            const float sheen = mark.kind == GroundKind::ice || mark.kind == GroundKind::wet_paint ? 1.f :
                                mark.kind == GroundKind::mud ? .45f : 0.f;
            const auto& p = mark.center;
            const auto& origin = current_render_origin_;
            rows[count++] = {
                {float(p.x - origin.x), float(p.y - origin.y), float(p.z - origin.z), float(mark.width)},
                {float(mark.forward.x), float(mark.forward.y), float(mark.forward.z), float(mark.length)},
                {float(mark.normal.x), float(mark.normal.y), float(mark.normal.z), float(mark.tread_phase)},
                {float(mark.color.x), float(mark.color.y), float(mark.color.z), float(mark.opacity)},
                {sign, depth, sheen, float(std::clamp(mark.slip, 0., 1.))}
            };
        }
        context_->Unmap(track_data_.Get(), 0);
        if (!count) return true;

        // Read the opaque depth surface as an SRV, never as a writable DSV.
        // The caller rebinds the normal camera outputs for glass and weather.
        context_->OMSetRenderTargets(1, scene_target_.GetAddressOf(), nullptr);
        context_->OMSetBlendState(transparent_blend_state_.Get(), nullptr, 0xffffffff);
        context_->IASetInputLayout(nullptr);
        context_->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        context_->VSSetShader(track_vertex_shader_.Get(), nullptr, 0);
        context_->VSSetConstantBuffers(2, 1, sky_constants_.GetAddressOf());
        context_->VSSetShaderResources(25, 1, track_resource_.GetAddressOf());
        context_->PSSetShader(track_shader_.Get(), nullptr, 0);
        context_->PSSetShaderResources(20, 1, depth_resource_.GetAddressOf());
        context_->Draw(6 * count, 0);
        ++submitted_geometry_draws_;
        ++transparent_draws_;
        ID3D11ShaderResourceView* none = nullptr;
        context_->VSSetShaderResources(25, 1, &none);
        context_->PSSetShaderResources(20, 1, &none);
        context_->OMSetBlendState(nullptr, nullptr, 0xffffffff);
        return true;
    }

    void resolve_light_transfer(){
        // Resolve current opaque positions and color before sky, transparency,
        // weather, temporal filtering and HUD. No readback or scene redraw.
        context_->OMSetRenderTargets(1,lit_.target.GetAddressOf(),nullptr);
        context_->IASetInputLayout(nullptr);
        context_->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        context_->VSSetShader(post_vertex_shader_.Get(),nullptr,0);
        context_->PSSetShader(transfer_shader_.Get(),nullptr,0);
        context_->PSSetShaderResources(7,1,scene_resource_.GetAddressOf());
        context_->PSSetShaderResources(20,1,depth_resource_.GetAddressOf());
        ID3D11ShaderResourceView* data[]={receivers_.resource.Get(),gloss_.resource.Get()};
        context_->PSSetShaderResources(22,2,data);
        context_->Draw(3,0);
        ID3D11ShaderResourceView* empty[2]={};
        context_->PSSetShaderResources(7,1,empty);
        context_->PSSetShaderResources(20,1,empty);
        context_->PSSetShaderResources(22,2,empty);
        scene_texture_.Swap(lit_.texture);
        scene_resource_.Swap(lit_.resource);
        scene_target_.Swap(lit_.target);
    }

    bool create_frame_resources(float scale,std::string& error,int authored_width=0,int authored_height=0){
        receivers_={};gloss_={};lit_={};
        if(width_<1||height_<1)return false;
        context_->OMSetRenderTargets(0,nullptr,nullptr);
        scene_texture_.Reset();scene_target_.Reset();scene_resource_.Reset();
        motion_texture_.Reset();motion_target_.Reset();motion_resource_.Reset();
        depth_texture_.Reset();depth_view_.Reset();depth_resource_.Reset();
        D3D11_TEXTURE2D_DESC history_desc{};
        if(history_texture_[0])history_texture_[0]->GetDesc(&history_desc);
        const bool reuse_history=temporal_enabled_&&history_texture_[0]&&history_texture_[1]&&
            history_target_[0]&&history_target_[1]&&history_resource_[0]&&history_resource_[1]&&
            history_desc.Width==static_cast<UINT>(width_)&&history_desc.Height==static_cast<UINT>(height_);
        if(!reuse_history){
            for(int index=0;index<2;++index){history_texture_[index].Reset();history_target_[index].Reset();history_resource_[index].Reset();}
            history_valid_=false;history_index_=0;
        }
        current_render_scale_=std::clamp(scale,0.01F,1.0F);
        render_width_=authored_width>0?std::clamp(authored_width,1,width_):
            std::max(1,static_cast<int>(std::lround(width_*current_render_scale_)));
        render_height_=authored_height>0?std::clamp(authored_height,1,height_):
            std::max(1,static_cast<int>(std::lround(height_*current_render_scale_)));
        current_render_scale_=std::min(float(render_width_)/float(std::max(1,width_)),
                                       float(render_height_)/float(std::max(1,height_)));
        if(!create_render_texture(render_width_,render_height_,DXGI_FORMAT_R16G16B16A16_FLOAT,scene_texture_,scene_target_,scene_resource_)||
           (temporal_enabled_&&!create_render_texture(render_width_,render_height_,DXGI_FORMAT_R16G16_FLOAT,motion_texture_,motion_target_,motion_resource_))||
           (temporal_enabled_&&!reuse_history&&(!create_render_texture(width_,height_,DXGI_FORMAT_R16G16B16A16_FLOAT,history_texture_[0],history_target_[0],history_resource_[0])||
                             !create_render_texture(width_,height_,DXGI_FORMAT_R16G16B16A16_FLOAT,history_texture_[1],history_target_[1],history_resource_[1])))){
            error="Temporal render-target allocation failed.";return false;
        }
        if(temporal_enabled_&&!reuse_history)++history_allocations_;
        D3D11_TEXTURE2D_DESC depth{};depth.Width=render_width_;depth.Height=render_height_;depth.MipLevels=depth.ArraySize=1;
        depth.Format=DXGI_FORMAT_R24G8_TYPELESS;depth.SampleDesc.Count=1;
        depth.BindFlags=D3D11_BIND_DEPTH_STENCIL|D3D11_BIND_SHADER_RESOURCE;
        D3D11_DEPTH_STENCIL_VIEW_DESC dsv{};
        dsv.Format=DXGI_FORMAT_D24_UNORM_S8_UINT;dsv.ViewDimension=D3D11_DSV_DIMENSION_TEXTURE2D;
        D3D11_SHADER_RESOURCE_VIEW_DESC srv{};
        srv.Format=DXGI_FORMAT_R24_UNORM_X8_TYPELESS;srv.ViewDimension=D3D11_SRV_DIMENSION_TEXTURE2D;
        srv.Texture2D.MipLevels=1;
        if(FAILED(device_->CreateTexture2D(&depth,nullptr,&depth_texture_))||
           FAILED(device_->CreateDepthStencilView(depth_texture_.Get(),&dsv,&depth_view_))||
           FAILED(device_->CreateShaderResourceView(depth_texture_.Get(),&srv,&depth_resource_))){
            error="Internal depth-target allocation failed.";return false;
        }
        error.clear();return true;
    }
    bool create_shadow_resource(UINT size,ComPtr<ID3D11Texture2D>& texture,
                                ComPtr<ID3D11DepthStencilView>& view,
                                ComPtr<ID3D11ShaderResourceView>& resource){
        D3D11_TEXTURE2D_DESC desc{};desc.Width=size;desc.Height=size;desc.MipLevels=1;desc.ArraySize=1;
        desc.Format=DXGI_FORMAT_R32_TYPELESS;desc.SampleDesc.Count=1;
        desc.BindFlags=D3D11_BIND_DEPTH_STENCIL|D3D11_BIND_SHADER_RESOURCE;
        if(FAILED(device_->CreateTexture2D(&desc,nullptr,&texture)))return false;
        D3D11_DEPTH_STENCIL_VIEW_DESC dsv{};dsv.Format=DXGI_FORMAT_D32_FLOAT;
        dsv.ViewDimension=D3D11_DSV_DIMENSION_TEXTURE2D;
        if(FAILED(device_->CreateDepthStencilView(texture.Get(),&dsv,&view)))return false;
        D3D11_SHADER_RESOURCE_VIEW_DESC srv{};srv.Format=DXGI_FORMAT_R32_FLOAT;
        srv.ViewDimension=D3D11_SRV_DIMENSION_TEXTURE2D;srv.Texture2D.MipLevels=1;
        return SUCCEEDED(device_->CreateShaderResourceView(texture.Get(),&srv,&resource));
    }
    bool create_spot_shadow_array(){
        D3D11_TEXTURE2D_DESC desc{};desc.Width=1024;desc.Height=1024;desc.MipLevels=1;desc.ArraySize=4;
        desc.Format=DXGI_FORMAT_R32_TYPELESS;desc.SampleDesc.Count=1;
        desc.BindFlags=D3D11_BIND_DEPTH_STENCIL|D3D11_BIND_SHADER_RESOURCE;
        if(FAILED(device_->CreateTexture2D(&desc,nullptr,&spot_shadow_texture_)))return false;
        for(UINT slot=0;slot<spot_shadow_views_.size();++slot){
            D3D11_DEPTH_STENCIL_VIEW_DESC dsv{};dsv.Format=DXGI_FORMAT_D32_FLOAT;
            dsv.ViewDimension=D3D11_DSV_DIMENSION_TEXTURE2DARRAY;
            dsv.Texture2DArray.MipSlice=0;dsv.Texture2DArray.FirstArraySlice=slot;
            dsv.Texture2DArray.ArraySize=1;
            if(FAILED(device_->CreateDepthStencilView(spot_shadow_texture_.Get(),&dsv,&spot_shadow_views_[slot])))return false;
        }
        D3D11_SHADER_RESOURCE_VIEW_DESC srv{};srv.Format=DXGI_FORMAT_R32_FLOAT;
        srv.ViewDimension=D3D11_SRV_DIMENSION_TEXTURE2DARRAY;srv.Texture2DArray.MipLevels=1;
        srv.Texture2DArray.ArraySize=4;
        return SUCCEEDED(device_->CreateShaderResourceView(spot_shadow_texture_.Get(),&srv,&spot_shadow_srv_));
    }
    bool create_point_shadow_array(){
        D3D11_TEXTURE2D_DESC desc{};desc.Width=128;desc.Height=128;desc.MipLevels=1;desc.ArraySize=6;
        desc.Format=DXGI_FORMAT_R32_TYPELESS;desc.SampleDesc.Count=1;
        desc.BindFlags=D3D11_BIND_DEPTH_STENCIL|D3D11_BIND_SHADER_RESOURCE;
        if(FAILED(device_->CreateTexture2D(&desc,nullptr,&point_shadow_texture_)))return false;
        for(UINT face=0;face<point_shadow_views_.size();++face){
            D3D11_DEPTH_STENCIL_VIEW_DESC dsv{};dsv.Format=DXGI_FORMAT_D32_FLOAT;
            dsv.ViewDimension=D3D11_DSV_DIMENSION_TEXTURE2DARRAY;
            dsv.Texture2DArray.MipSlice=0;dsv.Texture2DArray.FirstArraySlice=face;
            dsv.Texture2DArray.ArraySize=1;
            if(FAILED(device_->CreateDepthStencilView(point_shadow_texture_.Get(),&dsv,&point_shadow_views_[face])))return false;
        }
        D3D11_DEPTH_STENCIL_VIEW_DESC array_dsv{};array_dsv.Format=DXGI_FORMAT_D32_FLOAT;
        array_dsv.ViewDimension=D3D11_DSV_DIMENSION_TEXTURE2DARRAY;
        array_dsv.Texture2DArray.MipSlice=0;array_dsv.Texture2DArray.ArraySize=6;
        if(FAILED(device_->CreateDepthStencilView(point_shadow_texture_.Get(),&array_dsv,&point_shadow_array_view_)))return false;
        D3D11_SHADER_RESOURCE_VIEW_DESC srv{};srv.Format=DXGI_FORMAT_R32_FLOAT;
        srv.ViewDimension=D3D11_SRV_DIMENSION_TEXTURE2DARRAY;srv.Texture2DArray.MipLevels=1;
        srv.Texture2DArray.ArraySize=6;
        return SUCCEEDED(device_->CreateShaderResourceView(point_shadow_texture_.Get(),&srv,&point_shadow_srv_));
    }
    bool create_shadow(std::string& error){
        if(!create_shadow_resource(2048,shadow_texture_,shadow_view_,shadow_srv_)||
           !create_spot_shadow_array()||!create_point_shadow_array()){
            error="Shadow-map allocation failed.";return false;
        }
        return true;
    }
    UINT bind_geometry(GpuMesh* mesh=nullptr){UINT stride=sizeof(Vertex),offset=0;context_->IASetInputLayout(layout_.Get());ID3D11Buffer* vertices_buffer=mesh?mesh->vertices.Get():vertex_buffer_.Get();if(mesh&&mesh->cpu_skin_active){const auto cached=mesh->cpu_skin_frames.find(mesh->skin_binding_id);if(cached!=mesh->cpu_skin_frames.end()&&cached->second.gpu_vertices&&cached->second.gpu_frame==frame_index_)vertices_buffer=cached->second.gpu_vertices.Get();}context_->IASetVertexBuffers(0,1,&vertices_buffer,&stride,&offset);context_->IASetIndexBuffer(mesh?mesh->indices.Get():index_buffer_.Get(),mesh?DXGI_FORMAT_R32_UINT:DXGI_FORMAT_R16_UINT,0);context_->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);context_->VSSetConstantBuffers(0,1,constants_.GetAddressOf());context_->PSSetConstantBuffers(0,1,constants_.GetAddressOf());return mesh?mesh->index_count:static_cast<UINT>(std::size(indices));}
    XMMATRIX transform_matrix(const Transform& transform,const WorldVector3& origin)const{
        const float x = XMConvertToRadians(transform.rotation.x);
        const float y = XMConvertToRadians(transform.rotation.y);
        const float z = XMConvertToRadians(transform.rotation.z);
        const auto rotation = transform.use_physics_rotation
            ? XMMatrixRotationX(x) * XMMatrixRotationY(y) * XMMatrixRotationZ(z)
            : XMMatrixRotationRollPitchYaw(x, y, z);
        return XMMatrixScaling(transform.scale.x,transform.scale.y,transform.scale.z)*
               rotation*
               XMMatrixTranslation(static_cast<float>(transform.position.x-origin.x),static_cast<float>(transform.position.y-origin.y),static_cast<float>(transform.position.z-origin.z));
    }
    static std::string normalized_name(std::string value){
        std::transform(value.begin(),value.end(),value.begin(),[](unsigned char character){return static_cast<char>(std::tolower(character));});
        return value;
    }
    static float lighting_model_code(const std::string& value){
        const auto mode=normalized_name(value);
        if(mode=="stylized"||mode=="stylized_pbr")return 1.0F;
        if(mode=="toon"||mode=="toony"||mode=="cel")return 2.0F;
        if(mode=="unlit"||mode=="flat")return 3.0F;
        return 0.0F;
    }
    static float gi_mode_code(const std::string& value){
        const auto mode=normalized_name(value);
        if(mode=="off"||mode=="none")return 0.0F;
        if(mode=="hemisphere"||mode=="sky")return 1.0F;
        return 2.0F;
    }
    static float shading_model_code(const std::string& value){
        const auto model=normalized_name(value);
        if(model=="subsurface"||model=="subsurface_profile"||model=="skin")return 1.0F;
        if(model=="clear_coat"||model=="clearcoat")return 2.0F;
        if(model=="cloth")return 3.0F;
        if(model=="hair")return 4.0F;
        if(model=="unlit")return 5.0F;
        if(model=="eye")return 6.0F;
        if(model=="eye_cornea"||model=="cornea")return 7.0F;
        if(model=="thin_translucent")return 8.0F;
        return 0.0F;
    }
    void update_constants(const Transform& transform,const Transform& previous_transform,const Renderable& material,
                          XMMATRIX vp,XMMATRIX previous_vp,XMMATRIX lvp,XMVECTOR eye,
                          const Renderable* geometry_owner=nullptr){
        const Renderable& geometry=geometry_owner?*geometry_owner:material;
        const XMMATRIX world=transform_matrix(transform,current_render_origin_);
        const XMMATRIX previous_world=transform_matrix(previous_transform,previous_render_origin_);
        auto* c=map_constants<Constants>(constants_.Get(),"draw");
        XMStoreFloat4x4(&c->world,XMMatrixTranspose(world));XMStoreFloat4x4(&c->view_projection,XMMatrixTranspose(vp));
        XMStoreFloat4x4(&c->light_view_projection,XMMatrixTranspose(lvp));
        for(std::size_t slot=0;slot<c->spot_shadow_view_projection.size();++slot)
            XMStoreFloat4x4(&c->spot_shadow_view_projection[slot],XMMatrixTranspose(current_spot_shadow_view_projections_[slot]));
        for(std::size_t face=0;face<c->point_shadow_view_projection.size();++face)
            XMStoreFloat4x4(&c->point_shadow_view_projection[face],XMMatrixTranspose(current_point_shadow_view_projections_[face]));
        XMStoreFloat4x4(&c->previous_world,XMMatrixTranspose(previous_world));
        XMStoreFloat4x4(&c->previous_view_projection,XMMatrixTranspose(previous_vp));
        c->base_metallic={material.base_color.x,material.base_color.y,material.base_color.z,material.metallic};
        c->light_roughness={current_sun_.direction.x,current_sun_.direction.y,current_sun_.direction.z,material.roughness};
        c->sun_color_intensity={current_sun_.color.x,current_sun_.color.y,current_sun_.color.z,current_sun_.intensity};
        XMStoreFloat4(&c->camera,eye);
        XMFLOAT3 eye_position{};XMStoreFloat3(&eye_position,eye);
        const double lod_dx=(transform.position.x-current_render_origin_.x)-eye_position.x;
        const double lod_dy=(transform.position.y-current_render_origin_.y)-eye_position.y;
        const double lod_dz=(transform.position.z-current_render_origin_.z)-eye_position.z;
        const auto surface_lod=resolve_character_surface_lod(
            material,std::sqrt(lod_dx*lod_dx+lod_dy*lod_dy+lod_dz*lod_dz));
        const float light_mode=lighting_model_code(current_render_settings_.lighting_model);
        const float model=shading_model_code(surface_lod.shading_model);
        c->environment={current_environment_intensity_,light_mode,
                        gi_mode_code(current_render_settings_.global_illumination),current_render_settings_.indirect_intensity};
        c->sky={current_render_settings_.sky_color.x,current_render_settings_.sky_color.y,current_render_settings_.sky_color.z,
                current_probe_available_?(current_global_probe_?1.0F:2.0F):0.0F};
        c->grid_origin=material.surface_role=="metric_grid"?grid_origin_:XMFLOAT4{};
        if(material.surface_role=="pixel_tile"||material.surface_role=="tile")c->grid_origin.w=-grid_origin_.w;
        c->ground={current_render_settings_.ground_color.x,current_render_settings_.ground_color.y,current_render_settings_.ground_color.z,0};
        c->style={std::max(2.0F,current_render_settings_.toon_bands),std::max(0.0F,current_render_settings_.rim_intensity),
                  current_sun_.casts_shadow?1.0F:0.0F,std::max(1.0F,current_sun_.angular_radius_degrees/0.266F)};
        c->material_surface={model,surface_lod.subsurface_weight,
                             material.clear_coat,material.sheen};
        // Keep retro, traditional PBR and character draws on their original path.
        // Preparing these constants once per draw avoids per-fragment IOR and aspect work.
        XMFLOAT4 plane{}, load{};
        if(geometry.tire_deflection>0 && geometry.tire_radius>0 && grid_origin_.w>0){
            const auto& up=geometry.tire_up;
            const double length=std::sqrt(up.x*up.x+up.y*up.y+up.z*up.z);
            if(length>1e-6){
                const auto deflection=std::min(geometry.tire_deflection,geometry.tire_radius*0.25);
                plane={float(up.x/length),float(up.y/length),float(up.z/length),
                       float((geometry.tire_radius-deflection)/grid_origin_.w)};
                load={float(deflection/grid_origin_.w),float(grid_origin_.w/geometry.tire_radius),0,0};
            }
        }
        c->tire_plane=plane;
        c->tire_load=load;
        const auto& glow=material.emissive_radiance;
        c->emissive_radiance={glow.x,glow.y,glow.z,0};
        c->hard_surface={};
        if(!current_render_settings_.integer_scale && light_mode==0.0F &&
           material.character_surface_quality.empty() &&
           (model==0.0F || model==2.0F || model==8.0F || (model==3.0F && material.surface_detail)) &&
           (model==8.0F || material.clear_coat>0 || material.anisotropy!=0 || material.ior!=1.5F)){
            const float grain=std::clamp(material.anisotropy,-1.0F,1.0F);
            const float aspect=std::sqrt(1.0F-0.9F*std::abs(grain));
            const float eta=std::clamp(material.ior,1.0F,2.5F);
            const float reflection=(eta-1.0F)/(eta+1.0F);
            c->hard_surface={grain<0 ? 1.0F/aspect : aspect,reflection*reflection,
                             std::clamp(material.clear_coat,0.0F,1.0F),
                             std::clamp(material.clear_coat_roughness,0.045F,1.0F)};
        }
        c->subsurface_color={material.subsurface_color.x,material.subsurface_color.y,
                             material.subsurface_color.z,
                             normalized_name(surface_lod.shading_model)=="hair"?material.anisotropy:material.clear_coat_roughness};
        c->character_surface0={surface_lod.transmission,material.ior,material.pupil_radius,material.limbus_strength};
        c->character_surface1={surface_lod.iris_parallax,surface_lod.caustic_strength,
                               surface_lod.micro_normal_strength,surface_lod.detail_normal_strength};
        const bool character_profile=!material.character_surface_quality.empty()&&!material.skin_binding.empty();
        const bool skin_detail=character_profile&&material.surface_role=="skin"&&
            (material.authored_micro_normal_strength>0||material.authored_detail_normal_strength>0);
        c->character_surface2={surface_lod.wrinkle_forehead_weight,surface_lod.wrinkle_eye_weight,
                               surface_lod.wrinkle_mouth_weight,skin_detail?1.0F:0.0F};
        c->character_surface3={material.skin_primary_specular,material.skin_secondary_specular,
                               material.skin_secondary_roughness,character_profile?1.0F:0.0F};
        c->bounce_position_radius=current_bounce_positions_;c->bounce_color_intensity=current_bounce_colors_;
        const XMFLOAT3 local_center{static_cast<float>(transform.position.x-current_render_origin_.x),
                                    static_cast<float>(transform.position.y-current_render_origin_.y),
                                    static_cast<float>(transform.position.z-current_render_origin_.z)};
        for(std::size_t index=0;index<current_bounce_count_;++index){const auto& source=current_bounce_positions_[index];
            const float dx=source.x-local_center.x,dy=source.y-local_center.y,dz=source.z-local_center.z;
            if(dx*dx+dy*dy+dz*dz<1.0e-6F)c->bounce_color_intensity[index].w=0.0F;
        }
        c->bounce_settings={static_cast<float>(current_bounce_count_),0,0,0};
        c->local_light_position_range=current_local_light_positions_;
        c->local_light_direction_type=current_local_light_directions_;
        c->local_light_color_intensity=current_local_light_colors_;
        c->local_light_cone=current_local_light_cones_;
        c->local_light_settings={static_cast<float>(current_local_light_count_),
                                 static_cast<float>(current_spot_shadow_count_),0,0};
        c->point_shadow_position_range=current_point_shadow_position_range_;
        c->point_shadow_settings={current_point_shadow_enabled_?1.0F:0.0F,0,0,0};
        const float groom_enabled = normalized_name(geometry.surface_role)=="hair" ? 1.0F : 0.0F;
        c->groom_displacement={geometry.groom_displacement.x,geometry.groom_displacement.y,
                               geometry.groom_displacement.z,groom_enabled};
        c->groom_previous_displacement={geometry.groom_previous_displacement.x,
                                        geometry.groom_previous_displacement.y,
                                        geometry.groom_previous_displacement.z,groom_enabled};
        context_->Unmap(constants_.Get(),0);
    }
    XMFLOAT4 project_focus(const World& world, const XMMATRIX& view_projection,
                          const D3D11_VIEWPORT& viewport) const {
        if (!world.hud_focus) return {};
        const auto it = world.transforms.find(world.hud_focus);
        if (it == world.transforms.end()) return {};
        const auto& p = it->second.position;
        const auto relative = XMVectorSet(static_cast<float>(p.x - current_render_origin_.x),
                                          static_cast<float>(p.y - current_render_origin_.y),
                                          static_cast<float>(p.z - current_render_origin_.z), 1.0F);
        XMFLOAT4 clip;
        XMStoreFloat4(&clip, XMVector4Transform(relative, view_projection));
        if (!(clip.w > 0 && clip.z >= 0 && clip.z <= clip.w)) return {};
        const auto scale = std::clamp(height_ / 720.0F, 0.9F, 2.5F);
        return {viewport.TopLeftX + (1.0F + clip.x / clip.w) * 0.5F * viewport.Width,
                viewport.TopLeftY + (1.0F - clip.y / clip.w) * 0.5F * viewport.Height,
                14.0F * scale, 1.1F * scale};
    }

    void update_post_constants(const World& world, const XMFLOAT4& focus_ring){
        const auto& settings=world.render_settings;
        auto* constants=map_constants<PostConstants>(post_constants_.Get(),"post-process");
        constants->focus_ring = focus_ring;
        constants->flash=fx_flash_;
        constants->vignette=fx_vignette_;
        constants->look={
            settings.tone_mapper=="filmic"?1.0F:(settings.tone_mapper=="linear"?2.0F:0.0F),
            static_cast<float>(settings.palette_limit),settings.ordered_dithering?1.0F:0.0F,
            std::clamp(settings.contact_occlusion,0.0F,1.0F),
        };
        const float radius=0.32F/std::max(0.00001F,static_cast<float>(world.simulation_settings.meters_per_world_unit));
        const float focal=0.5F*render_height_/std::tan(XMConvertToRadians(active_fov(world))*0.5F);
        const float depth_factor=far_clip_/(far_clip_-near_clip_);
        constants->camera_depth={near_clip_*depth_factor,depth_factor,radius,radius*focal};
        constants->temporal={1.0F/render_width_,1.0F/render_height_,history_valid_&&temporal_enabled_?1.0F:0.0F,0.9F};
        constants->display={
            1.0F/(temporal_enabled_?width_:render_width_),1.0F/(temporal_enabled_?height_:render_height_),
            std::clamp(settings.sharpness,0.0F,1.0F),
            std::clamp(settings.vignette_intensity,0.0F,1.0F),
        };
        constants->grading={
            std::clamp(settings.bloom_intensity,0.0F,2.0F),
            std::clamp(settings.bloom_threshold,0.0F,16.0F),
            std::clamp(settings.color_saturation,0.0F,2.0F),
            std::clamp(settings.color_contrast,0.25F,2.0F),
        };
        context_->Unmap(post_constants_.Get(),0);context_->PSSetConstantBuffers(1,1,post_constants_.GetAddressOf());
    }
    void update_sky_constants(XMMATRIX view_projection,XMVECTOR eye,double seconds,bool panorama,XMMATRIX projection){
        const XMMATRIX inverse_view_projection=XMMatrixInverse(nullptr,view_projection);
        D3D11_MAPPED_SUBRESOURCE mapped{};context_->Map(sky_constants_.Get(),0,D3D11_MAP_WRITE_DISCARD,0,&mapped);auto* constants=static_cast<SkyConstants*>(mapped.pData);
        XMStoreFloat4x4(&constants->inverse_view_projection,XMMatrixTranspose(inverse_view_projection));XMStoreFloat4(&constants->camera,eye);
        constants->sun_direction_radius={current_sun_.direction.x,current_sun_.direction.y,current_sun_.direction.z,current_sun_.angular_radius_degrees};
        constants->sun_color_intensity={current_sun_.color.x,current_sun_.color.y,current_sun_.color.z,current_sun_.intensity};
        const auto& s=current_render_settings_;
        const float strength=s.weather=="clear"?0.0F:std::clamp(s.weather_intensity,0.0F,1.0F);
        const bool snow=s.weather=="snow";
        const float rain=s.weather=="rain"?strength:0.0F;
        const float fog=s.distance_fog+strength*(s.weather=="mist"?0.085F:(snow?0.034F:0.025F));
        const float metres=std::max(1e-6F,grid_origin_.w);
        constants->sky={s.sky_color.x,s.sky_color.y,s.sky_color.z,s.sky_lighting?1.0F:0.0F};
        constants->sky_map={panorama?1.0F:0.0F,s.skybox_rotation/360.0F,s.environment_intensity,s.reflection_strength};
        constants->air={fog,strength,std::max(rain,s.surface_wetness),snow?strength:0.0F};
        constants->shelter=roof_center_;
        constants->ground_snow={snow_cover_,0,0,0};
        // Keep wrapping coordinates small even after origin rebasing or long sessions.
        auto wrap=[](double value){return static_cast<float>(std::fmod(value,24.0));};
        constants->precipitation={wrap(seconds*s.wind_speed),wrap(-seconds*(snow?1.65:14.0)),metres,
                                  1.0F/static_cast<float>(std::max(1,render_height_))};
        constants->weather_origin={wrap(current_render_origin_.x*metres),wrap(current_render_origin_.y*metres),
                                   wrap(current_render_origin_.z*metres),float(render_height_)/float(std::max(1,render_width_))};
        XMStoreFloat4x4(&constants->weather_view_projection,XMMatrixTranspose(view_projection));
        constants->view_size={float(render_width_),float(render_height_),1.0F/render_width_,1.0F/render_height_};
        constexpr float depth_scale=far_clip_/(far_clip_-near_clip_);
        constants->fx_projection={XMVectorGetX(projection.r[0]),XMVectorGetY(projection.r[1]),
                                  near_clip_*depth_scale,depth_scale};
        constants->transport={trace_reflections_?s.reflection_strength*s.indirect_intensity:0,
                              trace_bounce_?s.dynamic_gi_intensity*s.indirect_intensity:0,
                              std::max(s.dynamic_gi_distance,0.001F),
                              float(std::clamp(s.maximum_dynamic_gi_sources,0,8))};
        constants->ground={current_render_settings_.ground_color.x,current_render_settings_.ground_color.y,current_render_settings_.ground_color.z,s.wind_speed};
        constants->atmosphere={current_render_settings_.atmosphere_density,current_render_settings_.atmospheric_haze,current_render_settings_.horizon_falloff,current_render_settings_.pixel_sky?1.0F:0.0F};
        constants->clouds={
            std::clamp(current_render_settings_.cloud_coverage,0.0F,1.0F),
            current_render_settings_.realistic_sky?std::clamp(current_render_settings_.cloud_density,0.0F,2.0F):0.0F,
            std::clamp(current_render_settings_.cloud_scale,0.1F,8.0F),
            static_cast<float>(seconds*std::clamp(s.cloud_speed,0.0F,1.0F)),
        };
        constants->horizon={current_render_settings_.horizon_color.x,current_render_settings_.horizon_color.y,current_render_settings_.horizon_color.z,0};
        context_->Unmap(sky_constants_.Get(),0);context_->PSSetConstantBuffers(2,1,sky_constants_.GetAddressOf());
    }
    bool is_builtin_cube(const World& world,const Renderable& material)const{
        if(material.mesh_asset.empty()||material.mesh_asset=="builtin:cube")return true;
        const auto asset=world.assets.find(material.mesh_asset);
        return asset!=world.assets.end()&&
               asset->second.source.filename()==std::filesystem::path(L"builtin:cube");
    }
    static float cube_radius(const Transform& transform){
        return 0.8660255F*std::max({std::abs(transform.scale.x),std::abs(transform.scale.y),std::abs(transform.scale.z)});
    }
    bool render_sphere(const Transform& transform,const GpuMesh* mesh,XMVECTOR& center,float& radius)const{
        if(!mesh||!mesh->bounds_valid)return false;
        const XMFLOAT3 local=mesh->bounds_center;
        center=XMVector3TransformCoord(XMVectorSet(local.x,local.y,local.z,1),
                                       transform_matrix(transform,current_render_origin_));
        const float largest_scale=std::max({std::abs(transform.scale.x),std::abs(transform.scale.y),std::abs(transform.scale.z)});
        radius=mesh->bounds_radius*largest_scale+0.01F;
        return std::isfinite(radius)&&std::isfinite(XMVectorGetX(center))&&
               std::isfinite(XMVectorGetY(center))&&std::isfinite(XMVectorGetZ(center));
    }
    bool sphere_intersects_camera_frustum(XMVECTOR bounds_center,float radius,XMMATRIX view,float fov_degrees,float aspect)const{
        const XMVECTOR center=XMVector3TransformCoord(bounds_center,view);
        const float x=XMVectorGetX(center),y=XMVectorGetY(center),z=XMVectorGetZ(center);
        if(!std::isfinite(radius)||!std::isfinite(x)||!std::isfinite(y)||!std::isfinite(z)||
           !std::isfinite(fov_degrees)||!std::isfinite(aspect)||aspect<=0)return true;
        if(z+radius<0.05F||z-radius>5000.0F)return false;
        const float tan_y=std::tan(XMConvertToRadians(fov_degrees)*0.5F),tan_x=tan_y*aspect;
        if(!std::isfinite(tan_x)||tan_x<=0)return true;
        // The margin covers a sphere against each side plane plus temporal
        // projection jitter and float rounding at the boundary.
        const float margin=radius+0.1F;
        const float jitter_distance=std::max(0.0F,z)*2.0F;
        return std::abs(x)<=z*tan_x+margin*std::sqrt(1.0F+tan_x*tan_x)+
                            jitter_distance*tan_x/float(std::max(1,render_width_))&&
               std::abs(y)<=z*tan_y+margin*std::sqrt(1.0F+tan_y*tan_y)+
                            jitter_distance*tan_y/float(std::max(1,render_height_));
    }
    bool cube_intersects_camera_frustum(const Transform& transform,XMMATRIX view,float fov_degrees,float aspect)const{
        const float radius=cube_radius(transform);
        const XMVECTOR center=XMVector3TransformCoord(
            XMVectorSet(static_cast<float>(transform.position.x-current_render_origin_.x),
                        static_cast<float>(transform.position.y-current_render_origin_.y),
                        static_cast<float>(transform.position.z-current_render_origin_.z),1),view);
        const float x=XMVectorGetX(center),y=XMVectorGetY(center),z=XMVectorGetZ(center);
        if(!std::isfinite(radius)||!std::isfinite(x)||!std::isfinite(y)||!std::isfinite(z)||
           !std::isfinite(fov_degrees)||!std::isfinite(aspect)||aspect<=0)return true;
        if(z+radius<0.05F||z-radius>5000.0F)return false;
        const float tan_y=std::tan(XMConvertToRadians(fov_degrees)*0.5F),tan_x=tan_y*aspect;
        if(!std::isfinite(tan_x)||tan_x<=0)return true;
        const float margin=radius+0.1F;
        const float jitter_distance=std::max(0.0F,z)*2.0F;
        return std::abs(x)<=z*tan_x+margin*std::sqrt(1.0F+tan_x*tan_x)+
                            jitter_distance*tan_x/float(std::max(1,render_width_))&&
               std::abs(y)<=z*tan_y+margin*std::sqrt(1.0F+tan_y*tan_y)+
                            jitter_distance*tan_y/float(std::max(1,render_height_));
    }
    bool sphere_intersects_shadow_volume(XMVECTOR bounds_center,float radius,XMMATRIX light_view)const{
        const XMVECTOR center=XMVector3TransformCoord(bounds_center,light_view);
        const float x=XMVectorGetX(center),y=XMVectorGetY(center),z=XMVectorGetZ(center);
        if(!std::isfinite(radius)||!std::isfinite(x)||!std::isfinite(y)||!std::isfinite(z))return true;
        return x+radius>=-30.0F&&x-radius<=30.0F&&
               y+radius>=-30.0F&&y-radius<=30.0F&&
               z+radius>=0.1F&&z-radius<=100.0F;
    }
    bool cube_intersects_shadow_volume(const Transform& transform,XMMATRIX light_view)const{
        const float radius=cube_radius(transform);
        const XMVECTOR center=XMVector3TransformCoord(
            XMVectorSet(static_cast<float>(transform.position.x-current_render_origin_.x),
                        static_cast<float>(transform.position.y-current_render_origin_.y),
                        static_cast<float>(transform.position.z-current_render_origin_.z),1),light_view);
        const float x=XMVectorGetX(center),y=XMVectorGetY(center),z=XMVectorGetZ(center);
        if(!std::isfinite(radius)||!std::isfinite(x)||!std::isfinite(y)||!std::isfinite(z))return true;
        return x+radius>=-30.0F&&x-radius<=30.0F&&
               y+radius>=-30.0F&&y-radius<=30.0F&&
               z+radius>=0.1F&&z-radius<=100.0F;
    }
    bool point_shadow_in_range(const PreparedDraw& item)const{
        XMVECTOR center{};float radius{};
        if(item.mesh){
            if(!render_sphere(*item.transform,item.mesh,center,radius))return true;
        }else{
            radius=cube_radius(*item.transform);
            center=XMVectorSet(
                static_cast<float>(item.transform->position.x-current_render_origin_.x),
                static_cast<float>(item.transform->position.y-current_render_origin_.y),
                static_cast<float>(item.transform->position.z-current_render_origin_.z),1);
        }
        const XMVECTOR light=XMVectorSet(current_point_shadow_position_range_.x,
                                         current_point_shadow_position_range_.y,
                                         current_point_shadow_position_range_.z,1);
        const float distance=XMVectorGetX(XMVector3Length(XMVectorSubtract(center,light)));
        return distance-radius<=current_point_shadow_position_range_.w;
    }
    ComPtr<ID3D11Texture2D> roof_texture_;
    ComPtr<ID3D11DepthStencilView> roof_view_;
    ComPtr<ID3D11ShaderResourceView> roof_resource_;
    float snow_cover_{};
    XMFLOAT4 roof_center_{};
    std::size_t roof_stamp_{};
    bool roof_valid_{};

    // An overhead depth pass covers nearby opaque architecture, even when
    // its roof is outside the camera frustum. Do not treat a rig as a roof.
    bool prepare_weather_shelter(const World& world,const std::vector<PreparedDraw>& draws,
                                 XMVECTOR eye,std::string& error){
        const auto& s=world.render_settings;
        if(!s.weather_shelter || (snow_cover_<=0 && s.surface_wetness<=0 &&
           (s.weather_intensity<=0 || (s.weather!="rain" && s.weather!="snow")))){
            roof_resource_.Reset();roof_view_.Reset();roof_texture_.Reset();
            roof_valid_=false;roof_center_={};return true;
        }
        if(!roof_resource_ && !create_shadow_resource(512,roof_texture_,roof_view_,roof_resource_)){
            error="Cannot allocate the weather shelter depth map.";return false;
        }
        const float metres=std::max(1e-6F,grid_origin_.w);
        const auto snap=[metres](float x){return std::round(x*metres/4)*4/metres;};
        roof_center_={snap(XMVectorGetX(eye)),snap(XMVectorGetY(eye)),snap(XMVectorGetZ(eye)),1};
        const XMVECTOR center=XMLoadFloat4(&roof_center_);
        auto eligible=[&](const PreparedDraw& draw){
            if(draw.transparent||!draw.material->skin_binding.empty())return false;
            XMVECTOR bounds{};
            float radius{};
            if(!render_sphere(*draw.transform,draw.mesh,bounds,radius)){
                const auto& p=draw.transform->position;
                bounds=XMVectorSet(float(p.x-current_render_origin_.x),float(p.y-current_render_origin_.y),
                                   float(p.z-current_render_origin_.z),1);
                radius=cube_radius(*draw.transform);
            }
            const auto distance=XMVectorAbs(XMVectorSubtract(bounds,center));
            return XMVectorGetX(distance)<=radius+40/metres && XMVectorGetZ(distance)<=radius+40/metres &&
                   XMVectorGetY(distance)<=radius+64/metres;
        };
        std::size_t stamp=asset_cache_signature_;
        auto mix=[&](auto v){stamp^=std::hash<decltype(v)>{}(v)+0x9e3779b9+(stamp<<6)+(stamp>>2);};
        mix(metres);mix(roof_center_.x);mix(roof_center_.y);mix(roof_center_.z);
        mix(current_render_origin_.x);mix(current_render_origin_.y);mix(current_render_origin_.z);
        for(const auto& draw:draws)if(eligible(draw)){
            const auto& t=*draw.transform;
            mix(draw.entity);mix(draw.mesh);mix(t.position.x);mix(t.position.y);mix(t.position.z);
            mix(t.scale.x);mix(t.scale.y);mix(t.scale.z);mix(t.rotation.x);mix(t.rotation.y);mix(t.rotation.z);
        }
        if(roof_valid_&&stamp==roof_stamp_)return true;
        const auto top=XMVectorAdd(center,XMVectorSet(0,64/metres,0,0));
        const auto view=XMMatrixLookAtLH(top,center,XMVectorSet(0,0,1,0));
        const auto projection=XMMatrixOrthographicLH(80/metres,80/metres,0,128/metres);
        D3D11_VIEWPORT viewport{0,0,512,512,0,1};
        context_->RSSetViewports(1,&viewport);
        context_->OMSetRenderTargets(0,nullptr,roof_view_.Get());
        context_->ClearDepthStencilView(roof_view_.Get(),D3D11_CLEAR_DEPTH,1,0);
        context_->VSSetShader(shadow_shader_.Get(),nullptr,0);context_->PSSetShader(nullptr,nullptr,0);
        for(const auto& draw:draws)if(eligible(draw)){
            bind_skinning(world,draw.material->skin_binding,draw.mesh);
            const UINT count=bind_geometry(draw.mesh);
            update_constants(*draw.transform,*draw.transform,*draw.material,
                             XMMatrixIdentity(),XMMatrixIdentity(),view*projection,XMVectorZero());
            context_->DrawIndexed(count,0,0);++submitted_shadow_draws_;unbind_skinning();
        }
        context_->OMSetRenderTargets(0,nullptr,nullptr);
        roof_stamp_=stamp;roof_valid_=true;
        return true;
    }

    void draw_shadow(const World& world,XMMATRIX lvp,const std::vector<PreparedDraw>& prepared){
        context_->ClearDepthStencilView(shadow_view_.Get(),D3D11_CLEAR_DEPTH,1,0);
        if(!current_sun_.casts_shadow)return;
        context_->OMSetRenderTargets(0,nullptr,shadow_view_.Get());context_->RSSetState(shadow_rasterizer_.Get());
        D3D11_VIEWPORT viewport{0,0,2048,2048,0,1};context_->RSSetViewports(1,&viewport);
        context_->VSSetShader(shadow_shader_.Get(),nullptr,0);context_->PSSetShader(nullptr,nullptr,0);
        for(const auto& item:prepared){
            if(!item.shadow_visible || !item.casts_shadow())continue;
            const auto& material=*item.material;
            const auto& transform=*item.transform;
            GpuMesh* mesh=item.mesh;
            bind_skinning(world,material.skin_binding,mesh);
            if(!skinning_error_.empty())return;
            const UINT count=bind_geometry(mesh);
            update_constants(transform,transform,material,XMMatrixIdentity(),XMMatrixIdentity(),lvp,XMVectorZero());
            context_->DrawIndexed(count,0,0);++submitted_shadow_draws_;unbind_skinning();
        }
        context_->RSSetState(default_rasterizer_.Get());
    }
    void draw_spot_shadow(const World& world,const std::vector<PreparedDraw>& prepared){
        if(current_spot_shadow_count_==0)return;
        context_->RSSetState(shadow_rasterizer_.Get());
        D3D11_VIEWPORT viewport{0,0,1024,1024,0,1};context_->RSSetViewports(1,&viewport);
        context_->VSSetShader(shadow_shader_.Get(),nullptr,0);context_->PSSetShader(nullptr,nullptr,0);
        for(std::size_t slot=0;slot<current_spot_shadow_count_;++slot){
            context_->ClearDepthStencilView(spot_shadow_views_[slot].Get(),D3D11_CLEAR_DEPTH,1,0);
            context_->OMSetRenderTargets(0,nullptr,spot_shadow_views_[slot].Get());
            for(const auto& item:prepared){
                if(!item.casts_shadow())continue;
                const auto& material=*item.material;const auto& transform=*item.transform;GpuMesh* mesh=item.mesh;
                bind_skinning(world,material.skin_binding,mesh);if(!skinning_error_.empty())return;
                const UINT count=bind_geometry(mesh);
                update_constants(transform,transform,material,XMMatrixIdentity(),XMMatrixIdentity(),
                                 current_spot_shadow_view_projections_[slot],XMVectorZero());
                context_->DrawIndexed(count,0,0);++submitted_shadow_draws_;unbind_skinning();
            }
        }
        context_->RSSetState(default_rasterizer_.Get());
    }
    void draw_point_shadow(const World& world,const std::vector<PreparedDraw>& prepared){
        if(!current_point_shadow_enabled_)return;
        context_->ClearDepthStencilView(point_shadow_array_view_.Get(),D3D11_CLEAR_DEPTH,1,0);
        context_->RSSetState(shadow_rasterizer_.Get());
        D3D11_VIEWPORT viewport{0,0,128,128,0,1};context_->RSSetViewports(1,&viewport);
        context_->OMSetRenderTargets(0,nullptr,point_shadow_array_view_.Get());
        context_->VSSetShader(point_shadow_vertex_shader_.Get(),nullptr,0);
        context_->GSSetShader(point_shadow_geometry_shader_.Get(),nullptr,0);
        context_->GSSetConstantBuffers(0,1,constants_.GetAddressOf());context_->PSSetShader(nullptr,nullptr,0);
        for(const auto& item:prepared){
            if(!item.casts_shadow()||!point_shadow_in_range(item))continue;
            const auto& material=*item.material;const auto& transform=*item.transform;GpuMesh* mesh=item.mesh;
            bind_skinning(world,material.skin_binding,mesh);if(!skinning_error_.empty())return;
            const UINT count=bind_geometry(mesh);
            update_constants(transform,transform,material,XMMatrixIdentity(),XMMatrixIdentity(),
                             XMMatrixIdentity(),XMVectorZero());
            context_->DrawIndexed(count,0,0);++submitted_shadow_draws_;unbind_skinning();
        }
        context_->GSSetShader(nullptr,nullptr,0);
        context_->RSSetState(default_rasterizer_.Get());
    }
    std::pair<std::string,float> reflection_environment(const World& world,const WorldVector3& position)const{
        const ReflectionProbe* selected=nullptr;
        double selected_distance=std::numeric_limits<double>::max();
        for(const auto& [entity,probe]:world.reflection_probes){
            const auto transform=world.transforms.find(entity);if(transform==world.transforms.end())continue;
            const double x=std::abs(position.x-transform->second.position.x)/std::max(0.001,static_cast<double>(probe.half_extents.x));
            const double y=std::abs(position.y-transform->second.position.y)/std::max(0.001,static_cast<double>(probe.half_extents.y));
            const double z=std::abs(position.z-transform->second.position.z)/std::max(0.001,static_cast<double>(probe.half_extents.z));
            if(x>1||y>1||z>1)continue;
            const double distance=x*x+y*y+z*z;
            if(!selected||probe.priority>selected->priority||(probe.priority==selected->priority&&distance<selected_distance)){
                selected=&probe;selected_distance=distance;
            }
        }
        if(selected&&!selected->environment_texture.empty())return {selected->environment_texture,selected->intensity};
        return {world.render_settings.environment_texture,world.render_settings.environment_intensity};
    }
    DirectionalLight active_sun(const World& world)const{
        DirectionalLight result{};result.intensity=0.0F;float best=-1.0F;
        for(const auto& [unused,light]:world.lights){static_cast<void>(unused);if(light.type==LightType::directional&&light.enabled&&light.intensity>best){result=light;best=light.intensity;}}
        return result;
    }
    void build_local_lights(const World& world,XMMATRIX camera_view,float fov,float aspect){
        current_local_light_count_=0;current_local_light_positions_.fill({0,0,0,0});
        current_local_light_directions_.fill({0,0,1,0});current_local_light_colors_.fill({0,0,0,0});
        current_local_light_cones_.fill({0,0,-1,0});
        current_spot_shadow_count_=0;
        current_spot_shadow_view_projections_.fill(XMMatrixIdentity());
        current_point_shadow_enabled_=false;current_point_shadow_view_projections_.fill(XMMatrixIdentity());
        current_point_shadow_face_views_.fill(XMMatrixIdentity());
        current_point_shadow_position_range_={0,0,0,0};
        struct Candidate{
            EntityId entity;XMFLOAT4 position,direction,color,cone;float score;
            float outer_cone_degrees;bool casts_shadow;
        };
        std::vector<Candidate> candidates;
        for(const auto& [entity,light]:world.lights){
            if(light.type==LightType::directional||!light.enabled||light.intensity<=0.0F)continue;
            const auto transform=world.transforms.find(entity);if(transform==world.transforms.end())continue;
            XMVECTOR direction=XMVector3TransformNormal(
                XMVectorSet(light.direction.x,light.direction.y,light.direction.z,0),
                XMMatrixRotationRollPitchYaw(
                    XMConvertToRadians(transform->second.rotation.x),
                    XMConvertToRadians(transform->second.rotation.y),
                    XMConvertToRadians(transform->second.rotation.z)));
            direction=XMVector3Normalize(direction);XMFLOAT3 authored_direction{};XMStoreFloat3(&authored_direction,direction);
            constexpr float radians=3.14159265358979323846F/180.0F;
            candidates.push_back({entity,
                {static_cast<float>(transform->second.position.x-current_render_origin_.x),
                 static_cast<float>(transform->second.position.y-current_render_origin_.y),
                 static_cast<float>(transform->second.position.z-current_render_origin_.z),light.range},
                {authored_direction.x,authored_direction.y,authored_direction.z,
                 light.type==LightType::spot?2.0F:1.0F},
                {light.color.x,light.color.y,light.color.z,light.intensity},
                {std::cos(light.inner_cone_degrees*radians),
                 std::cos(light.outer_cone_degrees*radians),-1,0},
                light.intensity*light.range,light.outer_cone_degrees,light.casts_shadow});
        }
        // Cull the influence sphere, never just its centre. An off-camera
        // lamp can illuminate a visible wall. Camera-relative coordinates
        // keep this conservative after a world origin shift.
        if(candidates.size()>current_local_light_positions_.size()){
            std::erase_if(candidates,[&](const Candidate& c){
                return !sphere_intersects_camera_frustum(XMLoadFloat4(&c.position),c.position.w,camera_view,fov,aspect);
            });
            // Prefer lights covering more of the view when the scene still
            // exceeds the hardware budget. Keep original ordering under it.
            if(candidates.size()>current_local_light_positions_.size()){
                for(auto& c:candidates){
                    const auto center=XMVector3TransformCoord(XMLoadFloat4(&c.position),camera_view);
                    const float distance2=XMVectorGetX(XMVector3LengthSq(center));
                    const float radius2=c.position.w*c.position.w;
                    c.score*=radius2/std::max(0.0001F,radius2+distance2);
                }
            }
        }
        std::sort(candidates.begin(),candidates.end(),[](const Candidate& left,const Candidate& right){
            if(left.score!=right.score)return left.score>right.score;return left.entity<right.entity;
        });
        current_local_light_count_=std::min(candidates.size(),current_local_light_positions_.size());
        for(std::size_t index=0;index<current_local_light_count_;++index){
            current_local_light_positions_[index]=candidates[index].position;
            current_local_light_directions_[index]=candidates[index].direction;
            current_local_light_colors_[index]=candidates[index].color;
            current_local_light_cones_[index]=candidates[index].cone;
            const auto& candidate=candidates[index];
            if(current_spot_shadow_count_<current_spot_shadow_view_projections_.size()&&
               candidate.casts_shadow&&candidate.direction.w>1.5F){
                const std::size_t slot=current_spot_shadow_count_++;
                const XMVECTOR position=XMVectorSet(candidate.position.x,candidate.position.y,candidate.position.z,1);
                const XMVECTOR direction=XMVector3Normalize(XMVectorSet(
                    candidate.direction.x,candidate.direction.y,candidate.direction.z,0));
                const XMVECTOR up=std::abs(XMVectorGetY(direction))>0.98F?
                    XMVectorSet(0,0,1,0):XMVectorSet(0,1,0,0);
                const XMMATRIX view=XMMatrixLookAtLH(position,XMVectorAdd(position,direction),up);
                const float field_of_view=std::clamp(candidate.outer_cone_degrees*2.0F,1.0F,175.0F);
                const XMMATRIX projection=XMMatrixPerspectiveFovLH(
                    XMConvertToRadians(field_of_view),1.0F,0.05F,std::max(0.1F,candidate.position.w));
                current_spot_shadow_view_projections_[slot]=view*projection;
                current_local_light_cones_[index].z=static_cast<float>(slot);
            }
            if(!current_point_shadow_enabled_&&candidate.casts_shadow&&candidate.direction.w<1.5F){
                const XMVECTOR position=XMVectorSet(candidate.position.x,candidate.position.y,candidate.position.z,1);
                const std::array<XMVECTOR,6> directions{
                    XMVectorSet(1,0,0,0),XMVectorSet(-1,0,0,0),XMVectorSet(0,1,0,0),
                    XMVectorSet(0,-1,0,0),XMVectorSet(0,0,1,0),XMVectorSet(0,0,-1,0)};
                const std::array<XMVECTOR,6> up{
                    XMVectorSet(0,1,0,0),XMVectorSet(0,1,0,0),XMVectorSet(0,0,-1,0),
                    XMVectorSet(0,0,1,0),XMVectorSet(0,1,0,0),XMVectorSet(0,1,0,0)};
                const XMMATRIX projection=XMMatrixPerspectiveFovLH(
                    XM_PIDIV2,1.0F,0.05F,std::max(0.1F,candidate.position.w));
                for(std::size_t face=0;face<directions.size();++face){
                    current_point_shadow_face_views_[face]=
                        XMMatrixLookAtLH(position,XMVectorAdd(position,directions[face]),up[face]);
                    current_point_shadow_view_projections_[face]=
                        current_point_shadow_face_views_[face]*projection;
                }
                current_point_shadow_position_range_=candidate.position;
                current_local_light_cones_[index].w=1.0F;
                current_point_shadow_enabled_=true;
            }
        }
    }
    void build_dynamic_gi_sources(const World& world){
        current_bounce_count_=0;current_bounce_positions_.fill({0,0,0,0});current_bounce_colors_.fill({0,0,0,0});
        if(trace_bounce_ || !current_render_settings_.dynamic_diffuse_gi ||
           current_render_settings_.dynamic_gi_intensity<=0||current_render_settings_.maximum_dynamic_gi_sources<=0)return;
        struct Candidate{XMFLOAT4 position;XMFLOAT4 color;float score;EntityId id;};
        std::vector<Candidate> candidates;
        for(const auto& [entity,material]:world.renderables){
            if(!world.entity_render_resident(entity))continue;
            const auto transform=world.transforms.find(entity);if(transform==world.transforms.end())continue;
            const auto& extent=transform->second.scale;
            const float x=std::abs(extent.x),y=std::abs(extent.y),z=std::abs(extent.z);
            const float scale=std::max({x,y,z});
            // A tiny proxy (including a shrinking particle) cannot reflect
            // as much sunlight as a wall. Measure the projected area of a
            // unit primitive in square metres. Imported mesh scales may be
            // unit conversions and are not measurements of their geometry.
            const float area=std::max({x*y,x*z,y*z})*grid_origin_.w*grid_origin_.w;
            const float coverage=area<1 && is_builtin_cube(world,material)?area:1.0F;
            if(coverage<=0)continue;
            const float strength=current_render_settings_.dynamic_gi_intensity*0.15F*coverage;
            Candidate candidate{
                {static_cast<float>(transform->second.position.x-current_render_origin_.x),static_cast<float>(transform->second.position.y-current_render_origin_.y),static_cast<float>(transform->second.position.z-current_render_origin_.z),std::max(scale*2.0F,current_render_settings_.dynamic_gi_distance*std::sqrt(coverage))},
                {material.base_color.x*current_sun_.color.x,material.base_color.y*current_sun_.color.y,material.base_color.z*current_sun_.color.z,strength*current_sun_.intensity},
                scale*scale*coverage*(material.base_color.x+material.base_color.y+material.base_color.z),entity,
            };candidates.push_back(candidate);
        }
        current_bounce_count_=std::min<std::size_t>({candidates.size(),current_bounce_positions_.size(),static_cast<std::size_t>(std::max(0,current_render_settings_.maximum_dynamic_gi_sources))});
        std::partial_sort(candidates.begin(),candidates.begin()+current_bounce_count_,candidates.end(),
            [](const Candidate& a,const Candidate& b){return a.score==b.score?a.id<b.id:a.score>b.score;});
        for(std::size_t index=0;index<current_bounce_count_;++index){current_bounce_positions_[index]=candidates[index].position;current_bounce_colors_[index]=candidates[index].color;}
    }
    static WorldVector3 render_origin_for(const WorldVector3& camera,const SimulationSettings& settings){
        const double threshold=std::max(1.0e-12,settings.render_origin_threshold_world_units);
        return {std::nearbyint(camera.x/threshold)*threshold,
                std::nearbyint(camera.y/threshold)*threshold,
                std::nearbyint(camera.z/threshold)*threshold};
    }
    EditorCamera editor_camera_{};
    bool use_editor_camera_{};
    ComPtr<ID3D11Texture2D> staging_;
    WorldVector3 active_camera(const World& world){if(use_editor_camera_)return editor_camera_.eye;for(const auto& [entity,camera]:world.cameras)if(camera.active&&world.transforms.contains(entity))return world.transforms.at(entity).position;return {0,4,-14};}
    WorldVector3 active_camera_target(const World& world){if(use_editor_camera_)return editor_camera_.target;for(const auto& [unused,camera]:world.cameras){static_cast<void>(unused);if(camera.active)return camera.look_at;}return {0,1,0};}
    float active_fov(const World& world){if(use_editor_camera_)return editor_camera_.vertical_fov;for(const auto& [unused,camera]:world.cameras){static_cast<void>(unused);if(camera.active)return camera.field_of_view_degrees;}return 55;}
    struct ComLifetime {
        bool initialized{false};
        ~ComLifetime(){if(initialized)CoUninitialize();}
    } com_lifetime_;
    int width_{},height_{},render_width_{},render_height_{};
    bool current_probe_available_{false},current_global_probe_{false};
    float current_environment_intensity_{1.0F},current_render_scale_{1.0F};
    DirectionalLight current_sun_{};RenderSettings current_render_settings_{};
    std::array<XMFLOAT4,8> current_bounce_positions_{},current_bounce_colors_{};std::size_t current_bounce_count_{0};
    std::array<XMFLOAT4,8> current_local_light_positions_{},current_local_light_directions_{},
        current_local_light_colors_{},current_local_light_cones_{};
    std::size_t current_local_light_count_{0};
    std::array<XMMATRIX,4> current_spot_shadow_view_projections_{
        XMMatrixIdentity(),XMMatrixIdentity(),XMMatrixIdentity(),XMMatrixIdentity()};
    std::size_t current_spot_shadow_count_{0};
    std::array<XMMATRIX,6> current_point_shadow_view_projections_{
        XMMatrixIdentity(),XMMatrixIdentity(),XMMatrixIdentity(),
        XMMatrixIdentity(),XMMatrixIdentity(),XMMatrixIdentity()};
    std::array<XMMATRIX,6> current_point_shadow_face_views_{
        XMMatrixIdentity(),XMMatrixIdentity(),XMMatrixIdentity(),
        XMMatrixIdentity(),XMMatrixIdentity(),XMMatrixIdentity()};
    XMFLOAT4 current_point_shadow_position_range_{};bool current_point_shadow_enabled_{false};
    static constexpr float near_clip_=0.05F,far_clip_=5000.0F;
    ComPtr<ID3D11ShaderResourceView> depth_resource_,palette_resource_;
    XMFLOAT4 grid_origin_{};
    WorldVector3 current_render_origin_{},previous_render_origin_{};bool previous_render_origin_valid_{false};
    bool history_valid_{false},previous_view_projection_valid_{false};int history_index_{0};XMMATRIX previous_view_projection_{};
    std::size_t history_allocations_{0};
    bool dynamic_resolution_active_{false},timing_started_{false},temporal_enabled_{false};float adaptive_render_scale_{1.0F},average_gpu_ms_{0.0F},average_gpu_work_ms_{0.0F};
    bool gpu_work_estimate_initialized_{false};
    bool vsync_{true};
    bool cpu_skinning_diagnostic_{false};
    bool measure_contacts_{false};
    bool measure_every_frame_{false};
    std::optional<MeshContactReport> mesh_contacts_;
    WalkSurfaceIndex contact_meshes_;
    float ui_scale_{1.0F};
    std::array<float,4> resolved_gpu_samples_ms_{};
    std::size_t resolved_gpu_sample_count_{0};
    std::size_t timing_cursor_{0},gpu_timing_samples_{0},timing_present_cursor_{std::numeric_limits<std::size_t>::max()};std::uint64_t frame_index_{0};std::array<GpuTimingFrame,4> gpu_timing_;
    std::size_t gpu_skinned_draws_{0},cpu_skinned_draws_{0};
    std::size_t gpu_morphed_draws_{0},gpu_morph_channels_{0},gpu_morph_influences_{0},
        gpu_morph_weight_updates_{0},gpu_morph_buffer_bytes_{0};
    float present_wall_ms_{0.0F},cpu_skin_wall_ms_{0.0F};
    float shadow_wall_ms_{0.0F},geometry_wall_ms_{0.0F},post_wall_ms_{0.0F};
    std::size_t submitted_geometry_draws_{0},submitted_shadow_draws_{0},transparent_draws_{0};
    JobSystem render_jobs_;
    std::size_t render_job_worker_count_{0};
    std::uint64_t render_jobs_submitted_{0},render_jobs_completed_{0};
    std::size_t visible_draws_{0},culled_draws_{0};
    float visibility_preparation_ms_{0.0F};
    std::uint64_t cpu_skin_jobs_submitted_{0},cpu_skin_jobs_completed_{0};
    std::size_t cpu_skin_source_vertices_{0},cpu_skin_render_vertices_{0};
    GpuAdapterInfo adapter_info_{};
    ComPtr<ID3D11Device> device_;ComPtr<ID3D11DeviceContext> context_;ComPtr<IDXGISwapChain> swap_chain_;
    ComPtr<ID3D12Device> d3d12_device_;ComPtr<ID3D12CommandQueue> d3d12_queue_;
    ComPtr<ID3D11On12Device> d3d11on12_device_;
    std::vector<ComPtr<ID3D11Resource>> wrapped_back_buffers_;
    std::vector<ComPtr<ID3D11Texture2D>> wrapped_back_textures_;
    std::vector<ComPtr<ID3D11RenderTargetView>> wrapped_back_targets_;
    UINT wrapped_back_index_{0};bool wrapped_back_acquired_{false};
    ComPtr<ID2D1Factory1> d2d_factory_;ComPtr<ID2D1RenderTarget> ui_target_;
    ComPtr<IWICBitmap> ui_bitmap_;
    ComPtr<ID2D1SolidColorBrush> ui_brush_;
    struct UiImageCacheEntry{
        ComPtr<IWICBitmap> decoded;
        ComPtr<ID2D1Bitmap> bitmap;
        std::filesystem::file_time_type modified{};
        std::uintmax_t size{0};
    };
    std::unordered_map<std::wstring,UiImageCacheEntry> ui_image_cache_;
    ComPtr<ID3D11Texture2D> ui_texture_;ComPtr<ID3D11ShaderResourceView> ui_resource_;
    std::string ui_content_key_;
    std::vector<std::string> ui_labels_;
    std::size_t ui_compositions_{0},ui_texture_creations_{0},ui_image_decodes_{0};
    std::vector<std::uint8_t> ui_pixels_;
    UiGlyphSurface ui_glyphs_;
    float ui_bitmap_ms_{0.0F},ui_draw_ms_{0.0F},ui_copy_ms_{0.0F},ui_text_ms_{0.0F},ui_blend_ms_{0.0F},ui_upload_ms_{0.0F};
    ComPtr<ID3D11BlendState> ui_blend_state_,transparent_blend_state_;
    ComPtr<ID3D11DepthStencilState> transparent_depth_state_;
    ComPtr<ID3D11VertexShader> track_vertex_shader_;
    ComPtr<ID3D11PixelShader> track_shader_;
    ComPtr<ID3D11Buffer> track_data_;
    ComPtr<ID3D11ShaderResourceView> track_resource_;
    ComPtr<ID3D11VertexShader> fx_vertex_shader_;
    ComPtr<ID3D11PixelShader> fx_shader_;
    ComPtr<ID3D11Buffer> fx_data_;
    ComPtr<ID3D11ShaderResourceView> fx_resource_;
    std::vector<GpuFxParticle> fx_rows_;
    std::vector<std::pair<float,UINT>> fx_order_;
    std::size_t fx_capacity_{},fx_draws_{},fx_count_{};
    XMFLOAT4 fx_flash_{},fx_vignette_{};
    ComPtr<ID3D11RenderTargetView> render_target_,display_target_,scene_target_,motion_target_;
    std::array<ComPtr<ID3D11RenderTargetView>,2> history_target_;
    ComPtr<ID3D11Texture2D> back_buffer_,display_texture_,depth_texture_,shadow_texture_,spot_shadow_texture_,point_shadow_texture_,scene_texture_,motion_texture_;
    std::array<ComPtr<ID3D11Texture2D>,2> history_texture_;
    ComPtr<ID3D11DepthStencilView> depth_view_,shadow_view_;
    std::array<ComPtr<ID3D11DepthStencilView>,4> spot_shadow_views_;
    std::array<ComPtr<ID3D11DepthStencilView>,6> point_shadow_views_;
    ComPtr<ID3D11DepthStencilView> point_shadow_array_view_;
    ComPtr<ID3D11ShaderResourceView> shadow_srv_,spot_shadow_srv_,point_shadow_srv_,white_texture_,normal_texture_,black_texture_,scene_resource_,motion_resource_;
    std::array<ComPtr<ID3D11ShaderResourceView>,2> history_resource_;
    ComPtr<ID3D11VertexShader> fiber_shader_;
    ComPtr<ID3D11VertexShader> vertex_shader_,shadow_shader_,point_shadow_vertex_shader_,post_vertex_shader_,precipitation_vertex_shader_;
    ComPtr<ID3D11GeometryShader> point_shadow_geometry_shader_;
    ComPtr<ID3D11PixelShader> receiver_shader_,transfer_shader_;
    ComPtr<ID3D11PixelShader> surface_shader_,surface_receiver_shader_;
    ComPtr<ID3D11Buffer> surface_constants_,layer_constants_;
    ComPtr<ID3D11PixelShader> layer_shader_;
    std::unordered_map<std::shared_ptr<const std::string>, ComPtr<ID3D11PixelShader>> custom_layer_shaders_;
    std::unordered_map<const MaterialLayer*,LayerField> layer_fields_;
    ComPtr<ID3D11PixelShader> pixel_shader_,temporal_shader_,display_shader_,atmosphere_shader_,ui_shader_,precipitation_shader_;
    RenderBackend requested_backend_{RenderBackend::automatic};
    ComPtr<ID3D11InputLayout> layout_;ComPtr<ID3D11Buffer> vertex_buffer_,index_buffer_,constants_,post_constants_,sky_constants_;
    std::array<ComPtr<ID3D11Buffer>,3> skin_modes_;
    ComPtr<ID3D11SamplerState> shadow_sampler_,material_sampler_,point_sampler_,panorama_sampler_;ComPtr<IWICImagingFactory> wic_;
    ComPtr<ID3D11RasterizerState> default_rasterizer_,shadow_rasterizer_,card_rasterizer_;
    std::array<std::unordered_map<std::string,ComPtr<ID3D11ShaderResourceView>>,2> texture_cache_;
    std::unordered_map<std::string,GpuMesh> mesh_cache_;
    std::deque<Transform> projectile_transforms_; // stable until the next visibility pass
    std::unordered_map<std::string,CpuSkinData> cpu_skin_cache_;
    std::unordered_map<std::string,std::vector<float>> inverse_bind_frame_cache_;
    std::size_t inverse_bind_reads_{0},inverse_bind_cache_hits_{0};
    std::string skinning_error_;
    std::unordered_map<std::string,GpuSkinStreams> gpu_skin_stream_cache_;
    std::unordered_map<std::string,GpuSkinData> gpu_skin_cache_;
    std::unordered_multimap<std::string,UploadedPalette> frame_palettes_;
    std::unordered_map<EntityId,Transform> previous_transforms_;
    std::size_t asset_cache_signature_{0U};
    std::uint64_t next_asset_cache_probe_frame_{0U};
    bool asset_cache_signature_valid_{false};
};

#else
class GpuRenderer::Implementation { public: explicit Implementation(RenderBackend requested):requested_(requested){}void set_vsync(bool enabled)noexcept{vsync_=enabled;}void set_cpu_skinning_diagnostic(bool)noexcept{}void set_ui_scale(float)noexcept{}bool initialize(void*,int,int,std::string& e){e="No native presentation backend is available on this platform build.";return false;}bool resize(int,int,std::string& e){return initialize(nullptr,0,0,e);}bool render(const World&,std::string& e,const std::filesystem::path*){return initialize(nullptr,0,0,e);}bool capture(const std::filesystem::path&,std::string& e){return initialize(nullptr,0,0,e);}bool ready()const noexcept{return false;}GpuRenderProfile profile()const noexcept{GpuRenderProfile result;result.vsync=vsync_;return result;}GpuAdapterInfo adapter_info()const{return {};}RenderBackend backend()const noexcept{return requested_==RenderBackend::automatic?RenderBackend::null_backend:requested_;}RenderBackendCapabilities capabilities()const{return {backend(),backend()==RenderBackend::metal?"Metal":backend()==RenderBackend::vulkan?"Vulkan":backend()==RenderBackend::d3d12?"Direct3D 12":"Null",backend()==RenderBackend::null_backend,false,false,false,false};}RenderBackend requested_;bool vsync_{true}; };
#endif

GpuRenderer::GpuRenderer(RenderBackend requested):implementation_(std::make_unique<Implementation>(requested)){}
GpuRenderer::~GpuRenderer()=default;
bool GpuRenderer::initialize(void* w,int x,int y,std::string& e){return implementation_->initialize(w,x,y,e);}bool GpuRenderer::resize(int x,int y,std::string& e){return implementation_->resize(x,y,e);}bool GpuRenderer::render(const World& w,std::string& e,const std::filesystem::path* p){return implementation_->render(w,e,p);}bool GpuRenderer::capture_bmp(const std::filesystem::path& p,std::string& e){return implementation_->capture(p,e);}bool GpuRenderer::ready()const noexcept{return implementation_->ready();}
#if defined(_WIN32)
void GpuRenderer::set_editor_camera(const EditorCamera* camera) noexcept {implementation_->set_editor_camera(camera);}
void GpuRenderer::set_mesh_contact_diagnostic(bool enabled, bool every_frame) noexcept {
    implementation_->set_mesh_contact_diagnostic(enabled, every_frame);
}
const MeshContactReport* GpuRenderer::mesh_contacts() const noexcept {return implementation_->mesh_contacts();}
void GpuRenderer::reset_scene() noexcept {implementation_->reset_scene();}
bool GpuRenderer::read_bgra(void* destination,std::size_t size,std::string& error){
    if(!destination){error="Missing frame destination.";return false;}
    return implementation_->capture({},error,destination,size);
}
#endif
void GpuRenderer::set_vsync(bool enabled)noexcept{implementation_->set_vsync(enabled);}
void GpuRenderer::set_cpu_skinning_diagnostic(bool enabled)noexcept{implementation_->set_cpu_skinning_diagnostic(enabled);}
void GpuRenderer::set_ui_scale(float scale)noexcept{implementation_->set_ui_scale(scale);}
GpuRenderProfile GpuRenderer::profile()const noexcept{return implementation_->profile();}
GpuAdapterInfo GpuRenderer::adapter_info()const{return implementation_->adapter_info();}
RenderBackend GpuRenderer::backend()const noexcept{return implementation_->backend();}
RenderBackendCapabilities GpuRenderer::capabilities()const{return implementation_->capabilities();}

}  // namespace tc::runtime
