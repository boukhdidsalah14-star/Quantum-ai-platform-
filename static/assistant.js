(()=> {
const $=id=>document.getElementById(id);
const box=$("assistant-messages"),form=$("assistant-form"),input=$("assistant-input"),send=$("assistant-send");
if(!box||!form||!input||!send)return;
let history=[],busy=false,recognition=null,voiceOutput=false;
const addMessage=(role,content)=>{
 const item=document.createElement("div");item.className="assistant-message "+(role==="user"?"assistant-user":"assistant-reply");
 if(role!=="user"){const label=document.createElement("b");label.textContent="QUANTUM CORE";item.appendChild(label);}
 const p=document.createElement("p");p.textContent=content;item.appendChild(p);box.appendChild(item);box.scrollTop=box.scrollHeight;return item;
};
const setStatus=async()=>{
 try{
  const r=await fetch("/api/assistant/status",{credentials:"same-origin",cache:"no-store"}),d=await r.json();
  const status=$("assistant-provider-status"),dot=$("assistant-online-dot");
  if(d.configured){status.textContent="AI READY · "+String(d.provider).toUpperCase()+" · "+d.model;dot.style.background="#00e99a";dot.style.boxShadow="0 0 10px #00e99a";}
  else{status.textContent="AI API KEY REQUIRED · OWNER CONFIGURATION";dot.style.background="#e2a23b";}
 }catch(_){$("assistant-provider-status").textContent="AI STATUS UNAVAILABLE";}
};
const submit=async message=>{
 const clean=String(message||"").trim();if(!clean||busy)return;
 busy=true;send.disabled=true;send.textContent="THINKING…";addMessage("user",clean);
 const pending=addMessage("assistant","Connecting to Quantum Core…");
 try{
  const r=await fetch("/api/assistant/chat",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json"},body:JSON.stringify({message:clean,history})});
  const data=await r.json().catch(()=>({}));
  if(!r.ok)throw new Error(data.detail||"Assistant request failed.");
  pending.querySelector("p").textContent=data.answer;
  if(voiceOutput&&"speechSynthesis" in window&&"SpeechSynthesisUtterance" in window){window.speechSynthesis.cancel();const utterance=new SpeechSynthesisUtterance(data.answer);utterance.lang=navigator.language||"en-US";window.speechSynthesis.speak(utterance);}
  history=(Array.isArray(data.history)?data.history:[]).map(item=>({role:item.role,content:item.content})).slice(-12);
 }catch(error){pending.querySelector("p").textContent=error.message||"The assistant is temporarily unavailable.";pending.classList.add("assistant-error");}
 finally{busy=false;send.disabled=false;send.textContent="SEND ↗";box.scrollTop=box.scrollHeight;setStatus();}
};
form.addEventListener("submit",event=>{event.preventDefault();const value=input.value;input.value="";submit(value);});
document.querySelectorAll("[data-assistant-prompt]").forEach(button=>button.addEventListener("click",()=>submit(button.dataset.assistantPrompt)));
const speakToggle=$("assistant-speak-toggle");
if(speakToggle){if(!("speechSynthesis" in window&&"SpeechSynthesisUtterance" in window)){speakToggle.disabled=true;speakToggle.title="Spoken responses are not supported in this browser";}else{speakToggle.addEventListener("click",()=>{voiceOutput=!voiceOutput;speakToggle.textContent=voiceOutput?"🔊 VOICE ON":"🔊 VOICE OFF";if(!voiceOutput)window.speechSynthesis.cancel();});}}
const voice=$("assistant-voice");
if(voice){
 const SpeechRecognition=window.SpeechRecognition||window.webkitSpeechRecognition;
 if(!SpeechRecognition){voice.disabled=true;voice.title="Voice input is not supported in this browser";}
 else{
  recognition=new SpeechRecognition();recognition.lang=navigator.language||"en-US";recognition.interimResults=false;recognition.maxAlternatives=1;
  recognition.onstart=()=>{voice.textContent="LISTENING…";};
  recognition.onend=()=>{voice.textContent="🎙 INPUT";};
  recognition.onerror=()=>{$("assistant-voice-note").textContent="Voice input was unavailable. You can type your question.";};
  recognition.onresult=event=>{input.value=event.results[0][0].transcript;input.focus();};
  voice.addEventListener("click",()=>{try{recognition.start();}catch(_){recognition.stop();}});
 }
}
const loadHistory=async()=>{
 try{
  const r=await fetch("/api/assistant/history",{credentials:"same-origin",cache:"no-store"});
  if(!r.ok)return;
  const data=await r.json();
  const messages=Array.isArray(data.messages)?data.messages:[];
  history=messages.slice(-12).map(item=>({role:item.role,content:item.content}));
  messages.forEach(item=>addMessage(item.role,item.content));
 }catch(_){/* Chat remains usable when history is temporarily unavailable. */}
};
setStatus();loadHistory();
})();