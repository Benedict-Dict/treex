import { signedValue } from "../../shared/format.js";
import { comparisonTable } from "../../ui/controls.js";
import { $ } from "../../ui/dom.js";

export function spaceRows(measurement, t, formatBytes) {
  const { before, after } = measurement;
  return before.volumes.map((volume, index) => {
    const values = [volume.path, formatBytes(volume.free)];
    if (!after) return values;
    const now = after.volumes[index];
    const comparable = volume.device != null && volume.device === now?.device && volume.path === now.path
      && volume.free != null && now.free != null;
    values.push(formatBytes(now?.free));
    if (comparable) {
      const delta = now.free - volume.free;
      values.push(signedValue(delta, formatBytes));
    } else {
      values.push(t("spaceIncomparable"));
    }
    return values;
  });
}

export function createSpacePanel({ snapshots, copyReport, api, t, element, formatBytes, formatDate, getMeta }) {
  let measurement;
  let spaceVersion = 0;
  let measuring = false;
  let spacePending = false;
  let spaceError = null;

  function spaceReport() {
    const { before, after } = measurement;
    const columns = after ? ["volume", "changeBefore", "changeAfter", "changeDelta"] : ["volume", "freeSpace"];
    const dates = after ? t("spaceCompared", { before: formatDate(before.at), after: formatDate(after.at) })
      : t("spaceBaseline", { date: formatDate(before.at) });
    return { dates, columns: columns.map(key => t(key)), rows: spaceRows(measurement, t, formatBytes) };
  }

  function renderSpace() {
    const start = $("space-start");
    const check = $("space-check");
    const busy = measuring || spacePending;
    start.disabled = !getMeta() || busy;
    check.disabled = busy;
    start.textContent = t(measurement ? "spaceRestart" : "spaceStart");
    check.hidden = !measurement;
    check.textContent = t(measurement?.after ? "spaceCheckAgain" : "spaceCheck");
    $("space-hint").hidden = !measurement;
    $("space-hint").textContent = t(measurement?.after ? "spaceUpdateHint" : "spaceRepeatHint");
    if (snapshots.space) {
      $("history-copy").hidden = !measurement;
      $("history-copy").disabled = busy || !!spaceError;
    }
    const report = measurement && spaceReport();
    $("space-status").textContent = spaceError ? t(spaceError)
      : busy ? t("pending") : !report ? t("spaceIntro") : "";
    $("space-dates").textContent = report?.dates || "";
    $("space-results").replaceChildren();
    if (report) $("space-results").append(comparisonTable(report.columns, report.rows, element));
  }

  function copySpace() {
    if (!measurement || measuring || spacePending || spaceError) return;
    const { dates, rows, columns } = spaceReport();
    return copyReport("spaceTab", rows, { notes: [dates, columns.join(" · ")], indexed: false });
  }

  async function loadSpace() {
    if (measuring) return;
    const version = ++spaceVersion;
    spacePending = true;
    spaceError = null;
    renderSpace();
    try {
      const value = await api("space");
      if (version === spaceVersion) measurement = value;
    } catch (error) {
      if (version === spaceVersion) spaceError = error.code || "reviewUnavailable";
    } finally {
      if (version === spaceVersion) {
        spacePending = false;
        renderSpace();
      }
    }
  }

  async function measure(start) {
    measuring = true;
    spaceError = null;
    renderSpace();
    try {
      measurement = await (start ? api("space/start", null, "POST") : api("space/check", { id: measurement.id }, "POST"));
    } catch (error) {
      if (error.code === "spaceChanged") {
        measuring = false;
        await loadSpace();
        spaceError = error.code;
      } else {
        spaceError = error.code || "reviewUnavailable";
      }
    } finally {
      measuring = false;
      renderSpace();
    }
  }

  $("space-start").onclick = () => {
    if (!measurement) return measure(true);
    $("space-confirm").showModal();
  };
  $("space-replace").onclick = () => {
    $("space-confirm").close();
    measure(true);
  };
  $("space-check").addEventListener("click", () => measure(false));

  return { renderSpace, loadSpace, copySpace };
}
