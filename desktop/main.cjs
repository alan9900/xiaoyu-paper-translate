const { app, BrowserWindow, dialog, Menu, screen, session, shell } = require("electron");
const { spawn } = require("node:child_process");
const { randomBytes } = require("node:crypto");
const fs = require("node:fs");
const fsp = require("node:fs/promises");
const path = require("node:path");
const readline = require("node:readline");

const NAME = "小雨论文翻译";
const profile = path.resolve(process.env.XIAOYU_PROFILE_DIR || path.join(
  process.env.LOCALAPPDATA || app.getPath("appData"), "XiaoyuPaperTranslate"
));
const workbench = app.isPackaged ? path.join(process.resourcesPath, "workbench") : path.resolve(__dirname, "..");
const runtime = app.isPackaged ? path.join(process.resourcesPath, "python", "python.exe") :
  path.join(workbench, ".venv", "Scripts", "python.exe");
const icon = path.join(workbench, "web", "xiaoyu.png");
const sessionToken = randomBytes(32).toString("hex");
const sessionHeader = "X-Xiaoyu-Session";
let window;
let backend;
let closing = false;

app.setName(NAME);
app.setAppUserModelId("com.xiaoyu.papertranslate");
const chromiumData = path.join(profile, "app");
fs.mkdirSync(chromiumData, { recursive: true });
app.setPath("userData", chromiumData);

async function seedEngineFiles() {
  if (!app.isPackaged) return null;

  const engineHome = path.join(profile, "engine");
  const cache = path.join(engineHome, ".cache", "babeldoc");
  const bundled = path.join(process.resourcesPath, "engine-assets");
  const marker = path.join(cache, ".xiaoyu-assets-version");
  const bundledVersion = await fsp.readFile(path.join(bundled, "asset-version.txt"), "utf8");
  const installedVersion = await fsp.readFile(marker, "utf8").catch(() => "");
  if (bundledVersion !== installedVersion) {
    await fsp.mkdir(cache, { recursive: true });
    for (const directory of ["fonts", "models", "tiktoken", "cmap"]) {
      await fsp.cp(path.join(bundled, directory), path.join(cache, directory), { recursive: true });
    }
    await fsp.writeFile(marker, bundledVersion, "utf8");
  }
  return engineHome;
}

async function startBackend() {
  const engineHome = await seedEngineFiles();
  const env = { ...process.env, XIAOYU_DATA_DIR: path.join(profile, "data"), XIAOYU_SESSION_TOKEN: sessionToken };
  if (engineHome) env.USERPROFILE = engineHome;
  delete env.PYTHONPATH;
  delete env.PYTHONHOME;

  backend = spawn(runtime, ["-B", "-s", "-X", "utf8", "-u", path.join(workbench, "desktop_backend.py")], {
    cwd: workbench,
    env,
    windowsHide: true,
    stdio: ["pipe", "pipe", "ignore"],
  });
  backend.stdin.on("error", () => {});
  const lines = readline.createInterface({ input: backend.stdout });
  const origin = await new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error("本地翻译服务启动超时。")), 30000);
    backend.once("error", () => {
      clearTimeout(timeout);
      reject(new Error("无法打开内置翻译引擎。"));
    });
    backend.once("exit", () => {
      clearTimeout(timeout);
      reject(new Error("本地翻译服务已退出。"));
    });
    lines.on("line", (line) => {
      const match = /^XIAOYU_PORT=(\d+)$/.exec(line);
      if (match) {
        clearTimeout(timeout);
        resolve(`http://127.0.0.1:${match[1]}`);
      }
    });
  });

  for (let attempt = 0; attempt < 60; attempt += 1) {
    try {
      const result = await fetch(`${origin}/`, {
        headers: { [sessionHeader]: sessionToken },
        signal: AbortSignal.timeout(500),
      });
      if (result.ok) return origin;
    } catch {
      // The socket is allocated before the Python application starts accepting requests.
    }
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  throw new Error("无法连接本地翻译服务。");
}

function openExternal(url) {
  const protocol = new URL(url).protocol;
  if (protocol === "https:" || protocol === "http:") void shell.openExternal(url);
}

async function showWorkbench() {
  const origin = await startBackend();
  const readerSession = session.fromPartition("xiaoyu-workbench");
  readerSession.webRequest.onBeforeSendHeaders({ urls: [`${origin}/*`] }, (details, callback) => {
    callback({ requestHeaders: { ...details.requestHeaders, [sessionHeader]: sessionToken } });
  });
  readerSession.setPermissionRequestHandler((_contents, _permission, callback) => callback(false));
  readerSession.on("will-download", (_event, item) => {
    item.setSaveDialogOptions({
      title: "保存双语 PDF",
      buttonLabel: "保存",
      filters: [{ name: "PDF 文档", extensions: ["pdf"] }],
    });
  });

  const available = screen.getPrimaryDisplay().workAreaSize;
  window = new BrowserWindow({
    title: NAME,
    icon,
    width: Math.min(1480, available.width),
    height: Math.min(960, available.height),
    minWidth: Math.min(920, available.width),
    minHeight: Math.min(620, available.height),
    backgroundColor: "#f6f9fe",
    show: false,
    webPreferences: { session: readerSession, sandbox: true, contextIsolation: true, nodeIntegration: false },
  });
  window.webContents.setWindowOpenHandler(({ url }) => {
    openExternal(url);
    return { action: "deny" };
  });
  window.webContents.on("will-navigate", (event, url) => {
    if (new URL(url).origin === origin) return;
    event.preventDefault();
    openExternal(url);
  });
  window.once("ready-to-show", () => window.show());
  backend.once("exit", () => {
    if (closing) return;
    dialog.showErrorBox(NAME, "本地翻译服务已退出。请重新打开软件。");
    app.quit();
  });
  await window.loadURL(origin);
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (!window || window.isDestroyed()) return;
    if (window.isMinimized()) window.restore();
    window.focus();
  });
  app.whenReady().then(() => {
    Menu.setApplicationMenu(null);
    return showWorkbench();
  }).catch(() => {
    dialog.showErrorBox(NAME, "无法启动本地翻译服务。请重新安装后再试。");
    app.quit();
  });
}

app.on("window-all-closed", () => app.quit());
app.on("before-quit", (event) => {
  if (closing || !backend || backend.exitCode !== null || backend.signalCode !== null) return;
  event.preventDefault();
  closing = true;
  backend.stdin.end();
  const timer = setTimeout(() => {
    backend.kill();
    app.exit(0);
  }, 10000);
  backend.once("exit", () => {
    clearTimeout(timer);
    app.exit(0);
  });
});
