import { nodeSize as size } from "../../shared/format.js";
import {
  countText, folderRows, folderScope, homePath, packageRows, reasons, service, shortReasons, stateKey,
} from "./model.js";

export function createRows(report, tools, { content, disclosure, message }) {
  const { action, api, element, t } = tools;
  const { home, bundle_id } = report;

  function revealButton(item) {
    const show = action(t("inFinder"), async () => {
      try {
        await api("app-reveal", { id: item.id, report: report.report }, "POST");
        message("");
      } catch (error) { message(error.code || "revealFailed"); }
    });
    show.setAttribute("aria-label", t("inFinder") + " · " + item.path);
    return show;
  }

  function addFolders() {
    const folders = report.folders;
    if (!folders?.items.length) return;
    const group = disclosure("folders", t("linkFolders") + " · " + folders.items.length, false, "link-group link-folders");
    for (const text of folderScope(folders, tools)) group.append(element("div", "link-meta", text));
    for (const folder of folders.items) {
      const path = homePath(folder.path, home);
      const panel = disclosure("folder-" + folder.id, path, false, "link-folder");
      panel.firstChild.append(element("span", "link-size", size(folder, tools) + " · " +
        t("fileCount") + " " + countText(folder.file_count)));
      const { notes, tree, types, title } = folderRows(folder, report, t, value => value, true);
      panel.firstChild.append(element("span", "link-basis", notes[0]));
      const source = element("div", "link-source");
      source.append(element("span", "link-meta", notes.join(" · ")), revealButton(folder));
      panel.append(source);
      function table(title, rows) {
        const box = element("div", "link-grid");
        const row = (label, bytes, count) => {
          const line = element("div", "link-grid-row");
          line.append(label, element("span", "", bytes), element("span", "", count));
          box.append(line);
        };
        row(element("strong", "", title), t("diskSize"), t("fileCount"));
        for (const { label, data, depth = 0, note, direct } of rows) {
          const name = element("span", direct || data.extension === null || data.extension === "" ? "link-meta" : "", label);
          name.style.paddingInlineStart = (depth * 14) + "px";
          if (note) name.append(element("span", "link-meta", " · " + note));
          const share = Math.min(100, 100 * data.size_total / Math.max(1, folder.size_total));
          name.style.setProperty("--share", share + "%");
          row(name, size(data, tools), data.file_count == null ? t("unknown") : countText(data.file_count));
        }
        panel.append(box);
      }
      if (tree.length) table(t("linkSubfolders"), tree);
      table(title, types);
      group.append(panel);
    }
    content.append(group);
  }

  function addRow(group, node, parent) {
    const { item, children, count, referenced } = node;
    const row = element("article");
    const info = element("div");
    const path = parent ? item.path.slice(parent.path.length + 1) : homePath(item.path, home);
    const label = item.version ? item.name + " · " + item.version : item.name;
    info.append(element("strong", "", label));
    if (referenced) info.append(element("span", "link-target", t("linkTarget")));
    const location = element("div", "link-path", path);
    location.title = item.path;
    const reason = item.reason === "bundle" ? "linkSelected" : reasons[item.reason];
    const explanation = parent && parent.reason === item.reason ? shortReasons[item.reason] : null;
    const evidence = element("div", "link-meta", t(explanation || reason, { vendor: report.developer_key }));
    if (item.package) {
      const pkg = item.package;
      const state = element("div", "link-state", t(stateKey[pkg.state]));
      if (pkg.state === "running") state.classList.add("running");
      if (pkg.file_count != null) state.append(" · " + t("fileCount") + " · " + countText(pkg.file_count));
      info.append(state);
      const facts = disclosure("pkg-" + item.id, t("linkPackageDetails"), false, "link-package");
      const values = element("dl");
      for (const [label, value] of packageRows(pkg, tools, value => homePath(value, home))) {
        values.append(element("dt", "", label), element("dd", "", String(value)));
      }
      facts.append(location, element("div", "link-meta", "Bundle ID · " + (item.bundle_id || bundle_id)), values, evidence);
      info.append(facts);
    } else {
      if (path !== item.name) info.append(location);
      else info.title = item.path;
      info.append(evidence);
    }
    if (!item.package && item.bundle_id && item.bundle_id !== bundle_id) info.append(element("div", "link-meta", item.bundle_id));
    if (item.service) info.append(element("div", "link-meta", service(item, home)));
    if (item.points_to) info.append(element("div", "link-path", "→ " + homePath(item.points_to, home)));
    row.append(info, element("span", "link-size", size(item, tools)), revealButton(item));
    group.append(row);
    if (children.length) {
      const nested = disclosure("path-" + item.id, t("linkNested", { count: count - 1 }), false, "link-nested");
      for (const child of children) addRow(nested, child, item);
      group.append(nested);
    }
  }

  return { addFolders, addRow };
}
