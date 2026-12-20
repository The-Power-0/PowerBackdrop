/* Browser-level smoke test of the actual custom element against a fake HA API. */
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const frontend = path.join(__dirname,"..","custom_components","powerbackdrop","frontend");
const hostile = '<img src=x onerror=alert(1)>.png';
const model = {images:[{name:"Winter.jpg",size:223410,revision:"1"},{name:"Mountain.png",size:1800000,revision:"2"},{name:hostile,size:4000,revision:"3"}],
  devices:[{id:"living",title:"Living Room",resolution:"4K",wallpaper:"Winter.jpg",adb:true,adb_state:"idle",delivery:{wallpaper:"Winter.jpg",retrieved_at:new Date().toISOString(),status:"served"}},
    {id:"game",title:"Game Room",resolution:"1080p",wallpaper:"(None)",adb:true,adb_state:"idle"},
    {id:"bedroom",title:"Bedroom",resolution:"1080p",wallpaper:"(None)",adb:false}], schedules:[],time_zone:"America/New_York"};
const calls=[];
const server=http.createServer((req,res)=>{
  const url=new URL(req.url,"http://localhost");
  const json=(data,status=200)=>{res.writeHead(status,{"Content-Type":"application/json"});res.end(JSON.stringify(data));};
  if(url.pathname==="/") {
    res.writeHead(200,{"Content-Type":"text/html"});
    res.end('<html><meta name="viewport" content="width=device-width, initial-scale=1"><style>body{margin:0;background:#101b2c;color:#fff}powerbackdrop-panel{height:100vh;--primary-text-color:#eaf0fc;--secondary-text-color:#a9b8d2;--primary-background-color:#0d182b;--card-background-color:#142139;--divider-color:#354260}</style><script type=module src="/powerbackdrop_assets/panel.js"></script><powerbackdrop-panel></powerbackdrop-panel><script>customElements.whenDefined("powerbackdrop-panel").then(()=>{document.querySelector("powerbackdrop-panel").hass={fetchWithAuth:(url,init)=>fetch(url,init)}})</script></html>');
  } else if(url.pathname.startsWith("/powerbackdrop_assets/")) {
    const name=path.basename(url.pathname);
    if(!["panel.js","panel.css"].includes(name)){res.writeHead(404);return res.end();}
    res.writeHead(200,{"Content-Type":name.endsWith(".js")?"text/javascript":"text/css"});res.end(fs.readFileSync(path.join(frontend,name)));
  } else if (url.pathname.endsWith("/thumbnail")) {
    // The test fixture is a private mock response; actual production thumbnails are JPEG.
    res.writeHead(200,{"Content-Type":"image/svg+xml"});
    res.end('<svg xmlns="http://www.w3.org/2000/svg" width="480" height="270"><rect width="480" height="270" fill="#15335a"/><path d="M0 270L150 80 260 220 335 100 480 270Z" fill="#6d7fa4"/></svg>');
  } else if (url.pathname.endsWith("/upload") && req.method==="POST") {
    req.resume();req.on("end",()=>{const name=url.searchParams.get("name");model.images.push({name,size:500,revision:"new"});json({name},201);});
  } else if (req.method==="GET") json(model);
  else {
    let body="";req.on("data",d=>body+=d);req.on("end",()=>{
      const data=JSON.parse(body);calls.push(data);
      if(data.action==="apply"||data.action==="refresh") {
        const devices=model.devices.filter(d=>data.device_ids.includes(d.id));
        if(data.action==="apply") for(const d of devices)d.wallpaper=data.wallpaper;
        json({devices:devices.map(d=>({device_id:d.id,title:d.title,refresh:d.adb?"requested":"unavailable"}))});
      } else if(data.action==="schedule_save") {
        model.schedules=[{...data,id:"test-rule",last_run:null}];json({schedule:model.schedules[0]});
      } else if(data.action==="schedule_delete"){model.schedules=[];json({ok:true});}
      else if(data.action==="delete"){model.images=model.images.filter(i=>i.name!==data.name);json({ok:true});}
      else json({ok:true});
    });
  }
});
async function main(){
  await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve));
  const launch={headless:true,args:["--no-sandbox"]};
  if(process.env.CHROMIUM_PATH) launch.executablePath=process.env.CHROMIUM_PATH;
  const browser=await chromium.launch(launch);
  try{
    const page=await browser.newPage({viewport:{width:1380,height:900}});
    const errors=[];page.on("pageerror",e=>errors.push(e.message));page.on("dialog",d=>d.accept());
    await page.goto("http://127.0.0.1:"+server.address().port);
    await page.getByRole("button",{name:"Mountain.png",exact:true}).click();
    await page.getByRole("button",{name:"Apply to 3 TVs"}).click();
    await page.getByRole("status").filter({hasText:"Wallpaper saved for 3 TVs"}).waitFor();
    assert.equal(calls.at(-1).launcher,"powerlauncher");
    assert.equal(calls.at(-1).wallpaper,"Mountain.png");
    assert.equal(calls.at(-1).device_ids.length,3);
    await page.getByRole("button",{name:"New schedule"}).click();
    await page.locator("#ruleTitle").fill("Nightly rotation");
    await page.locator("#ruleMode").selectOption("interval");
    await page.locator("#ruleMinutes").fill("30");
    await page.locator("#addImage").selectOption("Winter.jpg");
    await page.getByRole("button",{name:"Add",exact:true}).click();
    await page.getByRole("button",{name:"Save schedule"}).click();
    await page.getByText("Nightly rotation",{exact:true}).waitFor();
    assert.equal(calls.at(-1).action,"schedule_save");
    assert.deepEqual(calls.at(-1).images,["Mountain.png","Winter.jpg"]);
    assert.equal(calls.at(-1).minutes,30);
    await page.locator("#files").setInputFiles({name:"Example.png",mimeType:"image/png",buffer:Buffer.from("test")});
    await page.getByRole("status").filter({hasText:"1 of 1 images uploaded"}).waitFor();
    await page.getByRole("button",{name:"Example.png",exact:true}).click();
    await page.locator("#delete").click();
    await page.getByRole("status").filter({hasText:"Wallpaper deleted"}).waitFor();
    assert.equal(calls.at(-1).action,"delete");
    assert.equal(await page.locator("img[onerror]").count(),0);
    await page.setViewportSize({width:390,height:844});
    await page.waitForTimeout(100);
    const dimensions=await page.locator("powerbackdrop-panel").evaluate(e=>({width:e.clientWidth,scrollWidth:e.scrollWidth}));
    assert.ok(dimensions.scrollWidth<=dimensions.width+2,JSON.stringify(dimensions));
    if(process.env.SCREENSHOT) await page.screenshot({path:process.env.SCREENSHOT,fullPage:true});
    assert.deepEqual(errors,[]);
    console.log("PowerBackdrop browser smoke test passed");
  } finally {await browser.close();}
}
main().catch(err=>{console.error(err);process.exitCode=1;}).finally(()=>server.close());
