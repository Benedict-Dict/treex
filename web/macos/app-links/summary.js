import { nodeSize as size } from "../../shared/format.js";
import { field } from "../../services/reports.js";
import {
  checkLines, countText, folderRows, folderScope, groupDetails, heading, homePath, individualCount,
  packageRows, reasons, sections, service, shortReasons, stateKey,
} from "./model.js";

// Compress common directories without losing path segments. An intermediate
// directory is only a prefix, never an additional result or a size measurement.
function pathTree(roots, home) {
  const tree = { children: new Map() };
  function insert(node) {
    const path = homePath(node.item.path, home);
    const parts = path.split("/");
    if (parts[0] === "") parts.splice(0, 2, "/" + parts[1]);
    let branch = tree;
    for (const part of parts) {
      if (!branch.children.has(part)) branch.children.set(part, { children: new Map() });
      branch = branch.children.get(part);
    }
    (branch.nodes ??= []).push(node);
    node.children.forEach(insert);
  }
  roots.forEach(insert);
  return tree;
}

function folderSummary(lines, report, tools, full) {
  const { t } = tools;
  const stats = data => size(data, tools) + " · " + t("fileCount") + " " +
    (data.file_count == null ? t("unknown") : countText(data.file_count));
  lines.push("", "## " + t("linkFolders"), "", ...folderScope(report.folders, tools));
  for (const folder of report.folders.items) {
    const { notes, tree, types, title } = folderRows(folder, report, t, field, full);
    lines.push("", "### " + field(folder.path, report.home) + " — " + stats(folder), ...notes, "");
    for (const { label, depth, data, note } of tree) {
      lines.push("  ".repeat(depth) + "- " + label + " — " + stats(data) + (note ? " · " + note : ""));
    }
    lines.push("", "**" + title + "**");
    for (const { label, data } of types) lines.push("- " + label + " — " + stats(data));
  }
}

export function linkSummary(report, tools, full = false) {
  const { t, formatBytes, formatDate } = tools;
  const { system, home } = report;
  const lines = ["# Treex · " + t("smartLinks") + " · " + field(report.name), "",
    "macOS " + field(system.macOS) + " · " + field(system.cpu) + " · " + field(system.arch) +
      " · RAM " + (system.ram ? formatBytes(system.ram) : t("unknown")),
    t("volumeFormat") + " · " + field(system.filesystem || t("unknown")),
    t("linkSizeSource", { date: formatDate(report.scanned_at) }),
    t("checkedAt", { date: formatDate(report.checked_at) }),
    "Bundle ID · " + field(report.bundle_id) + (report.version ? " · " + t("linkVersion", { version: field(report.version) }) : "")];
  if (report.developer_key) lines.push(t("linkDeveloper") + " · " + field(report.developer_key));
  for (let i = 2; i < lines.length; i++) lines[i] = "- " + lines[i];
  const total = report.total ?? report.items.length;
  const listed = full ? total : individualCount(report);
  const grouped = total - listed;
  const incomplete = listed > report.items.length || (report.total == null && report.next_offset != null);
  lines.push("", t(full ? "linkFullMode" : "linkCompactMode") + " · " +
    t(incomplete ? "linkIncomplete" : "linkReportAll", { count: countText(total) }));
  if (grouped) {
    lines.push("", t("linkCounts", { listed: countText(listed), grouped: countText(grouped) }), "", t("linkCompactHint"));
  }
  lines.push("", t("linkReportGuide"));

  function emit(tree, depth) {
    const prefix = "  ".repeat(depth) + "- ";
    for (const [part, entry] of tree.children) {
      let path = part;
      let branch = entry;
      while (!branch.nodes && branch.children.size === 1) {
        const [name, child] = branch.children.entries().next().value;
        path += "/" + name;
        branch = child;
      }
      if (!branch.nodes) lines.push(prefix + field(path + "/"));
      for (const { item, referenced } of branch.nodes || []) {
        const details = [field(path), size(item, tools)];
        if (item.version) details.push(field(item.version));
        if (item.bundle_id && item.bundle_id !== report.bundle_id) details.push(field(item.bundle_id));
        details.push(t(shortReasons[item.reason] || reasons[item.reason], { vendor: report.developer_key }));
        if (referenced) details.push(t("linkTarget"));
        if (item.points_to) details.push("→ " + field(item.points_to, home));
        if (item.service) details.push(field(service(item, home), home));
        if (item.package) details.push(t(stateKey[item.package.state]));
        lines.push(prefix + details.join(" · "));
        if (item.package) {
          const rows = packageRows(item.package, tools, value => field(value, home));
          for (let i = 0; i < rows.length; i += 2) {
            lines.push("  " + prefix + rows.slice(i, i + 2).map(([label, value]) => label + " · " + value).join("  |  "));
          }
        }
      }
      if (branch.children.size) emit(branch, depth + 1);
    }
  }

  for (const [key, roots] of sections({ ...report, items: report.items.slice(0, listed) })) {
    lines.push("", "## " + heading(key, roots, t));
    emit(pathTree(roots, home), 0);
    if (key === "application" && report.folders?.items.length) folderSummary(lines, report, tools, full);
  }
  if (grouped) {
    lines.push("", "## " + t("linkGrouped") + " · " + countText(grouped));
    for (const group of report.groups) {
      lines.push("- " + field(group.path, home) + " · " + t("linkGroupCount", { count: countText(group.count) }),
        ...groupDetails(group, report, t).map(text => "  - " + text));
    }
  }
  if (report.coverage) {
    lines.push("", "## " + t("linkCoverage"),
      ...checkLines(report.coverage, tools, value => field(value, home)).map(line => "- " + line));
  }
  lines.push("", "## " + t("linkSkipped") + " · " + report.skipped.length,
    ...report.skipped.map(path => "- " + field(path, home)));
  return lines.join("\n");
}
