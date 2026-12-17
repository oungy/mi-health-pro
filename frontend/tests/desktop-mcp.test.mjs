import assert from "node:assert/strict";
import { createServer as createHttpServer } from "node:http";
import { after, before, test } from "node:test";
import { createServer } from "vite";

let vite;
let clientConfig;
const url = "http://127.0.0.1:19772/mcp";

before(async () => {
  vite = await createServer({
    configFile: false,
    appType: "custom",
    server: { middlewareMode: true, hmr: { server: createHttpServer() }, watch: null },
  });
  ({ clientConfig } = await vite.ssrLoadModule("/src/components/DesktopMcp.tsx"));
});

after(async () => {
  await vite?.close();
});

test("Codex and Claude Code templates use the configured port without embedding the key", () => {
  const codex = clientConfig("codex", url, "test-secret");
  assert.ok(codex.includes(url));
  assert.ok(codex.includes('bearer_token_env_var = "MIHP_API_KEY"'));
  assert.ok(!codex.includes("test-secret"));
  const claude = JSON.parse(clientConfig("claude", url, "test-secret"));
  assert.deepEqual(claude.mcpServers["mi-health-pro"], {
    type: "http", url, headers: { "X-API-Key": "${MIHP_API_KEY}" },
  });
});

test("generic JSON contains the key only when explicitly supplied for one-time copying", () => {
  const json = JSON.parse(clientConfig("json", url, "test-secret"));
  assert.equal(json.mcpServers["mi-health-pro"].headers["X-API-Key"], "test-secret");
  assert.ok(!clientConfig("json", url).includes("test-secret"));
});
