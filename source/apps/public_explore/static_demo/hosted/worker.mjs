const MAX_FILE = 5 * 1024 * 1024;
const MAX_FORM = MAX_FILE + 16 * 1024;
const privateHeaders = {"Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff"};
const reply = (data, status = 200) => Response.json(data, {status, headers:privateHeaders});
const fail = (message, status) => { throw new RequestError(message, status); };
class RequestError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}
const hex = bytes => Array.from(bytes, n => n.toString(16).padStart(2, "0")).join("");
const digest = async str => hex(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(str))));

async function readBounded(request, limit) {
  if (Number(request.headers.get("Content-Length")) > limit) fail("File or request is too large.", 413);
  const reader = request.body?.getReader();
  if (!reader) fail("A request body is required.", 400);
  const parts = [];
  let size = 0;
  for (;;) {
    const {done, value} = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > limit) { await reader.cancel(); fail("File or request is too large.", 413); }
    parts.push(value);
  }
  return new Blob(parts);
}

function validFile(name, bytes) {
  const ext = name.split(".").pop().toLowerCase();
  const starts = (...prefix) => prefix.every((n, i) => bytes[i] === n);
  switch (ext) {
    case "jpg": case "jpeg": return starts(0xff, 0xd8, 0xff);
    case "png": return starts(137,80,78,71,13,10,26,10);
    case "pdf": return starts(37,80,68,70,45);
    case "webp": return starts(82,73,70,70) && String.fromCharCode(...bytes.subarray(8,12)) === "WEBP";
    case "txt":
      try { new TextDecoder("utf-8",{fatal:true}).decode(bytes); return !bytes.includes(0); }
      catch { return false; }
    default: return false;
  }
}

async function workspace(db, owner) {
  await db.prepare("INSERT INTO terra_workspaces(id,owner) VALUES(?,?) ON CONFLICT(owner) DO NOTHING")
    .bind(crypto.randomUUID(),owner).run();
  return db.prepare("SELECT id FROM terra_workspaces WHERE owner=?").bind(owner).first();
}

// Cave pins. Private pins are returned only to their owner. Public pins carry no account identity.
const PIN_LIMIT = 100, PUBLIC_PIN_LIMIT = 25, PUBLIC_PAGE = 200;
const unsafeText = /[\p{Cc}؜‎‏‪-‮⁦-⁩]/u;
const pinFields = "id,name,notes,lat,lng,visibility,created";

async function readJson(request, limit = 4096) {
  let data;
  try { data = JSON.parse(await (await readBounded(request,limit)).text()); }
  catch (e) { if (e instanceof RequestError) throw e; fail("Send a valid request.",400); }
  if (!data || typeof data !== "object" || Array.isArray(data)) fail("Send a valid request.",400);
  return data;
}

function pinText(value, label, max, {required = false, multiline = false} = {}) {
  if (value === undefined || value === null) value = "";
  if (typeof value !== "string") fail("The " + label + " must be text.",400);
  let text = value.normalize("NFC").trim();
  if (multiline) text = text.replace(/\r\n?/g,"\n");
  if (unsafeText.test(multiline ? text.replace(/[\n\t]/g,"") : text)) fail("The " + label + " has unsupported characters.",400);
  if (required && !text) fail("Enter a " + label + ".",400);
  if ([...text].length > max) fail("The " + label + " is too long.",400);
  return text;
}

function pinCoordinate(value, label, limit) {
  if (typeof value !== "number" || !Number.isFinite(value) || Math.abs(value) > limit) {
    fail("Enter a " + label + " between " + -limit + " and " + limit + ".",400);
  }
  return Math.round(value * 1e6) / 1e6 + 0;
}

function pinVisibility(value) {
  if (value !== "private" && value !== "public") fail("Choose Private or Public.",400);
  return value;
}

// Longitude ranges may wrap past +-180; return one or two [west,east] spans within it.
function pinBounds(params) {
  const parts = (params.get("bbox") || "").split(",");
  const box = parts.length === 4 && parts.every(part => part.trim() !== "") ? parts.map(Number) : [];
  if (!box.every(Number.isFinite) || box.length !== 4 || box[1] > box[3] || box[0] > box[2] ||
      Math.abs(box[1]) > 90 || Math.abs(box[3]) > 90 || Math.abs(box[0]) > 1080 || Math.abs(box[2]) > 1080) {
    fail("Invalid map bounds.",400);
  }
  let [west,south,east,north] = box;
  if (east - west >= 360) return {south,north,spans:[[-180,180]]};
  const shift = Math.floor((west + 180) / 360) * 360;
  west -= shift; east -= shift;
  return {south,north,spans:east > 180 ? [[west,180],[-180,east - 360]] : [[west,east]]};
}

async function publicPins(env, params) {
  const {south,north,spans} = pinBounds(params), [a,b = a] = spans;
  const rows = await env.DB.prepare(`SELECT id,name,notes,lat,lng FROM terra_pins WHERE visibility='public'
    AND lat BETWEEN ? AND ? AND ((lng BETWEEN ? AND ?) OR (lng BETWEEN ? AND ?)) ORDER BY created DESC,id LIMIT ?`)
    .bind(south,north,a[0],a[1],b[0],b[1],PUBLIC_PAGE + 1).all();
  const pins = rows.results.slice(0,PUBLIC_PAGE).map(row => ({...row,contributed_by:"a Terra user"}));
  return reply({pins,truncated:rows.results.length > PUBLIC_PAGE});
}

async function createPin(request, env, owner) {
  const data = await readJson(request);
  const name = pinText(data.name,"name",120,{required:true});
  const notes = pinText(data.notes,"notes",1000,{multiline:true});
  const lat = pinCoordinate(data.lat,"latitude",90), lng = pinCoordinate(data.lng,"longitude",180);
  const visibility = pinVisibility(data.visibility ?? "private");
  const holder = await workspace(env.DB,owner);
  if (!holder) fail("Your workspace changed. Refresh and try again.",409);
  const id = crypto.randomUUID(), created = new Date().toISOString();
  const made = await env.DB.prepare(`INSERT INTO terra_pins(id,workspace,name,notes,lat,lng,visibility,created)
    SELECT ?,?,?,?,?,?,?,? WHERE EXISTS(SELECT 1 FROM terra_workspaces WHERE id=? AND owner=?)
    AND (SELECT COUNT(*) FROM terra_pins WHERE workspace=?) < ?
    AND (? = 'private' OR (SELECT COUNT(*) FROM terra_pins WHERE workspace=? AND visibility='public') < ?)`)
    .bind(id,holder.id,name,notes,lat,lng,visibility,created,holder.id,owner,holder.id,PIN_LIMIT,visibility,holder.id,PUBLIC_PIN_LIMIT).run();
  if (!made.meta.changes) {
    const count = await env.DB.prepare("SELECT COUNT(*) AS total FROM terra_pins WHERE workspace=?").bind(holder.id).first();
    fail(count.total >= PIN_LIMIT ? "You have reached the limit of " + PIN_LIMIT + " pins. Remove one first."
      : visibility === "public" ? "You can share up to " + PUBLIC_PIN_LIMIT + " public pins. Make one private or remove it first."
      : "Your workspace changed. Refresh and try again.",409);
  }
  return reply({pin:{id,name,notes,lat,lng,visibility,created}},201);
}

async function changePin(request, env, owner, id) {
  const visibility = pinVisibility((await readJson(request)).visibility);
  const mine = "workspace IN (SELECT id FROM terra_workspaces WHERE owner=?)";
  const pin = await env.DB.prepare(`SELECT workspace,${pinFields} FROM terra_pins WHERE id=? AND ${mine}`).bind(id,owner).first();
  if (!pin) fail("Pin not found.",404);
  const {workspace: ws, ...shown} = pin;
  const changed = await env.DB.prepare(`UPDATE terra_pins SET visibility=? WHERE id=? AND ${mine}
    AND (?='private' OR visibility='public' OR (SELECT COUNT(*) FROM terra_pins WHERE workspace=? AND visibility='public') < ?)`)
    .bind(visibility,id,owner,visibility,ws,PUBLIC_PIN_LIMIT).run();
  if (!changed.meta.changes) fail("You can share up to " + PUBLIC_PIN_LIMIT + " public pins. Make one private or remove it first.",409);
  return reply({pin:{...shown,visibility}});
}

async function upload(request, env, owner) {
  const type = request.headers.get("Content-Type") || "";
  if (!type.startsWith("multipart/form-data;")) fail("Choose a file to upload.", 415);
  const body = await readBounded(request,MAX_FORM);
  let form;
  try { form = await new Response(body,{headers:{"Content-Type":type}}).formData(); }
  catch { fail("The upload could not be read.",400); }
  const file = form.get("file");
  if (!file || typeof file === "string" || !file.size || file.size > MAX_FILE) fail("Choose a file up to 5 MB.",400);
  const name = file.name.trim().normalize("NFC");
  const place = form.get("place") || "";
  if (!/^.+[.][a-z]+$/i.test(name) || /[\p{Cc}\p{Cf}]/u.test(name) || name.length > 180 || /[\x00-\x1f\x7f/\\]/.test(name)) fail("Choose a shorter, valid filename.",400);
  if (typeof place !== "string" || place.length > 300) fail("The place name is too long.",400);
  const bytes = new Uint8Array(await file.arrayBuffer());
  if (!validFile(name, bytes)) fail("Choose a PDF, photo (JPEG, PNG or WebP), or UTF-8 text file.",415);
  const holder = await workspace(env.DB, owner);
  if (!holder) fail("Your workspace changed. Refresh Files.",409);
  const ws = holder.id, id = crypto.randomUUID(), key = ws + "/" + id;
  const created = new Date().toISOString();
  const reserved = await env.DB.prepare(`INSERT INTO terra_files(id,workspace,name,size,place,created,state)
    SELECT ?,?,?,?,?,?,'uploading' WHERE EXISTS(SELECT 1 FROM terra_workspaces WHERE id=? AND owner=?)
    AND (SELECT COUNT(*) FROM terra_files WHERE workspace=?) < 40
    AND (SELECT COALESCE(SUM(size),0) FROM terra_files WHERE workspace=?) + ? <= 52428800`)
    .bind(id,ws,name,bytes.length,place.trim(),created,ws,owner,ws,ws,bytes.length).run();
  if (!reserved.meta.changes) fail("Workspace changed or storage is full. Refresh Files.",409);
  await env.BUCKET.put(key,bytes);
  const ready = await env.DB.prepare("UPDATE terra_files SET state='ready' WHERE id=? AND state='uploading'").bind(id).run();
  if (!ready.meta.changes) {await env.BUCKET.delete(key); fail("Upload expired. Please try again.",409);}
  return reply({id,name,size:bytes.length,created,place:place.trim()},201);
}

// Retry interrupted uploads and deletions on the next workspace visit.
async function reconcile(env, owner) {
  const stale = new Date(Date.now() - 30 * 60 * 1000).toISOString();
  const rows = await env.DB.prepare(`SELECT f.id,f.workspace FROM terra_files f
    JOIN terra_workspaces w ON f.workspace=w.id WHERE w.owner=?
    AND (f.state='deleting' OR (f.state='uploading' AND f.created<?)) LIMIT 40`).bind(owner,stale).all();
  for (const row of rows.results) {
    const marked = await env.DB.prepare("UPDATE terra_files SET state='deleting' WHERE id=? AND state<>'ready'").bind(row.id).run();
    if (!marked.meta.changes) continue;
    await env.BUCKET.delete(row.workspace + "/" + row.id);
    await env.DB.prepare("DELETE FROM terra_files WHERE id=? AND state='deleting'").bind(row.id).run();
  }
}

async function api(request, env, path) {
  const owner = request.headers.get("oai-authenticated-user-id");
  const email = request.headers.get("oai-authenticated-user-email");
  const method = request.method;
  // Public pins are readable without an account; they never include owner, workspace or email.
  if (path === "/pins/public" && ["GET","HEAD"].includes(method)) return publicPins(env,new URL(request.url).searchParams);
  if (!owner || !email) {
    if (path === "" && method === "GET") return reply({user:null});
    return reply({detail:"Sign in to access your private files."},401);
  }
  if (!["GET","HEAD"].includes(method) && (request.headers.get("Origin") !== new URL(request.url).origin ||
      request.headers.get("X-Terra-Request") !== "workspace")) return reply({detail:"Refresh Terra and try again."},403);
  const db = env.DB;
  if (path === "" && method === "GET") {
    await reconcile(env, owner);
    const files = await db.prepare(`SELECT f.id,f.name,f.size,f.place,f.created FROM terra_files f
      JOIN terra_workspaces w ON w.id=f.workspace WHERE w.owner=? AND f.state='ready' ORDER BY f.created DESC,f.id`)
      .bind(owner).all();
    const ws = await db.prepare("SELECT recovery_hash IS NOT NULL AS configured FROM terra_workspaces WHERE owner=?").bind(owner).first();
    // Files keep working if the pins migration has not been applied yet; the count is then unknown (null).
    let pins = null;
    try {
      pins = await db.prepare(`SELECT COUNT(*) AS total FROM terra_pins p JOIN terra_workspaces w ON w.id=p.workspace
        WHERE w.owner=?`).bind(owner).first();
    } catch {}
    return reply({user:{name:email},files:files.results,recovery_configured:Boolean(ws?.configured),pin_count:pins ? pins.total : null});
  }
  if (path === "/files" && method === "POST") return upload(request,env,owner);
  if (path === "/pins" && method === "GET") {
    const rows = await db.prepare(`SELECT p.id,p.name,p.notes,p.lat,p.lng,p.visibility,p.created FROM terra_pins p JOIN terra_workspaces w ON w.id=p.workspace
      WHERE w.owner=? ORDER BY p.created DESC,p.id LIMIT ?`).bind(owner,PIN_LIMIT).all();
    return reply({pins:rows.results});
  }
  if (path === "/pins" && method === "POST") return createPin(request,env,owner);
  const pinMatch = /^\/pins\/([0-9a-f-]{36})$/.exec(path);
  if (pinMatch && method === "PATCH") return changePin(request,env,owner,pinMatch[1]);
  if (pinMatch && method === "DELETE") {
    const removed = await db.prepare(`DELETE FROM terra_pins WHERE id=?
      AND workspace IN (SELECT id FROM terra_workspaces WHERE owner=?)`).bind(pinMatch[1],owner).run();
    if (!removed.meta.changes) fail("Pin not found.",404);
    return reply({ok:true});
  }
  if (path === "/pins" || path.startsWith("/pins/")) fail("Not found.",404);
  if (path === "/recovery-key" && method === "POST") {
    const code = hex(crypto.getRandomValues(new Uint8Array(24)));
    const hash = await digest(code);
    await db.prepare(`INSERT INTO terra_workspaces(id,owner,recovery_hash) VALUES(?,?,?)
       ON CONFLICT(owner) DO UPDATE SET recovery_hash=excluded.recovery_hash`)
      .bind(crypto.randomUUID(),owner,hash).run();
    return reply({code});
  }
  if (path === "/recover" && method === "POST") {
    let data;
    try { data = JSON.parse(await (await readBounded(request,1024)).text()); }
    catch (e) { if (e instanceof RequestError) throw e; fail("Enter a valid recovery code.",400); }
    const code = String(data?.code || "").trim().toLowerCase();
    if (!/^[0-9a-f]{48}$/.test(code)) fail("Enter a valid recovery code.",400);
    const hash = await digest(code);
    // A D1 batch is atomic. Replace only an empty destination after confirmation in the UI.
    const ops = await db.batch([
      db.prepare(`DELETE FROM terra_workspaces WHERE owner=?
        AND NOT EXISTS(SELECT 1 FROM terra_files WHERE workspace=terra_workspaces.id)
        AND NOT EXISTS(SELECT 1 FROM terra_pins WHERE workspace=terra_workspaces.id)
        AND EXISTS(SELECT 1 FROM terra_workspaces src WHERE src.recovery_hash=? AND src.owner<>?)`).bind(owner,hash,owner),
      db.prepare(`UPDATE terra_workspaces SET owner=?,recovery_hash=NULL WHERE recovery_hash=?
        AND owner<>? AND NOT EXISTS(SELECT 1 FROM terra_workspaces dst WHERE dst.owner=?)`).bind(owner,hash,owner,owner)
    ]);
    if (!ops[1].meta.changes) fail("Code unavailable or this account already has a workspace. Use an empty account to restore.",409);
    return reply({ok:true});
  }
  const match = /^\/files\/([0-9a-f-]{36})$/.exec(path);
  if (!match || !["GET","DELETE"].includes(method)) fail("Not found.",404);
  const id = match[1];
  const file = await db.prepare(`SELECT f.* FROM terra_files f JOIN terra_workspaces w ON w.id=f.workspace
     WHERE f.id=? AND w.owner=?`).bind(id,owner).first();
  if (!file || (file.state !== "ready" && method === "GET")) fail("File not found.",404);
  const key = file.workspace + "/" + id;
  if (method === "DELETE") {
    const marked = await db.prepare(`UPDATE terra_files SET state='deleting' WHERE id=?
      AND workspace IN (SELECT id FROM terra_workspaces WHERE owner=?)`).bind(id,owner).run();
    if (!marked.meta.changes) fail("File not found.",404);
    await env.BUCKET.delete(key);
    await db.prepare("DELETE FROM terra_files WHERE id=? AND state='deleting'").bind(id).run();
    return reply({ok:true});
  }
  const object = await env.BUCKET.get(key);
  if (!object) fail("File unavailable. Please try again.",503);
  const encoded = encodeURIComponent(file.name).replace(/['()*]/g,c=>"%"+c.charCodeAt(0).toString(16));
  return new Response(object.body,{headers:{...privateHeaders,"Content-Type":"application/octet-stream",
    "Content-Length":String(object.size ?? file.size),"Content-Disposition":"attachment; filename*=UTF-8''"+encoded}});
}

export default {
  async fetch(request,env) {
    const path = new URL(request.url).pathname;
    if (path === "/api/workspace" || path.startsWith("/api/workspace/")) {
      try { return await api(request,env,path.slice("/api/workspace".length)); }
      catch (e) { return reply({detail:e instanceof RequestError ? e.message : "Storage unavailable. Please try again."}, e instanceof RequestError ? e.status : 503); }
    }
    if (path.startsWith("/api/")) return reply({detail:"Not found."},404);
    if (!["GET","HEAD"].includes(request.method)) return new Response(null,{status:405});
    return env.ASSETS ? env.ASSETS.fetch(request) : new Response("Not found",{status:404});
  }
};
