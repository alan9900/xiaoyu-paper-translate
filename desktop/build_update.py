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
    VERSION,
    UPDATE_FROM,
    copy_app,
    nsis_compiler,
    set_program_metadata,
    uninstall_manifest,
    write_application_sources,
)


def build_update(base_stage: Path):
    if not base_stage.is_relative_to(BUILD.resolve()) or not (base_stage / f"{NAME}.exe").is_file():
        raise ValueError("The update requires the verified Windows application staging directory.")
    base_version = json.loads((base_stage / "resources/app/package.json").read_text(encoding="utf-8"))["version"]
    if base_version not in UPDATE_FROM or not (base_stage / "resources/offline/model/model.bin").is_file():
        raise ValueError("Use a compatible 1.1.x or 1.2.0 staging directory, including the bundled offline model.")

    with tempfile.TemporaryDirectory(prefix="update-", dir=BUILD) as workdir:
        work = Path(workdir)
        payload = work / "payload"
        copy_app(payload / "resources")
        executable = payload / f"{NAME}.exe"
        shutil.copy2(base_stage / executable.name, executable)
        set_program_metadata(executable)
        (payload / "source").mkdir()
        write_application_sources(payload / "source" / "xiaoyu-workbench-source.zip")
        shutil.copy2(DESKTOP / "THIRD-PARTY.txt", payload / "开源组件与源码.txt")

        uninstall = work / "uninstall.nsh"
        uninstall_manifest(base_stage, uninstall, overlay=payload)
        temporary_exe = work / "update.exe"
        subprocess.run(
            [nsis_compiler(), "/V3", "/INPUTCHARSET", "UTF8", f"/DPAYLOAD={payload}", f"/DOUTPUT={temporary_exe}",
             f"/DVERSION={VERSION}", f"/DAPP_ICON={DESKTOP / 'xiaoyu.ico'}", f"/DUNINSTALL_MANIFEST={uninstall}",
             DESKTOP / "update.nsi"],
            check=True,
        )
        RELEASE.mkdir(exist_ok=True)
        result = RELEASE / f"Xiaoyu-Paper-Translate-{VERSION}-Update.exe"
        temporary_exe.replace(result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Create a Windows update for Xiaoyu Paper Translate 1.1.x or 1.2.0")
    parser.add_argument("base_stage", type=Path)
    args = parser.parse_args()
    print(build_update(args.base_stage.resolve()), flush=True)
