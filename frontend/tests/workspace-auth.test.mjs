import assert from "node:assert/strict";
import test from "node:test";
import { createServer } from "vite";

test("default workspace request includes the current authorization token", async (t) => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false } });
  t.after(() => vite.close());
  const { fetchDefaultWorkspace } = await vite.ssrLoadModule("/src/workspaceShared.ts");
  const fetchMock = t.mock.method(globalThis, "fetch", async (_url, options) => ({
    ok: options.headers.Authorization === "Bearer session",
    json: async () => ({ collection_id: "demo" }),
  }));
  assert.deepEqual(await fetchDefaultWorkspace("Bearer session"), { collection_id: "demo" });
  assert.ok(fetchMock.mock.calls[0].arguments[0].endsWith("/workspace"));
  assert.equal(await fetchDefaultWorkspace("Bearer expired"), null);
});
