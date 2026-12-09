import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from build_windows import (
    BUILD,
    DESKTOP,
    NAME,
    RELEASE,
    ROOT,
    VERSION,
    WORKBENCH_MODULES,
    set_program_metadata,
    uninstall_manifest,
    write_application_sources,
)


def build_update(base_stage: Path):
    if not base_stage.is_relative_to(BUILD.resolve()) or not (base_stage / f"{NAME}.exe").is_file():
        raise ValueError("The update requires the verified Windows application staging directory.")
    base_version = json.loads((base_stage / "resources/app/package.json").read_text(encoding="utf-8"))["version"]
    if base_version not in {"1.1.0", "1.1.1"} or not (base_stage / "resources/offline/model/model.bin").is_file():
        raise ValueError("Use a full 1.1.x staging directory, including the bundled offline model.")

    with tempfile.TemporaryDirectory(prefix="update-", dir=BUILD) as workdir:
        work = Path(workdir)
        payload = work / "payload"
        resources = payload / "resources"
        workspace = resources / "workbench"
        workspace.mkdir(parents=True)
        for filename in WORKBENCH_MODULES:
            shutil.copy2(ROOT / filename, workspace / filename)
        shutil.copytree(ROOT / "web", workspace / "web")
        (resources / "app").mkdir()
        for filename in ("package.json", "main.cjs", "xiaoyu.ico"):
            shutil.copy2(DESKTOP / filename, resources / "app")
        executable = payload / f"{NAME}.exe"
        shutil.copy2(base_stage / executable.name, executable)
        set_program_metadata(executable)
        (payload / "source").mkdir()
        write_application_sources(payload / "source" / "xiaoyu-workbench-source.zip")
        shutil.copy2(DESKTOP / "THIRD-PARTY.txt", payload / "开源组件与源码.txt")

        uninstall = work / "uninstall.nsh"
        uninstall_manifest(base_stage, uninstall, overlay=payload)
        temporary_exe = work / "update.exe"
        nsis = BUILD / "nsis" / "makensis.exe"
        subprocess.run(
            [nsis, "/V3", "/INPUTCHARSET", "UTF8", f"/DPAYLOAD={payload}", f"/DOUTPUT={temporary_exe}",
             f"/DVERSION={VERSION}", f"/DAPP_ICON={DESKTOP / 'xiaoyu.ico'}", f"/DUNINSTALL_MANIFEST={uninstall}",
             DESKTOP / "update.nsi"],
            check=True,
        )
        RELEASE.mkdir(exist_ok=True)
        result = RELEASE / f"{NAME}-{VERSION}-工作台更新.exe"
        temporary_exe.replace(result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Create a Windows update for Xiaoyu Paper Translate 1.1.x")
    parser.add_argument("base_stage", type=Path)
    args = parser.parse_args()
    print(build_update(args.base_stage.resolve()), flush=True)
