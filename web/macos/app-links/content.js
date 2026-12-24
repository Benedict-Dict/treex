import { checkLines, countText, groupDetails, heading, homePath, individualCount, sections } from "./model.js";
import { readPage } from "./pages.js";
import { createRows } from "./rows.js";

export function renderContent(report, tools, { content, positions, message, isCurrent }) {
  const { action, api, element, formatDate, t } = tools;
  const { scanned_at, checked_at, skipped, home } = report;
  const expanded = new Map([...content.querySelectorAll("details")].map(d => [d.dataset.key, d.open]));
  function disclosure(key, text, open, cls = "link-group") {
    const details = element("details", cls);
    details.dataset.key = key;
    details.open = expanded.get(key) ?? open;
    details.append(element("summary", "", text));
    return details;
  }
  const { addFolders, addRow } = createRows(report, tools, { content, disclosure, message });

  const selected = element("section", "link-selected");
  content.replaceChildren(selected,
    element("div", "link-meta", t("linkSizeSource", { date: formatDate(scanned_at) })),
    element("div", "link-meta", t("checkedAt", { date: formatDate(checked_at) })));

  if (report.coverage) {
    const [check, ...notes] = checkLines(report.coverage, tools, value => homePath(value, home));
    const coverage = disclosure("coverage", t("linkCoverage") + " · " + check, false, "link-coverage");
    for (const note of notes) coverage.append(element("div", "link-meta", note));
    content.append(coverage);
  }

  const listed = individualCount(report);
  const visible = report.items.slice(0, listed);
  const grouped = report.total - listed;
  function addBatch(group) {
    const key = "batch-" + group.offset;
    const panel = disclosure(key, group.path.split("/").pop() + " · " + countText(group.count), false, "link-batch");
    panel.append(element("div", "link-path", homePath(group.path, home)));
    for (const text of groupDetails(group, report, t)) panel.append(element("div", "link-meta", text));
    const controls = element("div", "link-pager");
    const rows = element("div");
    panel.append(controls, rows);
    const step = 60;
    const last = Math.floor((group.count - 1) / step) * step;
    async function display(start) {
      controls.replaceChildren(element("span", "link-meta", t("pending")));
      rows.replaceChildren();
      const limit = Math.min(step, group.count - start);
      const offset = group.offset + start;
      try {
        const items = offset + limit <= report.items.length
          ? report.items.slice(offset, offset + limit)
          : (await readPage(report, api, offset, limit)).items;
        if (!panel.isConnected || !isCurrent()) return;
        positions.set(key, start);
        const navigate = (label, position) => {
          const button = action(t(label), () => display(position));
          button.disabled = position < 0 || position > last || position === start;
          return button;
        };
        const range = element("span", "link-meta", t("linkPage", {
          start: countText(start + 1), end: countText(start + limit), total: countText(group.count),
        }));
        controls.replaceChildren(range);
        if (last) controls.append(navigate("linkFirst", 0), navigate("back", start - step),
          navigate("linkNext", start + step), navigate("linkLast", last));
        for (const item of items) addRow(rows, { item, children: [] });
      } catch (error) {
        controls.replaceChildren(element("span", "link-meta", t(error.code || "requestError")),
          action(t("linkRetry"), () => display(start)));
      }
    }
    panel.addEventListener("toggle", () => {
      if (panel.open && !controls.childElementCount) display(positions.get(key) || 0);
    });
    return panel;
  }

  if (grouped) {
    const total = t("linkReportAll", { count: countText(report.total) });
    const split = t("linkCounts", { listed: countText(listed), grouped: countText(grouped) });
    content.append(element("div", "link-meta link-totals", total + " · " + split));
  }
  for (const [key, roots] of sections({ ...report, items: visible })) {
    const main = key === "application" && roots.find(node => node.item.reason === "bundle");
    if (main) addRow(selected, main);
    const remaining = main ? roots.filter(node => node !== main) : roots;
    if (remaining.length) {
      const label = main ? t("linkVersions") + " · " + remaining.length : heading(key, remaining, t);
      const group = disclosure(key, label, ["application", "support", "caches", "preferences"].includes(key));
      for (const node of remaining) addRow(group, node);
      content.append(group);
    }
    if (key === "application") addFolders();
  }
  if (grouped) {
    const batches = disclosure("batches", t("linkGrouped") + " · " + countText(grouped), false);
    for (const group of report.groups) batches.append(addBatch(group));
    content.append(batches);
  }
  if (skipped.length) {
    const details = disclosure("skipped", t("linkSkipped") + " · " + skipped.length, false);
    for (const path of skipped) details.append(element("div", "link-path", homePath(path, home)));
    content.append(details);
  }

  return { listed, grouped, visibleCount: visible.length };
}
