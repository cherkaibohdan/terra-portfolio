import {strict as assert} from "node:assert";
import {readFile} from "node:fs/promises";
import path from "node:path";
import {fileURLToPath} from "node:url";
import vm from "node:vm";

const here = path.dirname(fileURLToPath(import.meta.url));
const dist = path.resolve(process.argv[2] || path.join(here, "../terra-dec-stable-site/dist"));
const reference = JSON.parse(await readFile(process.argv[3] || path.join(here, "reference.json")));
globalThis.window = globalThis;
globalThis.location = new URL("https://terra.test/");
globalThis.document = {currentScript:{src:"https://terra.test/static-guest.js"}};
globalThis.fetch = async url => {
  assert.equal(url.origin,location.origin);
  const file = path.join(dist, url.pathname);
  return new Response(await readFile(file));
};
vm.runInThisContext(await readFile(path.join(dist,"static-guest.js"),"utf8"));
let comparisons = 0;
for (const [route, expected] of Object.entries(reference.routes)) {
  const response = await fetch("/api/"+route);
  assert.equal(response.status,200,route+" "+(response.ok ? "" : await response.text()));
  const result = await response.json();
  if ("total" in expected) {
    assert.equal(result.total,expected.total,route);
    assert.equal(result.clusters?.length || 0,expected.clusters,route);
    const ids = (result.items || []).map(x => x.id);
    if (route.startsWith("catalog/featured")) assert.deepEqual(ids,expected.ids,route);
    else assert.deepEqual(ids.sort(),expected.ids.sort(),route);
  } else if ("search" in expected) {
    const ids = result.items.map(x => x.id), common = ids.filter(id => expected.search.includes(id)).length;
    assert.equal(ids.length,expected.search.length,route);
    assert.ok(!ids.length || common/ids.length > 0.7,route);
    console.log(route,"matches",common+"/"+ids.length,"first match",ids[0]===expected.search[0]);
  } else if (result.record) {
    for (const [k,v] of Object.entries(result.record)) if(k !== "extra") assert.deepEqual(v,expected.detail.record[k],route+" "+k);
    for (const [k,v] of Object.entries(result.record.extra)) assert.deepEqual(v,expected.detail.record.extra[k],route+" "+k);
  } else if (result.site) {
    for (const s of expected.detail.site.sources) delete s.excerpt;
    assert.deepEqual(result,expected.detail,route);
  } else if(result.sources) {
    for(const source of result.sources) delete source.priority;
    assert.deepEqual(result,expected.detail,route);
  } else {
    for(const p of expected.detail.places || [expected.detail.place]) delete p.owner_id;
    assert.deepEqual(result,expected.detail,route);
  }
  comparisons++;
}
let idSet = new Set(), offset = 0;
do {
  const response = await fetch("/api/evidence-sites?compact=true&offset="+offset), page = await response.json();
  for (const s of page.sites) {assert.equal(s.owner,false); assert.equal(s.status,"public");idSet.add(s.id);}
  offset = page.next_offset;
} while (offset !== null);
assert.deepEqual([...idSet].sort(),reference.public_circle_ids);
for (const [route, method, expected] of [["/api/login","POST",405],["/api/leads","GET",404],["/api/export","GET",404],
    ["/api/catalog/fake","GET",404],["/api/evidence-sites/fake","GET",404],["/api/places","PUT",405],["/api/files/test","GET",404]]) {
  assert.equal((await fetch(route,{method})).status,expected);
}
console.log(comparisons+" live guest comparisons, all "+idSet.size+" circles and 7 denial checks passed.");
