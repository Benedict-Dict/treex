export const $ = (id) => document.getElementById(id);
export const SVG = "http://www.w3.org/2000/svg";

const SYMBOLS = {
  dir: "M2.5 5h4l1.5 2H14a1 1 0 0 1 1 1v4.5a1 1 0 0 1-1 1H2.5a1 1 0 0 1-1-1v-6.5a1 1 0 0 1 1-1Z",
  file: "M4 2h5l3 3v9H4z M9 2v3h3",
  bundle: "M2.5 5 8 2l5.5 3v6L8 14l-5.5-3z M2.5 5 8 8l5.5-3 M8 8v6",
  symlink: "m5 10 6-6 M6 4h5v5 M10 9v4H3V6h4",
  other: "M8 3v10 M3 8h10",
  more: "M3 5h10 M3 8h10 M3 11h6",
};

export function element(tag, className, text) {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (text !== undefined) item.textContent = text;
  return item;
}

export function icon(type) {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  const path = document.createElementNS(SVG, "path");
  path.setAttribute("d", SYMBOLS[type] || SYMBOLS.other);
  svg.append(path);
  return svg;
}

export function action(label, run) {
  const control = element("button", "action", label);
  control.type = "button";
  control.addEventListener("click", run);
  return control;
}
