import { $ } from "../ui/dom.js";
import { folder } from "../ui/nodes.js";

export function createViews({
  getMeta, renderIndexState, savePreferences, viewport, nav, canvas, inspector, discovery,
  overview, applications, historyPanel, snapshots, reviewTools, appLinks,
}) {
  const discoveryPanel = $("discovery");
  let currentView = "overview";
  let showDetails = !matchMedia("(max-width: 760px)").matches;

  function setView(view) {
    if (!discoveryPanel.hidden) discovery.close(false);
    currentView = view;
    const showTree = view === "tree";
    for (const id of ["tree-toolbar", "viewport"]) $(id).hidden = !showTree;
    updateInspector();
    $("overview").hidden = view !== "overview";
    $("welcome").hidden = true;
    $("applications").hidden = view !== "apps";
    $("history").hidden = view !== "history";
    $("generated").hidden = view !== "generated";
    $("review").hidden = view !== "review";
    for (const control of $("views").querySelectorAll("[data-view]")) {
      if (control.dataset.view === view) control.setAttribute("aria-current", "page");
      else control.removeAttribute("aria-current");
    }
    discovery.renderScope();
    reviewTools.open(view === "history" && snapshots.space ? "space" : view);
    if (!getMeta()) overview.render();
    renderIndexState();
  }

  function updateInspector() {
    const visible = currentView === "tree" && showDetails && discoveryPanel.hidden;
    const wasVisible = !$("inspector").hidden;
    if (wasVisible !== visible) {
      $("inspector").hidden = !visible;
      if (!visible) inspector.invalidate();
      else if (nav.selection) inspector.refresh();
    }
    $("details-toggle").setAttribute("aria-pressed", String(visible));
  }

  $("details-toggle").onclick = () => {
    if (!discoveryPanel.hidden) {
      showDetails = true;
      discovery.close(false);
    } else {
      showDetails = !showDetails;
      updateInspector();
    }
    savePreferences();
  };

  async function openResult(item, isFolder = folder(item)) {
    setView("tree");
    const result = !isFolder && item.parent_id !== null ? item : null;
    const id = result ? item.parent_id : item.id;
    await nav.open(id, result);
    if (window.matchMedia("(max-width: 550px)").matches && nav.tree?.node.id === id) viewport.scrollIntoView();
  }

  $("views").addEventListener("click", (event) => {
    const mode = event.target.closest("[data-find]")?.dataset.find;
    if (mode) return discovery.open(mode);
    const view = event.target.closest("[data-view]")?.dataset.view;
    if (!view) return;
    setView(view);
    if (view === "overview") overview.load();
    if (view === "tree" && !nav.tree) nav.navigate(getMeta().root_id);
    if (view === "history") {
      if (!getMeta() && !snapshots.active && !snapshots.space) snapshots.open();
      else historyPanel.load();
    }
    if (view === "apps" && applications.empty) applications.load();
  });
  $("overview-measure").addEventListener("click", () => {
    const selected = snapshots.space;
    setView("history");
    if (!selected) $("space-scans").click();
    $("space-scans").focus();
  });

  document.addEventListener("keydown", (event) => {
    if (event.defaultPrevented || document.querySelector("dialog[open], :popover-open") || appLinks?.open || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key === "Escape" && !discoveryPanel.hidden) {
      event.preventDefault();
      discovery.close();
      return;
    }
    if (event.target.closest("input, select, textarea, [contenteditable]")) return;
    if (event.key === "/" && getMeta()) {
      event.preventDefault();
      discovery.open("search");
    } else if (nav.tree && currentView === "tree" && ["+", "=", "-", "0"].includes(event.key)) {
      event.preventDefault();
      if (event.key === "0") canvas.fit();
      else canvas.zoom(event.key === "-" ? .8 : 1.25);
    }
  });

  return {
    get current() { return currentView; },
    getDetails: () => showDetails,
    setDetails: value => { showDetails = value; },
    setView, openResult, updateInspector,
    find() {
      if (discoveryPanel.hidden || discovery.mode !== "search") discovery.open("search");
      $("search-query").focus();
      $("search-query").select();
    },
  };
}
