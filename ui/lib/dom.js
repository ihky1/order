/**
 * Minimal DOM helpers. Every string becomes a text node, so fixture content can
 * never be interpreted as markup.
 */

const setProp = (node, key, value) => {
  if (value === null || value === undefined || value === false) return;

  if (key === "class") return void (node.className = value);
  if (key === "text") return void (node.textContent = value);
  if (key === "dataset") return void Object.assign(node.dataset, value);
  if (key === "style" && typeof value === "object") return void Object.assign(node.style, value);
  if (key.startsWith("on") && typeof value === "function") {
    node.addEventListener(key.slice(2).toLowerCase(), value);
    return;
  }
  if (value === true) return void node.setAttribute(key, "");
  node.setAttribute(key, String(value));
};

export const el = (tag, props = {}, ...children) => {
  const node = document.createElement(tag);
  Object.entries(props).forEach(([key, value]) => setProp(node, key, value));

  children.flat(Infinity).forEach((child) => {
    if (child === null || child === undefined || child === false) return;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  });
  return node;
};

export const clear = (node) => {
  node.replaceChildren();
  return node;
};

export const svgIcon = (pathData, size = 16) => {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", String(size));
  svg.setAttribute("height", String(size));
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", pathData);
  path.setAttribute("fill", "currentColor");
  svg.append(path);
  return svg;
};

export const ICONS = {
  warning: "M12 2 1 21h22L12 2Zm1 15h-2v-2h2v2Zm0-4h-2V8h2v3Z",
  link: "M10 13a5 5 0 0 0 7 0l2-2a5 5 0 0 0-7-7l-1 1 2 2 1-1a2 2 0 0 1 3 3l-2 2a2 2 0 0 1-3 0l-2 2Zm4-2a5 5 0 0 0-7 0l-2 2a5 5 0 0 0 7 7l1-1-2-2-1 1a2 2 0 0 1-3-3l2-2a2 2 0 0 1 3 0l2-2Z",
  close: "M18 6 6 18M6 6l12 12",
  check: "M20 6 9 17l-5-5",
};
