void MAIN()
{
    vec4 base = tcUseBaseColorTexture ? texture(tcBaseColorMap, UV0) : tcBaseColor;
    float opacity = tcOpacity * (tcUseOpacityTexture ? texture(tcOpacityMap, UV0).r : 1.0);
    BASE_COLOR = vec4(base.rgb, base.a * opacity);
    float authoredRoughness = tcUseRoughnessTexture ? texture(tcRoughnessMap, UV0).r : tcRoughness;
    bool isSkin = tcShadingModel == 1;
    bool isCoated = tcShadingModel == 2;
    bool isCloth = tcShadingModel == 3;
    bool isHair = tcShadingModel == 4;
    ROUGHNESS = isCoated ? mix(authoredRoughness, tcClearcoatRoughness, tcClearcoat) :
                isCloth ? max(authoredRoughness, 0.58) :
                isHair ? max(0.2, authoredRoughness * (1.0 - abs(tcAnisotropy) * 0.35)) : authoredRoughness;
    METALNESS = tcUseMetalnessTexture ? texture(tcMetalnessMap, UV0).r : tcMetalness;
    EMISSIVE_COLOR = tcUseEmissionTexture ? texture(tcEmissionMap, UV0).rgb : tcEmission.rgb;
    if (tcShadingModel == 5)
        EMISSIVE_COLOR += base.rgb;
    // Qt Quick 3D owns the final light loop. These conservative grazing and
    // transmission terms keep Garden's character preview consistent with the
    // native player without baking scene lighting into the albedo.
    float facing = clamp(dot(normalize(NORMAL), normalize(VIEW_VECTOR)), 0.0, 1.0);
    if (isSkin)
        EMISSIVE_COLOR += base.rgb * tcSubsurfaceColor.rgb * tcSubsurfaceWeight * (1.0 - facing) * 0.075;
    else if (isCloth || isHair)
        EMISSIVE_COLOR += base.rgb * tcSheen * pow(1.0 - facing, 4.0) * 0.08;
    if (tcUseNormalTexture) {
        vec3 tangentNormal = texture(tcNormalMap, UV0).xyz * 2.0 - 1.0;
        vec3 dpdx = dFdx(VAR_WORLD_POSITION);
        vec3 dpdy = dFdy(VAR_WORLD_POSITION);
        vec2 duvdx = dFdx(UV0);
        vec2 duvdy = dFdy(UV0);
        vec3 tangentRaw = dpdx * duvdy.y - dpdy * duvdx.y;
        vec3 binormalRaw = -dpdx * duvdy.x + dpdy * duvdx.x;
        if (dot(tangentRaw, tangentRaw) > 1.0e-12 && dot(binormalRaw, binormalRaw) > 1.0e-12) {
            vec3 tangent = normalize(tangentRaw);
            vec3 binormal = normalize(binormalRaw);
            NORMAL = normalize(mat3(tangent, binormal, normalize(NORMAL)) * tangentNormal);
        }
    }
}
