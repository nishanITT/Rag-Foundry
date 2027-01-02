import assert from "node:assert/strict";
import { readdir, readFile } from "node:fs/promises";
import { createServer as httpServer } from "node:http";
import test from "node:test";
import { createServer } from "vite";

test("Vite forwards every UI API prefix with query and authorization intact", async (t) => {
  const backend = httpServer((req, res) => {
    res.end(JSON.stringify([req.url, req.headers.authorization]));
  });
  await new Promise((resolve) => backend.listen(0, "127.0.0.1", resolve));
  t.after(() => backend.close());
  process.env.VITE_API_PROXY_TARGET = "http://127.0.0.1:" + backend.address().port;
  t.after(() => { delete process.env.VITE_API_PROXY_TARGET; });
  const vite = await createServer({
    server: { host: "127.0.0.1", port: 0, hmr: false },
    optimizeDeps: { noDiscovery: true },
  });
  t.after(() => vite.close());
  await vite.listen();
  const routes = new Set(["workspace", "workspaces", "providers", "admin", "auth",
    "collections", "evaluation", "retrieval", "health"]);
  for (const file of await readdir("src", { recursive: true })) {
    if (!file.endsWith(".tsx") && !file.endsWith(".ts")) continue;
    const source = await readFile("src/" + file, "utf8");
    for (const part of source.split("${API}/").slice(1)) {
      routes.add(part.split("/")[0].split("`")[0].split("?")[0]);
    }
  }
  for (const route of routes) {
    const path = "/" + route + "?check=1";
    const response = await fetch("http://127.0.0.1:" + vite.httpServer.address().port + path,
      { headers: { authorization: "Bearer test" } });
    assert.equal(await response.text(), JSON.stringify([path, "Bearer test"]), path);
  }
});


test("rendered workspace controls respect roles and upload scopes", async (t) => {
  const { createElement } = await import("react");
  const { renderToStaticMarkup } = await import("react-dom/server");
  const vite = await createServer({ server: { middlewareMode: true, hmr: false } });
  t.after(() => vite.close());
  const overview = (await vite.ssrLoadModule("/src/Overview.tsx")).default;
  const ingestion = (await vite.ssrLoadModule("/src/Ingestion.tsx")).default;
  const common = { collection: "demo", token: "test" };
  for (const role of ["Platform Manager", "End User", "Admin"]) {
    const html = renderToStaticMarkup(createElement(overview, { ...common, role, roles: [role] }));
    assert.equal(html.includes("View ingestion"), role === "Admin", role);
  }
  for (const dataScopes of [["shared"], ["confidential"], ["shared", "confidential"]]) {
    const html = renderToStaticMarkup(createElement(ingestion, {
      ...common, canUpload: true, dataScopes,
    }));
    assert.match(html, /Loading providers/);
    assert.equal(html.includes("Gemini"), false);
    assert.equal(html.includes("Confidential"), dataScopes.includes("confidential"));
    assert.equal(html.includes("Shared"), dataScopes.includes("shared"));
    assert.equal(html.split('name="ingestion-scope"').length - 1, dataScopes.length);
  }
});
