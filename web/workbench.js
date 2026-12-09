import * as pdfjs from "/pdfjs/build/pdf.mjs";

globalThis.pdfjsLib = pdfjs;
pdfjs.GlobalWorkerOptions.workerSrc = "/pdfjs/build/pdf.worker.mjs";
const { EventBus, PDFLinkService, PDFViewer } = await import("/pdfjs/web/pdf_viewer.mjs");

const byId = (id) => document.getElementById(id);
const ui = {
  form: byId("translation-form"),
  home: byId("home"),
  history: byId("history"),
  reader: byId("reader"),
  showHome: byId("show-home"),
  showHistory: byId("show-history"),
  showSettings: byId("show-settings"),
  settings: byId("settings"),
  settingsForm: byId("settings-form"),
  settingsError: byId("settings-error"),
  closeSettings: byId("close-settings"),
  cancelSettings: byId("cancel-settings"),
  saveSettings: byId("save-settings"),
  historyMessage: byId("history-message"),
  historyList: byId("history-list"),
  file: byId("file"),
  dropzone: byId("dropzone"),
  selectedName: byId("selected-name"),
  baseUrl: byId("base-url"),
  model: byId("model"),
  apiKey: byId("api-key"),
  showKey: byId("show-key"),
  mode: byId("mode"),
  modeNote: byId("mode-note"),
  customFields: byId("custom-fields"),
  economy: byId("economy"),
  economyOption: byId("economy-option"),
  translate: byId("translate"),
  status: byId("status"),
  statusMessage: byId("status-message"),
  progress: byId("progress"),
  progressValue: byId("progress-value"),
  result: byId("view-result"),
  readerFilename: byId("reader-filename"),
  sync: byId("sync"),
  zoom: byId("zoom"),
  previous: byId("previous"),
  next: byId("next"),
  pageCount: byId("page-count"),
  export: byId("export"),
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
    if (!this.pageCount) return null;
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
let source = null;
let result = null;
let currentView = "home";
let readerGeneration = 0;
let historyGeneration = 0;
let working = false;
let offlineAvailable = null;
let preferences = { mode: "custom", economy: true, base_url: "", model: "" };
let sessionKey = "";

function updateNavigation() {
  const reader = activeReader.ready ? activeReader : original;
  const position = reader.position();
  const count = reader.pageCount;
  ui.pageCount.value = position ? `${position.page} / ${count}` : "– / –";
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
  const reader = activeReader.ready ? activeReader : original;
  const current = reader.position();
  if (!current) return;
  const position = { page: current.page + offset, fraction: 0 };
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
function setKeyVisible(visible) {
  ui.apiKey.type = visible ? "text" : "password";
  ui.showKey.textContent = visible ? "隐藏" : "显示";
  ui.showKey.setAttribute("aria-pressed", String(visible));
}

const modeLabels = { custom: "自定义 API", free: "免费云端", offline: "本地离线" };
const requestHeaders = { "X-Workbench-Request": "1" };
const dateLabel = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" });

function status(message, state = "idle", progress = 0) {
  if (ui.statusMessage.textContent !== message) ui.statusMessage.textContent = message;
  ui.status.dataset.state = state;
  ui.progress.value = progress;
  ui.progressValue.value = Math.round(progress) + "%";
}

function controls() {
  ui.file.disabled = working;
  ui.dropzone.disabled = working;
  ui.translate.hidden = !source || Boolean(result);
  ui.translate.disabled = working;
  ui.translate.textContent = working ? "翻译中" : "开始翻译";
  ui.result.hidden = !result;
}

function exportLink(url) {
  if (url) ui.export.href = url;
  else ui.export.removeAttribute("href");
  ui.export.setAttribute("aria-disabled", String(!url));
  ui.export.tabIndex = url ? 0 : -1;
}

function setView(view) {
  currentView = view;
  for (const name of ["home", "history", "reader"]) ui[name].hidden = name !== view;
  ui.showHome.removeAttribute("aria-current");
  ui.showHistory.removeAttribute("aria-current");
  if (view === "home") ui.showHome.setAttribute("aria-current", "page");
  if (view === "history") ui.showHistory.setAttribute("aria-current", "page");
}

async function json(url, options) {
  const response = await fetch(url, { cache: "no-store", ...options });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "请求失败，请检查本地工作台。");
  }
  return response.json();
}

function updateMode() {
  const mode = ui.mode.value;
  ui.customFields.hidden = mode !== "custom";
  ui.customFields.disabled = mode !== "custom";
  ui.economyOption.hidden = mode === "offline";
  ui.modeNote.textContent = {
    custom: "兼容 OpenAI 的模型或 Agent。",
    free: "待译文字将发送给社区转发服务和硅基流动。",
    offline: offlineAvailable ? "待译文字留在本机，轻量模型适合快速粗读。" : "本地翻译模型尚不可用。",
  }[mode];
}

function settingsError(message) {
  ui.settingsError.textContent = message;
  ui.settingsError.hidden = !message;
}

async function openSettings() {
  await startup;
  if (ui.settings.open) return;
  ui.mode.value = preferences.mode;
  ui.economy.checked = preferences.economy;
  ui.baseUrl.value = preferences.base_url;
  ui.model.value = preferences.model;
  ui.apiKey.value = sessionKey;
  setKeyVisible(false);
  settingsError("");
  updateMode();
  ui.settings.showModal();
  ui.mode.focus();
}

ui.showSettings.addEventListener("click", () => void openSettings());
ui.closeSettings.addEventListener("click", () => ui.settings.close());
ui.cancelSettings.addEventListener("click", () => ui.settings.close());
ui.settings.addEventListener("close", () => {
  ui.apiKey.value = "";
  setKeyVisible(false);
});
ui.showKey.addEventListener("click", () => setKeyVisible(ui.apiKey.type === "password"));
ui.mode.addEventListener("change", updateMode);

ui.settingsForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const values = {
    mode: ui.mode.value,
    economy: ui.economy.checked,
    base_url: ui.baseUrl.value.trim(),
    model: ui.model.value.trim(),
  };
  if (values.mode === "offline" && !offlineAvailable) {
    settingsError("安装包含本地模型的版本后可使用。");
    return;
  }

  const nextKey = values.mode === "custom" ? ui.apiKey.value.trim() : sessionKey;
  ui.saveSettings.disabled = true;
  settingsError("");
  try {
    preferences = await json("/api/settings", {
      method: "PUT",
      headers: { ...requestHeaders, "Content-Type": "application/json" },
      body: JSON.stringify(values),
    });
    sessionKey = nextKey;
    ui.settings.close();
    if (source && !working && !result) status("可以开始翻译 · " + modeLabels[preferences.mode]);
  } catch (error) {
    settingsError(error.message);
  } finally {
    ui.saveSettings.disabled = false;
  }
});

async function openResult(job) {
  const generation = ++readerGeneration;
  setView("reader");
  ui.readerFilename.textContent = job.filename;
  ui.readerFilename.title = job.filename;
  activeReader = original;
  exportLink(null);
  const opened = await Promise.all([original.open(job.original), translated.open(job.translated)]);
  if (generation !== readerGeneration) return;
  if (opened.every(Boolean)) exportLink(job.dual);
  updateNavigation();
}

function historyItem(job) {
  const item = document.createElement("li");
  item.className = "history-item";
  item.dataset.state = job.state;
  const documentInfo = document.createElement("div");
  documentInfo.className = "history-document";
  const name = document.createElement("h3");
  name.textContent = job.filename;
  const meta = document.createElement("p");
  meta.textContent = [dateLabel.format(new Date(job.createdAt)), job.pageCount + " 页", modeLabels[job.mode]]
    .filter(Boolean).join(" · ");
  documentInfo.append(name, meta);
  item.append(documentInfo);
  if (job.state === "done" && job.translated && job.dual) {
    const open = document.createElement("button");
    open.type = "button";
    open.className = "button";
    open.textContent = "查看译文";
    open.setAttribute("aria-label", "查看译文 · " + job.filename);
    open.addEventListener("click", () => void openResult(job));
    item.append(open);
  } else {
    const badge = document.createElement("span");
    badge.className = "history-state";
    badge.textContent = { queued: "排队中", running: "翻译中", error: "翻译失败", interrupted: "已中断" }[job.state] || "译文不可用";
    meta.textContent += " · " + job.message;
    item.append(badge);
  }
  return item;
}

async function refreshHistory() {
  const generation = ++historyGeneration;
  ui.historyMessage.textContent = "正在读取翻译记录";
  ui.historyMessage.hidden = false;
  try {
    const entries = await json("/api/history");
    if (generation !== historyGeneration) return;
    ui.historyList.replaceChildren(...entries.map(historyItem));
    ui.historyMessage.hidden = entries.length > 0;
    ui.historyMessage.textContent = entries.length ? "" : "还没有翻译记录";
  } catch (error) {
    if (generation !== historyGeneration) return;
    ui.historyMessage.textContent = error.message;
  }
}

ui.showHome.addEventListener("click", () => setView("home"));
ui.showHistory.addEventListener("click", () => {
  setView("history");
  void refreshHistory();
});
ui.result.addEventListener("click", () => {
  if (result) void openResult(result);
});

function loadFile(file) {
  if (!file || working) return;
  result = null;
  source = null;
  ui.selectedName.hidden = true;
  if (file.type !== "application/pdf" && !file.name.toLowerCase().endsWith(".pdf")) {
    status("请选择 PDF 文件。", "error");
  } else {
    source = file;
    ui.selectedName.textContent = file.name;
    ui.selectedName.hidden = false;
    status("可以开始翻译 · " + modeLabels[preferences.mode]);
  }
  controls();
}

ui.dropzone.addEventListener("click", () => ui.file.click());
ui.file.addEventListener("change", () => {
  loadFile(ui.file.files[0]);
  ui.file.value = "";
});
ui.home.addEventListener("dragover", (event) => {
  if (event.dataTransfer.types.includes("Files")) event.preventDefault();
});
ui.home.addEventListener("drop", (event) => {
  if (event.dataTransfer.types.includes("Files")) event.preventDefault();
});
ui.dropzone.addEventListener("dragover", (event) => {
  event.preventDefault();
  if (!working) ui.dropzone.classList.add("dragging");
});
ui.dropzone.addEventListener("dragleave", () => ui.dropzone.classList.remove("dragging"));
ui.dropzone.addEventListener("drop", (event) => {
  event.preventDefault();
  ui.dropzone.classList.remove("dragging");
  loadFile(event.dataTransfer.files[0]);
});

function needsSettings() {
  if (preferences.mode === "offline") return !offlineAvailable;
  if (preferences.mode !== "custom") return false;
  if (!preferences.base_url || !preferences.model) return true;
  return !sessionKey && !["127.0.0.1", "localhost", "[::1]"].includes(new URL(preferences.base_url).hostname);
}

ui.form.addEventListener("submit", async (event) => {
  event.preventDefault();
  await startup;
  if (!source || working || result) return;
  if (needsSettings()) {
    status("请先设置翻译方式。");
    void openSettings();
    return;
  }

  const { mode, economy, base_url, model } = preferences;
  const form = new FormData();
  form.set("source", "upload");
  form.set("pdf", source);
  form.set("mode", mode);
  form.set("economy", String(economy));
  if (mode === "custom") {
    form.set("base_url", base_url);
    form.set("model", model);
    form.set("api_key", sessionKey);
  }
  working = true;
  controls();
  status("正在提交翻译", "running");

  try {
    let job = await json("/api/jobs", { method: "POST", body: form, headers: requestHeaders });
    while (job.state === "queued" || job.state === "running") {
      status(job.message, job.state, job.progress);
      await new Promise((resolve) => setTimeout(resolve, 700));
      job = await json("/api/jobs/" + job.id);
    }
    if (job.state !== "done") throw new Error(job.message);
    result = job;
    const usage = job.usage;
    const detail = mode === "offline" ? " · 云端 Token 0" :
      usage ? " · 接口报告 " + (usage.total || usage.prompt + usage.completion) + " Token" : "";
    status(job.message + detail, "done", 100);
  } catch (error) {
    status(error.message, "error");
  } finally {
    working = false;
    controls();
    if (currentView === "history") void refreshHistory();
  }
});

const startup = Promise.allSettled([json("/api/settings"), json("/api/capabilities")]).then(([settings, capabilities]) => {
  if (settings.status === "fulfilled") preferences = settings.value;
  offlineAvailable = capabilities.status === "fulfilled" && capabilities.value.offlineAvailable;
  if (source && !working && !result) status("可以开始翻译 · " + modeLabels[preferences.mode]);
});

