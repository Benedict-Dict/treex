import { addMenu, renderRows } from "../ui/controls.js";
import { unavailable } from "../shared/format.js";
import { $, action, element } from "../ui/dom.js";

export function createApplications({
  api, appLinks, getMeta, openResult, fileActions, t, formatDate, formatDetailSize,
}) {
  let apps = [];
  let appsOffset = 0;
  let appsPending = false;
  let appsError = null;
  let appsCheckedAt = null;
  let appsNeedCheck = false;

  function render(append = false) {
    const meta = getMeta();
    const source = appsCheckedAt ? t("appsChecked", { date: formatDate(appsCheckedAt) }) : t("appsIndexed");
    $("apps-status").textContent = appsError ? t(appsError) : appsPending ? t("pending")
      : appsNeedCheck ? t("appsLegacy") : !meta ? "" : [
        t("linkSizeSource", { date: formatDate(meta.scanned_at) }), source,
        !apps.length && appsOffset === null ? t("noApps") : t("appsScope"),
      ].join(" · ");
    $("apps-check").hidden = !meta;
    $("apps-check").disabled = appsPending;
    $("apps-more").hidden = appsOffset === null || (!apps.length && !appsError);
    $("apps-more").disabled = appsPending;
    const generation = meta?.scanned_at;
    renderRows($("app-results"), apps, app => {
      const row = element("div", "result-row app-row");
      const open = action("", () => openResult(app));
      open.className = "discovery-item";
      open.title = app.path;
      const heading = [app.display_name, app.version, app.package_count > 1
        ? t("linkPackageCount", { count: app.package_count }) : null].filter(Boolean).join(" · ");
      open.append(element("strong", "", heading),
        element("span", "result-value", app.package_count > 1 && !unavailable(app)
          ? t("linkLargest", { size: formatDetailSize(app, "size_total") }) : formatDetailSize(app, "size_total")),
        element("span", "result-path", app.path));
      const check = action(t("checkLinks"), () => {
        if (getMeta().scanned_at === generation) appLinks.showLinks(app);
      });
      row.append(open, check);
      addMenu(row, t("rowActions", app), fileActions(app));
      return row;
    }, append);
  }

  async function load(check = false) {
    const meta = getMeta();
    if (!appLinks || !meta || appsPending || (!check && appsOffset === null)) return;
    const generation = meta.scanned_at;
    appsPending = true;
    appsError = null;
    render(true);
    try {
      const page = check ? await api("apps/check", null, "POST") : await api("apps", { offset: appsOffset });
      if (generation !== getMeta().scanned_at) return;
      if (check) apps = [];
      appsNeedCheck = !!page.needs_check;
      appsCheckedAt = page.checked_at;
      apps.push(...page.items);
      appsOffset = page.next_offset;
    } catch (error) {
      if (generation === getMeta().scanned_at) appsError = error.code || "requestError";
    } finally {
      if (generation === getMeta().scanned_at) {
        appsPending = false;
        render(!check);
      }
    }
  }

  function indexChanged() {
    apps = [];
    appsOffset = 0;
    appsPending = false;
    appsError = null;
    appsNeedCheck = false;
    appsCheckedAt = null;
  }

  $("apps-more").addEventListener("click", () => load());
  $("apps-check").addEventListener("click", () => load(true));

  return { render, load, indexChanged, get empty() { return !apps.length; } };
}
