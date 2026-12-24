import { addMenu } from "../ui/controls.js";
import { COMPUTER_ROOT, unavailable } from "../shared/format.js";
import { branchReport } from "../services/reports.js";
import { $, action, element } from "../ui/dom.js";
import { errorLabel, folder } from "../ui/nodes.js";

export function createInspector({
  nav, canvas, scans, appLinks, getMeta, nodeDetails, nodeName, fileActions,
  copyReport, t, formatCount, formatDate, formatDetailSize,
}) {
  const inspector = $("inspector-body");
  let activePreview = null;
  let inspection = 0;

  function preview(node) {
    if (activePreview?.id === node.id) return;
    activePreview = node;
    if (nav.selection?.id !== node.id) inspect(node);
  }

  function endPreview(node) {
    if (activePreview?.id === node.id) {
      activePreview = null;
      if (nav.selection && nav.selection.id !== node.id) inspect(nav.selection);
    }
  }

  async function inspect(summary) {
    if ($("inspector").hidden || nav.generation !== getMeta().scanned_at) return;
    const version = ++inspection;
    renderDetails(summary, false);
    try {
      const data = await nodeDetails(summary.id);
      if (version === inspection) renderDetails(data, true);
    } catch (error) {
      if (version === inspection) inspector.append(element("p", "inspector-message", t(error.code || "requestError")));
    }
  }

  function renderDetails(node, complete) {
    const meta = getMeta();
    const title = element("h3", "inspector-name", nodeName(node));
    const path = element("p", "inspector-path", node.path === COMPUTER_ROOT ? "" : node.path || t("metadataLoading"));
    const logicalKey = node.apparent_total == null && !folder(node) ? "apparent_size" : "apparent_total";
    const diskLabel = node.path === "/" || node.path === COMPUTER_ROOT ? "lastScanCovered" : "diskSize";
    const fields = [
      ["type", t(node.type)],
      [diskLabel, formatDetailSize(node, "size_total")],
      ["fileCount", unavailable(node) ? t("unknown") : node.file_count == null ? "—" : formatCount(node.file_count)],
    ];
    const technical = [];
    if (complete) {
      fields.push(["logicalSize", formatDetailSize(node, logicalKey)], ["modified", formatDate(node.modified)]);
      for (const [label, key] of [[diskLabel, "size_total"], ["logicalSize", logicalKey]]) {
        const exact = formatDetailSize(node, key, true);
        if (exact !== formatDetailSize(node, key)) technical.push([label, exact]);
      }
      technical.push(
        ["created", formatDate(node.created)],
        ["accessed", formatDate(node.accessed)],
        ["uid", node.uid ?? "—"],
        ["gid", node.gid ?? "—"],
        ["permissions", node.mode == null ? "—" : (node.mode & 0o7777).toString(8).padStart(4, "0")],
        ["hidden", t(node.is_hidden ? "yes" : "no")],
      );
    }
    const list = element("dl");
    const extra = element("details", "technical");
    const full = element("dl");
    extra.append(element("summary", "", t("moreDetails")), full);
    extra.open = inspector.querySelector("details")?.open || false;
    for (const [name, value] of fields) list.append(element("dt", "", t(name)), element("dd", "", value));
    for (const [name, value] of technical) full.append(element("dt", "", t(name)), element("dd", "", value));
    inspector.replaceChildren(title);
    if (path.textContent) inspector.append(path);
    if (complete && nav.selection?.id === node.id) {
      const controls = path.textContent ? fileActions(node) : null;
      const heading = element("div", "inspector-actions");
      const save = controls?.querySelector(".review-add");
      if (save) heading.append(save);
      if (nav.tree?.node.id === node.id && folder(node)) {
        heading.append(action(t("reportBranch"), () => {
          const { rows, more } = branchReport(nav.tree, node.path, canvas.depth, getMeta().platform, { t, formatDetailSize });
          copyReport("reportBranch", rows, { notes: [t("reportChildren")], more });
        }));
      }
      if (controls) addMenu(heading, t("rowActions", node), controls);
      inspector.append(heading);
    }
    if (appLinks && (node.is_app || node.app_candidate) && nav.selection?.id === node.id) {
      inspector.append(appLinks.actions(node));
    }
    if (node.error) inspector.append(element("p", "inspector-message", t(errorLabel(node)) + " · " + node.error));
    if (nav.selection?.id === node.id && folder(node) && !node.skip_reason && errorLabel(node) === "accessDenied") {
      if (meta.schema_version >= 4) {
        const retry = element("button", "action inspector-retry", t("retryFolder"));
        retry.type = "button";
        retry.disabled = scans.busy;
        retry.addEventListener("click", () => scans.retry(node));
        inspector.append(retry);
      } else {
        inspector.append(element("p", "inspector-path", t("retry_reindex")));
      }
    }
    inspector.append(list);
    extra.append(element("p", "coverage-note", t("indexTitle", { date: formatDate(node.indexed_at ?? meta.scanned_at) })));
    if (node.partial && !node.error && !node.skip_reason) {
      inspector.append(element("p", "coverage-note", t("partialFolder")));
    }
    if (complete) {
      if (folder(node)) extra.append(element("p", "coverage-note", t("hardLinks")));
      inspector.append(extra);
    }
    if (complete && folder(node) && !node.error && !node.skip_reason && node.apparent_total == null) {
      inspector.append(element("p", "inspector-path", t("logicalUnavailable")));
    }
    if (node.skip_reason) {
      inspector.append(element("p", "inspector-message", t(node.skip_reason)));
    }
  }

  function refresh() {
    inspect(activePreview || nav.selection);
  }

  function select(node) {
    activePreview = null;
    inspect(node);
  }

  function cancelPreview() {
    if (!activePreview) return;
    activePreview = null;
    if (nav.selection) inspect(nav.selection);
  }

  return {
    preview, endPreview, inspect, refresh, select, cancelPreview,
    invalidate() { ++inspection; },
  };
}
