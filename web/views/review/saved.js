import { addMenu } from "../../ui/controls.js";
import { $ } from "../../ui/dom.js";
import { createList } from "./list.js";

const itemStates = {
  available: "reviewAvailable", changed: "reviewChanged", unchanged: "reviewUnchanged", missing: "reviewMissing",
  unavailable: "reviewPathUnavailable", unverified: "reviewUnverified",
};

export function createSavedPaths(tools, isVisible) {
  const {
    snapshots, copyReport, api, t, element, action, measuredSize, formatCount, formatDate,
    getMeta, openResult, fileActions, copyPath, notify,
  } = tools;
  const expanded = new Set();

  function addButton(params) {
    const generation = getMeta()?.scanned_at;
    const button = action(t("reviewAdd"), async () => {
      if (generation !== getMeta()?.scanned_at) {
        notify("index_changed");
        return;
      }
      button.disabled = true;
      try {
        const reply = await api("review/add", params, "POST");
        button.textContent = t("reviewInList");
        button.dataset.saved = "true";
        notify(reply.added ? "reviewAdded" : "reviewAlreadyAdded");
        invalidateReview("add");
      } catch (error) {
        button.disabled = false;
        notify(error.code || "reviewUnavailable");
      }
    });
    button.classList.add("review-add");
    return button;
  }

  // The same facts and timestamps appear on screen and in the copied report.
  function reviewFacts(item) {
    const folder = ["dir", "bundle"].includes(item.type);
    const indexDate = getMeta() && (item.node?.indexed_at ?? getMeta().scanned_at);
    const saved = [t("reviewSavedAt", { date: formatDate(item.added_at) }),
      item.indexed_at ? t("indexTitle", { date: formatDate(item.indexed_at) }) : t("reviewLegacy"),
      measuredSize(item.size, item.partial)];
    if (item.file_count != null) saved.push(t("fileCount") + " " + formatCount(item.file_count));
    const facts = [saved.join(" · ")];
    if (indexDate && indexDate !== item.indexed_at) {
      const current = [t("indexTitle", { date: formatDate(indexDate) }),
        item.node ? measuredSize(item.indexed_size, item.node.partial) : t("reviewNotIndexed")];
      if (folder && item.indexed_size != null && item.node.file_count != null) {
        current.push(t("fileCount") + " " + formatCount(item.node.file_count));
      }
      facts.push(current.join(" · "));
    }
    const check = [t(itemStates[item.state])];
    if (item.checked_at) check.unshift(t("reviewCheckedAt", { date: formatDate(item.checked_at) }));
    if (folder && item.checked_at) check.push(t("reviewNoTraversal"));
    if (!folder && item.current_size != null) check.push(measuredSize(item.current_size));
    facts.push(check.join(" · "));
    if (item.snapshot) {
      const snapshot = [t("reviewSnapshot", { date: formatDate(item.snapshot_at) }), measuredSize(item.snapshot_size)];
      if (item.snapshot_unavailable) snapshot.push(t("snapshotPartial", { count: item.snapshot_unavailable }));
      facts.push(snapshot.join(" · "));
    }
    return facts;
  }

  function reviewRow(item) {
    const row = element("article", "review-item");
    const body = element("div", "saved-details");
    const indexed = item.node && getMeta();
    const separator = item.path.startsWith("/") ? "/" : "\\";
    const name = item.path.slice(item.path.lastIndexOf(separator) + 1) || item.path;
    const path = indexed ? action(name, () => openResult(item.node)) : element("strong", "", name);
    path.className = "saved-path";
    path.title = item.path;
    if (indexed) path.setAttribute("aria-label", t("reviewInTree") + " · " + item.path);
    const value = indexed ? item.indexed_size : item.size;
    const partial = indexed ? item.node.partial : item.partial;
    const size = element("div", "saved-size", measuredSize(value, partial));
    size.append(element("span", "", t(indexed ? "reviewIndexSize" : "reviewSavedSize")));
    const location = element("div", "saved-location");
    const fullPath = element("bdi", "", item.path);
    location.append(fullPath);
    location.title = item.path;
    const details = element("details", "saved-facts");
    details.open = expanded.has(item.id);
    details.ontoggle = () => {
      if (!details.isConnected) return;
      if (details.open) expanded.add(item.id);
      else expanded.delete(item.id);
    };
    const status = [
      !indexed && getMeta() ? t("reviewNotIndexed") : null,
      t(itemStates[item.state]), item.checked_at ? formatDate(item.checked_at) : null,
      item.snapshot ? t("reviewHasSnapshot") : null,
      item.snapshot_unavailable ? t("linkPartial") : null,
    ].filter(Boolean);
    const summary = element("summary", "", t("moreDetails"));
    summary.append(element("span", "", " · " + status.join(" · ")));
    details.append(summary);
    for (const fact of reviewFacts(item)) details.append(element("p", "result-value", fact));
    if (item.snapshot) details.append(action(t("snapshotShow"), () => snapshots.open(item.snapshot)));
    body.append(path, size, location, details);
    row.append(body);
    const controls = item.node && getMeta() ? fileActions(item.node, false) : element("div", "result-actions");
    if (item.node && getMeta()) {
      controls.prepend(action(t("reviewInTree"), () => openResult(item.node)));
    } else {
      controls.append(action(t("copyPath"), async () => {
        try {
          await copyPath(item.path);
          notify("pathCopied");
        } catch {
          notify("copyFailed");
        }
      }));
    }
    if (item.snapshot) {
      controls.append(action(t("snapshotShow"), () => snapshots.open(item.snapshot)));
    }
    const remove = action(t("reviewRemove"), async () => {
      remove.disabled = true;
      try {
        await api("review/remove", { id: item.id }, "POST");
        expanded.delete(item.id);
        invalidateReview("remove");
      } catch (error) {
        remove.disabled = false;
        notify(error.code || "reviewUnavailable");
      }
    });
    controls.append(remove);
    addMenu(row, t("rowActions", item), controls);
    return row;
  }

  const recheck = $("review-recheck");
  const list = createList("review", tools, {
    row: reviewRow,
    status({ error, rows, checking }, busy) {
      recheck.disabled = !!busy || !rows.length;
      return error ? t(error) : busy ? t(checking ? "reviewChecking" : "pending")
        : !rows.length ? t("reviewEmpty") : t("reviewScope");
    },
    copy(items, more) {
      const rows = items.map(item => [item.path, ...reviewFacts(item)]);
      copyReport("reviewSaved", rows, { more, notes: [] });
    },
  });

  function invalidateReview(reason) {
    if (reason === "remove") {
      for (const button of document.querySelectorAll(".review-add[data-saved]")) {
        delete button.dataset.saved;
        button.textContent = t("reviewAdd");
        button.disabled = false;
      }
    }
    list.reset(false);
    if (isVisible()) return list.load();
  }

  recheck.addEventListener("click", async () => {
    if (recheck.disabled) return;
    list.setChecking(true, null);
    let error;
    try {
      await api("review/check", null, "POST");
      await invalidateReview("check");
    } catch (failure) {
      error = failure.code || "reviewUnavailable";
    } finally {
      list.setChecking(false, error);
    }
  });

  return { ...list, addButton, snapshotSaved: () => invalidateReview("snapshot") };
}
