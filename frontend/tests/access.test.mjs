import assert from "node:assert/strict";
import test from "node:test";

import { canRoleOpen } from "../src/access.js";

test("ingestion is available only to Admin", () => {
  assert.equal(canRoleOpen("Admin", "Ingestion"), true);
  assert.equal(canRoleOpen("Platform Manager", "Ingestion"), false);
  assert.equal(canRoleOpen("End User", "Ingestion"), false);
});

test("role access preserves configuration and retrieval routes", () => {
  assert.equal(canRoleOpen("Platform Manager", "Configuration"), true);
  assert.equal(canRoleOpen("Platform Manager", "Retrieval"), true);
  assert.equal(canRoleOpen("End User", "Retrieval"), true);
  assert.equal(canRoleOpen("Admin", "Configuration"), false);
});
