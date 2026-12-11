const { app, BrowserWindow, Menu, dialog, ipcMain, shell } = require("electron");
const { existsSync, mkdirSync } = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { Services } = require("./services.cjs");

const root = path.join(process.env.LOCALAPPDATA || app.getPath("appData"), "MiHealthPro");
const dataDir = path.join(root, "data");
const profile = path.join(root, "profile");
const startupFile = path.join(__dirname, "startup", "index.html");
const startupUrl = pathToFileURL(startupFile).href;
const executable = app.isPackaged
  ? path.join(process.resourcesPath, "backend", "mihp-backend.exe")
  : path.join(__dirname, "..", ".run", "desktop-build", "frozen", "mihp-backend", "mihp-backend.exe");
const frontend = app.isPackaged
  ? path.join(process.resourcesPath, "web")
  : path.join(__dirname, "..", "frontend", "dist");
const services = new Services(executable, dataDir, frontend);

mkdirSync(profile, { recursive: true });
app.setPath("userData", profile);
app.setAppUserModelId("com.mihealthpro.desktop");

let window;
let operation;
let closing = false;
let quitAllowed = false;
let startupState = { title: "正在启动 Mi Health Pro", detail: "正在准备本地 API 和同步服务。", retry: false };

async function showStartup(title, detail, retry = false) {
  startupState = { title, detail, retry };
  if (window.webContents.getURL() !== startupUrl) await window.loadFile(startupFile);
  else window.webContents.send("startup-state-changed", startupState);
}

function runOperation(action) {
  if (closing || operation) return;
  operation = Promise.resolve().then(action).catch(async (error) => {
    await services.stop();
    if (!closing) await showStartup("Mi Health Pro 启动失败", error.message, true);
  }).finally(() => { operation = null; });
}

function handleServiceExit(error) {
  const failedRun = services.current;
  void Promise.resolve(operation).then(() => {
    if (services.current === failedRun) runOperation(() => { throw error; });
  });
}

async function startServices() {
  if (closing) return;
  await showStartup("正在启动 Mi Health Pro", "正在准备本地 API 和同步服务。");
  if (closing) return;
  const origin = await services.start(handleServiceExit);
  if (!closing) await window.loadURL(`${origin}/`);
}

async function importData() {
  const { canceled, filePaths } = await dialog.showOpenDialog(window, {
    title: "选择包含 mihp.db 和 master.key 的目录",
    properties: ["openDirectory"],
  });
  if (canceled || closing) return;
  const { response } = await dialog.showMessageBox(window, {
    type: "warning", title: "导入旧数据", message: "用选中的数据库和主密钥替换桌面版数据？",
    detail: "桌面版当前数据会备份，旧目录会保留。请先停止使用旧目录的 API 和同步 worker。",
    buttons: ["取消", "导入并重启"], defaultId: 0, cancelId: 0, noLink: true,
  });
  if (response !== 1 || closing) return;
  await showStartup("正在导入旧数据", "正在读取 SQLite 快照并核对主密钥。");
  await services.stop();
  if (closing) return;

  let result;
  try {
    const backup = await services.importDirectory(filePaths[0]);
    result = {
      type: "info", message: "导入完成",
      detail: backup ? `桌面版原数据已备份到\n${backup}` : "已载入旧数据库和主密钥。",
    };
  } catch (error) {
    result = { type: "error", message: "导入失败", detail: error.message };
  }
  await startServices();
  if (!closing) await dialog.showMessageBox(window, result);
}

function requiredStartupFrame(event) {
  if (event.sender !== window.webContents || event.senderFrame?.url !== startupUrl) {
    throw new Error("Desktop startup page required");
  }
}

function setupWindow() {
  window = new BrowserWindow({
    title: "Mi Health Pro", width: 1200, height: 840, minWidth: 420, minHeight: 500,
    backgroundColor: "#f5f5f7", show: false,
    webPreferences: {
      preload: path.join(__dirname, "startup", "preload.cjs"),
      nodeIntegration: false, contextIsolation: true, sandbox: true,
    },
  });

  const session = window.webContents.session;
  session.setPermissionRequestHandler((_contents, _permission, callback) => callback(false));
  session.setPermissionCheckHandler(() => false);
  session.webRequest.onBeforeSendHeaders({ urls: ["http://127.0.0.1/*"] }, (details, callback) => {
    const run = services.current;
    if (run?.origin && new URL(details.url).origin === run.origin) {
      details.requestHeaders["X-MIHP-Desktop"] = run.token;
    }
    callback({ requestHeaders: details.requestHeaders });
  });
  window.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  window.webContents.on("will-navigate", (event, url) => {
    const origin = services.current?.origin;
    if (!origin || new URL(url).origin !== origin) event.preventDefault();
  });
  window.webContents.on("will-redirect", (event, url) => {
    if (new URL(url).origin !== services.current?.origin) event.preventDefault();
  });
  window.once("ready-to-show", () => window.show());
  window.on("close", (event) => {
    if (quitAllowed) return;
    event.preventDefault();
    if (!closing) app.quit();
  });

  ipcMain.handle("startup-state", (event) => {
    requiredStartupFrame(event);
    return startupState;
  });
  ipcMain.handle("retry-startup", (event) => {
    requiredStartupFrame(event);
    if (startupState.retry) runOperation(startServices);
  });

  Menu.setApplicationMenu(Menu.buildFromTemplate([
    { label: "应用", submenu: [
      { label: "导入旧数据…", click: () => runOperation(importData) },
      { label: "打开数据目录", click: async () => {
        const error = await shell.openPath(existsSync(dataDir) ? dataDir : root);
        if (error) dialog.showErrorBox("无法打开数据目录", error);
      } },
      { type: "separator" },
      { label: "退出 Mi Health Pro", accelerator: "Alt+F4", click: () => app.quit() },
    ] },
    { label: "编辑", submenu: [
      { label: "剪切", role: "cut" }, { label: "复制", role: "copy" },
      { label: "粘贴", role: "paste" }, { label: "全选", role: "selectAll" },
    ] },
  ]));
  runOperation(startServices);
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (!window || closing) return;
    if (window.isMinimized()) window.restore();
    window.focus();
  });
  app.on("before-quit", (event) => {
    if (quitAllowed) return;
    event.preventDefault();
    if (closing) return;
    closing = true;
    void Promise.allSettled([services.stop(), operation]).then(() => {
      quitAllowed = true;
      app.quit();
    });
  });
  app.whenReady().then(setupWindow);
}
