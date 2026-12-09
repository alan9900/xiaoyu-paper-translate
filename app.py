import asyncio
import hmac
import json
import os
import re
import shutil
from contextlib import AsyncExitStack, aclosing, asynccontextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import uuid4

import pymupdf
from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from offline_translation import (
    OfflineComponentsError,
    is_available,
    local_translation_config,
)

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
HAN_CHARACTERS = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
ENGLISH_WORDS = re.compile(r"\b[A-Za-z]{3,}\b")
JOB_ID = re.compile(r"[a-f0-9]{32}")
TranslationMode = Literal["custom", "free", "offline"]
STAGE_NAMES = {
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
}


class NoChineseTranslationError(Exception):
    pass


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
    if not JOB_ID.fullmatch(directory.name) or directory.is_symlink() or not source.is_file():
        return None
    try:
        record = directory / "record.json"
        if not record.is_file():
            outputs = {kind: directory / f"source.no_watermark.zh-CN.{suffix}.pdf"
                       for kind, suffix in (("translated", "mono"), ("dual", "dual"))}
            if not all(path.is_file() for path in outputs.values()):
                return None
            page_count = pdf_page_count(source)
            if any(pdf_page_count(path) != page_count for path in outputs.values()):
                return None
            return Job(directory.name, "旧版翻译.pdf", directory, page_count,
                       created_at=datetime.fromtimestamp(outputs["dual"].stat().st_mtime, UTC),
                       state="done", progress=100, message="翻译已完成", outputs=outputs)

        data = json.loads(record.read_text(encoding="utf-8"))
        job = Job(directory.name, data["filename"], directory, data["page_count"], data["mode"],
                  datetime.fromisoformat(data["created_at"]).astimezone(UTC),
                  state=data["state"], message=data["message"], usage=data.get("usage"))
        if job.state == "done":
            for kind in ("translated", "dual"):
                name = data["outputs"][kind]
                path = directory / name
                if Path(name).name != name or path.suffix.lower() != ".pdf" or not path.is_file():
                    return replace(job, state="error", message="本机找不到完整的译文文件", outputs={})
                job.outputs[kind] = path
            job.progress = 100
        elif job.state in {"queued", "running"}:
            job.state, job.message = "interrupted", "上次关闭时翻译尚未完成"
        return job
    except (KeyError, OSError, TypeError, ValueError):
        return None


jobs: dict[str, Job] = {}
tasks: set[asyncio.Task] = set()


@asynccontextmanager
async def lifespan(app):
    app.state.translation_queue = asyncio.Lock()
    yield
    pending = list(tasks)
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)


app = FastAPI(title="小雨论文翻译", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])


@app.middleware("http")
async def require_desktop_session(request: Request, call_next):
    if DESKTOP_TOKEN and not hmac.compare_digest(
        request.headers.get("X-Xiaoyu-Session", "").encode(), DESKTOP_TOKEN
    ):
        return JSONResponse({"detail": "请从小雨论文翻译窗口发起请求。"}, status_code=403)
    return await call_next(request)


def pdf_page_count(path: Path) -> int:
    try:
        with pymupdf.open(path) as pdf:
            if pdf.is_pdf and not pdf.needs_pass and pdf.page_count:
                return pdf.page_count
    except pymupdf.FileDataError:
        pass
    raise ValueError("PDF unavailable")


def check_translation(source_path: Path, translated_path: Path):
    with pymupdf.open(source_path) as source, pymupdf.open(translated_path) as translated:
        english_words = 0
        for original_page, translated_page in zip(source, translated, strict=True):
            original_text = original_page.get_text()
            english_words += len(ENGLISH_WORDS.findall(original_text))
            if len(HAN_CHARACTERS.findall(translated_page.get_text())) > len(HAN_CHARACTERS.findall(original_text)):
                return
        if english_words >= 20:
            raise NoChineseTranslationError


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


def error_message(error: Exception, mode: str) -> str:
    if isinstance(error, OfflineComponentsError):
        return "离线翻译组件暂不可用，请安装包含本地模型的更新包。"
    if isinstance(error, NoChineseTranslationError):
        if mode == "custom":
            return "模型未生成可见的中文译文，请检查 API Key、模型名和接口兼容性。"
        return "未生成可见的中文译文，请确认原文包含可选中的英文文本。"
    message = str(error).casefold()
    if "scanned" in message:
        return "引擎识别到扫描件。请先为 PDF 添加可选中文本层，再提交翻译。"
    if mode == "offline":
        return "本地模型未能生成完整译文。请检查 PDF、离线组件和可用内存后重试。"
    if mode == "free":
        if any(value in message for value in ("429", "rate limit", "quota")):
            return "免费云端服务已限流或额度不足，请稍后重试。"
        return "免费云端未能完成翻译，请检查 PDF 和网络，或稍后重试。"
    if any(value in message for value in ("401", "invalid_api_key", "unauthorized")):
        return "模型服务拒绝了 API Key，请检查密钥和 API 地址。"
    if any(value in message for value in ("429", "rate limit", "quota")):
        return "模型服务已限流或额度不足，请检查额度后重试。"
    if any(value in message for value in ("403", "forbidden", "permission")):
        return "模型服务拒绝了请求，请检查模型访问权限。"
    if any(value in message for value in ("404", "model_not_found")):
        return "模型或接口未找到，请检查模型名和 API 地址。"
    if any(value in message for value in ("timeout", "connection", "connect error")):
        return "连接超时或失败，请检查 API 地址和网络。"
    return "翻译未生成完整结果。请检查 PDF、API 地址和模型名后重试。"


def read_usage(event, config):
    stats = event.get("token_usage", {}).values()
    if config is not None:
        from babeldoc.rust_translation_service import RustTranslatorService

        translators = (config.translator, config.get_term_extraction_translator())
        stats = []
        for translator in {id(item): item for item in translators}.values():
            total, prompt, completion, _ = RustTranslatorService(translator).usage_counters()
            stats.append({"total": total, "prompt": prompt, "completion": completion})
    stats = list(stats)
    usage = {key: sum(int(item.get(key, 0) or 0) for item in stats) for key in ("total", "prompt", "completion")}
    return usage if any(usage.values()) else None


async def translate_pdf(input_pdf: Path, output_dir: Path, engine, on_progress, *, economy=True):
    from pdf2zh_next.config.model import PDFSettings, SettingsModel, TranslationSettings
    from pdf2zh_next.config.translate_engine_model import SiliconFlowFreeSettings
    from pdf2zh_next.high_level import (
        babeldoc_translate,
        create_babeldoc_config,
        do_translate_async_stream,
    )

    config = None
    result = None
    usage = None
    async with AsyncExitStack() as stack:
        if engine is None:
            config = await run_in_threadpool(local_translation_config, OFFLINE_DIR, input_pdf, output_dir)
        else:
            settings = SettingsModel(
                translation=TranslationSettings(
                    lang_in="en", lang_out="zh-CN", output=str(output_dir), no_auto_extract_glossary=economy
                ),
                pdf=PDFSettings(watermark_output_mode="no_watermark"),
                translate_engine_settings=engine,
            )
            if isinstance(engine, SiliconFlowFreeSettings):
                from free_cloud import free_cloud_config

                config = await run_in_threadpool(free_cloud_config, settings, input_pdf)
                stack.push_async_callback(run_in_threadpool, config.translator.client.close)
            elif DESKTOP_TOKEN:
                # Run BabelDOC here so Windows process creation cannot stall the desktop reader.
                settings.validate_settings()
                config = await run_in_threadpool(create_babeldoc_config, settings, input_pdf)

        stream = babeldoc_translate(config) if config is not None else do_translate_async_stream(settings, input_pdf)
        events = await stack.enter_async_context(aclosing(stream))
        async for event in events:
            event_type = event.get("type")
            if event_type == "finish":
                result = event["translate_result"]
                usage = read_usage(event, config)
                break
            if event_type == "error":
                raise RuntimeError(event.get("error", "PDF translation failed"))
            if event_type in {"progress_start", "progress_update", "progress_end"}:
                on_progress(event)

    if result:
        mono = result.no_watermark_mono_pdf_path or result.mono_pdf_path
        dual = result.no_watermark_dual_pdf_path or result.dual_pdf_path
        if mono and dual:
            return {"translated": Path(mono), "dual": Path(dual)}, usage
    raise RuntimeError("Missing translated or bilingual PDF")


async def run_job(job: Job, engine, economy: bool):
    def update(event):
        job.progress = max(job.progress, min(99, float(event.get("overall_progress", 0))))
        stage = event.get("stage")
        if job.mode == "offline" and stage == "Translate Paragraphs":
            job.message = "在本机翻译正文"
        elif job.mode == "free" and stage == "Translate Paragraphs":
            job.message = "等待免费云端译文"
        else:
            job.message = STAGE_NAMES.get(stage, "正在处理 PDF")

    async with app.state.translation_queue:
        job.state = "running"
        job.message = "正在启动翻译引擎"
        try:
            outputs, usage = await translate_pdf(job.original, job.directory, engine, update, economy=economy)
            for path in outputs.values():
                if await run_in_threadpool(pdf_page_count, path) != job.page_count:
                    raise RuntimeError("PDF page count mismatch")
            await run_in_threadpool(check_translation, job.original, outputs["translated"])
        except Exception as exc:  # noqa: BLE001 - Always put failed jobs in a terminal state.
            result = replace(job, state="error", message=error_message(exc, job.mode))
        else:
            result = replace(job, state="done", progress=100, message="翻译已完成", outputs=outputs, usage=usage)
        try:
            await run_in_threadpool(result.save)
        except OSError:
            result.message = f"{result.message} · 无法保存翻译记录"
        jobs[job.id] = result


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
def sample_file(kind: str):
    path = SAMPLE_FILES.get(kind)
    if path is None:
        raise HTTPException(404, "未知的 PDF 文件类型。")
    filenames = {"original": "原文", "translated": "中文译文", "dual": "中英对照"}
    return file_response(path, f"牵引电机论文-第2页-{filenames[kind]}.pdf", kind == "dual")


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

    engine = None
    if mode == "custom":
        from pdf2zh_next.config.translate_engine_model import OpenAICompatibleSettings

        base_url = normalize_base_url(base_url)
        model = model.strip()
        if not model:
            raise HTTPException(400, "请输入模型名。")
        api_key = api_key.strip()
        if not api_key:
            if urlsplit(base_url).hostname not in {"127.0.0.1", "localhost", "::1"}:
                raise HTTPException(400, "请输入 API Key。")
            api_key = "local"
        engine = OpenAICompatibleSettings(
            openai_compatible_base_url=base_url,
            openai_compatible_api_key=api_key,
            openai_compatible_model=model,
            openai_compatible_send_temperature=False,
            openai_compatible_send_reasoning_effort=False,
        )
    elif mode == "free":
        from pdf2zh_next.config.translate_engine_model import SiliconFlowFreeSettings

        engine = SiliconFlowFreeSettings()
    elif not is_available(OFFLINE_DIR):
        raise HTTPException(400, "请先安装包含本地模型的更新包。")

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
    task = asyncio.create_task(run_job(job, engine, economy))
    tasks.add(task)
    task.add_done_callback(tasks.discard)
    return job.status()


def get_job(job_id: str) -> Job:
    if JOB_ID.fullmatch(job_id) and (job := jobs.get(job_id) or load_job(JOBS_DIR / job_id)):
        return job
    raise HTTPException(404, "找不到这个翻译任务。")


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    return get_job(job_id).status()


@app.get("/api/jobs/{job_id}/{kind}")
def job_file(job_id: str, kind: str):
    job = get_job(job_id)
    if kind == "original":
        return file_response(job.original, job.filename)
    if kind not in job.outputs:
        raise HTTPException(404, "翻译结果暂不可用。")
    suffix = "中英对照" if kind == "dual" else "中文译文"
    return file_response(job.outputs[kind], f"{Path(job.filename).stem}-{suffix}.pdf", kind == "dual")


@app.get("/")
def index():
    return FileResponse(ROOT / "web" / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=ROOT / "web"), name="static")
app.mount("/pdfjs", StaticFiles(directory=ROOT / "node_modules" / "pdfjs-dist"), name="pdfjs")
