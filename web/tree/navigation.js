import { branch } from "./model.js";
import { COMPUTER_ROOT } from "../shared/format.js";

export function createNavigation({
  api, source, canvas, viewport, world, nodeName, element, generationOfIndex, getFilters, showNotice, onChange,
}) {
  const $ = id => document.getElementById(id);
  const { nodeDetails, loadBranch } = source;
  const back = $("back");
  const breadcrumbs = $("breadcrumbs");

  let tree = null;
  let viewGeneration = null;
  let selection = null;
  let navigation = 0;
  let trail = [];

  function rememberView() {
    const history = [...trail, {
      id: tree.node.id, tree, selection, ...canvas.capture(),
    }];
    // Retain expanded branches for recent visits only. Older entries still navigate by ID.
    const older = history.length - 17;
    if (older >= 0) history[older] = { id: history[older].id };
    return history;
  }

  async function navigate(id, {
    history = trail, preserveCamera = false, result = null, previous = null, full = false,
  } = {}) {
    const version = ++navigation;
    const filters = getFilters();
    const generation = generationOfIndex();
    const current = () => version === navigation && generation === generationOfIndex();
    const anchorY = tree?.y;
    showNotice();
    viewport.setAttribute("aria-busy", "true");
    back.disabled = true;
    try {
      const [node, path] = await Promise.all([nodeDetails(id), api("path", { id })]);
      if (!current()) return;
      const restore = previous?.tree?.filters === filters && viewGeneration === generation;
      const root = restore ? previous.tree : branch(node, filters);
      if (result) root.reveal = branch(result, filters);
      if (!restore) await loadBranch(root, current);
      if (!current()) return;
      tree = root;
      viewGeneration = generation;
      trail = history;
      selection = restore ? previous.selection : result || node;
      renderBreadcrumbs(path);
      world.hidden = false;
      $("viewport-bar").hidden = false;
      canvas.show(root, { previous: restore ? previous : null, preserveCamera, full, anchorY });
      onChange(selection);
      if (node.error && !root.children.length) showNotice("unknownContents", "partialNode");
    } catch (error) {
      if (version === navigation) showNotice("treeError", error.code || "requestError");
    } finally {
      if (version === navigation) {
        viewport.setAttribute("aria-busy", "false");
        back.disabled = trail.length === 0;
      }
    }
  }

  function goTo(id) {
    if (tree && viewGeneration === generationOfIndex() && id !== tree.node.id) navigate(id, { history: rememberView() });
  }

  function renderBreadcrumbs(path) {
    breadcrumbs.replaceChildren();
    path.forEach((node, index) => {
      if (index) {
        const separator = element("span", "", "›");
        separator.setAttribute("aria-hidden", "true");
        breadcrumbs.append(separator);
      }
      if (index === path.length - 1) {
        const current = element("span", "crumb-current", nodeName(node));
        if (node.path === COMPUTER_ROOT) current.dataset.i18n = "computer";
        current.setAttribute("aria-current", "location");
        breadcrumbs.append(current);
      } else {
        const button = element("button", "crumb", nodeName(node));
        if (node.path === COMPUTER_ROOT) button.dataset.i18n = "computer";
        button.type = "button";
        button.addEventListener("click", () => goTo(node.id));
        breadcrumbs.append(button);
      }
    });
    breadcrumbs.scrollLeft = breadcrumbs.scrollWidth;
  }

  back.addEventListener("click", () => {
    const previous = trail.at(-1);
    if (previous && viewGeneration === generationOfIndex()) navigate(previous.id, { history: trail.slice(0, -1), previous });
  });

  return {
    navigate, goTo,
    get tree() { return tree; },
    get generation() { return viewGeneration; },
    get selection() { return selection; },
    set selection(node) { selection = node; },
    open(id, result) {
      const remember = tree && viewGeneration === generationOfIndex() && tree.node.id !== id;
      return navigate(id, { history: remember ? rememberView() : trail, result });
    },
    indexChanged(keepFolder) {
      ++navigation;
      source.clear();
      trail = [];
      back.disabled = true;
      if (!keepFolder) {
        tree = selection = viewGeneration = null;
        breadcrumbs.replaceChildren();
        world.hidden = true;
        $("viewport-bar").hidden = true;
      }
    },
  };
}
