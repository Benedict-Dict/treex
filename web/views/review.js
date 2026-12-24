import { createGenerated } from "./review/generated.js";
import { createSavedPaths } from "./review/saved.js";
import { createSpacePanel } from "./review/space.js";

export { spaceRows } from "./review/space.js";

export function createReviewTools(tools) {
  let visible;
  const review = createSavedPaths(tools, () => visible === "review");
  const generated = createGenerated(tools);
  const { renderSpace, loadSpace, copySpace } = createSpacePanel(tools);
  const lists = { review, generated };

  return {
    addButton: review.addButton, snapshotSaved: review.snapshotSaved, renderSpace, copySpace,
    open(view) {
      visible = view;
      lists[view]?.open();
      if (view === "space") loadSpace();
    },
    render() {
      for (const list of Object.values(lists)) list.render();
      renderSpace();
    },
    indexChanged() {
      for (const [view, list] of Object.entries(lists)) {
        list.reset();
        if (visible === view) list.load();
      }
      renderSpace();
    },
  };
}
