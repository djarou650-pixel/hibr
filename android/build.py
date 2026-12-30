"""Build the signed Hibr APK and AAB without Gradle (aapt2 + javac + d8 + apksigner).

Run from anywhere:
    .venv\\Scripts\\python.exe android\\build.py

Outputs:
    D:\\manga-flow\\hibr.apk   (universal, signed v1/v2/v3)
    D:\\manga-flow\\hibr.aab   (Android App Bundle for Google Play, signed)

Environment overrides:
    ANDROID_HOME / ANDROID_SDK_ROOT   Android SDK location
    JAVA_HOME                         JDK 17 location (javac, jarsigner, java)
    BUNDLETOOL_JAR                    path to bundletool.jar (needed for the AAB)
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ANDROID = Path(__file__).resolve().parent
ROOT = ANDROID.parent
BUILD = ANDROID / "build" / "release"
KEYSTORE = ANDROID / "hibr.keystore"
KEY_ALIAS = "hibr"
KEY_PASS = "android"
MIN_SDK = "21"
TARGET_SDK = "36"
VERSION_CODE = "2"
VERSION_NAME = "2.0"
REQUIRED_ABI = ["aapt2", "d8", "zipalign", "apksigner"]


def find_sdk() -> Path:
    for env in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        v = os.environ.get(env)
        if v and (Path(v) / "platforms").is_dir():
            return Path(v)
    default = Path(os.environ.get("LOCALAPPDATA", "")) / "Android" / "Sdk"
    if (default / "platforms").is_dir():
        return default
    raise SystemExit("Android SDK not found. Set ANDROID_HOME.")


def find_tool(sdk: Path, name: str) -> Path:
    bt = sdk / "build-tools"
    versions = sorted((p.name for p in bt.iterdir() if p.is_dir()), reverse=True) if bt.is_dir() else []
    exe = name + (".bat" if os.name == "nt" and name in {"d8", "apksigner"} else ".exe" if os.name == "nt" else "")
    for v in versions:
        cand = bt / v / exe
        if cand.is_file():
            return cand
    found = shutil.which(name)
    if found:
        return Path(found)
    raise SystemExit(f"build-tools tool not found: {name}")


def find_jdk_tool(name: str) -> str:
    exe = name + (".exe" if os.name == "nt" else "")
    jh = os.environ.get("JAVA_HOME")
    if jh:
        cand = Path(jh) / "bin" / exe
        if cand.is_file():
            return str(cand)
    found = shutil.which(name)
    if found:
        return found
    raise SystemExit(f"JDK tool not found: {name}. Set JAVA_HOME to a JDK 17.")


def find_android_jar(sdk: Path) -> Path:
    for api in (TARGET_SDK, "35", "34"):
        jar = sdk / "platforms" / f"android-{api}" / "android.jar"
        if jar.is_file():
            return jar
    raise SystemExit("android.jar not found. Install platform android-36 via sdkmanager.")


def run(cmd: list[str], **kw) -> None:
    print(">", " ".join(str(c) for c in cmd[:4]), "..." if len(cmd) > 4 else "")
    res = subprocess.run([str(c) for c in cmd], **kw)
    if res.returncode != 0:
        raise SystemExit(f"command failed ({res.returncode}): {cmd[0]}")


def find_bundletool() -> Path | None:
    env = os.environ.get("BUNDLETOOL_JAR")
    candidates = []
    if env:
        candidates.append(Path(env))
    candidates += [
        ANDROID / "bundletool.jar",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Temp" / "opencode" / "android-tools" / "bundletool.jar",
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def main() -> int:
    sdk = find_sdk()
    android_jar = find_android_jar(sdk)
    aapt2 = find_tool(sdk, "aapt2")
    d8 = find_tool(sdk, "d8")
    zipalign = find_tool(sdk, "zipalign")
    apksigner = find_tool(sdk, "apksigner")
    javac = find_jdk_tool("javac")
    jarsigner = find_jdk_tool("jarsigner")
    java = find_jdk_tool("java")

    if not KEYSTORE.is_file():
        raise SystemExit(f"keystore missing: {KEYSTORE}")

    if BUILD.exists():
        shutil.rmtree(BUILD)
    BUILD.mkdir(parents=True)
    classes = BUILD / "classes"
    dexout = BUILD / "dex"
    classes.mkdir()
    dexout.mkdir()

    # 1) resources
    run([aapt2, "compile", "--dir", "res", "-o", BUILD / "res.zip"], cwd=ANDROID)

    # 2) Java -> classes -> dex
    sources = [str(p) for p in sorted((ANDROID / "src").rglob("*.java"))]
    run([javac, "-encoding", "UTF-8", "-source", "8", "-target", "8", "-Xlint:-options",
         "-classpath", android_jar, "-d", classes, *sources])
    class_files = [str(p) for p in sorted(classes.rglob("*.class"))]
    run([d8, "--lib", android_jar, "--min-api", MIN_SDK, "--output", dexout, *class_files])
    dex = dexout / "classes.dex"
    if not dex.is_file():
        raise SystemExit("classes.dex was not produced")

    link_common = [
        "--manifest", "AndroidManifest.xml", "-I", android_jar,
        "--min-sdk-version", MIN_SDK, "--target-sdk-version", TARGET_SDK,
        "--version-code", VERSION_CODE, "--version-name", VERSION_NAME,
        "-A", "assets", BUILD / "res.zip", "--java", BUILD / "gen",
    ]

    # 3) APK
    run([aapt2, "link", "-o", BUILD / "base.apk", *link_common], cwd=ANDROID)
    unaligned = BUILD / "unaligned.apk"
    with zipfile.ZipFile(BUILD / "base.apk") as zin, zipfile.ZipFile(unaligned, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            if item.filename.startswith("META-INF/"):
                continue
            zout.writestr(item, zin.read(item.filename))
        zout.write(dex, "classes.dex")
    aligned = BUILD / "aligned.apk"
    run([zipalign, "-f", "4", unaligned, aligned])
    apk_out = ROOT / "hibr.apk"
    if apk_out.exists():
        apk_out.unlink()
    run([apksigner, "sign", "--ks", KEYSTORE, "--ks-key-alias", KEY_ALIAS,
         "--ks-pass", f"pass:{KEY_PASS}", "--key-pass", f"pass:{KEY_PASS}", "--out", apk_out, aligned])
    run([apksigner, "verify", "--print-certs", apk_out])
    print(f"APK: {apk_out} ({apk_out.stat().st_size:,} bytes)")

    # 4) AAB
    bundletool = find_bundletool()
    if not bundletool:
        print("bundletool.jar not found (set BUNDLETOOL_JAR) - skipped AAB")
        return 0
    run([aapt2, "link", "--proto-format", "-o", BUILD / "proto.apk", *link_common], cwd=ANDROID)
    proto_dir = BUILD / "proto"
    with zipfile.ZipFile(BUILD / "proto.apk") as z:
        z.extractall(proto_dir)
    module = BUILD / "module"
    (module / "manifest").mkdir(parents=True)
    (module / "dex").mkdir()
    shutil.copyfile(proto_dir / "AndroidManifest.xml", module / "manifest" / "AndroidManifest.xml")
    shutil.copyfile(proto_dir / "resources.pb", module / "resources.pb")
    for sub in ("res", "assets"):
        src = proto_dir / sub
        if src.is_dir():
            shutil.copytree(src, module / sub)
    shutil.copyfile(dex, module / "dex" / "classes.dex")
    base_zip = BUILD / "base.zip"
    with zipfile.ZipFile(base_zip, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _, files in os.walk(module):
            for f in files:
                p = Path(root) / f
                z.write(p, p.relative_to(module).as_posix())
    unsigned_aab = BUILD / "hibr-unsigned.aab"
    run([java, "-jar", bundletool, "build-bundle", "--modules=" + str(base_zip), "--output=" + str(unsigned_aab)])
    run([jarsigner, "-keystore", KEYSTORE, "-storepass", KEY_PASS, "-keypass", KEY_PASS, unsigned_aab, KEY_ALIAS])
    aab_out = ROOT / "hibr.aab"
    shutil.copyfile(unsigned_aab, aab_out)
    run([java, "-jar", bundletool, "validate", "--bundle=" + str(aab_out)])
    print(f"AAB: {aab_out} ({aab_out.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
