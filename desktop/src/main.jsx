import React,{useState,useEffect,useRef} from "react"
import {createRoot} from "react-dom/client"
import {invoke} from "@tauri-apps/api/core"
import {listen} from "@tauri-apps/api/event"
import logo from "../logo.svg"
import "./style.css"

function Panel(){
 const [mode,M]=useState("dry-run"),[app,A]=useState("notepad"),[task,T]=useState("")
 const [busy,B]=useState(false),[status,S]=useState("Ready"),[steps,P]=useState([]),[history,H]=useState([])
 const mic=useRef(null),[speaking,V]=useState(false)
 const demo=mode==="demo"
 const refresh=()=>invoke("history").then(H).catch(()=>S("Activity storage unavailable"))
 useEffect(()=>{
   refresh()
   const listenTask=listen("progress",e=>P(p=>[...p.slice(-9),e.payload]))
   return ()=>{listenTask.then(off=>off());mic.current?.abort()}
 },[])
 function dictate(){
   if(speaking){mic.current?.abort();V(false);return}
   const Speech=window.SpeechRecognition||window.webkitSpeechRecognition
   if(!Speech){S("Use Windows dictation with Win + H in the task field.");return}
   const m=new Speech()
   if(!("processLocally" in m)){S("Local speech unavailable. Use Win + H in the task field.");return}
   mic.current=m;m.processLocally=true;m.lang="en-US"
   m.onresult=e=>T(e.results[0][0].transcript)
   m.onend=()=>V(false)
   m.onerror=()=>S("Speech unavailable. Use Win + H or type.")
   try{m.start();V(true)}catch{S("Microphone unavailable")}
 }
 async function run(){
   if(busy)return
   B(true);S("Waiting for Freefall…");P([])
   try{S(await invoke("run",{mode,target:app,task:demo?"":task.trim()}))}
   catch(e){S(String(e))}
   finally{B(false);refresh()}
 }
 return <main className="max-w-xl mx-auto p-6">
 <header className="flex items-center gap-3 mb-6"><img width="38" src={logo}/><h1 className="text-2xl font-semibold tracking-tight">Freefall</h1><span className="ml-auto text-xs">{busy?"In session":"Windows"}</span></header>
 <fieldset disabled={busy||speaking} className="flex gap-1 bg-[#e8ede9] p-1 rounded-xl mb-5">
 {Object.entries({"dry-run":"Preview",guide:"Guide",demo:"Local demo"}).map(([k,v])=><button key={k} aria-pressed={mode===k} className="flex-1" onClick={()=>{M(k);P([]);S("Ready")}}>{v}</button>)}</fieldset>
 {demo?<section><h2>Notepad typing test</h2><p>Close Notepad first. Review the Windows prompt to open an empty editor and type the following line.</p><blockquote className="my-4 font-medium">Hello, I am Freefall, your Windows AI assistant.</blockquote><p>No model, screen upload or file save.</p></section>:<>
 <label>Share one open app<select value={app} disabled={busy} onChange={e=>A(e.target.value)}><option value="notepad">Notepad</option><option value="calculatorapp">Calculator</option></select></label>
 <label>Task<textarea value={task} disabled={busy} maxLength={1000} onChange={e=>T(e.target.value.replace(/[\r\n]/g," "))} placeholder="Show me how to turn on word wrap" /></label>
 <button disabled={busy} className="underline" onClick={dictate}>{speaking?"Cancel dictation":"Dictate locally"}</button>
 <p>Review the provider before sharing app content. This mode cannot click or type.</p></>}
 <button className="primary w-full my-4" disabled={speaking||(!busy&&!demo&&!task.trim())} onClick={()=>busy?invoke("stop").catch(e=>S(String(e))):run()}>{busy?"Stop session":demo?"Review Notepad test":mode==="guide"?"Request guidance":"Preview task"}</button>
 <section aria-live="polite"><h2>{status}</h2>{steps.map((x,i)=><p key={i}>{x}</p>)}{busy&&<p>Press Esc twice to interrupt.</p>}</section>
 <details className="mt-4"><summary>Permissions and activity</summary><p>General Drive is off. Only the local demo can type. History stores mode, result and time for up to 50 sessions.</p>{history.map((h,i)=><p key={i}>{h}</p>)}</details>
 </main>
}
createRoot(document.getElementById("root")).render(<Panel/>)
