import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { createElement } from "react";
import { act, create } from "react-test-renderer";
import { createServer } from "vite";

let vite;
let AppProvider;
let useApp;
let useApi;

before(async () => {
  vite = await createServer({
    configFile: false,
    appType: "custom",
    server: { middlewareMode: true, hmr: false, watch: null },
  });
  ({ AppProvider, useApp } = await vite.ssrLoadModule("/src/lib/context.tsx"));
  ({ useApi } = await vite.ssrLoadModule("/src/lib/useApi.ts"));
});

after(async () => {
  await vite?.close();
});

function mockBrowser(t) {
  let poll;
  const original = ["window", "document", "localStorage"].map((key) =>
    [key, Object.getOwnPropertyDescriptor(globalThis, key)]
  );
  globalThis.document = Object.assign(new EventTarget(), { hidden: false });
  globalThis.window = { setInterval: (fn) => { poll = fn; return 1; }, clearInterval() {} };
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true, value: { getItem: () => null },
  });
  t.after(() => {
    for (const [key, descriptor] of original) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else delete globalThis[key];
    }
  });
  return () => poll();
}

test("health data refreshes when a polled sync succeeds", async (t) => {
  let tree;
  t.after(async () => { await act(async () => tree?.unmount()); });
  const poll = mockBrowser(t);
  let app;
  let healthReads = 0;
  let displayedValue;
  let serverValue = 1200;
  let sleepSync = "2026-01-01T08:00:00+00:00";
  let jobs = [];
  let releaseInitialStatus;
  const initialStatus = new Promise((resolve) => { releaseInitialStatus = resolve; });
  let firstStatus = true;
  const recentSync = "2026-01-01T08:10:00+00:00";
  t.mock.method(globalThis, "fetch", async (url) => {
    if (url === "/api/sync") {
      jobs = [{ id: "job", data_type: "sleep", status: "pending", finished_at: null }];
      return Response.json({ status: "ok", data: { enqueued: ["job"] } });
    }
    assert.equal(url, "/api/status?include_counts=false");
    if (firstStatus) {
      firstStatus = false;
      await initialStatus;
    }
    return Response.json({
      status: "ok",
      data: {
        account: { configured: true, user_id_masked: "1***2", region: "cn", binding_id: "fixture" },
        types: [
          { data_type: "heart_rate", last_success_at: recentSync },
          { data_type: "sleep", last_success_at: sleepSync },
        ],
        last_synced_at: recentSync, stale: false, interval_minutes: 5,
        queue: { running: 0, pending: 0, failed: 0 },
        jobs,
      },
    });
  });

  function HealthPanel() {
    app = useApp();
    const { data } = useApi(async () => {
      healthReads += 1;
      return { status: "ok", data: serverValue, meta: null };
    }, [app.refreshKey]);
    displayedValue = data;
    return null;
  }

  await act(async () => {
    tree = create(createElement(AppProvider, null, createElement(HealthPanel)));
  });
  assert.equal(displayedValue, 1200);
  serverValue = 1300;
  sleepSync = "2026-01-01T08:02:00+00:00";
  await act(async () => releaseInitialStatus());
  assert.equal(displayedValue, 1300);
  const initialReads = healthReads;

  await act(async () => app.triggerSync({ data_types: ["sleep"] }));
  await act(async () => poll());
  assert.equal(app.status.jobs[0].status, "pending");
  assert.equal(healthReads, initialReads);

  serverValue = 1500;
  sleepSync = "2026-01-01T08:05:00+00:00";
  jobs = [{ id: "job", data_type: "sleep", status: "done", finished_at: sleepSync }];
  await act(async () => poll());
  assert.equal(app.status.last_synced_at, recentSync);
  assert.equal(displayedValue, 1500);
  assert.equal(healthReads, initialReads + 1);

  await act(async () => poll());
  assert.equal(healthReads, initialReads + 1);
});

test("polling sleeps while hidden and stale responses cannot overwrite sync page counts", async (t) => {
  let tree;
  t.after(async () => { await act(async () => tree?.unmount()); });
  let app;
  const poll = mockBrowser(t);
  let resolveLight;
  const light = new Promise((resolve) => { resolveLight = resolve; });
  const urls = [];
  t.mock.method(globalThis, "fetch", async (url) => {
    urls.push(url);
    if (urls.length === 1) await light;
    return Response.json({ status: "ok", data: {
      account: { configured: true, binding_id: "fixture" },
      types: [{ data_type: "sleep", rows: url === "/api/status" ? 42 : null }], jobs: [],
    } });
  });
  function Panel() { app = useApp(); return null; }
  const render = (includeCounts) => createElement(AppProvider, { includeCounts }, createElement(Panel));
  await act(async () => { tree = create(render(false)); });
  await act(async () => poll());
  assert.deepEqual(urls, ["/api/status?include_counts=false"]);
  await act(async () => tree.update(render(true)));
  assert.equal(app.status.types[0].rows, 42);
  await act(async () => resolveLight());
  assert.equal(app.status.types[0].rows, 42);
  document.hidden = true;
  await act(async () => poll());
  assert.equal(urls.length, 2);
  document.hidden = false;
  await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
  assert.deepEqual(urls, ["/api/status?include_counts=false", "/api/status", "/api/status"]);
});
