/**
 * Controller: owns selection state, calls the adapter, and renders the board.
 * It never talks to fixtures directly — everything goes through `adapter`.
 */

import { createAdapter } from "./adapters/index.js";
import { validateResult } from "./adapters/contract.js";
import { toAdapterError, AdapterError } from "./adapters/errors.js";
import { readState, syncUrl } from "./state.js";
import { uploadPrefill, hasPrefill } from "./lib/prefill.js";
import { describeDataset, inspectDataset, MAX_BYTES } from "./lib/dataset.js";
import { el, clear } from "./lib/dom.js";
import { fmtMs, plural } from "./lib/format.js";
import { createRecordDrawer } from "./components/record-drawer.js";
import { renderSignals } from "./components/candidates.js";
import { renderObvious, renderVerified, renderWindow } from "./components/panels.js";
import { validateCitations } from "./components/citations.js";
import { initGuide } from "./components/guide.js";

const $ = (selector) => document.querySelector(selector);

const adapter = createAdapter(window.location.search);
const drawer = createRecordDrawer($("#record-drawer"));

const ui = {
  board: $("#board"),
  scenarioLabel: $("#scenario-label"),
  domainChip: $("#domain-chip"),
  scenario: $("#scenario"),
  source: $("#source"),
  noise: $("#noise"),
  distractor: $("#distractor"),
  run: $("#run"),
  runError: $("#run-error"),
  contractWarning: $("#contract-warning"),
  citationWarning: $("#citation-warning"),
  panelObvious: $("#panel-obvious"),
  panelSignals: $("#panel-signals"),
  panelVerified: $("#panel-verified"),
  windowBody: $("#window-body"),
  windowCount: $("#window-count"),
  statusbar: $("#statusbar"),
  uploadBox: $("#upload-box"),
  uploadGone: $("#upload-gone"),
};

let state = readState(window.location.search);
let scenarios = [];
let runToken = 0;
let sourceResetDone = false;

const openRecord = (citation, record) => drawer.open(citation, record);

/**
 * The contract allows citations either at the top level or inside the verdict,
 * and treats meta/weights as optional. Normalise once so no component has to
 * care which shape the pipeline returned. Exported for the boundary checks a
 * contract change needs (`validateResult` runs on the normalised shape).
 */
export const normalizeResult = (raw) => ({  ...raw,
  citations: raw.citations ?? raw.verdict?.citations ?? [],
  sources: raw.sources ?? [],
  weights: raw.weights ?? { lambda: 0.35, mu: 0.6 },
  // renderStatus reads these directly; a core that omits `options` must degrade
  // to the defaults, not to a TypeError that reads like a transport failure.
  options: { noise: true, distractor: true, source: "all", breakCitation: false, ...raw.options },
  window: raw.window ?? Object.values(raw.events ?? {}),
  meta: { engine: "unknown", runtime_ms: Number.NaN, offline: false, token_estimate: 0, ...raw.meta },
});


const setBusy = (busy) => {
  ui.board.setAttribute("aria-busy", String(busy));
  ui.run.disabled = busy;
  ui.run.textContent = busy ? "Running…" : "Run";
};

/**
 * The board state already lives in the URL (#51); the button only advertises it.
 * `syncUrl` runs on every run, so `location.href` is always the current selection.
 */
const copyLink = async (button, unshareable = false) => {
  const original = "Copy link";
  const flash = (text) => {
    button.textContent = text;
    setTimeout(() => {
      button.textContent = original;
    }, 1600);
  };
  // #65, option (b): an uploaded incident lives only in this tab — its events are not
  // re-fetchable, so a URL would silently send whoever opens it back to the last
  // *picked* scenario. The button refuses out loud instead of copying a lie.
  if (unshareable) {
    showBanner(
      ui.uploadGone,
      el("strong", {}, "This run cannot be shared — an uploaded incident lives only in this tab"),
    );
    flash("can't be shared");
    return;
  }
  try {
    await navigator.clipboard.writeText(window.location.href);
    flash("Copied ✓");
  } catch {
    // Clipboard API needs a secure context; the execCommand fallback keeps file:// and
    // plain-http demos working instead of failing silently.
    const scratch = el("textarea", { style: { opacity: "0", position: "fixed" } }, window.location.href);
    document.body.append(scratch);
    scratch.select();
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch {
      ok = false;
    }
    scratch.remove();
    flash(ok ? "Copied ✓" : "Copy failed");
  }
};

const hideBanners = () => {
  [ui.runError, ui.contractWarning, ui.citationWarning, ui.uploadGone].forEach((banner) => {
    banner.hidden = true;
    clear(banner);
  });
};

const showBanner = (banner, ...content) => {
  banner.hidden = false;
  clear(banner);
  banner.append(...content);
};

const renderStatus = (result) => {
  const illustrative = result.meta.illustrative || result.scenario.illustrative;
  // Titles keep the jargon honest (#49): each says what the number actually is, not what it sounds like.
  // Noise/distractor state is not echoed here — the switches above already show it, and a chip
  // that repeats a visible control is bloat. `breakCitation` has no switch any more (spec Screen 1:
  // it is a `&break=1` dev flag), so it is surfaced only when it is actually on.
  const parts = [
    [result.meta.engine, "the pipeline that produced this answer"],
    [fmtMs(result.meta.runtime_ms), "wall-clock time of the whole run"],
    [result.meta.offline ? "offline replay" : "live run", "where the answers came from: recorded caches or a live model call"],
    ...(illustrative ? [["illustrative data", "a demo timeline, not production traffic"]] : []),
    ...(result.options.breakCitation ? [["broken citation injected", "dev flag &break=1: one citation points at a record that does not exist"]] : []),
    [`${result.meta.token_estimate} tok`, "estimated size of the System 1 prompt (budget 2500 tokens)"],
    [`${plural(result.window.length, "event")} in window`, "rows on the board after the source and noise filters"],
    [adapter.mode === "http" ? `api ${adapter.endpoint}` : "mock fixtures", adapter.mode === "http" ? "results come from the core API" : "results come from recorded fixture files"],
  ];
  const chips = parts.map(([part, hint]) => el("span", { class: "status__item", title: hint }, part));
  chips[0].classList.add("status__item--strong");
  clear(ui.statusbar);
  ui.statusbar.append(...chips);
  // The form stays visible in every mode: the format guide and the template work
  // offline, and only "Run my incident" waits for a live pipeline.
  const uploadMode = adapter.mode !== "http" ? "mock" : result.meta.offline ? "offline" : "live";
  setUploadAvailability(uploadMode);
};

/**
 * The upload form is part of the board in every mode (#50): the format guide and the
 * template are useful offline, so only "Run my incident" waits for a live pipeline.
 * The reason sits on the summary, readable while the details is collapsed (#66).
 * Before the first result arrives nothing is known about the lane, and "pending" says
 * exactly that instead of claiming a mode the server may not be in.
 */
const UPLOAD_REASONS = {
  pending: "checking what this server can do — the first run decides whether uploads are live…",
  mock: "this board replays recorded fixtures: start python ui/serve.py --live and open ?api=1 to run your own file",
  offline: "this lane replays recorded caches: restart with python ui/serve.py --live to run your own incident",
};

const setUploadAvailability = (mode) => {
  const live = mode === "live";
  ui.uploadBox.classList.toggle("upload--offline", !live);
  $("#upload-run").disabled = !live;
  const reason = $("#upload-reason");
  reason.hidden = live;
  if (!live) reason.textContent = UPLOAD_REASONS[mode] || UPLOAD_REASONS.pending;
};
setUploadAvailability(adapter.mode === "http" ? "pending" : "mock");

const renderBanners = (result) => {
  const contract = validateResult(result);
  if (!contract.ok) {
    showBanner(
      ui.contractWarning,
      el("strong", {}, "Pipeline output does not match the UI contract"),
      el("span", {}, ` ${contract.errors.slice(0, 4).join("; ")}`),
    );
  }

  const citations = validateCitations(result.citations, result.events);
  if (!citations.ok) {
    showBanner(
      ui.citationWarning,
      el("strong", {}, `${plural(citations.broken.length, "broken citation")}`),
      el("span", {}, " — a claim points at a record that is not in the window: "),
      ...citations.broken.map((citation) =>
        el(
          "button",
          {
            type: "button",
            class: "citation citation--broken",
            onclick: () => openRecord(citation, null),
          },
          citation.record_id,
        ),
      ),
    );
  }
};

const render = (result) => {
  hideBanners();

  const illustrative = result.meta.illustrative || result.scenario.illustrative;
  ui.scenarioLabel.textContent = result.scenario.label;
  ui.domainChip.textContent = `${result.scenario.domain_label ?? result.scenario.domain ?? "—"}${
    illustrative ? " · illustrative" : ""
  }`;
  document.title = `${result.scenario.label} — Order`;

  renderObvious(ui.panelObvious, result);
  renderSignals(ui.panelSignals, result, openRecord);
  renderVerified(ui.panelVerified, result, openRecord);
  renderWindow(ui.windowBody, result, openRecord);

  const noiseCount = result.window.filter((event) => event.noise).length;
  ui.windowCount.textContent = `Failure window — ${plural(result.window.length, "event")}, ${noiseCount} noise`;
  renderStatus(result);
  renderBanners(result);
  syncSourceOptions(result.sources, result.options.source);
};

const renderFailure = (error) => {
  hideBanners();
  showBanner(
    ui.runError,
    el("strong", {}, error.message),
    el("span", { class: "banner__detail" }, [error.code, error.status ? `HTTP ${error.status}` : "", error.detail].filter(Boolean).join(" · ")),
  );
  [ui.panelObvious, ui.panelSignals, ui.panelVerified].forEach((panel) => {
    clear(panel);
    panel.append(el("p", { class: "empty" }, "Run failed — see the banner above."));
  });
  clear(ui.windowBody);
  clear(ui.statusbar);
  ui.statusbar.append(el("span", { class: "status__item status__item--strong" }, "run failed"));
};

const syncSourceOptions = (sources, selected) => {
  const current = selected && selected !== "all" ? sources.find((source) => source.id === selected) : null;
  const options = [el("option", { value: "all" }, "all sources")].concat(
    sources.map((source) => el("option", { value: source.id }, `${source.label} (${source.id})`)),
  );
  clear(ui.source);
  ui.source.append(...options);
  ui.source.value = current ? current.id : "all";
};

const syncControls = () => {
  ui.scenario.value = state.scenario;
  ui.noise.checked = state.noise;
  ui.distractor.checked = state.distractor;
  ui.source.value = state.source;
};

const run = async () => {
  const token = ++runToken;
  setBusy(true);
  syncUrl(state);

  try {
    const raw = await adapter.runScenario(state);
    if (token !== runToken) return;
    const result = normalizeResult(raw);

    if (!sourceResetDone && state.source !== "all" && !result.sources.some((source) => source.id === state.source)) {
      sourceResetDone = true;
      state = { ...state, source: "all" };
      ui.source.value = "all";
      setBusy(false);
      return run();
    }

    setBusy(false);
    render(result);
  } catch (error) {
    if (token !== runToken) return;
    setBusy(false);
    renderFailure(toAdapterError(error));
  }
};

const update = (patch) => {
  state = { ...state, ...patch };
  clearUploadMarker();
  sessionStorage.removeItem(UPLOAD_GONE_KEY);
  syncControls();
  run();
};

const boot = async () => {
  try {
    scenarios = await adapter.listScenarios();
  } catch (error) {
    renderFailure(toAdapterError(error));
    return;
  }

  if (!scenarios.length) {
    renderFailure(new AdapterError("No scenarios returned by the adapter", { code: "empty_scenarios" }));
    return;
  }

  if (!scenarios.some((scenario) => scenario.id === state.scenario)) {
    state = { ...state, scenario: scenarios[0].id, source: "all" };
  }

  clear(ui.scenario);
  ui.scenario.append(...scenarios.map((scenario) => el("option", { value: scenario.id }, scenario.label)));
  syncControls();
  await run();
  // #65: after a reload the uploaded board is gone (it never left this tab); say so
  // instead of letting the picked scenario look like a silent swap.
  if (sessionStorage.getItem(UPLOAD_GONE_KEY)) {
    sessionStorage.removeItem(UPLOAD_GONE_KEY);
    showBanner(
      ui.uploadGone,
      el("strong", {}, "Your uploaded incident is gone from this tab"),
      el("span", { class: "banner__detail" }, "uploaded events live only in the tab that ran them — the board shows the last picked scenario."),
    );
  }
};

ui.scenario.addEventListener("change", (event) => update({ scenario: event.target.value, source: "all" }));
ui.source.addEventListener("change", (event) => update({ source: event.target.value }));
ui.noise.addEventListener("change", (event) => update({ noise: event.target.checked }));
ui.distractor.addEventListener("change", (event) => update({ distractor: event.target.checked }));

$("#controls").addEventListener("submit", (event) => {
  event.preventDefault();
  run();
});

$("#copy-link").addEventListener("click", (event) => copyLink(event.currentTarget, uploadActive));

/**
 * Bring your own incident (#50). The upload bypasses the scenario picker: the server
 * builds an ephemeral scenario from the file + the blame line and returns the same
 * contract shape, so the board renders it unchanged. Mock mode cannot run a file the
 * pipeline has never seen — the adapter's named error lands in the usual banner.
 */
const readUpload = (file) =>
  new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(new AdapterError(`Cannot read ${file.name}`, { code: "upload_read" }));
    reader.readAsText(file);
  });

/**
 * Local format check (#50): rows, columns, duplicate ids and parse errors before the
 * server's authoritative parse. An oversized file is named without reading it into memory.
 */
const inspectChosenFile = async (suffix = "") => {
  const status = $("#upload-status");
  const file = $("#upload-file").files[0];
  if (!file) {
    status.hidden = true;
    return;
  }
  if (file.size > MAX_BYTES) {
    status.hidden = false;
    status.textContent = `${file.name} - ${(file.size / (1024 * 1024)).toFixed(1)} MB is over the 5 MB limit`;
    return;
  }
  try {
    const text = await readUpload(file);
    status.hidden = false;
    status.textContent = describeDataset(inspectDataset(text, file.name), file.name) + suffix;
  } catch (error) {
    status.hidden = false;
    status.textContent = toAdapterError(error).message;
  }
};

$("#upload-file").addEventListener("change", () => inspectChosenFile());

/**
 * Permalink honesty (#65): an uploaded incident is not re-fetchable, so while it is on
 * screen the picker shows a disabled "uploaded incident" option instead of a scenario id
 * the board is not displaying, and Copy link refuses. The marker lives only in this tab;
 * `sessionStorage` remembers it so a reload lands on the picked scenario with a note.
 */
let uploadActive = false;
const UPLOAD_GONE_KEY = "order.upload.gone";

const markUploadOption = (label) => {
  let option = ui.scenario.querySelector("option[value='__upload']");
  if (!option) {
    option = el("option", { value: "__upload", disabled: true });
    ui.scenario.append(option);
  }
  option.textContent = label;
  ui.scenario.value = "__upload";
};

const clearUploadMarker = () => {
  ui.scenario.querySelector("option[value='__upload']")?.remove();
  uploadActive = false;
};

const runUpload = async () => {
  // A disabled Run means no request — the guard also blocks Enter-to-submit.
  if ($("#upload-run").disabled) return;
  const file = $("#upload-file").files[0];
  const blame = $("#upload-blame").value;
  const service = $("#upload-service").value.trim();
  // `datetime-local` yields a naive ISO minute string or ""; the server treats null as "whole file".
  const window_start = $("#upload-from").value || null;
  const window_end = $("#upload-to").value || null;
  if (!file) {
    showBanner(ui.runError, el("strong", {}, "Choose an event file first"), el("span", { class: "banner__detail" }, "or press “Use sample file”"));
    return;
  }
  const token = ++runToken;
  setBusy(true);
  hideBanners();
  markUploadOption(`uploading ${file.name}…`);
  try {
    const events = await readUpload(file);
    const raw = await adapter.upload({ name: file.name, blame, events, service, window_start, window_end });
    if (token !== runToken) return;
    setBusy(false);
    uploadActive = true;
    markUploadOption(`uploaded incident — ${file.name}`);
    sessionStorage.setItem(UPLOAD_GONE_KEY, file.name);
    render(normalizeResult(raw));
  } catch (error) {
    if (token !== runToken) return;
    setBusy(false);
    clearUploadMarker();
    syncControls();
    renderFailure(toAdapterError(error));
  }
};

/**
 * An alert link (#69) prefills the form; it never runs a file the human has not
 * chosen, because the events are not in the URL — only the window and the blame line.
 */
const applyAlertPrefill = () => {
  const prefill = uploadPrefill(window.location.search);
  if (!hasPrefill(prefill)) return;
  $("#upload-service").value = prefill.service;
  $("#upload-from").value = prefill.from;
  $("#upload-to").value = prefill.to;
  $("#upload-blame").value = prefill.blame;
  ui.uploadBox.open = true;
  const status = $("#upload-status");
  status.hidden = false;
  status.textContent = "Alert prefill — choose the event file, check the window, then press “Run my incident”.";
};

$("#upload-form").addEventListener("submit", (event) => {
  event.preventDefault();
  runUpload();
});

$("#upload-sample").addEventListener("click", async () => {
  // Fills the form from the shipped sample so the flow is one click, not a file hunt.
  const text = await fetch("./sample-incident.csv").then((r) => r.text());
  const chooser = new DataTransfer();
  chooser.items.add(new File([text], "sample-incident.csv", { type: "text/csv" }));
  $("#upload-file").files = chooser.files;
  $("#upload-blame").value = "The v2.4.1 deploy broke checkout";
  await inspectChosenFile(" - press “Run my incident” to analyze it");
});

document.addEventListener("keydown", (event) => {
  const tag = event.target.tagName;
  if (["INPUT", "SELECT", "TEXTAREA"].includes(tag) || event.metaKey || event.ctrlKey || event.altKey) return;
  if (event.key.toLowerCase() !== "r") return;
  event.preventDefault();
  run();
});

initGuide($("#guide"), $("#how"), {
  "panel-obvious": ui.panelObvious.closest(".panel"),
  "panel-signals": ui.panelSignals.closest(".panel"),
  "panel-verified": ui.panelVerified.closest(".panel"),
});

applyAlertPrefill();
boot();
