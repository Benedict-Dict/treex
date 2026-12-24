import { COMPUTER_ROOT } from "../shared/format.js";
import { $, action, element } from "./dom.js";
import { folder } from "./nodes.js";

export function createFileActions({
  api, t, nativeMac, copyText, getMeta, dismissResult, snapshotButton, saveButton,
}) {
  let actionTimer;
  function fileActionStatus(key) {
    const status = $("file-action-status");
    clearTimeout(actionTimer);
    status.hidden = !key;
    status.dataset.message = key || "";
    status.textContent = key ? t(key) : "";
    if (key) dismissResult();
    if (key) actionTimer = setTimeout(() => { status.hidden = true; }, 4500);
  }

  function fileActions(node, save = true) {
    const meta = getMeta();
    const generation = meta?.scanned_at;
    const controls = element("div", "result-actions");
    if (nativeMac || ["darwin", "win32"].includes(meta?.platform)) {
      controls.append(action(t(nativeMac || meta.platform === "darwin" ? "inFinder" : "inExplorer"), async () => {
        try {
          if (getMeta().scanned_at !== generation) {
            fileActionStatus("index_changed");
            return;
          }
          await api("reveal", { id: node.id }, "POST");
          fileActionStatus();
        } catch (error) {
          fileActionStatus(error.code || "revealFailed");
        }
      }));
    }
    controls.append(action(t("copyPath"), async () => {
      try {
        await copyText(node.path);
        fileActionStatus("pathCopied");
      } catch {
        fileActionStatus("copyFailed");
      }
    }));
    if (folder(node) && node.path !== COMPUTER_ROOT && !node.skip_reason) controls.append(snapshotButton(node));
    if (save && node.path !== COMPUTER_ROOT) controls.append(saveButton({ id: node.id }));
    return controls;
  }

  return { fileActionStatus, fileActions };
}
