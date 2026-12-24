import { createFormatters, COMPUTER_ROOT } from "../shared/format.js";
import { locale } from "../shared/i18n.js";
import { $ } from "../ui/dom.js";

export function createLanguage() {
  let words = locale("en");
  let sizeBase = 1024;
  const { t, formatBytes, measuredSize, formatDetailSize, formatDate, formatCount } =
    createFormatters(() => words, () => sizeBase);

  function nodeName(node) {
    return node.path === COMPUTER_ROOT ? t("computer") : node.name;
  }

  function setLanguage(language) {
    words = locale(language);
    const feedback = $("file-action-status");
    if (!feedback.hidden) feedback.textContent = t(feedback.dataset.message);
    document.documentElement.lang = language;
    document.title = "Treex — " + t("product");
    $("language").value = language;
    for (const item of document.querySelectorAll("[data-i18n], [data-i18n-aria], [data-i18n-title], [data-i18n-placeholder]")) {
      if (item.dataset.i18n) item.textContent = t(item.dataset.i18n);
      if (item.dataset.i18nAria) item.setAttribute("aria-label", t(item.dataset.i18nAria));
      if (item.dataset.i18nTitle) item.title = t(item.dataset.i18nTitle);
      if (item.dataset.i18nPlaceholder) item.placeholder = t(item.dataset.i18nPlaceholder);
    }
    for (const button of document.querySelectorAll("#sidebar button, #open-discovery")) {
      button.title = button.querySelector("span").textContent;
      button.setAttribute("aria-label", button.title);
    }
  }

  return {
    t, formatBytes, measuredSize, formatDetailSize, formatDate, formatCount, nodeName, setLanguage,
    setSizeBase(base) { sizeBase = base; },
    itemLabel: count => words.itemLabel[words.plural.select(count)],
  };
}
