import { fittedLayout } from "./model.js";

const MIN_SCALE = 0.25;
const MAX_SCALE = 2.5;

export function createViewport({ viewport, world, getTree, selectedId, renderTree, onDrag }) {
  const $ = id => document.getElementById(id);
  let visibleDepth = Infinity;
  let showAllLevels = false;
  let camera = { x: 0, y: 0, scale: 1 };
  let cameraTarget = camera;
  let frame = 0;
  let drag = null;
  let suppressedPointerClick = false;

  function renderCamera() {
    const pixels = window.devicePixelRatio || 1;
    world.style.left = Math.round(camera.x * pixels) / pixels + "px";
    world.style.top = Math.round(camera.y * pixels) / pixels + "px";
    $("plane").style.zoom = camera.scale;
    const density = camera.scale < .53 ? "icons" : camera.scale < .75 ? "name" : "full";
    if (world.dataset.density !== density) world.dataset.density = density;
    $("zoom-value").textContent = Math.round(camera.scale * 100) + "%";
  }

  function tick() {
    const delta = (key) => cameraTarget[key] - camera[key];
    if (Math.abs(delta("x")) < .3 && Math.abs(delta("y")) < .3 && Math.abs(delta("scale")) < .001) {
      camera = cameraTarget;
      frame = 0;
    } else {
      camera = {
        x: camera.x + delta("x") * .26,
        y: camera.y + delta("y") * .26,
        scale: camera.scale + delta("scale") * .26,
      };
      frame = requestAnimationFrame(tick);
    }
    renderCamera();
  }

  function driveCamera(next, animate = true) {
    cameraTarget = next;
    if (!animate || matchMedia("(prefers-reduced-motion: reduce)").matches) {
      if (frame) cancelAnimationFrame(frame);
      frame = 0;
      camera = next;
      renderCamera();
    } else if (!frame) {
      frame = requestAnimationFrame(tick);
    }
  }

  let autoFit = true;
  let lastSize;
  new ResizeObserver(() => {
    if (!getTree() || !viewport.clientWidth || !viewport.clientHeight) return;
    const width = viewport.clientWidth, height = viewport.clientHeight;
    if (autoFit || !lastSize) fit(false, showAllLevels);
    else driveCamera({
      ...cameraTarget,
      x: cameraTarget.x + (width - lastSize.width) / 2,
      y: cameraTarget.y + (height - lastSize.height) / 2,
    }, false);
    lastSize = { width, height };
  }).observe(viewport);

  function fit(animate = true, full = true, rebuild = false) {
    if (!getTree() || !viewport.clientWidth || !viewport.clientHeight) return;
    autoFit = true;
    showAllLevels = full;
    const width = viewport.clientWidth;
    const plan = fittedLayout(getTree(), width, viewport.clientHeight, full, selectedId());
    const height = viewport.clientHeight - (plan.bottom - 24);
    const scale = Math.max(MIN_SCALE, plan.scale);
    const { bounds } = plan;
    if (rebuild || visibleDepth !== plan.depth) {
      visibleDepth = plan.depth;
      renderTree(false, plan);
    }
    lastSize = { width, height: viewport.clientHeight };
    driveCamera({
      x: (width - bounds.width * scale) / 2,
      y: (height - bounds.height * scale) / 2,
      scale,
    }, animate);
  }

  function panBy(dx, dy) {
    if (!getTree() || drag || (!dx && !dy)) return;
    autoFit = false;
    driveCamera({ ...cameraTarget, x: cameraTarget.x + dx, y: cameraTarget.y + dy }, false);
  }

  function zoomBy(factor, x = viewport.clientWidth / 2, y = viewport.clientHeight / 2, animate = true) {
    if (!getTree() || drag) return;
    autoFit = false;
    const old = cameraTarget;
    const scale = Math.min(MAX_SCALE, Math.max(MIN_SCALE, old.scale * factor));
    const ratio = scale / old.scale;
    driveCamera({ x: x - (x - old.x) * ratio, y: y - (y - old.y) * ratio, scale }, animate);
  }

  viewport.addEventListener("wheel", (event) => {
    if (!getTree() || drag || event.target.closest(".viewport-bar, .notice, .popup")) return;
    event.preventDefault();
    const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? 100 : 1;
    if (!event.ctrlKey && (event.deltaX || event.shiftKey)) {
      if (event.shiftKey && !event.deltaX) panBy(-event.deltaY * unit, 0);
      else panBy(-event.deltaX * unit, -event.deltaY * unit);
      return;
    }
    const rect = viewport.getBoundingClientRect();
    const pixels = event.deltaY * unit;
    const delta = Math.max(-125, Math.min(125, pixels));
    zoomBy(Math.exp(-delta * .003), event.clientX - rect.left, event.clientY - rect.top);
  }, { passive: false });

  viewport.addEventListener("pointerdown", (event) => {
    if (!event.isPrimary || event.button !== 0) return;
    if (drag) endDrag();
    suppressedPointerClick = false;
    if (!getTree() || event.target.closest(".viewport-bar, .notice, .popup")) return;
    drag = { id: event.pointerId, x: event.clientX, y: event.clientY, origin: null };
  });
  window.addEventListener("pointermove", (event) => {
    if (drag?.id !== event.pointerId) return;
    const x = event.clientX - drag.x;
    const y = event.clientY - drag.y;
    if (!drag.origin) {
      if (Math.hypot(x, y) < 5) return;
      autoFit = false;
      drag.origin = camera;
      viewport.setPointerCapture(event.pointerId);
      viewport.classList.add("dragging");
      onDrag();
    }
    driveCamera({
      ...drag.origin,
      x: drag.origin.x + x,
      y: drag.origin.y + y,
    }, false);
  });

  function endDrag(event) {
    if (!drag || (event && event.type !== "blur" && drag.id !== event.pointerId)) return;
    suppressedPointerClick = Boolean(drag.origin);
    const id = drag.id;
    drag = null;
    if (viewport.hasPointerCapture(id)) viewport.releasePointerCapture(id);
    viewport.classList.remove("dragging");
  }

  window.addEventListener("pointerup", endDrag);
  window.addEventListener("pointercancel", endDrag);
  window.addEventListener("blur", endDrag);
  viewport.addEventListener("lostpointercapture", (event) => {
    if (event.target === viewport) endDrag(event);
  });
  viewport.addEventListener("dragstart", (event) => event.preventDefault());
  viewport.addEventListener("click", (event) => {
    if (!suppressedPointerClick || !event.detail) return;
    suppressedPointerClick = false;
    event.preventDefault();
    event.stopPropagation();
  }, true);

  $("zoom-in").addEventListener("click", () => zoomBy(1.25));
  $("zoom-out").addEventListener("click", () => zoomBy(.8));
  $("zoom-fit").addEventListener("click", () => fit());

  return {
    pan: panBy, zoom: zoomBy, fit,
    get dragging() { return Boolean(drag); },
    get depth() { return visibleDepth; },
    capture() {
      return { camera: cameraTarget, autoFit, visibleDepth, showAllLevels,
        width: viewport.clientWidth, height: viewport.clientHeight };
    },
    show(root, { previous, preserveCamera, full, anchorY }) {
      autoFit = previous ? previous.autoFit : !preserveCamera || autoFit;
      showAllLevels = previous ? previous.showAllLevels : full || (preserveCamera && showAllLevels);
      if (autoFit && viewport.clientWidth && viewport.clientHeight) {
        fit(false, showAllLevels, true);
      } else {
        visibleDepth = previous ? previous.visibleDepth : preserveCamera ? visibleDepth : root.filters.depth;
        renderTree();
        if (previous) {
          driveCamera({ ...previous.camera,
            x: previous.camera.x + (viewport.clientWidth - previous.width) / 2,
            y: previous.camera.y + (viewport.clientHeight - previous.height) / 2,
          }, false);
        } else if (preserveCamera && anchorY !== undefined) {
          driveCamera({ ...camera, y: camera.y + (anchorY - root.y) * camera.scale }, false);
        }
      }
    },
    extend(group, anchorY) {
      autoFit = false;
      renderTree(true);
      driveCamera({ ...camera, y: camera.y + (anchorY - group.y) * camera.scale }, false);
    },
  };
}
