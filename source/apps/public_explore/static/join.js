"use strict";
// Public campaign page. Renders only the reviewed snapshot, always via textContent.
const $ = (id) => document.getElementById(id);
const slug = new URLSearchParams(location.search).get("campaign") || "";
let campaignVersion = null;

async function post(path, payload) {
  const response = await fetch("/api/acquire/" + slug + path, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  let result = {};
  try {
    result = await response.json();
  } catch {}
  if (!response.ok)
    throw Error(typeof result.detail === "string" ? result.detail : "Could not send. Try again later.");
  return result;
}

// Missing or unpublished campaign: say so plainly and offer the map.
function unavailable() {
  const back = document.createElement("a");
  back.href = "/";
  back.className = "button primary";
  back.textContent = "Open the map";
  const text = document.createElement("p");
  text.textContent = "This invitation page is not published right now. The map works without it.";
  $("status").replaceChildren(text, back);
  $("status").className = "fallback";
  document.title = "Terra";
}

async function load() {
  if (!/^[a-z0-9]+(-[a-z0-9]+)*$/.test(slug) || slug.length > 60) return unavailable();
  const response = await fetch("/api/acquire/" + slug, { credentials: "same-origin" });
  if (!response.ok) return unavailable();
  const page = await response.json();
  campaignVersion = page.version;
  document.title = page.title + " · Terra";
  for (const key of ["title", "message", "cta", "note"]) $(key).textContent = page[key];
  if (page.ad_url) {
    $("campaign-ad").src = page.ad_url;
    $("campaign-ad").alt = page.title + " — Terra free beta image ad";
    $("ad-section").hidden = false;
  }
  $("page").hidden = false;
  // Counts page requests in aggregate; it does not identify the visitor.
  post("/visit", {}).catch(() => {});
}

$("interest").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  const value = (name) => form.elements[name].value.trim();
  if (!value("use_case")) {
    $("status").textContent = "Tell us what you would use Terra for.";
    return;
  }
  if ((value("name") || value("email")) && !form.elements.consent.checked) {
    $("status").textContent = "Tick the consent box to leave your name or email, or clear those fields.";
    return;
  }
  $("send").disabled = true;
  try {
    await post("/interest", {
      campaign_version: campaignVersion,
      use_case: value("use_case"),
      feedback: value("feedback"),
      name: value("name"),
      email: value("email"),
      consent: form.elements.consent.checked,
      website: form.elements.website.value,
    });
    form.hidden = true;
    $("status").textContent = "Thanks. Your response was recorded.";
  } catch (error) {
    $("status").textContent = error.message;
    $("send").disabled = false;
  }
});

load().catch(unavailable);
