from __future__ import annotations

from pathlib import Path
import json
import os

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.build_profile_service import (
    BUILD_PLATFORM_TARGETS,
    SUPPORTED_BUILD_PLATFORMS,
    plan_build_profile,
    supported_build_platforms,
)
from tech_connector.game_engine.integration import runtime_platform_matrix_service as service
from tech_connector.game_engine.runtime.tc_player_build_service import (
    PlayerBuildReceipt,
    build_android_headless_player,
    build_portable_headless_player,
    build_player_for_target,
    build_web_player,
    runtime_platform_capabilities,
)
from tech_connector.game_engine.integration.android_runtime_qualification_service import (
    qualify_android_apk_lifecycle,
    qualify_android_headless_runtime,
)
from tech_connector.game_engine.integration.web_runtime_qualification_service import (
    qualify_web_browser_matrix,
)
from tech_connector.game_engine.runtime.android_toolchain_service import discover_android_toolchain
from tech_connector.game_engine.runtime.emscripten_toolchain_service import discover_emscripten_toolchain


def test_build_profiles_distinguish_selectable_targets_from_shipped_platforms(tmp_path):
    assert "android" in BUILD_PLATFORM_TARGETS
    android_available = bool(discover_android_toolchain().get("available"))
    assert ("android" in SUPPORTED_BUILD_PLATFORMS) is android_available
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    level_path = tmp_path / "Level.tclevel"; level_path.write_text("{}", encoding="utf-8")
    level = database.register_asset(level_path, "tc.level")

    windows = plan_build_profile(database, {"platform": "windows", "entry_level": level.asset_id})
    android = plan_build_profile(database, {"platform": "android", "entry_level": level.asset_id})

    assert windows.ready is True
    assert android.ready is android_available
    expected = "android_headless_bundle_only" if android_available else "platform_toolchain_unavailable"
    assert any(row.code == expected for row in android.diagnostics)


def test_runtime_capabilities_fail_closed_for_every_unimplemented_target(tmp_path):
    targets = runtime_platform_capabilities()["targets"]
    assert targets["windows"]["package_builder"] is True
    assert targets["windows"]["renderer"] == "Direct3D 11 / Direct3D 12"
    for target in ("linux", "macos", "ios", "xbox_series_xs", "ps5", "openxr", "handheld_ar"):
        assert targets[target]["package_builder"] is False
        assert targets[target]["requirements"]
        try:
            build_player_for_target(tmp_path / "scene.tcscene", tmp_path / "out", target=target)
        except NotImplementedError as exc:
            assert target in str(exc)
        else:
            raise AssertionError(f"{target} was incorrectly accepted as implemented")
    android_available = bool(discover_android_toolchain().get("available"))
    assert targets["android"]["package_builder"] is android_available
    assert targets["android"]["headless_player"] is android_available
    assert targets["android"]["windowed_player"] is android_available
    assert targets["android"]["renderer"] == ("OpenGL ES 3" if android_available else "none")
    assert targets["android"]["device_qualified"] is False
    assert targets["android"]["requirements"]
    web_available = bool(discover_emscripten_toolchain().get("available"))
    assert targets["web"]["package_builder"] is web_available
    assert targets["web"]["windowed_player"] is web_available
    assert targets["web"]["renderer"] == ("WebGL 2" if web_available else "none")
    assert targets["web"]["requirements"]


def test_web_player_builder_packages_all_browser_artifacts(tmp_path, monkeypatch):
    import tech_connector.game_engine.runtime.tc_player_build_service as player

    scene = tmp_path / "Source.tcscene"; scene.write_text("scene", encoding="utf-8")
    output = tmp_path / "web"
    manifest = output / "Content" / "main.tcruntime"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("TC_RUNTIME\t1\n", encoding="utf-8")
    compiled = PlayerBuildReceipt(scene=scene, runtime_manifest=manifest, entities=2, graph_operations=3)

    def fake_run(command, **_kwargs):
        if "--build" in command:
            build = Path(command[command.index("--build") + 1])
            for suffix in ("html", "js", "wasm", "data"):
                (build / f"tc_web_app.{suffix}").write_bytes(suffix.encode("ascii"))
        class Completed:
            returncode = 0
            stdout = ""
            stderr = ""
        return Completed()

    monkeypatch.setattr(player.subprocess, "run", fake_run)
    monkeypatch.setattr(player, "_collect_player_assets", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(player, "validate_packaged_assets", lambda *_args, **_kwargs: {"status": "passed"})
    receipt = build_web_player(scene, output, compiled_receipt=compiled, toolchain={
        "available": True, "python": "python", "emcmake": "emcmake.py", "cmake": "cmake",
        "ninja": "ninja", "node": "node", "em_config": ".emscripten", "version": "test",
    })

    assert receipt.player_executable == output / "tc_web_app.html"
    assert all((output / f"tc_web_app.{suffix}").is_file() for suffix in ("html", "js", "wasm", "data"))
    build = json.loads((output / "TC_PLAYER_BUILD.json").read_text(encoding="utf-8"))
    assert build["schema"] == "tech_connector.web_player_build.v1"
    assert build["validation"]["status"] == "passed_build_only"
    assert build["validation"]["executed_in_browser"] is False


def test_web_browser_matrix_keeps_cross_engine_coverage_fail_closed(tmp_path):
    reports = []
    for name, version in (("chrome", "Google Chrome 157"), ("edge", "Microsoft Edge 158")):
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps({
            "schema": "tech_connector.web_runtime_qualification.v1",
            "status": "passed_chromium_hardware",
            "browser": {"version": version, "webgl_renderer": "NVIDIA D3D11"},
            "claims": {
                "graphics_hardware_qualified": True,
                "web_audio_qualified": True,
                "browser_storage_qualified": True,
                "pointer_input_qualified": True,
            },
        }), encoding="utf-8")
        reports.append(path)

    result = qualify_web_browser_matrix(reports, tmp_path / "matrix")

    assert result["status"] == "passed_windows_chromium"
    assert all(result["checks"].values())
    assert result["claims"]["windows_chromium_matrix_qualified"] is True
    assert result["claims"]["browser_matrix_qualified"] is False
    assert result["missing_cross_engine_targets"] == ["firefox", "safari"]


def test_matching_unix_hosts_expose_real_headless_package_builders_only():
    assert supported_build_platforms("Linux") == ("linux",)
    assert supported_build_platforms("Darwin") == ("macos",)
    linux = runtime_platform_capabilities("linux")["targets"]["linux"]
    macos = runtime_platform_capabilities("macos")["targets"]["macos"]
    assert linux == {
        **linux, "package_builder": True, "headless_player": True,
        "windowed_player": False, "renderer": "Null (headless)",
    }
    assert macos == {
        **macos, "package_builder": True, "headless_player": True,
        "windowed_player": False, "renderer": "Null (headless)",
    }


def test_android_toolchain_discovery_selects_complete_newest_ndk(tmp_path):
    sdk = tmp_path / "Android" / "Sdk"
    for version in ("25.1.1", "27.2.2"):
        toolchain = sdk / "ndk" / version / "build" / "cmake" / "android.toolchain.cmake"
        toolchain.parent.mkdir(parents=True)
        toolchain.write_text("toolchain", encoding="utf-8")
    binary_suffix = ".exe" if os.name == "nt" else ""
    cmake_bin = sdk / "cmake" / "3.22.1" / "bin"
    cmake_bin.mkdir(parents=True)
    (cmake_bin / f"cmake{binary_suffix}").write_text("cmake", encoding="utf-8")
    (cmake_bin / f"ninja{binary_suffix}").write_text("ninja", encoding="utf-8")

    discovered = discover_android_toolchain(
        environment={"ANDROID_SDK_ROOT": str(sdk), "PATH": ""}, sdk_root=sdk,
    )

    assert discovered["available"] is True
    assert discovered["ndk_version"] == "27.2.2"
    assert Path(discovered["toolchain_file"]).is_file()


def test_android_headless_bundle_is_elf_validated_but_never_device_qualified(tmp_path, monkeypatch):
    import tech_connector.game_engine.runtime.tc_player_build_service as player

    scene = tmp_path / "Source.tcscene"; scene.write_text("scene", encoding="utf-8")
    output = tmp_path / "android"
    manifest = output / "Content" / "main.tcruntime"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("TC_RUNTIME\t1\n", encoding="utf-8")
    compiled = PlayerBuildReceipt(scene=scene, runtime_manifest=manifest, entities=2, graph_operations=3)

    def fake_artifacts(_toolchain, build_directory, *, abi, api_level):
        assert (abi, api_level) == ("arm64-v8a", 28)
        header = bytearray(64); header[:4] = b"\x7fELF"; header[4] = 2; header[5] = 1
        header[18:20] = (183).to_bytes(2, "little")
        executable = build_directory / "tc_player"; executable.write_bytes(header)
        library = build_directory / "libtc_graph_runtime.so"; library.write_bytes(header)
        return executable, library

    monkeypatch.setattr(player, "_android_native_artifacts", fake_artifacts)
    monkeypatch.setattr(player, "_collect_player_assets", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(player, "validate_packaged_assets", lambda *_args, **_kwargs: {"status": "passed"})
    receipt = build_android_headless_player(
        scene, output, compiled_receipt=compiled,
        toolchain={
            "available": True, "cmake": "cmake", "ninja": "ninja", "toolchain_file": "toolchain",
            "sdk_root": "sdk", "ndk_version": "27.2",
        },
    )

    assert receipt.validation["status"] == "passed_build_only"
    assert receipt.validation["executed_on_device"] is False
    assert receipt.validation["device_qualified"] is False
    assert receipt.validation["apk_or_aab"] is False
    assert receipt.validation["elf"]["player"]["architecture"] == "aarch64"
    assert (output / "TCPlayer").read_bytes().startswith(b"\x7fELF")
    assert (output / "libtc_graph_runtime.so").is_file()
    assert "--headless" in (output / "PlayAndroid.sh").read_text(encoding="utf-8")
    assert b"\r\n" not in (output / "PlayAndroid.sh").read_bytes()
    assert (output / "PlayAndroid.sh").read_bytes().startswith(b"#!/system/bin/sh\n")


def test_android_runtime_qualification_distinguishes_emulator_from_hardware(tmp_path, monkeypatch):
    import hashlib
    import tech_connector.game_engine.integration.android_runtime_qualification_service as service

    package = tmp_path / "package"
    (package / "Content").mkdir(parents=True)
    (package / "TCPlayer").write_bytes(b"player")
    (package / "libtc_graph_runtime.so").write_bytes(b"runtime")
    (package / "Content" / "main.tcruntime").write_bytes(b"scene")
    (package / "PlayAndroid.sh").write_text("#!/system/bin/sh\n", encoding="utf-8")
    (package / "TC_PLAYER_BUILD.json").write_text(json.dumps({
        "schema": "tech_connector.android_headless_player_build.v1",
        "target": "android", "abi": "x86_64", "api_level": 28,
        "headless_only": True, "installable_package": False,
        "graph_operations": 2,
        "validation": {"status": "passed_build_only"},
    }), encoding="utf-8")
    hashes = {
        "TCPlayer": hashlib.sha256(b"player").hexdigest(),
        "main.tcruntime": hashlib.sha256(b"scene").hexdigest(),
        "libtc_graph_runtime.so": hashlib.sha256(b"runtime").hexdigest(),
    }

    def fake_run(command, **_kwargs):
        joined = " ".join(map(str, command))
        if " get-state" in joined:
            return {"command": command, "returncode": 0, "stdout": "device\n", "stderr": ""}
        if "sha256sum" in joined:
            name = next(name for name in hashes if name in joined)
            return {"command": command, "returncode": 0, "stdout": hashes[name] + "  file\n", "stderr": ""}
        if "PlayAndroid.sh" in joined:
            return {"command": command, "returncode": 0,
                    "stdout": (
                        "OK template_ready event.emit\n"
                        "OK player_move character.move\n"
                        "TC_PLAYER_OK frames=120 entities=9 events=4\n"
                    ),
                    "stderr": ""}
        return {"command": command, "returncode": 0, "stdout": "", "stderr": ""}

    properties = {
        "sys.boot_completed": "1", "ro.product.cpu.abi": "x86_64",
        "ro.product.cpu.abilist": "x86_64", "ro.kernel.qemu": "1",
        "ro.product.model": "sdk_gphone64_x86_64",
    }
    monkeypatch.setattr(service, "_run", fake_run)
    monkeypatch.setattr(service, "_property", lambda _adb, _serial, name, **_kwargs: properties.get(name, ""))
    result = qualify_android_headless_runtime(package, tmp_path / "out", serial="emulator-5554")

    assert result["status"] == "passed_emulator"
    assert all(result["checks"].values())
    assert result["claims"]["executed_in_android"] is True
    assert result["claims"]["emulator_qualified"] is True
    assert result["claims"]["physical_device_qualified"] is False
    assert result["claims"]["application_lifecycle_qualified"] is False
    assert result["runtime"]["expected_graph_operations"] == 2
    assert result["runtime"]["traced_graph_operations"] == 2


def test_android_apk_lifecycle_qualification_requires_runtime_and_lifecycle_evidence(
    tmp_path, monkeypatch,
):
    import hashlib
    import tech_connector.game_engine.integration.android_runtime_qualification_service as android_service

    apk = tmp_path / "TechConnector-debug.apk"; apk.write_bytes(b"apk")
    build = tmp_path / "TC_ANDROID_APK_BUILD.json"
    build.write_text(json.dumps({
        "schema": "tech_connector.android_debug_apk_build.v1",
        "status": "passed_debug_apk_build",
        "apk": str(apk), "apk_sha256": hashlib.sha256(b"apk").hexdigest(),
        "package_name": "com.techconnector.runtime.qualification",
        "signature": {"kind": "debug", "production_trusted": False},
    }), encoding="utf-8")
    launch_count = 0

    def fake_run(command, **_kwargs):
        nonlocal launch_count
        joined = " ".join(map(str, command))
        if " get-state" in joined:
            stdout = "device\n"
        elif " install -r " in joined:
            stdout = "Success\n"
        elif " pm clear " in joined:
            stdout = "Success\n"
        elif " run-as " in joined:
            stdout = json.dumps({
                "schema": "tech_connector.android_app_runtime.v1", "status": "passed",
                "frames": 120, "entities": 9, "events": 7, "error": "",
                "renderer": "gles3", "rendered_frames": 120,
                "surface_width": 1080, "surface_height": 2400,
                "touch_events": 1,
                "storage_roundtrip": True, "audio_callbacks": 4, "audio_frames": 768,
            })
        elif " pull " in joined:
            from PIL import Image, ImageDraw
            target = Path(command[-1])
            image = Image.new("RGB", (640, 960), (4, 8, 32))
            draw = ImageDraw.Draw(image)
            draw.rectangle((160, 240, 480, 720), fill=(90, 180, 110))
            image.save(target)
            stdout = "1 file pulled\n"
        elif " am start " in joined:
            launch_count += 1
            stdout = (
                "Starting: Intent\n" if launch_count == 1
                else "Status: ok\nLaunchState: HOT\n"
            )
        elif " logcat -d " in joined:
            stdout = "\n".join((
                "TC_ANDROID_LIFECYCLE event=create", "TC_ANDROID_LIFECYCLE event=start",
                "TC_ANDROID_LIFECYCLE event=resume", "TC_ANDROID_LIFECYCLE event=window_focus_gained",
                "TC_ANDROID_APP_OK frames=120 entities=9 events=7 renderer=gles3 rendered_frames=120",
                "TC_ANDROID_LIFECYCLE event=pause", "TC_ANDROID_LIFECYCLE event=stop",
                "TC_ANDROID_LIFECYCLE event=start", "TC_ANDROID_LIFECYCLE event=resume",
            ))
        else:
            stdout = ""
        return {"command": command, "returncode": 0, "stdout": stdout, "stderr": ""}

    properties = {
        "sys.boot_completed": "1", "ro.product.cpu.abi": "x86_64",
        "ro.kernel.qemu": "1", "ro.product.model": "sdk_gphone64_x86_64",
    }
    monkeypatch.setattr(android_service, "_run", fake_run)
    monkeypatch.setattr(android_service, "_property", lambda _adb, _serial, name, **_kwargs: properties.get(name, ""))
    monkeypatch.setattr(android_service.time, "sleep", lambda _seconds: None)
    result = qualify_android_apk_lifecycle(build, tmp_path / "apk-out", serial="emulator-5554")

    assert result["status"] == "passed_emulator"
    assert all(result["checks"].values())
    assert result["claims"]["installable_apk_qualified"] is True
    assert result["claims"]["application_lifecycle_qualified"] is True
    assert result["claims"]["physical_device_qualified"] is False
    assert result["claims"]["renderer_qualified"] is True
    assert result["claims"]["touch_input_qualified"] is True
    assert result["claims"]["scoped_storage_qualified"] is True
    assert result["claims"]["mobile_audio_qualified"] is True


def test_linux_headless_package_uses_shared_runtime_manifest_and_native_binary(tmp_path, monkeypatch):
    import tech_connector.game_engine.runtime.tc_player_build_service as player

    scene = tmp_path / "Source.tcscene"; scene.write_text("scene", encoding="utf-8")
    output = tmp_path / "package"
    manifest = output / "Content" / "main.tcruntime"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("TC_RUNTIME\t1\n", encoding="utf-8")
    binary = tmp_path / "native" / "tc_player"; binary.parent.mkdir()
    binary.write_bytes(b"native-linux-player")
    (binary.parent / "libtc_graph_runtime.so").write_bytes(b"native-linux-runtime")
    compiled = PlayerBuildReceipt(scene=scene, runtime_manifest=manifest, entities=2, graph_operations=3)
    monkeypatch.setattr(player, "_host_runtime_target", lambda *_args, **_kwargs: "linux")
    monkeypatch.setattr(player, "validate_packaged_assets", lambda *_args, **_kwargs: {"status": "passed"})
    monkeypatch.setattr(player, "validate_player_package", lambda *_args, **_kwargs: {"status": "passed"})

    receipt = build_portable_headless_player(
        scene, output, target="linux", player_executable=binary, compiled_receipt=compiled,
    )

    assert receipt.player_executable == output / "TCPlayer"
    assert receipt.player_executable.read_bytes() == b"native-linux-player"
    assert (output / "libtc_graph_runtime.so").read_bytes() == b"native-linux-runtime"
    assert (output / "Play.sh").read_text(encoding="utf-8").startswith("#!/bin/sh")
    assert (output / "TC_PLAYER_BUILD.json").is_file()


def test_platform_matrix_qualifies_windows_without_promoting_other_targets(tmp_path, monkeypatch):
    package = tmp_path / "package"; package.mkdir()
    renderer = tmp_path / "d3d12_renderer.json"
    renderer.write_text(json.dumps({
        "schema": "tech_connector.renderer_visibility_qualification.v1",
        "status": "passed", "qualified": True, "renderer_backend": "d3d12",
        "checks": {"requested_backend_executed": True},
    }), encoding="utf-8")
    monkeypatch.setattr(
        service, "validate_player_package",
        lambda *_args, **_kwargs: {"status": "passed", "renderer": "headless"},
    )
    monkeypatch.setattr(
        service, "validate_windowed_player",
        lambda *_args, **_kwargs: {"status": "passed", "renderer": "d3d11"},
    )

    report = service.assess_runtime_platform_matrix(
        tmp_path / "qualification", package_directory=package,
        windows_renderer_qualification=renderer,
    )
    rows = {row["target"]: row for row in report["targets"]}
    assert report["status"] == "partial"
    assert report["checks"]["windows_package_executed"] is True
    assert report["checks"]["current_host_package_executed"] is True
    assert report["checks"]["full_reference_hardware_matrix"] is False
    assert rows["windows"]["status"] == "qualified"
    assert rows["windows"]["renderer_qualified"] is True
    assert rows["windows"]["qualified_renderer_backends"] == ["d3d11", "d3d12"]
    assert report["windows_renderer_qualification"]["valid"] is True
    assert rows["android"]["status"] == "not_qualified"
    assert report["checks"]["android_runtime_executed"] is False
    assert report["runtime_platform_gate_ready"] is False
    assert report["receipt"]["status"] == "failed"
    assert Path(report["report_path"]).is_file()
    assert Path(report["receipt_path"]).is_file()


def test_complete_reference_matrix_emits_scorecard_evidence(tmp_path, monkeypatch):
    from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
        build_unreal_parity_scorecard,
    )

    package = tmp_path / "package"; package.mkdir()
    monkeypatch.setattr(service, "UNREAL_REFERENCE_TARGETS", ("windows",))
    monkeypatch.setattr(
        service, "validate_player_package",
        lambda *_args, **_kwargs: {"status": "passed", "renderer": "headless"},
    )
    monkeypatch.setattr(
        service, "validate_windowed_player",
        lambda *_args, **_kwargs: {"status": "passed", "renderer": "d3d11"},
    )

    result = service.assess_runtime_platform_matrix(
        tmp_path / "qualification", package_directory=package,
    )
    scorecard = build_unreal_parity_scorecard(tmp_path, receipts=[result["receipt"]])
    runtime = next(row for row in scorecard["dimensions"] if row["dimension_id"] == "core_runtime")
    gate = next(row for row in runtime["gates"] if row["gate_id"] == "runtime.platforms")

    assert result["status"] == "passed"
    assert result["runtime_platform_gate_ready"] is True
    assert result["receipt"]["status"] == "passed"
    assert gate["status"] == "passed"


def test_platform_matrix_records_linux_headless_evidence_without_claiming_windowed_parity(
    tmp_path, monkeypatch,
):
    package = tmp_path / "package"; package.mkdir()
    monkeypatch.setattr(service.platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        service, "runtime_platform_capabilities",
        lambda: runtime_platform_capabilities("linux"),
    )
    monkeypatch.setattr(
        service, "validate_player_package",
        lambda *_args, **_kwargs: {"status": "passed", "renderer": "headless"},
    )
    monkeypatch.setattr(
        service, "validate_windowed_player",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("must not launch a window")),
    )

    report = service.assess_runtime_platform_matrix(
        tmp_path / "qualification", package_directory=package,
    )
    rows = {row["target"]: row for row in report["targets"]}
    assert report["host"]["target"] == "linux"
    assert report["checks"]["current_host_package_executed"] is True
    assert report["checks"]["full_reference_hardware_matrix"] is False
    assert rows["linux"]["status"] == "headless_qualified"
    assert rows["linux"]["headless_qualified_on_host"] is True
    assert rows["linux"]["windowed_qualified_on_host"] is False
    assert rows["linux"]["qualified_on_hardware"] is False


def test_platform_matrix_records_android_emulator_without_claiming_hardware_parity(
    tmp_path, monkeypatch,
):
    package = tmp_path / "package"; package.mkdir()
    android = tmp_path / "android_runtime_qualification.json"
    android.write_text(json.dumps({
        "schema": "tech_connector.android_runtime_qualification.v1",
        "status": "passed_emulator",
        "claims": {
            "executed_in_android": True, "headless_runtime_qualified": True,
            "emulator_qualified": True, "physical_device_qualified": False,
            "application_lifecycle_qualified": False, "renderer_qualified": False,
        },
    }), encoding="utf-8")
    monkeypatch.setattr(service, "validate_player_package", lambda *_args, **_kwargs: {"status": "passed"})
    monkeypatch.setattr(service, "validate_windowed_player", lambda *_args, **_kwargs: {"status": "passed"})

    report = service.assess_runtime_platform_matrix(
        tmp_path / "qualification", package_directory=package,
        android_runtime_qualification=android,
    )
    rows = {row["target"]: row for row in report["targets"]}
    assert report["checks"]["android_runtime_executed"] is True
    assert rows["android"]["status"] == "emulator_headless_qualified"
    assert rows["android"]["headless_qualified_on_host"] is True
    assert rows["android"]["emulator_headless_qualified"] is True
    assert rows["android"]["qualified_on_hardware"] is False
    assert report["runtime_platform_gate_ready"] is False


def test_platform_matrix_records_chromium_web_runtime_without_claiming_browser_matrix(
    tmp_path, monkeypatch,
):
    package = tmp_path / "package"; package.mkdir()
    web = tmp_path / "web_runtime_qualification.json"
    web.write_text(json.dumps({
        "schema": "tech_connector.web_runtime_qualification.v1",
        "status": "passed_chromium_software",
        "claims": {
            "webassembly_package_qualified": True,
            "browser_runtime_qualified": True,
            "webgl2_renderer_qualified": True,
            "pointer_input_qualified": True,
            "chromium_software_renderer_qualified": True,
            "graphics_hardware_qualified": True,
            "web_audio_qualified": True,
            "browser_storage_qualified": True,
            "browser_matrix_qualified": False,
        },
    }), encoding="utf-8")
    monkeypatch.setattr(service, "validate_player_package", lambda *_args, **_kwargs: {"status": "passed"})
    monkeypatch.setattr(service, "validate_windowed_player", lambda *_args, **_kwargs: {"status": "passed"})

    report = service.assess_runtime_platform_matrix(
        tmp_path / "qualification", package_directory=package,
        web_runtime_qualification=web,
    )
    row = next(row for row in report["targets"] if row["target"] == "web")
    assert report["checks"]["web_runtime_executed"] is True
    assert row["status"] == "chromium_hardware_runtime_qualified"
    assert row["browser_runtime_qualified"] is True
    assert row["webgl2_renderer_qualified"] is True
    assert row["pointer_input_qualified"] is True
    assert row["qualified_on_hardware"] is False
    assert row["graphics_hardware_qualified"] is True
    assert row["web_audio_qualified"] is True
    assert row["browser_storage_qualified"] is True
    assert row["requirements"] == ["browser-matrix qualification"]
    assert report["runtime_platform_gate_ready"] is False


def test_platform_matrix_combines_hardware_runtime_and_cross_engine_browser_evidence(
    tmp_path, monkeypatch,
):
    package = tmp_path / "package"; package.mkdir()
    web = tmp_path / "web_runtime_qualification.json"
    web.write_text(json.dumps({
        "schema": "tech_connector.web_runtime_qualification.v1",
        "status": "passed_chromium_hardware",
        "claims": {
            "webassembly_package_qualified": True, "browser_runtime_qualified": True,
            "webgl2_renderer_qualified": True, "pointer_input_qualified": True,
            "graphics_hardware_qualified": True, "web_audio_qualified": True,
            "browser_storage_qualified": True,
        },
    }), encoding="utf-8")
    matrix = tmp_path / "web_browser_matrix_qualification.json"
    matrix.write_text(json.dumps({
        "schema": "tech_connector.web_browser_matrix_qualification.v1",
        "status": "passed_cross_engine",
        "claims": {
            "browser_matrix_qualified": True,
            "cross_engine_browser_matrix_qualified": True,
        },
    }), encoding="utf-8")
    monkeypatch.setattr(service, "validate_player_package", lambda *_args, **_kwargs: {"status": "passed"})
    monkeypatch.setattr(service, "validate_windowed_player", lambda *_args, **_kwargs: {"status": "passed"})

    report = service.assess_runtime_platform_matrix(
        tmp_path / "qualification", package_directory=package,
        web_runtime_qualification=web, web_browser_matrix_qualification=matrix,
    )
    row = next(row for row in report["targets"] if row["target"] == "web")

    assert row["qualified_on_hardware"] is True
    assert row["browser_matrix_qualified"] is True
    assert row["requirements"] == []
    assert len(report["captured_artifacts"]) == 2


def test_platform_matrix_records_android_apk_lifecycle_without_claiming_renderer(
    tmp_path, monkeypatch,
):
    package = tmp_path / "package"; package.mkdir()
    android = tmp_path / "android_apk_lifecycle_qualification.json"
    android.write_text(json.dumps({
        "schema": "tech_connector.android_apk_lifecycle_qualification.v1",
        "status": "passed_emulator",
        "claims": {
            "executed_in_android": True, "runtime_qualified": True,
            "installable_apk_qualified": True, "application_lifecycle_qualified": True,
            "emulator_qualified": True, "physical_device_qualified": False,
            "renderer_qualified": False,
        },
    }), encoding="utf-8")
    monkeypatch.setattr(service, "validate_player_package", lambda *_args, **_kwargs: {"status": "passed"})
    monkeypatch.setattr(service, "validate_windowed_player", lambda *_args, **_kwargs: {"status": "passed"})

    report = service.assess_runtime_platform_matrix(
        tmp_path / "qualification", package_directory=package,
        android_runtime_qualification=android,
    )
    row = next(row for row in report["targets"] if row["target"] == "android")
    assert row["status"] == "emulator_application_qualified"
    assert row["installable_apk_qualified"] is True
    assert row["application_lifecycle_qualified"] is True
    assert row["qualified_on_hardware"] is False
    assert report["runtime_platform_gate_ready"] is False


def test_platform_matrix_records_android_emulator_renderer_without_claiming_hardware(
    tmp_path, monkeypatch,
):
    package = tmp_path / "package"; package.mkdir()
    android = tmp_path / "android_apk_lifecycle_qualification.json"
    android.write_text(json.dumps({
        "schema": "tech_connector.android_apk_lifecycle_qualification.v1",
        "status": "passed_emulator",
        "claims": {
            "executed_in_android": True, "runtime_qualified": True,
            "installable_apk_qualified": True, "application_lifecycle_qualified": True,
            "emulator_qualified": True, "physical_device_qualified": False,
            "renderer_qualified": True, "touch_input_qualified": True,
            "scoped_storage_qualified": True, "mobile_audio_qualified": True,
        },
    }), encoding="utf-8")
    monkeypatch.setattr(service, "validate_player_package", lambda *_args, **_kwargs: {"status": "passed"})
    monkeypatch.setattr(service, "validate_windowed_player", lambda *_args, **_kwargs: {"status": "passed"})

    report = service.assess_runtime_platform_matrix(
        tmp_path / "qualification", package_directory=package,
        android_runtime_qualification=android,
    )
    row = next(row for row in report["targets"] if row["target"] == "android")
    assert row["status"] == "emulator_mobile_runtime_qualified"
    assert row["windowed_qualified_on_host"] is True
    assert row["renderer_qualified"] is True
    assert row["touch_input_qualified"] is True
    assert row["scoped_storage_qualified"] is True
    assert row["mobile_audio_qualified"] is True
    assert row["qualified_on_hardware"] is False
    assert report["runtime_platform_gate_ready"] is False


def test_platform_matrix_records_deployed_aab_without_claiming_play_store(
    tmp_path, monkeypatch,
):
    package = tmp_path / "package"; package.mkdir()
    android = tmp_path / "android_runtime.json"
    android.write_text(json.dumps({
        "schema": "tech_connector.android_apk_lifecycle_qualification.v1",
        "status": "passed_emulator",
        "claims": {
            "executed_in_android": True, "runtime_qualified": True,
            "installable_apk_qualified": True, "application_lifecycle_qualified": True,
            "emulator_qualified": True, "physical_device_qualified": False,
            "renderer_qualified": True, "touch_input_qualified": True,
            "scoped_storage_qualified": True, "mobile_audio_qualified": True,
        },
    }), encoding="utf-8")
    aab = tmp_path / "android_aab.json"
    aab.write_text(json.dumps({
        "schema": "tech_connector.android_aab_deployment_qualification.v1",
        "status": "passed_emulator",
        "claims": {
            "android_app_bundle_qualified": True, "aab_deployment_qualified": True,
            "emulator_qualified": True, "physical_device_qualified": False,
            "production_signed": False, "play_store_qualified": False,
        },
    }), encoding="utf-8")
    monkeypatch.setattr(service, "validate_player_package", lambda *_args, **_kwargs: {"status": "passed"})
    monkeypatch.setattr(service, "validate_windowed_player", lambda *_args, **_kwargs: {"status": "passed"})

    report = service.assess_runtime_platform_matrix(
        tmp_path / "qualification", package_directory=package,
        android_runtime_qualification=android, android_aab_qualification=aab,
    )
    row = next(row for row in report["targets"] if row["target"] == "android")
    assert report["checks"]["android_app_bundle_deployed"] is True
    assert row["status"] == "emulator_store_format_qualified"
    assert row["android_app_bundle_qualified"] is True
    assert row["qualified_on_hardware"] is False
    assert report["runtime_platform_gate_ready"] is False


def test_platform_matrix_is_prompt_accessible_and_read_only():
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog,
        native_editor_operation_from_text,
    )

    operation = native_editor_operation_catalog()["native.assess_runtime_platform_matrix"]
    assert operation.mutates_project is False
    assert {
        "android_runtime_qualification", "android_aab_qualification",
        "web_runtime_qualification", "web_browser_matrix_qualification",
    }.issubset(operation.optional)
    assert native_editor_operation_from_text(
        "Audit the runtime platform support matrix"
    ) == "native.assess_runtime_platform_matrix"


def test_platform_build_and_qualification_are_public_api_operations(tmp_path):
    import tech_connector.api as public_api
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI

    expected = {
        "build_runtime_player", "build_android_debug_apk",
        "build_android_debug_app_bundle", "qualify_android_runtime",
        "qualify_android_apk", "qualify_android_app_bundle",
        "qualify_web_runtime", "qualify_web_browser_matrix",
        "assess_runtime_platform_matrix",
    }
    editor = TCEditorAPI(tmp_path)
    assert expected.issubset(editor.capability_contract()["platform_operations"])
    for name in expected:
        assert callable(getattr(editor, name))
        assert callable(getattr(public_api, name))

