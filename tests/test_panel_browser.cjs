/* Browser-level smoke test of the actual custom element against a fake HA API. */
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const frontend = path.join(__dirname,"..","custom_components","powerbackdrop","frontend");
const hostile = '<img src=x onerror=alert(1)>.png';
const model = {images:[{name:"Winter.jpg",size:223410,revision:"1"},{name:"Mountain.png",size:1800000,revision:"2"},{name:hostile,size:4000,revision:"3"},{name:"Loop.mp4",size:4000000,revision:"4",kind:"video",duration:6,width:3840,height:2160}],
  devices:[{id:"living",title:"Living Room",resolution:"4K",wallpaper:"Winter.jpg",adb:true,adb_state:"idle",decoder_info:{capability:"hevc4k60",source:"fire_tv_model",model:"AFTMA08C15"},delivery:{wallpaper:"Winter.jpg",retrieved_at:new Date().toISOString(),status:"served",codec:"hevc",codec_reason:"HEVC preferred",quality:"4k_60"}},
    {id:"game",title:"Game Room",resolution:"1080p",wallpaper:"(None)",adb:true,adb_state:"idle"},
    {id:"bedroom",title:"Bedroom",resolution:"1080p",wallpaper:"(None)",adb:false}], schedules:[],quality_options:{auto:"Automatic",static:"Static only",ultra_low:"480p / 15 FPS",performance:"720p / 15 FPS",
    balanced:"720p / 24 FPS","720p_30":"720p / 30 FPS","720p_45":"720p / 45 FPS","720p_60":"720p / 60 FPS",
    "1080p_24":"1080p / 24 FPS",high:"1080p / 30 FPS","1080p_45":"1080p / 45 FPS",ultra:"1080p / 60 FPS",
    "4k_24":"4K / 24 FPS (experimental)",maximum:"4K / 30 FPS (experimental)","4k_45":"4K / 45 FPS (experimental)","4k_60":"4K / 60 FPS (experimental)"},
    sidebar_hidden:false,time_zone:"America/New_York",video_available:true,video_queue:0,transcodes:[],preparations:[]};
model.library_usage={original_bytes:6000000,rendition_bytes:1000000,temporary_bytes:0,total_bytes:7000000,disk_free_bytes:1073741824,file_count:4};
model.devices[0].storage={cache_bytes:2000000,cache_files:2,total_bytes:8589934592,free_bytes:4294967296,at:"2026-12-22T12:00:00Z"};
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
  } else if (req.method==="GET") json(url.searchParams.get("progress")==="1"?{video_queue:model.video_queue,transcodes:model.transcodes,preparations:model.preparations}:model);
  else {
    let body="";req.on("data",d=>body+=d);req.on("end",()=>{
      const data=JSON.parse(body);calls.push(data);
      if(data.action==="quality"){for(const d of model.devices.filter(d=>data.device_ids.includes(d.id)))d.quality=data.quality;json({ok:true});}
      else if(data.action==="transcode"){
        const job={key:"test-key",wallpaper:data.wallpaper,quality:"4k_60",codec:"hevc",status:"encoding",percent:0,duration:6,device_ids:data.device_ids};
        const preparation={id:"test-batch",wallpaper:data.wallpaper,qualities:data.qualities,status:"processing",percent:0,jobs:[job]};
        model.video_queue=1;model.transcodes=[job];model.preparations=[preparation];json({preparation},202);
      }
      else if(data.action==="sidebar_visibility"){model.sidebar_hidden=data.hidden;json({sidebar_hidden:model.sidebar_hidden});}
      else if(data.action==="apply"||data.action==="refresh") {
        const devices=model.devices.filter(d=>data.device_ids.includes(d.id));
        if(data.action==="apply") for(const d of devices){d.wallpaper=data.wallpaper;if(data.qualities)d.quality=data.qualities[d.id];}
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
    await page.getByText("Decoder: HEVC · 4K60 · AFTMA08C15 · verified model profile",{exact:true}).waitFor();
    await page.getByText("Codec choice: HEVC preferred",{exact:true}).waitFor();
    await page.getByText("6.7 MiB used on Home Assistant",{exact:true}).waitFor();
    await page.getByText("PowerBackdrop cache: 1.9 MiB · 2 files",{exact:true}).waitFor();
    assert.equal(await page.getByText("Storage not reported yet",{exact:false}).count(),2);
    await page.getByRole("button",{name:"Winter.jpg",exact:true}).click();
    assert.equal(await page.locator("#delete").isDisabled(),true);
    await page.getByRole("button",{name:"Mountain.png",exact:true}).click();
    await page.getByRole("button",{name:"Apply to 3 TVs"}).click();
    await page.getByRole("status").filter({hasText:"Wallpaper and quality saved for 3 TVs"}).waitFor();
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
    const quality = page.getByRole("combobox",{name:"Video quality for Living Room"});
    assert.equal(await quality.locator("option").count(),16);
    for(const resolution of ["720p","1080p","4K"]) for(const fps of [24,30,45,60]){
      assert.ok((await quality.locator("option").allTextContents()).some(label=>label.startsWith(resolution+" / "+fps+" FPS")));
    }
    const countBefore=calls.length;
    await quality.selectOption("4k_60");
    await page.getByRole("combobox",{name:"Video quality for Game Room"}).selectOption("ultra");
    assert.equal(calls.length,countBefore);
    assert.equal(model.devices[0].quality,"auto");
    await page.getByRole("button",{name:"Loop.mp4",exact:true}).click();
    assert.equal(await page.locator("#apply").isDisabled(),true);
    await page.getByRole("button",{name:"Transcode",exact:true}).click();
    await page.getByRole("status").filter({hasText:"Encoding queued"}).waitFor();
    assert.equal(calls.at(-1).action,"transcode");
    assert.deepEqual(calls.at(-1).qualities,{living:"4k_60",game:"ultra",bedroom:"auto"});
    assert.equal(model.devices[0].wallpaper,"Mountain.png");
    assert.equal(model.devices[0].quality,"auto");
    assert.equal(await page.locator("#apply").isDisabled(),true);
    Object.assign(model.transcodes[0],{percent:52.5,encoded_seconds:3.15,speed:.5,fps:30,eta_seconds:6,method:"copy"});
    model.preparations[0].percent=52.5;
    await page.locator("#encodingJobs").getByText("52.5%",{exact:true}).waitFor();
    await page.locator("#encodingJobs").getByText(/ETA 6s/).waitFor();
    await page.locator("#encodingJobs").getByText("Remuxing",{exact:true}).waitFor();
    Object.assign(model.transcodes[0],{percent:100,status:"ready",eta_seconds:null});
    Object.assign(model.preparations[0],{percent:100,status:"ready"});
    model.video_queue=0;
    await page.getByText("Ready to apply · all renditions validated",{exact:true}).waitFor();
    await page.locator("#encodingJobs").getByText("Stream copied · no re-encode",{exact:true}).waitFor();
    await quality.selectOption("maximum");
    assert.equal(await page.locator("#apply").isDisabled(),true);
    await quality.selectOption("4k_60");
    await page.getByRole("button",{name:"Apply to 3 TVs"}).click();
    await page.getByRole("status").filter({hasText:"Wallpaper and quality saved for 3 TVs"}).waitFor();
    assert.equal(calls.at(-1).action,"apply");
    assert.equal(calls.at(-1).preparation_id,"test-batch");
    assert.equal(model.devices[0].wallpaper,"Loop.mp4");
    assert.equal(model.devices[0].quality,"4k_60");
    // Placement uses HA's existing dashboard WS APIs and must preserve every
    // existing view/property. YAML and generated dashboards are not changed.
    await page.setViewportSize({width:1380,height:900});
    const original = {title:"TV Control Beta",theme:"test",views:[
      {type:"sections",title:"TVs",path:"tv",sections:[{type:"grid",cards:[{type:"entities",entities:["media_player.game"]}]}]},
      {type:"sections",title:"App Updates",path:"app-updates",sections:[{type:"grid",cards:[{type:"markdown",content:"Keep this"}]}]}
    ]};
    await page.evaluate(config=>{
      window.testDashboards={
        "tv-control-beta":structuredClone(config),
        "generated-view":{strategy:{type:"original-states"}},
        "collision-view":{views:[{title:"Existing",path:"powerbackdrop",cards:[{type:"markdown",content:"Keep"}]}]}
      };
      window.wsCalls=[];
      document.querySelector("powerbackdrop-panel").hass={
        user:{is_admin:true}, fetchWithAuth:(url,init)=>fetch(url,init),
        callWS:async msg=>{
          window.wsCalls.push(structuredClone(msg));
          if(msg.type==="lovelace/dashboards/list") return [
            {title:"TV Control Beta",url_path:"tv-control-beta",mode:"storage"},
            {title:"Generated",url_path:"generated-view",mode:"storage"},
            {title:"Collision",url_path:"collision-view",mode:"storage"},
            {title:"YAML only",url_path:"yaml-view",mode:"yaml"}
          ];
          if(msg.type==="lovelace/config") return structuredClone(window.testDashboards[msg.url_path]);
          if(msg.type==="lovelace/config/save") {window.testDashboards[msg.url_path]=structuredClone(msg.config);return;}
          throw new Error("Unexpected WS command");
        }
      };
    },original);
    await page.getByRole("button",{name:"Add to dashboard"}).click();
    await page.locator("#dashboardSelect").selectOption("tv-control-beta");
    assert.equal(await page.locator("#dashboardSelect option[value='yaml-view']").count(),0);
    await page.locator("#hideAfterPlacement").check();
    await page.getByRole("button",{name:"Add tab",exact:true}).click();
    await page.getByRole("status").filter({hasText:"PowerBackdrop tab added to TV Control Beta"}).waitFor();
    assert.equal(model.sidebar_hidden,true);
    assert.equal(calls.at(-1).action,"sidebar_visibility");
    const actual=await page.evaluate(()=>window.testDashboards["tv-control-beta"]);
    assert.deepEqual(actual,{...original,views:[...original.views,{title:"PowerBackdrop",path:"powerbackdrop",icon:"mdi:wallpaper",type:"panel",cards:[{type:"custom:powerbackdrop-card"}]}]});
    assert.equal(await page.getByRole("link",{name:"Open the new tab"}).getAttribute("href"),"/tv-control-beta/powerbackdrop");
    await page.getByRole("button",{name:"Add to dashboard"}).click();
    await page.locator("#dashboardSelect").selectOption("tv-control-beta");
    await page.getByRole("button",{name:"Add tab",exact:true}).click();
    await page.getByRole("status").filter({hasText:"already installed"}).waitFor();
    assert.equal(await page.evaluate(()=>window.wsCalls.filter(c=>c.type==="lovelace/config/save").length),1);
    for(const [id,error] of [["generated-view","generated or not yet editable"],["collision-view","different tab already uses"]]) {
      await page.getByRole("button",{name:"Add to dashboard"}).click();
      await page.locator("#dashboardSelect").selectOption(id);
      await page.getByRole("button",{name:"Add tab",exact:true}).click();
      await page.locator("#placementError").filter({hasText:error}).waitFor();
      await page.locator("#cancelPlacement").click();
    }
    assert.equal(await page.evaluate(()=>window.wsCalls.filter(c=>c.type==="lovelace/config/save").length),1);

    // The custom card is registered, reuses the manager, does not nest a
    // sidebar/menu, and rejects non-admin users before calling the API.
    await page.evaluate(()=>{
      const old=document.querySelector("powerbackdrop-panel");
      old.remove();
      const card=document.createElement("powerbackdrop-card");
      card.setConfig({type:"custom:powerbackdrop-card"});
      card.hass={user:{is_admin:false},fetchWithAuth:()=>{throw Error("Non-admin requested management API")}};
      document.body.append(card);
    });
    await page.getByText("PowerBackdrop management requires a Home Assistant administrator.").waitFor();
    assert.equal(await page.locator("powerbackdrop-card powerbackdrop-panel").count(),0);
    await page.evaluate(()=>{
      document.querySelector("powerbackdrop-card").hass={user:{is_admin:true},fetchWithAuth:(url,init)=>fetch(url,init)};
    });
    await page.getByRole("button",{name:"Mountain.png",exact:true}).waitFor();
    assert.equal(await page.locator("powerbackdrop-panel[embedded]").count(),1);
    assert.equal(await page.locator("#addDashboard").isVisible(),false);
    assert.equal(await page.locator("ha-menu-button").isVisible(),false);
    await page.getByRole("button",{name:"Show sidebar entry"}).click();
    await page.getByRole("status").filter({hasText:"Standalone sidebar entry restored"}).waitFor();
    assert.equal(model.sidebar_hidden,false);
    await page.getByRole("button",{name:"Hide sidebar entry"}).click();
    await page.getByRole("status").filter({hasText:"Standalone sidebar entry hidden"}).waitFor();
    assert.equal(model.sidebar_hidden,true);
    await page.setViewportSize({width:390,height:844});
    const cardDimensions=await page.locator("powerbackdrop-card").evaluate(e=>({width:e.clientWidth,scrollWidth:e.scrollWidth}));
    assert.ok(cardDimensions.scrollWidth<=cardDimensions.width+2,JSON.stringify(cardDimensions));
    if(process.env.SCREENSHOT) await page.screenshot({path:process.env.SCREENSHOT,fullPage:true});
    assert.deepEqual(errors,[]);
    console.log("PowerBackdrop browser smoke test passed");
  } finally {await browser.close();}
}
main().catch(err=>{console.error(err);process.exitCode=1;}).finally(()=>server.close());

