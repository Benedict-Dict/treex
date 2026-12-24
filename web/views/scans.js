export function createScans({ api, t, formatCount, getMeta, notify, updateLinks, onIndex, onSnapshot }) {
  const $ = id => document.getElementById(id);
  const inspector = $("inspector-body");
  let scan = null;
  let refreshing = false;
  let dismissTimer;
  let cancelRequest;
  let stage;
  $("cancel-scan").onclick = async () => {
    if (!refreshing || !scan?.job || scan.cancelling || scan.publishing || cancelRequest) return;
    const job = scan.job;
    cancelRequest = job;
    renderScan();
    try {
      const result = await api("scan/cancel", { job }, "POST");
      if (scan?.job === job && scan.state === "running") scan = result;
    } catch (error) {
      if (scan?.job === job && scan.state === "running") notify(error.code || "cancelFailed");
    } finally {
      if (cancelRequest === job) cancelRequest = null;
      renderScan();
    }
  };

  $("dismiss-status").onclick = () => {
    scan = null;
    renderScan();
  };

  function renderScan() {
    const meta = getMeta();
    clearTimeout(dismissTimer);
    const button = $("refresh");
    button.disabled = refreshing;
    button.querySelector("span").textContent = t(refreshing && !scan?.retry_name && !scan?.snapshot
      ? "refreshing" : meta ? "refresh" : "firstScan");
    $("first-scan").disabled = refreshing;
    $("first-scan").textContent = t(refreshing ? "refreshing" : "firstScan");
    $("dismiss-status").hidden = refreshing;
    $("cancel-scan").hidden = !refreshing || !scan?.job || scan.state !== "running" || !!scan.publishing;
    $("cancel-scan").disabled = !!cancelRequest || !!scan?.cancelling;
    const retry = inspector.querySelector(".inspector-retry");
    if (retry) retry.disabled = refreshing;
    const status = $("scan-status");
    status.hidden = !scan;
    if (!scan) {
      stage = null;
      return;
    }
    status.dataset.state = ["retry_denied", "retry_errors", "retry_skipped"].includes(scan.message) ? "failed" : scan.state;
    $("scan-progress").hidden = scan.state !== "running";
    let text;
    switch (scan.state) {
      case "running":
        text = scan.publishing ? t("publishing") :
          scan.cancelling || cancelRequest ? t("cancelling") :
          scan.snapshot ? t("snapshotBusy", { count: formatCount(scan.progress?.visited || 0) }) :
          scan.retry_name ? t("retryRunning", { name: scan.retry_name }) :
          scan.progress?.phase === "comparison" ? t("comparingScans") :
          scan.progress ? t("refreshingCount", { count: formatCount(scan.progress.visited) }) : t("refreshing");
        break;
      case "cancelled":
        text = t(scan.snapshot ? "snapshotCancelled" : "cancelled");
        break;
      case "succeeded":
        text = scan.message ? t(scan.message, { name: scan.retry_name }) :
          meta?.error_count ? t("refreshedErrors", { count: formatCount(meta.error_count) }) : t("refreshed");
        break;
      default:
        text = t(scan.message || "refreshingError");
        if (scan.error) text += " · " + scan.error;
        break;
    }
    if (["succeeded", "cancelled"].includes(status.dataset.state)) {
      dismissTimer = setTimeout(() => $("dismiss-status").click(), 4000);
    }
    $("scan-message").textContent = text;
    // The counter changes several times a second, so only a new stage is read aloud.
    const reached = [scan.job, scan.state, scan.message, scan.publishing, scan.cancelling || !!cancelRequest,
      scan.progress?.phase === "comparison"].map(value => value || "").join();
    if (reached !== stage) $("scan-announcement").textContent = text;
    stage = reached;
    status.title = scan.state === "running" ? scan.progress?.current_dir || "" : "";
    updateLinks();
  }

  async function run({ running = null, retry = null, snapshot = null } = {}) {
    if (refreshing) return notify("scan_running");
    refreshing = true;
    cancelRequest = null;
    notify();
    scan = running || { state: "running", snapshot: !!snapshot, retry_name: retry?.name };
    renderScan();
    try {
      if (!running) {
        try {
          running = snapshot ? await api("snapshots/create", snapshot, "POST")
            : await (retry ? api("scan/retry", { id: retry.id }, "POST") : api("scan", null, "POST"));
        } catch (error) {
          if (error.code !== "scan_running") throw error;
          running = await api("scan/status");
          if (running.state !== "running") throw error;
        }
      }
      const job = running.job;
      while (running.state === "running") {
        scan = running;
        renderScan();
        await new Promise((resolve) => setTimeout(resolve, 350));
        running = await api("scan/status");
        if (running.job !== job) {
          scan = { state: "failed", message: "scan_changed" };
          return;
        }
      }
      scan = running;
      $("cancel-scan").hidden = true;
      if (running.state === "succeeded") {
        if (running.snapshot) await onSnapshot(running.snapshot_id);
        else await onIndex();
      }
    } catch (error) {
      scan = { state: "failed", message: error.code || "scanConnectionError" };
    } finally {
      refreshing = false;
      renderScan();
    }
  }

  $("first-scan").onclick = () => run();
  $("refresh").addEventListener("click", () => run());

  return {
    render: renderScan,
    get busy() { return refreshing; },
    retry: node => run({ retry: node }),
    snapshot: params => run({ snapshot: params }),
    resume: running => run({ running }),
    dismissResult() {
      if (scan && !refreshing && ["succeeded", "cancelled"].includes($("scan-status").dataset.state)) {
        $("dismiss-status").click();
      }
    },
  };
}
