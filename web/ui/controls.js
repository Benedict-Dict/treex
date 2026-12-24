const paths = {
  overview: "M3 3h7v10H3z M14 3h7v6h-7z M3 17h7v4H3z M14 13h7v8h-7z",
  tree: "M3 9h6v6H3z M15 3h6v6h-6z M15 15h6v6h-6z M9 12h3 M15 6h-3v12h3",
  apps: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  history: "M3 5v5h5 M3 10a9 9 0 1 1 1 7 M12 7v5l3 2",
  saved: "M6 4q0-1 1-1h10q1 0 1 1v17l-6-4-6 4Z",
  projects: "M2 7V5q0-1 2-1h5l3 3h8q2 0 2 2v9q0 2-2 2H4q-2 0-2-2V7Z M9 11l-2 2 2 2 M15 11l2 2-2 2",
  largest: "M4 5h16M4 10h12M4 15h8M4 20h4",
  age: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 7v5l4 2",
  preferences: "M3 6h4m4 0h10M3 12h11m4 0h3M3 18h4m4 0h10 M7 6a2 2 0 1 0 4 0 2 2 0 1 0-4 0 M14 12a2 2 0 1 0 4 0 2 2 0 1 0-4 0 M7 18a2 2 0 1 0 4 0 2 2 0 1 0-4 0",
  sidebar: "M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2Z M9 4v16",
  search: "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0 M15 15l6 6",
  rescan: "M20 3v6h-6M4 21v-6h6 M20 9A8.5 8.5 0 0 0 4 8 M4 15a8.5 8.5 0 0 0 16 1",
  close: "M6 6l12 12M6 18 18 6",
  back: "M15 5l-7 7 7 7",
  filter: "M3 6h18M6 12h12M9 18h6",
  display: "M2 12Q12-4 22 12 12 28 2 12Z M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  info: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 11v5m0-9v.5",
};

// One list item owns one child element. Keep previous pages (and their focus,
// scroll position and menu state) while a continuation is loading.
export function renderRows(container, items, render, append = false) {
  const start = append ? container.childElementCount : 0;
  const rows = document.createDocumentFragment();
  for (let i = start; i < items.length; i++) rows.append(render(items[i]));
  if (!append) container.replaceChildren(rows);
  else if (start < items.length) container.append(rows);
}

// Comparisons use the same columns and values on screen and in the clipboard.
export function comparisonTable(columns, rows, element) {
  const table = element("table", "history-table");
  const header = table.createTHead().insertRow();
  columns.forEach((label, index) => {
    const th = element("th", index ? "history-size" : "", label);
    th.scope = "col";
    header.append(th);
  });
  const body = table.createTBody();
  for (const values of rows) {
    const row = body.insertRow();
    values.forEach((value, i) => row.append(element("td", i ? "history-value" : "history-path", value)));
  }
  const wrap = element("div", "history-table-wrap");
  wrap.append(table);
  return wrap;
}

export function installControls() {
  const ns = "http://www.w3.org/2000/svg";
  for (const button of document.querySelectorAll("[data-icon]")) {
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", paths[button.dataset.icon]);
    svg.append(path);
    button.prepend(svg);
  }
  for (const button of document.querySelectorAll("[popovertarget]")) {
    const panel = button.popoverTargetElement;
    panel.addEventListener("toggle", () => {
      if (panel.matches(":popover-open")) position(panel, button);
    });
  }
  const compact = matchMedia("(max-width: 990px)");
  const toggle = document.getElementById("sidebar-toggle");
  function expand(value) {
    document.body.classList.toggle("compact", !value);
    toggle.setAttribute("aria-expanded", String(value));
  }
  compact.onchange = () => expand(!compact.matches);
  expand(!compact.matches);
  toggle.onclick = () => expand(document.body.classList.contains("compact"));
  document.getElementById("views").addEventListener("click", event => {
    if (event.target.closest("button") && matchMedia("(max-width: 560px)").matches) expand(false);
  });
  const dialog = document.getElementById("preferences");
  document.getElementById("preferences-open").onclick = () => dialog.showModal();
  document.getElementById("preferences-close").onclick = () => dialog.close();
  // Some platforms dispatch contextmenu before pointerup. An auto popover
  // would be dismissed immediately by the same secondary click that opened it.
  function dismissMenu(event) {
    const menu = document.querySelector(".result-actions:popover-open");
    if (menu && !menu.contains(event.target) && !menu.anchorButton.contains(event.target)) {
      menu.hidePopover();
    }
  }
  document.addEventListener("pointerdown", dismissMenu, true);
  document.addEventListener("focusin", dismissMenu);
  document.addEventListener("keydown", event => {
    const menu = document.querySelector(".result-actions:popover-open");
    if (menu && event.key === "Escape") {
      event.preventDefault();
      menu.hidePopover();
      menu.anchorButton.focus({ preventScroll: true });
    }
  }, true);
  window.addEventListener("resize", () => document.querySelector(".popup:popover-open")?.hidePopover());
  document.addEventListener("scroll", event => {
    const panel = document.querySelector(".popup:popover-open");
    if (panel && !panel.contains(event.target)) panel.hidePopover();
  }, true);
}

function position(panel, button, point) {
  const box = button.getBoundingClientRect();
  const x = point ? point.x : box.right - panel.offsetWidth;
  const y = point ? point.y : box.bottom + 5;
  panel.style.left = Math.max(6, Math.min(x, innerWidth - panel.offsetWidth - 6)) + "px";
  panel.style.top = Math.max(6, y + panel.offsetHeight < innerHeight - 6
    ? y : (point ? point.y : box.top) - panel.offsetHeight - 5) + "px";
}

// Keep the buttons attached to their own row so replacing stale results also dismisses the menu.
export function addMenu(row, label, controls) {
  const trigger = document.createElement("button");
  trigger.className = "tool more-actions";
  trigger.type = "button";
  trigger.textContent = "•••";
  trigger.title = label;
  trigger.setAttribute("aria-label", label);
  prepareMenu(controls, trigger);
  trigger.popoverTargetElement = controls;
  row.append(trigger, controls);
  row.oncontextmenu = event => {
    if (controls.contains(event.target)) return;
    event.preventDefault();
    trigger.focus({ preventScroll: true });
    openAt(controls, event);
  };
}

function openAt(controls, event) {
  controls.showPopover();
  const point = event.clientX || event.clientY ? { x: event.clientX, y: event.clientY } : null;
  position(controls, controls.anchorButton, point);
}

export function treeMenu(controls, card, event) {
  prepareMenu(controls, card);
  document.getElementById("viewport").append(controls);
  controls.addEventListener("toggle", () => {
    if (!controls.matches(":popover-open")) controls.remove();
  });
  openAt(controls, event);
}

function prepareMenu(controls, trigger) {
  controls.classList.add("popup");
  controls.popover = "manual";
  controls.anchorButton = trigger;
  controls.ontoggle = () => {
    if (!controls.matches(":popover-open")) {
      controls.style.left = "";
      return;
    }
    if (!controls.style.left) position(controls, trigger);
    controls.querySelector("button:enabled")?.focus({ preventScroll: true });
  };
  controls.addEventListener("click", event => {
    if (event.target.closest("button")) {
      controls.hidePopover();
      trigger.focus({ preventScroll: true });
    }
  }, true);
  controls.onkeydown = event => {
    if (!["ArrowDown", "ArrowUp"].includes(event.key)) return;
    event.preventDefault();
    const items = [...controls.querySelectorAll("button:enabled")];
    if (!items.length) return;
    const next = items.indexOf(document.activeElement) + (event.key === "ArrowDown" ? 1 : -1);
    items[(next + items.length) % items.length].focus();
  };
}
