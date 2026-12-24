const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");
const web = path.resolve(__dirname, "../web");
const assets = require("../web/manifest.json");
const url = "https://treex.invalid/";

// Intercept every request inside Playwright. No socket or loopback server is used.
function viewerRoutes(child) {
  const pending = [];
  let stopped = false;
  readline.createInterface({ input: child.stdout }).on("line", line => pending.shift().resolve(JSON.parse(line)));
  function stop(error) {
    stopped = true;
    for (const request of pending.splice(0)) request.reject(error);
  }
  child.on("exit", () => stop(new Error("Backend exited")));
  child.on("error", stop);
  child.stdin.on("error", stop);
  return async page => {
    await page.route("**/*", async route => {
      const request = route.request();
      const target = new URL(request.url());
      if (target.origin !== new URL(url).origin) return route.abort();
      const asset = assets[target.pathname];
      if (asset && !asset.macOnly) {
        return route.fulfill({ body: fs.readFileSync(path.join(web, asset.file)), contentType: asset.mime });
      }
      if (stopped) return route.abort();
      const reply = await new Promise((resolve, reject) => {
        pending.push({ resolve, reject });
        child.stdin.write(JSON.stringify({
          method: request.method(), target: target.pathname + target.search,
          generation: request.headers()["x-treex-index"],
          preferences: request.postData() ? request.postDataJSON() : undefined,
        }) + "\n");
      });
      return route.fulfill({ status: reply.status, json: reply.payload });
    });
    await page.addInitScript(() => {
      window.webkit = { messageHandlers: { treex: {
        async postMessage({ target, method, generation, preferences }) {
          const response = await fetch(target, { method, body: JSON.stringify(preferences),
            headers: generation ? { "X-Treex-Index": generation } : {} });
          return { status: response.status, payload: await response.json() };
        },
      } } };
    });
  };
}
module.exports = { viewerRoutes, url };
