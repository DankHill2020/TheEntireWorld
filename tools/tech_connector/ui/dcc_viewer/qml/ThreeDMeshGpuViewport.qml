import QtQuick
import QtQuick3D
import QtQuick3D.Helpers
import TechConnector 1.0

Rectangle {
    id: root
    color: "#090e14"
    property color sceneClearColor: "#090e14"
    property color skyHorizonColor: "#8db4d8"
    property color skyGroundColor: "#182433"
    property bool realisticSky: false
    property real cloudCoverage: 0.42
    property real cloudDensity: 0.72
    property string lightingModel: "physically_based"
    property string toneCurve: "classic"
    property real lookSaturation: 1.0
    property real lookContrast: 1.0
    property real lookVignette: 0.0
    property real lookBloom: 0.0
    property real lookBloomThreshold: 1.05
    property real contactShade: 0.35
    property bool pointTextures: false
    property string viewportMode: "shaded"
    property real viewportExposure: 1.0
    property bool showEditorGrid: true
    property bool largeScenePerformanceMode: false
    property bool twoSidedScene: false
    property color keyLightColor: "#fff2db"
    property real keyLightBrightness: 1.15
    property real keyLightEulerX: -38
    property real keyLightEulerY: -28
    property color fillLightColor: "#a9c9ff"
    property real fillLightBrightness: 0.45

    property vector3d cameraEye: Qt.vector3d(0, 1.2, 6)
    property vector3d cameraTarget: Qt.vector3d(0, 0, 0)
    property real cameraFov: 45
    property real cameraAspect: 0
    property bool leftHandedCamera: false
    property color materialColor: "#7d91aa"
    property real materialRoughness: 0.5
    property real materialMetalness: 0.0
    property real materialOpacity: 1.0
    property real materialTransmission: 0.0
    property real materialIor: 1.5
    property real materialThickness: 0.0
    property real materialClearcoat: 0.0
    property color materialAttenuationColor: "#ffffff"
    property real materialAttenuationDistance: 1000.0
    property url baseColorTexture: ""
    property url normalTexture: ""
    property url roughnessTexture: ""
    property url metalnessTexture: ""
    property url emissionTexture: ""
    property url opacityTexture: ""
    property var mediaTextureDescriptors: ({})
    property real mediaTimelineSeconds: 0.0
    property bool mediaTimelinePlaying: false
    property bool proceduralTextureReady: false
    property bool proceduralNativeReady: false
    property url proceduralFragmentShader: ""
    property color materialEmission: "#000000"
    property url environmentTexture: ""
    property real environmentExposure: 1.0
    property bool skinReady: false
    property real skinMatrixHeight: 1
    property real skinInfluenceTextureWidth: 1
    property real skinInfluenceTextureHeight: 1
    property real skinMaxInfluencePairs: 1
    property var skinMaterialDescriptors: []
    property var skinMaterialObjects: []
    property real effectTransmission: 0.92
    property real effectIor: 1.33
    property real effectThickness: 0.18
    property real effectRoughness: 0.06
    property real effectClearcoat: 0.45
    property color effectAttenuationColor: "#b8e8ff"
    property real effectAttenuationDistance: 2.0

    Canvas {
        id: skyCanvas
        anchors.fill: parent
        visible: root.realisticSky
        z: -10
        onPaint: {
            const ctx = getContext("2d")
            ctx.reset()
            const sky = ctx.createLinearGradient(0, 0, 0, height)
            sky.addColorStop(0.0, root.sceneClearColor)
            sky.addColorStop(0.58, root.skyHorizonColor)
            sky.addColorStop(1.0, root.skyGroundColor)
            ctx.fillStyle = sky
            ctx.fillRect(0, 0, width, height)

            const sunX = width * (0.5 - root.keyLightEulerY / 360.0)
            const sunY = height * Math.max(0.08, Math.min(0.7, 0.48 + root.keyLightEulerX / 180.0))
            const sunRadius = Math.max(18, Math.min(width, height) * 0.055)
            const sun = ctx.createRadialGradient(sunX, sunY, 0, sunX, sunY, sunRadius)
            sun.addColorStop(0.0, root.keyLightColor)
            sun.addColorStop(0.14, root.keyLightColor)
            sun.addColorStop(1.0, "transparent")
            ctx.fillStyle = sun
            ctx.fillRect(sunX - sunRadius, sunY - sunRadius, sunRadius * 2, sunRadius * 2)

            const cloudAlpha = Math.max(0, Math.min(0.72, root.cloudDensity * 0.42))
            const cloudCount = Math.max(0, Math.round(5 + root.cloudCoverage * 11))
            ctx.fillStyle = Qt.rgba(0.96, 0.97, 1.0, cloudAlpha)
            for (let index = 0; index < cloudCount; ++index) {
                const x = ((index * 0.173 + 0.07) % 1.0) * width
                const y = (0.16 + ((index * 0.137) % 0.34)) * height
                const radius = (0.045 + (index % 4) * 0.012) * width
                ctx.beginPath()
                ctx.ellipse(x, y, radius, radius * 0.2)
                ctx.ellipse(x + radius * 0.42, y - radius * 0.08, radius * 0.65, radius * 0.25)
                ctx.ellipse(x - radius * 0.35, y + radius * 0.02, radius * 0.55, radius * 0.18)
                ctx.fill()
            }
        }
    }

    onSceneClearColorChanged: skyCanvas.requestPaint()
    onSkyHorizonColorChanged: skyCanvas.requestPaint()
    onSkyGroundColorChanged: skyCanvas.requestPaint()
    onKeyLightColorChanged: skyCanvas.requestPaint()
    onKeyLightEulerXChanged: skyCanvas.requestPaint()
    onKeyLightEulerYChanged: skyCanvas.requestPaint()
    onCloudCoverageChanged: skyCanvas.requestPaint()
    onCloudDensityChanged: skyCanvas.requestPaint()

    function mediaDescriptor(channel, fallbackUrl) {
        let descriptor = mediaTextureDescriptors && mediaTextureDescriptors[channel]
            ? mediaTextureDescriptors[channel] : null
        return descriptor || {
            path: fallbackUrl,
            source_type: "image",
            playback: {}
        }
    }

    MediaTextureSource { id: baseColorMedia; x: -10000; descriptor: root.mediaDescriptor("base_color", root.baseColorTexture); timelineSeconds: root.mediaTimelineSeconds; timelinePlaying: root.mediaTimelinePlaying }
    MediaTextureSource { id: normalMedia; x: -10000; descriptor: root.mediaDescriptor("normal", root.normalTexture); timelineSeconds: root.mediaTimelineSeconds; timelinePlaying: root.mediaTimelinePlaying }
    MediaTextureSource { id: roughnessMedia; x: -10000; descriptor: root.mediaDescriptor("specular_roughness", root.roughnessTexture); timelineSeconds: root.mediaTimelineSeconds; timelinePlaying: root.mediaTimelinePlaying }
    MediaTextureSource { id: metalnessMedia; x: -10000; descriptor: root.mediaDescriptor("metalness", root.metalnessTexture); timelineSeconds: root.mediaTimelineSeconds; timelinePlaying: root.mediaTimelinePlaying }
    MediaTextureSource { id: emissionMedia; x: -10000; descriptor: root.mediaDescriptor("emission_color", root.emissionTexture); timelineSeconds: root.mediaTimelineSeconds; timelinePlaying: root.mediaTimelinePlaying }
    MediaTextureSource { id: opacityMedia; x: -10000; descriptor: root.mediaDescriptor("opacity", root.opacityTexture); timelineSeconds: root.mediaTimelineSeconds; timelinePlaying: root.mediaTimelinePlaying }
    Texture {
        id: sceneNormalMap
        source: normalMedia.animated ? "" : root.normalTexture
        sourceItem: normalMedia.animated ? normalMedia : null
        generateMipmaps: true
        minFilter: Texture.LinearMipMapLinear
        magFilter: Texture.Linear
    }
    Texture {
        id: sceneRoughnessMap
        source: roughnessMedia.animated ? "" : root.roughnessTexture
        sourceItem: roughnessMedia.animated ? roughnessMedia : null
        generateMipmaps: true
        minFilter: Texture.LinearMipMapLinear
        magFilter: Texture.Linear
    }
    Texture {
        id: sceneMetalnessMap
        source: metalnessMedia.animated ? "" : root.metalnessTexture
        sourceItem: metalnessMedia.animated ? metalnessMedia : null
        generateMipmaps: true
        minFilter: Texture.LinearMipMapLinear
        magFilter: Texture.Linear
    }
    Texture {
        id: sceneEmissionMap
        source: emissionMedia.animated ? "" : root.emissionTexture
        sourceItem: emissionMedia.animated ? emissionMedia : null
        generateMipmaps: true
        minFilter: Texture.LinearMipMapLinear
        magFilter: Texture.Linear
    }
    Texture {
        id: sceneOpacityMap
        source: opacityMedia.animated ? "" : root.opacityTexture
        sourceItem: opacityMedia.animated ? opacityMedia : null
        generateMipmaps: true
        minFilter: Texture.LinearMipMapLinear
        magFilter: Texture.Linear
    }
    DynamicProceduralTextureData {
        id: proceduralTextureData
        objectName: "proceduralTexture"
    }

    function rebuildSkinMaterials() {
        for (let index = 0; index < skinMaterialObjects.length; ++index)
            skinMaterialObjects[index].destroy()
        let created = []
        let descriptors = skinMaterialDescriptors.length > 0 ? skinMaterialDescriptors : [{
            color: root.materialColor,
            roughness: root.materialRoughness,
            metalness: root.materialMetalness,
            opacity: 1.0,
            emission: "#000000",
            baseColorTexture: "",
            useBaseColorTexture: false,
            normalTexture: "", useNormalTexture: false,
            roughnessTexture: "", useRoughnessTexture: false,
            metalnessTexture: "", useMetalnessTexture: false,
            emissionTexture: "", useEmissionTexture: false,
            opacityTexture: "", useOpacityTexture: false
        }]
        for (let index = 0; index < descriptors.length; ++index) {
            let descriptor = descriptors[index]
            let material = skinMaterialFactory.createObject(skinModel, {
                tcBaseColor: descriptor.color,
                tcRoughness: descriptor.roughness,
                tcMetalness: descriptor.metalness,
                tcOpacity: descriptor.opacity,
                tcEmission: descriptor.emission,
                tcShadingModel: descriptor.shadingModelCode || 0,
                tcSubsurfaceWeight: descriptor.subsurfaceWeight || 0.0,
                tcSubsurfaceColor: descriptor.subsurfaceColor || "#ff9b88",
                tcClearcoat: descriptor.clearcoat || 0.0,
                tcClearcoatRoughness: descriptor.clearcoatRoughness || 0.1,
                tcSheen: descriptor.sheen || 0.0,
                tcAnisotropy: descriptor.anisotropy || 0.0,
                tcBaseColorTexture: descriptor.baseColorTexture,
                tcBaseColorTextureSource: descriptor.baseColorTextureSource || {},
                tcUseBaseColorTexture: descriptor.useBaseColorTexture,
                tcNormalTexture: descriptor.normalTexture,
                tcNormalTextureSource: descriptor.normalTextureSource || {},
                tcUseNormalTexture: descriptor.useNormalTexture,
                tcRoughnessTexture: descriptor.roughnessTexture,
                tcRoughnessTextureSource: descriptor.roughnessTextureSource || {},
                tcUseRoughnessTexture: descriptor.useRoughnessTexture,
                tcMetalnessTexture: descriptor.metalnessTexture,
                tcMetalnessTextureSource: descriptor.metalnessTextureSource || {},
                tcUseMetalnessTexture: descriptor.useMetalnessTexture,
                tcEmissionTexture: descriptor.emissionTexture,
                tcEmissionTextureSource: descriptor.emissionTextureSource || {},
                tcUseEmissionTexture: descriptor.useEmissionTexture,
                tcOpacityTexture: descriptor.opacityTexture,
                tcOpacityTextureSource: descriptor.opacityTextureSource || {},
                tcMediaTimelineSeconds: root.mediaTimelineSeconds,
                tcMediaTimelinePlaying: root.mediaTimelinePlaying,
                tcUseOpacityTexture: descriptor.useOpacityTexture,
                tcMatrixHeight: root.skinMatrixHeight,
                tcInfluenceTextureWidth: root.skinInfluenceTextureWidth,
                tcInfluenceTextureHeight: root.skinInfluenceTextureHeight,
                tcMaxInfluencePairs: root.skinMaxInfluencePairs,
                tcInfluenceData: skinInfluenceTextureData,
                tcMatrixData: skinMatrixTextureData
            })
            if (material)
                created.push(material)
        }
        skinMaterialObjects = created
        skinModel.materials = created
    }

    onSkinMaterialDescriptorsChanged: Qt.callLater(rebuildSkinMaterials)
    onSkinMatrixHeightChanged: {
        for (let index = 0; index < skinMaterialObjects.length; ++index)
            skinMaterialObjects[index].tcMatrixHeight = skinMatrixHeight
    }
    onSkinInfluenceTextureWidthChanged: {
        for (let index = 0; index < skinMaterialObjects.length; ++index)
            skinMaterialObjects[index].tcInfluenceTextureWidth = skinInfluenceTextureWidth
    }
    onSkinInfluenceTextureHeightChanged: {
        for (let index = 0; index < skinMaterialObjects.length; ++index)
            skinMaterialObjects[index].tcInfluenceTextureHeight = skinInfluenceTextureHeight
    }
    onSkinMaxInfluencePairsChanged: {
        for (let index = 0; index < skinMaterialObjects.length; ++index)
            skinMaterialObjects[index].tcMaxInfluencePairs = skinMaxInfluencePairs
    }
    onMediaTimelineSecondsChanged: {
        for (let index = 0; index < skinMaterialObjects.length; ++index)
            skinMaterialObjects[index].tcMediaTimelineSeconds = mediaTimelineSeconds
    }
    onMediaTimelinePlayingChanged: {
        for (let index = 0; index < skinMaterialObjects.length; ++index)
            skinMaterialObjects[index].tcMediaTimelinePlaying = mediaTimelinePlaying
    }

    View3D {
        id: sceneView
        objectName: "sceneView"
        anchors.centerIn: parent
        width: root.cameraAspect > 0 ? Math.min(root.width, root.height * root.cameraAspect) : root.width
        height: root.cameraAspect > 0 ? Math.min(root.height, root.width / root.cameraAspect) : root.height
        renderMode: View3D.Offscreen
        // Quick3D is right-handed. Reflect just the scene, preserving UI text and overlays.
        transform: Scale {
            origin.x: sceneView.width / 2
            xScale: root.leftHandedCamera ? -1 : 1
        }

        environment: ExtendedSceneEnvironment {
            backgroundMode: root.realisticSky ? SceneEnvironment.Transparent : SceneEnvironment.Color
            clearColor: root.sceneClearColor
            antialiasingMode: SceneEnvironment.MSAA
            antialiasingQuality: root.largeScenePerformanceMode
                ? SceneEnvironment.Medium : SceneEnvironment.High
            tonemapMode: root.toneCurve === "filmic" ? SceneEnvironment.TonemapModeFilmic
                       : root.toneCurve === "linear" ? SceneEnvironment.TonemapModeLinear
                       : SceneEnvironment.TonemapModeAces
            colorAdjustmentsEnabled: root.lookSaturation !== 1 || root.lookContrast !== 1
            adjustmentSaturation: root.lookSaturation
            adjustmentContrast: root.lookContrast
            vignetteEnabled: root.lookVignette > 0
            vignetteStrength: root.lookVignette
            // Temporal accumulation blurs thin rig controls and moving mesh
            // edges while orbiting, then visibly snaps sharp after release.
            // High-quality MSAA is stable on every interactive camera frame.
            temporalAAEnabled: false
            // Plain DCC materials opt out. Dense scenes retain interactive orbit.
            glowEnabled: !root.largeScenePerformanceMode && root.lookBloom > 0
            glowStrength: root.lookBloom
            glowBloom: 0
            glowHDRMinimumValue: root.lookBloomThreshold
            ditheringEnabled: true
            aoEnabled: !root.largeScenePerformanceMode && root.contactShade > 0
            aoStrength: root.contactShade * 100
            probeExposure: root.environmentExposure * root.viewportExposure
            lightProbe: root.environmentTexture.toString().length > 0 ? environmentProbe : null
        }

        Texture {
            id: environmentProbe
            source: root.environmentTexture
            generateMipmaps: true
            minFilter: Texture.LinearMipMapLinear
            magFilter: Texture.Linear
        }

        Node {
            id: sceneRoot

            Node {
                id: cameraTargetNode
                position: root.cameraTarget
            }

            PerspectiveCamera {
                id: sceneCamera
                position: root.cameraEye
                fieldOfView: root.cameraFov
                fieldOfViewOrientation: PerspectiveCamera.Vertical
                clipNear: 0.01
                clipFar: 100000
                lookAtNode: cameraTargetNode
            }

            DirectionalLight {
                eulerRotation.x: root.keyLightEulerX
                eulerRotation.y: root.keyLightEulerY
                brightness: root.keyLightBrightness * root.viewportExposure
                color: root.keyLightColor
                castsShadow: !root.largeScenePerformanceMode
                shadowFactor: 35
            }

            DirectionalLight {
                eulerRotation.x: 35
                eulerRotation.y: 145
                brightness: root.fillLightBrightness * root.viewportExposure
                color: root.fillLightColor
            }

            Model {
                visible: root.showEditorGrid
                y: -0.002
                geometry: DynamicEditorGridGeometry {}
                castsShadows: false
                receivesShadows: false
                materials: [PrincipledMaterial {
                    lighting: PrincipledMaterial.NoLighting
                    baseColor: "#304052"
                    opacity: 0.46
                    alphaMode: PrincipledMaterial.Blend
                    cullMode: Material.NoCulling
                }]
            }

            Model {
                visible: root.viewportMode !== "wireframe"
                castsShadows: !root.largeScenePerformanceMode
                receivesShadows: !root.largeScenePerformanceMode
                geometry: DynamicSceneGeometry {
                    objectName: "sceneGeometry"
                }
                materials: root.proceduralNativeReady ? [nativeProceduralMaterial] : [principledMaterial]
                PrincipledMaterial {
                    id: principledMaterial
                    lighting: root.viewportMode === "unlit" || root.lightingModel === "unlit"
                        ? PrincipledMaterial.NoLighting
                        : PrincipledMaterial.FragmentLighting
                    baseColor: root.viewportMode === "lighting_only" ? "#b8bec7" : "#ffffff"
                    vertexColorsEnabled: root.viewportMode !== "lighting_only"
                    roughness: root.materialRoughness
                    metalness: root.materialMetalness
                    opacity: root.materialOpacity
                    alphaMode: root.materialOpacity < 0.999 ? PrincipledMaterial.Blend : PrincipledMaterial.Opaque
                    transmissionFactor: root.materialTransmission
                    indexOfRefraction: root.materialIor
                    thicknessFactor: root.materialThickness
                    clearcoatAmount: root.materialClearcoat
                    attenuationColor: root.materialAttenuationColor
                    attenuationDistance: root.materialAttenuationDistance
                    // Closed local meshes should never reveal their dark
                    // interior. Imported scenes remain two-sided because DCC
                    // transforms can legitimately reverse winding.
                    cullMode: root.twoSidedScene ? Material.NoCulling : Material.BackFaceCulling
                    baseColorMap: Texture {
                        source: root.viewportMode === "lighting_only" || root.proceduralTextureReady || baseColorMedia.animated ? "" : root.baseColorTexture
                        sourceItem: root.viewportMode !== "lighting_only" && !root.proceduralTextureReady && baseColorMedia.animated ? baseColorMedia : null
                        textureData: root.viewportMode !== "lighting_only" && root.proceduralTextureReady ? proceduralTextureData : null
                        generateMipmaps: true
                        minFilter: root.pointTextures ? Texture.Nearest : Texture.Linear
                        mipFilter: root.pointTextures ? Texture.Nearest : Texture.Linear
                        magFilter: root.pointTextures ? Texture.Nearest : Texture.Linear
                    }
                    normalMap: root.normalTexture.toString().length > 0 || normalMedia.animated ? sceneNormalMap : null
                    roughnessMap: root.roughnessTexture.toString().length > 0 || roughnessMedia.animated ? sceneRoughnessMap : null
                    metalnessMap: root.metalnessTexture.toString().length > 0 || metalnessMedia.animated ? sceneMetalnessMap : null
                    emissiveFactor: Qt.vector3d(root.materialEmission.r, root.materialEmission.g, root.materialEmission.b)
                    emissiveMap: root.emissionTexture.toString().length > 0 || emissionMedia.animated ? sceneEmissionMap : null
                    opacityMap: root.opacityTexture.toString().length > 0 || opacityMedia.animated ? sceneOpacityMap : null
                }
                ProceduralMaterial {
                    id: nativeProceduralMaterial
                    tcFragmentShader: root.proceduralFragmentShader
                    tcTime: root.mediaTimelineSeconds
                }
            }

            Model {
                visible: root.viewportMode === "wireframe"
                geometry: DynamicSceneWireGeometry {
                    objectName: "sceneWireGeometry"
                }
                castsShadows: false
                receivesShadows: false
                materials: [PrincipledMaterial {
                    lighting: PrincipledMaterial.NoLighting
                    baseColor: "#b9e9ff"
                    cullMode: Material.NoCulling
                }]
            }

            Model {
                geometry: DynamicEffectGeometry {
                    objectName: "effectGeometry"
                }
                castsShadows: false
                receivesShadows: true
                materials: [PrincipledMaterial {
                    baseColor: "#ffffff"
                    vertexColorsEnabled: true
                    lighting: PrincipledMaterial.NoLighting
                    alphaMode: PrincipledMaterial.Blend
                    cullMode: Material.NoCulling
                    baseColorMap: Texture {
                        textureData: RadialEffectTextureData {}
                        generateMipmaps: true
                        minFilter: Texture.LinearMipMapLinear
                        magFilter: Texture.Linear
                    }
                }]
            }

            Model {
                geometry: DynamicEffectGeometry {
                    objectName: "effectAlphaGeometry"
                }
                castsShadows: false
                receivesShadows: true
                materials: [PrincipledMaterial {
                    baseColor: "#ffffff"
                    vertexColorsEnabled: true
                    lighting: PrincipledMaterial.NoLighting
                    alphaMode: PrincipledMaterial.Blend
                    cullMode: Material.NoCulling
                    baseColorMap: Texture {
                        textureData: RadialEffectTextureData {}
                        generateMipmaps: true
                        minFilter: Texture.LinearMipMapLinear
                        magFilter: Texture.Linear
                    }
                }]
            }

            Model {
                geometry: DynamicEffectGeometry {
                    objectName: "effectRefractiveGeometry"
                }
                castsShadows: false
                receivesShadows: true
                materials: [PrincipledMaterial {
                    baseColor: "#b8e8ff"
                    vertexColorsEnabled: true
                    lighting: PrincipledMaterial.FragmentLighting
                    alphaMode: PrincipledMaterial.Blend
                    cullMode: Material.NoCulling
                    roughness: root.effectRoughness
                    specularAmount: 1.0
                    transmissionFactor: root.effectTransmission
                    thicknessFactor: root.effectThickness
                    indexOfRefraction: root.effectIor
                    clearcoatAmount: root.effectClearcoat
                    attenuationColor: root.effectAttenuationColor
                    attenuationDistance: root.effectAttenuationDistance
                    baseColorMap: Texture {
                        textureData: RadialEffectTextureData {}
                        generateMipmaps: true
                        minFilter: Texture.LinearMipMapLinear
                        magFilter: Texture.Linear
                    }
                }]
            }

            Model {
                geometry: DynamicEffectMeshGeometry {
                    objectName: "effectMeshGeometry"
                }
                instancing: DynamicEffectInstancing {
                    objectName: "effectMeshInstancing"
                }
                castsShadows: true
                receivesShadows: true
                materials: [PrincipledMaterial {
                    baseColor: "#ffffff"
                    vertexColorsEnabled: true
                    lighting: PrincipledMaterial.FragmentLighting
                    roughness: 0.48
                    specularAmount: 0.7
                    cullMode: Material.NoCulling
                }]
            }

            Model {
                id: skinModel
                visible: root.skinReady
                castsShadows: !root.largeScenePerformanceMode
                receivesShadows: !root.largeScenePerformanceMode
                geometry: DynamicSkinnedSceneGeometry {
                    objectName: "skinGeometry"
                }
                materials: []
            }

            DynamicRgba32TextureData {
                id: skinInfluenceTextureData
                objectName: "skinInfluenceTexture"
            }

            DynamicRgba32TextureData {
                id: skinMatrixTextureData
                objectName: "skinMatrixTexture"
            }

            Component {
                id: skinMaterialFactory
                ExactEightSkinMaterial {}
            }

        }
    }
}
