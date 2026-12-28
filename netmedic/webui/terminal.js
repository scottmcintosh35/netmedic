import {api, button, can, copy, errorLine, h, linkButton, say, state} from "/api.js";
import {attachGuided} from "/tickets.js";

const tools = {ping: "Ping", route: "Route", web: "HTTPS port", storage: "Free space"};
const action = (label, fn, primary=false) => button(label, null, fn, primary ? {class:"primary"} : {});
const text = (tag, value) => h(tag, null, value);

export async function terminalPage(main, id, query) {
  const device = Number(id || 0), ask = (action, extra={}) => api("/api/terminal", {body:{action, device, ...extra}, patience:15000});
  if (!state.me.settings.terminal) {
    main.append(text("h1","Live Terminal is off"), text("p","An administrator can enable it in Settings → Server → Diagnostics."));
    return;
  }
  const d = device ? await api("/api/device/" + device) : null, x = d?.device;
  const info = await ask("info");
  if (!main.isConnected) return;
  const error = errorLine(), tabs = h("div",{class:"row"}), panes = h("div"), notes = h("textarea",{rows:6,maxLength:2000,placeholder:"Record observations and next steps", "aria-label":"Troubleshooting notes"});
  const workspace = h("div",{class:"termwork"}), sessions = new Set();
  const title = x?.name || "NetMedic server";
  const fail = e => { error.textContent = e.message; };
  const save = async () => {
    try { await api("/api/device/"+device+"/notes",{body:{text:notes.value}}); notes.value=""; say("Device note saved"); }
    catch(e){ fail(e); }
  };
  const sidebar = h("aside",{class:"panel stack"},text("h2",title),
    x ? h("dl",{class:"kv"},[["IP",x.ip || x.address],["MAC",x.mac],["Status",x.status_text],...d.rows.map(r=>[r.label,r.value])].map(([k,v])=>[text("dt",k),text("dd",v || "—")])) : text("p","Run a local check here. Open a known device to test its connection or access an approved SSH profile."),
    can("devices") && linkButton(x ? "Device details":"Choose a device","server",x ? "#/devices/"+device : "#/devices"),
    x && text("h2","Troubleshooting notes"),x && notes,x && action("Save device note",save));
  const full = action("Full screen",async()=>{
    try { if(document.fullscreenElement) await document.exitFullscreen(); else await workspace.requestFullscreen(); }
    catch(e){ fail(e); }
  });
  workspace.onfullscreenchange = () => { full.textContent = document.fullscreenElement ? "Exit full screen" : "Full screen"; };
  workspace.append(sidebar,h("section",{class:"panel stack termmain"},h("div",{class:"row spread"},tabs,full),error,panes));
  main.append(h("div",{class:"pagehead"},text("h1","Live Terminal")),workspace);
  let active;
  function show(tab) {
    active=tab;
    for(const t of sessions){t.pane.hidden=t!==tab; t.toggle.setAttribute("aria-pressed",String(t===tab));}
    tab.out.focus();
  }
  function add(label) {
    const out=h("pre",{class:"termout",tabIndex:0,"aria-label":label+" output"}), controls=h("div",{class:"row"}), status=h("span",{class:"dim",role:"status"}), pane=h("div",{class:"stack"},controls,status,out);
    const tab={out,pane,controls,status,toggle:action(label,()=>show(tab)),stop:()=>{}};
    sessions.add(tab); tabs.append(tab.toggle); panes.append(pane); show(tab);
    return tab;
  }
  const guided=add("Guided");
  let generation=0, last="ping", busy=false;
  const line=(msg,level="")=>{
    const out=guided.out;
    out.append(h("span",{class:"term-"+level},new Date().toLocaleTimeString()+"  "+msg+"\n"));
    while(out.childNodes.length>400) out.firstChild.remove();
    out.scrollTop=out.scrollHeight;
  };
  const stop=action("Stop",()=>guided.stop()), restart=action("Restart",()=>run(last));
  stop.disabled=true;
  guided.stop=()=>{generation++; if(busy) line("Stopped.","warn"); busy=false; stop.disabled=true; guided.status.textContent="Stopped";};
  async function run(tool){
    if(busy) guided.stop();
    const token=++generation;
    busy=true; last=tool; stop.disabled=false; error.textContent="";
    line("› "+tools[tool]+" · "+title,"cmd");
    const total=tool==="ping"?12:1;
    let replies=0;
    try {
      for(let i=1;i<=total && token===generation;i++){
        guided.status.textContent=tools[tool]+" · "+i+" / "+total;
        const r=await ask("guided",{tool});
        if(token!==generation) return;
        line(r.text,r.level);
        if(r.level==="error") return;
        if(r.text.startsWith("Reply")) replies++;
        if(i<total) await new Promise(resolve=>setTimeout(resolve,850));
      }
      if(token===generation && total>1) line(replies+" of "+total+" replies. "+(replies===total?"All checks answered.":"Check the route and ICMP policy before assuming an outage."),replies===total?"ok":"warn");
    }catch(e){if(token===generation) line(e.message,"error");}
    finally{if(token===generation){busy=false;stop.disabled=true;guided.status.textContent="Finished";}}
  }
  const download=()=>{
    const href=URL.createObjectURL(new Blob([guided.out.textContent],{type:"text/plain"}));
    h("a",{href,download:"netmedic-guided.txt"}).click();setTimeout(()=>URL.revokeObjectURL(href),2000);
  };
  guided.controls.append(...(x?["ping","route","web"]:["ping","storage"]).map(k=>action(tools[k],()=>run(k),k==="ping")),stop,restart);
  const results=h("div",{class:"row"},action("Copy",e=>copy(guided.out.textContent,e.currentTarget)),action("Download",download),action("Clear",()=>guided.out.replaceChildren()),
    d?.may.ticket && action("Attach to Zoho draft",()=>{if(guided.out.textContent) attachGuided(device,guided.out.textContent);}));
  guided.pane.append(results);
  guided.status.textContent="Ready · Read-only checks";
  let closed=false, serial=0;
  async function open(profile){
    error.textContent="";
    try {
      const {session}=await ask("open",{profile});
      const finish=()=>ask("close",{session}).catch(()=>{});
      if(closed){finish();return;}
      const t=add(profile+" · "+(++serial)), decoder=new TextDecoder();
      let ended=false, queue="", buffer="";
      t.stop=()=>{if(!ended) finish();ended=true;queue="";};
      t.controls.append(action("Close session",()=>{t.stop();sessions.delete(t);t.toggle.remove();t.pane.remove();show(guided);}));
      t.status.textContent="SSH · Click the console to type. ↑/↓ shell history · Ctrl+C interrupt · 10 min idle limit";
      const keys={Enter:"\r",Backspace:"\x7f",Tab:"\t",Escape:"\x1b",ArrowUp:"\x1b[A",ArrowDown:"\x1b[B",ArrowLeft:"\x1b[D",ArrowRight:"\x1b[C"};
      t.out.onkeydown=e=>{
         e.stopPropagation(); if(ended||e.metaKey||e.altKey||e.isComposing)return;
        const v=e.ctrlKey && /^[a-z]$/i.test(e.key)?String.fromCharCode(e.key.toUpperCase().charCodeAt(0)-64):keys[e.key] || (e.key.length===1?e.key:"");
        if(v){e.preventDefault();if(queue.length<4000)queue+=v;}
      };
      while(!ended){
        const input=queue;queue="";
        const r=await ask("io",{session,input}).catch(e=>{t.stop();t.status.textContent="Session disconnected";throw e;});
        if(ended)break;
        if(r.output){
          const data=decoder.decode(Uint8Array.from(atob(r.output),c=>c.charCodeAt(0)),{stream:true});
          buffer=(buffer+data).slice(-64000);
          t.out.textContent=buffer.replace(/\x1b\[[0-?]*[ -/]*[@-~]/g,"").replace(/[^\n\r]\x08/g,"").replace(/[\x00-\x08\x0b-\x1f]/g,"");
          t.out.scrollTop=t.out.scrollHeight;
        }
        if(r.done){ended=true;t.status.textContent="Session ended";break;}
        await new Promise(resolve=>setTimeout(resolve,active===t?120:900));
      }
    }catch(e){fail(e);}
  }
  if(x && can("accounts")){
    const row=h("div",{class:"row"},text("b","Advanced SSH"));
    if(!info.secure)row.append("HTTPS required for SSH.");
    else if(!info.profiles.length)row.append("No authorized profile for this device.");
    else for(const p of info.profiles)row.append(action("Connect · "+p,()=>open(p)));
    workspace.lastChild.append(row);
  }
  state.leave=()=>{closed=true; for(const t of sessions)t.stop();};
  if(query.has("ping"))run("ping");
}
