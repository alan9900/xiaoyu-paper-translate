"""Windows CI: exercise both installers using the pinned, unchanged 1.2.0 runtime."""

import json
import os
import queue
import secrets
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from zipfile import ZipFile

from build_update import build_update
from build_windows import (
    BUILD, DESKTOP, ENGINE_SOURCES, NAME, RELEASE, ROOT, VERSION, WORKBENCH_MODULES, build_installer,
)
from fetch_windows_inputs import DOWNLOADS, fetch_nsis, fetch_rcedit, retrieve, sha256

BASE = "Xiaoyu-Paper-Translate-1.2.0-Windows-x64-Setup.exe"
BASE_URL = f"https://github.com/alan9900/xiaoyu-paper-translate/releases/download/v1.2.0/{BASE}"
BASE_HASH = "0d471167afbf5e59a1b8c377d17c19eca9ad667fa3e62ecd320e7542eaa0b3ec"


def prepare_tools():
    try:
        fetch_nsis()
    except (OSError, ValueError):
        # The GitHub mirror is an independent pinned bundle from electron-builder.
        archive = DOWNLOADS / "nsis-bundle-3.12.tar.gz"
        retrieve("https://github.com/electron-userland/electron-builder-binaries/releases/"
                 "download/nsis%401.2.1/nsis-bundle-3.12.tar.gz", archive,
                 "56997fdefe25e7928a1a68b4583d08b240b66cf660234053b20131a74cc082f4")
        with tarfile.open(archive) as bundle:
            windows = [item for item in bundle if item.name.startswith("nsis-bundle/windows/")]
            bundle.extractall(BUILD, members=windows, filter="data")
        (BUILD / "nsis-bundle/windows").rename(BUILD / "nsis-3.12")
    fetch_rcedit()


def install(setup, directory):
    if directory.exists() or " " in str(directory):
        raise ValueError("NSIS smoke tests require a fresh destination without spaces.")
    subprocess.run([setup, "/S", f"/D={directory}"], check=True, timeout=600)
    if not (directory / f"卸载{NAME}.exe").is_file():
        raise RuntimeError("The full installer did not complete.")


def verify_stage(stage):
    resources = stage / "resources"
    workbench = resources / "workbench"
    for filename in WORKBENCH_MODULES:
        if sha256(ROOT / filename) != sha256(workbench / filename):
            raise ValueError(f"Backend file differs: {filename}")
    for filename in ("main.cjs", "package.json", "xiaoyu.ico"):
        if sha256(DESKTOP / filename) != sha256(resources / "app" / filename):
            raise ValueError(f"Desktop file differs: {filename}")
    for path in (ROOT / "web").rglob("*"):
        if path.is_file() and sha256(path) != sha256(workbench / path.relative_to(ROOT)):
            raise ValueError(f"Web asset differs: {path.name}")
    for name in ENGINE_SOURCES:
        if not (stage / "source" / name).is_file():
            raise ValueError(f"Missing source: {name}")
    with ZipFile(stage / "source/xiaoyu-workbench-source.zip") as source:
        if source.testzip() or not set(WORKBENCH_MODULES).issubset(source.namelist()):
            raise ValueError("Invalid source archive")


def smoke_test(stage):
    # Match the Electron launch environment and seed the real offline assets.
    resources = stage / "resources"
    workbench = resources / "workbench"
    with tempfile.TemporaryDirectory(dir=BUILD) as folder:
        home = Path(folder)
        shutil.copytree(resources / "engine-assets", home / ".cache/babeldoc")
        token = secrets.token_hex(32)
        env = dict(os.environ, USERPROFILE=str(home), XIAOYU_DATA_DIR=str(home / "data"),
                   XIAOYU_SESSION_TOKEN=token, PYTHONDONTWRITEBYTECODE="1")
        with subprocess.Popen(
            [resources / "python/python.exe", "-B", "-s", "-X", "utf8", "-u", "desktop_backend.py"],
            cwd=workbench, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        ) as server:
            try:
                # Drain native-library output just like the Electron host does.
                ports = queue.Queue()

                def read_port():
                    for line in server.stdout:
                        if line.startswith(b"XIAOYU_PORT="):
                            ports.put(int(line.split(b"=", 1)[1]))
                    ports.put(None)

                threading.Thread(target=read_port, daemon=True).start()
                port = ports.get(timeout=45)
                if not port:
                    raise RuntimeError("Packaged desktop backend stopped before startup")
                origin = f"http://127.0.0.1:{port}"

                def api(path, data=None):
                    request = urllib.request.Request(origin + path, data=data, headers={
                        "X-Xiaoyu-Session": token, "X-Workbench-Request": "1",
                    })
                    with urllib.request.urlopen(request, timeout=40) as response:
                        return response.read()

                if not json.loads(api("/api/capabilities"))["offlineAvailable"]:
                    raise RuntimeError("Missing offline model")
                task = json.loads(api("/api/jobs", b"mode=offline&source=sample&economy=true"))
                deadline = time.monotonic() + 300
                while task["state"] in {"queued", "running"} and time.monotonic() < deadline:
                    time.sleep(1)
                    task = json.loads(api("/api/jobs/" + task["id"]))
                if task["state"] != "done":
                    raise RuntimeError(f"Offline sample failed: {task['message']}")
                for output in ("translated", "dual"):
                    if not api(task[output]).startswith(b"%PDF-"):
                        raise ValueError(f"Invalid {output} PDF")
                print("Packaged offline translation passed.", flush=True)
            finally:
                server.stdin.close()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    raise
            if server.returncode:
                raise RuntimeError("Desktop backend did not shut down cleanly.")


def main():
    # Silent installs touch the current user's registry and desktop shortcuts.
    # Never do that on a developer workstation or a persistent self-hosted runner.
    if os.name != "nt" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted" or VERSION != "1.3.0":
        raise RuntimeError("Only run in the disposable Windows release workflow for 1.3.0.")
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    prepare_tools()
    retrieve(BASE_URL, DOWNLOADS / BASE, BASE_HASH)
    stage = BUILD / "upgraded"
    install(DOWNLOADS / BASE, stage)
    if json.loads((stage / "resources/app/package.json").read_text(encoding="utf-8"))["version"] != "1.2.0":
        raise ValueError("Incorrect runtime version")
    # Build from a clean installed tree. The uninstaller is generated by each NSIS script.
    uninstaller = stage / f"卸载{NAME}.exe"
    uninstaller.unlink()
    update = build_update(stage)
    subprocess.run([update, "/S"], check=True, timeout=300)
    verify_stage(stage)
    # Exercise the installed Python, modules and PDF.js together. Keep fixtures and
    # any test output outside the directory from which the full installer is built.
    runtime = stage / "resources/python/python.exe"
    with tempfile.TemporaryDirectory(dir=BUILD) as work:
        shutil.copytree(stage / "resources/workbench", work, dirs_exist_ok=True)
        shutil.copytree(ROOT / "tests", Path(work) / "tests")
        subprocess.run([runtime, "-B", "-X", "utf8", "-m", "unittest", "discover", "-s", "tests", "-v"],
                       cwd=work, check=True, timeout=300)
    uninstaller.unlink()
    full = build_installer(stage)
    clean = BUILD / "clean"
    install(full, clean)
    verify_stage(clean)
    smoke_test(clean)
    license_file = RELEASE / "LICENSE-AGPL-3.0.txt"
    shutil.copyfile(ROOT / "LICENSE", license_file)
    (RELEASE / "SHA256SUMS.txt").write_text(
        "".join(f"{sha256(path)}  {path.name}\n" for path in (full, update, license_file)), encoding="ascii", newline="\n"
    )


if __name__ == "__main__":
    main()
