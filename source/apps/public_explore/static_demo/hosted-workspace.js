(() => {
  "use strict";
  const header = document.querySelector("body > header");
  if (!header || document.getElementById("terra-workspace")) return;

  const limit = 5 * 1024 * 1024;
  const controls = document.createElement("div");
  controls.className = "workspace-controls";
  controls.innerHTML = `
    <a id="workspace-sign-in" class="button" target="_top" hidden>Sign in</a>
    <button id="workspace-add-cave" class="primary" type="button" hidden>Add cave</button>
    <button id="workspace-files" type="button" hidden>Files</button>
    <button id="workspace-account" type="button" hidden>Account</button>`;
  header.append(controls);

  const dialog = document.createElement("dialog");
  dialog.id = "terra-workspace";
  dialog.setAttribute("aria-labelledby", "workspace-title");
  dialog.innerHTML = `
    <div class="workspace-heading">
      <h2 id="workspace-title">Private files</h2>
      <button id="workspace-close" type="button" aria-label="Close" autofocus>×</button>
    </div>
    <p id="workspace-status" role="status" aria-live="polite"></p>
    <button id="workspace-retry" type="button" hidden>Try again</button>
    <a id="workspace-dialog-sign-in" class="button" target="_top" hidden>Sign in with ChatGPT</a>
    <section id="workspace-file-view" hidden>
      <form id="workspace-upload">
        <label for="workspace-upload-file">Choose a file</label>
        <input id="workspace-upload-file" type="file" required
          accept=".pdf,.txt,.jpg,.jpeg,.png,.webp" aria-describedby="workspace-size-hint">
        <span id="workspace-size-hint" class="workspace-muted">PDF, TXT, JPG, PNG or WebP · Up to 5 MB</span>
        <label for="workspace-place">Place <span class="workspace-muted">(optional)</span></label>
        <input id="workspace-place" type="text" maxlength="160" autocomplete="off">
        <button class="primary" type="submit">Upload</button>
      </form>
      <ul id="workspace-list" aria-label="Private files"></ul>
      <p id="workspace-empty" class="workspace-muted">No files yet.</p>
    </section>
    <section id="workspace-account-view" hidden>
      <div class="workspace-account-row">
        <span id="workspace-display-name"></span>
        <a id="workspace-sign-out" target="_top">Sign out</a>
      </div>
      <details id="workspace-key-details">
        <summary>Recovery code</summary>
        <p>Save a code to recover your files if you lose this sign-in. Anyone with the code can take ownership of your files.</p>
        <button id="workspace-key" type="button">Create recovery code</button>
        <div id="workspace-key-result" hidden>
          <label for="workspace-code">Save this code somewhere private. It’s shown once.</label>
          <input id="workspace-code" type="text" autocomplete="off" spellcheck="false" readonly>
          <button type="button" id="workspace-copy">Copy code</button>
        </div>
      </details>
      <details id="workspace-restore-details" hidden>
        <summary>Recover files and pins</summary>
        <form id="workspace-restore">
          <label for="workspace-restore-code">Recovery code from your previous account</label>
          <input id="workspace-restore-code" type="password" autocomplete="off" spellcheck="false" required>
          <button type="submit">Recover files and pins</button>
        </form>
      </details>
    </section>`;
  document.body.append(dialog);
  const $ = id => document.getElementById("workspace-" + id);
  let snapshot = null;
  let view = "files";
  let loading = 0;
  let busy = false;

  function authLinks() {
    const returnTo = encodeURIComponent(location.pathname + location.search + location.hash);
    for (const id of ["sign-in", "dialog-sign-in"]) $(id).href = "/signin-with-chatgpt?return_to=" + returnTo;
    $("sign-out").href = "/signout-with-chatgpt?return_to=" + returnTo;
  }
  authLinks();
  window.addEventListener("hashchange", authLinks);

  async function request(path = "", options = {}) {
    const headers = options.method ? {"X-Terra-Request": "workspace", ...options.headers} : {};
    const response = await fetch("/api/workspace" + path, {
      credentials: "same-origin", cache: "no-store", ...options, headers
    });
    if (response.status === 401) {
      ++loading;
      snapshot = {user: null};
      clearSensitive();
      render();
    }
    if (response.status === 204) return {};
    let data = null;
    if (response.headers.get("content-type")?.includes("application/json")) data = await response.json();
    if (!response.ok || !data) {
      throw new Error(typeof data?.detail === "string" ? data.detail : "Couldn’t reach your account. Try again.");
    }
    return data;
  }

  function message(value, error = false) {
    $("status").textContent = value;
    $("status").classList.toggle("workspace-error", error);
  }

  function clearSensitive() {
    $("code").value = "";
    $("key-result").hidden = true;
    $("key-details").open = false;
    $("restore-details").open = false;
    $("restore").reset();
    $("upload").reset();
    $("list").replaceChildren();
    $("display-name").textContent = "";
  }

  function sizeText(size) {
    if (size < 1024) return size + " B";
    if (size < 1024 * 1024) return Math.ceil(size / 1024) + " KB";
    return (size / (1024 * 1024)).toFixed(1) + " MB";
  }

  function render() {
    const signedIn = Boolean(snapshot?.user);
    $("sign-in").hidden = !snapshot || signedIn;
    pins.session();
    $("files").hidden = !signedIn;
    // A failed connection still leaves a way to retry from the header.
    $("account").hidden = Boolean(snapshot) && !signedIn;
    if (!dialog.open) return;
    $("title").textContent = view === "files" ? "Private files" : "Account";
    $("file-view").hidden = !signedIn || view !== "files";
    $("account-view").hidden = !signedIn || view !== "account";
    $("dialog-sign-in").hidden = !snapshot || signedIn;
    if (!signedIn) return;
    const files = snapshot.files;
    $("display-name").textContent = snapshot.user.name;
    $("key").textContent = snapshot.recovery_configured ? "Replace recovery code" : "Create recovery code";
    // Pins count as content too: a restore never replaces a workspace that holds files or pins.
    $("restore-details").hidden = files.length > 0 || snapshot.pin_count > 0;
    $("empty").hidden = files.length > 0;
    $("list").replaceChildren();
    for (const file of files) {
      const item = document.createElement("li");
      const description = document.createElement("div");
      const download = document.createElement("a");
      download.href = "/api/workspace/files/" + encodeURIComponent(file.id);
      download.download = file.name;
      download.textContent = file.name;
      const meta = document.createElement("span");
      meta.textContent = [file.place, sizeText(file.size)].filter(Boolean).join(" · ");
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "Delete";
      remove.setAttribute("aria-label", "Delete " + file.name);
      remove.addEventListener("click", () => {
        if (!busy && window.confirm("Delete “" + file.name + "”?")) {
          run(async () => {
            await request("/files/" + encodeURIComponent(file.id), {method:"DELETE"});
            snapshot.files = snapshot.files.filter(entry => entry.id !== file.id);
            render();
            message("File deleted.");
            $("upload-file").focus();
          });
        }
      });
      description.append(download, meta);
      item.append(description, remove);
      $("list").append(item);
    }
  }

  async function refresh() {
    const sequence = ++loading;
    $("retry").hidden = true;
    try {
      const next = await request();
      if (sequence !== loading) return;
      snapshot = next;
      render();
      message(!next.user && dialog.open ? "Sign in to open your private files." : "");
    } catch (error) {
      if (sequence !== loading) return;
      snapshot = null;
      clearSensitive();
      render();
      message(error.message, true);
      $("retry").hidden = false;
    }
  }

  async function run(task) {
    if (busy) return;
    busy = true;
    const activeControls = [...dialog.querySelectorAll("button,input")].filter(node => !node.disabled);
    activeControls.forEach(node => node.disabled = true);
    try {
      await task();
    } catch (error) {
      message(error.message || "Something went wrong. Try again.", true);
    } finally {
      busy = false;
      activeControls.forEach(node => node.disabled = false);
    }
  }

  function open(nextView) {
    if (busy) return;
    clearSensitive();
    view = nextView;
    const detail = document.getElementById("detail");
    if (view === "files" && detail?.getClientRects().length) {
      $("place").value = (detail.querySelector("h1,h2")?.textContent || "").trim().slice(0, 160);
    }
    message("Loading…");
    if (!dialog.open) dialog.showModal();
    // Read ownership again before displaying private records.
    $("file-view").hidden = true;
    $("account-view").hidden = true;
    $("dialog-sign-in").hidden = true;
    $("title").textContent = view === "files" ? "Private files" : "Account";
    refresh();
  }

  $("files").addEventListener("click", () => open("files"));
  $("account").addEventListener("click", () => open("account"));
  $("close").addEventListener("click", () => dialog.close());
  $("retry").addEventListener("click", refresh);
  dialog.addEventListener("cancel", event => { if (busy) event.preventDefault(); });
  dialog.addEventListener("close", () => {
    clearSensitive();
    if (snapshot?.user) snapshot = {user: snapshot.user};
    message("");
  });

  $("upload").addEventListener("submit", event => {
    event.preventDefault();
    const file = $("upload-file").files[0];
    if (!file) return;
    if (file.size === 0 || file.size > limit) {
      message("Choose a nonempty file no larger than 5 MB.", true);
      return;
    }
    run(async () => {
      message("Uploading…");
      const form = new FormData();
      form.set("file", file);
      form.set("place", $("place").value.trim());
      await request("/files", {method:"POST", body:form});
      $("upload-file").value = "";
      await refresh();
      if (snapshot?.user) message("File uploaded.");
    });
  });

  $("key").addEventListener("click", () => {
    if (snapshot?.recovery_configured && !window.confirm("Replace the recovery code? The previous code will stop working.")) return;
    run(async () => {
      const {code} = await request("/recovery-key", {method:"POST"});
      snapshot.recovery_configured = true;
      render();
      $("code").value = code;
      $("key-result").hidden = false;
      $("code").disabled = false;
      $("code").focus();
      $("code").select();
      message("Recovery code created.");
    });
  });
  $("copy").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText($("code").value);
      message("Recovery code copied.");
    } catch {
      $("code").focus();
      $("code").select();
      message("Select and copy the recovery code.");
    }
  });
  $("restore").addEventListener("submit", event => {
    event.preventDefault();
    const code = $("restore-code").value.trim();
    if (!code || !window.confirm("Move the previous account’s files and pins to this account? The recovery code can only be used once.")) return;
    run(async () => {
      await request("/recover", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({code})});
      clearSensitive();
      view = "files";
      await refresh();
      pins.reload();
      if (snapshot?.user) message("Files and pins recovered. Create a new recovery code in Account.");
    });
  });

  // ---- Cave pins: real, account-owned points shown on the map ----
  // Private pins are fetched only for the signed-in owner. Public pins come from a separate list that carries no account identity.
  const pins = (() => {
    const app = window.TerraApp, map = app?.map, mapEl = document.getElementById("map"), area = document.getElementById("map-area");
    const enabled = Boolean(map && window.L && mapEl && area);
    const PUBLIC_WARNING = "Make this pin public? Anyone who visits Terra, including people who are not signed in, will see its name, notes and location, labeled as contributed by a Terra user. Your account details are not shown. Cave locations can be sensitive; share only where that is appropriate.";
    const cave = document.createElement("dialog");
    cave.id = "terra-pins";
    cave.setAttribute("aria-labelledby", "cave-title");
    cave.innerHTML = `
      <div class="workspace-heading">
        <h2 id="cave-title">Add cave</h2>
        <button id="cave-close" type="button" aria-label="Close">×</button>
      </div>
      <p id="cave-status" role="status" aria-live="polite"></p>
      <section id="cave-signed-out" hidden>
        <p>Sign in to add a cave pin. Pins are private unless you choose to make them public.</p>
        <a id="cave-sign-in" class="button primary" target="_top">Sign in with ChatGPT</a>
      </section>
      <section id="cave-signed-in" hidden>
        <form id="cave-form" novalidate>
          <label for="cave-name">Name</label>
          <input id="cave-name" type="text" maxlength="120" autocomplete="off" required>
          <label for="cave-notes">Notes <span class="workspace-muted">(optional)</span></label>
          <textarea id="cave-notes" rows="3" maxlength="1000"></textarea>
          <fieldset>
            <legend>Location</legend>
            <div class="cave-row">
              <button id="cave-pick" type="button">Pick on map</button>
              <button id="cave-center" type="button">Use map center</button>
            </div>
            <div class="cave-coordinates">
              <label for="cave-lat">Latitude</label>
              <input id="cave-lat" type="text" inputmode="decimal" autocomplete="off" spellcheck="false" placeholder="39.12345">
              <label for="cave-lng">Longitude</label>
              <input id="cave-lng" type="text" inputmode="decimal" autocomplete="off" spellcheck="false" placeholder="-86.12345">
            </div>
          </fieldset>
          <fieldset>
            <legend>Who can see this pin</legend>
            <label class="cave-choice"><input type="radio" name="visibility" value="private" checked>
              <span><b>Private</b> <span class="workspace-muted">Only you, when signed in.</span></span></label>
            <label class="cave-choice"><input type="radio" name="visibility" value="public">
              <span><b>Public</b> <span class="workspace-muted">Everyone sees the name, notes and location, labeled as contributed by a Terra user. Your account details are not shown.</span></span></label>
          </fieldset>
          <button class="primary" type="submit">Save pin</button>
        </form>
        <h3 id="cave-list-title">Your pins</h3>
        <ul id="cave-list" aria-labelledby="cave-list-title"></ul>
        <p id="cave-empty" class="workspace-muted">No pins yet.</p>
      </section>`;
    document.body.append(cave);
    const banner = document.createElement("div");
    banner.className = "cave-banner";
    banner.setAttribute("role", "status");
    banner.hidden = true;
    banner.innerHTML = `<span>Click or tap the map where the cave is. Zoom in first for accuracy.</span><button type="button">Cancel</button>`;
    const note = document.createElement("div");
    note.className = "cave-note";
    note.setAttribute("role", "status");
    note.hidden = true;
    note.textContent = "Zoom in to see every community pin in this view.";
    if (enabled) area.append(banner, note);
    const $c = id => document.getElementById("cave-" + id);
    const fold = value => value.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();

    const mine = new Map(), community = new Map(), marks = new Map();
    let state = "unknown", mineSequence = 0, generation = 0, timer = 0, controller = null;
    let busyNow = false, keepForm = false, picking = false, pressed = null, layer = null;
    if (enabled) {
      map.createPane("caveLayer").style.zIndex = 620;
      layer = L.layerGroup().addTo(map);
    }

    function signInLink() {
      $c("sign-in").href = "/signin-with-chatgpt?return_to=" + encodeURIComponent(location.pathname + location.search + location.hash);
    }
    signInLink();
    window.addEventListener("hashchange", signInLink);

    function status(text, error = false) {
      $c("status").textContent = text;
      $c("status").classList.toggle("workspace-error", error);
    }
    // Popup actions have no dialog to report in, so they use the map's own message line.
    function tell(text, error = false) {
      if (cave.open) status(text, error);
      else if (app?.message) app.message(text);
    }
    async function guarded(task) {
      if (busyNow) return;
      busyNow = true;
      const controls = [...cave.querySelectorAll("button,input,textarea")].filter(node => !node.disabled);
      controls.forEach(node => node.disabled = true);
      try { await task(); }
      catch (error) { tell(error.message || "Something went wrong. Try again.", true); }
      finally { busyNow = false; controls.forEach(node => node.disabled = false); }
    }
    const json = body => ({method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
    const coordinates = pin => pin.lat.toFixed(5) + ", " + pin.lng.toFixed(5);
    const KIND_TEXT = {private: "private pin", shared: "public pin you added", community: "community pin"};

    // Pins are user-reported points. Search and filters apply only where they can truthfully apply.
    function showsUnderFilters(pin) {
      const type = document.getElementById("type")?.value, access = document.getElementById("access")?.value;
      if (type && type !== "Cave") return false;
      if (access && access !== "Unknown") return false;
      const query = fold(document.getElementById("search")?.value || "").trim();
      if (!query) return true;
      const text = fold(pin.name + " " + (pin.notes || ""));
      return query.split(/\s+/).every(word => text.includes(word));
    }

    function visibilityButton(pin) {
      const button = document.createElement("button");
      const next = pin.visibility === "public" ? "private" : "public";
      button.type = "button";
      button.textContent = next === "public" ? "Make public" : "Make private";
      button.setAttribute("aria-label", button.textContent + ": " + pin.name);
      button.addEventListener("click", () => changeVisibility(pin, next));
      return button;
    }
    function removeButton(pin) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "danger";
      button.textContent = "Remove";
      button.setAttribute("aria-label", "Remove " + pin.name);
      button.addEventListener("click", () => removePin(pin));
      return button;
    }

    function popup(pin) {
      const box = document.createElement("div");
      box.className = "cave-popup";
      const title = document.createElement("h3");
      title.textContent = pin.name;
      const label = document.createElement("p");
      label.className = "cave-popup-label";
      label.textContent = pin.kind === "community"
        ? "Contributed by " + (pin.contributed_by || "a Terra user") + " · location not verified"
        : pin.kind === "shared" ? "Public · added by you" : "Private · only you can see this";
      box.append(title, label);
      if (pin.notes) {
        const text = document.createElement("p");
        text.className = "cave-popup-notes";
        text.textContent = pin.notes;
        box.append(text);
      }
      const where = document.createElement("p");
      where.className = "cave-popup-where";
      where.textContent = coordinates(pin);
      box.append(where);
      if (pin.kind !== "community") {
        const actions = document.createElement("div");
        actions.className = "cave-row";
        actions.append(visibilityButton(pin), removeButton(pin));
        box.append(actions);
      }
      return box;
    }

    function redraw() {
      if (!enabled) return;
      const wanted = new Map();
      for (const pin of community.values()) if (!mine.has(pin.id)) wanted.set(pin.id, {...pin, kind: "community"});
      for (const pin of mine.values()) wanted.set(pin.id, {...pin, kind: pin.visibility === "public" ? "shared" : "private"});
      for (const [id, entry] of marks) {
        if (!wanted.has(id) || !showsUnderFilters(wanted.get(id))) { layer.removeLayer(entry.marker); marks.delete(id); }
      }
      for (const [id, pin] of wanted) {
        if (!showsUnderFilters(pin)) continue;
        const key = JSON.stringify([pin.kind, pin.name, pin.notes, pin.lat, pin.lng, pin.contributed_by]);
        const old = marks.get(id);
        if (old?.key === key) continue;
        const reopen = old?.marker.isPopupOpen();
        if (old) layer.removeLayer(old.marker);
        const marker = L.marker([pin.lat, pin.lng], {
          pane: "caveLayer", riseOnHover: true, title: pin.name + " (" + KIND_TEXT[pin.kind] + ")",
          icon: L.divIcon({className: "cave-pin cave-pin-" + pin.kind, html: "<span></span>", iconSize: [32, 32]})
        }).bindPopup(popup(pin), {maxWidth: 300, className: "cave-popup-frame"}).addTo(layer);
        marks.set(id, {marker, key});
        if (reopen) marker.openPopup();
      }
    }

    async function loadCommunity() {
      if (!enabled) return;
      clearTimeout(timer);
      controller?.abort();
      const current = controller = new AbortController(), started = generation, bounds = map.getBounds();
      const bbox = [bounds.getWest(), Math.max(-90, bounds.getSouth()), bounds.getEast(), Math.min(90, bounds.getNorth())]
        .map(value => value.toFixed(5)).join(",");
      try {
        const response = await fetch("/api/workspace/pins/public?bbox=" + bbox,
          {credentials: "omit", cache: "no-store", signal: current.signal});
        if (!response.ok) return;
        const data = await response.json();
        if (controller !== current || started !== generation || !Array.isArray(data.pins)) return;
        community.clear();
        for (const pin of data.pins) community.set(pin.id, pin);
        note.hidden = !data.truncated;
        redraw();
      } catch {
        // Keep what is already shown; nothing is invented when the list cannot load.
      }
    }
    const scheduleCommunity = () => { clearTimeout(timer); timer = setTimeout(loadCommunity, 300); };

    async function loadMine() {
      const sequence = ++mineSequence;
      try {
        const data = await request("/pins");
        if (sequence !== mineSequence || state !== "in") return;
        mine.clear();
        for (const pin of data.pins) mine.set(pin.id, pin);
        if (snapshot?.user) snapshot.pin_count = mine.size;
        redraw();
        renderList();
      } catch (error) {
        if (sequence === mineSequence && cave.open) status(error.message, true);
      }
    }

    function showSections() {
      $c("signed-out").hidden = state === "in";
      $c("signed-in").hidden = state !== "in";
    }

    function session() {
      const next = !snapshot ? "unknown" : snapshot.user ? "in" : "out";
      $("add-cave").hidden = !enabled || !snapshot;
      if (next === state) return;
      state = next;
      ++mineSequence;
      ++generation;
      mine.clear();
      redraw();
      renderList();
      if (state === "in") loadMine();
      loadCommunity();
      if (cave.open) showSections();
    }
    function clear() {
      state = "unknown";
      ++mineSequence;
      ++generation;
      if (picking) stopPicking();
      if (cave.open) cave.close();
      mine.clear();
      redraw();
      renderList();
    }

    function renderList() {
      const list = $c("list");
      list.replaceChildren();
      $c("empty").hidden = mine.size > 0;
      for (const pin of mine.values()) {
        const item = document.createElement("li");
        const description = document.createElement("div");
        const name = document.createElement("b");
        name.textContent = pin.name;
        const meta = document.createElement("span");
        meta.textContent = (pin.visibility === "public" ? "Public" : "Private") + " · " + coordinates(pin);
        description.append(name, meta);
        const actions = document.createElement("div");
        actions.className = "cave-row";
        const show = document.createElement("button");
        show.type = "button";
        show.textContent = "Show";
        show.setAttribute("aria-label", "Show " + pin.name + " on the map");
        show.addEventListener("click", () => { cave.close(); reveal(pin); });
        actions.append(show, visibilityButton(pin), removeButton(pin));
        item.append(description, actions);
        list.append(item);
      }
    }

    function reveal(pin) {
      map.setView([pin.lat, pin.lng], Math.max(map.getZoom(), 12));
      const entry = marks.get(pin.id);
      if (entry) entry.marker.openPopup();
      else if (app.message) app.message("Your current search or filters hide this pin. Clear them to see it.");
    }

    function changeVisibility(pin, visibility) {
      if (visibility === "public" && !window.confirm(PUBLIC_WARNING)) return;
      guarded(async () => {
        const data = await request("/pins/" + encodeURIComponent(pin.id), {...json({visibility}), method: "PATCH"});
        mine.set(data.pin.id, data.pin);
        ++generation;
        redraw();
        renderList();
        loadCommunity();
        tell(visibility === "public" ? "Pin is now public." : "Pin is now private.");
      });
    }
    function removePin(pin) {
      if (!window.confirm("Remove “" + pin.name + "”? This can’t be undone.")) return;
      guarded(async () => {
        await request("/pins/" + encodeURIComponent(pin.id), {method: "DELETE"});
        mine.delete(pin.id);
        community.delete(pin.id);
        if (snapshot?.user) snapshot.pin_count = mine.size;
        ++generation;
        redraw();
        renderList();
        loadCommunity();
        tell("Pin removed.");
      });
    }

    const NUMBER = /^-?\d+(\.\d+)?$/;
    function parseNumber(text, limit) {
      const value = text.trim();
      return NUMBER.test(value) && Math.abs(Number(value)) <= limit ? Number(value) : null;
    }
    // "39.12, -86.5" pasted into either box fills both.
    function splitPair(event) {
      const pair = /^\s*(-?\d+(?:\.\d+)?)\s*[,\s]\s*(-?\d+(?:\.\d+)?)\s*$/.exec(event.target.value);
      if (!pair) return;
      $c("lat").value = pair[1];
      $c("lng").value = pair[2];
    }
    $c("lat").addEventListener("input", splitPair);
    $c("lng").addEventListener("input", splitPair);

    function resetForm() {
      $c("form").reset();
      $c("lat").value = "";
      $c("lng").value = "";
    }

    $c("form").addEventListener("submit", event => {
      event.preventDefault();
      const name = $c("name").value.trim(), notes = $c("notes").value.trim();
      const lat = parseNumber($c("lat").value, 90), lng = parseNumber($c("lng").value, 180);
      const visibility = $c("form").elements.visibility.value;
      if (!name) { status("Enter a name for the cave.", true); $c("name").focus(); return; }
      if (lat === null || lng === null) {
        status("Choose a location on the map, or enter a latitude (−90 to 90) and longitude (−180 to 180) as decimal numbers.", true);
        (lat === null ? $c("lat") : $c("lng")).focus();
        return;
      }
      if (visibility === "public" && !window.confirm(PUBLIC_WARNING)) return;
      guarded(async () => {
        status("Saving…");
        const data = await request("/pins", json({name, notes, lat, lng, visibility}));
        mine.set(data.pin.id, data.pin);
        if (snapshot?.user) snapshot.pin_count = mine.size;
        ++generation;
        resetForm();
        status("");
        cave.close();
        redraw();
        renderList();
        reveal(data.pin);
        loadCommunity();
      });
    });

    function startPicking() {
      picking = true;
      keepForm = true;
      cave.close();
      banner.hidden = false;
      mapEl.classList.add("cave-picking");
      pressed = null;
      mapEl.addEventListener("pointerdown", onPickDown, true);
      mapEl.addEventListener("click", onPick, true);
      document.addEventListener("keydown", onPickKey, true);
      banner.querySelector("button").focus();
    }
    function stopPicking() {
      picking = false;
      banner.hidden = true;
      mapEl.classList.remove("cave-picking");
      mapEl.removeEventListener("pointerdown", onPickDown, true);
      mapEl.removeEventListener("click", onPick, true);
      document.removeEventListener("keydown", onPickKey, true);
    }
    function onPickDown(event) { pressed = [event.clientX, event.clientY]; }
    function onPick(event) {
      // Map buttons keep working, and the click that ends a drag is not a pick.
      if (event.target.closest(".leaflet-control, .leaflet-popup")) return;
      if (pressed && Math.hypot(event.clientX - pressed[0], event.clientY - pressed[1]) > 8) return;
      event.preventDefault();
      event.stopPropagation();
      const point = map.mouseEventToLatLng(event).wrap();
      $c("lat").value = point.lat.toFixed(6);
      $c("lng").value = point.lng.toFixed(6);
      stopPicking();
      cave.showModal();
      status("Location set. Review it, then save.");
      $c("name").focus();
    }
    function onPickKey(event) {
      if (event.key !== "Escape") return;
      event.preventDefault();
      stopPicking();
      cave.showModal();
    }
    banner.querySelector("button").addEventListener("click", () => { stopPicking(); cave.showModal(); });
    $c("pick").addEventListener("click", startPicking);
    $c("center").addEventListener("click", () => {
      const point = map.getCenter().wrap();
      $c("lat").value = point.lat.toFixed(6);
      $c("lng").value = point.lng.toFixed(6);
      status("Using the center of the map. Zoom in and pick on the map for a more exact spot.");
    });

    function open() {
      if (!enabled || busyNow) return;
      status("");
      showSections();
      renderList();
      if (!cave.open) cave.showModal();
      if (state === "in") $c("name").focus();
    }
    $("add-cave").addEventListener("click", open);
    $c("close").addEventListener("click", () => cave.close());
    cave.addEventListener("cancel", event => { if (busyNow) event.preventDefault(); });
    cave.addEventListener("close", () => {
      // Closing to pick a spot on the map keeps what was typed; any other close discards it.
      if (keepForm) { keepForm = false; return; }
      resetForm();
      status("");
    });

    if (enabled) {
      map.on("moveend", scheduleCommunity);
      for (const id of ["search", "type", "access"]) {
        document.getElementById(id)?.addEventListener(id === "search" ? "input" : "change", redraw);
      }
      loadCommunity();
    }
    return {open, session, clear, reload: () => { if (state === "in") loadMine(); }};
  })();

  window.TerraWorkspace = {openFiles: () => open("files"), openAccount: () => open("account"), openAddCave: () => pins.open()};
  window.addEventListener("pagehide", () => {
    ++loading;
    snapshot = null;
    if (dialog.open) dialog.close();
    clearSensitive();
    pins.clear();
  });
  window.addEventListener("pageshow", event => { if (event.persisted) refresh(); });
  refresh();
})();
