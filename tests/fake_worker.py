"""Exercise the real worker with a scripted engine and the bundled sample PDFs."""

import asyncio
import json
import os
import shutil
from pathlib import Path
from unittest.mock import patch


async def scripted_translation(request, on_progress):
    directory = Path(request["input_pdf"]).parent
    record = json.loads((directory / "record.json").read_text(encoding="utf-8"))
    scenario = Path(record["filename"]).stem
    (directory / "worker.pid").write_text(str(os.getpid()), encoding="ascii")
    event = {"type": "progress_update", "stage": "Translate Paragraphs", "overall_progress": 42}
    on_progress(event)
    if scenario == "hang":
        await asyncio.sleep(60)
    if scenario == "repeat":
        for _ in range(600):
            await asyncio.sleep(0.1)
            on_progress(event)
    if scenario == "crash":
        os._exit(17)
    if scenario == "error":
        raise RuntimeError("429 rate limit")
    if scenario == "relay_failed":
        # The relay callback can report an error even if the layout engine
        # swallows it and continues waiting for other paragraphs.
        on_progress({"type": "error", "message": "模拟云端服务限流"})
        await asyncio.sleep(60)

    sample = Path(__file__).resolve().parents[1] / "output" / "pdf"
    outputs = {}
    for kind, suffix in (("translated", "zh"), ("dual", "en-zh")):
        path = Path(request["output_dir"]) / f"{kind}.pdf"
        source = sample / f"traction-motor-page-2.{suffix}.pdf"
        if scenario == "unchanged" and kind == "translated":
            source = request["input_pdf"]
        if not (scenario == "missing" and kind == "dual"):
            shutil.copyfile(source, path)
        outputs[kind] = path
    return outputs, None


def fake_worker(pipe, request):
    # The spawn target must live at module scope on Windows.
    import translation_worker

    with patch.object(translation_worker, "translate_pdf", scripted_translation):
        translation_worker.worker_main(pipe, request)
