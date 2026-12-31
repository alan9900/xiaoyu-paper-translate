import * as pdfjs from "/pdfjs/build/pdf.mjs";

globalThis.pdfjsLib = pdfjs;
pdfjs.GlobalWorkerOptions.workerSrc = "/pdfjs/build/pdf.worker.mjs";
const { EventBus, PDFLinkService, PDFViewer } = await import("/pdfjs/web/pdf_viewer.mjs");

const byId = (id) => document.getElementById(id);
const ui = {
  sync: byId("sync"), zoom: byId("zoom"), page: byId("page"), pageCount: byId("page-count"),
  previous: byId("previous"), next: byId("next"),
};

const SCROLL_INSET = 12;

class Reader {
  constructor(id) {
    this.container = byId(`${id}-scroll`);
    this.message = byId(`${id}-message`);
    const eventBus = new EventBus();
    this.linkService = new PDFLinkService({ eventBus, externalLinkTarget: 2 });
    this.viewer = new PDFViewer({
      container: this.container,
      viewer: this.container.firstElementChild,
      eventBus,
      linkService: this.linkService,
      annotationMode: pdfjs.AnnotationMode.ENABLE,
    });
    this.linkService.setViewer(this.viewer);
    this.loadingTask = null;
    this.generation = 0;
    this.ready = false;
    this.pendingScroll = null;
    new ResizeObserver(() => {
      if (!this.ready || !this.container.clientWidth || ui.zoom.value !== "page-width") return;
      const position = this.position();
      if (!position) return;
      this.zoom("page-width");
      this.align(position);
    }).observe(this.container);
  }

  show(message) {
    this.message.textContent = message;
    this.message.hidden = message === "";
  }

  close() {
    ++this.generation;
    this.ready = false;
    this.pendingScroll = null;
    this.viewer.setDocument(null);
    this.linkService.setDocument(null);
    const task = this.loadingTask;
    this.loadingTask = null;
    if (task) void task.destroy().catch(() => {});
  }

  async open(url) {
    const generation = ++this.generation;
    this.ready = false;
    this.pendingScroll = null;
    this.viewer.setDocument(null);
    this.linkService.setDocument(null);
    const previous = this.loadingTask;
    this.loadingTask = null;
    if (previous) await previous.destroy().catch(() => {});
    if (generation !== this.generation) return false;
    this.show("正在读取 PDF");

    const task = pdfjs.getDocument({
      url,
      cMapUrl: "/pdfjs/cmaps/",
      cMapPacked: true,
      standardFontDataUrl: "/pdfjs/standard_fonts/",
      wasmUrl: "/pdfjs/wasm/",
      iccUrl: "/pdfjs/iccs/",
      isEvalSupported: false,
    });
    this.loadingTask = task;
    task.onPassword = () => {
      this.show("请打开已经解密的 PDF");
      void task.destroy().catch(() => {});
    };

    try {
      const pdf = await task.promise;
      if (generation !== this.generation) return false;
      this.linkService.setDocument(pdf, url);
      this.viewer.setDocument(pdf);
      await this.viewer.firstPagePromise;
      if (generation !== this.generation) return false;
      this.zoom(ui.zoom.value);
      this.ready = true;
      this.show("");
      return true;
    } catch {
      if (generation === this.generation && !task.destroyed) this.show("无法显示这个 PDF");
      return false;
    }
  }

  zoom(value) {
    this.viewer.currentScaleValue = value;
    if (value === "page-width") this.container.scrollLeft = 0;
  }

  get pageCount() {
    return this.ready ? this.viewer.pagesCount : 0;
  }

  pageTop(page) {
    const element = this.viewer.getPageView(page - 1).div;
    const top = element.getBoundingClientRect().top - this.container.getBoundingClientRect().top;
    return top + this.container.scrollTop;
  }

  position() {
    if (!this.pageCount || !this.container.clientHeight) return null;
    const visibleTop = this.container.scrollTop + SCROLL_INSET;
    let first = 1;
    let last = this.pageCount;
    while (first < last) {
      const middle = Math.ceil((first + last) / 2);
      if (this.pageTop(middle) <= visibleTop) first = middle;
      else last = middle - 1;
    }
    const height = this.viewer.getPageView(first - 1).div.clientHeight || 1;
    const fraction = Math.max(0, Math.min(1, (visibleTop - this.pageTop(first)) / height));
    return { page: first, fraction };
  }

  align({ page, fraction }, fromSync = true) {
    if (!this.pageCount) return;
    page = Math.max(1, Math.min(page, this.pageCount));
    const height = this.viewer.getPageView(page - 1).div.clientHeight;
    const maxScroll = this.container.scrollHeight - this.container.clientHeight;
    const target = Math.min(maxScroll, Math.max(0, this.pageTop(page) + fraction * height - SCROLL_INSET));
    if (Math.abs(this.container.scrollTop - target) < 1) return;
    this.container.scrollTop = target;
    this.pendingScroll = fromSync ? this.container.scrollTop : null;
  }
}

const original = new Reader("original");
const translated = new Reader("translated");
let activeReader = original;
function updateNavigation() {
  const reader = activeReader.ready ? activeReader : original.ready ? original : translated;
  const position = reader.position();
  const count = reader.pageCount;
  if (document.activeElement !== ui.page) ui.page.value = position ? position.page : "–";
  ui.page.disabled = !position;
  ui.pageCount.textContent = "/ " + (count || "–");
  ui.previous.disabled = !position || position.page <= 1;
  ui.next.disabled = !position || position.page >= count;
}

function trackScroll(reader, other) {
  let frame = 0;
  reader.container.addEventListener("scroll", () => {
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      const pending = reader.pendingScroll;
      reader.pendingScroll = null;
      if (pending !== null && Math.abs(reader.container.scrollTop - pending) < 1) return;
      const position = reader.position();
      if (!position) return;
      activeReader = reader;
      if (ui.sync.checked) other.align(position);
      updateNavigation();
    });
  }, { passive: true });
}

trackScroll(original, translated);
trackScroll(translated, original);

function changePage(offset) {
  const reader = activeReader.ready ? activeReader : original.ready ? original : translated;
  const current = reader.position();
  if (!current) return;
  const position = { page: Math.min(reader.pageCount, Math.max(1, current.page + offset)), fraction: 0 };
  reader.align(position, false);
  if (ui.sync.checked) (reader === original ? translated : original).align(position);
  updateNavigation();
}

ui.previous.addEventListener("click", () => changePage(-1));
ui.next.addEventListener("click", () => changePage(1));
ui.zoom.addEventListener("change", () => {
  const positions = [original.position(), translated.position()];
  [original, translated].forEach((reader, index) => {
    if (!positions[index]) return;
    reader.zoom(ui.zoom.value);
    reader.align(positions[index]);
  });
});
ui.sync.addEventListener("change", () => {
  const position = activeReader.position();
  if (ui.sync.checked && position) (activeReader === original ? translated : original).align(position);
});

ui.page.addEventListener("focus", () => ui.page.select());
ui.page.addEventListener("blur", updateNavigation);
ui.page.addEventListener("keydown", event => {
  if (event.key !== "Enter") return;
  const page = Number(ui.page.value);
  const position = activeReader.position();
  ui.page.blur();
  if (position && Number.isInteger(page) && page > 0) changePage(page - position.page);
});

const positions = new Map();
let current = null;
let generation = 0;
document.addEventListener("keydown", event => {
  if (!current || event.altKey || event.metaKey || event.ctrlKey || event.target.matches("select,input,textarea")) return;
  if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
    event.preventDefault();
    changePage(event.key === "ArrowLeft" ? -1 : 1);
  }
});

export function close() {
  ++generation;
  const position = activeReader.position();
  if (current && position) positions.set(current, position);
  current = null;
  original.close();
  translated.close();
  updateNavigation();
}

export async function open(job) {
  const turn = ++generation;
  current = job.original;
  activeReader = original;
  const results = await Promise.all([original.open(job.original), translated.open(job.translated)]);
  if (generation !== turn) return;
  if (!results[0]) activeReader = translated;
  const last = positions.get(current);
  if (last) {
    original.align(last);
    translated.align(last);
  }
  updateNavigation();
}
