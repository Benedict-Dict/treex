import { addMenu, renderRows } from "../ui/controls.js";
import { COMPUTER_ROOT, MIB, unavailable } from "../shared/format.js";

export function createDiscovery({
  api, t, element, nativeMac, getMeta, currentNode, pathFor, openResult, updateInspector, fileActions,
  formatCount, formatDate, formatDetailSize,
}) {
  const $ = id => document.getElementById(id);
  const discoveryPanel = $("discovery");
  let discoveryMode = "search";
  let discoveryItems = [];
  let discoveryOffset = null;
  let discoveryState = "idle";
  let discoveryError = null;
  let discoveryVersion = 0;
  let searchTimer;
  let searchScope = null;

  function renderSearchScope() {
    const current = $("scope-current");
    const node = currentNode();
    const expandedBundle = node?.type === "bundle" && node.has_children;
    current.disabled = !expandedBundle && (node?.type !== "dir" || node.path === COMPUTER_ROOT);
    current.hidden = current.disabled;
    const sameFolder = !!searchScope && !current.disabled && searchScope.id === node.id;
    current.setAttribute("aria-pressed", String(sameFolder));
    $("scope-all").setAttribute("aria-pressed", String(!searchScope));
    $("scope-path").textContent = searchScope
      ? (sameFolder ? "" : t("pinnedScope") + " · ") + searchScope.path : "";
  }

  function searchParameters() {
    const params = {};
    const query = $("search-query").value.trim();
    if (query) params.q = query;
    if (searchScope?.id) params.folder = searchScope.id;
    if ($("search-type").value) params.type = $("search-type").value;
    if ($("search-min-size").valueAsNumber > 0) params.min_size = Math.ceil($("search-min-size").valueAsNumber * MIB);
    for (const [id, key, nextDay] of [["search-from", "modified_after", 0], ["search-to", "modified_before", 1]]) {
      if (!$(id).value) continue;
      const date = new Date($(id).value + "T00:00:00");
      date.setDate(date.getDate() + nextDay);
      params[key] = Math.max(0, Math.floor(date.getTime() / 1000));
    }
    return params;
  }

  function renderDiscovery(append = false) {
    const meta = getMeta();
    const heading = { search: "search", size: "largest", age: "oldest", errors: "errorReport" };
    $("discovery-title").textContent = t(heading[discoveryMode]);
    const searching = discoveryMode === "search";
    $("search-query").hidden = $("search-controls").hidden = !searching;
    $("discovery-title").hidden = discoveryMode !== "errors";
    $("discovery-modes").hidden = discoveryMode === "errors";
    $("discovery-modes").value = discoveryMode;
    if (searching) renderSearchFilters();
    const stateLabel = { idle: "", pending: "pending", empty: "noResults", failed: discoveryError || "requestError" }[discoveryState];
    $("discovery-status").textContent = stateLabel ? t(stateLabel) : "";
    if (discoveryMode === "errors" && discoveryState === "ready" && meta.access_error_count) {
      const hint = nativeMac ? "macAppAccessHint" : meta.platform === "darwin" ? "macAccessHint" : "accessHint";
      $("discovery-status").textContent = t(hint, { count: formatCount(meta.access_error_count) });
    }
    $("discovery-more").hidden = discoveryOffset === null || discoveryState === "pending";
    renderRows($("discovery-results"), discoveryItems, item => {
      const button = element("button", "discovery-item");
      button.type = "button";
      const value = discoveryMode === "age" && !unavailable(item)
        ? formatDate(item.modified) : formatDetailSize(item, "size_total");
      const path = element("span", "result-path search-path");
      const parent = item.path?.endsWith(item.name) && item.name ? item.path.slice(0, -item.name.length) : "";
      path.append(element("bdi", "", parent || item.path));
      button.append(element("strong", "", item.name), element("span", "result-value", value), path);
      if (discoveryMode === "errors") button.append(element("span", "result-error", item.error));
      button.addEventListener("click", () => openResult(item));
      const row = element("div", "result-row");
      row.append(button);
      if (item.path && item.path !== COMPUTER_ROOT) {
        button.title = item.path;
        addMenu(row, t("rowActions", item), fileActions(item));
      }
      return row;
    }, append);
  }

  async function loadDiscovery(offset = 0) {
    clearTimeout(searchTimer);
    const version = ++discoveryVersion;
    if (!offset) {
      discoveryItems = [];
      discoveryOffset = null;
      $("discovery-scroll").scrollTop = 0;
    }
    const params = { offset };
    if (discoveryMode === "search") {
      const filters = searchParameters();
      const invalid = ["search-min-size", "search-from", "search-to"].some((id) => !$(id).validity.valid)
        || (filters.modified_after != null && filters.modified_before != null && filters.modified_after >= filters.modified_before);
      if (invalid || (searchScope && searchScope.id === null) || !Object.keys(filters).length) {
        discoveryState = invalid || searchScope ? "failed" : "idle";
        discoveryError = invalid ? "searchInvalidFilters" : "node_missing";
        renderDiscovery();
        return;
      }
      Object.assign(params, filters);
      if ($("search-sort").value) params.sort = $("search-sort").value;
    }
    discoveryState = "pending";
    discoveryError = null;
    renderDiscovery(offset > 0);
    try {
      const mode = discoveryMode;
      const path = ["search", "errors"].includes(mode) ? mode : "rank";
      if (path === "rank") params.by = mode;
      const page = await api(path, params);
      if (discoveryVersion !== version || discoveryPanel.hidden) return;
      discoveryItems.push(...page.items);
      discoveryOffset = page.next_offset;
      discoveryState = discoveryItems.length ? "ready" : "empty";
    } catch (error) {
      if (discoveryVersion !== version || discoveryPanel.hidden) return;
      discoveryState = "failed";
      discoveryError = error.code;
    }
    renderDiscovery(offset > 0);
  }

  function openDiscovery(mode, focus = true) {
    if (!getMeta()) return;
    clearTimeout(searchTimer);
    discoveryMode = mode;
    discoveryPanel.hidden = false;
    updateInspector();
    $("open-discovery").setAttribute("aria-expanded", "true");
    renderSearchScope();
    loadDiscovery();
    if (!focus) return;
    if (mode === "search") $("search-query").focus();
    else $("discovery-close").focus();
  }

  function closeDiscovery(focus = true) {
    discoveryPanel.hidden = true;
    discoveryItems = [];
    $("discovery-results").replaceChildren();
    updateInspector();
    $("open-discovery").setAttribute("aria-expanded", "false");
    ++discoveryVersion;
    clearTimeout(searchTimer);
    if (focus) $("open-discovery").focus();
  }

  $("open-discovery").addEventListener("click", () => {
    if (discoveryPanel.hidden || discoveryMode !== "search") openDiscovery("search");
    else closeDiscovery();
  });
  $("errors").addEventListener("click", () => openDiscovery("errors"));
  $("discovery-close").addEventListener("click", closeDiscovery);
  $("discovery-modes").onchange = event => openDiscovery(event.target.value, false);
  $("discovery-more").addEventListener("click", () => loadDiscovery(discoveryOffset));
  function renderSearchFilters() {
    const labels = [];
    if ($("search-type").value) labels.push($("search-type").selectedOptions[0].textContent);
    const minimum = $("search-min-size");
    if (minimum.valueAsNumber > 0) labels.push("≥ " + minimum.value + " " + t("mib"));
    for (const [id, label] of [["search-from", "modifiedFrom"], ["search-to", "modifiedTo"]]) {
      if ($(id).value) labels.push(t(label) + " " + $(id).value);
    }
    if ($("search-sort").value) labels.push($("search-sort").selectedOptions[0].textContent);
    $("search-summary").textContent = labels.join(" · ");
    $("active-search").hidden = !searchScope && !labels.length &&
      !$("search-controls").querySelector("input:invalid, input:out-of-range");
  }

  function queueSearch() {
    ++discoveryVersion;
    // The old continuation offset is invalid as soon as the query changes.
    discoveryOffset = null;
    $("discovery-more").hidden = true;
    renderSearchFilters();
    clearTimeout(searchTimer);
    searchTimer = setTimeout(loadDiscovery, 220);
  }
  $("search-controls").addEventListener("input", queueSearch);
  $("search-query").addEventListener("input", queueSearch);
  $("search-reset").onclick = () => {
    for (const field of $("search-controls").querySelectorAll("input, select")) field.value = "";
    searchScope = null;
    renderSearchScope();
    $("search-query").focus();
    loadDiscovery();
  };
  $("scope-current").addEventListener("click", () => {
    const node = currentNode();
    if (!node) return;
    searchScope = { id: node.id, path: node.path, path_bytes: node.path_bytes };
    renderSearchScope();
    loadDiscovery();
  });
  $("scope-all").addEventListener("click", () => {
    searchScope = null;
    renderSearchScope();
    loadDiscovery();
  });

  return {
    open: openDiscovery, close: closeDiscovery, renderScope: renderSearchScope,
    get mode() { return discoveryMode; },
    render() {
      if (!discoveryPanel.hidden) renderDiscovery();
    },
    reload() {
      if (!discoveryPanel.hidden) return loadDiscovery();
    },
    indexChanged() {
      clearTimeout(searchTimer);
      ++discoveryVersion;
      discoveryItems = [];
      discoveryOffset = null;
      discoveryState = "idle";
      if (searchScope) searchScope.id = null;
      return searchScope;
    },
    async restoreScope(scope) {
      if (!scope || scope !== searchScope) return;
      const route = await pathFor(scope);
      if (scope !== searchScope) return;
      const node = route.at(-1);
      scope.id = node.path === scope.path && node.path_bytes === scope.path_bytes ? node.id : null;
      renderSearchScope();
    },
  };
}
