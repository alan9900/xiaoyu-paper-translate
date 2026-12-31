const $ = id => document.getElementById(id);
const modes = { custom: "自定义 API", free: "免费云端", offline: "本地离线" };
const modeIcons = { custom: "api", free: "cloud", offline: "monitor" };
const headers = { "X-Workbench-Request": "1" };
const date = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" });
const running = job => ["queued", "running"].includes(job.state);
const records = new Map();
const cancelling = new Set();
let view = "home";
let sample;
let preferences = { mode: "custom", economy: true, base_url: "", model: "" };
let sessionKey = "";
let offline = false;
let toastTimer;

function message(id, value) {
  $(id).textContent = value;
  $(id).hidden = !value;
}

function toast(value) {
  message("toast", value);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => message("toast", ""), 4200);
}

function element(tag, className, text) {
  const item = document.createElement(tag);
  item.className = className;
  if (text) item.textContent = text;
  return item;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS(svg.namespaceURI, "use");
  use.setAttribute("href", "/static/symbols.svg#" + name);
  svg.append(use);
  svg.setAttribute("aria-hidden", "true");
  return svg;
}

function action(label, callback, className = "button compact") {
  const button = element("button", className, label);
  button.type = "button";
  button.addEventListener("click", callback);
  return button;
}

async function request(url, options = {}, timeout = 8000, pdf = false) {
  const deadline = AbortSignal.timeout(timeout);
  const signal = options.signal ? AbortSignal.any([options.signal, deadline]) : deadline;
  try {
    const response = await fetch(url, { cache: "no-store", ...options, signal });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(typeof body.detail === "string" ? body.detail : "请求失败，请检查本地服务。");
    }
    return await (pdf ? response.blob() : response.json());
  } catch (error) {
    if (deadline.aborted) throw new Error("本地服务响应超时，请查看翻译记录。");
    if (error instanceof TypeError) throw new Error("暂时无法连接本地服务。");
    throw error;
  }
}

// An API key is valid only for the endpoint explicitly selected this session.
function customReady() {
  if (!preferences.base_url || !preferences.model) return false;
  try {
    const host = new URL(preferences.base_url).hostname;
    return Boolean(sessionKey) || ["127.0.0.1", "localhost", "[::1]"].includes(host);
  } catch { return false; }
}

function needsConfig() {
  if (preferences.mode === "offline") return !offline;
  return preferences.mode === "custom" && !customReady();
}

function note(mode) {
  if (mode === "free") return "待译文字会发送到社区转发服务和硅基流动，服务繁忙时可能限流。";
  if (mode === "offline") return offline ? "文字仅在本机处理。内置英译中模型适合快速粗读。" : "本机未检测到离线模型，请安装完整版或选择其他方式。";
  return "待译文字会发送到你指定的 OpenAI 兼容接口。密钥仅在本次使用。";
}

function showMode() {
  const { mode, economy } = preferences;
  $("mode-name").textContent = mode === "custom" && !preferences.base_url ? "选择翻译方式" : modes[mode];
  $("mode-icon").setAttribute("href", "/static/symbols.svg#" + modeIcons[mode]);
  $("quick-option").hidden = mode === "offline";
  $("quick-terms").checked = !economy;
  $("privacy").textContent = needsConfig() && mode === "custom" ?
    "请先选择免费云端、本地离线或自定义 API。" : note(mode);
}

const modeGroup = $("settings-form").elements.namedItem("mode");
function editMode() {
  const mode = modeGroup.value;
  $("mode-note").textContent = note(mode);
  $("custom-fields").hidden = $("custom-fields").disabled = mode !== "custom";
  $("term-option").hidden = mode === "offline";
  message("settings-error", "");
}

function showKey(show) {
  $("api-key").type = show ? "text" : "password";
  $("show-key").textContent = show ? "隐藏" : "显示";
  $("show-key").setAttribute("aria-pressed", String(show));
}

async function configure() {
  await startup;
  if ($("settings").open) return;
  modeGroup.value = preferences.mode;
  $("terms").checked = $("quick-terms").checked;
  $("base-url").value = preferences.base_url;
  $("api-key").value = sessionKey;
  $("model").value = preferences.model;
  showKey(false);
  editMode();
  $("settings").showModal();
  $("settings").querySelector("input:checked")?.focus();
}

$("show-settings").onclick = $("configure").onclick = configure;
$("cancel-settings").onclick = $("close-settings").onclick = () => $("settings").close();
$("settings").onclose = () => { $("api-key").value = ""; showKey(false); };
$("show-key").onclick = () => showKey($("api-key").type === "password");
$("base-url").oninput = () => { $("api-key").value = ""; };
for (const radio of modeGroup) radio.onchange = editMode;
$("settings-form").onsubmit = async event => {
  event.preventDefault();
  const mode = modeGroup.value;
  const values = { ...preferences, mode, economy: !$("terms").checked };
  let key = sessionKey;
  if (mode === "custom") {
    values.base_url = $("base-url").value.trim();
    values.model = $("model").value.trim();
    key = $("api-key").value.trim();
    if (!key) {
      try {
        if (!["127.0.0.1", "localhost", "[::1]"].includes(new URL(values.base_url).hostname)) {
          return message("settings-error", "请输入 API Key，或选择免密钥的翻译方式。");
        }
      } catch { return message("settings-error", "请输入有效的 API 地址。"); }
    }
  }
  if (mode === "offline" && !offline) return message("settings-error", "未安装本地模型。");
  $("save-settings").disabled = true;
  try {
    preferences = await request("/api/settings", {
      method: "PUT", headers: { ...headers, "Content-Type": "application/json" }, body: JSON.stringify(values),
    });
    sessionKey = key;
    showMode();
    $("settings").close();
    toast("翻译设置已保存，将用于新任务。");
  } catch (error) {
    message("settings-error", error.message);
  } finally { $("save-settings").disabled = false; }
};

function setView(name) {
  view = name;
  document.body.classList.toggle("reading", name === "reader");
  for (const id of ["home", "history", "reader"]) $(id).hidden = name !== id;
  for (const id of ["home", "history"]) {
    if (name === id) $("show-" + id).setAttribute("aria-current", "page");
    else $("show-" + id).removeAttribute("aria-current");
  }
  render();
}

let viewer;
let previousView;
let opening = 0;
async function openResult(job) {
  const turn = ++opening;
  previousView = view;
  message("toast", "");
  setView("reader");
  $("reader-filename").textContent = $("reader-filename").title = job.filename;
  $("export").href = job.dual;
  $("mono").href = job.translated + "?download=1";
  for (const id of ["original-message", "translated-message"]) message(id, "正在读取 PDF…");
  try {
    // The upload and cancel controls must work even if PDF.js fails to load.
    const module = await import("./reader.js");
    if (turn !== opening) return;
    viewer = module;
    await viewer.open(job);
  } catch {
    if (turn !== opening) return;
    for (const id of ["original-message", "translated-message"]) message(id, "阅读器加载失败，仍可下载 PDF。");
  }
}

function closeReader() {
  ++opening;
  viewer?.close();
  setView(previousView || "home");
}

$("reader-back").onclick = closeReader;
document.addEventListener("keydown", event => {
  if (view === "reader" && event.key === "Escape") closeReader();
});
$("sample").onclick = () => openResult(sample);
$("show-home").onclick = () => setView("home");
$("show-history").onclick = $("see-all").onclick = () => {
  $("filter").value = "all";
  $("search").value = "";
  setView("history");
  refresh();
};
$("search").oninput = $("filter").onchange = () => render();
$("refresh").onclick = () => refresh();

// Only the upload in flight is busy. Running jobs never lock the picker.
const selection = [];
let submitting = false;
function drawFiles() {
  const count = selection.length;
  $("selection").hidden = $("translate").hidden = !count;
  $("dropzone").hidden = Boolean(count);
  $("translate").disabled = submitting;
  $("selection-count").textContent = count + " 篇";
  $("selected-list").replaceChildren(...selection.map(item => {
    const row = element("li", "entry");
    const info = element("div", "document");
    const name = element("b", "", item.file.name);
    name.title = item.file.name;
    const size = item.file.size / 1048576;
    const caption = item.error || (item.upload ? "正在提交…" :
      (size < 1 ? Math.ceil(size * 1024) + " KB" : size.toFixed(1) + " MB"));
    info.append(name, element("small", item.error ? "error" : "", caption));
    const remove = action("", () => {
      if (item.upload) item.upload.abort();
      selection.splice(selection.indexOf(item), 1);
      drawFiles();
    }, "icon-btn");
    remove.append(icon("x"));
    remove.setAttribute("aria-label", "移除 " + item.file.name);
    row.append(icon("document"), info, remove);
    return row;
  }));
}

function selectFiles(files) {
  const errors = [];
  for (const file of files) {
    if ((!/\.pdf$/i.test(file.name) && file.type !== "application/pdf") || !file.size) {
      errors.push(file.name + " 不是有效的 PDF。");
    } else if (selection.some(item => item.file.name === file.name && item.file.size === file.size &&
        item.file.lastModified === file.lastModified)) {
      errors.push(file.name + " 已在待提交列表中。");
    } else {
      selection.push({ file });
    }
  }
  message("submit-error", errors.join(" "));
  drawFiles();
}

$("dropzone").onclick = $("more-files").onclick = () => $("file").click();
$("file").onchange = () => { selectFiles($("file").files); $("file").value = ""; };
const isFile = event => event.dataTransfer.types.includes("Files");
document.addEventListener("dragover", event => {
  if (!isFile(event)) return;
  event.preventDefault();
  if (view === "home" && !$("settings").open) $("translation-form").classList.add("dragging");
});
document.addEventListener("dragleave", event => {
  if (!event.relatedTarget) $("translation-form").classList.remove("dragging");
});
document.addEventListener("drop", event => {
  if (!isFile(event)) return;
  event.preventDefault();
  $("translation-form").classList.remove("dragging");
  if (view === "home" && !$("settings").open) selectFiles(event.dataTransfer.files);
});

$("translation-form").onsubmit = async event => {
  event.preventDefault();
  await startup;
  if (submitting || !selection.length) return;
  if (needsConfig()) return configure();
  const { mode, base_url, model } = preferences;
  const key = sessionKey;
  const economy = !$("quick-terms").checked;
  submitting = true;
  message("submit-error", "");
  try {
    for (const item of [...selection]) {
      if (!selection.includes(item)) continue;
      item.error = "";
      item.upload = new AbortController();
      drawFiles();
      const form = new FormData();
      form.set("source", "upload");
      form.set("pdf", item.file);
      form.set("mode", mode);
      form.set("economy", String(economy));
      if (mode === "custom") {
        form.set("base_url", base_url);
        form.set("model", model);
        form.set("api_key", key);
      }
      try {
        const job = await request("/api/jobs", {
          method: "POST", headers, body: form, signal: item.upload.signal,
        }, 90000);
        if (selection.includes(item)) selection.splice(selection.indexOf(item), 1);
        records.set(job.id, job);
        render();
        schedule();
      } catch (error) {
        if (item.upload.signal.aborted) toast("已停止提交。若任务已创建，可在翻译记录中取消。");
        else item.error = error.message;
        refresh();
      } finally {
        item.upload = null;
      }
    }
  } finally { submitting = false; drawFiles(); }
};

async function retry(job, button) {
  button.disabled = true;
  try {
    const blob = await request(job.original, {}, 30000, true);
    selectFiles([new File([blob], job.filename, { type: "application/pdf", lastModified: Date.parse(job.createdAt) })]);
    setView("home");
    $("selection").scrollIntoView({ block: "nearest" });
    toast("已取回原文，确认翻译方式后即可重新提交。");
  } catch (error) { toast(error.message); }
  finally { button.disabled = false; }
}

async function cancel(job) {
  if (cancelling.has(job.id)) return;
  cancelling.add(job.id);
  render();
  try {
    const status = await request("/api/jobs/" + job.id + "/cancel", { method: "POST", headers }, 12000);
    merge(status);
    toast(status.state === "cancelled" ? "已取消翻译，原文保留在翻译记录中。" : status.message);
  } catch (error) {
    toast("未能确认取消结果。" + error.message);
  } finally {
    cancelling.delete(job.id);
    render();
    refresh();
  }
}

function entry(job) {
  const row = element("li", "entry");
  row.dataset.state = job.state;
  row.dataset.id = job.id;
  const symbol = element("span", "doc-icon");
  symbol.append(icon("document"));
  const info = element("div", "document");
  const name = element("b", "", job.filename);
  name.title = job.filename;
  const meta = [job.pageCount + " 页", modes[job.mode]];
  if (!running(job)) meta.push(date.format(new Date(job.createdAt)));
  if (job.usage?.total) meta.push(job.usage.total + " Token");
  info.append(name, element("small", "", meta.filter(Boolean).join(" · ")));
  row.append(symbol, info);
  const label = { queued: "排队中", running: "翻译中", done: "已完成", cancelled: "已取消",
    error: "翻译失败", interrupted: "已中断" }[job.state] || "不可用";
  const badge = element("span", "badge", label);
  let button;
  if (running(job)) {
    if (job.state === "running") {
      const progress = element("progress", "");
      progress.max = 100;
      progress.setAttribute("aria-label", job.filename + " 翻译进度");
      info.append(progress, element("small", "stage"));
    }
    button = action(cancelling.has(job.id) ? "取消中…" : "取消翻译", () => cancel(job), "button compact stop");
    button.disabled = cancelling.has(job.id);
  } else if (job.state === "done" && job.translated && job.dual) {
    button = action("查看译文", () => openResult(job));
  } else {
    if (job.state !== "cancelled") info.append(element("small", "error", job.message));
    button = action("重新翻译", () => retry(job, button));
  }
  button.setAttribute("aria-label", button.textContent + " " + job.filename);
  row.append(badge, button);
  return row;
}

function render() {
  const all = [...records.values()].sort((a, b) => b.createdAt.localeCompare(a.createdAt));
  const active = all.filter(running).reverse();
  message("task-count", active.length || "");
  $("home").classList.toggle("has-jobs", all.length > 0);
  if (view === "reader") return;
  const query = $("search").value.toLowerCase().trim();
  const filter = $("filter").value;
  const history = view === "history";
  const visible = history ? all.filter(job => job.filename.toLowerCase().includes(query) &&
    (filter === "all" || filter === job.state || (filter === "active" && running(job)) ||
     (filter === "failed" && ["interrupted", "error"].includes(job.state)))) :
    [...active, ...all.filter(job => !running(job)).slice(0, 3)];
  const list = $(history ? "history-list" : "recent-list");
  // Keep focused controls in place while job progress is updated.
  const focused = list.contains(document.activeElement) && document.activeElement.closest(".entry")?.dataset.id;
  const existing = new Map([...list.children].map(row => [row.dataset.id, row]));
  for (const [index, job] of visible.entries()) {
    let row = existing.get(job.id);
    // Preserve the cancel button between polls, including while the mouse is down.
    const key = JSON.stringify([job.state, job.usage, job.state === "running" ? null : job.message,
      cancelling.has(job.id)]);
    if (!row || row.dataset.key !== key) {
      const node = entry(job);
      node.dataset.key = key;
      if (row) row.replaceWith(node);
      row = node;
    }
    if (job.state === "running") {
      const waiting = job.idleSeconds >= 15 ? " · 已等待 " + job.idleSeconds + " 秒，连续 " +
        job.idleLimitSeconds + " 秒无进度会自动停止" : "";
      row.querySelector("progress").value = job.progress;
      row.querySelector(".badge").textContent = Math.floor(job.progress) + "%";
      row.querySelector(".stage").textContent = job.message + waiting;
    }
    if (list.children[index] !== row) list.insertBefore(row, list.children[index] || null);
    existing.delete(job.id);
    if (job.id === focused) row.querySelector("button").focus({ preventScroll: true });
  }
  for (const row of existing.values()) row.remove();
  $("sample").hidden = !sample || all.length > 0;
  $("recent-title").textContent = active.length ? "翻译队列与最近记录" : all.length ? "最近翻译" : "对照阅读";
  $("see-all").hidden = !all.length;
  message("recent-message", all.length || sample ? "" : "还没有翻译记录");
  message("history-message", visible.length ? "" : all.length ? "没有符合条件的论文" : "还没有翻译记录");
}

// An old poll must never resurrect a cancelled job or roll back progress.
function merge(job) {
  const previous = records.get(job.id);
  if (previous && running(job)) {
    if (!running(previous)) return;
    if (previous.state === "running" && (job.state === "queued" || job.progress < previous.progress)) return;
  }
  records.set(job.id, job);
}

let timer;
let refreshing = false;
let requested = false;
let failures = 0;
function schedule() {
  clearTimeout(timer);
  if (failures || [...records.values()].some(running)) {
    timer = setTimeout(() => refresh(failures > 0), failures ? Math.min(12000, 1000 * 2 ** failures) : 900);
  }
}

async function refresh(full = true) {
  if (refreshing) { requested ||= full; return; }
  refreshing = true;
  clearTimeout(timer);
  try {
    const active = [...records.values()].filter(running);
    if (full || active.length > 4) {
      const entries = await request("/api/history");
      entries.forEach(merge);
    } else {
      const results = await Promise.allSettled(active.map(job => request("/api/jobs/" + job.id)));
      for (const result of results) if (result.status === "fulfilled") merge(result.value);
      if (results.some(result => result.status === "rejected")) throw new Error("更新翻译进度失败。");
    }
    failures = 0;
    message("connection", "");
  } catch (error) {
    failures++;
    message("connection", error.message + " 正在重连，仍可选择文件。");
  } finally {
    refreshing = false;
    render();
    if (requested) { requested = false; refresh(); }
    else schedule();
  }
}

const startup = Promise.allSettled([request("/api/settings"), request("/api/capabilities")]).then(([settings, caps]) => {
  if (settings.status === "fulfilled") preferences = settings.value;
  offline = caps.status === "fulfilled" && caps.value.offlineAvailable;
  showMode();
});
request("/api/sample").then(data => {
  if (data.translated && data.dual) { sample = data; render(); }
}).catch(() => {});
refresh();
