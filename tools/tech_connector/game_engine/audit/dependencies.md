# Garden dependencies and distribution decisions

**Decide which files a creator can redistribute before advertising a shipping target.** This engineering inventory covers direct dependencies, selected local package metadata and known content. It is neither a complete software bill of materials nor legal advice. No dependencies were installed or upgraded. No final installer was unpacked. Local versions can differ from release artifacts.

## Product terms come first

[Tech Connector Community Source License TC-2026.2](../../LICENSE.md#L1) describes itself as a pre-release draft requiring qualified review. It identifies the product as source-available and describes activated entitlements. It defines games as outputs and recognizes ownership of those outputs. Section 5 separately addresses redistributing a product containing the software and hosting services. Section 8 reserves third-party terms. [Output definition](../../LICENSE.md#L64) · [Ownership](../../LICENSE.md#L88) · [Redistribution](../../LICENSE.md#L132) · [Third-party materials](../../LICENSE.md#L188)

Ask the rights holder and counsel to publish an explicit runtime distribution schedule. Identify redistributable player binaries, runtime libraries, game code, cooked content, patches, dedicated servers, browser hosting and streamed deployments. Separately address game recipients, offline operation, creator entitlement, source packages and modifications. A creator needs an answer about shipping the embedded player even when they own every original asset.

## Current inventory

| Boundary | Evidence and version | Engineering action |
| --- | --- | --- |
| Native build | [CMake](../native/CMakeLists.txt#L1) requires 3.24 or newer, sets project tc_graph_runtime 0.1.0 and uses C++23 target features. | Record compiler, standard library, SDK, toolchain and runtime redistributable versions for each binary. Keep development tools outside player packages. |
| Native runtime | [Core](../native/CMakeLists.txt#L121) links graph runtime. Windows uses D3D11, D3D12, DXGI, D3DCompiler, WIC, D2D, DirectWrite, BCrypt, XAudio2, XInput and OS services. [Android](../native/CMakeLists.txt#L285) links EGL, GLESv3 and AAudio. [Browser](../native/CMakeLists.txt#L9) uses Emscripten. | Classify platform-provided libraries separately from copied libraries. Check redistribution terms against the exact SDK inventory. Keep private SDK headers, device credentials and restricted logs out of public builds. |
| Garden UI | [Workspace](../../ui/game_engine/engine_workspace.py#L12) imports PySide6. [Runtime requirements](../../packaging/requirements-runtime.txt#L1) permit 6.10.1 to below 6.12. Local PySide6, Essentials and Addons are 6.11.1. | Inventory actual Qt modules and plugins per installer. Record the chosen commercial or applicable open-source basis, module exceptions, notices, source availability and replacement rights. Recheck frozen and store distribution. [Qt for Python](https://doc.qt.io/qtforpython-6/licenses.html) · [Qt licensing guidance](https://www.qt.io/development/open-source-lgpl-obligations) |
| Code and tooling | Local Python metadata lists FastMCP 3.4.7 and ONNX 1.23.2 under Apache-2.0, ONNX Runtime 1.32.0 and beartype 0.22.9 under MIT, Pillow 13.0.0 under MIT-CMU and NumPy 2.5.2 with multiple notices. [Build packaging](../../packaging/requirements-build.txt#L1) permits PyInstaller 6.21 to below 7. Local version is 6.22.0. | Preserve direct and bundled notices. Verify optional integrations separately. Record model and dataset rights independently of inference code. Review the [PyInstaller exception](https://pyinstaller.org/en/stable/license.html) alongside every bundled component. |
| Media | Local imageio 2.37.4 and imageio-ffmpeg 0.6.0 declare BSD-2-Clause. The wheel includes an FFmpeg executable labeled 7.1. The local Qt installation also contains avcodec-61 and related DLLs. [Media discovery](../rendering/media_texture_service.py#L122) checks Qt components. | Enumerate both binary families if shipped. Capture actual build configurations, enabled codecs, license texts and corresponding source obligations. Review patent and regional issues separately before enabling distribution. [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg) · [Qt Multimedia](https://doc.qt.io/qt-6/qtmultimedia-index.html) · [FFmpeg licensing](https://www.ffmpeg.org/legal.html) |

### Version control for dependencies

The current requirements mix ranges, exact pins and environment markers. Generate one reviewed lock per platform and interpreter, recording wheel hashes, native libraries and build flags. Treat the [optional feature list](../../packaging/requirements-optional.txt#L1) as separate inputs. For instance, turning on OpenCV, a background-removal model or sentence embeddings can add codecs, model weights and transitive binary packages. Compare a minimal package and a fully enabled package and show the extra download size and rights records before enabling the feature for release.

Require a separate review when replacing a static library, enabling an optional compiler backend or changing a model provider. Recheck the matching license and notices at the exact pinned revision. Links to current upstream sources are useful for selection, but a release archive should preserve the exact text that accompanied its binaries.

## Starter assets

[John's manifest](../assets/builtin/default_character/manifest.json#L5) records source and native-cache hashes, [mesh names](../assets/builtin/default_character/manifest.json#L28) and [retarget mappings](../assets/builtin/default_character/manifest.json#L59). Its 65 lines do not establish redistribution permission for the mesh, textures, skeleton or source FBX. Attach an ownership or permission record for each before public sample distribution.

The [motion library](../assets/builtin/default_character/motions/library.json#L3) mixes licenses. Its top-level URL points only to CC0. The [loader](../assets/default_character_service.py#L106) checks attribution fields, role coverage and cache hashes. Keep these checks and generate credits from the roles actually shipped.

- [Quaternius](https://quaternius.com/packs/universalanimationlibrary.html) and [KayKit by Kay Lousberg](https://kaylousberg.itch.io/kaykit-character-animations) identify the reviewed animations as CC0. Preserve provenance and edition. [Local records](../assets/builtin/default_character/motions/library.json#L45) · [KayKit roles](../assets/builtin/default_character/motions/library.json#L208)
- [100STYLE](https://www.ianxmason.com/100style/) uses [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Retain the [recorded credit](../assets/builtin/default_character/motions/library.json#L58) for Ian Mason, Sebastian Starke and Taku Komura.
- [Open Motion Project](https://accad.osu.edu/research/motion-lab/mocap-system-and-data) uses [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/). Preserve the [ACCAD / Ohio State credit](../assets/builtin/default_character/motions/library.json#L74). Include applicable license links, source references and changes such as resampling or retargeting for attributed clips.

## Candidates for evaluation

These are candidate evaluation versions observed upstream, with no adoption implied.

| Candidate | Scope and decision |
| --- | --- |
| [SDL 3.4.22](https://github.com/libsdl-org/SDL/releases/tag/release-3.4.22) | Evaluate windowing, gamepads and audio first. Benchmark the [GPU API](https://wiki.libsdl.org/SDL3/CategoryGPU) separately. Preserve [zlib notices](https://raw.githubusercontent.com/libsdl-org/SDL/main/LICENSE.txt) and identify changed sources. |
| [SDL_shadercross 3.0.0 source version](https://raw.githubusercontent.com/libsdl-org/SDL_shadercross/main/CMakeLists.txt) | [No published release listed](https://github.com/libsdl-org/SDL_shadercross/releases). Pin a reviewed commit for offline shader compilation. Review its [zlib terms](https://raw.githubusercontent.com/libsdl-org/SDL_shadercross/main/LICENSE.txt), [SPIRV-Cross](https://raw.githubusercontent.com/KhronosGroup/SPIRV-Cross/main/LICENSE), [DXC](https://raw.githubusercontent.com/microsoft/DirectXShaderCompiler/main/LICENSE.TXT) and shipped compiler artifacts independently. |
| [Dawn v20261225.195847](https://github.com/google/dawn/releases/tag/v20261225.195847) | Evaluate a native WebGPU approach against SDL GPU on identical scenes. Keep one default implementation per backend. Review [Dawn and Tint notices](https://raw.githubusercontent.com/google/dawn/main/LICENSE) including BSD-style conditions, additional terms and all fetched dependencies. |
| [Jolt Physics 5.7.0](https://github.com/jrouwe/JoltPhysics/releases/tag/v5.7.0) | Evaluate behind the current physics interface. Preserve [MIT notices](https://raw.githubusercontent.com/jrouwe/JoltPhysics/master/LICENSE). Compare contact stability, replay drift, ragdolls, memory and CPU on the same fixtures before migration. |

## Acceptance

Generate separate signed inventories for editor, tools, native game, server and browser payloads. Each shipped file needs a digest, origin, exact version or commit, target, distribution basis and applicable notices. Verify a clean build against the inventory and flag unknown files, missing credits, private SDK content and unreviewed codec changes. Resolve release questions without blocking local development.

