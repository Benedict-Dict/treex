import { addMenu } from "../ui/controls.js";
import { $, element, icon } from "../ui/dom.js";

// The difference is a fact, its causes are not: list only what could explain it.
export function uncountedSpace({ uncounted }, meta, { t, formatBytes, formatCount, nativeMac }) {
  if (uncounted < 0) return { value: "—", note: t("indexedOver", { size: formatBytes(-uncounted) }) };
  const mac = meta.platform === "darwin";
  const reasons = [];
  if (meta.access_error_count) {
    reasons.push(t(nativeMac ? "macAppAccessHint" : mac ? "macAccessHint" : "accessHint",
      { count: formatCount(meta.access_error_count) }));
  }
  // Treex on Windows always excludes its own unpacked runtime, which is not a user setting.
  if (meta.exclude?.some(path => !/[\\/]\.runtime$/.test(path))) reasons.push(t("uncountedExcluded"));
  reasons.push(t(mac ? "uncountedVolumes" : "uncountedMounts"), t("uncountedOther"));
  return { value: formatBytes(uncounted), note: [t("uncountedReasons"), ...reasons].join(" ") };
}

export function createOverview({
  api, getMeta, getView, getNotice, openResult, fileActions, copyReport, nativeMac,
  t, formatBytes, formatCount, formatDate, formatDetailSize, measuredSize,
}) {
  let overview = null;
  let overviewError = null;
  let overviewRequest;

  function metric(label, value, note) {
    const card = element("dl", "metric");
    card.append(element("dt", "", label), element("dd", "", value));
    if (note) card.append(element("dd", "metric-note", note));
    return card;
  }

  function render(keepFolders = false) {
    const meta = getMeta();
    const notice = getNotice();
    const currentView = getView();
    const welcome = !meta && notice?.title === "createIndex" && currentView === "overview";
    $("welcome").hidden = !welcome;
    $("overview").hidden = currentView !== "overview" || welcome;
    const status = $("overview-status");
    $("overview-content").hidden = $("overview-copy").hidden = !overview;
    status.textContent = overview ? "" : overviewError ? t(overviewError)
      : notice ? [t(notice.title), t(notice.message)].join(" ") : t("loading");
    if (!overview) return;
    const { directories, volumes, space_at, more_directories, partial, coverage } = overview;
    const limitNote = more_directories ? t("overviewLimit", { count: directories.length }) : "";
    $("largest-folders").textContent = t("largestFolders");
    if (more_directories) {
      $("largest-folders").append(element("span", "", " · " + t("foldersShown", { count: directories.length })));
    }
    const measured = space_at == null ? t("spaceNotMeasured") : t("spaceMeasured", { date: formatDate(space_at) });
    const uncounted = coverage && uncountedSpace(coverage, meta, { t, formatBytes, formatCount, nativeMac });
    $("overview-copy").onclick = () => copyReport("overview", directories.map(row => [row.path, formatDetailSize(row, "size_total")]), {
      notes: [meta.root, t("lastScanCovered") + " · " + measuredSize(meta.size_total, partial),
        ...(coverage ? [t("usedSpace") + " · " + formatBytes(coverage.used),
          [t("uncountedSpace"), uncounted.value, uncounted.note].join(" · ")] : []), measured,
        ...volumes.map(v => v.path + " · " + t("freeOfTotal", { free: formatBytes(v.free), total: formatBytes(v.total) })),
        t("largestFolders"), limitNote],
    });
    const generation = meta.scanned_at;
    const free = volumes.length && volumes.every((volume) => volume.free != null)
      ? formatBytes(volumes.reduce((sum, volume) => sum + volume.free, 0)) : t("unknown");
    const fullScan = meta.full_scanned_at;
    const freeCard = metric(t("freeSpace"), free, [t(volumes.length > 1 ? "allVolumes" : "volumeSpace"),
        fullScan && space_at != null && space_at === meta.space_sample?.at ? t("scanSample") : measured].join(" · "));
    const indexedCard = metric(t("lastScanCovered"), measuredSize(meta.size_total, partial),
      t("indexCount", { count: formatCount(meta.node_count) }));
    // Used, indexed and not counted share the first row because the last one is their difference.
    $("overview-metrics").replaceChildren(
      ...(coverage ? [metric(t("usedSpace"), formatBytes(coverage.used), t("scanSample")), indexedCard,
        metric(t("uncountedSpace"), uncounted.value, uncounted.note), freeCard] : [freeCard, indexedCard]),
      metric(t(fullScan ? "lastFullScan" : "lastIndexUpdate"), formatDate(fullScan || meta.scanned_at),
        meta.error_count ? t("errors", { count: formatCount(meta.error_count) }) : null),
    );
    $("overview-volumes").hidden = volumes.length < 2;
    $("overview-volumes").replaceChildren(...volumes.map((volume) => metric(
      volume.path, volume.free == null ? t("unknown") : t("freeOfTotal", {
        free: formatBytes(volume.free), total: formatBytes(volume.total),
      }),
    )));
    if (keepFolders) return;
    const rows = directories.map((folder) => {
      const row = element("button", "folder-row");
      row.type = "button";
      row.title = folder.path;
      const bar = element("span", "size-bar");
      const fill = element("span");
      fill.style.width = 100 * folder.size_total / Math.max(1, directories[0].size_total) + "%";
      bar.setAttribute("aria-hidden", "true");
      bar.append(fill);
      row.append(icon("dir"), element("strong", "", volumes.length > 1 ? folder.path : folder.name), bar,
        element("span", "result-value", formatDetailSize(folder, "size_total")));
      row.addEventListener("click", () => {
        if (getMeta().scanned_at === generation) openResult(folder, true);
      });
      const entry = element("div", "result-row");
      entry.append(row);
      addMenu(entry, t("rowActions", folder), fileActions(folder));
      return entry;
    });
    if (!rows.length) rows.push(element("p", "view-status", t("noOverviewFolders")));
    $("overview-folders").classList.toggle("has-partial", directories.some(row => row.partial));
    $("overview-folders").replaceChildren(...rows);
  }

  async function load() {
    const meta = getMeta();
    const generation = meta?.scanned_at;
    if (!meta || overviewRequest === generation) return;
    overviewRequest = generation;
    const keepFolders = Boolean(overview);
    try {
      const data = await api("overview");
      if (generation !== getMeta().scanned_at) return;
      overview = data;
      overviewError = null;
    } catch (error) {
      if (generation === getMeta().scanned_at) overviewError = error.code || "requestError";
    } finally {
      if (overviewRequest === generation) overviewRequest = null;
    }
    render(keepFolders);
  }

  function indexChanged() {
    overview = null;
    overviewError = null;
  }

  return { render, load, indexChanged };
}
