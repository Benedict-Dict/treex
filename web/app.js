import { createNavigation } from "./tree/navigation.js";
import { createPreferences } from "./views/preferences.js";
import { createViewport } from "./tree/viewport.js";
import { createScans } from "./views/scans.js";
import { createDiscovery } from "./views/discovery.js";
import { createHistory } from "./views/history.js";
import { createTreeSource } from "./tree/model.js";
import { installCommands } from "./ui/commands.js";
import { installControls } from "./ui/controls.js";
import { createReports } from "./services/reports.js";
import { createSnapshots } from "./views/snapshots.js";
import { createReviewTools } from "./views/review.js";
import { createClient } from "./services/client.js";
import { $, action, element } from "./ui/dom.js";
import { createFileActions } from "./ui/file-actions.js";
import { createOverview } from "./views/overview.js";
import { createApplications } from "./views/applications.js";
import { createInspector } from "./views/inspector.js";
import { createTreeRenderer } from "./views/tree.js";
import { createIndexSession } from "./app/index-session.js";
import { createLanguage } from "./app/language.js";
import { createViews } from "./app/views.js";

const viewport = $("viewport");
const world = $("world");
const language = createLanguage();
const {
  t, formatBytes, measuredSize, formatDetailSize, formatDate, formatCount, nodeName, itemLabel,
} = language;
const getMeta = () => indexSession.meta;
const getView = () => views.current;
const generation = () => getMeta()?.scanned_at;
const showNotice = (...args) => indexSession.showNotice(...args);
const openResult = (...args) => views.openResult(...args);
const { desktop, nativeMac, api, pathFor, copyText } = createClient(getMeta);
const treeSource = createTreeSource(api);

function setLanguage(value) {
  language.setLanguage(value);
  indexSession.renderIndexState();
  indexSession.renderNotice();
  discovery.renderScope();
  scans.render();
  renderTreeAndDiscovery();
}

function renderTreeAndDiscovery() {
  overview.render();
  applications.render();
  snapshots.render();
  historyPanel.render();
  reviewTools.render();
  discovery.render();
  appLinks?.update();
  if (nav.tree) {
    renderTree();
    inspector.refresh();
  }
}

const appLinks = nativeMac ? (await import("./macos/app-links.js")).createAppLinks({
  api, t, element, formatBytes, copyText, action, formatDate, generation,
}) : null;
$("views").querySelector('[data-view="apps"]').hidden = !appLinks;

const { fileActions, fileActionStatus } = createFileActions({
  api, t, nativeMac, copyText, getMeta, dismissResult: () => scans.dismissResult(),
  snapshotButton: node => snapshots.button(node), saveButton: item => reviewTools.addButton(item),
});

const copyReport = createReports({ t, copyText, formatDate, getMeta, notify: fileActionStatus });

const snapshots = createSnapshots({
  api, t, action, element, formatBytes, formatDate, generation,
  selectHistory: () => historyPanel.select(),
  showHistory: () => {
    discovery.close();
    views.setView("history");
    $("history").scrollTop = 0;
  },
  start: (expectedGeneration, params) => {
    if (expectedGeneration !== generation()) return fileActionStatus("index_changed");
    return scans.snapshot(params);
  },
});

const reviewTools = createReviewTools({
  snapshots, copyReport,
  api, t, element, action, formatBytes, measuredSize, formatCount, formatDate,
  getMeta, openResult, fileActions, copyPath: copyText, notify: fileActionStatus,
});

const canvas = createViewport({
  viewport, world, getTree: () => nav.tree, selectedId: () => nav.selection?.id,
  renderTree: (...args) => renderTree(...args),
  onDrag: () => inspector.cancelPreview(),
});

const nav = createNavigation({
  api, source: treeSource, canvas, viewport, world, nodeName, element, showNotice,
  generationOfIndex: generation, getFilters: () => preferences.filters,
  onChange(node) {
    inspector.select(node);
    discovery.renderScope();
  },
});

const scans = createScans({
  api, t, formatCount, getMeta, notify: fileActionStatus,
  updateLinks: () => appLinks?.update(), onIndex: () => indexSession.restoreAfterScan(),
  onSnapshot(id) {
    const opening = snapshots.open(id);
    reviewTools.snapshotSaved();
    return opening;
  },
});

const historyPanel = createHistory({
  api, t, element, action, getMeta, formatCount, formatBytes, formatDate, snapshots, reviewTools, copyReport,
});

const discovery = createDiscovery({
  api, t, element, nativeMac, getMeta, pathFor, openResult, updateInspector: () => views.updateInspector(), fileActions,
  currentNode: () => getView() === "tree" && nav.generation === generation() ? nav.tree?.node : null,
  formatCount, formatDate, formatDetailSize,
});

const overview = createOverview({
  api, getMeta, getView, getNotice: () => indexSession.notice, openResult, fileActions, copyReport, nativeMac,
  t, formatBytes, formatCount, formatDate, formatDetailSize, measuredSize,
});
const applications = createApplications({
  api, appLinks, getMeta, openResult, fileActions, t, formatDate, formatDetailSize,
});
const inspector = createInspector({
  nav, canvas, scans, appLinks, getMeta, nodeDetails: treeSource.nodeDetails,
  nodeName, fileActions, copyReport, t, formatCount, formatDate, formatDetailSize,
});
const renderTree = createTreeRenderer({
  nav, canvas, source: treeSource, inspector, getMeta, getView, nodeName, fileActions, fileActionStatus,
  showNotice, t, itemLabel,
  formatCount, formatBytes, formatDetailSize,
});

const indexSession = createIndexSession({
  api, pathFor, nativeMac, t, formatDate, formatCount, getView,
  viewport, nav, inspector, discovery, reviewTools, overview, applications, snapshots, historyPanel, scans,
});
const views = createViews({
  getMeta, renderIndexState: indexSession.renderIndexState, savePreferences: () => preferences.save(),
  viewport, nav, canvas, inspector, discovery, overview, applications, historyPanel, snapshots, reviewTools, appLinks,
});

const preferences = createPreferences({
  desktop, setLanguage, getDetails: views.getDetails, setDetails: views.setDetails,
  onUnits(base) {
    language.setSizeBase(base);
    renderTreeAndDiscovery();
  },
  onFilters(full) {
    const meta = getMeta();
    if (nav.tree && nav.generation === meta.scanned_at) nav.navigate(nav.tree.node.id, { full });
    else if (!nav.tree && meta && getView() === "tree") nav.navigate(meta.root_id, { full });
  },
  onColor() { if (nav.tree) renderTree(); },
});
installControls();
const initial = await preferences.restore();
language.setSizeBase(initial.sizeBase);
installCommands({
  bridge: nativeMac ? desktop : null, pan: canvas.pan, zoom: canvas.zoom,
  find: views.find,
});
setLanguage(initial.language);
api("version").then(({ version }) => { $("app-version").textContent = `Treex ${version}`; })
  .catch(error => console.warn("Could not read the Treex version", error));
await indexSession.start();
