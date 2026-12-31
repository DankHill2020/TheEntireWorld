#pragma once
// Adapter for Garden's existing D3D11 command stream. This is not a second,
// reduced renderer. All shaders, frame passes and readbacks use the same paths.
#include <filesystem>
#include <windows.h>
#include <d3d11.h>
#include <wrl/client.h>

namespace tc::runtime::vulkan {
inline std::filesystem::path directory() {
    wchar_t path[32768]{};
    const auto size=GetModuleFileNameW(nullptr,path,static_cast<DWORD>(std::size(path)));
    if(!size || size>=std::size(path)) return {};
    return std::filesystem::path(path).parent_path()/L"backends"/L"vulkan";
}

inline bool installed() {
#if defined(TC_OPTIONAL_DXVK)
    const auto root=directory();
    std::error_code error;
    return !root.empty() && std::filesystem::is_regular_file(root/L"dxgi.dll",error)
        && std::filesystem::is_regular_file(root/L"d3d11.dll",error);
#else
    return false;
#endif
}

inline bool activate(std::string& error) {
    // Imports remain bound for the life of this player process. Never switch
    // modules beneath an existing device, or look in the scene's directory.
    static const bool active=[]{
        if(!installed() || GetModuleHandleW(L"dxgi.dll") || GetModuleHandleW(L"d3d11.dll")) return false;
        const auto root=directory();
        // Do not leave driver logs beside the user's scene. Respect explicit diagnostics.
        if(!GetEnvironmentVariableW(L"DXVK_LOG_LEVEL",nullptr,0) &&
           !GetEnvironmentVariableW(L"DXVK_LOG_PATH",nullptr,0))
            SetEnvironmentVariableW(L"DXVK_LOG_LEVEL",L"none");
        const DWORD flags=LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR|LOAD_LIBRARY_SEARCH_SYSTEM32;
        return LoadLibraryExW((root/L"dxgi.dll").c_str(),nullptr,flags)!=nullptr &&
               LoadLibraryExW((root/L"d3d11.dll").c_str(),nullptr,flags)!=nullptr;
    }();
    if(!active) error=installed() ? "Vulkan needs a fresh player with the x64 DXVK runtime and a Vulkan driver."
        : "Install the optional Vulkan runtime under backends/vulkan beside tc_player.";
    return active;
}

// DXVK's public IDXGIVkInteropDevice. A native system D3D11 device cannot
// satisfy this query, even when a Vulkan overlay also loaded vulkan-1.dll.
inline bool is_device(ID3D11Device* device) {
    constexpr GUID interop{0xe2ef5fa5,0xdc21,0x4af7,{0x90,0xc4,0xf6,0x7e,0xf6,0xa0,0x93,0x23}};
    Microsoft::WRL::ComPtr<IUnknown> proof;
    return device && SUCCEEDED(device->QueryInterface(interop,reinterpret_cast<void**>(proof.GetAddressOf())));
}
} // namespace tc::runtime::vulkan
