function createBridge(host) {
  const channel = host.chrome?.webview ?? host.webkit?.messageHandlers?.linux;
  if (!channel) throw new Error("Treex desktop bridge unavailable");
  // A reply to the page before a reload must not match a new request.
  let next = Date.now();
  const pending = new Map();
  host.treexReply = (id, reply) => {
    pending.get(id)?.(reply);
    pending.delete(id);
  };
  return {
    postMessage(request) {
      return new Promise((resolve, reject) => {
        const id = ++next;
        pending.set(id, resolve);
        try {
          channel.postMessage(JSON.stringify({ id, request }));
        } catch (error) {
          pending.delete(id);
          reject(error);
        }
      });
    },
  };
}

export function createClient(getMeta, host = globalThis) {
  const desktop = host.webkit?.messageHandlers?.treex ?? createBridge(host);
  const nativeMac = host.location.protocol === "treex:";

  async function api(path, params, method = "GET", body) {
    const query = params ? "?" + new URLSearchParams(params) : "";
    const meta = getMeta();
    const generation = meta && !["meta", "scan", "scan/status"].includes(path) ? String(meta.scanned_at) : null;
    const target = "/api/" + path + query;
    const { status, payload } = await desktop.postMessage({ method, target, generation, ...body });
    if (status >= 400) {
      throw Object.assign(new Error(payload.error?.message), { code: payload.error?.code });
    }
    return payload;
  }

  function pathFor(node) {
    return api("path", node.path_bytes ? { at_raw: node.path_bytes } : { at: node.path });
  }

  async function copyText(text) {
    if (nativeMac || host.location.protocol === "treex-linux:") {
      const response = await desktop.postMessage({ method: "PUT", target: "/clipboard", text });
      if (response.status !== 200) throw new Error("Clipboard unavailable");
    } else {
      await host.navigator.clipboard.writeText(text);
    }
  }

  return { desktop, nativeMac, api, pathFor, copyText };
}
