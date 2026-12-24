import { COMPUTER_ROOT } from "../shared/format.js";
import { $ } from "../ui/dom.js";

export function createIndexSession({
  api, pathFor, nativeMac, t, formatDate, formatCount, getView,
  viewport, nav, inspector, discovery, reviewTools, overview, applications, snapshots, historyPanel, scans,
}) {
  let meta = null;
  let indexUnavailable = false;
  let storedSnapshots = false;
  let notice = null;
  let configuredRoot;

  function showNotice(title, message) {
    notice = title ? { title, message } : null;
    renderNotice();
  }

  function renderNotice() {
    if (!meta) overview.render();
    $("notice").hidden = !notice;
    if (!notice) return;
    $("notice-title").textContent = t(notice.title);
    $("notice-text").textContent = t(notice.message);
  }

  function scopeLabel(root) {
    if (root === COMPUTER_ROOT) return t("computer");
    if (root === "/" && nativeMac) return t("internalDisk");
    return root || "";
  }

  function renderIndexState() {
    const first = !meta && notice?.title === "createIndex";
    document.body.classList.toggle("first-run", first);
    $("location").hidden = !meta;
    $("scan-root").textContent = configuredRoot === null ? t("homeFolder") : scopeLabel(configuredRoot);
    if (meta) {
      $("disk-path").textContent = scopeLabel(meta.root);
      $("disk-path").title = $("disk-path").textContent;
      $("index-date").textContent = t("indexTitle", { date: formatDate(meta.scanned_at) });
    }
    $("refresh").hidden = (!meta && !indexUnavailable) || (first && getView() === "overview");
    $("refresh").title = scopeLabel(configuredRoot ?? meta?.root);
    $("open-discovery").hidden = !meta;
    for (const button of document.querySelectorAll("[data-find]")) button.disabled = !meta;
    const label = $("index-state");
    label.textContent = meta
      ? t("indexCount", { count: formatCount(meta.node_count) })
      : t(notice?.title === "createIndex" ? "index_missing" : indexUnavailable ? "noIndex" : "loading");
    if (meta) label.textContent += " · " + $("index-date").textContent;
    $("open-discovery").disabled = !meta;
    for (const button of $("views").querySelectorAll("[data-view]:not([data-view=overview]):not([data-view=review])")) {
      button.disabled = !meta && !(button.dataset.view === "history" && storedSnapshots);
    }
    $("errors").hidden = !meta?.error_count;
    $("errors").textContent = t("errors", { count: formatCount(meta?.error_count ?? 0) });
  }

  async function restoreAfterScan() {
    const next = await api("meta");
    const previous = nav.tree?.node;
    const scope = discovery.indexChanged();
    const sameRoot = next.root === meta?.root;
    const sameComparison = next.history?.after === meta?.history?.after && sameRoot;
    inspector.invalidate();
    nav.indexChanged(sameRoot);
    historyPanel.indexChanged(sameComparison);
    meta = next;
    reviewTools.indexChanged();
    overview.indexChanged();
    applications.indexChanged();
    renderIndexState();
    overview.render();
    applications.render();
    snapshots.render();
    historyPanel.render();
    discovery.render();
    if (previous && sameRoot) {
      const route = await pathFor(previous);
      const current = route[route.length - 1];
      const sameFolder = current.path === previous.path && current.path_bytes === previous.path_bytes;
      await nav.navigate(current.id, {
        history: route.slice(0, -1).map(({ id }) => ({ id })), preserveCamera: sameFolder,
      });
    } else if (getView() === "tree") {
      await nav.navigate(meta.root_id, { history: [] });
    }
    await discovery.restoreScope(scope);
    if (getView() === "overview") overview.load();
    if (getView() === "apps") applications.load();
    if (getView() === "history") historyPanel.load();
    discovery.reload();
  }

  async function start() {
    try {
      meta = await api("meta");
      reviewTools.indexChanged();
      renderIndexState();
      snapshots.render();
      scans.render();
      await overview.load();
    } catch (error) {
      viewport.setAttribute("aria-busy", "false");
      indexUnavailable = true;
      if (error.code === "index_missing") showNotice("createIndex", "createHelp");
      else showNotice("noIndex", error.code || "requestError");
      try {
        storedSnapshots = (await api("snapshots", { available: 1 })).available;
      } catch {
        // Keep the index status and the saved list accessible if the store is unavailable.
      }
      renderIndexState();
    }
    try {
      const status = await api("scan/status");
      configuredRoot = status.configured_root;
      renderIndexState();
      if (status.state === "running" || status.state === "failed" ||
          (status.state === "succeeded" && !status.snapshot && status.scanned_at !== meta?.scanned_at)) {
        scans.resume(status);
      }
    } catch {
      // Index browsing remains available if the scan status request fails.
    }
  }

  return {
    get meta() { return meta; },
    get notice() { return notice; },
    start, restoreAfterScan, showNotice, renderNotice, renderIndexState,
  };
}
