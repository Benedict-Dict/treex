import { COMPUTER_ROOT, signedValue } from "../shared/format.js";
import { renderRows } from "../ui/controls.js";
import { recentReads } from "../services/reads.js";

export function createHistory({
  api, t, element, action, getMeta, formatCount, formatBytes, formatDate, snapshots, reviewTools, copyReport,
}) {
  const $ = id => document.getElementById(id);
  const historyPages = recentReads(16);
  const historyState = { previous: false, view: "folders", folder: null, items: [], next: null, error: null, pending: false, version: 0 };

  function comparisonForView() {
    if (snapshots.space) return null;
    if (snapshots.active) return snapshots.comparison;
    return historyState.previous ? getMeta()?.history?.previous : getMeta()?.history;
  }

  function renderHistory(append = false) {
    const comparison = comparisonForView();
    const ready = comparison?.status === "ready";
    const previous = !snapshots.active && historyState.previous;
    $("history-previous").hidden = snapshots.space || snapshots.active || !getMeta()?.history?.previous;
    $("history-previous").textContent = t(previous ? "historyReturn" : "historyPrevious");
    $("history-content").hidden = !ready || !!comparison.empty;
    $("history-status").textContent = ready || snapshots.active || snapshots.space ? "" : t(
      comparison?.status === "scope_changed" ? "historyScopeChanged" :
        comparison?.status === "baseline" || (getMeta()?.full_scanned_at && getMeta().full_scanned_at === getMeta().scanned_at)
          ? "historyNeedsAnother" : "historyNeedsScans",
    );
    if (snapshots.space) return reviewTools.renderSpace();
    $("history-copy").hidden = !ready && !snapshots.report().length;
    $("history-copy").disabled = historyState.pending || !!historyState.error;
    if (!ready) return;
    if (comparison.empty) {
      const dates = [comparison.before, comparison.after].filter(value => value != null)
        .map(formatDate).join(" → ");
      $("history-status").textContent = t("historyNoChanges", { dates });
      $("history-rows").replaceChildren();
      return;
    }
    if (previous) $("history-status").textContent = t("historyArchived", { date: formatDate(getMeta().history.after) });
    $("history-dates").textContent = t(snapshots.active ? "fileChanges" : "comparisonDates", {
      before: formatDate(comparison.before), after: formatDate(comparison.after),
      count: formatCount(Object.entries(comparison.counts).reduce(
        (total, [status, count]) => total + (status === "unavailable" ? 0 : count), 0,
      )),
    });
    const coverage = historyState.view === "coverage";
    for (const control of $("history-tabs").querySelectorAll("[data-history-view]")) {
      control.setAttribute("aria-pressed", String(control.dataset.historyView === historyState.view));
      if (control.dataset.historyView === "coverage") {
        control.textContent = t("changeCoverageCount", { count: formatCount(comparison.coverage) });
      }
    }
    $("history-metric-control").hidden = coverage;
    $("history-filter-control").hidden = coverage;
    $("history-scope").hidden = !historyState.folder;
    $("history-folder").textContent = historyState.folder?.path || "";
    $("history-table-wrap").hidden = !historyState.items.length;
    for (const column of $("history-table-wrap").querySelectorAll(".history-size")) column.hidden = coverage;
    $("history-more").hidden = historyState.next === null;
    $("history-more").disabled = historyState.pending;
    $("history-results-status").textContent = historyState.error ? t(historyState.error) :
      historyState.pending ? t("pending") : !historyState.items.length ? t("historyEmpty") : "";
    renderRows($("history-rows"), historyState.items, item => renderChange(item, coverage), append);
  }

  function changeValues(item, metric) {
    return [formatBytes(item[metric + "_before"]), formatBytes(item[metric + "_after"]),
      signedValue(item.delta, formatBytes)];
  }

  function renderChange(item, coverage) {
    const row = element("tr");
    const path = element("td", "history-path");
    if (historyState.view === "folders") {
      path.append(action(item.path, () => {
        historyState.folder = { id: item.id, path: item.path };
        selectHistoryView("files");
      }));
    } else {
      path.textContent = item.path;
    }
    if (item.old_path) path.prepend(element("span", "history-old-path", t("changeOldPath", { path: item.old_path })));
    if (!snapshots.active && !coverage && item.status !== "removed" && item.path !== COMPUTER_ROOT) {
      path.append(reviewTools.addButton({ change: item.id }));
    }
    const label = changeLabel(item);
    row.append(path, element("td", "", label));
    if (!coverage) {
      const [before, after, delta] = changeValues(item, $("history-metric").value);
      const change = element("td", "history-value", delta);
      if (item.delta) change.dataset.direction = item.delta > 0 ? "gain" : "loss";
      row.append(element("td", "history-value", before), element("td", "history-value", after), change);
    }
    return row;
  }

  function changeLabel(item) {
    const labels = {
      added: "added", removed: "removed", grown: "grown", shrunk: "shrunk", modified: "modifiedEntry", moved: "moved",
    };
    return item.status === "unavailable" ? t(item.reason || "coverageUnknown")
      : item.old_type && item.old_type !== item.type ? t("entryTypeChanged", { before: t(item.old_type), after: t(item.type) })
        : t(labels[item.status]);
  }

  $("history-copy").onclick = () => {
    if (snapshots.space) return reviewTools.copySpace();
    const metric = $("history-metric").value;
    const coverage = historyState.view === "coverage";
    const notes = snapshots.active ? snapshots.report() : [getMeta().root];
    if ($("history-status").textContent) notes.push($("history-status").textContent);
    if (!$("history-content").hidden) {
      notes.push($("history-dates").textContent, historyState.folder?.path,
        $("history-tabs").querySelector('[aria-pressed="true"]').textContent);
      if (!coverage) notes.push($("history-metric").selectedOptions[0].textContent,
        $("history-filter").selectedOptions[0].textContent,
        ["changeBefore", "changeAfter", "changeDelta"].map(key => t(key)).join(" · "));
    }
    const rows = historyState.items.map(item => {
      const row = [item.path, changeLabel(item)];
      if (item.old_path) row.push(t("changeOldPath", { path: item.old_path }));
      if (!coverage) row.push(...changeValues(item, metric));
      return row;
    });
    copyReport(snapshots.active ? "snapshotTitle" : "changes", rows, {
      notes, more: historyState.next != null, indexed: !snapshots.active,
    });
  };

  async function loadHistory(offset = 0) {
    const version = ++historyState.version;
    if (!offset) {
      historyState.items = [];
      historyState.next = null;
    }
    historyState.error = null;
    const comparison = comparisonForView();
    historyState.pending = comparison?.status === "ready" && !comparison.empty;
    renderHistory(offset > 0);
    if (!historyState.pending) return;
    const params = { offset, view: historyState.view, metric: $("history-metric").value };
    if (!snapshots.active && historyState.previous) params.report = "previous";
    if (params.view !== "coverage" && $("history-filter").value) params.status = $("history-filter").value;
    if (historyState.folder) params.folder = historyState.folder.id;
    try {
      const path = snapshots.active ? "snapshots/compare" : "history";
      if (snapshots.active) Object.assign(params, snapshots.pair);
      const key = JSON.stringify([path, getMeta()?.scanned_at, params]);
      const page = await historyPages.get(key, () => api(path, params));
      if (version !== historyState.version) return;
      if (snapshots.active) snapshots.comparison = page.history;
      historyState.items.push(...page.items);
      historyState.next = page.next_offset;
    } catch (error) {
      if (version === historyState.version) historyState.error = error.code || "requestError";
    } finally {
      if (version === historyState.version) {
        historyState.pending = false;
        renderHistory(offset > 0);
      }
    }
  }

  function selectHistoryView(view) {
    historyState.view = view;
    if (view !== "files") historyState.folder = null;
    $("history-filter").value = "";
    loadHistory();
  }

  $("history-previous").addEventListener("click", () => {
    historyState.previous = !historyState.previous;
    selectHistoryView("folders");
  });
  $("history-tabs").addEventListener("click", (event) => {
    const view = event.target.closest("[data-history-view]")?.dataset.historyView;
    if (view) selectHistoryView(view);
  });
  for (const id of ["history-metric", "history-filter"]) $(id).addEventListener("change", () => loadHistory());
  $("history-clear-folder").addEventListener("click", () => {
    historyState.folder = null;
    loadHistory();
  });
  $("history-more").addEventListener("click", () => loadHistory(historyState.next));

  function indexChanged(sameComparison) {
    historyPages.clear();
    if (!sameComparison) historyState.previous = false;
    ++historyState.version;
    historyState.items = [];
    historyState.next = null;
    historyState.error = null;
    historyState.pending = false;
    if (!sameComparison) historyState.folder = null;
  }

  return {
    render: renderHistory, load: loadHistory, indexChanged,
    select() {
      reviewTools.open(snapshots.space ? "space" : "history");
      historyState.previous = false;
      selectHistoryView("folders");
    },
  };
}
