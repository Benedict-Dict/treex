// Both native menu commands and shortcuts follow the enabled state of the
// existing controls. A menu command is rechecked when it reaches the page.
export function installCommands({ bridge, find, pan, zoom }) {
  const $ = id => document.getElementById(id);
  const viewport = $("viewport");
  const views = [...$("views").querySelectorAll("[data-view]")];
  const targets = {
    settings: "preferences-open", sidebar: "sidebar-toggle", details: "details-toggle",
    find: "open-discovery", back: "back", zoomIn: "zoom-in", zoomOut: "zoom-out", fit: "zoom-fit",
    cancel: "cancel-scan",
  };
  function button(command) {
    if (command === "parent") return $("breadcrumbs").querySelector("button.crumb:last-of-type");
    if (command === "summary") return document.querySelector(".primary-view:not([hidden]) .report-heading button[id$='-copy']");
    if (command === "scan") return $("welcome").hidden ? $("refresh") : $("first-scan");
    return targets[command] ? $(targets[command]) : views.find(item => item.dataset.view === command);
  }
  const inputSelector = "input, select, textarea, [contenteditable]";
  function available(item) {
    return item && !item.disabled && !item.closest("[hidden]");
  }
  function editing() {
    return document.activeElement?.closest(inputSelector);
  }
  function invoke(command) {
    const item = button(command);
    if (!available(item) || document.querySelector("dialog[open]")) return false;
    if (command === "parent" && editing()) return false;
    document.querySelector(".popup:popover-open")?.hidePopover();
    if (command === "find") find();
    else item.click();
    return true;
  }

  document.addEventListener("keydown", event => {
    if (event.defaultPrevented || event.isComposing || event.repeat && event.code === "Period") return;
    const mod = event.metaKey || event.ctrlKey;
    const inField = event.target.closest(inputSelector);
    let command;
    if (mod && !event.altKey) {
      if (event.code === "KeyF" && !event.shiftKey) command = "find";
      else if (event.code === "Comma" && !event.shiftKey) command = "settings";
      else if (event.code === "Period" && !event.shiftKey) command = "cancel";
      else if (!inField) {
        command = { Equal: "zoomIn", NumpadAdd: "zoomIn", Minus: "zoomOut", NumpadSubtract: "zoomOut",
          Digit0: "fit", Numpad0: "fit", KeyI: "details", BracketLeft: "back", ArrowUp: "parent" }[event.code];
      }
    } else if (event.altKey && !mod && !inField) {
      if (event.code === "ArrowLeft") command = "back";
      if (event.code === "ArrowUp") command = "parent";
    }
    if (command && invoke(command)) event.preventDefault();
  });

  if (!bridge) return;
  document.querySelector('[data-i18n="gesture"]').dataset.i18n = "trackpad";
  window.treexCommand = invoke;
  window.treexGesture = (dx, dy, factor, x, y) => {
    if (viewport.hidden || document.querySelector("dialog[open], :popover-open")) return;
    if (factor !== 1) zoom(factor, x, y, false);
    else pan(dx, dy);
  };
  const commands = [...Object.keys(targets), "summary", "scan", "parent", ...views.map(item => item.dataset.view)];
  let previous;
  function sync() {
    const dialog = document.querySelector("dialog[open]");
    const inField = editing();
    const state = {
      language: document.documentElement.lang,
      enabled: dialog ? [] : commands.filter(name => !(name === "parent" && inField) && available(button(name))),
      view: views.find(item => item.hasAttribute("aria-current"))?.dataset.view,
      expanded: $("sidebar-toggle").getAttribute("aria-expanded") === "true",
      details: !$("inspector").hidden,
      first: $("location").hidden,
    };
    if (!viewport.hidden && !dialog && !document.querySelector(":popover-open")) {
      const { x, y, width, height } = viewport.getBoundingClientRect();
      state.canvas = [x, y, width, height];
    }
    const value = JSON.stringify(state);
    if (value === previous) return;
    previous = value;
    bridge.postMessage({ method: "PUT", target: "/window", state }).catch(() => { previous = null; });
  }
  // No scan progress, paths, or file metadata are sent to the window.
  const observer = new MutationObserver(sync);
  observer.observe(document.documentElement, { subtree: true, attributes: true,
    attributeFilter: ["hidden", "disabled", "open", "lang", "aria-current", "aria-expanded"] });
  observer.observe($("breadcrumbs"), { childList: true });
  new ResizeObserver(sync).observe(viewport);
  document.addEventListener("toggle", sync, true);
  for (const event of ["focusin", "focusout"]) {
    document.addEventListener(event, e => {
      if (e.target.closest(inputSelector)) queueMicrotask(sync);
    });
  }
  sync();
}
