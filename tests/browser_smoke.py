"""End-to-end checks using Chromium, a local server and a simulated translation engine.

Run from the repository root: python -m tests.browser_smoke
Set CHROMIUM_PATH to use an existing local Chromium executable.
"""

import os
import socket
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

import pymupdf
import uvicorn
from playwright.sync_api import expect, sync_playwright

import app
from tests.fake_worker import fake_worker


def capture(page, name):
    folder = os.environ.get("XIAOYU_SCREENSHOTS")
    if folder:
        page.screenshot(path=str(Path(folder) / (name + ".png")), animations="disabled")


def exercise(page, origin):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: print(msg.text) if msg.type == "error" else None)
    page.set_default_timeout(10000)
    expect.set_options(timeout=20000)
    page.goto(origin)
    expect(page.locator("#sample")).to_be_visible()
    capture(page, "home")
    page.click("#show-settings")
    capture(page, "settings")
    page.check('input[value="free"]')
    page.click("#save-settings")
    expect(page.locator("#mode-name")).to_have_text("免费云端")
    page.click("#sample")

    for selector in ("#original-scroll", "#translated-scroll"):
        expect(page.locator(selector + " canvas").first).to_be_visible()
    expect(page.locator(".pdfViewer .canvasWrapper canvas")).to_have_count(2, timeout=20000)
    expect(page.locator("#original-scroll .textLayer span").first).to_be_attached(timeout=20000)
    expect(page.locator("#translated-scroll .textLayer span").first).to_be_attached(timeout=20000)
    expect(page.locator(".pdfViewer .loadingIcon")).to_have_count(0, timeout=20000)
    capture(page, "reader")
    for link in ("#mono", "#export"):
        with page.expect_download() as result:
            page.click(link)
        pdf = result.value
        assert pdf.suggested_filename.endswith(".pdf") and pdf.path().read_bytes().startswith(b"%PDF-")
    page.keyboard.press("Escape")
    sample = app.SAMPLE_PDF.read_bytes()

    def submit(*names):
        page.set_input_files("#file", [{"name": name + ".pdf", "mimeType": "application/pdf", "buffer": sample}
                                       for name in names])
        expect(page.locator("#selected-list li")).to_have_count(len(names))
        page.click("#translate")
        expect(page.locator("#dropzone")).to_be_visible()

    submit("hang")
    expect(page.locator("#recent-list")).to_contain_text("42%")
    submit("下一篇论文", "提前取消")
    page.get_by_role("button", name="取消翻译 提前取消.pdf").click()
    expect(page.locator("#recent-list")).to_contain_text("已取消")
    active = page.locator("#recent-list")
    expect(active).to_contain_text("42%")
    expect(active).to_contain_text("排队中")
    capture(page, "queue")
    page.reload()
    expect(active).to_contain_text("42%")
    page.get_by_role("button", name="取消翻译 hang.pdf").click()
    expect(active).to_contain_text("已取消")
    expect(active).to_contain_text("已完成")
    submit("error")
    expect(active).to_contain_text("限流")
    page.click("#show-history")
    capture(page, "history")
    page.fill("#search", "hang")
    expect(page.locator("#history-list li")).to_have_count(1)
    page.select_option("#filter", "done")
    expect(page.locator("#history-list li")).to_have_count(0)
    page.select_option("#filter", "cancelled")
    page.get_by_role("button", name="重新翻译 hang.pdf").click()
    expect(page.locator("#selected-list")).to_contain_text("hang.pdf")
    page.get_by_role("button", name="移除 hang.pdf").click()
    page.get_by_role("button", name="查看译文 下一篇论文.pdf").click()
    expect(page.locator("#translated-scroll canvas").first).to_be_visible()
    page.click("#reader-back")
    page.set_viewport_size({"width": 860, "height": 580})
    capture(page, "small")
    for width in [860, 390]:
        page.set_viewport_size({"width": width, "height": 700})
        assert page.locator("main").evaluate("el => el.scrollWidth <= el.clientWidth")
    capture(page, "mobile")
    page.set_viewport_size({"width": 1360, "height": 850})
    # Store a complete multi-page record, like a document from a previous session.
    directory = app.JOBS_DIR / ("c" * 32)
    directory.mkdir()
    job = app.Job(directory.name, "多页阅读.pdf", directory, 3, "free", state="done")
    for kind, source in app.SAMPLE_FILES.items():
        path = job.original if kind == "original" else directory / (kind + ".pdf")
        with pymupdf.open(source) as original, pymupdf.open() as doc:
            for _ in range(3):
                doc.insert_pdf(original)
            doc.save(path)
        if kind != "original":
            job.outputs[kind] = path
    job.save()
    page.click("#show-history")
    page.get_by_role("button", name="查看译文 多页阅读.pdf").click()
    expect(page.locator("#page-count")).to_have_text("/ 3")
    page.fill("#page", "2")
    page.press("#page", "Enter")
    expect(page.locator("#page")).to_have_value("2")
    page.wait_for_function('document.querySelector("#translated-scroll").scrollTop > 400')
    page.click("#next")
    expect(page.locator("#page")).to_have_value("3")
    page.click("#previous")
    expect(page.locator("#page")).to_have_value("2")
    page.click("#reader-back")
    page.get_by_role("button", name="查看译文 多页阅读.pdf").click()
    expect(page.locator("#page")).to_have_value("2")
    assert not errors, errors


def main():
    with tempfile.TemporaryDirectory() as folder, socket.socket() as listener, sync_playwright() as pw:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        origin = "http://127.0.0.1:" + str(listener.getsockname()[1])
        with patch.multiple(app, JOBS_DIR=Path(folder) / "jobs", SETTINGS_FILE=Path(folder) / "settings.json",
                            DESKTOP_TOKEN=b"", worker_main=fake_worker):
            server = uvicorn.Server(uvicorn.Config(app.app, log_level="warning"))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            try:
                with pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH")) as browser:
                    page = browser.new_page(viewport={"width": 1360, "height": 850}, locale="zh-CN")
                    exercise(page, origin)
            finally:
                server.should_exit = True
                thread.join(timeout=10)
    print("Browser checks passed.")


if __name__ == "__main__":
    main()
