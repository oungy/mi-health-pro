const { spawn } = require("node:child_process");
const { randomBytes } = require("node:crypto");
const { createInterface } = require("node:readline");
const { setTimeout: delay } = require("node:timers/promises");

function startProcess(executable, dataDir, mode, args, eventName, token) {
  const env = Object.fromEntries(
    Object.entries(process.env).filter(([key]) => !/^(MIHP_|PYTHON)/i.test(key)),
  );
  if (token) env.MIHP_DESKTOP_TOKEN = token;
  const processHandle = spawn(executable, [mode, "--data-dir", dataDir, ...args], {
    env, windowsHide: true, stdio: ["pipe", "pipe", "pipe"],
  });
  processHandle.stdin.on("error", () => {});
  let diagnostics = "";
  let spawnError;
  let reportedError;
  let exited = false;
  processHandle.stderr.setEncoding("utf8").on("data", (chunk) => {
    diagnostics = (diagnostics + chunk).slice(-2400);
  });
  processHandle.once("error", (error) => { spawnError = error.message; });

  const finished = new Promise((resolve) => {
    processHandle.once("close", (code, signal) => {
      exited = true;
      const summary = reportedError || spawnError || diagnostics.trim() || `退出状态 ${code ?? signal}`;
      resolve({ code, message: `${mode}：${summary}` });
    });
  });
  const output = createInterface({ input: processHandle.stdout });
  const ready = new Promise((resolve, reject) => {
    output.on("line", (line) => {
      let message;
      try { message = JSON.parse(line); } catch { return; }
      if (message.event === "error") reportedError = message.message;
      if (message.event === eventName) resolve(message);
    });
    void finished.then(({ message }) => reject(new Error(message)));
  });

  return {
    ready,
    finished,
    get exited() { return exited; },
    async stop() {
      if (exited) return;
      processHandle.stdin.end();
      await Promise.race([finished, delay(5000, null, { ref: false })]);
      if (!exited) processHandle.kill();
      await finished;
    },
  };
}

function withTimeout(promise, message) {
  return Promise.race([
    promise,
    delay(30000, null, { ref: false }).then(() => { throw new Error(message); }),
  ]);
}

async function waitForHttp(origin, token, api) {
  const deadline = Date.now() + 15000;
  while (Date.now() < deadline) {
    if (api.exited) throw new Error((await api.finished).message);
    try {
      const response = await fetch(`${origin}/api/health`, {
        headers: { "X-MIHP-Desktop": token }, signal: AbortSignal.timeout(800),
      });
      if (response.ok && (await response.json()).status === "ok") return;
    } catch {
      // Binding the socket precedes FastAPI's lifespan startup.
    }
    await delay(180);
  }
  throw new Error("本地 API 未在预期时间内就绪。");
}

class Services {
  constructor(executable, dataDir, frontend) {
    this.executable = executable;
    this.dataDir = dataDir;
    this.frontend = frontend;
    this.current = null;
  }

  async start(onExit) {
    const token = randomBytes(32).toString("hex");
    const run = { token, origin: null, ready: false, api: null, worker: null };
    this.current = run;
    const launch = (mode, options, event, secret) => {
      const child = startProcess(this.executable, this.dataDir, mode, options, event, secret);
      void child.finished.then(({ message }) => {
        if (this.current === run && run.ready) onExit(new Error(message));
      });
      return child;
    };

    try {
      run.api = launch("api", ["--frontend-dist", this.frontend], "api-bound", token);
      const { port } = await withTimeout(run.api.ready, "本地 API 绑定端口超时。");
      if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error("本地 API 返回了无效端口。");
      const origin = `http://127.0.0.1:${port}`;
      await waitForHttp(origin, token, run.api);
      if (this.current !== run) throw new Error("启动已取消。");
      run.worker = launch("worker", [], "worker-ready");
      await withTimeout(run.worker.ready, "同步 worker 初始化超时。");
      if (this.current !== run) throw new Error("启动已取消。");
      if (run.api.exited) throw new Error((await run.api.finished).message);
      if (run.worker.exited) throw new Error((await run.worker.finished).message);
      run.origin = origin;
      run.ready = true;
      return origin;
    } catch (error) {
      await this.stop();
      throw error;
    }
  }

  async stop() {
    const run = this.current;
    this.current = null;
    if (run) await Promise.all([run.api?.stop(), run.worker?.stop()]);
  }

  async importDirectory(source) {
    const child = startProcess(this.executable, this.dataDir, "import", ["--source", source], "imported");
    const message = await child.ready;
    const result = await child.finished;
    if (result.code !== 0) throw new Error(result.message);
    return message.backup;
  }
}

module.exports = { Services };
