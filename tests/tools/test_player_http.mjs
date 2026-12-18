/** P03 isolated worker and local HTTP. Run from any directory with Node. */
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { startPlayer } from "../../tools/serve_player.mjs";

const server = await startPlayer({port: 0, database: ":memory:"});
const url = "http://127.0.0.1:" + server.address().port;
const message = (operation, payload) => ({version: "player-platform/1", operation, requestId: crypto.randomUUID(), ...payload});
const send = (value, headers = {}) => fetch(url + "/api/player", {
  method: "POST", headers: {"content-type": "application/json", ...headers},
  body: typeof value === "string" ? value : JSON.stringify(value, null, 2),
});
async function post(request) {
  const reply = await send(request);
  assert.equal(reply.status, 200);
  const result = await reply.json();
  for (const key of ["operation", "version", "requestId"]) assert.equal(result[key], request[key]);
  return result;
}

try {
  const raw = await readFile(new URL("../../reports/codex/initial-demo/lg1/exports/G06.json", import.meta.url));
  const create = () => message("create", {packageBase64: raw.toString("base64")});
  const same = await Promise.all([post(create()), post(create())]);
  for (const reply of same) {
    assert.equal(reply.ok, true, JSON.stringify(reply.error));
    assert.deepEqual(Object.keys(reply.screen).sort(), ["handoffId", "progress", "seatLabel"]);
    assert.equal(reply.phase, "handoff");
    assert.equal("view" in reply, false);
    assert.notEqual(reply.takeToken, reply.recoveryToken);
  }
  const [match, other] = same;
  assert.notEqual(match.game.matchId, other.game.matchId);
  assert.equal(match.game.packageDigest, other.game.packageDigest);
  const handoff = token => message("handoff", {...match.game, recoveryToken: token});
  for (const token of [other.recoveryToken, match.takeToken, "sandbox-handle"]) {
    const reply = await post(handoff(token));
    assert.equal(reply.ok, false);
    assert.equal("screen" in reply, false);
  }
  const bad = await post(message("create", {packageBase64:"not-base64"}));
  assert.equal(bad.error.code, "INVALID_FILE");
  const broken = await post(message("create", {packageBase64:Buffer.from("{").toString("base64")}));
  assert.equal(broken.ok, false);
  for (const request of ["{", "null", {...create(), actor: "A"}, {...create(),version:"local-player/1"},
                          {operation:"take", playHandle:"debug-handle"}]) {
    assert.equal((await send(request)).status, 400);
  }
  assert.equal((await send(create(), {origin:"http://127.0.0.1:1"})).status, 403);
  assert.equal((await send(create(), {"content-type":"text/plain"})).status, 415);
  for (const route of ["/editor", "/local-player.html", "/api/local-player", "/api/debug", "/sandbox", "/tools/player_worker.py"]) {
    assert.equal((await fetch(url + route)).status, 404);
    assert.equal((await fetch(url + route, {method:"POST"})).status, 404);
  }
  const restored = await post(handoff(match.recoveryToken));
  assert.deepEqual(restored.screen, match.screen);
  assert.equal("takeToken" in restored || "view" in restored, false);
  console.log("PASS concurrent create, neutral recovery, errors, editor/debug separation");
} finally {
  server.close();
}
