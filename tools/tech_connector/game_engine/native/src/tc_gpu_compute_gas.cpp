#include "tc_gpu_compute.h"

#include <bit>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <string>

#if defined(_WIN32)
#include <d3d11.h>
#include <d3dcompiler.h>
#include <wrl/client.h>
#endif

namespace {
void message(char* target, std::size_t capacity, const char* text) noexcept {
    if (target && capacity) std::snprintf(target, capacity, "%s", text);
}

#if defined(_WIN32)
using Microsoft::WRL::ComPtr;

// One dispatch advances all cells from a read-only time slice. Face operands
// are always in increasing coordinate order so neighbors compute the same flux.
constexpr char gas_shader[] = R"gas(
struct Cell { float rho; float3 m; float energy; };
struct State { Cell q; float3 velocity; float pressure; float temperature; float sound; };
StructuredBuffer<Cell> source : register(t0);
RWStructuredBuffer<Cell> target : register(u0);
RWStructuredBuffer<uint> statistics : register(u1);
cbuffer Parameters : register(b0) {
    uint3 sizeXYZ; uint periodic;
    float3 inverseSpacing; float dt;
    float gammaMinusOne; float gasConstant; float conductivity; float padding;
};

bool finiteValue(float x) {
    return (asuint(x) & 0x7f800000u) != 0x7f800000u;
}

State unpackCell(Cell q) {
    State s;
    s.q = q;
    s.velocity = q.m / q.rho;
    s.pressure = gammaMinusOne * (q.energy - 0.5f * dot(s.velocity, q.m));
    s.temperature = (s.pressure / q.rho) / gasConstant;
    s.sound = sqrt((gammaMinusOne + 1.f) * (s.pressure / q.rho));
    return s;
}

bool admissible(State s) {
    return s.q.rho > 0.f && finiteValue(s.q.rho) && finiteValue(s.q.energy)
        && s.pressure > 0.f && finiteValue(s.pressure)
        && s.temperature > 0.f && finiteValue(s.temperature)
        && s.sound > 0.f && finiteValue(s.sound);
}

Cell face(State a, State b, float3 normal) {
    float ua = dot(a.velocity, normal), ub = dot(b.velocity, normal);
    float wave = max(abs(ua) + a.sound, abs(ub) + b.sound);
    Cell flux;
    flux.rho = 0.5f * (dot(a.q.m + b.q.m, normal) - wave * (b.q.rho - a.q.rho));
    flux.m = 0.5f * (ua*a.q.m + ub*b.q.m + (a.pressure+b.pressure)*normal
                     - wave*(b.q.m - a.q.m));
    flux.energy = 0.5f * (ua*(a.q.energy+a.pressure) + ub*(b.q.energy+b.pressure)
                          - wave*(b.q.energy-a.q.energy));
    return flux;
}

void axisUpdate(State s, uint i, uint pos, uint count, uint stride, float3 axis,
                float inverseWidth, inout Cell result) {
    // Reflect only the normal momentum. The copied temperature implements
    // the zero normal conductive flux at the same fixed wall.
    State low = s, high = s;
    if (pos > 0u || periodic != 0u)
        low = unpackCell(source[pos > 0u ? i-stride : i+(count-1u)*stride]);
    else {
        low.q.m *= 1.f-2.f*axis;
        low.velocity *= 1.f-2.f*axis;
    }
    if (pos+1u < count || periodic != 0u)
        high = unpackCell(source[pos+1u < count ? i+stride : i-(count-1u)*stride]);
    else {
        high.q.m *= 1.f-2.f*axis;
        high.velocity *= 1.f-2.f*axis;
    }
    Cell incoming = face(low, s, axis);
    Cell outgoing = face(s, high, axis);
    float scale = dt*inverseWidth;
    result.rho += scale*(incoming.rho-outgoing.rho);
    result.m += scale*(incoming.m-outgoing.m);
    result.energy += scale*(incoming.energy-outgoing.energy);
    result.energy += scale*conductivity*inverseWidth *
        ((low.temperature-s.temperature)+(high.temperature-s.temperature));
}

groupshared uint groupPeak;
groupshared uint groupFlags;
[numthreads(8,4,4)]
void main(uint3 coord : SV_DispatchThreadID, uint lane : SV_GroupIndex) {
    if (lane == 0u) { groupPeak = 0u; groupFlags = 0u; }
    GroupMemoryBarrierWithGroupSync();
    if (all(coord < sizeXYZ)) {
        uint i = coord.x + sizeXYZ.x*(coord.y + sizeXYZ.y*coord.z);
        State s = unpackCell(source[i]);
        Cell result = s.q;
        uint flags = 0u;
        if (!admissible(s)) flags = 1u;
        else {
            float diffusivity = conductivity*gammaMinusOne / (s.q.rho * gasConstant);
            float courant = dt * (dot(abs(s.velocity)+s.sound, inverseSpacing)
                + 2.f*diffusivity*dot(inverseSpacing,inverseSpacing));
            if (!finiteValue(courant) || courant < 0.f) flags = 1u;
            else {
                // Nonnegative float bits preserve order. Only one pair of
                // global atomics per workgroup, no intermediate CPU readback.
                InterlockedMax(groupPeak, asuint(courant));
                if (courant > 1.f) flags = 2u;
                else {
                    axisUpdate(s,i,coord.x,sizeXYZ.x,1u,float3(1,0,0),inverseSpacing.x,result);
                    axisUpdate(s,i,coord.y,sizeXYZ.y,sizeXYZ.x,float3(0,1,0),inverseSpacing.y,result);
                    axisUpdate(s,i,coord.z,sizeXYZ.z,sizeXYZ.x*sizeXYZ.y,float3(0,0,1),inverseSpacing.z,result);
                    if (!admissible(unpackCell(result))) flags = 4u;
                }
            }
        }
        if (flags != 0u) InterlockedOr(groupFlags, flags);
        target[i] = result;
    }
    GroupMemoryBarrierWithGroupSync();
    if (lane == 0u) {
        InterlockedOr(statistics[0], groupFlags);
        InterlockedMax(statistics[1], groupPeak);
    }
}
)gas";

struct Parameters {
    UINT nx, ny, nz, periodic;
    float ix, iy, iz, dt;
    float gamma_minus_one, gas_constant, conductivity, padding;
};

struct Buffer {
    ComPtr<ID3D11Buffer> data;
    ComPtr<ID3D11ShaderResourceView> input;
    ComPtr<ID3D11UnorderedAccessView> output;
};

void check(HRESULT result, const char* operation) {
    if (FAILED(result)) throw std::runtime_error(operation);
}

// Separate from particle sessions. The gas mutex covers upload through
// readback. Only the allocations persist, never a partially advanced grid.
class GasDevice {
    ComPtr<ID3D11Device> device;
    ComPtr<ID3D11DeviceContext> context;
    ComPtr<ID3D11ComputeShader> shader;

    struct BatchBuffers {
        UINT count = 0;
        Buffer states[2], stats;
        ComPtr<ID3D11Buffer> parameters_buffer, output, report;
        ComPtr<ID3D11Query> clock, begin, end;
    } cached;

    ComPtr<ID3D11Buffer> buffer(UINT bytes, UINT flags, UINT stride, const void* initial = nullptr) {
        D3D11_BUFFER_DESC desc{};
        desc.ByteWidth = bytes;
        desc.BindFlags = flags;
        desc.Usage = flags ? D3D11_USAGE_DEFAULT : D3D11_USAGE_STAGING;
        desc.CPUAccessFlags = flags ? 0u : D3D11_CPU_ACCESS_READ;
        desc.StructureByteStride = stride;
        if (stride) desc.MiscFlags = D3D11_RESOURCE_MISC_BUFFER_STRUCTURED;
        D3D11_SUBRESOURCE_DATA source{initial, 0, 0};
        ComPtr<ID3D11Buffer> result;
        check(device->CreateBuffer(&desc, initial ? &source : nullptr, &result), "Gas buffer allocation failed.");
        return result;
    }

    Buffer storage(UINT count, UINT stride, const void* initial = nullptr) {
        Buffer value;
        value.data = buffer(count * stride, D3D11_BIND_SHADER_RESOURCE | D3D11_BIND_UNORDERED_ACCESS,
                            stride, initial);
        check(device->CreateShaderResourceView(value.data.Get(), nullptr, &value.input), "Gas SRV creation failed.");
        check(device->CreateUnorderedAccessView(value.data.Get(), nullptr, &value.output), "Gas UAV creation failed.");
        return value;
    }

    void download(ID3D11Buffer* staged, void* target, UINT bytes) {
        D3D11_MAPPED_SUBRESOURCE mapped{};
        check(context->Map(staged, 0, D3D11_MAP_READ, 0, &mapped), "Gas readback failed.");
        std::memcpy(target, mapped.pData, bytes);
        context->Unmap(staged, 0);
    }

    ComPtr<ID3D11Query> query(D3D11_QUERY type) {
        D3D11_QUERY_DESC desc{type, 0};
        ComPtr<ID3D11Query> result;
        if (FAILED(device->CreateQuery(&desc, &result))) return {};
        return result;
    }

public:
    char adapter[512]{};

    GasDevice() {
        D3D_FEATURE_LEVEL level{};
        const D3D_FEATURE_LEVEL requested = D3D_FEATURE_LEVEL_11_0;
        check(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, 0, &requested, 1,
                                D3D11_SDK_VERSION, &device, &level, &context),
              "D3D11 hardware feature level 11.0 is required for gas compute.");
        ComPtr<IDXGIDevice> dxgi;
        ComPtr<IDXGIAdapter> gpu;
        DXGI_ADAPTER_DESC desc{};
        check(device.As(&dxgi), "Cannot inspect the D3D11 device.");
        check(dxgi->GetAdapter(&gpu), "Cannot identify the hardware adapter.");
        check(gpu->GetDesc(&desc), "Cannot query the hardware adapter.");
        WideCharToMultiByte(CP_UTF8, 0, desc.Description, -1, adapter, sizeof(adapter), nullptr, nullptr);
        ComPtr<ID3DBlob> compiled, errors;
        HRESULT result = D3DCompile(gas_shader, sizeof(gas_shader)-1, "garden_gas", nullptr, nullptr,
                                    "main", "cs_5_0", D3DCOMPILE_OPTIMIZATION_LEVEL3, 0, &compiled, &errors);
        if (FAILED(result))
            throw std::runtime_error(errors ? static_cast<const char*>(errors->GetBufferPointer()) :
                                              "Gas shader compilation failed.");
        check(device->CreateComputeShader(compiled->GetBufferPointer(), compiled->GetBufferSize(), nullptr, &shader),
              "Cannot create the gas compute shader.");
    }

    void advance(float* state, const Parameters& parameters, UINT steps, float& peak, double& elapsed) {
        const UINT count = parameters.nx*parameters.ny*parameters.nz;
        constexpr UINT stride = 5u*sizeof(float);
        const UINT bytes = count*stride;
        // Keep one grid within 2 MiB of data, including staging. Large
        // batches release their resources on return, including after a failed CFL.
        BatchBuffers temporary;
        if (cached.count != count) cached = {};
        BatchBuffers& batch = bytes <= 2u*1024u*1024u/3u ? cached : temporary;
        UINT readings[2]{};
        if (batch.count != count) {
            batch.states[0] = storage(count, stride, state);
            batch.states[1] = storage(count, stride);
            batch.stats = storage(2, sizeof(UINT), readings);
            batch.parameters_buffer = buffer(sizeof(parameters), D3D11_BIND_CONSTANT_BUFFER, 0, &parameters);
            batch.output = buffer(bytes, 0, 0);
            batch.report = buffer(sizeof(readings), 0, 0);
            batch.clock = query(D3D11_QUERY_TIMESTAMP_DISJOINT);
            batch.begin = query(D3D11_QUERY_TIMESTAMP);
            batch.end = query(D3D11_QUERY_TIMESTAMP);
            batch.count = count;
        } else {
            // Dispatch covers every logical cell in the opposite buffer.
            // Replace the entire source and all metadata even for a new
            // shape with an identical cell count, or after invalid input.
            context->UpdateSubresource(batch.states[0].data.Get(), 0, nullptr, state, 0, 0);
            context->UpdateSubresource(batch.stats.data.Get(), 0, nullptr, readings, 0, 0);
            context->UpdateSubresource(batch.parameters_buffer.Get(), 0, nullptr, &parameters, 0, 0);
        }
        const auto& [cells, states, stats, parameters_buffer, output, report, clock, begin, end] = batch;
        const bool timed = clock && begin && end;
        context->CSSetShader(shader.Get(), nullptr, 0);
        context->CSSetConstantBuffers(0, 1, parameters_buffer.GetAddressOf());
        if (timed) {
            context->Begin(clock.Get());
            context->End(begin.Get());
        }
        for (UINT n=0; n<steps; ++n) {
            ID3D11UnorderedAccessView* output_views[] = {states[1-(n&1)].output.Get(), stats.output.Get()};
            context->CSSetShaderResources(0, 1, states[n&1].input.GetAddressOf());
            context->CSSetUnorderedAccessViews(0, 2, output_views, nullptr);
            context->Dispatch((parameters.nx+7)/8, (parameters.ny+3)/4, (parameters.nz+3)/4);
            ID3D11ShaderResourceView* clear_input = nullptr;
            ID3D11UnorderedAccessView* clear_output[] = {nullptr,nullptr};
            context->CSSetShaderResources(0, 1, &clear_input);
            context->CSSetUnorderedAccessViews(0, 2, clear_output, nullptr);
        }
        if (timed) {
            context->End(end.Get());
            context->End(clock.Get());
        }
        context->ClearState();
        context->CopyResource(output.Get(), states[steps&1].data.Get());
        context->CopyResource(report.Get(), stats.data.Get());
        download(report.Get(), readings, sizeof(readings));
        peak = std::bit_cast<float>(readings[1]);
        if (timed) {
            D3D11_QUERY_DATA_TIMESTAMP_DISJOINT timing{};
            UINT64 start_time = 0, end_time = 0;
            if (context->GetData(clock.Get(), &timing, sizeof(timing), 0) == S_OK && !timing.Disjoint &&
                timing.Frequency && context->GetData(begin.Get(), &start_time, sizeof(start_time), 0) == S_OK &&
                context->GetData(end.Get(), &end_time, sizeof(end_time), 0) == S_OK && end_time >= start_time)
                elapsed = 1000.*static_cast<double>(end_time-start_time)/static_cast<double>(timing.Frequency);
        }
        if (readings[0]&2u) throw std::invalid_argument("Gas CFL exceeded 1 during hardware dispatch. Reduce dt.");
        if (readings[0]) throw std::invalid_argument("Non-finite gas state or nonpositive density, pressure or temperature.");
        download(output.Get(), state, bytes);
    }
};

std::mutex gas_mutex;
std::unique_ptr<GasDevice> gas;

GasDevice& device() {
    if (!gas) gas = std::make_unique<GasDevice>();
    return *gas;
}
#endif
} // namespace

extern "C" int tc_gpu_gas_available(char* output, std::size_t capacity) {
#if defined(_WIN32)
    std::scoped_lock lock(gas_mutex);
    try {
        message(output,capacity,device().adapter);
        return 1;
    } catch (const std::exception& error) {
        message(output,capacity,error.what());
    }
#else
    message(output,capacity,"D3D11 gas compute requires Windows.");
#endif
    return 0;
}

extern "C" int tc_gpu_gas_simulate(
    float* state, std::uint32_t nx, std::uint32_t ny, std::uint32_t nz,
    float dt, std::uint32_t substeps, float dx, float dy, float dz,
    float gamma, float gas_constant, float conductivity, std::uint32_t periodic,
    float* peak_cfl, double* gpu_ms, char* output, std::size_t capacity) {
#if defined(_WIN32)
    std::scoped_lock lock(gas_mutex);
    try {
        constexpr UINT maximum_axis = D3D11_CS_DISPATCH_MAX_THREAD_GROUPS_PER_DIMENSION;
        if (!state || !peak_cfl || !gpu_ms || !nx || !ny || !nz || !substeps || periodic > 1u ||
            nx > maximum_axis*8u || ny > maximum_axis*4u || nz > maximum_axis*4u ||
            static_cast<UINT64>(nx)*ny*nz > 128u*1024u*1024u/(3u*5u*sizeof(float)) ||
            !(gamma > 1.f) || !(conductivity >= 0.f) || !std::isfinite(conductivity))
            throw std::invalid_argument("Invalid gas dimensions, parameters or 128 MiB transfer budget exceeded.");
        for (const float x : {dt,dx,dy,dz,gamma,gas_constant})
            if (!(x > 0.f) || !std::isfinite(x) || !std::isfinite(1.f/x))
                throw std::invalid_argument("Gas physical parameters must be positive finite FP32.");
        const Parameters config{nx,ny,nz,periodic,1.f/dx,1.f/dy,1.f/dz,dt,gamma-1.f,gas_constant,conductivity,0.f};
        *peak_cfl = 0.f;
        *gpu_ms = -1.;
        auto& current = device();
        current.advance(state, config, substeps, *peak_cfl, *gpu_ms);
        message(output,capacity,current.adapter);
        return 1;
    } catch (const std::invalid_argument& error) {
        message(output,capacity,error.what());
        return -1;
    } catch (const std::exception& error) {
        gas.reset();
        message(output,capacity,error.what());
        return 0;
    }
#else
    (void)state; (void)nx; (void)ny; (void)nz; (void)dt; (void)substeps; (void)dx; (void)dy;
    (void)dz; (void)gamma; (void)gas_constant; (void)conductivity; (void)periodic; (void)peak_cfl; (void)gpu_ms;
    message(output,capacity,"D3D11 gas compute requires Windows.");
    return 0;
#endif
}

extern "C" void tc_gpu_gas_release() {
#if defined(_WIN32)
    std::scoped_lock lock(gas_mutex);
    gas.reset();
#endif
}
