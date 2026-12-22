/* PowerBackdrop: local, dependency-free Home Assistant custom panel. */
const BASE = "/api/powerbackdrop/manage";
const PAGE_SIZE = 36;
const VIDEO_EXT = /\.(mp4|m4v|mov|mkv|webm|avi|gif)$/i;
const QUALITIES = {auto:"Automatic",static:"Static only",ultra_low:"480p / 15 FPS",performance:"720p / 15 FPS",balanced:"720p / 24 FPS",high:"1080p / 30 FPS",ultra:"1080p / 60 FPS",maximum:"4K / 30 FPS (experimental)"};
const NONE = "(None)";
const CARD_TYPE = "custom:powerbackdrop-card";
const VIEW_PATH = "powerbackdrop";

// Append exactly one view, preserving the source configuration and all
// existing dashboard settings. Never take over a strategy dashboard.
function addWallpaperView(config) {
  if (!config || !Array.isArray(config.views) || config.strategy) {
    throw new Error("This dashboard is generated or not yet editable. Take control of it in Home Assistant first, then try again.");
  }
  const existing = config.views.find(view => view?.path === VIEW_PATH);
  if (existing) {
    if (existing.type === "panel" && existing.cards?.length === 1 && existing.cards[0]?.type === CARD_TYPE) {
      return {config, added:false};
    }
    throw new Error("A different tab already uses the path powerbackdrop. Use the manual card configuration or rename that tab.");
  }
  return {config:{...config,views:[...config.views,{title:"PowerBackdrop",path:VIEW_PATH,icon:"mdi:wallpaper",type:"panel",cards:[{type:CARD_TYPE}]}]},added:true};
}
const el = (tag, text, cls) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
};
const bytes = n => n >= 1073741824 ? (n / 1073741824).toFixed(2) + " GiB" : n >= 1048576 ? (n / 1048576).toFixed(1) + " MiB" : n >= 1024 ? (n / 1024).toFixed(1) + " KiB" : n + " B";
const stamp = value => value ? new Date(value).toLocaleString() : "Not yet";
const same = (a,b) => JSON.stringify(a) === JSON.stringify(b);
const selectionKey = qualities => JSON.stringify(Object.entries(qualities||{}).sort(([a],[b])=>a.localeCompare(b)));
const timeLeft = seconds => seconds>=60?Math.floor(seconds/60)+"m "+Math.floor(seconds%60)+"s":Math.ceil(seconds)+"s";
const effectiveQuality = (quality,resolution) => {
  if(quality==="auto") return resolution==="4K"?"high":"performance";
  if(resolution!=="4K") return ({ "4k_24":"1080p_24",maximum:"high","4k_45":"1080p_45","4k_60":"ultra"})[quality]||quality;
  return quality;
};

class PowerBackdropPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: "open"});
    this.model = {images: [], devices: [], schedules: [], transcodes: [], preparations: []};
    this.qualityDraft = new Map();
    this.selected = null;
    this.targets = new Set();
    this.page = 0;
    this.busy = false;
    this.urls = new Set();
    this.pendingImages = [];
    this.activeImages = 0;
    this.generation = 0;
    this.loaded = false;
  }

  set hass(value) {
    this._hass = value;
    if (this.menu) this.menu.hass = value;
    if (this.isConnected && !this.loaded && value?.fetchWithAuth) {
      this.loaded = true;
      this.reload().catch(e => this.notice(e.message,true));
    }
  }
  set narrow(value) { if (this.menu) this.menu.narrow = value; this._narrow = value; }
  $(selector) { return this.shadowRoot.querySelector(selector); }

  connectedCallback() {
    if (!this.menu) this.build();
    this.loaded = false;
    this.renderedGallery = false;
    if (this._hass?.fetchWithAuth) this.hass = this._hass;
    this.timer = setInterval(() => {
      if (!this.busy && !this.loading && !document.hidden && this._hass?.fetchWithAuth) {
        this.reload().catch(() => {});
      }
    }, 15000);
    this.progressTimer = setInterval(() => {
      if(!this.busy&&!this.loading&&!this.progressLoading&&!document.hidden&&this._hass?.fetchWithAuth&&this.model.video_queue>0)
        this.reloadProgress().catch(()=>{});
    }, 1500);
  }
  disconnectedCallback() {
    clearInterval(this.timer);
    clearInterval(this.progressTimer);
    this.clearImages();
    this.loaded = false;
  }

  build() {
    this.shadowRoot.innerHTML = `
      <link rel="stylesheet" href="/powerbackdrop_assets/panel.css?v=0.6.4b1">
      <header><ha-menu-button></ha-menu-button><ha-icon icon="mdi:wallpaper"></ha-icon><h1>PowerBackdrop</h1><span class="spacer"></span><button id="addDashboard">Add to dashboard</button><button id="sidebarToggle" hidden>Hide sidebar entry</button><button id="rescan">Rescan</button></header>
      <main>
        <div class="layout">
          <section class="card">
            <h2>Wallpaper library</h2>
            <div id="libraryUsage" class="storage-summary" aria-live="polite"></div>
            <div id="drop" class="drop"><button class="primary" id="upload">Upload wallpapers</button><span>Drop pictures, videos or GIFs here</span><span class="subtle">32 MiB per image · 256 MiB / 120 sec per video</span><span id="engine" class="subtle"></span></div>
            <input id="files" type="file" accept=".jpg,.jpeg,.png,.webp,.mp4,.m4v,.mov,.mkv,.webm,.avi,.gif" multiple hidden>
            <div class="toolbar"><input id="search" type="search" placeholder="Search wallpapers" aria-label="Search wallpapers"><span id="count" class="subtle"></span><button id="delete" class="danger" disabled>Delete selected</button></div>
            <div id="deleteHint" class="subtle" hidden></div>
            <div id="gallery" class="gallery" aria-label="Wallpaper gallery"><div class="empty">Loading library…</div></div>
            <div class="pagination" id="pagination"><button id="prev">Previous</button><span id="page" class="subtle"></span><button id="next">Next</button></div>
          </section>
          <section class="card">
            <h2>Prepare &amp; apply wallpaper</h2>
            <div id="preview" aria-label="Selected wallpaper"></div>
            <div class="toolbar"><h3>TVs</h3><span class="spacer"></span><button id="all">Select all</button><button id="none">Clear</button></div>
            <div id="devices" class="devices"></div>
            <div class="controls">
              <label><input type="checkbox" id="instant" checked> Request immediate refresh</label>
              <label class="field">Launcher <select id="launcher"><option value="powerlauncher">PowerLauncher</option><option value="auto">Auto detect</option><option value="arc">Arc (experimental)</option></select></label>
              <div id="prepareStatus" class="prepare-status" hidden></div>
              <div class="toolbar"><button class="primary" id="transcode" hidden>Transcode</button><button class="primary" id="apply">Apply to selected TVs</button><button id="refresh">Refresh selected TVs</button><button id="clearAssignment">Clear assignment</button></div>
              <div class="subtle">Delivery status reports the last plugin request, not what is currently visible on the TV. An offline TV retrieves its saved assignment when it reconnects.</div>
            </div>
          </section>
        </div>
        <section class="card encoding" id="encodingSection" hidden>
          <div class="schedule-head"><h2>FFmpeg encoding</h2><span class="spacer"></span><span class="subtle" id="encodingCount"></span><button id="resumePreparation" hidden>Resume preparation</button></div>
          <div id="encodingJobs" class="encoding-jobs"></div>
        </section>
        <section class="card schedules">
          <div class="schedule-head"><h2>Schedules &amp; rotations</h2><button class="primary" id="newRule">New schedule</button></div>
          <div id="rules" class="rules"></div>
        </section>
        <div id="status" role="status" aria-live="polite" hidden></div>
        <dialog id="placement"><form id="placementForm">
          <h2>Add PowerBackdrop to a dashboard</h2>
          <label class="field">Existing dashboard<select id="dashboardSelect" required></select></label>
          <div class="subtle">Adds one full-width PowerBackdrop tab to the selected dashboard. Existing tabs and cards are left unchanged. Only editable storage dashboards are listed.</div>
          <div class="checks"><label><input type="checkbox" id="hideAfterPlacement"> Hide standalone PowerBackdrop sidebar entry after adding tab (all users)</label></div>
          <div id="placementError" role="alert" class="warning" hidden></div>
          <div class="toolbar"><button id="cancelPlacement" type="button">Cancel</button><button id="savePlacement" class="primary" type="submit" disabled>Add tab</button></div>
        </form></dialog>
        <dialog id="editor"><form id="ruleForm">
          <h2 id="editorTitle">New schedule</h2>
          <label class="field">Name<input id="ruleTitle" type="text" maxlength="80" required placeholder="Evening wallpapers"></label>
          <div class="fields">
            <label class="field">Frequency<select id="ruleMode"><option value="daily">Daily</option><option value="interval">Every N minutes</option></select></label>
            <label class="field" id="dailyField">Time (Home Assistant)<input type="time" id="ruleTime" value="08:00"></label>
            <label class="field" id="intervalField" hidden>Minutes<input type="number" id="ruleMinutes" min="5" max="10080" value="60"></label>
          </div>
          <div class="fields"><label class="field">Season starts (MM-DD, optional)<input type="text" id="seasonStart" placeholder="12-01" maxlength="5" pattern="[0-9]{2}-[0-9]{2}"></label><label class="field">Season ends (MM-DD)<input type="text" id="seasonEnd" placeholder="12-31" maxlength="5" pattern="[0-9]{2}-[0-9]{2}"></label></div>
          <fieldset><legend>TVs</legend><div id="ruleDevices" class="checks"></div></fieldset>
          <fieldset><legend>Wallpaper playlist</legend><div class="toolbar"><select id="addImage" aria-label="Wallpaper to add"></select><button type="button" id="playlistAdd">Add</button></div><div id="playlist"></div><span class="subtle">Images rotate in this order. Choose one for a fixed wallpaper.</span></fieldset>
          <label class="field">Launcher<select id="ruleLauncher"><option value="powerlauncher">PowerLauncher</option><option value="auto">Auto detect</option><option value="arc">Arc (experimental)</option></select></label>
          <div class="checks"><label><input type="checkbox" id="ruleEnabled" checked> Enabled</label><label><input type="checkbox" id="ruleInstant" checked> Request immediate refresh</label></div>
          <div class="subtle">Daily schedules catch up once on the same day; interval rotations resume without replaying missed changes. One enabled schedule per TV for any overlapping season.</div>
          <div id="ruleError" role="alert" class="warning" hidden></div>
          <div class="toolbar"><button type="button" id="cancelRule">Cancel</button><button type="submit" id="saveRule" class="primary">Save schedule</button></div>
        </form></dialog>
      </main>`;
    this.menu = this.$("ha-menu-button");
    this.menu.hass = this._hass;
    this.menu.narrow = this._narrow;
    this.$("#upload").onclick = () => this.$("#files").click();
    this.$("#files").onchange = e => { const files = [...e.target.files]; e.target.value = ""; this.upload(files); };
    const drop = this.$("#drop");
    drop.ondragover = e => { e.preventDefault(); if (!this.busy) drop.classList.add("over"); };
    drop.ondragleave = () => drop.classList.remove("over");
    drop.ondrop = e => { e.preventDefault(); drop.classList.remove("over"); if (!this.busy) this.upload([...e.dataTransfer.files]); };
    this.$("#delete").onclick = () => { if (this.selected) this.removeImage(this.selected); };
    this.$("#search").oninput = () => { this.page = 0; this.renderGallery(); };
    this.$("#prev").onclick = () => { this.page--; this.renderGallery(); };
    this.$("#next").onclick = () => { this.page++; this.renderGallery(); };
    this.$("#rescan").onclick = () => this.run(async () => { await this.change("rescan"); this.notice("Library refreshed."); });
    this.$("#addDashboard").onclick = () => this.openPlacement();
    this.$("#sidebarToggle").onclick = () => this.run(async()=>{
      const hidden=!this.model.sidebar_hidden;
      await this.change("sidebar_visibility",{hidden});
      this.model.sidebar_hidden=hidden;
      this.notice(hidden?"Standalone sidebar entry hidden.":"Standalone sidebar entry restored.");
    });
    this.$("#cancelPlacement").onclick = () => this.$("#placement").close();
    this.$("#placementForm").onsubmit = e => { e.preventDefault(); this.savePlacement(); };
    this.$("#all").onclick = () => { this.targets = new Set(this.model.devices.map(d => d.id)); this.renderDevices(); this.renderEncoding(); };
    this.$("#none").onclick = () => { this.targets.clear(); this.renderDevices(); this.renderEncoding(); };
    this.$("#apply").onclick = () => this.apply();
    this.$("#transcode").onclick = () => this.transcode();
    this.$("#resumePreparation").onclick = () => this.resumePreparation();
    this.$("#refresh").onclick = () => this.refresh();
    this.$("#clearAssignment").onclick = () => {
      if (confirm("Clear the saved wallpaper assignment for the selected TVs? The launcher may retain its last cached image.")) {
        this.run(async()=>{
          await this.change("apply",{wallpaper:NONE,device_ids:[...this.targets],refresh:false});
          this.notice("Saved assignments cleared. TVs may retain their cached wallpaper.");
        });
      }
    };
    this.$("#newRule").onclick = () => this.editRule();
    this.$("#ruleMode").onchange = () => this.ruleMode();
    this.$("#playlistAdd").onclick = () => {
      const value = this.$("#addImage").value;
      if (value && !this.playlist.includes(value)) { this.playlist.push(value); this.renderPlaylist(); }
    };
    this.$("#cancelRule").onclick = () => this.$("#editor").close();
    this.$("#ruleForm").onsubmit = e => { e.preventDefault(); this.saveRule(); };
    this.renderPreview();
    this.renderDevices();
    this.renderRules();
    this.renderEncoding();
  }

  async api(path = "", init = {}) {
    const response = await this._hass.fetchWithAuth(BASE + path, init);
    if (!response.ok) {
      let message = "Request failed (" + response.status + ")";
      try { message = (await response.json()).message || message; } catch {}
      throw new Error(message);
    }
    return response;
  }
  async change(action, data = {}) {
    const response = await this.api("", {method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({...data,action})});
    return response.json();
  }
  notice(message, error = false) {
    const node = this.$("#status");
    node.hidden = false; node.classList.toggle("error",error); node.textContent = message;
  }
  async reload() {
    if (this.loading) return this.reloadPromise;
    this.loading = true;
    this.reloadPromise = this.fetchState();
    try { await this.reloadPromise; }
    finally { this.loading = false; this.reloadPromise = null; }
  }
  async fetchState() {
      const old = this.model;
      const result = await (await this.api()).json();
      if (!this.isConnected) return;
      this.model = result;
      // Draft qualities are local until Apply, not configuration writes.
      for(const id of this.qualityDraft.keys()) if(!result.devices.some(d=>d.id===id)) this.qualityDraft.delete(id);
      this.$("#engine").textContent = result.video_available === undefined ? "" : result.video_available ? "Video processing ready · "+(result.video_queue||0)+" queued" : "FFmpeg unavailable · image wallpapers still work";
      this.renderStorage();
      const allowed = new Set(result.devices.map(d=>d.id));
      this.targets = new Set([...this.targets].filter(id=>allowed.has(id)));
      if (!this.initialTargets && allowed.size) { this.targets = allowed; this.initialTargets = true; }
      if (this.selected && !result.images.some(i=>i.name===this.selected)) this.selected = null;
      if (!same(old.images,result.images) || !this.renderedGallery) {
        this.renderGallery(); this.renderPreview();
      }
      if (!same(old.devices,result.devices) || !same(old.quality_options,result.quality_options) || !this.renderedDevices) this.renderDevices();
      if (!same(old.schedules,result.schedules) || !this.renderedRules) this.renderRules();
      this.renderEncoding();
      this.updateButtons();
  }
  async reloadProgress() {
    this.progressLoading=true;
    try {
      const result=await (await this.api("?progress=1")).json();
      if(!this.isConnected||this.loading||this.busy)return;
      Object.assign(this.model,result);
      this.renderEncoding();this.updateButtons();
    } finally { this.progressLoading=false; }
  }
  async run(task) {
    if (this.busy) return;
    this.busy = true; this.updateButtons();
    if (this.loading && this.reloadPromise) await this.reloadPromise.catch(()=>{});
    try { await task(); }
    catch (error) { this.notice(error.message || String(error),true); }
    finally {
      this.busy = false;
      try { await this.reload(); } catch(e) { this.notice(e.message,true); }
      this.updateButtons();
    }
  }

  makeImage(image, preview = false) {
    const wrap = el("div",undefined,"image-wrap");
    const label = el("span","Loading…","subtle");
    const img = el("img"); img.alt = image.name;
    wrap.append(label,img);
    img.hidden = true;
    const job = {img,label,image,preview,generation:this.generation};
    if (preview || !("IntersectionObserver" in window)) {
      this.pendingImages.push(job); this.pumpImages();
    } else {
      this.observer ??= new IntersectionObserver(entries => {
        for (const entry of entries) if (entry.isIntersecting) {
          const item = entry.target._pbJob;
          this.observer.unobserve(entry.target);
          this.pendingImages.push(item);
        }
        this.pumpImages();
      },{rootMargin:"220px"});
      wrap._pbJob = job; this.observer.observe(wrap);
    }
    return wrap;
  }
  clearImages() {
    this.generation++; this.observer?.disconnect(); this.pendingImages=[];
    for (const url of this.urls) URL.revokeObjectURL(url);
    this.urls.clear();
  }
  releaseImages(container) {
    for(const img of container.querySelectorAll("img")) {
      if(img.src.startsWith("blob:")) { URL.revokeObjectURL(img.src); this.urls.delete(img.src); }
    }
    for(const wrap of container.querySelectorAll(".image-wrap")) this.observer?.unobserve(wrap);
  }
  pumpImages() {
    while(this.activeImages < 4 && this.pendingImages.length) {
      const job=this.pendingImages.shift();
      if (job.generation!==this.generation) continue;
      this.activeImages++;
      (async () => {
        try {
          const query = new URLSearchParams({name:job.image.name, preview:job.preview?"1":"0",v:job.image.revision});
          const response=await this.api("/thumbnail?"+query);
          const blob=await response.blob();
          if(job.generation!==this.generation || !job.img.isConnected) return;
          const url=URL.createObjectURL(blob); this.urls.add(url);
          job.img.src=url; job.img.hidden=false; job.label.hidden=true;
        } catch { if(job.img.isConnected) job.label.textContent="Preview unavailable"; }
        finally { this.activeImages--; this.pumpImages(); }
      })();
    }
  }
  renderStorage() {
    const box=this.$("#libraryUsage");
    const usage=this.model.library_usage;
    box.replaceChildren();
    if (!usage) { box.textContent="Library storage information unavailable"; return; }
    box.append(el("strong",bytes(usage.total_bytes)+" used on Home Assistant"),
      el("div",bytes(usage.original_bytes)+" originals · "+bytes(usage.rendition_bytes)+" optimized videos"+(usage.temporary_bytes?" · "+bytes(usage.temporary_bytes)+" temporary":""),"subtle"),
      el("div",bytes(usage.disk_free_bytes)+" free on library filesystem","subtle"));
  }
  deleteProtection(name) {
    if (!name) return "Select a wallpaper to delete.";
    if (this.model.devices.some(d=>d.wallpaper===name)) return "Assigned to a TV. Apply another wallpaper first.";
    if (this.model.schedules.some(s=>s.images.includes(name))) return "Used by a schedule. Edit the schedule first.";
    if ((this.model.transcodes||[]).some(j=>j.wallpaper===name&&["queued","encoding","validating"].includes(j.status))) return "Currently encoding. Wait for encoding to finish.";
    return "";
  }
  renderGallery() {
    const gallery=this.$("#gallery");
    this.releaseImages(gallery); gallery.replaceChildren();
    this.pendingImages=this.pendingImages.filter(job=>job.img.isConnected);
    this.renderedGallery=true;
    const search=this.$("#search").value.toLowerCase();
    const images=this.model.images.filter(i=>i.name.toLowerCase().includes(search));
    const pages=Math.max(1,Math.ceil(images.length/PAGE_SIZE));
    this.page=Math.max(0,Math.min(this.page,pages-1));
    this.$("#count").textContent=images.length+" wallpaper"+(images.length===1?"":"s");
    if(!images.length) gallery.append(el("div",search?"No matching wallpapers.":"No wallpapers yet. Upload a wallpaper to get started.","empty"));
    for(const image of images.slice(this.page*PAGE_SIZE,(this.page+1)*PAGE_SIZE)) {
      const tile=el("button",undefined,"tile");
      tile.type="button"; tile.title=image.name; tile.setAttribute("aria-label",image.name); tile.setAttribute("aria-pressed", String(this.selected===image.name));
      tile.classList.toggle("active",this.selected===image.name);
      const meta=el("span",undefined,"meta");
      meta.append(el("span",image.name,"filename"),el("span",(image.kind==="video"?"Video · "+(image.duration?image.duration+"s · ":""):"")+bytes(image.size),"subtle"));
      tile.append(this.makeImage(image),meta);
      tile.onclick=()=>{
        this.selected=image.name;
        for(const other of gallery.querySelectorAll("button")) {
          const yes=other===tile; other.classList.toggle("active",yes); other.setAttribute("aria-pressed",String(yes));
        }
        this.renderPreview(); this.renderEncoding(); this.updateButtons();
      };
      gallery.append(tile);
    }
    this.$("#pagination").hidden=pages<=1;
    this.$("#prev").disabled=this.page<=0;
    this.$("#next").disabled=this.page>=pages-1;
    this.$("#page").textContent=(this.page+1)+" / "+pages;
  }
  renderPreview() {
    const container=this.$("#preview");
    this.releaseImages(container); container.replaceChildren();
    this.pendingImages=this.pendingImages.filter(job=>job.img.isConnected);
    const selected=this.model.images.find(i=>i.name===this.selected);
    if(!selected) { container.append(el("div","Select a wallpaper from the gallery.","empty")); return; }
    const meta=el("div",undefined,"preview-meta");
    const title=el("span",selected.name,"filename"); title.title=selected.name;
    meta.append(title); container.append(this.makeImage(selected,true),meta);
    if(selected.kind==="video") container.append(el("div",selected.invalid?"Video unavailable":(selected.duration||"?")+" sec · "+(selected.width||"?")+" × "+(selected.height||"?")+" · "+bytes(selected.size)+" · server-generated poster","subtle"));
    this.updateButtons();
  }
  selectedQualities() {
    return Object.fromEntries(this.model.devices.filter(d=>this.targets.has(d.id)).map(d=>[d.id,this.qualityDraft.get(d.id)||d.quality||"auto"]));
  }
  needsTranscode() {
    const selected=this.model.images.find(i=>i.name===this.selected);
    return selected?.kind==="video"&&Object.values(this.selectedQualities()).some(q=>q!=="static");
  }
  matchingPreparation() {
    const key=selectionKey(this.selectedQualities());
    return (this.model.preparations||[]).find(b=>b.wallpaper===this.selected&&selectionKey(b.qualities)===key);
  }
  latestPreparation() {
    return (this.model.preparations||[]).find(b=>this.model.images.some(i=>i.name===b.wallpaper)&&
      Object.keys(b.qualities).every(id=>this.model.devices.some(d=>d.id===id)));
  }
  resumePreparation() {
    const batch=this.latestPreparation();
    if(!batch||this.busy)return;
    this.selected=batch.wallpaper;
    this.targets=new Set(Object.keys(batch.qualities));
    for(const [id,quality] of Object.entries(batch.qualities)){
      const saved=this.model.devices.find(d=>d.id===id)?.quality||"auto";
      if(quality===saved)this.qualityDraft.delete(id);else this.qualityDraft.set(id,quality);
    }
    this.renderGallery();this.renderPreview();this.renderDevices();this.renderEncoding();
    this.$("#preview").scrollIntoView({block:"nearest"});
  }
  renderEncoding() {
    const jobs=this.model.transcodes||[];
    const section=this.$("#encodingSection"), container=this.$("#encodingJobs");
    section.hidden=!jobs.length;container.replaceChildren();
    const resume=this.$("#resumePreparation");resume.hidden=!this.latestPreparation();resume.disabled=this.busy;
    this.$("#encodingCount").textContent=(this.model.video_queue||0)+" active / queued";
    const qualities=this.model.quality_options||QUALITIES;
    const labels={queued:"Queued",encoding:"Encoding",validating:"Validating file",ready:"Ready",failed:"Failed",expired:"Cache expired"};
    const batch=this.matchingPreparation();
    for(const job of jobs) {
      const row=el("div",undefined,"encoding-job"), head=el("div",undefined,"encoding-head");
      const selected=batch?.jobs?.find(j=>j.key===job.key);
      const name=el("div",job.wallpaper,"encoding-name");
      const formats=(qualities[job.quality]||job.quality)+" · "+String(job.codec||"").toUpperCase();
      head.append(name,el("span",(job.status==="encoding"&&job.method==="copy"?"Remuxing":labels[job.status]||job.status),"chip "+(job.status==="ready"?"good":job.status==="failed"?"warning":"")));
      const detail=el("div",formats+(selected?" · "+selected.device_ids.map(id=>this.model.devices.find(d=>d.id===id)?.title||id).join(", "):""),"subtle");
      const progress=el("progress");progress.max=100;progress.value=Number(job.percent)||0;
      progress.setAttribute("aria-label",job.wallpaper+" "+formats+" encoding progress");
      const stat=el("div",undefined,"encoding-metrics");
      stat.append(el("span",Math.round(progress.value*10)/10+"%"),el("span",job.status==="ready"?(job.method==="copy"?"Stream copied · no re-encode":job.cached?"Cached":"Validated"):job.status==="queued"?"Waiting":job.status==="validating"?"Checking output":
        job.status==="encoding"?[job.duration?((job.encoded_seconds||0).toFixed(1)+" / "+job.duration+"s"):"",job.speed?job.speed+"×":"",job.fps?job.fps+" FPS":"",job.eta_seconds!=null?"ETA "+timeLeft(job.eta_seconds):""].filter(Boolean).join(" · "):""));
      row.append(head,detail,progress,stat);
      if(job.error)row.append(el("div",job.error,"warning subtle"));
      container.append(row);
    }
  }
  renderDevices() {
    const list=this.$("#devices"); list.replaceChildren(); this.renderedDevices=true;
    if(!this.model.devices.length) list.append(el("div","Add a PowerBackdrop TV in Settings → Devices & services.","empty"));
    const qualities=this.model.quality_options||QUALITIES;
    for(const device of this.model.devices) {
      const row=el("div",undefined,"device"),check=el("input"); check.type="checkbox"; check.setAttribute("aria-label","Select "+device.title); check.checked=this.targets.has(device.id);
      check.onchange=()=>{if(check.checked)this.targets.add(device.id);else this.targets.delete(device.id);this.renderEncoding();this.updateButtons();};
      const details=el("div",undefined,"details"), title=el("div",undefined,"device-title");
      title.append(el("span",device.title,"device-label"),el("span",device.resolution,"chip"));
      const assigned=el("div",undefined,"row-text"); assigned.append("Assigned: ",el("b",device.wallpaper===NONE?"None":device.wallpaper));
      const delivery=device.delivery||{}, refresh=device.refresh||{};
      const retrieved=delivery.wallpaper===device.wallpaper && ["served","not_modified"].includes(delivery.status);
      const last=el("div",delivery.wallpaper?("Last retrieved: "+delivery.wallpaper+" · "+stamp(delivery.retrieved_at)):"No plugin delivery recorded since HA started.","row-text");
      const outcome=el("div",retrieved?"Assignment retrieved":delivery.status==="processing"?"Processing optimized video":delivery.status==="failed"?"Video processing failed; retry later":device.wallpaper===NONE?"No assignment":"Awaiting plugin retrieval", "row-text "+(retrieved?"good":"warning"));
      const adb=el("div",device.adb?("TV state: "+(device.adb_state||"unknown")+" · ADB configured"):"ADB not configured","row-text");
      if(refresh.status) adb.append(" · "+({requested:"refresh requested",failed:"refresh failed",unavailable:"refresh unavailable"}[refresh.status]||refresh.status)+" "+stamp(refresh.at));
      const quality=el("select"); quality.setAttribute("aria-label","Video quality for "+device.title);
      for(const [key,name] of Object.entries(qualities)){const option=el("option",name);option.value=key;quality.append(option);}
      quality.value=this.qualityDraft.get(device.id)||device.quality||"auto"; quality.disabled=this.busy;
      const qualityRow=el("label",undefined,"field"); qualityRow.append("Video quality ",quality);
      const qualityHint=el("span",undefined,"subtle");
      const updateHint=()=>{
        const effective=effectiveQuality(quality.value,device.resolution);
        const saved=device.quality||"auto";
        qualityHint.textContent="Effective limit: "+(qualities[effective]||effective)+(quality.value!==saved?" · staged (saved: "+(qualities[saved]||saved)+")":"");
      };
      quality.onchange=()=>{
        if(quality.value===(device.quality||"auto"))this.qualityDraft.delete(device.id);
        else this.qualityDraft.set(device.id,quality.value);
        updateHint();this.renderEncoding();this.updateButtons();
      };
      updateHint();qualityRow.append(qualityHint);
      details.append(title,assigned,outcome,last,adb,qualityRow);
      const storage=device.storage||{};
      const storageBox=el("div",undefined,"storage-summary");
      if(storage.total_bytes>0) {
        const used=storage.total_bytes-storage.free_bytes;
        const usageBar=el("progress"); usageBar.max=storage.total_bytes; usageBar.value=used;
        usageBar.setAttribute("aria-label",device.title+" internal storage used");
        storageBox.append(el("strong","PowerBackdrop cache: "+bytes(storage.cache_bytes)+" · "+storage.cache_files+" file"+(storage.cache_files===1?"":"s")),
          el("div",bytes(used)+" used / "+bytes(storage.total_bytes)+" · "+bytes(storage.free_bytes)+" available","subtle"),
          usageBar,el("div","Last storage report: "+stamp(storage.at),"subtle"));
      } else storageBox.append(el("div","Storage not reported yet · update plugin and refresh TV","subtle"));
      details.append(storageBox);
      const decoder=device.decoder_info||{};
      const caps={hevc4k60:"HEVC · 4K60",hevc1080p60:"HEVC · 1080p60",avc:"AVC only"};
      details.append(el("div","Decoder: "+(caps[decoder.capability]||"Not reported · HEVC preferred")+(decoder.model?" · "+decoder.model:"")+(decoder.source==="fire_tv_model"?" · verified model profile":decoder.source==="legacy"?" · legacy client":""),"subtle"));
      if(delivery.codec_reason) details.append(el("div","Codec choice: "+delivery.codec_reason,"subtle"));
      if(delivery.codec) details.append(el("div","Delivered: "+(qualities[delivery.quality]||delivery.quality)+" · "+delivery.codec.toUpperCase()+(delivery.fallback?" · fallback "+delivery.fallback:""),"subtle"));
      const perf=device.playback||{};
      if (perf.revision && perf.revision===delivery.revision && delivery.wallpaper===device.wallpaper) {
        const total=perf.rendered+perf.dropped, drop=total?((100*perf.dropped/total).toFixed(1)+"% dropped"):"No frames yet";
        const measured=perf.sample_ms>0?(perf.rendered*1000/perf.sample_ms).toFixed(1)+" rendered FPS":"Measuring";
        details.append(el("div","Playback report: "+perf.state+" · "+stamp(perf.at),"row-text"));
        details.append(el("div",perf.width+" × "+perf.height+" · "+perf.fps+" source FPS · "+measured+" · "+drop,"subtle"));
        details.append(el("div",(perf.decoder||"Decoder not initialized")+" · "+perf.startup_ms+" ms startup · "+Math.round(perf.memory_kb/1024)+" MB launcher PSS","subtle"));
        if(perf.sample_ms>0) details.append(el("div",(100*perf.cpu_ms/(perf.sample_ms+perf.startup_ms)).toFixed(1)+"% launcher CPU (one-core scale)"+(perf.input_count?" · input dispatch avg "+perf.input_avg_ms+" ms, max "+perf.input_max_ms+" ms ("+perf.input_count+" keys)":" · no navigation samples"),"subtle"));
        if(perf.reason) details.append(el("div",perf.reason,"warning"));
      }
      row.append(check,details); list.append(row);
    }
    this.updateButtons();
  }
  updateButtons() {
    if (!this.menu) return;
    const count=this.targets.size;
    this.$("#resumePreparation").disabled=this.busy;
    const toggle=this.$("#sidebarToggle");
    const known=typeof this.model.sidebar_hidden==="boolean";
    toggle.hidden=!known||(!this.hasAttribute("embedded")&&!this.model.sidebar_hidden);
    toggle.textContent=this.model.sidebar_hidden?"Show sidebar entry":"Hide sidebar entry";
    toggle.disabled=this.busy;
    const needs=this.needsTranscode(), batch=needs?this.matchingPreparation():null;
    const transcode=this.$("#transcode"), status=this.$("#prepareStatus");
    transcode.hidden=!needs;transcode.disabled=this.busy||!count||this.model.video_available===false||batch?.status==="processing";
    transcode.textContent=batch?.status==="processing"?"Transcoding…":batch?.status==="failed"?"Retry transcode":batch?.status==="ready"?"Transcode again":"Transcode";
    status.hidden=!needs;status.replaceChildren();
    if(needs){
      const ready=batch?.status==="ready", working=batch?.status==="processing";
      status.append(el("div",ready?"Ready to apply · all renditions validated":working?"Preparing renditions · "+batch.percent+"%":batch?.status==="failed"?"Preparation incomplete · retry or change quality":"Select quality for each TV, then transcode before applying.",ready?"good":batch?.status==="failed"?"warning":"subtle"));
      if(batch){
        const progress=el("progress");progress.max=100;progress.value=batch.percent;progress.setAttribute("aria-label","Overall rendition preparation");status.append(progress);
        status.append(el("div",batch.jobs.filter(j=>j.status==="ready").length+" / "+batch.jobs.length+" renditions ready · TV assignments unchanged","subtle"));
      }
      if(!ready&&!working&&this.model.video_available===false)status.append(el("div","FFmpeg is unavailable.","warning"));
    }
    this.$("#apply").disabled=this.busy||!this.selected||!count||(needs&&batch?.status!=="ready");
    this.$("#apply").textContent=count?"Apply to "+count+" TV"+(count===1?"":"s"):"Apply to selected TVs";
    this.$("#refresh").disabled=this.busy||!count;
    this.$("#clearAssignment").disabled=this.busy||!count;
    const remove=this.$("#delete");
    const protectedReason=this.deleteProtection(this.selected);
    remove.disabled=this.busy||!!protectedReason;
    remove.title=protectedReason||"Permanently delete selected wallpaper";
    remove.textContent=this.selected&&protectedReason?"Delete (protected)":"Delete selected";
    const hint=this.$("#deleteHint");
    hint.hidden=!this.selected||!protectedReason;
    hint.textContent=hint.hidden?"":protectedReason;
    for(const id of ["upload","rescan","addDashboard","newRule","all","none"]) {
      const node=this.$("#"+id); if(node) node.disabled=this.busy||(id==="newRule"&&(!this.model.images.length||!this.model.devices.length));
    }
  }
  async openPlacement() {
    const dialog=this.$("#placement"), select=this.$("#dashboardSelect");
    const error=this.$("#placementError"), save=this.$("#savePlacement");
    select.replaceChildren(); error.hidden=true; save.disabled=true;
    this.dashboards=[];
    this.$("#hideAfterPlacement").checked=false;
    dialog.showModal();
    try {
      if (!this._hass?.callWS) throw new Error("Dashboard management is not available in this Home Assistant session.");
      const dashboards=await this._hass.callWS({type:"lovelace/dashboards/list"});
      if (!dialog.open) return;
      this.dashboards=(Array.isArray(dashboards)?dashboards:[]).filter(d=>d?.mode==="storage"&&typeof d.url_path==="string"&&d.url_path);
      if (!this.dashboards.length) throw new Error("No editable storage dashboards found. You can still add the custom:powerbackdrop-card card manually.");
      const placeholder=el("option","Choose a dashboard");
      placeholder.value=""; placeholder.disabled=true; placeholder.selected=true; select.append(placeholder);
      for(const d of this.dashboards) {
        const option=el("option",d.title||d.url_path); option.value=d.url_path; select.append(option);
      }
      select.onchange=()=>{save.disabled=!select.value;error.hidden=true;};
    } catch(e) {
      error.textContent=e.message||String(e);error.hidden=false;
    }
  }
  async savePlacement() {
    const select=this.$("#dashboardSelect"), button=this.$("#savePlacement");
    const error=this.$("#placementError");
    const dashboard=this.dashboards?.find(d=>d.url_path===select.value);
    if(button.disabled||!dashboard) return;
    button.disabled=true; select.disabled=true; error.hidden=true;
    this.$("#cancelPlacement").disabled=true;
    try {
      // Fetch just before saving; never rely on an old cached dashboard.
      const latest=await this._hass.callWS({type:"lovelace/config",url_path:dashboard.url_path,force:true});
      const result=addWallpaperView(latest);
      if(result.added) await this._hass.callWS({type:"lovelace/config/save",url_path:dashboard.url_path,config:result.config});
      let message=result.added?"PowerBackdrop tab added to "+(dashboard.title||dashboard.url_path)+".":"PowerBackdrop is already installed in "+(dashboard.title||dashboard.url_path)+".";
      let failed=false;
      if(this.$("#hideAfterPlacement").checked) {
        try {
          await this.change("sidebar_visibility",{hidden:true});
          this.model.sidebar_hidden=true;
          message+=" Standalone sidebar entry hidden.";
        } catch(e) {
          failed=true;
          message+=" The tab exists, but hiding the sidebar entry failed: "+(e.message||String(e));
        }
      }
      this.$("#placement").close();
      this.notice(message,failed);
      this.updateButtons();
      const link=el("a","Open the new tab");
      link.href="/"+encodeURIComponent(dashboard.url_path)+"/"+VIEW_PATH;
      this.$("#status").append(" ",link);
    }catch(e){
      error.textContent=e.message||String(e);error.hidden=false;
    }finally{
      button.disabled=!select.value;select.disabled=false;this.$("#cancelPlacement").disabled=false;
    }
  }

  async upload(files) {
    if(!files.length) return;
    await this.run(async()=>{
      const errors=[]; let done=0;
      for(let index=0;index<files.length;index++) {
        const file=files[index]; this.notice("Uploading "+(index+1)+" / "+files.length+": "+file.name);
        try {
          const video=VIDEO_EXT.test(file.name);
          if(file.size>(video?256:32)*1024*1024) throw new Error(video?"Exceeds 256 MiB":"Exceeds 32 MiB");
          await this.api("/upload?"+new URLSearchParams({name:file.name}),{method:"POST",headers:{"Content-Type":"application/octet-stream"},body:file});
          done++; this.selected=file.name;
        } catch(e){ errors.push(file.name+": "+e.message); }
      }
      this.page=0; this.$("#search").value="";
      this.notice(done+" of "+files.length+(files.some(f=>VIDEO_EXT.test(f.name))?" wallpapers uploaded.":" images uploaded.")+(errors.length?"\n"+errors.join("\n"):""),errors.length>0);
    });
  }
  removeImage(name) {
    if(this.deleteProtection(name)) { this.notice(this.deleteProtection(name),true); return; }
    if(!confirm("Permanently delete “"+name+"” and its optimized renditions from the shared Home Assistant library?")) return;
    this.run(async()=>{ await this.change("delete",{name}); this.selected=null; this.notice("Wallpaper deleted."); });
  }
  reportDevices(result, prefix) {
    const failed=result.devices.filter(d=>d.refresh==="failed"||d.refresh==="unavailable");
    const requested=result.devices.filter(d=>d.refresh==="requested");
    this.notice(prefix+(requested.length?" "+requested.length+" refresh request"+(requested.length===1?"":"s")+" sent.":"")+
      (failed.length?" Refresh unavailable or failed: "+failed.map(d=>d.title).join(", ")+".":""),failed.length>0);
  }
  transcode() {
    if(!this.needsTranscode()||this.$("#transcode").disabled)return;
    const wallpaper=this.selected,device_ids=[...this.targets],qualities=this.selectedQualities();
    this.run(async()=>{
      const {preparation}=await this.change("transcode",{wallpaper,device_ids,qualities});
      this.model.preparations=[preparation,...(this.model.preparations||[]).filter(b=>b.id!==preparation.id)];
      this.notice(preparation.status==="ready"?"All renditions are already prepared. Apply when ready.":"Encoding queued. TVs retain their current wallpapers and quality until you apply.");
    });
  }
  apply() {
    if(this.$("#apply").disabled)return;
    const wallpaper=this.selected,device_ids=[...this.targets],qualities=this.selectedQualities();
    const preparation_id=this.matchingPreparation()?.id;
    this.run(async()=>{
      const result=await this.change("apply",{wallpaper,device_ids,qualities,preparation_id,refresh:this.$("#instant").checked,launcher:this.$("#launcher").value});
      for(const id of device_ids)this.qualityDraft.delete(id);
      this.reportDevices(result,"Wallpaper and quality saved for "+result.devices.length+" TV"+(result.devices.length===1?"":"s")+".");
    });
  }
  refresh() {
    this.run(async()=>{ const result=await this.change("refresh",{device_ids:[...this.targets],launcher:this.$("#launcher").value}); this.reportDevices(result,"Refresh processed."); });
  }

  renderRules() {
    const list=this.$("#rules"); list.replaceChildren(); this.renderedRules=true;
    if(!this.model.schedules.length) list.append(el("div","No schedules yet. Create one to rotate wallpapers or apply seasonal backgrounds automatically.","empty"));
    for(const rule of this.model.schedules) {
      const card=el("article",undefined,"rule");
      card.append(el("h3",rule.title),el("div", (rule.enabled?"Enabled":"Paused")+" · "+(rule.mode==="daily"?"Daily at "+rule.time:"Every "+rule.minutes+" min"),"row-text"));
      card.append(el("div",rule.device_ids.map(id=>this.model.devices.find(d=>d.id===id)?.title||id).join(", "),"row-text"));
      card.append(el("div",rule.images.length+" wallpaper"+(rule.images.length===1?"":"s")+(rule.season_start?" · "+rule.season_start+" to "+rule.season_end:""),"row-text"));
      card.append(el("div","Last run: "+stamp(rule.last_run),"row-text"));
      if(rule.last_error) card.append(el("div",rule.last_error,"row-text warning"));
      const buttons=el("div",undefined,"toolbar");
      const edit=el("button","Edit"), remove=el("button","Delete","danger");
      edit.onclick=()=>this.editRule(rule);
      remove.onclick=()=>{if(confirm("Delete schedule “"+rule.title+"”?")) this.run(async()=>{await this.change("schedule_delete",{id:rule.id});this.notice("Schedule deleted.");});};
      buttons.append(edit,remove); card.append(buttons); list.append(card);
    }
  }
  editRule(rule=null) {
    if(this.busy) return;
    this.editId=rule?.id||null;
    this.$("#editorTitle").textContent=rule?"Edit schedule":"New schedule";
    this.$("#ruleTitle").value=rule?.title||"";
    this.$("#ruleMode").value=rule?.mode||"daily"; this.ruleMode();
    this.$("#ruleTime").value=rule?.time||"08:00"; this.$("#ruleMinutes").value=rule?.minutes||60;
    this.$("#seasonStart").value=rule?.season_start||""; this.$("#seasonEnd").value=rule?.season_end||"";
    this.$("#ruleEnabled").checked=rule?.enabled??true; this.$("#ruleInstant").checked=rule?.refresh??true;
    this.$("#ruleLauncher").value=rule?.launcher||"powerlauncher";
    const list=this.$("#ruleDevices"); list.replaceChildren();
    for(const d of this.model.devices) {
      const label=el("label"), input=el("input"); input.type="checkbox"; input.value=d.id;
      input.checked=rule?rule.device_ids.includes(d.id):this.targets.has(d.id); label.append(input,el("span",d.title));list.append(label);
    }
    this.playlist=rule?[...rule.images]:this.selected?[this.selected]:[];
    this.renderPlaylist();
    this.$("#ruleError").hidden=true;
    this.$("#editor").showModal();
  }
  ruleMode() {
    const daily=this.$("#ruleMode").value==="daily";
    this.$("#dailyField").hidden=!daily; this.$("#intervalField").hidden=daily;
  }
  renderPlaylist() {
    const chooser=this.$("#addImage"); chooser.replaceChildren();
    for(const i of this.model.images.filter(i=>!this.playlist.includes(i.name))) {
      const option=el("option",i.name); option.value=i.name; chooser.append(option);
    }
    this.$("#playlistAdd").disabled=!chooser.options.length;
    const list=this.$("#playlist"); list.replaceChildren();
    for(const [index,name] of this.playlist.entries()) {
      const row=el("div",undefined,"playlist-row"),title=el("span",name);
      const up=el("button","↑"),down=el("button","↓"),remove=el("button","Remove");
      for(const b of [up,down,remove]) b.type="button";
      up.setAttribute("aria-label","Move "+name+" up"); down.setAttribute("aria-label","Move "+name+" down");
      up.disabled=index===0; down.disabled=index===this.playlist.length-1;
      up.onclick=()=>{[this.playlist[index-1],this.playlist[index]]=[this.playlist[index],this.playlist[index-1]];this.renderPlaylist();};
      down.onclick=()=>{[this.playlist[index+1],this.playlist[index]]=[this.playlist[index],this.playlist[index+1]];this.renderPlaylist();};
      remove.onclick=()=>{this.playlist.splice(index,1);this.renderPlaylist();};
      row.append(title,up,down,remove);list.append(row);
    }
  }
  async saveRule() {
    const button=this.$("#saveRule"); if(button.disabled)return; button.disabled=true;
    const err=this.$("#ruleError"); err.hidden=true;
    try {
      const devices=[...this.$("#ruleDevices").querySelectorAll("input:checked")].map(i=>i.value);
      await this.change("schedule_save",{id:this.editId,title:this.$("#ruleTitle").value,
        mode:this.$("#ruleMode").value,time:this.$("#ruleTime").value,minutes:Number(this.$("#ruleMinutes").value),
        season_start:this.$("#seasonStart").value,season_end:this.$("#seasonEnd").value,device_ids:devices,images:this.playlist,
        launcher:this.$("#ruleLauncher").value,enabled:this.$("#ruleEnabled").checked,refresh:this.$("#ruleInstant").checked});
      this.$("#editor").close();this.notice("Schedule saved."); await this.reload();
    }catch(e){err.textContent=e.message;err.hidden=false;}
    finally{button.disabled=false;}
  }
}

if (!customElements.get("powerbackdrop-panel")) customElements.define("powerbackdrop-panel", PowerBackdropPanel);

// Reuse the exact same manager inside a Lovelace card. The dashboard owns the
// outer layout and navigation, so the manager does not create a second scroll
// container or another Home Assistant menu button.
class PowerBackdropCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode:"open"});
    const style=el("style",":host{display:block;min-width:0} powerbackdrop-panel{display:block} .denied{padding:20px;color:var(--secondary-text-color)}");
    this.content=el("div");
    this.shadowRoot.append(style,this.content);
  }
  setConfig(config) {
    if (!config || typeof config !== "object") throw new Error("Invalid PowerBackdrop card configuration");
    this.config=config;
    this.renderCard();
  }
  set hass(value) {
    this._hass=value;
    this.renderCard();
  }
  renderCard() {
    if (!this.config) return;
    if (this._hass?.user && !this._hass.user.is_admin) {
      if (this.manager) { this.manager.remove(); this.manager=null; }
      if (!this.content.firstChild) this.content.append(el("div","PowerBackdrop management requires a Home Assistant administrator.","denied"));
      return;
    }
    if (!this.manager) {
      this.content.replaceChildren();
      this.manager=document.createElement("powerbackdrop-panel");
      this.manager.setAttribute("embedded","");
      this.content.append(this.manager);
    }
    if (this._hass) this.manager.hass=this._hass;
  }
  getCardSize() { return 12; }
  getGridOptions() { return {columns:12,rows:"auto",min_columns:6}; }
  static getStubConfig() { return {type:CARD_TYPE}; }
}

if (!customElements.get("powerbackdrop-card")) customElements.define("powerbackdrop-card",PowerBackdropCard);
window.customCards=window.customCards||[];
if (!window.customCards.some(card=>card.type==="powerbackdrop-card")) {
  window.customCards.push({type:"powerbackdrop-card",name:"PowerBackdrop",description:"Manage the shared wallpaper library, TV assignments and schedules.",preview:false,documentationURL:"https://github.com/The-Power-0/PowerBackdrop"});
}

