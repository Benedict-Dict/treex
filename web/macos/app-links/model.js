export const reasons = {
  bundle: "linkReasonBundle", bundleId: "linkReasonId", name: "linkReasonName",
  service: "linkReasonService", serviceLabel: "linkReasonServiceLabel", shared: "linkReasonShared",
  receipt: "linkReceiptLink", normalized: "linkNormalized", word: "linkWord", vendor: "linkVendor",
  loginItem: "linkLoginItem", alias: "linkAlias", sameBundle: "linkSame",
};
export const shortReasons = { vendor: "linkShortVendor", name: "linkShortName", word: "linkShortWord",
  normalized: "linkShortNormalized", bundleId: "linkShortId" };
export const service = (item, home) => item.service ? [item.service.label, item.service.program && homePath(item.service.program, home),
  item.service.run_at_load && "RunAtLoad"].filter(Boolean).join(" · ") : "";
export const countText = n => String(n).replace(/\B(?=(\d{3})+(?!\d))/g, "\u202f");
export const stateKey = { running: "linkRunning", notFound: "linkNotFound", unknown: "linkRunUnknown" };

export function packageRows(pkg, { t, formatDate }, literal) {
  const unknown = t("linkUnavailable");
  const date = value => value == null ? unknown : formatDate(value);
  const rows = [
    [t("created"), date(pkg.created)], [t("modified"), date(pkg.modified)],
    [t("fileCount"), pkg.file_count == null ? unknown : countText(pkg.file_count)], [t("linkBuild"), pkg.build ? literal(pkg.build) : unknown],
    [t("linkTeam"), pkg.team ? literal(pkg.team) : unknown], [t("linkRecent"), date(pkg.last_used)],
    [t("linkNumAliases"), pkg.links], [t("linkServiceCount"), pkg.services],
    [t("linkAutoCount"), pkg.run_at_load], [t("linkLoginCount"), pkg.login_items],
  ];
  for (const instance of pkg.instances) {
    rows.push([t("linkLaunched"), date(instance.launched)],
      [t("linkProgram"), instance.executable ? literal(instance.executable) : unknown]);
  }
  return rows;
}

export function checkLines(coverage, { t, formatDate }, literal) {
  const c = coverage;
  const lines = [
    t("linkRunCheck") + " · " + (c.running ? formatDate(c.running.checked) : t("linkUnavailable")),
    t("linkSnapshotNote"),
    t("linkIndexRoot") + " · " + (c.root ? literal(c.root) : t("linkUnavailable")) + " · " +
      t("linkIndexErrors", { count: c.errors ?? t("linkUnavailable") }),
    t("linkCheckedLinks", { count: countText(c.links_read), skipped: c.links_unavailable }),
    t("linkCheckedJobs", { count: countText(c.jobs_read), skipped: c.jobs_unavailable }),
    t("linkIndexNote"), t("linkSpotlightNote"), t("linkJobsNote"), t("linkLimits"),
  ];
  if (c.running?.unmatched) lines.splice(1, 0, t("linkUnmatched", { count: c.running.unmatched }));
  return lines;
}
export const homePath = (path, home) => path === home ? "~" : home && path.startsWith(home + "/") ? "~" + path.slice(home.length) : path;
const categoryKey = name => "link" + name[0].toUpperCase() + name.slice(1);

export function sections(report) {
  const groups = new Map();
  const byId = new Map();
  const references = new Set(report.items.map(i => i.points_to).filter(Boolean));
  for (const item of report.items) {
    const node = { item, children: [], referenced: item.package?.links > 0 || references.has(item.path), count: 1 };
    const parent = byId.get(item.parent);
    if (item.id != null) byId.set(item.id, node);
    if (parent) {
      parent.children.push(node);
      continue;
    }
    const key = item.scope || item.category;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(node);
  }
  for (const node of Array.from(byId.values()).reverse()) {
    for (const child of node.children) node.count += child.count;
  }
  const order = ["application", "aliases", "related", "support", "caches", "preferences", "logs", "containers",
    "shared", "savedState", "webData", "scripts", "background", "runtime", "receipts", "vendorMatches",
    "user", "other", "system", "matches", "words"];
  return [...groups].sort(([a], [b]) => order.indexOf(a) - order.indexOf(b));
}

export function heading(key, roots, t) {
  const count = roots.reduce((n, node) => n + node.count, 0);
  return t(key === "application" && roots.length > 1 ? "linkVersions" : categoryKey(key)) + " · " + count;
}

// Group members form a contiguous tail of the same frozen report.
export function individualCount(report) {
  return report.groups?.[0]?.offset ?? report.total ?? report.items.length;
}

export function groupDetails(group, report, t) {
  const reasons = Object.entries(group.reasons).map(([key, n]) =>
    t(shortReasons[key], { vendor: report.developer_key }) + " × " + countText(n));
  const result = [t("linkGroupReason") + " · " + reasons.join(", ")];
  if (group.extensions.length) {
    result.push(t("linkGroupTypes") + " · " +
      group.extensions.map(([ext, n]) => ext + " × " + countText(n)).join(", "));
  }
  return result;
}

export function folderScope(folders, { t, formatBytes }) {
  const notes = [t("linkTreeScope", { size: formatBytes(folders.minimum), depth: folders.depth, limit: folders.child_limit })];
  if (folders.omitted) notes.push(t("linkOtherRoots", { count: countText(folders.omitted) }));
  notes.push(t("linkTreeNote"));
  return notes;
}

// Keep the no-extension bucket separate even when compacting the tail by size.
export function folderRows(folder, report, t, literal, full) {
  const notes = [t(reasons[folder.reason], { vendor: report.developer_key })];
  if (folder.issues) notes.push(t("linkTreeErrors", { count: countText(folder.issues) }));
  const tree = [];
  function visit(node, depth) {
    for (const child of node.children) {
      const flags = [];
      if (child.partial && child.size_total == null) flags.push(t("linkPartial"));
      if (child.omitted) flags.push(t("linkOtherChildren", { count: countText(child.omitted) }));
      tree.push({ label: literal(child.name + "/"), depth, data: child, note: flags.join(" · ") });
      visit(child, depth + 1);
    }
    if (node.direct) tree.push({ label: t("linkDirect"), depth, data: node.direct, direct: true });
  }
  visit(folder, 0);
  if (folder.omitted) notes.push(t("linkOtherChildren", { count: countText(folder.omitted) }));
  const types = [];
  const other = { file_count: 0, size_total: 0 };
  let count = 0;
  let named = 0;
  for (const data of folder.extensions) {
    count += data.file_count;
    if (data.extension === null || (!full && named >= 6 && data.extension)) {
      other.file_count += data.file_count;
      other.size_total += data.size_total;
    } else {
      if (data.extension) named++;
      types.push({ label: data.extension ? literal(data.extension) : t("linkNoSuffix"), data });
    }
  }
  if (other.file_count) types.push({ label: t("linkOtherTypes"), data: other });
  return { notes, tree, types, title: t("linkTypes", { count: countText(count), total: countText(folder.file_count) }) };
}
