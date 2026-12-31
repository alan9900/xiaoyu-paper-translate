import concurrent.futures
import hashlib
import shutil
import time
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOWNLOADS = ROOT / "tmp" / "xiaoyu-build" / "downloads"
ELECTRON = "electron-v45.6.1-win32-x64.zip"
ELECTRON_URL = f"https://github.com/electron/electron/releases/download/v45.6.1/{ELECTRON}"
ELECTRON_SHA256 = "e7677a96d51a3c6f4eb6b3d9fc68600f50720e31b9d9ce2f5afab1bbe091348d"
NSIS_SHA256 = "56581f90db321581c5381193d796fffcf2d24b2f8fed2160a6c6a3baa67f2c4f"
RCEDIT_SHA256 = "3e7801db1a5edbec91b49a24a094aad776cb4515488ea5a4ca2289c400eade2a"
CRT = "msvc_runtime-14.51.36231-cp312-cp312-win_amd64.whl"
CRT_SHA256 = "89f70d1a37bb64164cdb09d02dd82d6b1400e1310be2995b4ed5a9f23efe2222"
CRT_URL = "https://files.pythonhosted.org/packages/98/33/be9ef68901200813fc174a06758b4ae48ca4eb58fa783280dd879d5fd048/" + CRT
SDISTS = {"pdf2zh-next": "2.10.2", "BabelDOC": "0.7.1", "PyMuPDF": "1.28.2"}
CHUNK = 8 * 1024 * 1024


def sha256(path):
    if not path.is_file():
        return None
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def retrieve(url, destination, digest, *, size=None):
    if sha256(destination) == digest:
        return

    temporary = destination.with_suffix(destination.suffix + ".download")
    if size is None:
        with urllib.request.urlopen(url, timeout=45) as source, temporary.open("wb") as target:
            shutil.copyfileobj(source, target)
    else:
        chunks = DOWNLOADS / (destination.name + ".parts")
        chunks.mkdir(exist_ok=True)

        def fetch_range(start):
            last = min(start + CHUNK, size) - 1
            part = chunks / str(start)
            count = last - start + 1
            if part.is_file() and part.stat().st_size == count:
                return part
            for retry in range(3):
                try:
                    request = urllib.request.Request(url, headers={"Range": f"bytes={start}-{last}"})
                    with urllib.request.urlopen(request, timeout=35) as response:
                        if response.headers.get("Content-Range") != f"bytes {start}-{last}/{size}":
                            raise ValueError("The download server returned an unexpected byte range")
                        data = response.read(count + 1)
                    if len(data) != count:
                        raise ValueError("Incomplete download chunk")
                    part.write_bytes(data)
                except (OSError, ValueError):
                    if retry == 2:
                        raise
                    time.sleep(retry + 1)
                else:
                    return part

        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            parts = list(pool.map(fetch_range, range(0, size, CHUNK)))
        with temporary.open("wb") as target:
            for part in parts:
                with part.open("rb") as source:
                    shutil.copyfileobj(source, target)

    if sha256(temporary) != digest:
        raise ValueError(f"SHA-256 check failed for {destination.name}")
    temporary.replace(destination)
    print(f"Verified {destination.name}", flush=True)


def fetch_sdist(item):
    package, version = item
    packages = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]
    sdist = next(entry["sdist"] for entry in packages
                 if entry["name"] == package.lower() and entry["version"] == version)
    retrieve(sdist["url"], DOWNLOADS / sdist["url"].rsplit("/", 1)[1], sdist["hash"].split(":", 1)[1],
             size=sdist["size"] if sdist["size"] > 32 * 1024 * 1024 else None)


def fetch_cmap(entry):
    from babeldoc.assets.assets import get_cache_file_path, verify_file
    from babeldoc.assets.embedding_assets_metadata import CMAP_URL_BY_UPSTREAM

    filename, checksum = entry["name"], entry["sha3_256"]
    destination = DOWNLOADS / "cmap" / filename
    if verify_file(get_cache_file_path(filename, "cmap"), checksum) or verify_file(destination, checksum):
        return
    with urllib.request.urlopen(CMAP_URL_BY_UPSTREAM["github"](filename), timeout=35) as response:
        data = response.read()
    if hashlib.sha3_256(data).hexdigest() != checksum:
        raise ValueError(f"CMap integrity check failed for {filename}")
    destination.write_bytes(data)


def fetch_nsis():
    # SourceForge's redirector can be unavailable on hosted builders.
    for host in ("downloads", "netix.dl", "phoenixnap.dl"):
        try:
            retrieve(f"https://{host}.sourceforge.net/project/nsis/NSIS%203/3.12/nsis-3.12.zip",
                     DOWNLOADS / "nsis-3.12.zip", NSIS_SHA256)
            return
        except (OSError, ValueError):
            if host == "phoenixnap.dl":
                raise


def fetch_rcedit():
    retrieve("https://github.com/electron/rcedit/releases/download/v2.0.0/rcedit-x64.exe",
             DOWNLOADS / "rcedit-x64.exe", RCEDIT_SHA256)


def main():
    from babeldoc.assets.assets import generate_all_assets_file_list

    (DOWNLOADS / "cmap").mkdir(parents=True, exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        pending = [
            pool.submit(retrieve, ELECTRON_URL, DOWNLOADS / ELECTRON, ELECTRON_SHA256, size=158652403),
            pool.submit(fetch_nsis),
            pool.submit(fetch_rcedit),
            pool.submit(retrieve, CRT_URL, DOWNLOADS / CRT, CRT_SHA256),
            *(pool.submit(fetch_sdist, item) for item in SDISTS.items()),
            *(pool.submit(fetch_cmap, entry) for entry in generate_all_assets_file_list()["cmap"]),
        ]
        for job in concurrent.futures.as_completed(pending):
            job.result()


if __name__ == "__main__":
    main()
