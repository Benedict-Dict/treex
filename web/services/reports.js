import { COMPUTER_ROOT } from "../shared/format.js";

// Make each filesystem value a single literal Markdown field.
export function field(value, home) {
  let text = String(value ?? "—");
  if (home && (text === home || text.startsWith(home + "/"))) text = "~" + text.slice(home.length);
  text = text.replace(/[\x00-\x1f\x7f\u2028\u2029]/g, c => JSON.stringify(c).slice(1, -1))
    .replace(/[\u2028\u2029]/g, " ");
  const fence = "`".repeat(1 + Math.max(0, ...(text.match(/`+/g) || []).map(run => run.length)));
  return fence + " " + text + " " + fence;
}

export function createReports({ t, copyText, formatDate, getMeta, notify }) {
  const literal = value => field(value === COMPUTER_ROOT ? t("computer") : value);
  return async function copy(title, rows, { notes = [], more = false, indexed = true } = {}) {
    const meta = getMeta();
    const lines = ["# Treex · " + t(title), t("reportDate", { date: formatDate(Date.now() / 1000) })];
    if (indexed && meta) {
      lines.push(t("indexTitle", { date: formatDate(meta.scanned_at) }));
      if (meta.full_scanned_at && meta.full_scanned_at !== meta.scanned_at) {
        lines.push(t("lastFullScan") + " · " + formatDate(meta.full_scanned_at));
      }
      if (meta.error_count) lines.push(t("errors", { count: meta.error_count }));
    }
    for (const note of notes) if (note) lines.push(literal(note));
    lines.push("", t("reportScope", { count: rows.length }));
    if (more) lines.push(t("reportMore"));
    for (const row of rows) lines.push("- " + row.map(literal).join(" · "));
    try {
      await copyText(lines.join("\n"));
      notify("summaryCopied");
    } catch { notify("summaryFailed"); }
  };
}

export function branchReport(tree, root, visibleDepth, platform, { t, formatDetailSize }) {
  const rows = [];
  let more = false;
  function visit(group, prefix, depth = 0) {
    const item = group.node;
    const separator = platform === "win32" ? "\\" : "/";
    const path = !prefix ? root : prefix === COMPUTER_ROOT ? item.name :
      prefix + (prefix.endsWith(separator) ? "" : separator) + item.name;
    rows.push([path, t(item.type), formatDetailSize(item, "size_total")]);
    if (group.next != null || (depth === visibleDepth && group.children.length)) more = true;
    if (depth >= visibleDepth) return;
    for (const child of group.children) visit(child, path, depth + 1);
    if (group.reveal && !group.children.some(child => child.node.id === group.reveal.node.id)) visit(group.reveal, path, depth + 1);
  }
  visit(tree, "");
  return { rows, more };
}
