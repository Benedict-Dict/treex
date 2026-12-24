import { renderContent } from "./app-links/content.js";
import { countText } from "./app-links/model.js";
import { nextPage } from "./app-links/pages.js";
import { linkSummary } from "./app-links/summary.js";

export { linkSummary, nextPage };

export function createAppLinks(tools) {
  const { api, t, action, element, copyText, generation } = tools;
  const css = element("link");
  css.rel = "stylesheet";
  css.href = "/macos/app-links.css";
  document.head.append(css);
  const dialog = element("dialog", "app-links");
  dialog.setAttribute("aria-labelledby", "link-title");
  const title = element("h2");
  title.id = "link-title";
  const header = element("header");
  const content = element("div", "link-content");
  const footer = element("footer");
  const status = element("div", "link-status");
  status.setAttribute("role", "status");
  const hint = element("div", "link-hint");
  hint.id = "link-hint";
  dialog.append(header, content, status, hint, footer);
  document.body.append(dialog);
  let current;
  dialog.addEventListener("close", () => { if (!dialog.open) current = null; });

  function render(report) {
    const isCurrent = () => current?.report === report;
    const message = key => {
      if (isCurrent()) status.textContent = key ? t(key) : "";
    };
    const scroll = content.scrollTop;
    title.textContent = t("smartLinks") + " · " + report.name;
    const { listed, grouped, visibleCount } = renderContent(report, tools, {
      content, positions: current.positions, message, isCurrent,
    });

    function busy(value) {
      copy.disabled = copyFull.disabled = more.disabled = value;
    }
    const more = action(t("loadMore"), async () => {
      busy(true);
      message("pending");
      try {
        await nextPage(report, api, Math.min(60, listed - visibleCount));
        if (isCurrent()) {
          render(report);
          message("");
        }
      } catch (error) {
        message(error.code || "requestError");
        busy(false);
      }
    });
    more.hidden = visibleCount === listed;
    async function copyReport(full) {
      busy(true);
      try {
        const all = { ...report, items: report.items.slice() };
        const end = full ? report.total : listed;
        if (all.items.length < end) message("linkPendingCopy");
        while (all.items.length < end) {
          await nextPage(all, api, Math.min(200, end - all.items.length));
          if (!isCurrent()) return;
        }
        await copyText(linkSummary(all, tools, full));
        message(full ? "linkFullCopied" : "summaryCopied");
      } catch (error) { message(error.code || "summaryFailed"); }
      finally { busy(false); }
    }
    const copy = action(t("copySummary"), () => copyReport(false));
    const copyFull = action(t("linkCopyFull"), () => copyReport(true));
    const help = action("?", () => {
      hint.hidden = !hint.hidden;
      help.setAttribute("aria-expanded", String(!hint.hidden));
    });
    help.classList.add("link-help");
    help.setAttribute("aria-controls", hint.id);
    help.setAttribute("aria-expanded", String(!hint.hidden));
    help.setAttribute("aria-label", t("summaryInfo"));
    hint.textContent = t("summaryHint");
    const progress = element("span", "link-meta link-progress", t(grouped ? "linkListed" : "linkProgress", {
      count: countText(visibleCount), total: countText(listed),
    }));
    footer.replaceChildren(copy, copyFull, help, progress, more);
    footer.hidden = false;
    content.scrollTop = scroll;
  }

  async function showLinks(node) {
    const request = current = { generation: generation(), positions: new Map() };
    title.textContent = t("smartLinks");
    header.replaceChildren(title, action(t("close"), () => dialog.close()));
    footer.hidden = hint.hidden = true;
    status.textContent = "";
    content.replaceChildren(element("p", "", t("pending")));
    dialog.showModal();
    try {
      const report = await api("app-links", { id: node.id }, "POST");
      if (current === request) render(request.report = report);
    } catch (error) {
      if (current === request) content.textContent = t(error.code || "requestError");
    }
  }

  return {
    actions: node => action(t("checkLinks"), () => showLinks(node)), showLinks,
    get open() { return dialog.open; },
    update() { if (current && current.generation !== generation()) dialog.close(); },
  };
}
