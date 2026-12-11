"use strict";
const byId = id => document.getElementById(id);
const root = "/api/raw-evidence/batches";
const stages = {raw: "Raw returns", dem_raw: "Terrain + raw returns", c_scan: "Shallow depression scan", clump: "Nearby candidate", reference: "Reference pin"};
const origin = {synthetic: "Synthetic fixture", precomputed: "Precomputed import"};
const reviews = {new: "New", keep: "Keep", reject: "Reject", defer: "Defer"};
const outcomes = {unknown: "Unknown", cave_confirmed: "Cave observed", no_cave_observed: "No cave observed", inconclusive: "Inconclusive"};
let csrf = "", selected = null, opened = null, requestCounter = 0;
let importing = false;

function node(tag, value) {
  const element = document.createElement(tag);
  if (value !== undefined) element.textContent = value;
  return element;
}
function status(message) { byId("status").textContent = message; }
async function api(url, method = "GET", payload) {
  const headers = method === "GET" ? {} : {"Content-Type": "application/json", "X-CSRF-Token": csrf};
  const response = await fetch(url, {method, headers, body: payload === undefined ? undefined : JSON.stringify(payload)});
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 401 || response.status === 403) {
      const session = await fetch("/api/session").then(r => r.json()).catch(() => null);
      if (!session?.user || session.csrf !== csrf) {
        byId("workspace").hidden = true;
        byId("site").replaceChildren();
        byId("sites").replaceChildren();
        byId("batch-controls").replaceChildren();
        throw Error("Your session changed. Return to Discover to sign in.");
      }
    }
    throw Error(result.detail || "Terra could not complete this request.");
  }
  return result;
}
function run(action) {
  return async event => {
    event.preventDefault();
    status("");
    try { await action(event); }
    catch (error) { status(error.message); }
  };
}
function button(label, action) {
  const element = node("button", label);
  element.type = "button";
  element.onclick = run(action);
  return element;
}
function selectControl(label, options, current) {
  const wrapper = node("label", label);
  const select = node("select");
  for (const [key, name] of options instanceof Map ? options : Object.entries(options)) {
    const option = node("option", name);
    option.value = key;
    select.append(option);
  }
  select.value = String(current ?? "");
  wrapper.append(select);
  return [wrapper, select];
}
function path(batch, site) {
  const url = root + "/" + encodeURIComponent(batch);
  return site === undefined ? url : url + "/sites/" + encodeURIComponent(site);
}
async function loadBatches(wanted) {
  const ticket = ++requestCounter;
  const {batches} = await api(root);
  if (ticket !== requestCounter) return;
  const batch = batches.find(item => item.id === wanted) || batches[0];
  const holder = byId("batch-controls");
  holder.replaceChildren();
  if (!batch) {
    selected = opened = null;
    holder.append(node("p", "No imported batches yet."));
    byId("sites").replaceChildren();
    byId("site").replaceChildren();
    return;
  }
  const labels = Object.fromEntries(batches.map(item => [item.id, item.source.dataset + " · " + origin[item.source.kind]]));
  const [label, dropdown] = selectControl("Batch", labels, batch.id);
  dropdown.onchange = run(() => openBatch(dropdown.value));
  holder.append(label);
  await openBatch(batch.id);
}
async function openBatch(id) {
  const ticket = ++requestCounter;
  opened = null;
  byId("site").replaceChildren();
  byId("sites").replaceChildren(node("p", "Loading sites…"));
  try {
    const data = await api(path(id));
    if (ticket !== requestCounter) return;
    selected = data;
    renderBatch();
    const first = data.sites.find(site => site.stage !== "reference" && site.letter !== "S") || data.sites[0];
    await openSite(first.id);
  } catch (error) {
    if (ticket === requestCounter) byId("sites").replaceChildren(node("p", "Select a batch or reload to retry."));
    throw error;
  }
}
function renderBatch() {
  const {batch, sites} = selected;
  const holder = byId("batch-controls");
  holder.querySelector(".batch-actions")?.remove();
  const actions = node("div");
  actions.className = "batch-actions";
  const eligible = sites.some(site => site.review === "keep" && site.stage !== "reference" && ["A", "B", "C"].includes(site.letter));
  if (batch.source.kind === "precomputed" && eligible) {
    for (const format of ["gpx", "geojson"]) {
      const a = node("a", "Export kept · " + format.toUpperCase());
      a.href = path(batch.id) + "/export." + format;
      a.download = "";
      actions.append(a);
    }
  }
  const removal = node("details");
  removal.append(node("summary", "Remove batch"));
  removal.append(button("Remove this import and its reviews", async () => {
    await api(path(batch.id), "DELETE");
    await loadBatches();
    status("Batch removed.");
  }));
  actions.append(removal);
  holder.append(actions);
  const list = byId("sites");
  list.replaceChildren();
  const groups = [
    ["Candidates", site => site.stage !== "reference" && site.letter !== "S" && site.letter !== "?"],
    ["Uncertain and excluded", site => site.stage !== "reference" && ["S", "?"].includes(site.letter)],
    ["Reference pins", site => site.stage === "reference"],
  ];
  for (const [title, filter] of groups) {
    const subset = sites.filter(filter);
    if (!subset.length) continue;
    const ul = node("ul");
    for (const site of subset) {
      const li = node("li");
      const label = [site.id, site.letter, reviews[site.review]].filter(Boolean).join(" · ");
      const target = button(label, () => openSite(site.id));
      target.setAttribute("aria-current", String(site.id === opened?.id));
      li.append(target);
      ul.append(li);
    }
    list.append(node("h3", title), ul);
  }
}
async function openSite(id) {
  const url = path(selected.batch.id, id);
  const ticket = ++requestCounter;
  const site = await api(url);
  if (ticket !== requestCounter) return;
  opened = site;
  renderBatch();
  renderSite(site, selected.batch.source, url);
}
function plot(title, points, horizontal, vertical, horizontalUnit, verticalUnit, slice) {
  const figure = node("figure");
  figure.append(node("figcaption", title));
  const dense = slice ? points.filter(point => Math.abs(point[slice]) <= 1) : points;
  if (!dense.length) {
    figure.append(node("p", "No samples in this view."));
    return figure;
  }
  const canvas = node("canvas");
  canvas.width = 420;
  canvas.height = 250;
  canvas.setAttribute("role", "img");
  canvas.setAttribute("aria-label", title + " showing " + dense.length + " point samples");
  figure.append(canvas);
  const ctx = canvas.getContext("2d");
  if (!ctx) return figure;
  const [left, top, width, height] = [48, 12, 350, 196];
  const xValues = dense.map(p => p[horizontal]), yValues = dense.map(p => p[vertical]);
  const xMin = Math.min(-1, ...xValues), xMax = Math.max(1, ...xValues);
  const yMin = Math.min(-1, ...yValues), yMax = Math.max(1, ...yValues);
  const x = n => left + ((n - xMin) / (xMax - xMin)) * width;
  const y = n => top + height - ((n - yMin) / (yMax - yMin)) * height;
  const format = n => Number(n.toFixed(1)).toString();
  ctx.font = "13px system-ui";
  ctx.strokeStyle = "#748087";
  ctx.strokeRect(left, top, width, height);
  ctx.beginPath();
  ctx.moveTo(left, y(0));
  ctx.lineTo(left + width, y(0));
  ctx.moveTo(x(0), top);
  ctx.lineTo(x(0), top + height);
  ctx.stroke();
  ctx.fillStyle = "#dfe6e9";
  ctx.fillText(format(yMax), 4, top + 10);
  ctx.fillText(format(yMin), 4, top + height);
  ctx.fillText(format(xMin), left, top + height + 16);
  ctx.fillText(format(xMax), left + width - 35, top + height + 16);
  ctx.fillText(horizontal + " (" + horizontalUnit + ") · " + vertical + " (" + verticalUnit + ")", left, 243);
  for (const point of dense) {
    ctx.fillStyle = {ground: "#efc087", low: "#ff7570", other: "#9fc5d7"}[point.role];
    ctx.beginPath();
    ctx.arc(x(point[horizontal]), y(point[vertical]), point.role === "low" ? 4 : 2.5, 0, 2 * Math.PI);
    ctx.fill();
  }
  return figure;
}
function renderSite(site, source, url) {
  const holder = byId("site");
  const units = source.horizontal_unit;
  const {support} = site;
  holder.replaceChildren(node("h2", site.id));
  holder.append(node("p", [origin[source.kind], stages[site.stage], site.letter && "Category " + site.letter].filter(Boolean).join(" · ")));
  if (site.source_label) holder.append(node("p", "Original rating: " + site.source_label));
  if (site.stage !== "reference") {
    holder.append(node("p", [
      support.depth === null ? "No below-reference samples" : support.depth.toFixed(1) + " " + source.vertical_unit + " maximum offset below reference",
      support.returns + " distinct low sample positions",
    ].join(" · ")));
  }
  const details = node("details");
  details.append(node("summary", "Source and sample support"));
  details.append(node("p", source.dataset + " · " + source.run_id + " · " + source.processor));
  details.append(node("p", [source.source_crs, source.vertical_datum, source.reference_surface, source.acquired_on].filter(Boolean).join(" · ")));
  details.append(node("p", "WGS84 waypoint " + site.lat.toFixed(6) + ", " + site.lon.toFixed(6)));
  if (site.source_x !== null) details.append(node("p", "Original XY " + site.source_x + ", " + site.source_y));
  if (source.kind === "precomputed") details.append(node("p", "Independent detection has not been established for this import."));
  if (source.tile_ids.length) details.append(node("p", "Tiles: " + source.tile_ids.join(", ")));
  details.append(node("p", "Recorded IDs in low samples: " + [
    ["pulse", support.pulses], ["source", support.sources], ["acquisition", support.acquisitions],
  ].map(([label, count]) => label + " " + (count ?? "unknown")).join(" · ")));
  if (support.acquisitions !== null) details.append(node("p", "Acquisition IDs are supplied metadata. Flight independence is unverified."));
  const classes = Object.entries(site.points.reduce((counts, point) => {
    const key = point.classification ?? "unknown";
    counts[key] = (counts[key] || 0) + 1;
    return counts;
  }, {}));
  if (classes.length) details.append(node("p", "Sample classes: " + classes.map(([key, count]) => key + " (" + count + ")").join(", ")));
  if (site.score !== null) details.append(node("p", "Source score " + site.score + " · " + site.score_meaning));
  holder.append(details);
  if (site.warnings.length) {
    const warnings = node("ul");
    warnings.className = "evidence-warnings";
    for (const warning of site.warnings) warnings.append(node("li", warning));
    holder.append(warnings);
  }
  if (site.points.length) {
    const charts = node("div");
    charts.className = "charts";
    charts.append(
      plot("Plan", site.points, "east", "north", units, units),
      plot("West–east section", site.points, "east", "dz", units, source.vertical_unit, "north"),
      plot("South–north section", site.points, "north", "dz", units, source.vertical_unit, "east"),
    );
    holder.append(charts, node("p", "Red: low · Tan: ground · Blue: other. Sections use a ±1 " + units + " slice and independent axis scales."));
  }
  const form = node("form");
  const controls = node("div");
  controls.className = "review-controls";
  const [reviewLabel, review] = selectControl("Review", reviews, site.review);
  const [priorityLabel, priority] = selectControl("Priority (5 highest)", new Map([["", "None"], ["1", "1"], ["2", "2"], ["3", "3"], ["4", "4"], ["5", "5"]]), site.priority);
  const [outcomeLabel, outcome] = selectControl("Field outcome", outcomes, site.outcome);
  controls.append(reviewLabel, priorityLabel);
  if (source.kind !== "synthetic") controls.append(outcomeLabel);
  const noteLabel = node("label", "Review / field notes");
  const note = node("textarea");
  note.maxLength = 1500;
  note.value = site.note;
  noteLabel.append(note);
  const submit = node("button", "Save review");
  submit.className = "primary";
  form.append(controls, noteLabel, submit);
  form.onsubmit = run(async () => {
    const ticket = requestCounter;
    submit.disabled = true;
    try {
      const saved = await api(url, "PUT", {
        review: review.value, priority: priority.value ? Number(priority.value) : null,
        outcome: outcome.value, note: note.value, version: site.version,
      });
      if (ticket !== requestCounter) return;
      const index = selected.sites.findIndex(item => item.id === saved.id);
      selected.sites[index] = saved;
      opened = saved;
      renderBatch();
      renderSite(saved, source, url);
      status("Review saved.");
    } finally { submit.disabled = false; }
  });
  holder.append(form);
}
async function importEvidence(payload) {
  if (importing) return false;
  importing = true;
  const controls = [...byId("import-form").querySelectorAll("button")];
  controls.forEach(button => { button.disabled = true; });
  try {
    const result = await api(root, "POST", payload);
    await loadBatches(result.batch.id);
    status(result.reused ? "This batch was already imported. Reviews kept." : "Evidence imported.");
    return true;
  } finally {
    importing = false;
    controls.forEach(button => { button.disabled = false; });
  }
}
byId("import-form").onsubmit = run(async () => {
  const input = byId("import-file");
  const file = input.files[0];
  if (!file || file.size > 512 * 1024) throw Error("Choose a JSON file up to 512 KB.");
  let payload;
  try { payload = JSON.parse(await file.text()); }
  catch { throw Error("This file does not contain valid JSON."); }
  if (await importEvidence(payload)) input.value = "";
});
byId("example").onclick = run(async () => {
  const response = await fetch("/raw-evidence.json");
  if (!response.ok) throw Error("The synthetic example is unavailable.");
  await importEvidence(await response.json());
});
(async () => {
  try {
    const session = await api("/api/session");
    if (!session.user) throw Error("Sign in from Discover to review private evidence.");
    csrf = session.csrf;
    await loadBatches();
    byId("workspace").hidden = false;
  } catch (error) { status(error.message); }
})();
