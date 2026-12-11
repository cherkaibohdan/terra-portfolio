// Serve only the generated assets on loopback and exercise phone and desktop map layouts.
// Pass the generated folder. Set PLAYWRIGHT_PATH and CHROME_BIN when using bundled browsers.
const fs = require("node:fs/promises");
const http = require("node:http");
const path = require("node:path");
const {strict: assert} = require("node:assert");
const {chromium} = require(process.env.PLAYWRIGHT_PATH || "playwright");
const root = path.resolve(process.argv[2]);
const mime = {".html":"text/html",".js":"text/javascript",".css":"text/css",".png":"image/png",".bin":"application/octet-stream"};
const server = http.createServer(async (req,res) => {
  const pathname = new URL(req.url,"http://localhost").pathname;
  const file = path.resolve(root,"."+ (pathname === "/" ? "/index.html" : pathname));
  if (!file.startsWith(root+path.sep)) {res.writeHead(404).end(); return;}
  try {const bytes = await fs.readFile(file); res.writeHead(200,{"Content-Type":mime[path.extname(file)] || "text/plain"}).end(bytes);}
  catch {res.writeHead(404).end();}
});
(async () => {
  await new Promise(resolve => server.listen(0,"127.0.0.1",resolve));
  const origin = "http://127.0.0.1:" + server.address().port;
  const browser = await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN || undefined});
  try {
    const page = await browser.newPage({viewport:{width:390,height:844},isMobile:true,hasTouch:true});
    const errors = [], bad = [];
    page.on("pageerror",e => errors.push(e.message));
    page.on("response",r => {if(r.url().startsWith(origin) && r.status() >= 400) bad.push(r.url());});
    await page.route("**/*", route => route.request().url().startsWith(origin) ? route.continue() : route.abort());
    await page.goto(origin,{waitUntil:"domcontentloaded"});
    await page.waitForFunction(() => window.TerraApp && window.TerraSources && window.TerraCatalog);
    await page.waitForFunction(() => document.querySelector("nav a[aria-current='page']"));
    assert.equal(await page.locator("#browse .card, #browse .hl-card").count(),0);
    assert.equal(await page.locator("#list-tools").isVisible(),false);
    assert.ok((await page.locator("#map").boundingBox()).height > 420);
    await page.locator("#search").fill("Turbotville");
    await page.locator("#source-areas-list a", {hasText:"Turbotville Cave"}).first().click();
    await page.locator("#detail h2", {hasText:"Turbotville Cave"}).waitFor();
    await page.locator("#detail summary", {hasText:"Sources and location estimate"}).click();
    assert.ok(await page.locator("#detail .source-citation a").count());
    await page.getByRole("button",{name:"Back",exact:true}).click();
    await page.locator("#search").fill("");
    await page.waitForFunction(() => !document.querySelector("#browse .card"));
    assert.equal(await page.locator("#list-tools").isVisible(),false);
    await page.locator("#search").fill("Carlsbad");
    await page.locator("#catalog-list .catalog-card a").first().click();
    await page.locator("#detail a",{hasText:"View source record"}).waitFor();
    const hash = await page.evaluate(() => location.hash);
    assert.ok(hash.startsWith("#/catalog/"),hash);
    await page.reload({waitUntil:"domcontentloaded"});
    await page.locator("#detail a",{hasText:"View source record"}).waitFor();
    await page.locator("#layer-info").click();
    await page.locator("#catalog-sources p",{hasText:"262,221"}).waitFor();
    await page.locator("#close-sources").click();
    await page.setViewportSize({width:1366,height:860});
    await page.getByRole("link",{name:"Map",exact:true}).click();
    await page.waitForFunction(() => document.querySelector("main.map-browse"));
    assert.equal(await page.locator("#search").inputValue(),"");
    assert.equal(await page.locator("#browse .card").count(),0);
    assert.ok((await page.locator("#map").boundingBox()).width > 1100);
    await page.locator("#type").selectOption("Cave");
    await page.locator("#browse .card").first().waitFor();
    await page.getByRole("link",{name:"Map",exact:true}).click();
    assert.equal(await page.locator("#type").inputValue(),"");
    assert.equal(await page.locator("#list-tools").isVisible(),false);
    assert.deepEqual(errors,[]); assert.deepEqual(bad,[]);
    console.log("390×844 and 1366×860 Chromium: search-first map, clearing search, circle citation, catalog detail, refreshed deep link, credits, type filter and Map reset. No application exceptions or same-origin HTTP errors.");
  } finally {await browser.close();}
})().catch(e => {console.error(e);process.exitCode=1;}).finally(() => server.close());
