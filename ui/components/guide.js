/**
 * First-run strip (#48): the first 30 seconds narrate the product instead of assuming
 * it. Three steps mirror `docs/demo.md`'s spoken script; stepping or hovering a step
 * spotlights the matching panel, so the hook - the contrast between the story a human
 * stops at and the verdict that survived falsification - is staged, not implied.
 * Dismissal persists in localStorage; the header's "How it works" control reopens it.
 * Adapter-independent: identical in mock and `?api=1` modes.
 */

import { el, clear } from "../lib/dom.js";

const STORAGE_KEY = "order.guide.dismissed";

const STEPS = [
  {
    panel: "panel-obvious",
    title: "The story a human stops at",
    text: "Panel 01 — the plausible explanation the incident invites. Watch for its rejection verdict: Order never takes it on faith.",
  },
  {
    panel: "panel-signals",
    title: "Ranked without bias toward the obvious",
    text: "Panel 02 — System 1 (Jev) scores every candidate on the whole window; a rare signal can beat a generic story.",
  },
  {
    panel: "panel-verified",
    title: "Falsified, then cited",
    text: "Panel 03 — System 2 tries to break the leader; whatever survives opens into the raw records it was judged on.",
  },
];

const spotlight = (panels, id) => {
  Object.entries(panels).forEach(([key, node]) => node.classList.toggle("panel--spot", key === id));
};

export const initGuide = (container, reopenButton, panels) => {
  const dismissed = localStorage.getItem(STORAGE_KEY) === "1";
  container.hidden = dismissed;
  reopenButton.hidden = !dismissed;

  let active = null;
  const buttons = [];

  const select = (index) => {
    active = active === index ? null : index;
    buttons.forEach((button, i) => button.classList.toggle("is-active", i === active));
    spotlight(panels, active === null ? null : STEPS[active].panel);
  };

  STEPS.forEach((step, index) => {
    const button = el(
      "button",
      {
        type: "button",
        class: "guide__step",
        onclick: () => select(index),
        onmouseenter: () => spotlight(panels, step.panel),
        onmouseleave: () => spotlight(panels, active === null ? null : STEPS[active].panel),
      },
      el("span", { class: "guide__num mono" }, String(index + 1)),
      el("span", { class: "guide__body" }, el("strong", {}, step.title), el("span", { class: "guide__text" }, step.text)),
    );
    buttons.push(button);
  });

  const dismiss = () => {
    localStorage.setItem(STORAGE_KEY, "1");
    container.hidden = true;
    reopenButton.hidden = false;
    spotlight(panels, null);
  };

  clear(container).append(
    el("div", { class: "guide__steps" }, ...buttons),
    el("button", { type: "button", class: "guide__dismiss", onclick: dismiss }, "Dismiss — I know the drill"),
  );

  reopenButton.onclick = () => {
    localStorage.removeItem(STORAGE_KEY);
    container.hidden = false;
    reopenButton.hidden = true;
  };
};
