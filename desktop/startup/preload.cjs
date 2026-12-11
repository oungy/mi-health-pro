const { contextBridge, ipcRenderer } = require("electron");

if (location.protocol === "file:") {
  contextBridge.exposeInMainWorld("desktopStartup", {
    state: () => ipcRenderer.invoke("startup-state"),
    retry: () => ipcRenderer.invoke("retry-startup"),
    onState: (callback) => ipcRenderer.on("startup-state-changed", (_event, state) => callback(state)),
  });
} else if (location.protocol === "http:" && location.hostname === "127.0.0.1") {
  contextBridge.exposeInMainWorld("mihpDesktop", true);
}
