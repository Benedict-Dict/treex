export async function readPage(report, api, offset, limit) {
  const page = await api("app-links-page", { report: report.report, offset, limit });
  const end = offset + page.items.length;
  if (page.total !== report.total || !page.items.length || end !== Math.min(offset + limit, report.total) ||
      page.items.some((item, index) => item.id !== offset + index) ||
      page.next_offset !== (end < report.total ? end : null)) {
    throw Object.assign(new Error("Stale report"), { code: "index_changed" });
  }
  return page;
}

export async function nextPage(report, api, limit = 60) {
  const offset = report.next_offset;
  if (offset !== report.items.length) throw Object.assign(new Error("Stale report"), { code: "index_changed" });
  const page = await readPage(report, api, offset, limit);
  report.items.push(...page.items);
  report.next_offset = page.next_offset;
}
