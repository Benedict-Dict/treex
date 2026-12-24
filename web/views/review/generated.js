import { nodeSize } from "../../shared/format.js";
import { addMenu } from "../../ui/controls.js";
import { $ } from "../../ui/dom.js";
import { createList } from "./list.js";

const categories = {
  dependencies: "generatedDependencies", environment: "generatedEnvironment",
  build: "generatedBuild", cache: "generatedCache",
};

export function createGenerated(tools) {
  const { t, element, action, openResult, fileActions, formatBytes, formatCount, formatDate, getMeta, copyReport } = tools;

  function generatedEvidence(item) {
    return t(!item.marker ? "generatedName" : item.category === "environment" ? "generatedInside" : "generatedBeside",
      { name: item.name, marker: item.marker });
  }

  function generatedRow(item) {
    const row = element("div", "result-row");
    const open = action("", () => openResult(item));
    open.className = "discovery-item";
    const parent = item.path.split(/[\\/]/).at(-2);
    open.title = item.path;
    open.append(element("strong", "", parent ? parent + " / " + item.name : item.name),
      element("span", "result-value", nodeSize(item, { t, formatBytes })),
      element("span", "result-path", item.path),
      element("span", "result-path", t("generatedSummary", {
        category: t(categories[item.category]), count: item.error ? t("unknown") : formatCount(item.file_count),
      }) + " · " + generatedEvidence(item)));
    row.append(open);
    addMenu(row, t("rowActions", item), fileActions(item));
    return row;
  }

  const filters = ["generated-kind", "generated-sort"];
  const list = createList("generated", tools, {
    row: generatedRow,
    params: () => ({ kind: $("generated-kind").value, sort: $("generated-sort").value }),
    status({ error, rows }, busy) {
      return error ? t(error) : busy ? t("pending") : !rows.length ? t("generatedEmpty")
        : t("indexTitle", { date: formatDate(getMeta().scanned_at) });
    },
    copy(items, more) {
      const rows = items.map(item => [item.path, t(categories[item.category]), generatedEvidence(item),
        nodeSize(item, { t, formatBytes }),
        t("fileCount") + " · " + (item.error ? t("unknown") : formatCount(item.file_count))]);
      const notes = filters.map(id => $(id).selectedOptions[0].textContent);
      copyReport("generatedTitle", rows, { more, notes });
    },
  });
  for (const id of filters) $(id).addEventListener("change", () => list.load());
  return list;
}
