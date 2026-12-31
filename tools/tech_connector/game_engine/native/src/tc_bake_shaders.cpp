// Host-side Windows tool. The player never loads writable cache files or needs
// a shader compiler at launch. Publish the generated header only after success.
#include "tc_runtime_shaders.h"

#include <charconv>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>

// Only the editor compiler sees source. Keep the layer ABI and all render
// target writes here, including motion, group coverage and finite HDR values.
static int compile_layer(bool mask_kernel=false) {
    using namespace tc::runtime::shaders;
    std::string body(std::istreambuf_iterator<char>{std::cin}, {});
    if (body.empty() || body.size()>32768 || body.find('#')!=std::string::npos) return 2;
    std::string source;
    if (mask_kernel) {
        // Keep interpolation, UV fallback, all surface shading and blending identical.
        // Only the validated scalar program is lowered to straight-line instructions.
        source=shader_source;
        const auto start=source.find("// GARDEN_MASK_BEGIN");
        const auto end=source.find("// GARDEN_MASK_END",start);
        if (start==std::string::npos || end==std::string::npos) return 2;
        source.replace(start,end-start,body+"\n");
        // A numeric annotation stays harmless on an older mask compiler.
        constexpr std::string_view prefix="// GardenSurface ";
        if(body.starts_with(prefix)){
            const auto nl=body.find('\n');
            if(nl==std::string::npos) return 2;
            int family{};
            const auto parsed=std::from_chars(body.data()+prefix.size(),body.data()+nl,family);
            if(parsed.ec!=std::errc{} || parsed.ptr!=body.data()+nl || family< -1 || family>255) return 2;
            source.insert(0,"#define GARDEN_COMPILED_PATTERN ("+std::to_string(family)+".0)\n");
        }
    } else source=shader_source+R"HLSL(
float4 GardenLayerEdit(float4 shaded, float2 uv, float3 positionWS, float3 normalWS,
                       float3 toEye, float seconds, float2 volume) {
#line 1 "GardenLayer"
)HLSL"+body+R"HLSL(
}
#line 1 "GardenLayerPass"
SurfaceOut PSAuthoredLayer(VSOut input) {
    float coverage=Coverage(input);
    clip(coverage-0.00001);
    float4 surface; float3 probe; float weight;
    SurfaceOut pixel=ShadePixel(input,maskDetailed!=0,surface,probe,weight);
    float4 value=GardenLayerEdit(pixel.color,input.uv,input.worldPosition+maskWorldOrigin,
        normalize(input.normal),normalize(cameraPosition.xyz-input.worldPosition),
        maskTime,SampleMaterialVolume(input.worldPosition));
    if(all(isfinite(value))) pixel.color=clamp(value,0,float4(65504,65504,65504,1));
    pixel.color.a*=coverage;
    return pixel;
}
)HLSL";
    ComPtr<ID3DBlob> code, diagnostics;
    if (FAILED(D3DCompile(source.data(),source.size(),"GardenLayer",nullptr,nullptr,
            mask_kernel?"PSLayer":"PSAuthoredLayer","ps_5_0",
            D3DCOMPILE_ENABLE_STRICTNESS | (mask_kernel?D3DCOMPILE_SKIP_OPTIMIZATION:0),
            0,&code,&diagnostics))) {
        if(diagnostics) std::cerr << static_cast<const char*>(diagnostics->GetBufferPointer());
        return 1;
    }
    const auto* bytes=static_cast<const unsigned char*>(code->GetBufferPointer());
    constexpr char hex[]="0123456789abcdef";
    std::string result(code->GetBufferSize()*2,'0');
    for (size_t i=0;i<code->GetBufferSize();++i) {
        result[2*i]=hex[bytes[i]>>4];
        result[2*i+1]=hex[bytes[i]&15];
    }
    std::cout << result;
    return std::cout ? 0 : 3;
}


int main(int argc, char** argv) {
    if (argc==3 && std::string(argv[1])=="--mask" && std::string(argv[2])=="--stdin")
        return compile_layer(true);
    if (argc != 2) return 2;
    if (std::string(argv[1])=="--layer") return compile_layer();
    const std::filesystem::path output(argv[1]);
    const auto temporary = output.string() + ".tmp";
    std::ofstream stream(temporary, std::ios::trunc);
    if (!stream) return 3;
    stream << "#pragma once\nnamespace tc::runtime::shaders {\n";
    std::string error;
    const bool success = tc::runtime::shaders::compile_all([&](const char* entry, const auto& blob) {
        stream << "inline constexpr unsigned char " << entry << "[] = {";
        const auto* bytes = static_cast<const unsigned char*>(blob->GetBufferPointer());
        for (size_t i=0; i<blob->GetBufferSize(); ++i) {
            if (i%32==0) stream << '\n';
            stream << unsigned(bytes[i]) << ',';
        }
        stream << "\n};\n";
    }, error);
    stream << "}\n";
    stream.close();
    if (!success || !stream) {
        std::cerr << (success ? "Could not write compiled shaders." : error) << '\n';
        std::filesystem::remove(temporary);
        return 1;
    }
    std::filesystem::rename(temporary, output);
    return 0;
}
