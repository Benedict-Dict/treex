import { MIB } from "../shared/format.js";

export function createPreferences({ desktop, setLanguage, onUnits, onFilters, onColor, getDetails, setDetails }) {
  const $ = id => document.getElementById(id);
  const preferenceIds = ["hidden-files", "folders-only", "show-errors", "min-size", "depth", "top", "color", "theme"];
  const systemDark = matchMedia("(prefers-color-scheme: dark)");
  let desktopPreferences = {};
  let fallbackTree;
  let loaded = false;
  let busy = false;
  let pending = false;
  let settings;
  let sizeBase = 1024;

  function readSettings() {
    return {
      hidden: Number($("hidden-files").checked),
      files: Number(!$("folders-only").checked),
      errors: Number($("show-errors").checked),
      minSize: Math.round($("min-size").valueAsNumber * MIB),
      depth: Number($("depth").value),
      limit: $("top").valueAsNumber,
    };
  }

  function setSizeBase(base) {
    sizeBase = base === 1000 ? 1000 : 1024;
    for (const button of $("size-units").querySelectorAll("[data-size-base]")) {
      button.setAttribute("aria-pressed", String(Number(button.dataset.sizeBase) === sizeBase));
    }
  }

  $("language").addEventListener("change", () => {
    const language = $("language").value;
    if (document.documentElement.lang === language) return;
    setLanguage(language);
    writeDesktopPreferences({ language });
  });

  $("size-units").addEventListener("click", (event) => {
    const button = event.target.closest("[data-size-base]");
    if (!button || sizeBase === Number(button.dataset.sizeBase)) return;
    setSizeBase(Number(button.dataset.sizeBase));
    onUnits(sizeBase);
    writeDesktopPreferences({ sizeBase });
  });

  let pendingFilters;
  function applyFilters(commit = false) {
    clearTimeout(pendingFilters);
    for (const id of ["min-size", "top"]) {
      const input = $(id);
      if (input.value === "" && commit) input.value = input.defaultValue;
      if (!Number.isFinite(input.valueAsNumber) || !input.validity.valid) {
        if (commit) input.reportValidity();
        return;
      }
    }
    const next = readSettings();
    const depthChanged = next.depth !== settings.depth;
    if (Object.keys(next).every((key) => next[key] === settings[key])) return;
    settings = next;
    renderFilterCount();
    savePreferences();
    onFilters(depthChanged);
  }

  $("settings").addEventListener("change", (event) => {
    if (event.target.id === "color") {
      savePreferences();
      onColor();
    } else {
      applyFilters(true);
    }
  });
  $("settings").addEventListener("input", (event) => {
    if (event.target.type === "number") {
      clearTimeout(pendingFilters);
      pendingFilters = setTimeout(applyFilters, 180);
    }
  });
  function renderFilterCount() {
    const count = settings.hidden + (1 - settings.files) + (1 - settings.errors) + Number(settings.minSize > 0);
    $("filter-count").textContent = count || "";
  }
  $("filter-reset").onclick = () => {
    for (const input of $("filters").querySelectorAll("input")) {
      if (input.type === "checkbox") input.checked = input.defaultChecked;
      else input.value = input.defaultValue;
    }
    applyFilters(true);
  };
  $("theme").onchange = () => {
    updateTheme();
    savePreferences();
  };

  async function loadDesktopPreferences() {
    const reply = await desktop.postMessage({ method: "GET", target: "/preferences" });
    if (reply.status !== 200 || !reply.payload || typeof reply.payload !== "object" || Array.isArray(reply.payload)) {
      throw new Error("Preferences unavailable");
    }
    if (desktopPreferences.tree) {
      desktopPreferences.tree = { ...fallbackTree, ...reply.payload.tree, ...desktopPreferences.tree };
    }
    desktopPreferences = { ...reply.payload, ...desktopPreferences };
    loaded = true;
  }

  function writeDesktopPreferences(change) {
    // Replace the snapshot so later edits cannot mutate an in-flight message.
    desktopPreferences = { ...desktopPreferences, ...change };
    pending = true;
    if (!busy) flushDesktopPreferences();
  }

  async function flushDesktopPreferences() {
    busy = true;
    try {
      if (!loaded) await loadDesktopPreferences();
      let retried = false;
      while (pending) {
        pending = false;
        let status;
        try {
          const reply = await desktop.postMessage({
            method: "PUT", target: "/preferences", preferences: desktopPreferences,
          });
          status = reply.status;
        } catch {
          // A rejected bridge request has no response status.
        }
        if (status === 200 || pending) {
          retried = false;
        } else if (!retried && (status == null || status >= 500)) {
          retried = true;
          pending = true;
        } else {
          console.warn("Could not save Treex preferences", status);
        }
      }
    } catch {
      console.warn("Could not load Treex preferences before saving");
    } finally {
      busy = false;
    }
  }

  function readTreePreferences() {
    const preferences = { showDetails: getDetails() };
    for (const id of preferenceIds) {
      const control = $(id);
      preferences[id] = control.type === "checkbox" ? control.checked : control.value;
    }
    return preferences;
  }

  function savePreferences() {
    const preferences = readTreePreferences();
    if (fallbackTree) {
      // After a failed startup read, only edited controls may override recovered values.
      const tree = { ...desktopPreferences.tree };
      for (const [key, value] of Object.entries(preferences)) {
        if (value !== fallbackTree[key]) tree[key] = value;
      }
      fallbackTree = preferences;
      writeDesktopPreferences({ tree: loaded ? { ...preferences, ...tree } : tree });
    } else {
      writeDesktopPreferences({ tree: preferences });
    }
  }

  function restorePreferences() {
    try {
      const saved = desktopPreferences.tree;
      if (!saved) return;
      if (typeof saved.showDetails === "boolean") setDetails(saved.showDetails);
      for (const id of preferenceIds) {
        const control = $(id);
        const value = saved[id];
        if (control.type === "checkbox") {
          if (typeof value === "boolean") control.checked = value;
        } else if (typeof value === "string") {
          const initial = control.value;
          control.value = value;
          if (!control.value || !control.validity.valid) control.value = initial;
        }
      }
    } catch {
      // Ignore unavailable or invalid stored values.
    }
  }

  function updateTheme() {
    const theme = $("theme").value;
    document.documentElement.dataset.theme = theme === "system" ? (systemDark.matches ? "dark" : "light") : theme;
  }

  async function restore() {
    busy = true;
    fallbackTree = readTreePreferences();
    try {
      await loadDesktopPreferences();
      fallbackTree = undefined;
    } catch {
      // Keep defaults and reload before the first write.
    } finally {
      busy = false;
      if (pending) flushDesktopPreferences();
    }
    restorePreferences();
    settings = readSettings();
    renderFilterCount();
    updateTheme();
    systemDark.addEventListener("change", updateTheme);
    const language = desktopPreferences.language === "ru" ? "ru" : "en";
    setSizeBase(desktopPreferences.sizeBase);
    return { language, sizeBase };
  }

  return { restore, save: savePreferences, get filters() { return settings; } };
}
