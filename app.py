import asyncio
import hmac
import json
import math
import multiprocessing
import os
import re
import shutil
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from translation_worker import error_message, is_available, kill_helpers, pdf_page_count, worker_main

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("XIAOYU_DATA_DIR", ROOT / ".workbench"))
JOBS_DIR = DATA_DIR / "jobs"
SETTINGS_FILE = DATA_DIR / "settings.json"
DESKTOP_TOKEN = os.environ.get("XIAOYU_SESSION_TOKEN", "").encode()
OFFLINE_DIR = Path(os.environ.get("XIAOYU_OFFLINE_DIR", ROOT.parent / "offline" if DESKTOP_TOKEN else DATA_DIR / "offline"))
SAMPLE_PDF = ROOT / "samples" / "traction-motor-page-2.pdf"
SAMPLE_OUT = ROOT / "output" / "pdf"
SAMPLE_FILES = {
    "original": SAMPLE_PDF,
    "translated": SAMPLE_OUT / "traction-motor-page-2.zh.pdf",
    "dual": SAMPLE_OUT / "traction-motor-page-2.en-zh.pdf",
}
SAMPLE_SOURCE = "https://doi.org/10.1155/2023/8854778"
CLOUD_IDLE_SECONDS = 180
OFFLINE_IDLE_SECONDS = 900
ACTIVE_STATES = {"queued", "running"}
JOB_STATES = ACTIVE_STATES | {"error", "cancelled", "done", "interrupted"}
JOB_ID = re.compile(r"[a-f0-9]{32}")
TranslationMode = Literal["custom", "free", "offline"]
STAGE_NAMES = {
    "Check assets": "检查本机字体和版面模型",
    "Download layout": "正在下载版面模型",
    "Load engine": "加载翻译服务和版面模型",
    "Parse PDF and Create Intermediate Representation": "解析 PDF",
    "DetectScannedFile": "检查 PDF 文本层",
    "Parse Page Layout": "识别双栏与图表",
    "Parse Paragraphs": "识别段落",
    "Parse Formulas and Styles": "识别公式与字体",
    "Automatic Term Extraction": "提取论文术语",
    "Translate Paragraphs": "调用模型翻译",
    "Typesetting": "排版译文",
    "Save PDF": "生成 PDF",
    "Add Fonts": "嵌入字体",
    "Generate drawing instructions": "生成页面内容",
    "Subset font": "压缩字体",
    "Verify PDF": "检查译文完整性",
}


class WorkbenchSettings(BaseModel):
    mode: TranslationMode = "custom"
    economy: bool = True
    base_url: str = Field(default="", max_length=2048)
    model: str = Field(default="", max_length=256)


def write_json(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(data, handle, ensure_ascii=False)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@dataclass
class Job:
    id: str
    filename: str
    directory: Path
    page_count: int
    mode: TranslationMode | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    state: str = "queued"
    progress: float = 0
    message: str = "等待翻译"
    outputs: dict[str, Path] = field(default_factory=dict)
    usage: dict[str, int] | None = None
    last_progress: float = 0

    @property
    def idle_limit(self):
        return OFFLINE_IDLE_SECONDS if self.mode == "offline" else CLOUD_IDLE_SECONDS

    @property
    def original(self):
        return self.directory / "source.pdf"

    def status(self):
        url = f"/api/jobs/{self.id}"
        return {
            "id": self.id,
            "filename": self.filename,
            "mode": self.mode,
            "createdAt": self.created_at.isoformat(),
            "state": self.state,
            "progress": self.progress,
            "idleSeconds": int(monotonic() - self.last_progress) if self.state == "running" else 0,
            "idleLimitSeconds": self.idle_limit,
            "message": self.message,
            "usage": self.usage,
            "pageCount": self.page_count,
            "original": f"{url}/original",
            **{kind: f"{url}/{kind}" for kind in self.outputs},
        }

    def save(self):
        write_json(self.directory / "record.json", {
            "filename": self.filename,
            "page_count": self.page_count,
            "mode": self.mode,
            "created_at": self.created_at.isoformat(),
            "state": self.state,
            "message": self.message,
            "outputs": {kind: path.name for kind, path in self.outputs.items()},
            "usage": self.usage,
        })


def load_job(directory: Path) -> Job | None:
    source = directory / "source.pdf"
    if not JOB_ID.fullmatch(directory.name) or directory.is_symlink() or source.is_symlink() or not source.is_file():
        return None
    try:
        record = directory / "record.json"
        if not record.is_file():
            outputs = {kind: directory / f"source.no_watermark.zh-CN.{suffix}.pdf"
                       for kind, suffix in (("translated", "mono"), ("dual", "dual"))}
            if not all(path.is_file() and not path.is_symlink() for path in outputs.values()):
                return None
            page_count = pdf_page_count(source)
            if any(pdf_page_count(path) != page_count for path in outputs.values()):
                return None
            return Job(directory.name, "旧版翻译.pdf", directory, page_count,
                       created_at=datetime.fromtimestamp(outputs["dual"].stat().st_mtime, UTC),
                       state="done", progress=100, message="翻译已完成", outputs=outputs)

        data = json.loads(record.read_text(encoding="utf-8"))
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("filename"), str)
            or not isinstance(data.get("message"), str)
            or type(data.get("page_count")) is not int
            or data["page_count"] < 1
            or data.get("state") not in JOB_STATES
            or data.get("mode") not in ("custom", "free", "offline", None)
        ):
            return None
        job = Job(directory.name, data["filename"], directory, data["page_count"], data["mode"],
                  datetime.fromisoformat(data["created_at"]).astimezone(UTC),
                  state=data["state"], message=data["message"], usage=data.get("usage"))
        if job.state == "done":
            for kind in ("translated", "dual"):
                name = data["outputs"][kind]
                path = directory / name
                if not valid_output(directory, path):
                    return replace(job, state="error", message="本机找不到完整的译文文件", outputs={})
                job.outputs[kind] = path
            job.progress = 100
        elif job.state in ACTIVE_STATES:
            job.state, job.message = "interrupted", "上次关闭时翻译尚未完成"
        return job
    except (KeyError, OSError, OverflowError, TypeError, ValueError):
        return None


jobs: dict[str, Job] = {}
tasks: dict[str, asyncio.Task] = {}


@asynccontextmanager
async def lifespan(app):
    jobs.clear()
    app.state.translation_queue = asyncio.Lock()
    try:
        yield
    finally:
        await asyncio.gather(*(stop_job(jobs[job_id], "interrupted") for job_id in list(tasks)))


app = FastAPI(title="小雨论文翻译", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])


@app.middleware("http")
async def require_desktop_session(request: Request, call_next):
    if DESKTOP_TOKEN and not hmac.compare_digest(
        request.headers.get("X-Xiaoyu-Session", "").encode(), DESKTOP_TOKEN
    ):
        return JSONResponse({"detail": "请从小雨论文翻译窗口发起请求。"}, status_code=403)
    return await call_next(request)


def prepare_input(directory: Path, upload: UploadFile | None) -> int:
    directory.mkdir(parents=True)
    destination = directory / "source.pdf"
    try:
        if upload is None:
            shutil.copyfile(SAMPLE_PDF, destination)
        else:
            with destination.open("wb") as target:
                shutil.copyfileobj(upload.file, target)
        return pdf_page_count(destination)
    except (OSError, ValueError):
        with suppress(OSError):
            destination.unlink(missing_ok=True)
            directory.rmdir()
        raise


def normalize_base_url(value: str) -> str:
    url = value.strip().rstrip("/")
    try:
        parsed = urlsplit(url)
        hostname, port = parsed.hostname, parsed.port
        valid = parsed.scheme in {"http", "https"} and hostname and port != 0 and not (
            parsed.username or parsed.password or parsed.query or parsed.fragment
        )
    except ValueError:
        valid = False
    if not valid or any(character.isspace() for character in url):
        raise HTTPException(400, "请输入有效的 API 地址，例如 https://api.openai.com/v1。")
    return url


def valid_output(directory: Path, path: Path) -> bool:
    return (path.parent == directory and path.suffix.lower() == ".pdf"
            and path.name.casefold() != "source.pdf" and path.is_file() and not path.is_symlink())


def reap_worker(process, directory, completed):
    if completed:
        process.join(timeout=0.4)
    if process.is_alive():
        try:
            kill_helpers(process.pid)
        finally:
            with suppress(ProcessLookupError):
                process.kill()
    process.join(timeout=2)
    if not process.is_alive():
        process.close()
        shutil.rmtree(directory / ".engine-temp", ignore_errors=True)


def update_progress(job: Job, event, counts):
    stage = event.get("stage")
    progress = float(event.get("overall_progress") or 0)
    current = float(event.get("stage_current") or 0)
    if not math.isfinite(progress) or not math.isfinite(current):
        return
    progress = min(99, progress)
    # Duplicate heartbeats and retries must not extend the idle deadline.
    if stage not in counts or current > counts[stage] or progress > job.progress:
        job.last_progress = monotonic()
        counts[stage] = max(current, counts.get(stage, 0))
        job.progress = max(job.progress, progress)
    if stage == "Download fonts":
        job.message = f"正在下载排版字体 {int(current)}/{event['stage_total']}"
    elif job.mode == "offline" and stage == "Translate Paragraphs":
        job.message = "在本机翻译正文"
    elif job.mode == "free" and stage == "Translate Paragraphs":
        job.message = "等待免费云端译文"
    else:
        job.message = STAGE_NAMES.get(stage, "正在处理 PDF")


async def supervise(job: Job, request):
    # A hung native library, DNS lookup or provider retry cannot hold the HTTP
    # loop. spawn also keeps the key off command lines and out of job records.
    context = multiprocessing.get_context("spawn")
    reader, writer = context.Pipe(duplex=False)
    process = context.Process(target=worker_main, args=(writer, request))
    counts = {}
    completed = False
    with reader:
        with writer:
            process.start()
        try:
            while True:
                # Bound each batch so a busy worker cannot starve cancellation.
                for _ in range(64):
                    if not reader.poll():
                        break
                    event = reader.recv()
                    if event["type"] == "finish":
                        outputs = {key: Path(event["outputs"][key]) for key in ("translated", "dual")}
                        if not all(valid_output(job.directory, path) for path in outputs.values()):
                            raise ValueError("Missing PDF")
                        completed = True
                        return replace(job, state="done", progress=100, message="翻译已完成",
                                       outputs=outputs, usage=event.get("usage"))
                    if event["type"] == "error":
                        return replace(job, state="error", message=event["message"])
                    update_progress(job, event, counts)
                if monotonic() - job.last_progress >= job.idle_limit:
                    message = f"翻译超时，连续 {job.idle_limit} 秒没有新进度。已停止任务，可重试或切换翻译方式。"
                    if job.message.startswith("正在下载"):
                        message = "模型或字体下载超时。请检查网络后重试，已下载的资源会保留。"
                    return replace(job, state="error", message=message)
                if not process.is_alive() and not reader.poll():
                    raise EOFError
                await asyncio.sleep(0.05)
        finally:
            cleanup = asyncio.create_task(asyncio.to_thread(reap_worker, process, job.directory, completed))
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                await cleanup
                raise


def stopped(job: Job, state: str):
    message = "已取消翻译" if state == "cancelled" else "上次关闭时翻译尚未完成"
    return replace(job, state=state, message=message)


async def publish(result: Job):
    jobs[result.id] = result
    try:
        await run_in_threadpool(result.save)
    except OSError:
        result.message = f"{result.message} · 无法保存翻译记录"


async def run_job(job: Job, request):
    try:
        async with app.state.translation_queue:
            job.last_progress = monotonic()
            job.state = "running"
            job.message = "正在启动翻译引擎"
            result = await supervise(job, request)
    except asyncio.CancelledError as exc:
        result = stopped(job, "cancelled" if exc.args == ("cancelled",) else "interrupted")
    except EOFError:
        result = replace(job, state="error", message="翻译引擎意外退出，请重试或切换翻译方式。")
    except Exception as exc:
        result = replace(job, state="error", message=error_message(exc, job.mode))
    await publish(result)


async def stop_job(job: Job, state: str):
    task = tasks.get(job.id)
    if task:
        if job.state in ACTIVE_STATES and not task.cancelling():
            task.cancel(state)
        # A second click or an HTTP disconnect must not interrupt cleanup.
        await asyncio.shield(asyncio.gather(task, return_exceptions=True))
    if jobs.get(job.id) is job and job.state in ACTIVE_STATES:
        # If cancelled before its first instruction the task had no chance to save.
        await publish(stopped(job, state))


def file_response(path: Path, filename: str, download: bool = False):
    if not path.is_file():
        raise HTTPException(404, "PDF 文件暂不可用。")
    return FileResponse(
        path,
        media_type="application/pdf",
        filename=filename,
        content_disposition_type="attachment" if download else "inline",
        headers={"Cache-Control": "private, no-store"},
    )


@app.get("/api/sample")
def sample():
    if not SAMPLE_PDF.is_file():
        raise HTTPException(404, "样例 PDF 暂不可用。")
    result = {
        "filename": "牵引电机论文 · 第 2 页",
        "original": "/api/sample/original",
        "source": SAMPLE_SOURCE,
    }
    if all(SAMPLE_FILES[kind].is_file() for kind in ("translated", "dual")):
        metadata = SAMPLE_OUT / "sample.json"
        if metadata.is_file():
            result["provider"] = json.loads(metadata.read_text(encoding="utf-8"))["provider"]
        result.update(translated="/api/sample/translated", dual="/api/sample/dual")
    return result


@app.get("/api/capabilities")
def capabilities():
    return {"offlineAvailable": is_available(OFFLINE_DIR)}


@app.get("/api/settings")
def get_settings():
    try:
        return WorkbenchSettings.model_validate_json(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return WorkbenchSettings()


@app.put("/api/settings")
def save_settings(settings: WorkbenchSettings, x_workbench_request: Annotated[str | None, Header()] = None):
    if x_workbench_request != "1":
        raise HTTPException(400, "请从小雨论文翻译保存设置。")
    if settings.mode == "custom":
        settings.base_url = normalize_base_url(settings.base_url)
        settings.model = settings.model.strip()
        if not settings.model:
            raise HTTPException(400, "请输入模型名。")
    try:
        write_json(SETTINGS_FILE, settings.model_dump())
    except OSError:
        raise HTTPException(500, "无法保存设置，请检查工作目录和磁盘空间。") from None
    return settings


@app.get("/api/history")
def history():
    records = jobs.copy()
    if JOBS_DIR.is_dir():
        for directory in JOBS_DIR.iterdir():
            if directory.name not in records and (job := load_job(directory)):
                records[job.id] = job
    return [job.status() for job in sorted(records.values(), key=lambda job: job.created_at, reverse=True)]


@app.get("/api/sample/{kind}")
def sample_file(kind: str, download: bool = False):
    path = SAMPLE_FILES.get(kind)
    if path is None:
        raise HTTPException(404, "未知的 PDF 文件类型。")
    filenames = {"original": "原文", "translated": "中文译文", "dual": "中英对照"}
    return file_response(path, f"牵引电机论文-第2页-{filenames[kind]}.pdf", download or kind == "dual")


@app.post("/api/jobs", status_code=202)
async def add_job(
    source: Annotated[str, Form()],
    base_url: Annotated[str, Form()] = "",
    model: Annotated[str, Form()] = "",
    api_key: Annotated[str, Form()] = "",
    mode: Annotated[TranslationMode, Form()] = "custom",
    economy: Annotated[bool, Form()] = True,
    pdf: Annotated[UploadFile | None, File()] = None,
    x_workbench_request: Annotated[str | None, Header()] = None,
):
    if x_workbench_request != "1":
        raise HTTPException(400, "请从本地工作台提交翻译。")
    if source not in {"upload", "sample"} or (source == "upload") != (pdf is not None):
        raise HTTPException(400, "请选择要翻译的 PDF。")

    if mode == "custom":
        base_url = normalize_base_url(base_url)
        model = model.strip()
        if not model:
            raise HTTPException(400, "请输入模型名。")
        api_key = api_key.strip()
        if not api_key:
            if urlsplit(base_url).hostname not in {"127.0.0.1", "localhost", "::1"}:
                raise HTTPException(400, "请输入 API Key。")
            api_key = "local"
        if len(base_url) > 2048 or len(model) > 256 or len(api_key) > 4096:
            raise HTTPException(400, "API 地址、模型名或密钥过长。")
    elif mode == "offline" and not is_available(OFFLINE_DIR):
        raise HTTPException(400, "请先安装包含本地模型的完整安装包。")

    job_id = uuid4().hex
    directory = JOBS_DIR / job_id
    filename = "牵引电机论文-第2页.pdf" if pdf is None else Path(pdf.filename or "论文.pdf").name
    try:
        page_count = await run_in_threadpool(prepare_input, directory, pdf)
        job = Job(job_id, filename, directory, page_count, mode)
        await run_in_threadpool(job.save)
    except ValueError:
        raise HTTPException(400, "无法读取 PDF，请确认文件完整且已经解密。") from None
    except OSError:
        raise HTTPException(500, "无法保存 PDF，请检查工作目录和磁盘空间。") from None

    jobs[job_id] = job
    request = dict(input_pdf=job.original, output_dir=directory, page_count=page_count,
                   mode=mode, economy=economy, offline_dir=OFFLINE_DIR)
    if mode == "custom":
        request.update(base_url=base_url, model=model, api_key=api_key)
    task = asyncio.create_task(run_job(job, request))
    tasks[job_id] = task
    task.add_done_callback(lambda _: tasks.pop(job_id, None))
    return job.status()


def get_job(job_id: str) -> Job:
    if JOB_ID.fullmatch(job_id) and (job := jobs.get(job_id) or load_job(JOBS_DIR / job_id)):
        return job
    raise HTTPException(404, "找不到这个翻译任务。")


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    return get_job(job_id).status()


@app.post("/api/jobs/{job_id}/cancel")
async def cancel_job(job_id: str, x_workbench_request: Annotated[str | None, Header()] = None):
    if x_workbench_request != "1":
        raise HTTPException(400, "请从本地工作台取消翻译。")
    job = get_job(job_id)
    if job.state in ACTIVE_STATES:
        await stop_job(job, "cancelled")
    return get_job(job_id).status()


@app.get("/api/jobs/{job_id}/{kind}")
def job_file(job_id: str, kind: str, download: bool = False):
    job = get_job(job_id)
    if kind == "original":
        return file_response(job.original, job.filename, download)
    if kind not in job.outputs:
        raise HTTPException(404, "翻译结果暂不可用。")
    suffix = "中英对照" if kind == "dual" else "中文译文"
    return file_response(job.outputs[kind], f"{Path(job.filename).stem}-{suffix}.pdf", download or kind == "dual")


@app.get("/")
def index():
    return FileResponse(ROOT / "web" / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=ROOT / "web"), name="static")
app.mount("/pdfjs", StaticFiles(directory=ROOT / "node_modules" / "pdfjs-dist", check_dir=False), name="pdfjs")
