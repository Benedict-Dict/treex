import test from "node:test";
import assert from "node:assert/strict";
import { createClient } from "../web/services/client.js";

for (const platform of ["windows", "linux"]) {
  test(platform + " matches replies by ID and preserves the index generation", async () => {
    const packets = [];
    const channel = { postMessage: value => packets.push(JSON.parse(value)) };
    const host = { location: { protocol: platform === "linux" ? "treex-linux:" : "https:" },
      document: { documentElement: { dataset: {} } } };
    if (platform === "windows") host.chrome = { webview: channel };
    else host.webkit = { messageHandlers: { linux: channel } };
    const client = createClient(() => ({ scanned_at: 41 }), host);
    assert.equal(client.nativeMac, false);
    const first = client.api("meta");
    const second = client.api("search", { q: "a b" });
    assert.equal(packets[0].request.generation, null);
    assert.equal(packets[1].request.generation, "41");
    assert.equal(packets[1].request.target, "/api/search?q=a+b");
    host.treexReply(packets[1].id, { status: 409, payload: { error: { code: "index_changed" } } });
    host.treexReply(packets[0].id, { status: 200, payload: "meta" });
    await assert.rejects(second, { code: "index_changed" });
    assert.equal(await first, "meta");
  });
}
