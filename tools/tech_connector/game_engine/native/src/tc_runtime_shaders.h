#pragma once

#include <d3dcompiler.h>
#include <wrl/client.h>
#include <string>

namespace tc::runtime::shaders {
using Microsoft::WRL::ComPtr;
inline const std::string shader_source = std::string(R"TC1(
cbuffer Scene : register(b0) { matrix world; matrix viewProjection; matrix lightViewProjection; matrix spotShadowViewProjection[4]; matrix pointShadowViewProjection[6]; matrix previousWorld; matrix previousViewProjection; float4 baseMetallic; float4 lightRoughness; float4 sunColorIntensity; float4 cameraPosition; float4 environmentSettings; float4 skySettings; float4 groundSettings; float4 styleSettings; float4 materialSurface; float4 subsurfaceColor; float4 characterSurface0; float4 characterSurface1; float4 characterSurface2; float4 characterSurface3; float4 bouncePositionRadius[8]; float4 bounceColorIntensity[8]; float4 bounceSettings; float4 localLightPositionRange[8]; float4 localLightDirectionType[8]; float4 localLightColorIntensity[8]; float4 localLightCone[8]; float4 localLightSettings; float4 pointShadowPositionRange; float4 pointShadowSettings; float4 groomDisplacement; float4 groomPreviousDisplacement; float4 gridOrigin; float4 hardSurface; float4 tirePlane; float4 tireLoad; float4 emissiveRadiance; };
cbuffer Post : register(b1) { float4 temporalSettings; float4 displaySettings; float4 gradingSettings; float4 focusRing; float4 lookSettings; float4 cameraDepth; float4 fxFlash; float4 fxVignette; };
cbuffer Sky : register(b2) { matrix inverseViewProjection; float4 skyCamera; float4 skySunDirectionRadius; float4 skySunColorIntensity; float4 authoredSky; float4 authoredGround; float4 atmosphereSettings; float4 cloudSettings; float4 authoredHorizon;
    float4 skyMap; float4 air; float4 precipitation; float4 weatherOrigin;
    matrix weatherViewProjection;
    float4 shelter; // snapped center in world units, enabled
    float4 groundSnow; // surface coverage independent of precipitation
    float4 transport; // reflection gain, diffuse gain, bounce distance, number of taps
    float4 viewSize;  // width, height, inverse width and height
    float4 fxProjection; // horizontal/vertical projection scales and perspective depth conversion
};
cbuffer Skin : register(b3) { uint skinEnabled; uint morphEnabled; uint2 skinPadding; };
struct SkinVertex { float4 restPosition; uint4 metadata; };
struct SkinInfluence { uint joint; float weight; };
struct MorphInfluence { float3 offset; uint weightIndex; };
StructuredBuffer<SkinVertex> skinVertices : register(t10);
StructuredBuffer<float4x4> skinPalette : register(t11);
StructuredBuffer<SkinInfluence> skinInfluences : register(t12);
StructuredBuffer<MorphInfluence> skinMorphInfluences : register(t18);
StructuredBuffer<float> skinMorphWeights : register(t19);
struct VSIn { float3 position:POSITION; float3 normal:NORMAL; float2 uv:TEXCOORD0; uint vertexId:SV_VertexID; };
struct VSOut { float4 position:SV_POSITION; float3 worldPosition:TEXCOORD0; float3 normal:TEXCOORD1; float4 lightPosition:TEXCOORD2; float2 uv:TEXCOORD3; float4 currentClip:TEXCOORD4; float4 previousClip:TEXCOORD5; };
void ResolveSkin(VSIn input,out float3 position,out float3 normal){position=input.position;normal=input.normal;if(skinEnabled==0)return;SkinVertex skin=skinVertices[input.vertexId];float3 sourcePosition=skin.restPosition.xyz;if(morphEnabled!=0){[loop]for(uint morph=0;morph<skin.metadata.z;morph++){MorphInfluence item=skinMorphInfluences[skin.metadata.w+morph];sourcePosition+=item.offset*skinMorphWeights[item.weightIndex];}}float4 source=float4(sourcePosition,1);float4 skinned=0;float3 skinnedNormal=0;float total=0;[loop]for(uint influence=0;influence<skin.metadata.x;influence++){SkinInfluence item=skinInfluences[skin.metadata.y+influence];if(item.weight>0){float4x4 joint=skinPalette[item.joint];skinned+=mul(source,joint)*item.weight;skinnedNormal+=mul(float4(input.normal,0),joint).xyz*item.weight;total+=item.weight;}}if(total>0.000001){position=skinned.xyz/total;normal=normalize(skinnedNormal/total);}}
float GroomWeight(float2 uv){return groomDisplacement.w*pow(saturate(uv.y),2);}
// Axle-local X and the solver's world-space contact normal stay independent:
// the flat patch must stay at the road while the tire rotates and steers.
float4 LoadedVertex(float3 p,float4x4 pose,out float patch) {
    patch=0;
    float4 pointWS=mul(float4(p,1),pose);
    [branch]if(tireLoad.x>0){
        float3 up=tirePlane.xyz;
        float3 axle=normalize(mul(float4(1,0,0,0),pose).xyz);
        float3 relative=mul(float4(p,0),pose).xyz;
        float height=-dot(relative,up);
        float lateral=dot(relative,axle);
        float radius=length(relative-axle*lateral)*tireLoad.y;
        // Keep the hub rigid. Rubber displaces outward on both sidewalls,
        // blending out before the tread centre and the metal rim.
        float side=smoothstep(0.70,0.84,radius)*(1-smoothstep(0.88,1.0,radius));
        float bulge=side*smoothstep(0.53,0.84,height*tireLoad.y)*clamp(lateral*tireLoad.y*3,-1,1);
        float3 outward=axle-dot(axle,up)*up;
        float press=height-tirePlane.w;
        pointWS.xyz+=outward*(bulge*tireLoad.x*0.50)+up*max(press,0);
        patch=smoothstep(-0.2*tireLoad.x,0.1*tireLoad.x,press);
    }
    return pointWS;
}
VSOut VSMain(VSIn input) { VSOut o;float3 localPosition,localNormal;ResolveSkin(input,localPosition,localNormal);float weight=GroomWeight(input.uv);localPosition+=groomDisplacement.xyz*weight;float patch,previousPatch;float4 wp=LoadedVertex(localPosition,world,patch); o.position=mul(wp,viewProjection); o.currentClip=o.position;float3 previousLocal=localPosition-groomDisplacement.xyz*weight+groomPreviousDisplacement.xyz*(groomPreviousDisplacement.w*pow(saturate(input.uv.y),2)); o.previousClip=mul(LoadedVertex(previousLocal,previousWorld,previousPatch),previousViewProjection); o.worldPosition=wp.xyz; // Inverse transpose for the engine's scale / rotation / translation transforms.
    float3x3 basis=(float3x3)world;
    float3 scale2=float3(dot(basis[0],basis[0]),dot(basis[1],basis[1]),dot(basis[2],basis[2]));
    o.normal=normalize(mul(localNormal/max(scale2,1e-12),basis));
    if(patch>0)o.normal=normalize(lerp(o.normal,-tirePlane.xyz,patch));
    o.lightPosition=mul(wp,lightViewProjection); o.uv=input.uv;
    if(gridOrigin.w<0) {
        // Cube UV axes follow the local face. Keep a two-metre tile fixed to
        // the object under nonuniform scale, rotation and origin rebasing.
        float3 size=float3(length(mul(float4(1,0,0,0),world).xyz),
                           length(mul(float4(0,1,0,0),world).xyz),
                           length(mul(float4(0,0,1,0),world).xyz));
        float2 span=abs(localNormal.y)>0.5?size.zx:(abs(localNormal.x)>0.5?size.yz:size.xy);
        o.uv=(input.uv-0.5)*span*(-0.5*gridOrigin.w)+0.5;
    }
    return o;
}
float DistributionGGX(float3 N,float3 H,float r){float a=r*r;float a2=a*a;float n=max(dot(N,H),0);float d=n*n*(a2-1)+1;return a2/max(0.001,3.14159265*d*d);}
float GeometrySchlick(float n,float r){float k=(r+1)*(r+1)/8;return n/(n*(1-k)+k);}
float3 ACES(float3 x){float a=2.51,b=0.03,c=2.43,d=0.59,e=0.14;return saturate((x*(a*x+b))/(x*(c*x+d)+e));}
float2 LatLong(float3 d){d=normalize(d);return float2(atan2(d.z,d.x)/6.2831853+0.5,acos(clamp(d.y,-1,1))/3.14159265);}
Texture2D shadowMap:register(t0); Texture2D baseMap:register(t1); Texture2D normalMap:register(t2); Texture2D roughnessMap:register(t3); Texture2D metallicMap:register(t4); Texture2D emissionMap:register(t5); Texture2D environmentMap:register(t6);
Texture2D currentFrame:register(t7); Texture2D motionMap:register(t8); Texture2D historyMap:register(t9);
Texture2D uiMap:register(t12);
Texture2D<float> sceneDepth:register(t20);
Texture3D paletteMap:register(t21);
Texture2DArray spotShadowMap:register(t13);
Texture2DArray pointShadowMap:register(t14);
Texture2D wrinkleForeheadMap:register(t15); Texture2D wrinkleEyeMap:register(t16); Texture2D wrinkleMouthMap:register(t17);
SamplerComparisonState shadowSampler:register(s0); SamplerState materialSampler:register(s1);
SamplerState panoramaSampler:register(s2);
float FilterShadow(float4 lightPosition,float ndl){
    float3 p=lightPosition.xyz/lightPosition.w;
    float2 uv=p.xy*float2(0.5,-0.5)+0.5;
    // Compare each tap at its depth on the receiving plane. A constant reference
    // across all 25 taps causes repeating dark bands at low sun angles.
    float2 dx=ddx(uv),dy=ddy(uv);
    float determinant=dx.x*dy.y-dx.y*dy.x;
    float2 gradient=float2(dy.y,-dy.x)*ddx(p.z)+float2(-dx.y,dx.x)*ddy(p.z);
    gradient=abs(determinant)>1e-12?gradient/determinant:0;
    if(any(uv<0)||any(uv>1)||p.z<0||p.z>1)return 1;
    float bias=max(0.0008*(1-ndl),0.00018);
    float result=0,spacing=max(1,styleSettings.w)/2048.0;
    [unroll]for(int y=-2;y<=2;y++){
        [unroll]for(int x=-2;x<=2;x++){
            float2 delta=float2(x,y)*spacing;
            float depth=p.z+clamp(dot(gradient,delta),-0.004,0.004)-bias;
            result+=shadowMap.SampleCmpLevelZero(shadowSampler,uv+delta,depth);
        }
    }
    return result/25.0;
}
float FilterSpotShadow(float3 worldPosition,float ndl,int slot){float4 projected=mul(float4(worldPosition,1),spotShadowViewProjection[slot]);if(projected.w<=0)return 1;float3 p=projected.xyz/projected.w;float2 uv=float2(p.x*0.5+0.5,-p.y*0.5+0.5);if(any(uv<0)||any(uv>1)||p.z<0||p.z>1)return 1;float bias=max(0.0012*(1-ndl),0.00025),result=0;[unroll]for(int y=-1;y<=1;y++){[unroll]for(int x=-1;x<=1;x++){result+=spotShadowMap.SampleCmpLevelZero(shadowSampler,float3(uv+float2(x,y)/1024.0,slot),p.z-bias);}}return result/9.0;}
float FilterPointShadow(float3 worldPosition,float ndl){float3 delta=worldPosition-pointShadowPositionRange.xyz,absoluteDelta=abs(delta);int face;if(absoluteDelta.x>=absoluteDelta.y&&absoluteDelta.x>=absoluteDelta.z)face=delta.x>=0?0:1;else if(absoluteDelta.y>=absoluteDelta.z)face=delta.y>=0?2:3;else face=delta.z>=0?4:5;float4 projected=mul(float4(worldPosition,1),pointShadowViewProjection[face]);if(projected.w<=0)return 1;float3 p=projected.xyz/projected.w;float2 uv=float2(p.x*0.5+0.5,-p.y*0.5+0.5);if(any(uv<0)||any(uv>1)||p.z<0||p.z>1)return 1;float bias=max(0.0035*(1-ndl),0.001),result=0;[unroll]for(int y=-1;y<=1;y++){[unroll]for(int x=-1;x<=1;x++){result+=pointShadowMap.SampleCmpLevelZero(shadowSampler,float3(uv+float2(x,y)/128.0,face),p.z-bias);}}return result/9.0;}
)TC1") + R"LIGHT(
Texture2D<float> roofDepth:register(t24);
float OpenToWeather(float3 position) {
    [branch]if(shelter.w<0.5)return 1;
    float3 offset=(position-shelter.xyz)*precipitation.z;
    float2 uv=offset.xz*float2(1,-1)/80+0.5;
    if(any(uv<=0)||any(uv>=1))return 1;
    float depth=roofDepth.Load(int3(uv*512,0));
    float covered=(64-offset.y-0.12>depth*128 && depth<1)?1:0;
    // Fade the edge outside the whole camera-local precipitation volume.
    return 1-covered*(1-smoothstep(32,40,max(abs(offset.x),abs(offset.z))));
}
float2 ProbeUV(float3 direction) {
    float2 uv=LatLong(direction);
    // Local probes are authored in world space and do not rotate with the sky.
    if(skySettings.w<1.5)uv.x+=skyMap.y;
    return uv;
}
float3 HazeColor(float3 direction){
    float towardsLight=saturate(dot(direction,-skySunDirectionRadius.xyz));
    float3 light=skySunColorIntensity.rgb*skySunColorIntensity.w;
    return lerp(authoredHorizon.rgb,authoredSky.rgb,0.14)
           +light*(0.055*atmosphereSettings.y*pow(towardsLight,6.0)*(1-air.y));
}
float3 CloudCoverColor(float3 radiance){
    float grey=dot(radiance,float3(0.2126,0.7152,0.0722));
    return lerp(radiance,grey*float3(0.6,0.74,0.89),air.y*0.78);
}
float3 ReflectedSky(float3 ray,float rough) {
    // Broad analytic lobes are used only in the absence of a local or sky probe.
    float3 upper=lerp(authoredHorizon.rgb,authoredSky.rgb,saturate(ray.y*1.8));
    float3 sky=lerp(authoredGround.rgb,upper,smoothstep(-0.16,0.02,ray.y));
    float3 average=lerp(authoredGround.rgb,authoredSky.rgb,0.6);
    return CloudCoverColor(lerp(sky,average,rough*rough));
}
// Keep surface color invariant across driver shader optimization tiers.
// Otherwise a static wet or reflective surface can fluctuate by a display LSB.
struct SurfaceOut { precise float4 color:SV_TARGET0; float2 motion:SV_TARGET1; };
)LIGHT" + R"FINISH(
// Signed brush direction uses the mesh UV frame. If UVs collapse, bind the
// finish to a local object axis so an orbiting camera cannot rotate the grain.
struct Finish {
    float3 tangent,bitangent;
    float2 alpha;
    float3 reflectionNormal;
    float coatRough;
};
Finish FinishFrame(float3 N,float3 T,float3 V,float rough) {
    Finish s=(Finish)0;
    s.reflectionNormal=N;
    s.coatRough=hardSurface.w;
    if(hardSurface.x<=0)return s;
    // A sub-pixel highlight must broaden rather than flash on and off.
    float3 dx=ddx(N),dy=ddy(N);
    float variance=min(0.012,0.18*(dot(dx,dx)+dot(dy,dy)));
    s.coatRough=sqrt(sqrt(pow(s.coatRough,4)+variance));
    float width=sqrt(pow(rough,4)+variance);
    s.alpha=clamp(width*float2(1.0/hardSurface.x,hardSurface.x),0.002,1.0);
    T-=N*dot(T,N);
    if(dot(T,T)<1e-8) {
        T=mul(float4(1,0,0,0),world).xyz;T-=N*dot(T,N);
        if(dot(T,T)<1e-8){T=mul(float4(0,1,0,0),world).xyz;T-=N*dot(T,N);}
    }
    s.tangent=T*rsqrt(max(1e-12,dot(T,T)));
    s.bitangent=cross(N,s.tangent);
    // Bent normal approximation for a prefiltered, isotropic panorama.
    float3 grain=s.alpha.x>s.alpha.y?s.bitangent:s.tangent;
    float3 bent=V-dot(V,grain)*grain;
    float bend=abs(s.alpha.x-s.alpha.y)*(1.0-rough);
    s.reflectionNormal=normalize(N+bent*bend);
    return s;
}
// Anisotropic GGX distribution with height-correlated Smith visibility.
// The neutral dielectric coat reflects a fraction of incident light. Only
// the transmitted fraction reaches the underlying paint or bare substrate.
float3 DirectFinish(Finish s,float3 base,float metal,float3 N,float3 L,float3 V,float3 H,
                    float ndl,float ndv,float3 F){
    float ndh=saturate(dot(N,H));
    float2 h=float2(dot(s.tangent,H),dot(s.bitangent,H))/s.alpha;
    float d=dot(h,h)+ndh*ndh;
    float distribution=1.0/max(1e-9,3.14159265*s.alpha.x*s.alpha.y*d*d);
    float2 l=float2(dot(s.tangent,L),dot(s.bitangent,L))*s.alpha;
    float2 v=float2(dot(s.tangent,V),dot(s.bitangent,V))*s.alpha;
    float visibility=0.5/max(1e-5,ndl*sqrt(dot(v,v)+ndv*ndv)+ndv*sqrt(dot(l,l)+ndl*ndl));
    float3 result=(1.0-F)*base*(1.0-metal)/3.14159265+F*distribution*visibility;
    if(hardSurface.z>0){
        float a2=pow(s.coatRough,4);
        float dc=1.0+(a2-1.0)*ndh*ndh;
        float coatD=a2/max(1e-12,3.14159265*dc*dc);
        float coatV=0.5/max(1e-5,ndl*sqrt(a2+(1-a2)*ndv*ndv)+ndv*sqrt(a2+(1-a2)*ndl*ndl));
        float coatF=hardSurface.z*(0.04+0.96*pow(1.0-saturate(dot(V,H)),5));
        result=lerp(result,(coatD*coatV).xxx,coatF);
    }
    return result;
}
float CoatWeight(float ndv){
    return hardSurface.z*(0.04+0.96*pow(1.0-saturate(ndv),5));
}
float3 CoatEnvironment(Finish s,float3 N,float3 V,float lastMip){
    float3 R=reflect(-V,N);
    float3 radiance;
    if(skySettings.w>0)radiance=environmentMap.SampleLevel(panoramaSampler,ProbeUV(R),s.coatRough*lastMip).rgb;
    else radiance=ReflectedSky(R,s.coatRough);
    return radiance*(1.0-0.65*s.coatRough)*skyMap.w;
}
)FINISH" + R"LIGHT(
float3 IndirectLight(Finish finish,float3 F0,float3 base,float3 N,float3 V,float3 worldPosition,float rough,float metal,float3 F,out float3 probe){
    probe=0;
    if(environmentSettings.z<0.5)return 0;
    float hemisphereWeight=saturate(N.y*0.5+0.5);
    float3 hemisphere=lerp(groundSettings.rgb,skySettings.rgb,hemisphereWeight)*base*(1-metal);
    float3 dynamicBounce=0;[unroll]for(int source=0;source<8;source++){if(source>=int(bounceSettings.x))break;float3 delta=bouncePositionRadius[source].xyz-worldPosition;float distanceSquared=dot(delta,delta);if(distanceSquared>1e-6){float distance=sqrt(distanceSquared),radius=max(0.001,bouncePositionRadius[source].w);float attenuation=pow(saturate(1-distance/radius),2);dynamicBounce+=bounceColorIntensity[source].rgb*max(dot(N,delta/distance),0)*attenuation*bounceColorIntensity[source].w;}}
    if(environmentSettings.z<1.5)return hemisphere*environmentSettings.w+dynamicBounce;
    float3 R=reflect(-V,finish.reflectionNormal);
    float coatWeight=CoatWeight(dot(N,V));
    [branch]if(authoredSky.w>0 && environmentSettings.y<1.5){
        float3 diffuseSky=lerp(groundSettings.rgb,skySettings.rgb,hemisphereWeight)*0.43;
        float3 reflected=0;float last=0;
        [branch]if(skySettings.w>0){
            uint width,height,levels;
            environmentMap.GetDimensions(0,width,height,levels);
            last=max(0.0,float(levels)-2);
            // Broad mips approximate diffuse sky irradiance. Gloss uses its
            // own footprint, independent of the material's diffuse response.
            diffuseSky+=environmentMap.SampleLevel(panoramaSampler,ProbeUV(N),last).rgb*environmentSettings.x*0.65;
            reflected=environmentMap.SampleLevel(panoramaSampler,ProbeUV(R),rough*last).rgb;
        }else{
            reflected=ReflectedSky(R,rough);
        }
        float3 f0=F0;
        float3 fresnel=f0+(max(1-rough,f0)-f0)*pow(1-saturate(dot(N,V)),5.0);
        float3 glossy=reflected*fresnel*(1-0.65*rough)*environmentSettings.x*skyMap.w;
        float3 diffuse=(diffuseSky+dynamicBounce)*base*(1-metal)*(1-fresnel);
        [branch]if(hardSurface.z>0){
            diffuse*=1-coatWeight;
            glossy=lerp(glossy,CoatEnvironment(finish,N,V,last)*environmentSettings.x,coatWeight);
        }
        probe=glossy*environmentSettings.w;
        return (diffuse+glossy)*environmentSettings.w;
    }
    if(skySettings.w<0.5)return hemisphere*0.35*environmentSettings.w+dynamicBounce;
    float3 envDiffuse=environmentMap.SampleLevel(panoramaSampler,ProbeUV(N),rough*5).rgb*base*(1-metal);
    float3 envSpec=environmentMap.SampleLevel(panoramaSampler,ProbeUV(R),rough*5).rgb*F*skyMap.w;
    [branch]if(hardSurface.z>0){
        hemisphere*=1-coatWeight;envDiffuse*=1-coatWeight;dynamicBounce*=1-coatWeight;
        envSpec=lerp(envSpec,CoatEnvironment(finish,N,V,5),coatWeight);
    }
    probe=envSpec*environmentSettings.x*environmentSettings.w;
    return (hemisphere*0.35+(envDiffuse+envSpec)*environmentSettings.x)*environmentSettings.w+dynamicBounce;
}
float3 LocalLights(Finish finish,float3 F0,float3 base,float3 N,float3 V,float3 worldPosition,float rough,float metal){
    float3 result=0;[loop]for(int index=0;index<int(localLightSettings.x);index++){
        float3 delta=localLightPositionRange[index].xyz-worldPosition;float distanceSquared=dot(delta,delta);if(distanceSquared<=1e-8)continue;
        float distance=sqrt(distanceSquared),range=max(0.01,localLightPositionRange[index].w);if(distance>=range)continue;
        float3 L=delta/distance;float falloff=saturate(1-distance/range);float attenuation=falloff*falloff/max(1,distanceSquared*0.05);
        if(localLightDirectionType[index].w>1.5){float cone=dot(-L,normalize(localLightDirectionType[index].xyz));attenuation*=smoothstep(localLightCone[index].y,localLightCone[index].x,cone);}
        float ndl=max(dot(N,L),0),ndv=max(dot(N,V),0.001);if(ndl<=0||attenuation<=0)continue;float3 H=normalize(V+L);float ndh=max(dot(N,H),0),hdv=max(dot(H,V),0);
        if(localLightCone[index].z>=0)attenuation*=FilterSpotShadow(worldPosition,ndl,int(localLightCone[index].z));
        if(localLightCone[index].w>0.5&&pointShadowSettings.x>0.5)attenuation*=FilterPointShadow(worldPosition,ndl);
        float3 F=F0+(1-F0)*pow(1-hdv,5);
        [branch]if(hardSurface.x>0){
            result+=DirectFinish(finish,base,metal,N,L,V,H,ndl,ndv,F)*ndl*localLightColorIntensity[index].rgb*localLightColorIntensity[index].w*attenuation;
            continue;
        }
        float distribution=DistributionGGX(N,H,rough);float geometry=GeometrySchlick(ndv,rough)*GeometrySchlick(ndl,rough);
        float3 specular=F*distribution*geometry/max(0.004,4*ndv*ndl),diffuse=base*(1-metal)/3.14159265;
        result+=(diffuse+specular)*ndl*localLightColorIntensity[index].rgb*localLightColorIntensity[index].w*attenuation;
    }return result;
}
float3 ShadeSurface(Finish finish,float3 base,float3 N,float3 V,float3 worldPosition,float rough,float metal,float shadow,float3 emission,out float3 probe){
    probe=0;
    if(environmentSettings.y>2.5)return base+emission;
    float3 L=normalize(-lightRoughness.xyz),H=normalize(V+L);
    float rawNdl=dot(N,L),ndl=max(rawNdl,0),ndv=max(dot(N,V),0.001),ndh=max(dot(N,H),0),hdv=max(dot(H,V),0);
    float dielectric=hardSurface.x>0?hardSurface.y:0.04;
    float3 F0=lerp(dielectric.xxx,base,metal),F=F0+(1-F0)*pow(1-hdv,5);
    float3 indirect=IndirectLight(finish,F0,base,N,V,worldPosition,rough,metal,F,probe);
    float3 local=LocalLights(finish,F0,base,N,V,worldPosition,rough,metal);
    [branch]if(hardSurface.x>0){
        float3 direct=DirectFinish(finish,base,metal,N,L,V,H,ndl,ndv,F);
        return indirect+direct*ndl*sunColorIntensity.rgb*sunColorIntensity.w*shadow+local+emission;
    }
    if(environmentSettings.y>1.5){
        float bands=max(2,styleSettings.x),band=saturate(floor(saturate(rawNdl)*bands)/(bands-1));
        float graphicShadow=lerp(0.3,1.0,step(0.55,shadow));
        float3 direct=base*band*graphicShadow*sunColorIntensity.rgb*sunColorIntensity.w;
        float3 specular=step(0.82+rough*0.12,ndh)*F*sunColorIntensity.rgb*sunColorIntensity.w;
        float rim=step(0.62,1-ndv)*styleSettings.y;
        return indirect+direct+specular+rim*skySettings.rgb+local+emission;
    }
    float distribution=DistributionGGX(N,H,rough);
    float geometry=GeometrySchlick(ndv,rough)*GeometrySchlick(ndl,rough);
    float3 specular=F*distribution*geometry/max(0.004,4*ndv*ndl);
    float3 diffuse=base*(1-metal)/3.14159265;
    if(authoredSky.w>0)diffuse*=1-F;
    if(environmentSettings.y>0.5){
        float wrapped=smoothstep(-0.2,0.85,rawNdl),rim=pow(saturate(1-ndv),3)*styleSettings.y;
        float3 direct=(base*(1-metal)*wrapped+specular*ndl)*sunColorIntensity.rgb*sunColorIntensity.w*shadow;
        return indirect+direct+rim*skySettings.rgb+local+emission;
    }
    return indirect+(diffuse+specular)*ndl*sunColorIntensity.rgb*sunColorIntensity.w*shadow+local+emission;
}
)LIGHT" + R"TC2(
// Filter each axis separately so a grazing view fades the receding lines first.
float GridCoverage(float2 position,float2 footprint,float halfWidth){
    float2 distanceToLine=abs(frac(position+0.5)-0.5);
    float2 width=max(footprint,0.00001);
    float2 coverage=saturate((halfWidth-distanceToLine)/width+0.5);
    coverage*=saturate(2*halfWidth/width)*(1-smoothstep(0.2,0.65,width));
    return max(coverage.x,coverage.y);
}
float3 MetricGrid(float3 base,float3 position,float3 normal){
    float3 axis=abs(normal);
    float2 plane=axis.y>=max(axis.x,axis.z)?position.xz:(axis.x>axis.z?position.zy:position.xy);
    float2 footprint=fwidth(plane);
    float minor=GridCoverage(plane,footprint,0.009);
    float major=GridCoverage(plane/5,footprint/5,0.004);
    return lerp(base,1.0.xxx,max(minor*0.16,major*0.38));
}
)TC2" + R"DETAIL(
// Garden's SURFACE_V1 and SURFACE_V2 material layer. Both receiver and forward passes use
// this exact evaluation. The plain entry points compile it out completely.
cbuffer SurfaceDetail : register(b5) {
    float patternId,patternScale,relief,patternDegrees;
    float3 accentColor; float variation;
    float wear,wetness,fuzz,pile;
    float threadWidth,compression,thickness,scatterAmount;
    float toonWeight,rampBands,rampSoftness,rimWeight;
    float3 shadowTint; float halftone;
    float inkWeight,highlightWeight,freckles,patternSeed;
    float2 rotationAxis; float2 patternOffset;
    float elementSpeed,elementIntensity,featureWidth,elementTime;
};
// A cooked overlay has an immutable surface family. Keep every animated
// property in b5 but let the compiler drop unrelated shading models.
#ifdef GARDEN_COMPILED_PATTERN
#define patternId GARDEN_COMPILED_PATTERN
#define PATTERN_BRANCH
#else
#define PATTERN_BRANCH [branch]
#endif
float2 CellRandom(float2 cell) {
    // Bounded integer hashing avoids platform-dependent sin() phase drift.
    uint2 bits=asuint(int2(cell));
    uint state=bits.x*0x8da6b343u+bits.y*0xd8163841u;
    uint2 h=state+uint2(0x9e3779b9u,0x7f4a7c15u);
    h=(h^(h>>16))*0x7feb352du;
    h=(h^(h>>15))*0x846ca68bu;
    return float2((h^(h>>16))>>8)*(1.0/16777216.0);
}
float DetailNoise(float2 p) {
    float2 k=floor(p),v=frac(p);
    v=v*v*(3-2*v);
    float a=lerp(CellRandom(k).x,CellRandom(k+float2(1,0)).x,v.x);
    float b=lerp(CellRandom(k+float2(0,1)).x,CellRandom(k+1).x,v.x);
    return lerp(a,b,v.y);
}
float DetailFilter(float footprint) { return 1-smoothstep(0.18,0.65,footprint); }
float2 RotateUv(float2 uv) {
    return float2(dot(rotationAxis,uv),dot(float2(-rotationAxis.y,rotationAxis.x),uv));
}
// A mesh with no usable UV gradient gets object-bound box mapping. This keeps
// a moving rigid prop's surface aligned with the object under origin rebases.
float2 SurfaceCoordinates(VSOut v,inout float3 T,inout float3 B) {
    [branch]if(min(dot(T,T),dot(B,B))>1e-6)return v.uv;
    float3x3 axes=(float3x3)world;
    float3 d=v.worldPosition-world[3].xyz;
    float3 lengths=max(1e-6,float3(length(axes[0]),length(axes[1]),length(axes[2])));
    float3 ax=axes[0]/lengths.x,ay=axes[1]/lengths.y,az=axes[2]/lengths.z;
    float3 weights=abs(float3(dot(v.normal,ax),dot(v.normal,ay),dot(v.normal,az)));
    float2 factors;
    if(weights.y>=max(weights.x,weights.z)){T=ax;B=az;factors=lengths.xz;}
    else if(weights.x>weights.z){T=az;B=ay;factors=lengths.zy;}
    else{T=ax;B=ay;factors=lengths.xy;}
    return float2(dot(d,T),dot(d,B))/factors+0.5;
}
struct DetailFrame {
    float3 normal;
    float3 grain;
    float3 crossGrain;
    float fabric;
    float tuft;
    float3 glow;
    float opacity;
};
)DETAIL" + R"ELEMENT(
// Adjacent plates share an edge wherever the closest two jittered seeds
// have equal distance. Filtering the difference also softens distant veins.
float3 MineralCell(float2 p) {
    float nearest=9,nextNearest=9;
    float2 center=0,origin=floor(p);
    [unroll]for(int y=-1;y<=1;++y) [unroll]for(int x=-1;x<=1;++x){
        float2 cell=origin+float2(x,y);
        float2 id=CellRandom(cell);
        float2 delta=cell+0.16+id*0.68-p;
        float d=dot(delta,delta);
        if(d<nearest){nextNearest=nearest;nearest=d;center=id;}
        else nextNearest=min(nextNearest,d);
    }
    return float3(center-0.5,sqrt(nextNearest)-sqrt(nearest));
}
float FractalGrain(float2 p, float footprint) {
    float2 q=float2(p.x*1.61-p.y*1.26,p.y*1.61+p.x*1.26);
    return 0.5+0.56*(DetailNoise(p)-0.5)*DetailFilter(footprint)
              +0.29*(DetailNoise(q)-0.5)*DetailFilter(footprint*2)
              +0.15*(DetailNoise(p*4.29)-0.5)*DetailFilter(footprint*4.29);
}
// Normal derivatives and foam share the same travelling wave field.
void WaterSurface(float2 p, float footprint, inout float3 base, inout float rough,
                  out float2 slope, inout DetailFrame df) {
    float t=elementTime;
    float warp=DetailNoise(0.81*p+float2(-0.57,0.35)*t);
    float swell=DetailNoise(float2(0.38*p.x-0.21*p.y,0.37*p.y+0.23*p.x)-float2(0.18,-0.24)*t);
    float4 cycles=float4(dot(p,float2(0.84,0.44))-t*0.56,
                         dot(p,float2(-0.64,1.22))-t*0.86,
                         dot(p,float2(2.73,0.65))-t*1.39,
                         dot(p,float2(1.32,-4.73))-t*1.63);
    float4 amp=float4(0.46,0.31,0.15,0.08)*(1-smoothstep(0.12,0.6,footprint*float4(1,1.42,2.81,4.91)));
    float4 s,c;
    cycles+=variation*((swell-0.5)*float4(1.35,-0.76,1.74,1.09)+warp*float4(0.64,0.85,1.38,2.02));
    sincos(6.2831853*cycles,s,c);
    float crest=dot(s,amp);
    slope=float2(dot(c*amp,float4(0.84,-0.64,2.73,1.32)),dot(c*amp,float4(0.44,1.22,0.65,-4.73)))*0.67;
    // Foam follows individual breaking crests. Thresholding the sum of
    // crossing waves instead creates a lattice of isolated white dots.
    float2 wash=float2(0.88*p.x+0.46*p.y,0.43*p.y-0.22*p.x);
    float fizz=FractalGrain(wash*8.3-float2(3.1,-0.81)*t,footprint*8.3);
    float breaking=smoothstep(0.38,0.84,0.65*swell+0.56*warp+variation*(fizz-0.5)+0.12*s.y);
    float ridge=smoothstep(0.98-featureWidth*0.81,1.08-featureWidth*0.32,s.x+0.42*variation*(fizz-0.5));
    float foam=ridge*breaking*(0.17+0.83*featureWidth)*saturate(0.14+1.33*fizz)*DetailFilter(footprint);
    base*=max(0.12,1+variation*(0.69*crest+0.61*(warp-0.5)));
    df.opacity=foam;
    rough=lerp(rough,0.56,foam);
    base=lerp(base,accentColor,foam);
    df.glow=accentColor*elementIntensity*(0.42*foam+0.031*saturate(0.32+crest));
}
void MineralSurface(float2 p,float footprint,float3 V, inout float3 base,
                    inout float rough,out float2 slope,inout DetailFrame df) {
    bool molten=patternId==10;
    bool gemstone=patternId==13;
    float fine=DetailFilter(footprint);
    float t=molten ? elementTime : 0;
    p-=float2(0.29,0.075)*t;
    float2 q=p+float2(-0.21,0.19)*t;
    float grain=FractalGrain(q*3.07,footprint*3.07);
    float warp=FractalGrain(q*0.93,footprint);
    float2 drift=float2(warp-0.5,DetailNoise(p*1.6-0.36*t)-0.5);
    float3 cell=MineralCell(gemstone?p:p+drift*variation+0.37*relief*(grain-0.5));
    float edgeWidth=featureWidth*(gemstone?0.105:molten?0.38:0.16);
    float aa=max(0.009,min(0.37,0.81*footprint));
    float vein=(1-smoothstep(edgeWidth-aa,edgeWidth+aa*1.5,cell.z))*fine;
    float micro=(DetailNoise(13.2*p)-0.5)*DetailFilter(13.2*footprint);
    slope=cell.xy*fine;
    [branch]if(molten){
        float islands=smoothstep(0.23,0.61,warp+0.33*(grain-0.5));
        float channel=1-smoothstep(0.017,0.27+edgeWidth,cell.z);
        float heat=saturate((0.38+0.8*islands)*(vein+0.37*channel*fine)+0.34*featureWidth*(1-fine));
        float pulse=0.76+0.24*sin(6.2831853*(t+warp+cell.x));
        float3 hot=lerp(accentColor,sqrt(accentColor),saturate(heat*islands*pulse));
        df.glow=elementIntensity*hot*(heat*(0.58+0.84*islands)+0.33*channel*fine*islands*pulse);
        base*=max(0.15,0.83+variation*(0.89*cell.x*fine+1.3*(grain-0.5)+micro));
        rough=lerp(rough,0.27,heat);
        slope=(slope+0.82*drift+micro*0.68)*(1-heat);
    } else [branch]if(gemstone){
        float2 r=frac(p);
        float facet=step(r.x,r.y)-0.5;
        float2 plane=cell.xy+float2(0.38,-0.24)*facet;
        slope=plane*fine*1.16;
        float shift=saturate(0.5+dot(V,df.grain)*plane.x+dot(V,df.crossGrain)*plane.y);
        float blaze=pow(saturate(1-abs(shift-0.74)),16)*fine;
        float tint=saturate((0.34+0.88*cell.x*fine+0.49*facet*fine)*variation);
        base=lerp(base,accentColor,tint);
        df.opacity=saturate(0.14+0.33*vein+0.25*tint);
        df.glow=elementIntensity*(accentColor*(0.13*vein+0.16*blaze)+base*(0.20+0.23*shift));
        rough=clamp(rough+0.08*cell.y*fine,0.045,0.9);
    } else {
        float layer=sin(6.2831853*(p.y*1.39+0.91*warp+0.42*grain))*DetailFilter(footprint*2.1);
        float deposit=saturate(0.20+0.51*cell.x*fine+0.7*(grain-0.5)+0.23*layer+0.84*vein);
        base=lerp(base,accentColor,variation*deposit)*(0.73+0.42*grain+0.66*micro);
        slope=0.77*slope+drift*0.96+float2(micro*1.1,0.33*layer);
        float flecks=smoothstep(0.21,0.45,micro)*vein;
        rough=lerp(rough,0.27,vein*0.62);
        df.glow=accentColor*elementIntensity*(0.15*vein+flecks*0.41);
    }
}
// Fire and beams are unlit cards. The transparent pass already applies
// straight alpha and depth testing. Outside the envelope there is no glass.
float4 LuminousCard(float2 uv, float3 tint) {
    float2 local=RotateUv(uv-0.5);
    float time=elementTime;
    float2 p=local*patternScale+patternOffset;
    float2 filterWidth=fwidth(local);
    float softness=max(0.001,max(filterWidth.x,filterWidth.y));
    float3 color;
    float alpha;
    PATTERN_BRANCH if(patternId==11) {
        float height=0.5-local.y;
        float2 feed=float2(p.x*1.56,p.y*0.84+time*2.25);
        float footprint=softness*patternScale;
        float swirl=FractalGrain(feed*0.77,footprint)-0.5;
        float bias=height*(0.32*swirl+0.062*sin(time*3.42+height*5.8+patternSeed*8.5));
        float2 fold=feed+float2(1.9*swirl,-1.6*swirl)*variation;
        float plume=FractalGrain(fold,footprint);
        float wisps=FractalGrain(fold*2.27+float2(0,time),2.27*footprint);
        float x=abs(local.x-bias*variation);
        float fuel=1-height-x/max(0.012,0.54*featureWidth);
        fuel+=(plume-0.46)*variation*(0.60+height*0.77)+(wisps-0.5)*relief*0.56;
        float heat=saturate((fuel-0.03)*1.25);
        float core=smoothstep(0.22,1,heat);
        color=lerp(tint,accentColor,core*core);
        color=lerp(color,sqrt(max(color,0)),heat*0.48);
        alpha=smoothstep(-0.17-softness,0.115+softness,fuel)*(0.38+0.61*smoothstep(0,0.28,heat));
        alpha*=smoothstep(0.0,0.075,height)*(1-smoothstep(0.79,1.0,height));
        alpha*=1-smoothstep(0.39,0.50,abs(local.x));
    }else{
        float y=abs(local.y);
        float flow=p.x-time*2.5;
        float pulse=0.5+0.5*sin(6.2831853*(flow*0.39+0.3*DetailNoise(float2(flow,time))));
        float thickness=max(0.001,0.52*featureWidth)*(0.84+0.32*pulse*variation);
        float envelope=y/max(softness,thickness);
        float beam=exp2(-1.8*envelope*envelope);
        float core=exp2(-18*envelope*envelope);
        float grain=FractalGrain(float2(flow,local.y*27),filterWidth.x*patternScale);
        float glow=exp2(-1.2*envelope);
        color=lerp(tint,accentColor,core)*(1+variation*(pulse-0.36)+relief*(grain-0.5));
        alpha=saturate(0.59*glow+0.62*beam+0.7*core)*saturate(thickness/softness);
        alpha*=1-smoothstep(0.42,0.5,y);
    }
    float border=0.5-max(abs(uv.x-0.5),abs(uv.y-0.5));
    alpha*=smoothstep(0,0.025,border)*saturate(elementIntensity);
    return float4(color*elementIntensity,saturate(alpha));
}
)ELEMENT" + R"DETAIL_MORE(
// A tuft has several tapered slivers. Evaluate distance to each projected
// shaft only while it covers pixels. These are relief, not extra triangles.
float3 TuftSlopes(float2 p,float2 view,float amount,float footprint) {
    float2 id=floor(p),r=frac(p)-0.5;
    float2 seed=CellRandom(id);
    float2 lean=0.26*amount*(seed-0.5+float2(0.08,0.88)-view*0.64);
    float3 outValue=0;
    [unroll]for(int i=0;i<4;i++){
        float2 a=(frac(seed+float2(0.4142,0.732)*i)-0.5)*0.58;
        float2 shaft=lean-a*(0.14+0.21*amount);
        float h=saturate(dot(r-a,shaft)/max(dot(shaft,shaft),0.00001));
        float2 away=r-(a+shaft*h);
        float radius=lerp(0.037,0.104,threadWidth)*(1.05-0.58*h);
        float fade=max(0.012,footprint*0.7);
        float mask=1-smoothstep(radius-fade,radius+fade,length(away));
        outValue=lerp(outValue,float3(clamp(away/radius,-1,1),0.25+h*0.75),mask);
    }
    return outValue;
}
DetailFrame ApplySurfaceDetail(VSOut input,float3 V,inout float3 base,inout float3 N,
                               inout float3 T,inout float3 B,inout float rough,inout float metal) {
    float2 uv=SurfaceCoordinates(input,T,B);
    float2 p=RotateUv(uv)*patternScale+patternOffset;
    float2 footprint=fwidth(p);
    float pixel=max(footprint.x,footprint.y);
    float fine=DetailFilter(pixel),medium=DetailFilter(pixel*0.18),broad=DetailFilter(pixel*0.043);
    float2 slope=0;
    DetailFrame df=(DetailFrame)0;
    df.normal=N;
    df.grain=rotationAxis.x*T+rotationAxis.y*B;
    df.crossGrain=rotationAxis.x*B-rotationAxis.y*T;
    df.fabric=patternId>=3 && patternId<=5 ? 1 : 0;
    df.tuft=pile*(1-compression);
    float mottling=(DetailNoise(p*0.043)-0.5)*broad;
    float weather=0;
    [branch]if(wear>0) {
        float patina=0.5+0.72*mottling+0.48*(DetailNoise(p*0.18)-0.5)*medium+
            0.19*(DetailNoise(p)-0.5)*fine;
        float edge=clamp(pixel*0.06,0.045,0.48);
        weather=smoothstep(1-wear-edge,1-wear+edge,patina);
        weather=lerp(weather,wear,1-broad);
    }
    // Small geometry, high-frequency color and specular breakup die out at
    // different rates. Keep the broad material and the light response stable.
    PATTERN_BRANCH if(patternId==1){
        // Warp the coordinates before placing pores. Vary radius and depth
        // independently, and let occasional pores drop out of each octave.
        float2 q=p*float2(1.56,1.03);
        float2 warp=float2(DetailNoise(p*0.34),DetailNoise(p*0.27+17))-0.5;
        q+=warp*1.54;
        float2 jitter=CellRandom(floor(q));
        float2 r=frac(q)-0.5+(jitter-0.5)*0.57;
        float2 shape=CellRandom(floor(q)+float2(143,-21));
        float pore=exp2(-dot(r,r)*(55+112*shape.x))*DetailFilter(pixel*1.53)*shape.y;
        float crease=(DetailNoise(p*float2(0.18,0.81))-0.5)*fine;
        slope=-pore*r*2.9+float2(warp.x*0.056*medium,crease*0.183);
        float2 speck=p*0.21+warp*0.23;
        float2 chance=CellRandom(floor(speck));
        float2 centre=frac(speck)-0.5+(chance-0.5)*0.49;
        float mask=1-smoothstep(0.018,0.12+0.071*chance.x,length(centre));
        float pigment=mask*medium*smoothstep(1-freckles,1.24-freckles,chance.y);
        base*=1+variation*(float3(0.19,0.31,0.3)*mottling-0.24*pore);
        base=lerp(base,accentColor,pigment*0.84);
        rough+=0.14*pore*relief+0.08*mottling*variation;
    } else PATTERN_BRANCH if(patternId==2){
        float grain=(DetailNoise(p*float2(0.026,1.0))-0.5)*DetailFilter(max(footprint.x*0.026,footprint.y));
        float scratches=(DetailNoise(p*float2(0.12,3.7)+7)-0.5)*DetailFilter(max(footprint.x*0.12,footprint.y*3.7));
        slope.y=(0.46*grain+0.19*scratches)*(1-weather);
        rough+=relief*(0.22*grain+0.14*scratches);
        base*=1+variation*(0.4*grain+0.11*mottling);
    } else PATTERN_BRANCH if(patternId==3){
        float2 id=floor(p),r=frac(p)-0.5;
        float radius=max(0.025,0.5*threadWidth);
        float2 edge=clamp(footprint*0.56,0.006,0.52);
        float2 thread=1-smoothstep(radius-edge,radius+edge,abs(r));
        float over=frac(0.5*(id.x+id.y))*2;
        // Interlace warp and weft. Leave the thread underneath visible in
        // the gap and blend to its area average beyond the Nyquist limit.
        float warp=thread.x*(1-over*thread.y);
        float weft=thread.y*(1-(1-over)*thread.x);
        float coverage=warp+weft;
        float weftMix=lerp(0.5,weft/max(0.001,coverage),fine);
        float gap=lerp(pow(1-threadWidth,2),1-coverage,fine);
        float2 arch=float2(warp,weft)*sin(r*3.14159265/radius);
        slope=(arch*0.61+r*0.15)*fine;
        float fiber=(DetailNoise(p*float2(4,0.21))-0.5)*DetailFilter(pixel*4);
        base=lerp(base,accentColor,variation*weftMix)*(1-0.48*gap)*(1+0.28*fiber+variation*0.12*mottling);
        rough+=0.08*gap;
    } else PATTERN_BRANCH if(patternId==4 || patternId==5){
        // Use continuous, rotated noise for the nap. In particular, never
        // use the cell's sawtooth coordinates as normals across tuft edges.
        float2 q=float2(p.x*0.942+p.y*0.336,p.y*0.942-p.x*0.336);
        float nap=(DetailNoise(q*float2(0.35,0.14))-0.5)*medium;
        float f=DetailFilter(pixel*2.78);
        float2 warp=float2(DetailNoise(p*0.51),DetailNoise(q*0.74+17))-0.5;
        float2 tuft=q*float2(3.68,2.07)+warp*2.3;
        float2 tilt=(float2(DetailNoise(tuft),DetailNoise(tuft.yx*1.08+8))-0.5)*f;
        float3 fibers=0;
        PATTERN_BRANCH if(patternId==5 && pixel<0.1625){
            fibers=TuftSlopes(tuft,float2(dot(V,df.grain),dot(V,df.crossGrain)),df.tuft,pixel*2.7)*DetailFilter(pixel*4);
        }
        float stand=0.24+0.76*df.tuft;
        slope=stand*(tilt*0.74+warp*0.36*fine+fibers.xy*0.39+float2(0,nap*0.16));
        float threadShade=0.24*nap+tilt.y*0.48+fibers.z*0.37;
        base=lerp(base,accentColor,saturate((0.18+0.35*mottling)*variation));
        base*=1+stand*(threadShade-0.05*medium)+0.25*mottling*variation;
        rough-=0.19*compression;
    } else PATTERN_BRANCH if(patternId==6){
        float2 id=floor(p),r=frac(p)-0.5;
        float2 cell=r+(CellRandom(id)-0.5)*0.25;
        float crease=smoothstep(0.11,0.23,dot(cell,cell))*fine;
        slope=0.95*cell*crease;
        base=lerp(base,accentColor,variation*0.58*crease)*(1-0.19*crease+variation*0.38*mottling);
        rough+=0.08*crease;
    } else PATTERN_BRANCH if(patternId==7){
        float grain=p.y*0.31+1.8*mottling+0.36*medium*DetailNoise(p*0.13);
        float lines=cos(6.2831853*grain)*DetailFilter(footprint.y*0.31+footprint.x*0.15);
        base=lerp(base,accentColor,saturate(variation*(0.46+0.48*lines+0.72*mottling)));
        slope.y=0.13*lines;
    } else PATTERN_BRANCH if(patternId==8){
        float faceting=(DetailNoise(p)-0.5)*fine;
        float veins=abs(mottling+0.33*(DetailNoise(p*0.18)-0.5)*medium);
        float rock=1-smoothstep(0.009,0.083,veins);
        rock=lerp(0.18,rock,broad);
        base=lerp(base,accentColor,variation*rock)*(1+faceting*0.56);
        slope=(CellRandom(floor(p))-0.5)*fine*0.58;
        rough+=0.12*faceting;
    } else PATTERN_BRANCH if(patternId==9){
        WaterSurface(p,pixel,base,rough,slope,df);
    } else PATTERN_BRANCH if(patternId>=10){
        MineralSurface(p,pixel,V,base,rough,slope,df);
    }
    base=lerp(base,accentColor,weather);
    metal*=1-weather;
    rough=lerp(rough,max(rough,0.76),weather);
    base*=1-0.33*wetness*(1-metal);
    rough=clamp(lerp(rough,min(rough,0.085),wetness),0.045,1.0);
    N=normalize(N+(df.grain*slope.x+df.crossGrain*slope.y)*relief*(1-0.8*wetness));
    return df;
}
)DETAIL_MORE" + R"PILE(
// Static pile uses anchored, tapered triangle ribbons in the close range.
// The surface underneath remains shaded at every distance. The visible
// prefix shrinks with the projected height, so its roots never shuffle.
struct FiberRoot { float3 position; float3 normal; float2 uv; };
StructuredBuffer<FiberRoot> fibers:register(t25);
VSOut VSFiber(uint corner:SV_VertexID,uint root:SV_InstanceID) {
    VSOut o=(VSOut)0;
    FiberRoot f=fibers[root];
    float4 baseWS=mul(float4(f.position,1),world);
    float3x3 axes=(float3x3)world;
    float3 scale2=float3(dot(axes[0],axes[0]),dot(axes[1],axes[1]),dot(axes[2],axes[2]));
    float3 normal=normalize(mul(f.normal/max(scale2,1.e-12),axes));
    float3 view=cameraPosition.xyz-baseWS.xyz;
    float distanceWS=max(1.e-6,length(view));
    view/=distanceWS;
    float lengthWS=0.028*pile*(1-compression)/max(1.e-9,precipitation.z);
    float sizePx=lengthWS*0.5*viewSize.y*fxProjection.y/distanceWS;
    float fade=smoothstep(0.58,3.25,sizePx);
    if(fade<=0 || dot(normal,view)<-0.18) {
        o.position=float4(0,0,-1,1);
        return o;
    }
    float2 random=CellRandom(float2(root,round(patternSeed*65535)));
    float3 along=abs(f.normal.x)<0.84?axes[0]:axes[2];
    along=normalize(along-normal*dot(along,normal));
    float3 across=cross(normal,along);
    float3 brush=along*rotationAxis.x+across*rotationAxis.y;
    float3 lean=brush*(0.38*compression+0.12)+(random.x-0.5)*along*0.65+(random.y-0.5)*across*0.65;
    float3 axis=normal+lean;
    float3 width=cross(axis,view);
    width*=rsqrt(max(1.e-10,dot(width,width)));
    float side=(corner&1u)!=0?1:-1;
    float tip=corner>1u?1:0;
    float radius=lengthWS*lerp(0.032,0.105,threadWidth)*lerp(1,0.32,tip);
    float3 offset=(axis*(tip*(0.63+0.43*random.y)*lengthWS)+side*width*radius)*fade;
    o.normal=normalize(normal+0.18*side*width-lean*0.31);
    o.worldPosition=baseWS.xyz+offset;
    o.lightPosition=mul(float4(o.worldPosition,1),lightViewProjection);
    o.position=mul(float4(o.worldPosition,1),viewProjection);
    o.currentClip=o.position;
    float4 previous=mul(float4(f.position,1),previousWorld);
    previous.xyz+=offset;
    o.previousClip=mul(previous,previousViewProjection);
    // A fiber samples its actual root texel. Give its ribbon a finite UV
    // footprint so fine thread detail minifies with distance.
    o.uv=f.uv+float2(side*0.04,tip*0.26)/patternScale;
    return o;
}
)PILE" + R"DETAIL_LIGHT(
float3 SurfaceRadiance(DetailFrame df,float3 N,float3 V,float3 L,float3 base,float3 emission,
                       float shadow,float3 radiance,float2 screen,out float traceWeight) {
    float3 irradiance=sunColorIntensity.rgb*sunColorIntensity.w;
    float diffuse=dot(df.normal,L),view=saturate(dot(df.normal,V));
    float3 H=(V+L)*rsqrt(max(1e-9,dot(V+L,V+L)));
    float3 lit=radiance-emission;
    [branch]if(scatterAmount>0) {
        // Layered wrap and thickness attenuation approximate broad scattering.
        // Nothing in this local model samples the thickness of another object.
        float3 transmission=exp2(-thickness*float3(1.9,4.8,6.9));
        float3 wrap=float3(0.44,0.26,0.19);
        float3 outer=saturate((diffuse+wrap)/(1+wrap));
        float inner=saturate((diffuse+0.82)/1.82);
        float3 deep=subsurfaceColor.rgb*transmission;
        float3 lightSpread=lerp(outer,inner*subsurfaceColor.rgb,0.42);
        float back=pow(saturate(-diffuse),1.9)*(0.28+0.72*saturate(dot(-L,V)));
        // The front-face shadow test cannot see the exit of a light path
        // through the back. Avoid multiplying a finite wrap by the binary
        // self-occlusion transition at the geometric terminator.
        float3 through=deep*back*(0.6+0.4*shadow);
        float3 redistribution=(lightSpread-saturate(diffuse))*lerp(0.45,shadow,smoothstep(0,0.38,diffuse));
        lit=max(0,lit+base*irradiance*scatterAmount*(0.58*through+0.31*redistribution));
    }
    [branch]if(fuzz>0 || df.fabric>0) {
        // The glancing response follows the warp, including on mirrored UVs.
        float across=dot(df.crossGrain,H);
        float shine=exp2(-across*across*lerp(9,38,df.tuft));
        float grazing=pow(1-view,2.5);
        float3 tint=lerp(base,sqrt(max(base,0)),0.62);
        float response=fuzz*(0.75+0.42*df.tuft)*(1-0.88*wetness)*(1-0.65*compression);
        float3 sky=lerp(groundSettings.rgb,skySettings.rgb,saturate(N.y*0.5+0.5))*environmentSettings.w;
        float3 nap=irradiance*shadow*saturate(diffuse*0.72+0.28);
        lit+=tint*(response*grazing*(0.68*sky+nap*(0.27+0.31*shine))+
                  nap*shine*df.fabric*(0.04+0.19*materialSurface.w)*(1-0.61*wetness));
    }
    float3 luma=float3(0.2126,0.7152,0.0722);
    float visibility=saturate(dot(lit,luma)/max(0.06,dot(base,luma)));
    // Direct shadow colour, quantisation and graphic specular are per material
    // and independently composable over the physical response.
    float ramp=saturate(0.72*saturate(diffuse)*shadow*saturate(dot(irradiance,luma))+0.52*visibility);
    float c=ramp*(rampBands-1);
    float width=clamp(rampSoftness*0.49+fwidth(c)*0.5,0.001,0.499);
    float band=(floor(c)+smoothstep(0.5-width,0.5+width,frac(c)))/(rampBands-1);
    float3 directTint=lerp(1.0.xxx,irradiance/max(0.5,dot(irradiance,luma)),0.34);
    float3 graphic=lerp(shadowTint,base*directTint*1.22,band);
    float nh=saturate(dot(N,H)),threshold=lerp(0.998,0.78,highlightWeight);
    float edge=max(0.003,0.5*fwidth(nh)+0.02*rampSoftness);
    float shape=smoothstep(threshold-edge,threshold+edge,nh)*highlightWeight;
    graphic+=shape*irradiance*shadow*saturate(4*diffuse)*0.6;
    lit=lerp(lit,graphic,toonWeight);
    float rim=1-smoothstep(0.04,0.49,view);
    lit+=rimWeight*rim*lerp(sqrt(max(base,0)),1.0.xxx,0.36);
    // Ink stays on the object's visible silhouette. Dots use the actual
    // target pixel grid, independent of stretched texture coordinates.
    float edgeWidth=clamp(fwidth(view),0.012,0.24);
    float contour=1-smoothstep(inkWeight*0.28-edgeWidth,inkWeight*0.28+edgeWidth,view);
    float2 dotUv=frac(float2(screen.x+screen.y,screen.x-screen.y)*0.08838835)-0.5;
    float dotRadius=0.48*sqrt(saturate(1-ramp));
    float dots=1-smoothstep(dotRadius-0.058,dotRadius+0.058,length(dotUv));
    float coverage=(1-0.98*contour*inkWeight)*(1-0.78*dots*halftone);
    traceWeight=(1-toonWeight)*coverage;
    return lit*coverage+emission;
}
)DETAIL_LIGHT" + R"PIXEL(
SurfaceOut ShadePixel(VSOut input,bool detailed,out float4 surface,out float3 probe,out float reflectance) {
    SurfaceOut output;float3 base=baseMetallic.xyz*baseMap.Sample(materialSampler,input.uv).rgb;
    // Micro-detail that falls below a pixel should converge to the underlying
    // surface, not a moving pattern of highlights. Preserve close-up texels.
    float normalLod=normalMap.CalculateLevelOfDetailUnclamped(materialSampler,input.uv);
    float mipBias=characterSurface3.w*smoothstep(-2.0,0.0,normalLod)*1.5;
    float3 N=normalize(input.normal),mapN=normalMap.SampleBias(materialSampler,input.uv,mipBias).xyz*2-1;
    float detailStrength=saturate(max(characterSurface1.z,characterSurface1.w));
    mapN.xy*=characterSurface2.w>0.5?detailStrength:lerp(1.0,1.65,detailStrength);
    float wrinkleTotal=saturate(characterSurface2.x+characterSurface2.y+characterSurface2.z);
    if(wrinkleTotal>0.0001){
        float3 wrinkleN=float3(0,0,1);
        wrinkleN.xy+=(wrinkleForeheadMap.Sample(materialSampler,input.uv).xy*2-1)*characterSurface2.x;
        wrinkleN.xy+=(wrinkleEyeMap.Sample(materialSampler,input.uv).xy*2-1)*characterSurface2.y;
        wrinkleN.xy+=(wrinkleMouthMap.Sample(materialSampler,input.uv).xy*2-1)*characterSurface2.z;
        wrinkleN=normalize(wrinkleN);mapN=normalize(float3(mapN.xy+wrinkleN.xy,mapN.z*wrinkleN.z));
    }
    float3 dp1=ddx(input.worldPosition),dp2=ddy(input.worldPosition);float2 duv1=ddx(input.uv),duv2=ddy(input.uv);
    if(gridOrigin.w>0)base=MetricGrid(base,input.worldPosition*gridOrigin.w+gridOrigin.xyz,cross(dp1,dp2));
    // Orient the tangent frame even when a UV island is mirrored. Missing or
    // collapsed UVs have no valid normal-map direction, so keep the mesh normal.
    float orientation=sign(duv1.x*duv2.y-duv1.y*duv2.x);
    float3 T=(dp1*duv2.y-dp2*duv1.y)*orientation;
    float3 B=(dp2*duv1.x-dp1*duv2.x)*orientation;
    T-=N*dot(N,T);
    T*=rsqrt(max(dot(T,T),1e-24));
    float3 perpendicular=cross(N,T);
    B=perpendicular*sign(dot(perpendicular,B));
    float3 mappedNormal=T*mapN.x+B*mapN.y+N*mapN.z;
    if(orientation!=0&&dot(mappedNormal,mappedNormal)>1e-8)N=normalize(mappedNormal);
    float3 V=normalize(cameraPosition.xyz-input.worldPosition);float rough=max(lightRoughness.w*roughnessMap.Sample(materialSampler,input.uv).r,0.045);
    float metal=saturate(baseMetallic.w*metallicMap.Sample(materialSampler,input.uv).r),ndl=max(dot(N,normalize(-lightRoughness.xyz)),0);
    float3 emission=emissionMap.Sample(materialSampler,input.uv).rgb+emissiveRadiance.rgb;
    DetailFrame df=(DetailFrame)0;
    if(detailed) {
        PATTERN_BRANCH if(patternId==11 || patternId==14) {
            float4 luminous=LuminousCard(SurfaceCoordinates(input,T,B),base);
            clip(luminous.a-0.0001);
            float metres=length(cameraPosition.xyz-input.worldPosition)*precipitation.z;
            float haze=exp(-air.x*metres*smoothstep(0,22,metres));
            output.color=float4((luminous.rgb+emission)*cameraPosition.w,luminous.a*haze);
            output.motion=0;
            surface=0;probe=0;reflectance=0;
            return output;
        }
        df=ApplySurfaceDetail(input,V,base,N,T,B,rough,metal);
        ndl=max(dot(N,normalize(-lightRoughness.xyz)),0);
    }
    float shadow=lerp(1.0,FilterShadow(input.lightPosition,ndl),styleSettings.z);
    emission+=df.glow;
    float model=materialSurface.x,subsurface=materialSurface.y,coat=materialSurface.z,sheen=materialSurface.w;
    // Only ordinary opaque surfaces collect a rain film or snow. Character
    // skin, eyes, hair, emissive and other authored materials stay intact.
    float wet=0;
    if(model<0.5 && environmentSettings.y<1.5){
        float accumulation=smoothstep(0.24,0.86,N.y)*OpenToWeather(input.worldPosition);
        float snow=groundSnow.x*accumulation;
        wet=air.z*accumulation*(1-snow);
        rough=lerp(lerp(rough,min(rough,0.115),wet),0.93,snow);
        base=lerp(base*(1-0.31*wet*(1-metal)),float3(0.78,0.85,0.96),snow);
        metal*=1-snow;
    }
    // Thin glazing transmits the actual scene behind the pane. Only the
    // non-transmitted fraction contributes a diffuse tint; surface reflection
    // is independent of that tint and grows at grazing incidence.
    float glassTransmission=model>7.5?saturate(characterSurface0.x)*(1-df.opacity):0;
    if(model>7.5){
        base*=1-glassTransmission;
        metal=0;
    }
    Finish finish=FinishFrame(N,detailed?df.grain:T,V,rough);
    float3 shaded=ShadeSurface(finish,base,N,V,input.worldPosition,rough,metal,shadow,emission,probe);
    float3 L=normalize(-lightRoughness.xyz),H=normalize(V+L);float ndv=saturate(dot(N,V)),surfaceNdl=dot(N,L),ndh=saturate(dot(N,H));
    if(model>4.5&&model<5.5)shaded=base+emission;
    else if(model>0.5&&model<1.5){
        float wrap=saturate((surfaceNdl+0.38)/1.38),back=pow(saturate(-surfaceNdl),2),rim=pow(1-ndv,2);
        float3 transmission=subsurfaceColor.rgb*base*(back*0.42+rim*0.16)*sunColorIntensity.rgb*sunColorIntensity.w;
        shaded=lerp(shaded,shaded*(0.72+0.28*wrap)+transmission,subsurface);
        if(characterSurface3.x+characterSurface3.y>0.0001){
            float primaryLobe=DistributionGGX(N,H,max(rough,0.045))*max(surfaceNdl,0)*shadow*characterSurface3.x;
            float secondaryLobe=DistributionGGX(N,H,max(characterSurface3.z,0.025))*max(surfaceNdl,0)*shadow*characterSurface3.y;
            shaded+=(primaryLobe+secondaryLobe)*0.04*sunColorIntensity.rgb*sunColorIntensity.w;
        }
        if(coat>0.0001){
            float coatRough=max(0.025,subsurfaceColor.w),coatLobe=DistributionGGX(N,H,coatRough)*max(surfaceNdl,0)*shadow;
            shaded+=coat*0.04*coatLobe*sunColorIntensity.rgb*sunColorIntensity.w;
        }
    }else if(model>1.5&&model<2.5&&hardSurface.x<=0){
        float coatRough=max(0.025,subsurfaceColor.w),coatLobe=DistributionGGX(N,H,coatRough)*max(surfaceNdl,0)*shadow;
        shaded+=coat*0.04*coatLobe*sunColorIntensity.rgb*sunColorIntensity.w;
    }else if(model>2.5&&model<3.5){
        shaded+=base*sheen*pow(1-ndv,4)*(skySettings.rgb+sunColorIntensity.rgb*0.35);
    }else if(model>3.5&&model<4.5){
        float3 fiberT=normalize(T);float exponent=lerp(18,72,abs(subsurfaceColor.w));
        float primary=pow(saturate(1-abs(dot(fiberT,H))),exponent);
        float3 shiftedH=normalize(H+N*0.22);float secondary=pow(saturate(1-abs(dot(fiberT,shiftedH))),exponent*0.55);
        float backlit=pow(saturate(-surfaceNdl),1.5)*characterSurface0.x;
        float3 fiberColor=lerp(base,1.0.xxx,0.35);
        shaded+=fiberColor*max(sheen,0.25)*(primary+secondary*0.42)*sunColorIntensity.rgb*sunColorIntensity.w;
        shaded+=base*backlit*sunColorIntensity.rgb*sunColorIntensity.w;
    }else if(model>5.5&&model<6.5){
        float irisDepth=saturate(characterSurface1.x);
        float2 irisView=float2(dot(V,T),dot(V,B));
        float2 irisUv=input.uv-irisView*irisDepth*0.035*saturate(1-ndv);
        float3 irisBase=baseMetallic.xyz*baseMap.Sample(materialSampler,irisUv).rgb;
        shaded=ShadeSurface(finish,irisBase,N,V,input.worldPosition,rough,metal,shadow,emission,probe);
        float radius=length(irisUv-0.5),pupil=saturate(characterSurface0.z);
        float pupilMask=1-smoothstep(pupil,pupil+0.035,radius);
        float limbus=smoothstep(0.34,0.49,radius)*saturate(characterSurface0.w);
        float caustic=saturate(characterSurface1.y);
        float radialLight=pow(saturate(1-radius*1.7),2)*caustic*max(surfaceNdl,0);
        shaded=lerp(shaded,shaded*0.045,pupilMask);
        shaded*=1-limbus*0.58;
        shaded+=irisBase*(radialLight+irisDepth*pow(1-ndv,3)*0.12);
    }else if(model>6.5&&model<7.5){
        float eta=max(1.0,characterSurface0.y),f0=pow((eta-1)/(eta+1),2);
        float fresnel=f0+(1-f0)*pow(1-ndv,5);
        float coatRough=max(0.012,subsurfaceColor.w);
        float coatLobe=DistributionGGX(N,H,coatRough)*max(surfaceNdl,0)*shadow;
        float3 reflected=lerp(skySettings.rgb,sunColorIntensity.rgb,max(surfaceNdl,0));
        float3 refractedDirection=refract(-V,N,1.0/eta);
        float3 transmitted=skySettings.w>0
            ? environmentMap.SampleLevel(panoramaSampler,ProbeUV(refractedDirection),coatRough*4).rgb
            : ReflectedSky(refractedDirection,coatRough)*authoredSky.w;
        float transmission=saturate(characterSurface0.x);
        shaded=lerp(shaded,lerp(transmitted,reflected,fresnel),transmission);
        shaded+=coatLobe*0.04*sunColorIntensity.rgb*sunColorIntensity.w;
    }
    float traceWeight=1;
    if(detailed){
        shaded=SurfaceRadiance(df,N,V,L,base,emission,shadow,shaded,input.position.xy,traceWeight);
    }
    float surfaceAlpha=1.0;
    if(model>6.5&&model<7.5){
        float eta=max(1.0,characterSurface0.y),f0=pow((eta-1)/(eta+1),2);
        float fresnel=f0+(1-f0)*pow(1-ndv,5);
        surfaceAlpha=saturate(0.08+fresnel*0.72+(1-coat)*0.12);
    }
    if(model>7.5){
        float eta=max(1.0,characterSurface0.y);
        float reflection=pow((eta-1.0)/(eta+1.0),2);
        float fresnel=reflection+(1.0-reflection)*pow(1.0-ndv,5);
        surfaceAlpha=max(0.001,1.0-glassTransmission*(1.0-fresnel));
        // The shared transparent pass blends straight alpha. Avoid darkening
        // the reflected radiance a second time on nearly transparent panes.
        shaded/=surfaceAlpha;
    }
    float airWeight=1;
    [branch]if(air.x>0) {
        float distanceMetres=length(cameraPosition.xyz-input.worldPosition)*precipitation.z;
        // Ease in aerial perspective so nearby contact and material
        // details retain their contrast, even on a long focal length.
        float transmittance=exp(-air.x*distanceMetres*smoothstep(0,22,distanceMetres));
        shaded=lerp(CloudCoverColor(HazeColor(-V)),shaded,transmittance);
        airWeight=transmittance;
    }
    // The ordinary forward entry discards these outputs. The extra surfaces
    // only exist for the active screen-space pass, never for retro projects.
    // A water film smooths the microscopic normal used for tracing, while
    // preserving the texture detail in the directly lit material.
    float3 traceN=lerp(N,normalize(input.normal),wet*0.76);
    float3 oct=traceN/max(dot(abs(traceN),1.0.xxx),1e-5);
    if(oct.z<0)oct.xy=(1-abs(oct.yx))*float2(oct.x>=0?1:-1,oct.y>=0?1:-1);
    float luma=dot(base,float3(0.2126,0.7152,0.0722));
    bool receives=model<0.5 || (model>1.5 && model<2.5);
    float f0=lerp(hardSurface.x>0?hardSurface.y:0.04,luma,metal);
    reflectance=(f0+(max(1-rough,f0)-f0)*pow(1-ndv,5.0))*(1-0.65*rough)*airWeight;
    // One ray per pixel. Weight its footprint by the contribution of each lobe.
    float coatF=CoatWeight(ndv),coatEnergy=coatF*(1.0-0.65*finish.coatRough)*airWeight;
    reflectance=reflectance*(1-coatF)+coatEnergy;
    float traceRough=lerp(rough,finish.coatRough,coatEnergy/max(1e-5,reflectance));
    surface=float4(oct.xy*0.5+0.5,receives?traceRough:1,receives?luma*(1-metal)*airWeight*(1-coatF):0);
    if(detailed){
        reflectance*=traceWeight;
        surface.w*=traceWeight;
        probe*=traceWeight;
    }
    probe*=cameraPosition.w*airWeight;
    output.color=float4(shaded*cameraPosition.w,surfaceAlpha);
    float2 current=input.currentClip.xy/max(input.currentClip.w,0.0001),previous=input.previousClip.xy/max(input.previousClip.w,0.0001);
    output.motion=(current-previous)*float2(0.5,-0.5);return output;
}
)PIXEL" + R"SURFACE(
SurfaceOut PSMain(VSOut input) {
    float4 surface;float3 probe;float weight;
    return ShadePixel(input,false,surface,probe,weight);
}
struct TransportOut {
    // Keep identical receiver colors stable at rounding boundaries on repeated frames.
    precise float4 color:SV_TARGET0;
    float2 motion:SV_TARGET1;
    float4 surface:SV_TARGET2;
    float3 probe:SV_TARGET3;
};
TransportOut ShadeReceiver(VSOut input,bool detailed) {
    TransportOut output;
    float weight;
    SurfaceOut opaque=ShadePixel(input,detailed,output.surface,output.probe,weight);
    output.color=float4(opaque.color.rgb,weight);
    output.motion=opaque.motion;
    return output;
}
SurfaceOut PSSurface(VSOut input) {
    float4 surface;float3 probe;float weight;
    return ShadePixel(input,true,surface,probe,weight);
}
TransportOut PSReceiver(VSOut input) { return ShadeReceiver(input,false); }
TransportOut PSSurfaceReceiver(VSOut input) { return ShadeReceiver(input,true); }
// Both volume rays and material masks read the same cell-centred grid and
// the same two adjacent frames. The origin is camera-relative in both paths.
Texture3D<float2> volumeGrid : register(t27);
Texture3D<float2> volumeNext : register(t28);
SamplerState volumeSampler : register(s3);
struct TransferLayer {
    float4 channelEdgesOpacity;
    float4 tintEmission;
};
cbuffer Volume : register(b4) {
    float4 lowerExtinction;
    float4 inverseSizeHeat;
    float4 volumeCells;
    uint transferCount;
    float3 transferPadding;
    TransferLayer transferLayers[16];
};
float2 VolumeSample(float3 uvw) {
    float2 data=volumeGrid.SampleLevel(volumeSampler,uvw,0);
    [branch] if (volumeCells.w>0.)
        data=lerp(data,volumeNext.SampleLevel(volumeSampler,uvw,0),volumeCells.w);
    return float2(data.x,data.y*inverseSizeHeat.w);
}
float2 SampleMaterialVolume(float3 coord) {
    float3 uvw=(coord-lowerExtinction.xyz)*inverseSizeHeat.xyz;
    // Do not extend boundary voxels past the domain with clamp addressing.
    [branch] if (volumeCells.x<=0. || any(uvw<0.) || any(uvw>1.)) return 0.;
    return VolumeSample(uvw);
}
// A compact, topologically ordered scalar graph is shared by all layers.
// The ordinary scene and reflection-receiver shaders never run this loop.
cbuffer MaterialMask : register(b6) {
    uint maskCount;
    float uniformMask;
    float fieldSide;
    uint maskDetailed;
    float3 maskWorldOrigin;
    float maskTime;
    float4 program[64];
};
Texture2D<float> layerField : register(t26);
float Coverage(VSOut input) {
    float3 normal=normalize(input.normal);
    float3 eye=cameraPosition.xyz-input.worldPosition;
    float3 coord=input.worldPosition+maskWorldOrigin;
    float2 uv=input.uv;
    float2 dx=ddx(uv),dy=ddy(uv);
    if (dx.x*dy.y==dx.y*dy.x) {
        float3 T=0,B=0;
        uv=SurfaceCoordinates(input,T,B);
    }
    // GARDEN_MASK_BEGIN
    float registers[64];
    registers[0]=0;
    float value=uniformMask;
    [loop]for(uint i=0;i<maskCount;++i) {
        float4 inst=program[i];
        uint bits=uint(inst.x);
        uint op=bits&31;
        if(op==1) value=uv.x;
        else if(op==2) value=uv.y;
        else if(op==4) value=coord.x;
        else if(op==5) value=coord.y;
        else if(op==6) value=coord.z;
        else if(op==7) value=1-abs(normal.y);
        else if(op==8) value=abs(dot(normal,normalize(eye)));
        else if(op==9) value=length(eye);
        else [branch] if(op>=27){
            float2 field=SampleMaterialVolume(input.worldPosition);
            value=op==27?field.x:field.y;
        } else {
            uint3 addr=min(uint3(inst.yzw),max(1u,i)-1u);
            float a=(bits&32)?inst.y:registers[addr.x];
            float b=(bits&64)?inst.z:registers[addr.y];
            float c=(bits&128)?inst.w:registers[addr.z];
            switch(op){
                case 10: value=a+b; break;
                case 11: value=a-b; break;
                case 12: value=a*b; break;
                case 13: value=abs(b)<1e-6?0:a/b; break;
                case 14: value=min(a,b); break;
                case 15: value=max(a,b); break;
                case 16: value=abs(a); break;
                case 17: value=sin(a); break;
                case 18: value=cos(a); break;
                case 19: value=saturate(a); break;
                case 20: {
                    float k=(a==b)?step(a,c):saturate((c-a)/(b-a));
                    value=k*k*(3-2*k);
                    break;
                }
                case 21: value=lerp(a,b,c); break;
                case 22: value=DetailNoise(float2(a,b)); break;
                case 23: value=floor(a); break;
                case 24: value=frac(a); break;
                case 25: value=step(a,b); break;
                case 26: {
                    float2 texel=(saturate(float2(a,b))*(fieldSide-1)+0.5)/max(fieldSide,1);
                    value=layerField.SampleLevel(panoramaSampler,texel,0);
                    break;
                }
                default: value=0; break;
            }
        }
        value=isfinite(value)?value:0;
        registers[i]=value;
    }
    return saturate(value);
    // GARDEN_MASK_END
}
SurfaceOut PSLayer(VSOut input) {
    float coverage=Coverage(input);
    clip(coverage-0.00001);
    float4 surface;float3 probe;float weight;
#ifdef GARDEN_COMPILED_PATTERN
    SurfaceOut pixel=ShadePixel(input,GARDEN_COMPILED_PATTERN>=0,surface,probe,weight);
#else
    SurfaceOut pixel=ShadePixel(input,maskDetailed!=0,surface,probe,weight);
#endif
    pixel.color.a*=coverage;
    return pixel;
}

)SURFACE" + R"TC3(
struct PostOut { float4 position:SV_POSITION; float2 uv:TEXCOORD0; };
PostOut VSPost(uint vertexId:SV_VertexID){PostOut output;float2 uv=float2((vertexId<<1)&2,vertexId&2);output.uv=uv;output.position=float4(uv*float2(2,-2)+float2(-1,1),1,1);return output;}
)TC3" + R"TRANSFER(
Texture2D surfaceMap:register(t22);
Texture2D fallbackGloss:register(t23);

float3 SurfaceNormal(float2 packed){
    float2 p=packed*2-1;
    float3 n=float3(p,1-abs(p.x)-abs(p.y));
    n.xy+=(n.xy>=0?-1:1)*saturate(-n.z);
    return normalize(n);
}
float3 SurfacePosition(float2 uv,float depth){
    // Reassociation here changes the ray where depth is close to one.
    // Keep the homogeneous multiply stable before the perspective divide.
    precise float4 p=mul(float4(uv*float2(2,-2)+float2(-1,1),depth,1),inverseViewProjection);
    return p.xyz/max(1e-7,p.w);
}
)TRANSFER" + R"SCIENTIFIC(
// Render the original 3D grid on camera rays, terminating at opaque scene
// depth. This is an emission-absorption transfer, not surface shading.
// Ordered transfer in sample space. Layer color is a source per unit
// optical distance, so emission also works with zero extinction contribution.
float4 VolumeTransfer(float2 sampleValue) {
    float4 source=0;
    [loop] for(uint i=0;i<transferCount;++i) {
        float4 curve=transferLayers[i].channelEdgesOpacity;
        float4 light=transferLayers[i].tintEmission;
        float signal=curve.x>0.5?sampleValue.y:sampleValue.x;
        float k=curve.y==curve.z ? step(curve.y,signal) : saturate((signal-curve.y)/(curve.z-curve.y));
        float weight=k*k*(3.-2.*k);
        float opacity=weight*curve.w;
        source=source*(1.-opacity)+float4(light.rgb*(opacity+weight*light.a),opacity);
    }
    return source;
}
float4 PSVolume(PostOut input):SV_TARGET {
    float depth=sceneDepth.Load(int3(input.position.xy,0));
    float3 origin=SurfacePosition(input.uv,0);
    float3 delta=SurfacePosition(input.uv,depth)-origin;
    float distanceToScene=length(delta);
    float3 ray=delta/max(distanceToScene,1.e-7);
    float3 scale=inverseSizeHeat.xyz;
    // Slab entry/exit, including cameras inside the field and axis-aligned rays.
    float3 invRay=(ray<0 ? -1. : 1.)/max(abs(ray),1.e-8);
    float3 first=(lowerExtinction.xyz-origin)*invRay;
    float3 last=(lowerExtinction.xyz-origin+1./scale)*invRay;
    float3 lo=min(first,last), hi=max(first,last);
    float enter=max(0,max(lo.x,max(lo.y,lo.z)));
    float leave=min(distanceToScene,min(hi.x,min(hi.y,hi.z)));
    [branch] if (leave<=enter) return 0;

    float3 span=(leave-enter)*ray*scale;
    float3 crossings=abs(span)*volumeCells.xyz;
    uint steps=(uint)clamp(ceil(1.25*max(crossings.x,max(crossings.y,crossings.z))),1.,192.);
    float3 stepUV=span/steps;
    float3 uvw=(origin-lowerExtinction.xyz+enter*ray)*scale+.5*stepUV;
    float depthStep=1.44269504*lowerExtinction.w*(leave-enter)/steps;
    float transmission=1.;
    float3 radiance=0.;
    [loop] for (uint i=0; i<steps; ++i) {
        float2 sampleValue=VolumeSample(uvw);
        [branch] if(transferCount>0) {
            float4 source=VolumeTransfer(sampleValue);
            float tau=source.a*depthStep;
            float absorbed=1.-exp2(-tau);
            float integral=tau<1.e-4 ? depthStep*.69314718 : absorbed/max(1.e-20,source.a);
            radiance+=transmission*integral*source.rgb;
            transmission*=1.-absorbed;
        } else {
            float density=sampleValue.r;
            float heat=sampleValue.g;
            float3 cold=lerp(float3(.012,.074,.21),float3(.47,.87,1.13),sqrt(density));
            float3 hot=lerp(float3(.85,.047,.008),float3(3.65,1.44,.22),smoothstep(.2,.87,heat));
            hot=lerp(hot,float3(4.,3.65,2.6),smoothstep(.84,1.,heat));
            float3 color=lerp(cold,hot,smoothstep(.03,.39,heat));
            float absorbed=transmission*(1.-exp2(-density*depthStep));
            radiance+=absorbed*color;
            transmission-=absorbed;
        }
        if (transmission<.001) break;
        uvw+=stepUV;
    }
    return float4(radiance*skyCamera.w,1.-transmission);
}
)SCIENTIFIC" + R"TRANSFER(
// A bounded screen-space gather. Reject samples lying on the same plane,
// behind either surface, out of range, or separated by foreground geometry.
float3 ColorBleed(float2 uv,float3 origin,float3 N,float depth) {
    float3 irradiance=0;
    float radius=min(0.125,transport.z/max(depth,0.05)*0.28);
    static const float2 taps[8]={
        float2(0,0.31),float2(-0.31,0),float2(0,-0.31),float2(0.31,0),
        float2(0.43,0.85),float2(-0.85,0.43),float2(-0.43,-0.85),float2(0.85,-0.43)
    };
    [loop]for(int i=0;i<int(transport.w);++i){
        float2 at=uv+taps[i]*radius*float2(weatherOrigin.w,1);
        if(any(at<=0)||any(at>=1))continue;
        int3 pixel=int3(at*viewSize.xy,0);
        float z=sceneDepth.Load(pixel);
        if(z>=1)continue;
        float3 delta=SurfacePosition((pixel.xy+0.5)*viewSize.zw,z)-origin;
        float d2=max(dot(delta,delta),1e-6);
        float3 dir=delta*rsqrt(d2);
        float attenuation=saturate(1-d2/(transport.z*transport.z));
        float receive=saturate(dot(N,dir)-0.025);
        if(receive*attenuation<=0)continue;
        float3 sourceN=SurfaceNormal(surfaceMap.Load(pixel).xy);
        float emit=saturate(dot(sourceN,-dir)-0.025);
        if(emit<=0)continue;
        float2 mid=(uv+at)*0.5;
        float zmid=sceneDepth.Load(int3(mid*viewSize.xy,0));
        float3 middle=SurfacePosition(mid,zmid)-skyCamera.xyz;
        float3 boundary=origin+delta*0.5-skyCamera.xyz;
        if(dot(middle,middle)<dot(boundary,boundary)*0.90)continue;
        float3 radiance=currentFrame.Load(pixel).rgb;
        irradiance+=min(radiance,8.0)*emit*receive*attenuation*attenuation;
    }
    return irradiance*(4*transport.y/max(transport.w,1));
}
// March in world distance, projecting in homogeneous space. A hit needs
// both thickness and an opposing normal. On a miss retain the probe.
float4 ScreenReflection(float3 origin,float3 N,float3 toSurface,float viewDistance){
    float3 R=reflect(toSurface,N);
    float bias=max(0.004/precipitation.z,viewDistance*viewSize.w*1.5);
    float4 start=mul(float4(origin+N*bias,1),weatherViewProjection);
    float4 dir=mul(float4(R,0),weatherViewProjection);
    float stepSize=max(bias*2.5,viewDistance*0.012);
    float last=0;
    [loop]for(int i=0;i<20;++i){
        float t=last+stepSize;
        float4 pos=start+dir*t;
        if(pos.w<=0.05)return 0;
        float2 uv=pos.xy/pos.w*float2(0.5,-0.5)+0.5;
        if(any(uv<=0)||any(uv>=1))return 0;
        int3 pixel=int3(uv*viewSize.xy,0);
        float z=sceneDepth.Load(pixel);
        [branch]if(z<1 && z*pos.w<=pos.z){
            // Refine the first crossing. Sampling depth alone here avoids
            // repeatedly fetching HDR color or marching through the actor.
            float low=last,high=t;
            [unroll]for(int refine=0;refine<4;++refine){
                float mid=(low+high)*0.5;
                float4 projected=start+dir*mid;
                float2 test=projected.xy/projected.w*float2(0.5,-0.5)+0.5;
                int3 at=int3(test*viewSize.xy,0);
                float sampleZ=sceneDepth.Load(at);
                if(sampleZ*projected.w<=projected.z){
                    high=mid;
                    pixel=at;
                    uv=test;
                    z=sampleZ;
                }else low=mid;
            }
            float3 hit=SurfacePosition(uv,z);
            float3 gap=hit-(origin+N*bias+R*high);
            float thickness=max(4*bias,stepSize*0.12);
            float error2=dot(gap,gap)/(thickness*thickness);
            if(error2>=1 || dot(hit-origin,N)<bias*0.5)return 0;
            float facing=-dot(SurfaceNormal(surfaceMap.Load(pixel).xy),R);
            float2 edge=min(uv,1-uv);
            // At silhouettes the same subpixel ray can hit either side of a
            // depth discontinuity. Fall back to the probe for mixed footprints
            // instead of letting a far-plane sample flash through the object.
            float4 depths=sceneDepth.GatherRed(materialSampler,uv);
            float span=max(max(depths.x,depths.y),max(depths.z,depths.w))
                      -min(min(depths.x,depths.y),min(depths.z,depths.w));
            float spread=span/max(1-z,1e-6);
            float stability=(1-smoothstep(0.015,0.06,spread))*(1-smoothstep(0.16,1,error2));
            float confidence=saturate(min(edge.x,edge.y)*14)*saturate(facing*6)*stability;
            // The reflected edge covers a fraction of a pixel. Filter
            // within the scene instead of snapping to the winning texel.
            float2 border=0.5*viewSize.zw;
            float3 color=currentFrame.SampleLevel(materialSampler,clamp(uv,border,1-border),0).rgb;
            return float4(color,confidence);
        }
        last=t;stepSize*=1.21;
    }
    return 0;
}
float4 PSLightTransfer(PostOut input):SV_TARGET{
    int3 pixel=int3(input.position.xy,0);
    float4 primary=currentFrame.Load(pixel);
    float z=sceneDepth.Load(pixel);
    if(z>=1)return float4(primary.rgb,1);
    float4 surface=surfaceMap.Load(pixel);
    float3 N=SurfaceNormal(surface.xy);
    // Derive rays directly from the depth texel, independent of
    // subpixel interpolation of the full-screen triangle.
    float2 center=(pixel.xy+0.5)*viewSize.zw;
    float3 p=SurfacePosition(center,z);
    float3 ray=p-skyCamera.xyz;
    float dist=max(length(ray),1e-6);
    float3 result=primary.rgb;
    [branch]if(transport.y>0 && surface.w>0)
        result+=surface.w*ColorBleed(center,p,N,dist);
    [branch]if(transport.x>0 && surface.z<0.48 && primary.a>0){
        float4 hit=ScreenReflection(p,N,ray/dist,dist);
        float confidence=hit.a*(1-smoothstep(0.12,0.48,surface.z));
        float3 reflected=hit.rgb*(primary.a*transport.x);
        result+=(reflected-fallbackGloss.Load(pixel).rgb)*confidence;
    }
    return float4(max(result,0),1);
}
)TRANSFER" + R"TC3(
// A panoramic silhouette anchored to the view direction. The stepped ridges
// wrap at the azimuth seam and continue below the horizon in side views.
float3 PixelSky(float3 direction){
    float angle=atan2(direction.x,direction.z);
    float elevation=direction.y;
    float bands=floor(saturate(elevation*1.85)*6.0)/6.0;
    float3 zenith=authoredSky.rgb*float3(0.48,0.65,1.0);
    float3 haze=authoredHorizon.rgb*1.65;
    float3 color=lerp(haze,zenith,sqrt(bands));
    float ridge=0.105+0.062*sin(angle*9)+0.044*sin(angle*16)+0.015*sin(angle*48);
    float foothills=-0.03+0.052*sin(angle*12+1.3)+0.017*sin(angle*32);
    float foreground=-0.17+0.052*sin(angle*8)+0.024*sin(angle*24)+0.006*sin(angle*96);
    if(elevation<ridge){
        float face=step(0.0,cos(angle*9)+cos(angle*16));
        color=lerp(zenith,haze,0.13+face*0.12);
        if(elevation>ridge-0.024&&ridge>0.15)color=haze*1.55;
    }
    if(elevation<foothills)color=lerp(zenith,authoredGround.rgb,0.36);
    if(elevation<foreground)color=lerp(zenith,authoredGround.rgb,0.82);
    return color*skyCamera.w;
}
[earlydepthstencil]
float4 PSAtmosphere(PostOut input):SV_TARGET {
    float2 ndc=float2(input.uv.x*2-1,1-input.uv.y*2);float4 farPoint=mul(float4(ndc,1,1),inverseViewProjection);
    float3 direction=normalize(farPoint.xyz/max(1e-6,farPoint.w)-skyCamera.xyz);float up=direction.y;
    [branch]if(atmosphereSettings.w>0)return float4(PixelSky(direction),1);
    [branch]if(skyMap.x>0){
        float2 uv=LatLong(direction)+float2(skyMap.y,0);
        float3 panorama=environmentMap.SampleLevel(panoramaSampler,uv,0).rgb*skyMap.z;
        float haze=air.y*(1-0.65*saturate(abs(up)));
        return float4(CloudCoverColor(lerp(panorama,authoredHorizon.rgb,haze))*skyCamera.w,1);
    }
    float3 sunDirection=normalize(-skySunDirectionRadius.xyz);float sunAmount=saturate(dot(direction,sunDirection));
    float density=max(0.01,atmosphereSettings.x),haze=max(0,atmosphereSettings.y),falloff=max(0.5,atmosphereSettings.z);
    float horizon=pow(saturate(1-abs(up)),falloff);float airMass=1/max(0.06,up+0.16);
    float3 rayleigh=float3(0.16,0.36,1.0)*(1-exp(-density*airMass*0.22));
    if(authoredSky.w>0)rayleigh*=saturate(skySunColorIntensity.w*0.3);
    float mie=pow(sunAmount,8)*horizon*haze+pow(sunAmount,64)*haze*0.2;
    float day=saturate(sunDirection.y*4+0.35);float3 skyColor=authoredSky.rgb*(0.22+0.78*day)+rayleigh*skySunColorIntensity.rgb;
    skyColor=lerp(authoredHorizon.rgb,skyColor,smoothstep(0.0,max(0.08,0.72/falloff),abs(up)));
    skyColor+=mie*float3(1.0,0.58,0.28)*skySunColorIntensity.w*(1-air.y);
    float sunRadius=radians(max(0.01,skySunDirectionRadius.w));float sunDisk=smoothstep(cos(sunRadius*1.8),cos(sunRadius*0.45),sunAmount);
    skyColor+=sunDisk*skySunColorIntensity.rgb*skySunColorIntensity.w*12.0;
    float coverage=lerp(cloudSettings.x,1.0,air.y);
    if(cloudSettings.y>0&&coverage>0&&up>0){
        float2 cloudUv=direction.xz/max(0.16,up+0.28)*cloudSettings.z+float2(cloudSettings.w,cloudSettings.w*0.37);
        float noise=0,amplitude=0.55,frequency=1;
        [unroll]for(int octave=0;octave<5;octave++){
            float2 cell=floor(cloudUv*frequency),fraction=frac(cloudUv*frequency);
            fraction=fraction*fraction*(3-2*fraction);
            // Integer lattice coordinates give adjacent cells bit-identical
            // corner values. A float-dot plus an offset left visible seams.
            uint2 grid=asuint(int2(cell));
            uint4 hash=(grid.x+uint4(0,1,0,1))*1597334677u+(grid.y+uint4(0,0,1,1))*3812015801u;
            hash=((hash+0x9e3779b9u)^(hash>>16))*2246822519u;
            hash=(hash^(hash>>13))*3266489917u;
            float4 corners=float4(hash>>8)/16777216.0;
            noise+=lerp(lerp(corners.x,corners.y,fraction.x),lerp(corners.z,corners.w,fraction.x),fraction.y)*amplitude;
            frequency*=2.03;amplitude*=0.48;
        }
        float threshold=1.0-1.2*coverage;
        float cloud=saturate(smoothstep(threshold,threshold+0.2,noise)*cloudSettings.y)*smoothstep(0.0,0.16,up);
        float sunCloud=saturate(dot(direction,sunDirection)*0.5+0.5);
        float3 cloudColor=lerp(float3(0.42,0.48,0.58),float3(1.0,0.97,0.9),0.48+0.42*sunCloud);
        if(authoredSky.w>0){
            float light=saturate(skySunColorIntensity.w*0.25);
            cloudColor*=lerp(0.17,1.0,light)*lerp(0.92,1.28,sunCloud)*(1.16-0.42*cloud);
            cloudColor+=skySunColorIntensity.rgb*pow(sunAmount,8)*0.4*(1-cloud)*light;
        }
        skyColor=lerp(skyColor,cloudColor,cloud*0.9);
    }
    skyColor=CloudCoverColor(lerp(skyColor,authoredHorizon.rgb,air.y*0.58));
    float groundBlend=smoothstep(-0.12,0.02,up);float3 groundColor=authoredGround.rgb*(0.35+0.65*day)+horizon*authoredSky.rgb*0.25;
    return float4(lerp(groundColor,skyColor,groundBlend)*skyCamera.w,1);
}
float4 PSTemporal(PostOut input):SV_TARGET {float2 velocity=motionMap.SampleLevel(materialSampler,input.uv,0).xy;float3 current=currentFrame.SampleLevel(materialSampler,input.uv,0).rgb;float3 minimum=current,maximum=current;[unroll]for(int y=-1;y<=1;y++){[unroll]for(int x=-1;x<=1;x++){float3 sampleValue=currentFrame.SampleLevel(materialSampler,input.uv+float2(x,y)*temporalSettings.xy,0).rgb;minimum=min(minimum,sampleValue);maximum=max(maximum,sampleValue);}}float2 historyUv=input.uv-velocity;float valid=temporalSettings.z*step(0,historyUv.x)*step(historyUv.x,1)*step(0,historyUv.y)*step(historyUv.y,1);float3 history=clamp(historyMap.SampleLevel(materialSampler,historyUv,0).rgb,minimum,maximum);return float4(lerp(current,history,temporalSettings.w*valid),1);}
)TC3" + R"LOOK(
// Project a fixed physical contact radius onto the depth buffer. Opposing
// samples cancel the slope of an open plane, including the ground at grazing angles.
float ViewDistance(int2 pixel, int2 size) {
    float depth=sceneDepth.Load(int3(clamp(pixel,0,size-1),0));
    return cameraDepth.x / max(0.000001,cameraDepth.y-depth);
}
float Occluder(float delta,float stepDistance) {
    return clamp(delta/stepDistance,-1,1)*saturate(1-abs(delta)/cameraDepth.z);
}
float ContactShade(float2 uv) {
    int2 size=int2(round(1/temporalSettings.xy));
    int2 p=min(int2(uv*size),size-1);
    float z=ViewDistance(p,size);
    float radius=cameraDepth.w/z;
    if(radius<0.75)return 1;
    int stepPx=clamp(int(round(radius*0.4)),1,12);
    float span=max(cameraDepth.z*stepPx/radius,0.0001);
    const int2 dirs[4]={int2(1,0),int2(0,1),int2(1,1),int2(-1,1)};
    float occ=0;
    [unroll]for(int i=0;i<4;++i){
        int2 offset=dirs[i]*stepPx;
        float a=z-ViewDistance(p+offset,size),b=z-ViewDistance(p-offset,size);
        float separation=span*(i<2?1:1.4142);
        occ+=saturate(Occluder(a,separation)+Occluder(b,separation)-0.08);
    }
    return 1-lookSettings.w*0.25*occ*smoothstep(0.75,2,radius);
}
float3 DisplayCurve(float3 color) {
    if(lookSettings.x>1.5)return saturate(color);
    if(lookSettings.x<0.5)return ACES(color);
    // Softer highlight shoulder, with a shared gain to preserve the hue of
    // bright materials instead of clipping the channels independently.
    float peak=max(color.r,max(color.g,color.b));
    float gain=(1.62*peak+0.18)/(peak*(1.62*peak+0.66)+0.18);
    float3 curve=(1.62*color+0.18)/(color*(1.62*color+0.66)+0.18);
    return saturate(color*lerp(curve,gain.xxx,0.32));
}
float3 PaletteColor(float3 color,int2 cell) {
    // Dither once per logical pixel, independent of window size and frame.
    const int bayer[16]={0,8,2,10,12,4,14,6,3,11,1,9,15,7,13,5};
    float d=((bayer[(cell.y&3)*4+(cell.x&3)]+0.5)/16-0.5)*lookSettings.z;
    if(lookSettings.y<64){
        int3 index=int3(round(saturate(color+d*0.065)*31));
        return paletteMap.Load(int4(index,0)).rgb;
    }
    float3 levels=float3(7,7,3);
    return round(saturate(color+d/levels)*levels)/levels;
}
float3 DisplaySample(float2 uv) {
    // The material sampler wraps tiled textures. Clamp post filters to the
    // outer pixel so a bright highlight cannot bloom across the opposite edge.
    float2 inset=displaySettings.xy*0.5;
    return historyMap.SampleLevel(materialSampler,clamp(uv,inset,1-inset),0).rgb;
}
float3 Neighbors(float2 uv,float2 stride) {
    return 0.25*(DisplaySample(uv+float2(stride.x,0))+DisplaySample(uv-float2(stride.x,0))
                +DisplaySample(uv+float2(0,stride.y))+DisplaySample(uv-float2(0,stride.y)));
}
float4 PSDisplay(PostOut input):SV_TARGET {
    float2 uv=input.uv;
    float3 center=DisplaySample(uv);
    float3 graded=center;
    [branch]if(displaySettings.z>0){
        float3 delta=center-Neighbors(uv,displaySettings.xy);
        float detail=displaySettings.z;
        if(lookSettings.x==1){
            // Suppress ringing on silhouettes without another sample or pass.
            float contrast=dot(abs(delta),float3(0.2126,0.7152,0.0722));
            detail=lerp(detail,-0.30,smoothstep(0.04,0.19,contrast));
        }
        graded+=delta*detail;
    }
    [branch]if(gradingSettings.x>0)
        graded+=max(Neighbors(uv,displaySettings.xy*3)-gradingSettings.y,0)*gradingSettings.x;
    [branch]if(lookSettings.w>0)graded*=ContactShade(uv);
    graded=max(0,graded);
    float luma=dot(graded,float3(0.2126,0.7152,0.0722));
    graded=lerp(luma.xxx,graded,gradingSettings.z);
    graded=max(0,(graded-0.18)*gradingSettings.w+0.18);
    float2 centered=uv*2-1;
    // Screen effects belong to this frame only. They cannot trail through
    // temporal history, cover the HUD or bypass a project's palette.
    float rim=smoothstep(0.2,1.35,dot(centered,centered));
    graded=graded*(1-fxFlash.a)+fxFlash.rgb;
    graded=graded*(1-rim*fxVignette.a)+rim*fxVignette.rgb;
    float3 mapped=pow(DisplayCurve(graded),1/2.2);
    float vignette=1-displaySettings.w*rim;
    float3 outputColor=mapped*vignette;
    [branch]if(lookSettings.y>0)outputColor=PaletteColor(outputColor,int2(uv/temporalSettings.xy));
    // Composite after tone mapping and temporal accumulation to keep the
    // locator legible on either a bright or dark scene, without trailing.
    if (focusRing.z > 0) {
        float edge=abs(length(input.position.xy-focusRing.xy)-focusRing.z);
        float ink=1-smoothstep(focusRing.w+0.65,focusRing.w+1.65,edge);
        float stroke=1-smoothstep(focusRing.w-0.5,focusRing.w+0.5,edge);
        outputColor=lerp(outputColor,float3(0.02,0.04,0.06),ink*0.88);
        outputColor=lerp(outputColor,float3(0.98,0.99,1.0),stroke);
    }
    return float4(outputColor,1);
}
float4 PSUi(PostOut input):SV_TARGET {return uiMap.SampleLevel(materialSampler,input.uv,0);}
float4 VSShadow(VSIn input):SV_POSITION { float3 position,normal;ResolveSkin(input,position,normal);position+=groomDisplacement.xyz*GroomWeight(input.uv);float patch;return mul(LoadedVertex(position,world,patch),lightViewProjection); }
struct PointShadowVertex { float3 worldPosition:POSITION; };
PointShadowVertex VSPointShadow(VSIn input){PointShadowVertex output;float3 position,normal;ResolveSkin(input,position,normal);position+=groomDisplacement.xyz*GroomWeight(input.uv);float patch;output.worldPosition=LoadedVertex(position,world,patch).xyz;return output;}
struct PointShadowOutput { float4 position:SV_POSITION; uint layer:SV_RenderTargetArrayIndex; };
[maxvertexcount(18)]void GSPointShadow(triangle PointShadowVertex input[3],inout TriangleStream<PointShadowOutput> stream){[unroll]for(uint face=0;face<6;face++){[unroll]for(uint vertex=0;vertex<3;vertex++){PointShadowOutput output;output.position=mul(float4(input[vertex].worldPosition,1),pointShadowViewProjection[face]);output.layer=face;stream.Append(output);}stream.RestartStrip();}}
)LOOK" + R"RAIN(
// GPU-generated camera-local volume. Wrapping the camera and particle
// translations in metres keeps flakes anchored through origin shifts.
struct Drop {float4 position:SV_POSITION; float2 quad:TEXCOORD0; float opacity:TEXCOORD1;};
Drop VSPrecipitation(uint vertex:SV_VertexID){
    const float2 corners[6]={float2(-1,1),float2(1,1),float2(-1,-1),
                             float2(-1,-1),float2(1,1),float2(1,-1)};
    float2 quad=corners[vertex%6];
    uint seed=(vertex/6+1)*747796405u;
    uint3 h=seed*uint3(1597334677u,3812015801u,2798796415u);
    h=(h^(h>>16))*2246822519u;
    float3 random=float3(h>>8)/16777216.0;
    float3 metres=random*24+float3(precipitation.xy,0);
    float3 eye=skyCamera.xyz*precipitation.z;
    float3 offset=frac((metres-eye-weatherOrigin.xyz)/24+0.5)*24-12;
    float distanceM=length(offset);
    bool snow=air.w>0;
    float size=snow?lerp(0.012,0.032,random.z):0.004;
    float wind=authoredGround.w;
    float3 streak=snow?float3(0,0,0):float3(-wind/14,1,0)*0.105;
    float3 pos=skyCamera.xyz+(offset+streak*quad.y)/precipitation.z;
    float4 clip=mul(float4(pos,1),weatherViewProjection);
    // Minimum screen footprint keeps distant drops from flashing on and off.
    float pixels=max(size/precipitation.z,clip.w*precipitation.w);
    clip.xy+=quad*float2(pixels*weatherOrigin.w,snow?pixels:0.0);
    if(OpenToWeather(skyCamera.xyz+offset/precipitation.z)<0.5)clip=float4(0,0,-1,1);
    Drop o;o.position=clip;o.quad=quad;
    o.opacity=smoothstep(0.55,1.7,distanceM)*(1-smoothstep(8,12,distanceM))*(snow?0.94:0.46);
    return o;
}
float4 PSPrecipitation(Drop drop):SV_TARGET {
    float falloff=saturate(1-dot(drop.quad,drop.quad));
    float3 color=air.w>0?float3(1.1,1.2,1.35):float3(0.58,0.74,0.92);
    return float4(color*skyCamera.w,drop.opacity*falloff);
}
)RAIN" + R"TRACK(
// One ordered batch of projected contact marks. Depth belongs to the
// receiver, so the silhouettes neither float over ledges nor write velocity.
struct TrackData {
    float4 centerWidth;
    float4 forwardLength;
    float4 normalPhase;
    float4 colorOpacity;
    float4 pattern; // foot sign (0 = tire), compression, wet sheen, slip
};
StructuredBuffer<TrackData> groundMarks:register(t25);
struct TrackVarying {
    float4 position:SV_POSITION;
    float3 worldPosition:TEXCOORD0;
    float2 local:TEXCOORD1;
    nointerpolation float4 normalPitch:TEXCOORD2;
    nointerpolation float4 colorOpacity:TEXCOORD3;
    nointerpolation float4 pattern:TEXCOORD4;
    nointerpolation float phase:TEXCOORD5;
};
TrackVarying VSGroundMark(uint vertex:SV_VertexID) {
    const float2 corners[6]={float2(-1,1),float2(1,1),float2(-1,-1),
                             float2(-1,-1),float2(1,1),float2(1,-1)};
    TrackData stamp=groundMarks[vertex/6];
    float3 up=normalize(stamp.normalPhase.xyz);
    float3 right=normalize(cross(up,stamp.forwardLength.xyz));
    float3 forward=cross(right,up);
    TrackVarying o;
    o.local=corners[vertex%6];
    o.worldPosition=stamp.centerWidth.xyz+
        (right*(o.local.x*stamp.centerWidth.w)+forward*(o.local.y*stamp.forwardLength.w))*0.5;
    o.position=mul(float4(o.worldPosition,1),weatherViewProjection);
    o.normalPitch=float4(up,stamp.forwardLength.w/(1.1*stamp.centerWidth.w));
    o.phase=stamp.normalPhase.w;
    o.colorOpacity=stamp.colorOpacity;
    o.pattern=stamp.pattern;
    return o;
}
float TrackGrain(float2 p) {
    float3 q=frac(float3(p.xyx)*float3(.1031,.1030,.0973));
    q+=dot(q,q.yzx+33.33);
    return frac((q.x+q.y)*q.z);
}
float CurvedPad(float2 uv,float2 offset,float2 radius) {
    float2 p=abs((uv-offset)/radius);
    return sqrt(sqrt(dot(p*p,p*p)))-1;
}
// Mirrored boot last with a cut-in arch, detached heel, edge lugs,
// chevrons and a narrow welt. Gradually merge channels at low resolution.
float2 BootTread(float2 p,float aa) {
    float2 toe=float2(p.x-.12*p.y,p.y);
    float ball=CurvedPad(toe,float2(0,.41),float2(.86,.54));
    float arch=CurvedPad(p,float2(-.20,-.04),float2(.47,.39));
    float heel=CurvedPad(p,float2(-.06,-.64),float2(.72,.30));
    float edge=min(min(ball,arch),heel);
    float cover=1-smoothstep(-aa,aa,edge);
    float stripe=abs(frac(p.y*6.7-abs(p.x)*.46+.19)-.5);
    float lug=smoothstep(.096-aa,.096+aa,stripe);
    float groove=1-smoothstep(.035-aa,.035+aa,abs(edge+.29));
    float tread=max(lug,1-smoothstep(.048-aa,.048+aa,abs(edge+.09)));
    tread=lerp(tread*(1-groove),.69,smoothstep(.06,.20,aa));
    return float2(cover,tread);
}
float2 TireTread(float2 p,float aa,float slide) {
    float x=abs(p.x);
    float edge=1-smoothstep(.9-aa,1+aa,x);
    float shoulder=smoothstep(.6-aa,.6+aa,x);
    float channels=min(abs(x-.58),abs(x-.20));
    float ribs=smoothstep(.042-aa,.042+aa,channels);
    float phase=p.y-x*.56+shoulder*.31+step(0,p.x)*.18;
    float tooth=abs(frac(phase)-.5);
    float width=lerp(.085,.15,shoulder);
    float blocks=smoothstep(width-aa,width+aa,tooth);
    float tread=lerp(blocks,.76,saturate(slide+smoothstep(.045,.25,fwidth(p.y))))*ribs;
    tread=lerp(tread,.69,smoothstep(.09,.3,aa));
    return float2(edge,lerp(tread,.85,slide*.78));
}
float4 PSGroundMark(TrackVarying mark):SV_TARGET {
    int3 pixel=int3(mark.position.xy,0);
    float z=sceneDepth.Load(pixel);
    float3 n=mark.normalPitch.xyz;
    float3 surface=SurfacePosition(mark.position.xy*viewSize.zw,z);
    float separation=abs(dot(surface-mark.worldPosition,n))*precipitation.z;
    float3 toEye=skyCamera.xyz-mark.worldPosition;
    float distanceM=length(toEye)*precipitation.z;
    float tolerance=clamp(.004+distanceM*distanceM*.000005,.004,.025);
    clip(z>=1?-1:tolerance-separation);

    float2 p=mark.local;
    float aa=clamp(fwidth(p.x),.007,.48);
    float2 mask;
    if(mark.pattern.x==0) {
        // Phase advances with rolling distance and never restarts at a join.
        p.y=p.y*mark.normalPitch.w+mark.phase;
        mask=TireTread(p,aa,mark.pattern.w);
    } else {
        p.x*=mark.pattern.x;
        mask=BootTread(p,max(aa,.95*fwidth(p.y)));
    }
    float grain=TrackGrain(floor(float2(p.x,frac(p.y))*float2(47,37)))-.5;
    grain*=1-smoothstep(.008,.09,aa);
    float compression=mark.pattern.y;
    float imprint=mask.x*mask.y;
    float cover=mask.x*lerp(.075+.33*compression,1,mask.y);
    float3 lightDir=normalize(-skySunDirectionRadius.xyz);
    float ndl=saturate(dot(n,lightDir));
    float4 lightPos=mul(float4(mark.worldPosition,1),lightViewProjection);
    float shadow=lerp(1,FilterShadow(lightPos,ndl),styleSettings.z);
    // A shallow bank follows the boundary on the lit side of each groove.
    float2 slope=float2(ddx(imprint),ddy(imprint));
    float2 projected=mul(float4(lightDir,0),weatherViewProjection).xy*float2(1,-1);
    float bank=dot(slope,projected)*rsqrt(max(1e-5,dot(projected,projected)));
    float relief=clamp(bank*compression*1.6,-.52,.85);
    float3 light=.24+authoredSky.rgb*.18+.72*skySunColorIntensity.rgb*skySunColorIntensity.w*ndl*shadow;
    float3 shade=mark.colorOpacity.rgb*light*(1+grain*.25+relief-.22*compression*imprint);
    shade+=max(0,relief)*.11*light;
    float3 h=normalize(normalize(toEye)+lightDir);
    float glint=pow(saturate(dot(n,h)),48)*shadow*mark.pattern.z;
    shade+=skySunColorIntensity.rgb*(.16*glint);
    float haze=exp(-air.x*distanceM*smoothstep(0,22,distanceM));
    return float4(shade*skyCamera.w,saturate(cover*mark.colorOpacity.w*(1+grain*.22)*haze));
}
)TRACK" + R"FX(
struct ParticleData {
    float4 centerClip;
    float2 motion;
    float radius;
    uint flags; // streak, glow, additive, soft intersection
    float4 color;
};
StructuredBuffer<ParticleData> particles:register(t26);
struct ParticleVarying {
    float4 position:SV_POSITION;
    float2 local:TEXCOORD0;
    nointerpolation float4 color:TEXCOORD1;
    nointerpolation float2 depthAndRadius:TEXCOORD2;
    nointerpolation uint flags:TEXCOORD3;
};
ParticleVarying VSParticle(uint vertex:SV_VertexID) {
    const float2 corners[6]={float2(-1,1),float2(1,1),float2(-1,-1),
                             float2(-1,-1),float2(1,1),float2(1,-1)};
    ParticleData p=particles[vertex/6];
    ParticleVarying o;
    o.flags=p.flags;
    o.local=corners[vertex%6];
    o.position=p.centerClip;
    // Keep unresolved sparks stable while conserving their projected energy.
    float z=p.centerClip.w;
    float radius=max(p.radius,z*viewSize.w*1.55/fxProjection.y);
    float2 offset=o.local*radius;
    if ((p.flags&16)!=0) {
        float span=length(p.motion);
        float2 axis=span>.00001?p.motion/span:float2(0,1);
        offset=axis*(offset.y+0.5*span*o.local.y)+float2(axis.y,-axis.x)*offset.x;
    } else if ((p.flags&1)!=0) {
        float speed=length(p.motion);
        float2 axis=speed>.00001?p.motion/speed:float2(0,1);
        float trail=min(speed/32,12*p.radius);
        offset=axis*(offset.y+trail*(o.local.y-1)*.5)+float2(axis.y,-axis.x)*offset.x;
    } else if ((p.flags&32)!=0) {
        offset=p.motion*offset.x+float2(-p.motion.y,p.motion.x)*offset.y*.72;
    }
    o.position.xy+=offset*fxProjection.xy;
    o.depthAndRadius=float2(z,p.radius);
    float coverage=p.radius/radius;
    float nearFade=saturate((z-fxProjection.z/fxProjection.w)/max(.00001,p.radius*.6));
    o.color=float4(p.color.rgb*skyCamera.w,p.color.a*coverage*coverage*nearFade*exp(-air.x*z*precipitation.z));
    return o;
}
float4 PSParticle(ParticleVarying p):SV_TARGET {
    float z=sceneDepth.Load(int3(p.position.xy,0));
    clip(z-p.position.z);
    float fade=p.color.a;
    if ((p.flags&8)!=0 && z<1) {
        float sceneZ=fxProjection.z/max(.000001,fxProjection.w-z);
        fade*=saturate((sceneZ-p.depthAndRadius.x)/max(.00001,p.depthAndRadius.y*.75));
    }
    float2 q=p.local;
    float r2=dot(q,q);
    float shape;
    if ((p.flags&16)!=0) {
        shape=saturate(1-q.x*q.x)*(1-smoothstep(.93,1,abs(q.y)));
    } else if ((p.flags&2)!=0) {
        float edge=saturate(1-r2);
        shape=edge*edge*(.45+1.55*exp2(-24*r2));
    } else if ((p.flags&1)!=0) {
        float head=q.y*.5+.5;
        float u=q.x/(.20+.80*head);
        shape=saturate(1-u*u)*smoothstep(0,.85,head)*(1-smoothstep(.5,1,r2));
    } else {
        float d=saturate(1-r2);
        shape=(p.flags&8)!=0?d*d:smoothstep(0,.34,d);
    }
    float opacity=saturate(shape*fade);
    // A zero source alpha leaves the existing color intact for additive FX.
    return float4(p.color.rgb*opacity,(p.flags&4)!=0?0:opacity);
}
)FX";

inline bool compile_shader(const char* entry, const char* profile, ComPtr<ID3DBlob>& blob, std::string& error) {
    ComPtr<ID3DBlob> messages;
    const HRESULT status = D3DCompile(shader_source.data(), shader_source.size(), "tc_runtime.hlsl", nullptr, nullptr, entry, profile,
                                      D3DCOMPILE_ENABLE_STRICTNESS, 0, &blob, &messages);
    if (FAILED(status)) {
        error = messages ? std::string(static_cast<const char*>(messages->GetBufferPointer()), messages->GetBufferSize()) : "D3D shader compilation failed.";
        return false;
    }
    return true;
}

// One list drives both the native build tool and the cross-build fallback.
template<class Consumer>
bool compile_all(Consumer consume, std::string& error) {
    for (const char* entry : {"VSMain", "PSMain", "VSShadow", "VSPost", "VSPointShadow",
                              "GSPointShadow", "PSTemporal", "PSDisplay", "PSUi", "PSAtmosphere",
                              "VSPrecipitation", "PSPrecipitation", "VSGroundMark", "PSGroundMark",
                              "VSParticle", "PSParticle", "PSVolume", "VSFiber",
                              "PSReceiver", "PSSurface", "PSSurfaceReceiver", "PSLayer", "PSLightTransfer"}) {
        const char* profile = *entry=='V' ? "vs_5_0" : (*entry=='G' ? "gs_5_0" : "ps_5_0");
        ComPtr<ID3DBlob> blob;
        if (!compile_shader(entry,profile,blob,error)) {
            error = std::string(entry) + ": " + error;
            return false;
        }
        consume(entry,blob);
    }
    return true;
}
}  // namespace tc::runtime::shaders
