"""Source-only update for installed Windows copies. Run via Update.cmd."""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

# Update.cmd uses the installed, isolated interpreter without site-packages.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_windows import DESKTOP, NAME, UPDATE_FROM, VERSION, WORKBENCH_MODULES, copy_app, write_application_sources


def update(install: Path, backups: Path):
    install = install.resolve(strict=True)
    resources = install / "resources"
    package = json.loads((resources / "app/package.json").read_text(encoding="utf-8"))
    if package.get("version") not in UPDATE_FROM or not (resources / "offline/model/model.bin").is_file():
        raise ValueError("请使用 1.1.0、1.1.1 或 1.2.0 的完整安装版。")
    # Windows denies write access to a running executable. Never change it.
    try:
        with (install / f"{NAME}.exe").open("r+b"):
            pass
    except PermissionError:
        raise RuntimeError("请先完全关闭小雨论文翻译，再运行更新程序。") from None

    with tempfile.TemporaryDirectory(dir=install) as work:
        payload = Path(work) / "payload"
        copy_app(payload / "resources")
        for module in WORKBENCH_MODULES:
            code = payload / "resources/workbench" / module
            compile(code.read_bytes(), module, "exec")
        (payload / "source").mkdir()
        write_application_sources(payload / "source/xiaoyu-workbench-source.zip")
        shutil.copy2(DESKTOP / "THIRD-PARTY.txt", payload / "开源组件与源码.txt")
        files = [file.relative_to(payload) for file in payload.rglob("*") if file.is_file()]
        backups.mkdir(parents=True, exist_ok=True)
        backup = backups / f"workbench-{package['version']}-{uuid4().hex[:8]}.zip"
        with ZipFile(backup, "x") as archive:
            for name in files:
                target = install / name
                if not target.resolve().is_relative_to(install):
                    raise ValueError("检测到安装目录外的文件，请使用完整安装包。")
                if target.is_file():
                    archive.write(target, name.as_posix())
        print(f"原版本备份已保存到 {backup}")
        replaced = []
        try:
            for name in files:
                target = install / name
                target.parent.mkdir(parents=True, exist_ok=True)
                (payload / name).replace(target)
                replaced.append(name)
        except BaseException:
            with ZipFile(backup) as archive:
                for name in reversed(replaced):
                    if name.as_posix() in archive.namelist():
                        archive.extract(name.as_posix(), install)
                    else:
                        (install / name).unlink(missing_ok=True)
            raise


if __name__ == "__main__":
    try:
        update(Path(sys.executable).parents[2], Path(os.environ["LOCALAPPDATA"]) / "XiaoyuPaperTranslate/backups")
    except Exception as error:
        sys.exit(f"更新失败。{error}")
    print(f"工作台已更新到 {VERSION}。请从原快捷方式打开。程序外壳和系统安装记录的版本号保持不变。")
