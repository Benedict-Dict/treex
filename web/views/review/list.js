import { renderRows } from "../../ui/controls.js";
import { $ } from "../../ui/dom.js";

export function createList(view, { api }, { row, copy, status, params = () => ({}) }) {
  const list = { rows: [], next: null, version: 0 };
  const more = $(view + "-more");
  const report = $(view + "-copy");

  function render(append = false) {
    const busy = list.pending || list.checking;
    report.hidden = !list.rows.length;
    report.disabled = !!busy;
    report.onclick = () => copy(list.rows, list.next != null);
    $(view + "-status").textContent = status(list, busy);
    more.hidden = list.next === null;
    more.disabled = !!busy;
    renderRows($(view + "-results"), list.rows, row, append);
  }

  async function load(offset = 0) {
    const version = ++list.version;
    if (!offset) {
      list.rows = [];
      list.next = null;
    }
    list.error = null;
    list.pending = true;
    render(offset > 0);
    try {
      const page = await api(view, { offset, ...params() });
      if (version !== list.version) return;
      list.loaded = true;
      list.rows.push(...page.items);
      list.next = page.next_offset;
    } catch (error) {
      if (version === list.version) list.error = error.code || "requestError";
    } finally {
      if (version === list.version) {
        list.pending = false;
        render(offset > 0);
      }
    }
  }

  more.addEventListener("click", () => load(list.next));

  return {
    render, load,
    open() {
      if (!list.pending && (!list.loaded || list.error)) return load();
    },
    reset(clearError = true) {
      ++list.version;
      list.rows = [];
      list.next = null;
      if (clearError) list.error = null;
      list.loaded = list.pending = false;
    },
    setChecking(checking, error = list.error) {
      list.checking = checking;
      list.error = error;
      render();
    },
  };
}
