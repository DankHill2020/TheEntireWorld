"""Build an installable debug APK around a content-bound Tech Connector runtime bundle."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any, Mapping, Sequence
import zipfile

from tech_connector.game_engine.runtime.android_toolchain_service import discover_android_toolchain


SCHEMA = "tech_connector.android_debug_apk_build.v1"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _version_key(path: Path) -> tuple[int, ...]:
    return tuple(int(value) for value in re.findall(r"\d+", path.name))


def _run(command: Sequence[str], *, cwd: Path | None = None) -> dict[str, Any]:
    completed = subprocess.run(
        [str(value) for value in command], cwd=cwd, capture_output=True, text=True,
        check=False, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    result = {
        "command": [str(value) for value in command], "returncode": completed.returncode,
        "stdout": completed.stdout, "stderr": completed.stderr,
    }
    if completed.returncode:
        diagnostic = "\n".join(part for part in (completed.stdout, completed.stderr) if part).strip()
        raise RuntimeError(f"Android APK command failed ({Path(str(command[0])).name}):\n{diagnostic[-12000:]}")
    return result


def _packaging_tools(sdk_root: Path, *, target_sdk: int) -> dict[str, Path]:
    build_roots = sorted(
        (path for path in (sdk_root / "build-tools").iterdir() if path.is_dir()),
        key=_version_key, reverse=True,
    ) if (sdk_root / "build-tools").is_dir() else []
    if not build_roots:
        raise FileNotFoundError("Android SDK build-tools are not installed.")
    build_tools = build_roots[0]
    android_jar = sdk_root / "platforms" / f"android-{int(target_sdk)}" / "android.jar"
    tools = {
        "aapt2": build_tools / ("aapt2.exe" if os.name == "nt" else "aapt2"),
        "zipalign": build_tools / ("zipalign.exe" if os.name == "nt" else "zipalign"),
        "apksigner": build_tools / ("apksigner.bat" if os.name == "nt" else "apksigner"),
        "android_jar": android_jar,
    }
    missing = [name for name, path in tools.items() if not path.is_file()]
    if missing:
        raise FileNotFoundError("Android APK tools are missing: " + ", ".join(missing))
    return tools


def _build_native_activity(
    toolchain: Mapping[str, Any], build_directory: Path, *, abi: str, api_level: int,
) -> tuple[Path, Path]:
    native_source = Path(__file__).resolve().parents[1] / "native"
    _run([
        str(toolchain["cmake"]), "-S", str(native_source), "-B", str(build_directory),
        "-G", "Ninja", f"-DCMAKE_MAKE_PROGRAM={toolchain['ninja']}",
        f"-DCMAKE_TOOLCHAIN_FILE={toolchain['toolchain_file']}",
        f"-DANDROID_ABI={abi}", f"-DANDROID_PLATFORM=android-{int(api_level)}",
        "-DANDROID_STL=c++_static", "-DCMAKE_BUILD_TYPE=Release", "-DTC_GRAPH_BUILD_TESTS=OFF",
        "-DTC_RUNTIME_BUILD_PLAYER=OFF",
    ])
    _run([str(toolchain["cmake"]), "--build", str(build_directory), "--target", "tc_android_app"])
    activity = build_directory / "libtc_android_app.so"
    runtime = build_directory / "libtc_graph_runtime.so"
    if not activity.is_file() or not runtime.is_file():
        raise FileNotFoundError("Android native activity build did not produce both runtime libraries.")
    return activity, runtime


def _manifest(package_name: str, *, min_sdk: int, target_sdk: int) -> str:
    return f'''<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="{package_name}">
  <uses-sdk android:minSdkVersion="{int(min_sdk)}" android:targetSdkVersion="{int(target_sdk)}" />
  <application android:label="Tech Connector Runtime" android:hasCode="false"
      android:debuggable="true" android:extractNativeLibs="true">
    <activity android:name="android.app.NativeActivity" android:exported="true"
        android:configChanges="orientation|keyboardHidden|screenSize">
      <meta-data android:name="android.app.lib_name" android:value="tc_android_app" />
      <intent-filter>
        <action android:name="android.intent.action.MAIN" />
        <category android:name="android.intent.category.LAUNCHER" />
      </intent-filter>
    </activity>
  </application>
</manifest>
'''


def build_android_debug_apk_from_bundle(
    bundle_directory: str | Path,
    output_directory: str | Path,
    *,
    package_name: str = "com.techconnector.runtime.qualification",
    target_sdk: int = 36,
    toolchain: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Create an installable APK while preserving its debug-only qualification scope."""

    bundle = Path(bundle_directory).expanduser().resolve()
    output = Path(output_directory).expanduser().resolve(); output.mkdir(parents=True, exist_ok=True)
    if not re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+", package_name):
        raise ValueError("Android package names must be lowercase dotted identifiers.")
    build_path = bundle / "TC_PLAYER_BUILD.json"
    try:
        bundle_build = json.loads(build_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("Android APK input requires a valid TC_PLAYER_BUILD.json.") from exc
    if bundle_build.get("schema") != "tech_connector.android_headless_player_build.v1":
        raise ValueError("Android APK input is not a Tech Connector Android native bundle.")
    abi = str(bundle_build.get("abi") or "")
    min_sdk = int(bundle_build.get("api_level") or 0)
    if not abi or min_sdk < 24:
        raise ValueError("Android native bundle ABI or API level is invalid.")
    content = bundle / "Content"
    manifest_asset = content / "main.tcruntime"
    if not manifest_asset.is_file():
        raise FileNotFoundError("Android native bundle is missing Content/main.tcruntime.")
    resolved_toolchain = dict(toolchain or discover_android_toolchain())
    if not resolved_toolchain.get("available"):
        raise RuntimeError("Android SDK/NDK toolchain is unavailable.")
    sdk_root = Path(str(resolved_toolchain["sdk_root"]))
    tools = _packaging_tools(sdk_root, target_sdk=int(target_sdk))
    keytool = shutil.which("keytool")
    if not keytool:
        raise FileNotFoundError("A Java keytool executable is required to create the debug APK signature.")

    package_manifest = output / "AndroidManifest.xml"
    package_manifest.write_text(
        _manifest(package_name, min_sdk=min_sdk, target_sdk=int(target_sdk)),
        encoding="utf-8",
    )
    unsigned = output / "TechConnector-unsigned.apk"
    unaligned = output / "TechConnector-debug-unaligned.apk"
    aligned = output / "TechConnector-debug-aligned.apk"
    signed = output / "TechConnector-debug.apk"
    keystore = output / "tech-connector-debug.keystore"
    # Keep compiler intermediates inside the chosen output. Managed studio
    # workstations commonly disallow executing objects from the shared user
    # temp directory, which otherwise makes an installed NDK appear broken.
    with tempfile.TemporaryDirectory(prefix=".tc_android_activity_", dir=output) as temporary:
        activity, runtime = _build_native_activity(
            resolved_toolchain, Path(temporary), abi=abi, api_level=min_sdk,
        )
        _run([
            str(tools["aapt2"]), "link", "-o", str(unsigned), "-I", str(tools["android_jar"]),
            "--manifest", str(package_manifest), "--min-sdk-version", str(min_sdk),
            "--target-sdk-version", str(int(target_sdk)), "--version-code", "1",
            "--version-name", "0.1.0-qualification",
        ])
        shutil.copy2(unsigned, unaligned)
        with zipfile.ZipFile(unaligned, "a", allowZip64=True) as archive:
            archive.write(activity, f"lib/{abi}/libtc_android_app.so", compress_type=zipfile.ZIP_DEFLATED)
            archive.write(runtime, f"lib/{abi}/libtc_graph_runtime.so", compress_type=zipfile.ZIP_DEFLATED)
            content_files = sorted(path for path in content.rglob("*") if path.is_file())
            archive.writestr(
                "assets/Content/files.index",
                "".join(source.relative_to(content).as_posix() + "\n" for source in content_files),
                compress_type=zipfile.ZIP_DEFLATED,
            )
            for source in content_files:
                archive.write(
                    source, "assets/Content/" + source.relative_to(content).as_posix(),
                    compress_type=zipfile.ZIP_DEFLATED,
                )
    _run([str(tools["zipalign"]), "-f", "-p", "4", str(unaligned), str(aligned)])
    if not keystore.is_file():
        _run([
            keytool, "-genkeypair", "-keystore", str(keystore), "-storepass", "techconnector",
            "-keypass", "techconnector", "-alias", "techconnector-debug",
            "-dname", "CN=Tech Connector Debug,O=Tech Connector,C=US", "-keyalg", "RSA",
            "-keysize", "2048", "-validity", "3650", "-noprompt",
        ])
    _run([
        str(tools["apksigner"]), "sign", "--ks", str(keystore), "--ks-pass", "pass:techconnector",
        "--key-pass", "pass:techconnector", "--out", str(signed), str(aligned),
    ])
    verification = _run([str(tools["apksigner"]), "verify", "--verbose", "--print-certs", str(signed)])
    report_path = output / "TC_ANDROID_APK_BUILD.json"
    report = {
        "schema": SCHEMA, "status": "passed_debug_apk_build",
        "package_name": package_name, "abi": abi, "min_sdk": min_sdk,
        "target_sdk": int(target_sdk), "apk": str(signed), "apk_sha256": _sha256(signed),
        "apk_size_bytes": signed.stat().st_size,
        "source_bundle": str(bundle), "source_bundle_manifest_sha256": _sha256(manifest_asset),
        "content_file_count": sum(path.is_file() for path in content.rglob("*")),
        "signature": {"kind": "debug", "production_trusted": False,
                      "verification_output": verification["stdout"]},
        "claims": {
            "installable_apk_built": True, "application_lifecycle_executed": False,
            "renderer_qualified": False, "physical_device_qualified": False,
            "production_signed": False, "store_qualified": False,
        },
        "artifacts": [str(signed), str(package_manifest), str(build_path)],
        "report_path": str(report_path),
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


AAB_SCHEMA = "tech_connector.android_debug_aab_build.v1"


def build_android_debug_app_bundle(
    apk_build_report: str | Path,
    output_directory: str | Path,
    *,
    bundletool_jar: str | Path,
    toolchain: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build and validate a debug-signed AAB plus a universal APK set."""

    apk_report_path = Path(apk_build_report).expanduser().resolve()
    try:
        apk_report = json.loads(apk_report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("A valid Android APK build report is required.") from exc
    if apk_report.get("schema") != SCHEMA or apk_report.get("status") != "passed_debug_apk_build":
        raise ValueError("The Android APK build must pass before creating an App Bundle.")
    apk = Path(str(apk_report.get("apk") or "")).expanduser().resolve()
    manifest = apk_report_path.parent / "AndroidManifest.xml"
    keystore = apk_report_path.parent / "tech-connector-debug.keystore"
    bundletool = Path(bundletool_jar).expanduser().resolve()
    if not all(path.is_file() for path in (apk, manifest, keystore, bundletool)):
        raise FileNotFoundError("APK, manifest, debug keystore, and bundletool are required for AAB output.")
    resolved_toolchain = dict(toolchain or discover_android_toolchain())
    if not resolved_toolchain.get("available"):
        raise RuntimeError("Android SDK/NDK toolchain is unavailable.")
    sdk_root = Path(str(resolved_toolchain["sdk_root"]))
    target_sdk = int(apk_report.get("target_sdk") or 0)
    min_sdk = int(apk_report.get("min_sdk") or 0)
    tools = _packaging_tools(sdk_root, target_sdk=target_sdk)
    java = shutil.which("java")
    jarsigner = shutil.which("jarsigner")
    if not java or not jarsigner:
        raise FileNotFoundError("Java and jarsigner are required for AAB output.")
    output = Path(output_directory).expanduser().resolve(); output.mkdir(parents=True, exist_ok=True)
    proto_resources = output / "base-proto-resources.apk"
    base_module = output / "base-module.zip"
    app_bundle = output / "TechConnector-debug.aab"
    apk_set = output / "TechConnector-debug.apks"
    _run([
        str(tools["aapt2"]), "link", "--proto-format", "-o", str(proto_resources),
        "-I", str(tools["android_jar"]), "--manifest", str(manifest),
        "--min-sdk-version", str(min_sdk), "--target-sdk-version", str(target_sdk),
        "--version-code", "1", "--version-name", "0.1.0-qualification",
    ])
    with zipfile.ZipFile(proto_resources, "r") as proto, zipfile.ZipFile(apk, "r") as packaged, \
            zipfile.ZipFile(base_module, "w", allowZip64=True) as module:
        proto_names = set(proto.namelist())
        if "AndroidManifest.xml" not in proto_names:
            raise RuntimeError("AAPT2 proto output did not contain AndroidManifest.xml.")
        module.writestr("manifest/AndroidManifest.xml", proto.read("AndroidManifest.xml"))
        if "resources.pb" in proto_names:
            module.writestr("resources.pb", proto.read("resources.pb"))
        for name in sorted(packaged.namelist()):
            if name.startswith(("lib/", "assets/")) and not name.endswith("/"):
                module.writestr(name, packaged.read(name), compress_type=zipfile.ZIP_DEFLATED)
    _run([
        java, "-jar", str(bundletool), "build-bundle", f"--modules={base_module}",
        f"--output={app_bundle}", "--overwrite",
    ])
    _run([
        jarsigner, "-keystore", str(keystore), "-storepass", "techconnector",
        "-keypass", "techconnector", str(app_bundle), "techconnector-debug",
    ])
    validation = _run([java, "-jar", str(bundletool), "validate", f"--bundle={app_bundle}"])
    _run([
        java, "-jar", str(bundletool), "build-apks", f"--bundle={app_bundle}",
        f"--output={apk_set}", "--mode=universal", "--overwrite",
        f"--ks={keystore}", "--ks-key-alias=techconnector-debug",
        "--ks-pass=pass:techconnector", "--key-pass=pass:techconnector",
    ])
    report_path = output / "TC_ANDROID_AAB_BUILD.json"
    report = {
        "schema": AAB_SCHEMA, "status": "passed_debug_aab_build",
        "package_name": apk_report.get("package_name"), "aab": str(app_bundle),
        "aab_sha256": _sha256(app_bundle), "aab_size_bytes": app_bundle.stat().st_size,
        "universal_apk_set": str(apk_set), "universal_apk_set_sha256": _sha256(apk_set),
        "bundletool": {"path": str(bundletool), "sha256": _sha256(bundletool),
                       "validation_output": validation["stdout"]},
        "signature": {"kind": "debug", "production_trusted": False},
        "claims": {
            "android_app_bundle_built": True, "bundletool_validated": True,
            "universal_apk_set_built": True, "production_signed": False,
            "play_store_qualified": False,
        },
        "artifacts": [str(app_bundle), str(apk_set), str(base_module), str(apk_report_path)],
        "report_path": str(report_path),
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


__all__ = [
    "AAB_SCHEMA", "SCHEMA", "build_android_debug_apk_from_bundle",
    "build_android_debug_app_bundle",
]
