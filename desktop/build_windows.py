import argparse
import hashlib
import json
import shutil
import site
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from fetch_windows_inputs import (
    CRT,
    CRT_SHA256,
    DOWNLOADS,
    ELECTRON,
    ELECTRON_SHA256,
    NSIS_SHA256,
    RCEDIT_SHA256,
    sha256,
)

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
BUILD = DOWNLOADS.parent
RELEASE = ROOT / "release"
NAME = "小雨论文翻译"
VERSION = json.loads((DESKTOP / "package.json").read_text(encoding="utf-8"))["version"]
WORKBENCH_MODULES = ("app.py", "desktop_backend.py", "free_cloud.py", "offline_translation.py", "translation_worker.py")
UPDATE_FROM = {"1.1.0", "1.1.1", "1.2.0", VERSION}
INCLUDE_SOURCE = (
    *WORKBENCH_MODULES, "pyproject.toml", "uv.lock", "package.json", "package-lock.json",
    "README.md", "LICENSE", "start.ps1", "web", "desktop", "samples", "output/pdf", "tests", "docs",
    ".github/workflows/release.yml",
)
ENGINE_SOURCES = ("pdf2zh_next-2.10.2.tar.gz", "babeldoc-0.7.1.tar.gz", "pymupdf-1.28.2.tar.gz")


def verified_file(name, expected):
    file = DOWNLOADS / name
    if sha256(file) != expected:
        raise ValueError(f"Missing or incomplete build input: {name}. Run desktop/fetch_windows_inputs.py.")
    return file


def expand_zip(archive, destination):
    with zipfile.ZipFile(archive) as source:
        source.extractall(destination)


def copy_python_runtime(destination):
    destination.mkdir()
    base = Path(sys.base_prefix)
    for source in (*base.glob("*.dll"), base / "python.exe", base / "pythonw.exe", base / "LICENSE.txt"):
        shutil.copy2(source, destination)
    skip_cache = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
    shutil.copytree(base / "DLLs", destination / "DLLs", ignore=skip_cache)
    shutil.copytree(base / "Lib", destination / "Lib", ignore=skip_cache)
    packages = next(Path(path) for path in site.getsitepackages() if path.endswith("site-packages"))
    shutil.copytree(packages, destination / "Lib" / "site-packages", ignore=skip_cache, dirs_exist_ok=True)

    wheel = verified_file(CRT, CRT_SHA256)
    with zipfile.ZipFile(wheel) as archive:
        for name in archive.namelist():
            if ".data/data/Scripts/" in name and name.endswith(".dll"):
                (destination / Path(name).name).write_bytes(archive.read(name))
            if name.endswith(".dist-info/licenses/LICENSE"):
                (destination / "MSVC-Runtime-LICENSE.txt").write_bytes(archive.read(name))


def copy_engine_assets(destination):
    from babeldoc.assets.assets import generate_all_assets_file_list, get_cache_file_path, verify_file

    assets = generate_all_assets_file_list()
    for kind, files in assets.items():
        target = destination / kind
        target.mkdir(parents=True)
        for entry in files:
            name = entry["name"]
            source = get_cache_file_path(name, kind)
            if not verify_file(source, entry["sha3_256"]):
                source = DOWNLOADS / kind / name
            if not verify_file(source, entry["sha3_256"]):
                raise ValueError(f"Missing or incomplete BabelDOC asset: {kind}/{name}")
            shutil.copy2(source, target / name)
    version = hashlib.sha256(json.dumps(assets, sort_keys=True).encode()).hexdigest()
    (destination / "asset-version.txt").write_text(version, encoding="utf-8")


def copy_app(resources):
    app_folder = resources / "app"
    app_folder.mkdir(parents=True)
    for filename in ("package.json", "main.cjs", "xiaoyu.ico"):
        shutil.copy2(DESKTOP / filename, app_folder / filename)
    destination = resources / "workbench"
    destination.mkdir()
    for filename in WORKBENCH_MODULES:
        shutil.copy2(ROOT / filename, destination / filename)
    shutil.copytree(ROOT / "web", destination / "web")


def copy_workbench_assets(destination):
    for directory in ("samples", "output/pdf"):
        shutil.copytree(ROOT / directory, destination / directory)

    viewer_source = ROOT / "node_modules" / "pdfjs-dist"
    viewer_dest = destination / "node_modules" / "pdfjs-dist"
    viewer_dest.mkdir(parents=True)
    for directory in ("build", "web", "cmaps", "standard_fonts", "wasm", "iccs"):
        shutil.copytree(viewer_source / directory, viewer_dest / directory, ignore=shutil.ignore_patterns("*.map"))
    for filename in ("package.json", "LICENSE"):
        shutil.copy2(viewer_source / filename, viewer_dest / filename)


def write_application_sources(archive_path):
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in INCLUDE_SOURCE:
            path = ROOT / name
            paths = path.rglob("*") if path.is_dir() else (path,)
            for file in paths:
                if file.is_file() and "__pycache__" not in file.parts:
                    archive.write(file, file.relative_to(ROOT).as_posix())


def copy_source_archives(stage):
    source_folder = stage / "source"
    source_folder.mkdir(exist_ok=True)
    for name in ENGINE_SOURCES:
        shutil.copy2(DOWNLOADS / name, source_folder / name)
    write_application_sources(source_folder / "xiaoyu-workbench-source.zip")
    shutil.copy2(DESKTOP / "THIRD-PARTY.txt", stage / "开源组件与源码.txt")


def set_program_metadata(executable):
    subprocess.run(
        [verified_file("rcedit-x64.exe", RCEDIT_SHA256), executable,
         "--set-icon", DESKTOP / "xiaoyu.ico", "--set-file-version", VERSION,
         "--set-product-version", VERSION, "--set-version-string", "ProductName", NAME,
         "--set-version-string", "FileDescription", NAME],
        check=True,
    )


def prepare_stage(offline_assets=None):
    stage = Path(tempfile.mkdtemp(prefix="stage-", dir=BUILD))
    print(f"Staging in {stage}", flush=True)
    expand_zip(verified_file(ELECTRON, ELECTRON_SHA256), stage)
    desktop_exe = stage / f"{NAME}.exe"
    (stage / "electron.exe").rename(desktop_exe)
    set_program_metadata(desktop_exe)
    resources = stage / "resources"
    (resources / "default_app.asar").unlink(missing_ok=True)
    copy_app(resources)
    copy_workbench_assets(resources / "workbench")
    if offline_assets is not None:
        shutil.copytree(offline_assets, resources / "offline", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    print("Copying the standalone Python runtime", flush=True)
    copy_python_runtime(resources / "python")
    print("Staging BabelDOC assets and corresponding source archives", flush=True)
    copy_engine_assets(resources / "engine-assets")
    copy_source_archives(stage)
    return stage


def uninstall_manifest(stage, destination, overlay=None):
    def escape(item):
        return str(item).replace("$", "$$").replace('"', '$\\"')

    roots = (stage,) if overlay is None else (stage, overlay)
    entries = {item.relative_to(root): item.is_dir() for root in roots for item in root.rglob("*")}
    paths = sorted(entries, key=lambda item: len(item.parts), reverse=True)
    lines = [f'  Delete "$INSTDIR\\{escape(file)}"' for file in paths if not entries[file]]
    lines.extend(f'  RMDir "$INSTDIR\\{escape(directory)}"' for directory in paths if entries[directory])
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")


def nsis_compiler():
    compiler = BUILD / "nsis-3.12" / "makensis.exe"
    if not compiler.is_file():
        expand_zip(verified_file("nsis-3.12.zip", NSIS_SHA256), BUILD)
    return compiler


def build_installer(stage):
    if not stage.resolve().is_relative_to(BUILD.resolve()) or not (stage / f"{NAME}.exe").is_file():
        raise ValueError("The installer requires a staged Xiaoyu app under tmp/xiaoyu-build.")
    uninstall_file = stage.with_suffix(".nsh")
    uninstall_manifest(stage, uninstall_file)
    temporary_exe = stage.with_suffix(".exe")
    subprocess.run(
        [nsis_compiler(), "/V3", "/INPUTCHARSET", "UTF8", f"/DSTAGE={stage}", f"/DOUTPUT={temporary_exe}",
         f"/DVERSION={VERSION}", f"/DAPP_ICON={DESKTOP / 'xiaoyu.ico'}", f"/DUNINSTALL_MANIFEST={uninstall_file}",
         DESKTOP / "installer.nsi"],
        check=True,
    )
    RELEASE.mkdir(exist_ok=True)
    release_file = RELEASE / f"Xiaoyu-Paper-Translate-{VERSION}-Windows-x64-Setup.exe"
    temporary_exe.replace(release_file)
    return release_file


def main():
    parser = argparse.ArgumentParser(description="Build the Xiaoyu Windows x64 installer")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--stage-only", action="store_true", help="Prepare the standalone application directory")
    group.add_argument("--compile", type=Path, help="Compile a previously staged application directory")
    parser.add_argument("--offline-assets", type=Path, help="Include the prepared local model and runtime")
    args = parser.parse_args()
    if sys.prefix == sys.base_prefix:
        parser.error("Run this command with the project's Windows Python environment")
    stage = args.compile.resolve() if args.compile else prepare_stage(args.offline_assets)
    print(stage if args.stage_only else build_installer(stage), flush=True)


if __name__ == "__main__":
    main()
