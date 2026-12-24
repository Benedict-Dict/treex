import { signedValue } from "../shared/format.js";
import { comparisonTable } from "../ui/controls.js";

export function createSnapshots({ api, t, element, formatBytes, formatDate, action, generation, start, selectHistory, showHistory }) {
  const $ = id => document.getElementById("snapshot-" + id);
  const dialog = $("dialog");
  let active = false;
  let space = false;
  let request, before, after, comparison, problem;
  let rows = [];
  let version = 0;

  function prompt(node, params) {
    request = { generation: generation(), params };
    $("root").textContent = node.path;
    $("label").value = "";
    dialog.showModal();
  }
  $("cancel").onclick = () => dialog.close();
  $("form").onsubmit = event => {
    event.preventDefault();
    dialog.close();
    start(request.generation, { ...request.params, title: $("label").value.trim() });
  };
  $("repeat").onclick = () => prompt(after, { snapshot: after.id });

  function label(item) {
    const date = formatDate(item.measured_at);
    return [item.title, date, "#" + item.id].filter(Boolean).join(" · ");
  }

  function totals() {
    if (!active || !after) return [];
    const metrics = [["allocated", "diskSize", formatBytes], ["logical", "logicalSize", formatBytes],
      ["files", "fileCount", String], ["folders", "folderCount", String]];
    const partial = after.unavailable + (before?.unavailable || 0);
    return metrics.map(([key, title, format]) => {
      const row = [t(title)];
      if (before) row.push(format(before[key]));
      row.push(format(after[key]));
      if (before) {
        const comparable = !partial && after[key] != null && before[key] != null;
        row.push(signedValue(comparable ? after[key] - before[key] : null, format));
      }
      return row;
    });
  }

  function render() {
    const offline = generation() == null;
    document.getElementById("full-scans").hidden = offline;
    $("repeat").hidden = offline;
    document.getElementById("full-scans").setAttribute("aria-pressed", String(!active && !space));
    document.getElementById("space-scans").setAttribute("aria-pressed", String(space));
    document.getElementById("space-panel").hidden = !space;
    document.getElementById("folder-scans").setAttribute("aria-pressed", String(active));
    $("panel").hidden = !active;
    if (!active) return;
    $("controls").hidden = !after;
    $("status").textContent = problem ? t(problem) : after ? "" : t("snapshotEmpty");
    $("totals").replaceChildren();
    if (!after) return;
    $("path").value = String(after.series);
    $("path").title = after.path;
    const list = rows;
    $("before").parentElement.hidden = !before;
    $("after").previousElementSibling.textContent = t(before ? "changeAfter" : "snapshotTitle");
    $("after").replaceChildren(...list.slice(0, Math.max(1, list.length - 1)).map(item => new Option(label(item), item.id)));
    $("after").value = String(after.id);
    $("before").replaceChildren(...list.filter(item => item.id < after.id).map(item => new Option(label(item), item.id)));
    if (before) $("before").value = String(before.id);
    const count = after.unavailable + (before?.unavailable || 0);
    $("status").textContent = [before ? t("snapshotCount", { count: list.length }) : t("snapshotFirst"),
      count ? t("snapshotPartial", { count }) : "", offline ? t("snapshotOffline") : ""].filter(Boolean).join(" · ");
    const columns = before ? ["type", "changeBefore", "changeAfter", "changeDelta"] : ["type", "snapshotTitle"];
    $("totals").append(comparisonTable(columns.map(key => t(key)), totals(), element));
  }

  function select(item, baseline) {
    after = item;
    before = baseline || (after && rows.find(row => row.id < after.id));
    comparison = before ? { status: "ready", before: before.measured_at, after: after.measured_at,
      counts: {}, coverage: 0 } : null;
    render();
    selectHistory();
  }

  function open(id) {
    return loadSeries(id, true);
  }

  async function loadSeries(id, includePaths = false) {
    const current = ++version;
    space = false;
    active = true;
    if (includePaths) showHistory();
    problem = "pending";
    select(null);
    try {
      const params = includePaths ? { grouped: 1 } : {};
      if (id != null) params.snapshot = id;
      const data = await api("snapshots", params);
      if (current !== version) return;
      rows = data.items;
      if (includePaths) {
        $("path").replaceChildren(...data.paths.map(item => new Option(item.path, item.series)));
      }
      problem = id != null && !rows.length ? "snapshotUnavailable" : null;
      select((includePaths && rows.find(row => row.id === id)) || rows[0]);
    } catch (error) {
      if (current !== version) return;
      problem = error.code || "snapshotUnavailable";
      render();
    }
  }

  $("path").onchange = () => loadSeries(Number($("path").value));
  $("after").onchange = () => {
    const item = rows.find(row => row.id === Number($("after").value));
    select(item, before?.id < item.id ? before : null);
  };
  $("before").onchange = () => select(after, rows.find(row => row.id === Number($("before").value)));
  document.getElementById("folder-scans").onclick = () => open();
  document.getElementById("full-scans").onclick = () => switchReport(false);
  document.getElementById("space-scans").onclick = () => switchReport(true);

  function switchReport(showSpace) {
    space = showSpace;
    ++version;
    active = false;
    render();
    selectHistory();
  }

  return {
    render, open,
    get space() { return space; },
    button(node) {
      const current = generation();
      return action(t("snapshotCreate"), () => {
        if (generation() === current) prompt(node, { id: node.id });
      });
    },
    get active() { return active; },
    get pair() { return before && active ? { before: before.id, after: after.id } : null; },
    get comparison() { return comparison; },
    set comparison(value) { comparison = value; },
    report() {
      if (!active || !after) return [];
      const headings = before ? ["changeBefore", "changeAfter", "changeDelta"] : ["snapshotTitle"];
      return [after.path, before && label(before), label(after), $("status").textContent,
        headings.map(key => t(key)).join(" · "), ...totals().map(row => row.join(" · "))].filter(Boolean);
    },
  };
}
