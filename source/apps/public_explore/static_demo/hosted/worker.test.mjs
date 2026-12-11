import assert from "node:assert/strict";
import {DatabaseSync} from "node:sqlite";
import {readFileSync} from "node:fs";
import {test} from "node:test";
import worker from "./worker.mjs";

// Use real SQLite constraints and transactions behind the D1 interface.
function fixture(migrations = ["./0000_workspace.sql","./0001_pins.sql"]) {
  const sql = new DatabaseSync(":memory:");
  for (const file of migrations) sql.exec(readFileSync(new URL(file,import.meta.url),"utf8"));
  const DB = {
    prepare(query) {
      const statement = sql.prepare(query);
      return {bind(...args) {
        return {first:()=>statement.get(...args), all:()=>({results:statement.all(...args)}),
          run:()=>({meta:{changes:statement.run(...args).changes}})};
      }};
    },
    batch(ops) {
      sql.exec("BEGIN");
      try { const results=ops.map(op=>op.run()); sql.exec("COMMIT"); return results; }
      catch(e) {sql.exec("ROLLBACK"); throw e;}
    }
  };
  const bytes=new Map();
  const BUCKET={put:(k,v)=>bytes.set(k,v),delete:k=>bytes.delete(k),
    get:k=>bytes.has(k)?{body:bytes.get(k)}:null};
  return {DB,BUCKET,sql};
}

test("private file lifecycle, owner isolation, recovery rotation, transfer and replay",async()=>{
  const env=fixture(), origin="https://terra.example";
  function call(owner,path="",method="GET",body,custom={}) {
    const headers={Origin:origin,"X-Terra-Request":"workspace",...custom};
    if(owner){headers["oai-authenticated-user-id"]=owner;headers["oai-authenticated-user-email"]=owner+"@example.test";}
    if(body && !(body instanceof FormData)){headers["Content-Type"]="application/json";body=JSON.stringify(body);}
    return worker.fetch(new Request(origin+"/api/workspace"+path,{method,headers,body}),env);
  }
  function form(name="observation.txt",text="Survey note") {
    const data=new FormData();data.append("file",new Blob([text]),name);data.append("place","Turbotville");return data;
  }
  assert.deepEqual(await (await call(null)).json(),{user:null});
  assert.equal((await call(null,"/files","POST",form())).status,401);
  assert.equal((await call("a","/files","POST",form(),{Origin:"https://elsewhere.test"})).status,403);
  assert.equal((await call("a","/files","POST",form("bad.png"))).status,415);
  const uploaded=await call("a","/files","POST",form()); assert.equal(uploaded.status,201);
  const path="/files/"+(await uploaded.json()).id;
  const download=await call("a",path); assert.equal(await download.text(),"Survey note");
  assert.match(download.headers.get("Content-Disposition"),/attachment/);
  assert.match(download.headers.get("Cache-Control"),/no-store/);
  for(const method of ["GET","DELETE"]){
    assert.equal((await call("b",path,method)).status,404);
    assert.equal((await call(null,path,method)).status,401);
  }
  const old=(await (await call("a","/recovery-key","POST")).json()).code;
  const code=(await (await call("a","/recovery-key","POST")).json()).code;
  assert.equal((await call("b","/recover","POST",{code:old})).status,409);
  await call("c","/files","POST",form());
  assert.equal((await call("c","/recover","POST",{code})).status,409);
  assert.equal((await call("b","/recover","POST",{code})).status,200);
  assert.equal((await call("c","/recover","POST",{code})).status,409);
  assert.equal((await call("a",path)).status,404);
  assert.equal((await (await call("a")).json()).files.length,0);
  const restored=await (await call("b")).json();
  assert.equal(restored.recovery_configured,false);assert.equal(restored.files[0].place,"Turbotville");
  assert.equal(await (await call("b",path)).text(),"Survey note");
  assert.equal((await call("b",path,"DELETE")).status,200);
  assert.equal((await call("b",path)).status,404);
  assert.equal((await (await call("c")).json()).files.length,1);
  const secondFile=(await (await call("c")).json()).files[0];
  const remove=env.BUCKET.delete;
  env.BUCKET.delete=()=>{throw new Error("temporary storage failure");};
  assert.equal((await call("c","/files/"+secondFile.id,"DELETE")).status,503);
  env.BUCKET.delete=remove;
  assert.equal((await (await call("c")).json()).files.length,0);
  assert.equal((await call("c","/files/"+secondFile.id)).status,404);

  const put=env.BUCKET.put;
  let interruptedKey;
  env.BUCKET.put=(key,bytes)=>{
    interruptedKey=key;
    put(key,bytes);
    throw new Error("write acknowledgement lost");
  };
  assert.equal((await call("b","/files","POST",form())).status,503);
  assert.equal((await (await call("b")).json()).files.length,0);
  assert.ok(env.BUCKET.get(interruptedKey));
  await env.DB.prepare("UPDATE terra_files SET created=? WHERE state='uploading'").bind("2000-01-01T00:00:00.000Z").run();
  assert.equal((await (await call("b")).json()).files.length,0);
  assert.equal(env.BUCKET.get(interruptedKey),null);
  env.BUCKET.put=put;
  assert.equal((await call("b","/files","POST",form())).status,201);
});

// Real SQLite constraints behind the D1 interface, as above.
function pinHarness(env = fixture()) {
  const origin = "https://terra.example";
  async function call(owner,path="",method="GET",body,custom={}) {
    const headers = {Origin:origin,"X-Terra-Request":"workspace",...custom};
    if (owner) {headers["oai-authenticated-user-id"] = owner; headers["oai-authenticated-user-email"] = owner + "@example.test";}
    if (body !== undefined) {headers["Content-Type"] = "application/json"; body = JSON.stringify(body);}
    return worker.fetch(new Request(origin + "/api/workspace" + path,{method,headers,body}),env);
  }
  const json = async response => response.json();
  const world = "?bbox=-180,-90,180,90";
  const pin = (name,lat,lng,visibility,extra={}) => ({name,lat,lng,visibility,...extra});
  async function add(owner,...args) {
    const response = await call(owner,"/pins","POST",pin(...args));
    assert.equal(response.status,201,await response.clone().text());
    return (await json(response)).pin;
  }
  const publicIds = async (query = world,owner = null) => (await json(await call(owner,"/pins/public" + query))).pins.map(p => p.id).sort();
  const ownIds = async owner => (await json(await call(owner,"/pins"))).pins.map(p => p.id).sort();
  return {env,call,json,world,pin,add,publicIds,ownIds};
}

test("pins: create validation, default private, mutation protection, no fake pins",async()=>{
  const {call,json,ownIds,publicIds,world,env} = pinHarness();
  assert.deepEqual(await json(await call("a","/pins")),{pins:[]});
  assert.deepEqual((await json(await call(null,"/pins/public" + world))),{pins:[],truncated:false});
  assert.equal((await call(null,"/pins","POST",{name:"x",lat:1,lng:1})).status,401);
  assert.equal((await call(null,"/pins")).status,401);
  assert.equal((await call("a","/pins","POST",{name:"x",lat:1,lng:1},{Origin:"https://elsewhere.test"})).status,403);
  assert.equal((await call("a","/pins","POST",{name:"x",lat:1,lng:1},{"X-Terra-Request":""})).status,403);
  const bad = [{name:"",lat:1,lng:1},{name:"   ",lat:1,lng:1},{lat:1,lng:1},{name:7,lat:1,lng:1},
    {name:"x",lat:91,lng:1},{name:"x",lat:1,lng:181},{name:"x",lat:"10",lng:1},{name:"x",lat:null,lng:1},
    {name:"x",lat:1},{name:"x",lat:1,lng:1,visibility:"shared"},{name:"x",lat:1,lng:1,visibility:true},
    {name:"x".repeat(121),lat:1,lng:1},{name:"x",lat:1,lng:1,notes:"n".repeat(1001)},{name:"x",lat:1,lng:1,notes:{}},
    {name:"cave‮gpj",lat:1,lng:1},{name:"a\nb",lat:1,lng:1},{name:"x",lat:1,lng:1,notes:"a\u0000b"}];
  for (const body of bad) assert.equal((await call("a","/pins","POST",body)).status,400,JSON.stringify(body));
  for (const raw of ["not json","[]","null","7"]) {
    const response = await worker.fetch(new Request("https://terra.example/api/workspace/pins",{method:"POST",body:raw,
      headers:{Origin:"https://terra.example","X-Terra-Request":"workspace","Content-Type":"application/json",
        "oai-authenticated-user-id":"a","oai-authenticated-user-email":"a@example.test"}}),env);
    assert.equal(response.status,400,raw);
  }
  const huge = await call("a","/pins","POST",{name:"x",lat:1,lng:1,notes:"x".repeat(5000)});
  assert.ok([400,413].includes(huge.status));
  assert.deepEqual(await ownIds("a"),[]);
  assert.deepEqual(await publicIds(),[]);
  // Defaults and normalisation. Client-supplied owner or workspace fields are ignored.
  const response = await call("a","/pins","POST",{name:"  Turbot Cave  ",lat:39.123456789,lng:-86.5,notes:"Line 1\r\nLine 2\tend",
    owner:"b",workspace:"someone-else",id:"fixed",created:"1999-01-01T00:00:00.000Z"});
  assert.equal(response.status,201);
  const {pin} = await json(response);
  assert.deepEqual(Object.keys(pin).sort(),["created","id","lat","lng","name","notes","visibility"]);
  assert.equal(pin.visibility,"private"); assert.equal(pin.name,"Turbot Cave");
  assert.equal(pin.lat,39.123457); assert.equal(pin.notes,"Line 1\nLine 2\tend");
  assert.notEqual(pin.id,"fixed"); assert.notEqual(pin.created,"1999-01-01T00:00:00.000Z");
  assert.deepEqual(await ownIds("a"),[pin.id]);
  assert.deepEqual(await publicIds(),[]);
  assert.equal(env.sql.prepare("SELECT COUNT(*) AS n FROM terra_pins WHERE workspace=(SELECT id FROM terra_workspaces WHERE owner='a')").get().n,1);
  assert.equal(env.sql.prepare("SELECT COUNT(*) AS n FROM terra_workspaces WHERE owner='b'").get().n,0);
  // The database itself refuses out-of-range values and unknown visibility.
  const ws = env.sql.prepare("SELECT id FROM terra_workspaces WHERE owner='a'").get().id;
  for (const [lat,lng,vis] of [[100,0,"private"],[0,-181,"private"],[0,0,"world"]]) {
    assert.throws(() => env.sql.prepare("INSERT INTO terra_pins(id,workspace,name,notes,lat,lng,visibility,created) VALUES('z',?,'n','',?,?,?,'t')").run(ws,lat,lng,vis));
  }
  assert.equal((await json(await call("a"))).pin_count,1);
  assert.equal((await json(await call("zz"))).pin_count,0);
  assert.equal((await call("a","/pins/not-an-id","PATCH",{visibility:"public"})).status,404);
  assert.equal((await call("a","/pins/00000000-0000-4000-8000-000000000000","DELETE")).status,404);
  assert.equal((await call("a","/pins","DELETE")).status,404);
});

test("pins: public and private isolation, no identity leakage, owner controls",async()=>{
  const {call,json,add,ownIds,publicIds,world} = pinHarness();
  const aPrivate = await add("a","A private",10,10,"private",{notes:"secret entrance"});
  const aPublic = await add("a","A public",11,11,"public",{notes:"shared note"});
  const bPublic = await add("b","B public",12,12,"public");
  const bPrivate = await add("b","B private",13,13,"private");
  assert.deepEqual(await ownIds("a"),[aPrivate.id,aPublic.id].sort());
  assert.deepEqual(await ownIds("b"),[bPublic.id,bPrivate.id].sort());
  assert.deepEqual(await ownIds("c"),[]);
  for (const viewer of [null,"a","b","c"]) assert.deepEqual(await publicIds(world,viewer),[aPublic.id,bPublic.id].sort(),String(viewer));

  const response = await call(null,"/pins/public" + world);
  assert.match(response.headers.get("Cache-Control"),/no-store/);
  const text = await response.text();
  for (const secret of ["@example.test","oai-authenticated","secret entrance","A private","B private",aPrivate.id,bPrivate.id,'"owner"','"workspace"','"visibility"','"created"'])
    assert.ok(!text.includes(secret),"public list leaked " + secret);
  for (const entry of JSON.parse(text).pins) {
    assert.deepEqual(Object.keys(entry).sort(),["contributed_by","id","lat","lng","name","notes"]);
    assert.equal(entry.contributed_by,"a Terra user");
  }
  for (const [owner,id] of [["b",aPrivate.id],["b",aPublic.id],["c",aPrivate.id],[null,aPrivate.id]]) {
    for (const method of ["PATCH","DELETE"]) {
      const result = await call(owner,"/pins/" + id,method,method === "PATCH" ? {visibility:"public"} : undefined);
      assert.equal(result.status,owner ? 404 : 401,owner + method);
    }
  }
  assert.deepEqual(await ownIds("a"),[aPrivate.id,aPublic.id].sort());
  assert.deepEqual(await publicIds(),[aPublic.id,bPublic.id].sort());
  assert.equal((await call("b","/pins/" + aPublic.id,"PATCH",{visibility:"private"})).status,404);
  assert.ok((await publicIds()).includes(aPublic.id));

  // Visibility changes take effect immediately in both directions.
  const shared = await call("a","/pins/" + aPrivate.id,"PATCH",{visibility:"public",name:"renamed",lat:0});
  assert.equal(shared.status,200);
  const changed = (await json(shared)).pin;
  assert.equal(changed.visibility,"public"); assert.equal(changed.name,"A private"); assert.equal(changed.lat,10);
  assert.deepEqual(await publicIds(),[aPrivate.id,aPublic.id,bPublic.id].sort());
  assert.equal((await call("a","/pins/" + aPrivate.id,"PATCH",{visibility:"private"})).status,200);
  assert.deepEqual(await publicIds(),[aPublic.id,bPublic.id].sort());
  for (const visibility of ["shared",undefined,null,1]) assert.equal((await call("a","/pins/" + aPrivate.id,"PATCH",{visibility})).status,400);
  assert.equal((await call("a","/pins/" + aPrivate.id,"PATCH",{visibility:"public"},{Origin:"https://elsewhere.test"})).status,403);
  assert.equal((await call("a","/pins/" + aPrivate.id,"DELETE",undefined,{"X-Terra-Request":""})).status,403);
  assert.deepEqual(await publicIds(),[aPublic.id,bPublic.id].sort());

  // Removal.
  assert.equal((await call("a","/pins/" + aPublic.id,"DELETE")).status,200);
  assert.equal((await call("a","/pins/" + aPublic.id,"DELETE")).status,404);
  assert.deepEqual(await publicIds(),[bPublic.id]);
  assert.deepEqual(await ownIds("a"),[aPrivate.id]);
  assert.equal((await call("a","/pins/" + aPrivate.id,"DELETE")).status,200);
  assert.deepEqual(await ownIds("a"),[]);
  assert.deepEqual(await ownIds("b"),[bPublic.id,bPrivate.id].sort());
});

test("pins: bounds, antimeridian, pagination and quotas",async()=>{
  const {call,json,add,publicIds,env} = pinHarness();
  const near = await add("a","Near",40,-86,"public"), far = await add("a","Far",-33,151,"public");
  const east = await add("a","East of line",0,179.9,"public"), west = await add("a","West of line",0,-179.9,"public");
  assert.deepEqual(await publicIds("?bbox=-87,39,-85,41"),[near.id]);
  assert.deepEqual(await publicIds("?bbox=150,-34,152,-32"),[far.id]);
  assert.deepEqual(await publicIds("?bbox=-87,-1,-85,1"),[]);
  assert.deepEqual(await publicIds("?bbox=170,-1,190,1"),[east.id,west.id].sort());
  assert.deepEqual(await publicIds("?bbox=-190,-1,-170,1"),[east.id,west.id].sort());
  assert.deepEqual(await publicIds("?bbox=-500,-90,500,90"),[near.id,far.id,east.id,west.id].sort());
  for (const query of ["","?bbox=","?bbox=1,2,3","?bbox=a,b,c,d","?bbox=10,0,0,1","?bbox=0,10,1,0","?bbox=0,-91,1,0","?bbox=0,0,1,91","?bbox=0,0,1,Infinity"]) {
    assert.equal((await call(null,"/pins/public" + query)).status,400,query);
  }
  // A page is capped; the response says so rather than silently dropping pins.
  env.sql.prepare("INSERT INTO terra_workspaces(id,owner) VALUES('bulk','bulk')").run();
  for (let i = 0; i < 205; i++) {
    env.sql.prepare("INSERT INTO terra_pins(id,workspace,name,notes,lat,lng,visibility,created) VALUES(?,'bulk','n','',5,5,'public',?)")
      .run("bulk-" + i,"2026-01-01T00:00:" + String(i % 60).padStart(2,"0") + "Z");
  }
  const page = await json(await call(null,"/pins/public?bbox=4,4,6,6"));
  assert.equal(page.pins.length,200); assert.equal(page.truncated,true);
  assert.equal((await json(await call(null,"/pins/public?bbox=-87,39,-85,41"))).truncated,false);

  // Quotas are per account and enforced in SQL.
  const quota = pinHarness();
  for (let i = 0; i < 25; i++) await quota.add("q","P" + i,i,i,"public");
  assert.equal((await quota.call("q","/pins","POST",quota.pin("one more",1,1,"public"))).status,409);
  const priv = await quota.add("q","private ok",1,2,"private");
  assert.equal((await quota.call("q","/pins/" + priv.id,"PATCH",{visibility:"public"})).status,409);
  assert.equal((await quota.call("q","/pins/" + priv.id,"PATCH",{visibility:"private"})).status,200);
  const [first] = await quota.publicIds();
  assert.equal((await quota.call("q","/pins/" + first,"PATCH",{visibility:"public"})).status,200);
  assert.equal((await quota.call("other","/pins","POST",quota.pin("not blocked",1,1,"public"))).status,201);
  for (let i = 0; i < 74; i++) await quota.add("q","extra" + i,0,0,"private");
  assert.equal((await quota.ownIds("q")).length,100);
  assert.equal((await quota.call("q","/pins","POST",quota.pin("101st",1,1,"private"))).status,409);
});

test("pins: recovery moves pins with the workspace and never orphans them",async()=>{
  const {call,json,add,ownIds,publicIds,env} = pinHarness();
  const mine = await add("a","Mine",1,1,"private"), shared = await add("a","Shared",2,2,"public");
  const code = (await json(await call("a","/recovery-key","POST"))).code;
  // Pins alone make a destination non-empty, so a restore cannot delete a workspace that holds them.
  const held = await add("b","B own",3,3,"private");
  assert.equal((await call("b","/recover","POST",{code})).status,409);
  assert.deepEqual(await ownIds("b"),[held.id]);
  assert.deepEqual(await ownIds("a"),[mine.id,shared.id].sort());
  assert.equal(env.sql.prepare("PRAGMA foreign_key_check").all().length,0);
  // An account with no files and no pins can recover them, public and private.
  assert.equal((await call("c","/recover","POST",{code})).status,200);
  assert.deepEqual(await ownIds("c"),[mine.id,shared.id].sort());
  assert.deepEqual(await ownIds("a"),[]);
  assert.deepEqual(await publicIds(),[shared.id]);
  assert.equal((await call("a","/pins/" + mine.id,"DELETE")).status,404);
  assert.equal((await call("c","/pins/" + mine.id,"DELETE")).status,200);
  assert.equal((await json(await call("c"))).pin_count,1);
  assert.equal(env.sql.prepare("PRAGMA foreign_key_check").all().length,0);
});

test("pins: files keep working before the pins migration is applied",async()=>{
  const env = fixture(["./0000_workspace.sql"]);
  const response = await worker.fetch(new Request("https://terra.example/api/workspace",
    {headers:{"oai-authenticated-user-id":"a","oai-authenticated-user-email":"a@example.test"}}),env);
  assert.equal(response.status,200);
  const body = await response.json();
  assert.deepEqual(body.files,[]); assert.equal(body.pin_count,null);
});
