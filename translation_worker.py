"""One isolated translation run. The web server only imports lightweight helpers."""

import asyncio
import multiprocessing
import os
import re
import sys
import tempfile
import threading
from contextlib import AsyncExitStack, aclosing, suppress
from pathlib import Path

import pymupdf
from starlette.concurrency import run_in_threadpool

HAN_CHARACTERS = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
ENGLISH_WORDS = re.compile(r"\b[A-Za-z]{3,}\b")
PDF_LOCK = threading.Lock()


class NoChineseTranslationError(Exception):
    pass


class OfflineComponentsError(RuntimeError):
    pass


class AssetError(RuntimeError):
    pass


def is_available(root: Path) -> bool:
    return all((root / "model" / name).is_file() for name in ("model.bin", "source.spm", "target.spm")) and all(
        (root / "libs" / name).is_dir() for name in ("ctranslate2", "sentencepiece")
    )


def pdf_page_count(path: Path) -> int:
    try:
        # Concurrent uploads and legacy history scans can share a process.
        # PyMuPDF is not thread-safe, even with separate PDF documents.
        with PDF_LOCK, pymupdf.open(path) as pdf:
            if pdf.is_pdf and not pdf.needs_pass and pdf.page_count:
                return pdf.page_count
    except RuntimeError:
        pass
    raise ValueError("PDF unavailable")


def check_translation(source_path: Path, translated_path: Path):
    with PDF_LOCK, pymupdf.open(source_path) as source, pymupdf.open(translated_path) as translated:
        english_words = 0
        for original_page, translated_page in zip(source, translated, strict=True):
            original_text = original_page.get_text()
            english_words += len(ENGLISH_WORDS.findall(original_text))
            if len(HAN_CHARACTERS.findall(translated_page.get_text())) > len(HAN_CHARACTERS.findall(original_text)):
                return
        if english_words >= 20:
            raise NoChineseTranslationError


def error_message(error: Exception, mode: str) -> str:
    if isinstance(error, AssetError):
        return "版面模型或字体准备失败，请检查网络和磁盘空间后重试，或使用完整安装包。"
    if isinstance(error, OfflineComponentsError):
        return "离线翻译组件暂不可用，请安装包含本地模型的完整安装包。"
    if isinstance(error, NoChineseTranslationError):
        if mode == "custom":
            return "模型未生成可见的中文译文，请检查 API Key、模型名和接口兼容性。"
        return "未生成可见的中文译文，请确认原文包含可选中的英文文本。"
    message = f"{type(error).__name__} {error}".casefold()
    if "scanned" in message:
        return "引擎识别到扫描件。请先为 PDF 添加可选中文本层，再提交翻译。"
    if mode == "offline":
        return "本地模型未能生成完整译文。请检查 PDF、离线组件和可用内存后重试。"
    if mode == "free":
        if any(value in message for value in ("429", "rate limit", "quota")):
            return "免费云端服务已限流或额度不足，请稍后重试。"
        if any(value in message for value in ("timeout", "connection", "connect error")):
            return "免费云端连接超时或失败，请稍后重试或改用本地离线。"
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


def read_usage(config):
    from babeldoc.rust_translation_service import RustTranslatorService

    translators = (config.translator, config.get_term_extraction_translator())
    stats = []
    for translator in {id(item): item for item in translators}.values():
        total, prompt, completion, _ = RustTranslatorService(translator).usage_counters()
        stats.append({"total": total, "prompt": prompt, "completion": completion})
    usage = {key: sum(int(item.get(key, 0) or 0) for item in stats) for key in ("total", "prompt", "completion")}
    return usage if any(usage.values()) else None


async def prepare_assets(on_progress):
    """Surface cold-start downloads before BabelDOC emits its first page event."""
    from babeldoc.assets import assets

    def report(stage, index=0, total=0):
        on_progress({"type": "progress_update", "stage": stage, "stage_current": index, "stage_total": total})

    try:
        report("Check assets")
        manifest = assets.generate_all_assets_file_list()
        # The Windows installer seeds these files. Avoid rehashing the entire
        # cache here: BabelDOC verifies hashes when it loads the actual assets.
        if any(not assets.get_cache_file_path(item["name"], "models").is_file() for item in manifest["models"]):
            report("Download layout")
            await assets.get_doclayout_onnx_model_path_async()
        fonts = dict.fromkeys(name for group in assets.get_font_family("zh-CN").values() for name in group)
        missing = [name for name in fonts if not assets.get_cache_file_path(name, "fonts").is_file()]
        for index, name in enumerate(missing, start=1):
            report("Download fonts", index, len(missing))
            await assets.get_font_and_metadata_async(name)
        report("Load engine")
    except (Exception, SystemExit) as exc:
        # The upstream downloader may call sys.exit when every mirror fails.
        raise AssetError from exc


async def translate_pdf(request, on_progress):
    # Keep all model imports and native runtime initialization out of the web server.
    import numpy  # noqa: F401 - initialize before the translation engine starts threads on Windows
    import onnxruntime

    # Disable optional runtime telemetry before the first layout session.
    onnxruntime.disable_telemetry_events()
    from pdf2zh_next.config.model import PDFSettings, SettingsModel, TranslationSettings
    from pdf2zh_next.config.translate_engine_model import OpenAICompatibleSettings, SiliconFlowFreeSettings
    from pdf2zh_next.high_level import (
        babeldoc_translate,
        create_babeldoc_config,
    )

    input_pdf, output_dir = request["input_pdf"], request["output_dir"]
    mode = request["mode"]
    await prepare_assets(on_progress)
    result = None
    usage = None
    async with AsyncExitStack() as stack:
        if mode == "offline":
            from offline_translation import local_translation_config

            config = await run_in_threadpool(local_translation_config, request["offline_dir"], input_pdf, output_dir)
        else:
            if mode == "free":
                engine = SiliconFlowFreeSettings()
            else:
                engine = OpenAICompatibleSettings(
                    openai_compatible_base_url=request["base_url"],
                    openai_compatible_api_key=request["api_key"],
                    openai_compatible_model=request["model"],
                    openai_compatible_send_temperature=False,
                    openai_compatible_send_reasoning_effort=False,
                )
            settings = SettingsModel(
                translation=TranslationSettings(
                    lang_in="en", lang_out="zh-CN", output=str(output_dir),
                    no_auto_extract_glossary=request["economy"],
                ),
                pdf=PDFSettings(watermark_output_mode="no_watermark"),
                translate_engine_settings=engine,
            )
            if mode == "free":
                from free_cloud import free_cloud_config

                def cloud_failure(exc):
                    on_progress({"type": "error", "message": error_message(exc, mode)})

                config = await run_in_threadpool(free_cloud_config, settings, input_pdf, cloud_failure)
                stack.push_async_callback(run_in_threadpool, config.translator.client.close)
            else:
                settings.validate_settings()
                # Reuse the same client for terminology and body text. Without
                # matching rates the factory issues two billable health probes.
                settings.translation.term_qps = settings.translation.qps
                config = await run_in_threadpool(create_babeldoc_config, settings, input_pdf)

        stream = babeldoc_translate(config)
        events = await stack.enter_async_context(aclosing(stream))
        async for event in events:
            event_type = event.get("type")
            if event_type == "finish":
                result = event["translate_result"]
                # Some providers return incomplete counters. Preserve a valid PDF.
                with suppress(Exception):
                    usage = read_usage(config)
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


def kill_helpers(pid: int):
    # BabelDOC can start its own native helper processes. psutil ships with BabelDOC.
    try:
        import psutil
    except ImportError:
        return

    with suppress(psutil.Error):
        children = psutil.Process(pid).children(recursive=True)
        for child in reversed(children):
            with suppress(psutil.Error):
                child.kill()


def _watch_parent():
    parent = multiprocessing.parent_process()
    if parent is not None:
        parent.join()
        # The desktop or backend was terminated without its shutdown handler.
        try:
            kill_helpers(os.getpid())
        finally:
            os._exit(1)


def worker_main(pipe, request):
    # pythonw.exe is windowless and leaves these streams unset. Some model
    # libraries expect a real stream during import.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    threading.Thread(target=_watch_parent, daemon=True).start()

    # Progress and relay errors can arrive on different BabelDOC threads.
    write_lock = threading.Lock()

    def send(event):
        with write_lock:
            pipe.send(event)

    def progress(event):
        # Never pass model objects, unsanitized errors or credentials back.
        fields = ("type", "message") if event["type"] == "error" else (
            "type", "stage", "overall_progress", "stage_current", "stage_total"
        )
        send({key: event.get(key) for key in fields})

    with pipe:
        try:
            # Keep temporary documents together so the supervisor can remove
            # them even when the engine gets stuck and must be killed.
            scratch = request["output_dir"] / ".engine-temp"
            scratch.mkdir()
            tempfile.tempdir = str(scratch.resolve())
            outputs, usage = asyncio.run(translate_pdf(request, progress))
            progress({"type": "progress_start", "stage": "Verify PDF", "overall_progress": 99})
            for path in outputs.values():
                if pdf_page_count(path) != request["page_count"]:
                    raise RuntimeError("PDF page count mismatch")
            check_translation(request["input_pdf"], outputs["translated"])
        except Exception as exc:
            send({"type": "error", "message": error_message(exc, request["mode"])})
        else:
            send({"type": "finish", "outputs": outputs, "usage": usage})
