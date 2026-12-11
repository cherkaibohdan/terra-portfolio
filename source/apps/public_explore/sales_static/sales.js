"use strict";
const $ = id => document.getElementById(id);
const state = {user:null, csrf:"", config:null, deals:[], selected:null, busy:false, register:false};
const drafts = new Map(), paymentKeys = new Map(), supportKeys = new Map();
let inquiryKey = crypto.randomUUID();
const money = cents => new Intl.NumberFormat("en-US",{style:"currency",currency:"USD"}).format(cents/100);
const when = seconds => seconds ? new Date(seconds*1000).toLocaleString() : "";
function el(tag,text,cls){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;}
function message(text){$("status").textContent=text;}
async function api(path,method="GET",payload){
 const options={method,credentials:"same-origin",headers:{}};
 if(method!=="GET")options.headers["X-CSRF-Token"]=state.csrf;
 if(payload!==undefined){options.headers["Content-Type"]="application/json";options.body=JSON.stringify(payload);}
 let response,data;
 try{response=await fetch("/api"+path,options);data=await response.json();}
 catch{throw Error("The server could not be reached. Your input is kept here; try again.");}
 if(!response.ok){
  if(response.status===401 && path!=="/login"){
   state.user=null;state.csrf="";state.deals=[];renderAccount();renderList();
  }
  throw Object.assign(Error(typeof data.detail==="string"?data.detail:"Request failed. Try refreshing."),{status:response.status});
 }
 return data;
}
async function run(action){
 if(state.busy)return;
 state.busy=true;document.querySelector("main").setAttribute("aria-busy","true");
 const buttons=[...document.querySelectorAll("button")];for(const b of buttons)b.disabled=true;
 message("");
 try{await action();}catch(error){message(error.message);}
 finally{state.busy=false;document.querySelector("main").removeAttribute("aria-busy");for(const b of buttons)if(b.isConnected)b.disabled=false;}
}
function button(text,fn,cls){const b=el("button",text,cls);b.type="button";b.onclick=()=>run(fn);return b;}
function input(label,tag,value,key,options={}){
 const wrapper=el("label",label),field=el(tag);Object.assign(field,options);
 field.value=drafts.has(key)?drafts.get(key):value;
 field.addEventListener("input",()=>drafts.set(key,field.value));wrapper.append(field);return [wrapper,field];
}
function key(d,suffix){return state.user.id+":"+d.id+":"+suffix;}
function cents(value){
 if(!/^\d+(\.\d{1,2})?$/.test(value))throw Error("Enter the test price in dollars, with at most two decimal places.");
 const [whole,part=""]=value.split(".");return Number(whole)*100+Number(part.padEnd(2,"0"));
}
function renderAccount(){
 const u=state.user,c=state.config;
 $("who").textContent=u?u.name:(c?.demo?"Choose an exercise role":"Not signed in");
 $("logout").hidden=!u;$("campaign-link").hidden=u?.role!=="admin";
 $("signin").hidden=!!u||!!c?.demo;$("demo-roles").hidden=!c?.demo;
 $("demo-banner").hidden=!c?.demo;$("workspace").hidden=!u;
 if(c?.demo && ["demo-operator","demo-customer","demo-other"].includes(u?.id))$("role").value=u.id;
 $("offer-label").hidden=!c?.demo;$("new-request").hidden=u?.role==="admin";
 $("page-title").textContent=u?.role==="admin"?"Requests":"Set up your notebook";
 $("intro").textContent=u?.role==="admin"?"Read the request, prepare a plan and help the customer finish setup.":"Ask for help with places, private notes and files in the free beta.";
 if(!u)$("request-detail").replaceChildren(el("p","Sign in to see your requests.","hint"));
}
async function refresh(){
 const prior=state.user?.id,s=await api("/session");state.user=s.user;state.csrf=s.csrf||"";
 if(prior && prior!==s.user?.id){$("use-case").value="";inquiryKey=crypto.randomUUID();$("intake-panel").hidden=true;}
 renderAccount();
 if(!s.user){state.deals=[];renderList();return;}
 const result=await api("/sales/deals");state.deals=result.deals;
 if(!state.deals.some(d=>d.id===state.selected))state.selected=state.deals[0]?.id||null;
 renderList();
 $("intake-panel").hidden=s.user.role==="admin"||state.deals.length>0;
}
function label(d){
 const labels={inquiry:"New request",proposed:"Plan ready",accepted:"Accepted",paid_test:"Test checkout complete",onboarding:"Setup in progress",fulfilled:"Complete",cancelled:"Cancelled"};
 if(d.state==="fulfilled" && !d.fulfillment?.verified)return "Recorded complete · unverified";
 return labels[d.state]||d.state;
}
function renderList(){
 const list=$("request-list");list.replaceChildren();
 $("record-count").textContent=state.deals.length+" request"+(state.deals.length===1?"":"s");
 $("empty").textContent=state.user?(state.deals.length?"":"No requests yet."):"";
 for(const d of state.deals){
  const b=button("",async()=>{state.selected=d.id;renderList();},"request-item");
  b.setAttribute("aria-current",String(d.id===state.selected));
  b.append(el("strong",d.customer?.name||d.inquiry.slice(0,75)||"Notebook setup"),el("small",label(d)),el("small",when(d.created)));
  list.append(b);
 }
 const d=state.deals.find(d=>d.id===state.selected);
 if(d)renderDetail(d);else $("request-detail").replaceChildren(el("p",state.user?.role==="admin"?"New customer requests will appear here.":"Start a request to get help setting up your notebook.","hint"));
}
async function act(d,action,fields={}){
 const result=await api("/sales/deals/"+d.id+"/"+action,"POST",{version:d.version,proposal_revision:d.proposal_revision,...fields});
 await refresh();return result;
}
function renderDetail(d){
 const box=$("request-detail");box.replaceChildren();
 const heading=el("div",undefined,"request-heading");heading.append(el("h2",d.customer?.name||"Your request"),el("span",label(d),"state"));box.append(heading);
 box.append(el("p",d.inquiry));
 if(d.customer)box.append(el("p",d.customer.email,"hint"));
 box.append(el("p",(d.test?"Exercise record · ":"")+"Request "+d.id.slice(0,8),"record-label"));
 if(d.scope){
  box.append(el("p",d.scope,"scope"));
  const meta=el("div",undefined,"plan-meta");meta.append(el("p",d.offer==="free_beta"?"Free beta setup":money(d.cents)+" · Test", "price"));
  if(["proposed","accepted"].includes(d.state))meta.append(el("p",(d.proposal_expired?"Expired ":"Valid until ")+when(d.expires),"hint"));
  box.append(meta);
 }
 const operator=state.user.role==="admin";
 box.append(el("p",d.next,"hint"));
 if(operator)renderOperator(d,box);else renderCustomer(d,box);
 renderTickets(d,box,operator);
 const history=el("details");history.append(el("summary","Activity history"));const events=el("ol",undefined,"history");
 for(const e of d.history){const li=el("li");li.append(el("strong",e.action+(e.private?" · operator only":"")),el("time",when(e.created)),el("p",e.detail));events.append(li);}history.append(events);box.append(history);
}
function renderOperator(d,box){
 if(["inquiry","proposed"].includes(d.state)||(d.state==="accepted"&&d.proposal_expired)){
  const f=el("form",undefined,"operator-form");f.append(el("h3",d.proposal_revision?"Revise plan":"Prepare a plan"));
  const sk=key(d,"scope"),pk=key(d,"price");
  const [sl,scope]=input("Scope","textarea",d.scope||"Set up a private notebook for public places using Terra’s existing notes and files.",sk,{required:true,maxLength:1500,rows:3});f.append(sl);
  let price=null;
  if(d.offer!=="free_beta"){
   const [pl,p]=input("Test price (USD)","input",((d.cents??1900)/100).toFixed(2),pk,{required:true,inputMode:"decimal"});price=p;f.append(pl);
  }else f.append(el("p","Free beta · No payment","hint"));
  const submit=el("button",d.proposal_revision?"Issue revised plan":"Issue plan","primary");f.append(submit);
  f.onsubmit=e=>{e.preventDefault();run(async()=>{await act(d,"propose",{scope:scope.value,cents:price?cents(price.value):0});drafts.delete(sk);drafts.delete(pk);message("Plan saved for the customer to review.");});};box.append(f);
 }
 const f=el("form",undefined,"operator-form"),dk=key(d,"follow-up");f.append(el("h3","Follow-up draft"));
 const [l,note]=input("Message draft · not sent","textarea","",dk,{required:true,maxLength:1500,rows:2});f.append(l,el("button","Save draft"));
 f.onsubmit=e=>{e.preventDefault();run(async()=>{await act(d,"follow-up",{note:note.value});drafts.delete(dk);renderList();message("Draft saved. Nothing was sent.");});};box.append(f);
}
function renderCustomer(d,box){
 const actions=el("div",undefined,"actions");box.append(actions);
 if(d.state==="proposed"&&!d.proposal_expired)actions.append(button("Accept plan",()=>act(d,"accept"),"primary"));
 if(d.state==="accepted"&&!d.proposal_expired&&d.offer==="class_test"){
  for(const outcome of ["declined","success"]){
   const mk=key(d,"payment:"+d.proposal_revision+":"+outcome);
   actions.append(button(outcome==="declined"?"Test decline":"Test success",async()=>{
    if(!paymentKeys.has(mk))paymentKeys.set(mk,crypto.randomUUID());
    const r=await act(d,"payment",{request_key:paymentKeys.get(mk),outcome,cents:d.cents});paymentKeys.delete(mk);
    message(r.outcome==="declined"?"Test payment declined. Use Test success for a new attempt.":"Test checkout complete. No money was charged.");
   },outcome==="success"?"primary":""));
  }
 }
 if(d.state==="paid_test"||(d.state==="accepted"&&d.offer==="free_beta"&&!d.proposal_expired))actions.append(button("Start setup",()=>act(d,"onboard"),"primary"));
 if(d.state==="onboarding"){
  const instructions=el("ol");instructions.append(el("li","Open a public visitor site on the map."),el("li","Add a new place note with sharing switched off."),el("li","Return here and finish setup."));box.append(instructions);
  const map=el("a","Open map","button");map.href="/";map.target="_blank";map.rel="noopener";box.append(map,button("Finish setup",()=>act(d,"fulfill"),"primary"));
 }
 if(d.fulfillment?.verified)box.append(el("p","Setup completed. Your note remains private."));
 if(d.state==="fulfilled"&&!d.fulfillment?.verified)box.append(el("p","This older record says setup was completed, but it has no verification receipt.","hint"));
 if(["inquiry","proposed","accepted"].includes(d.state)||(d.state==="onboarding"&&d.offer==="free_beta"))actions.append(button("Cancel request",()=>act(d,"cancel")));
 const f=el("form",undefined,"support-form"),dk=key(d,"support");f.append(el("h3","Need help?"));
 const [l,msg]=input("Support request","textarea","",dk,{required:true,maxLength:2000,rows:2});f.append(l,el("button","Ask for help"));
 f.onsubmit=e=>{e.preventDefault();run(async()=>{
  const saved=supportKeys.get(dk);if(!saved||saved.message!==msg.value)supportKeys.set(dk,{message:msg.value,key:crypto.randomUUID()});
  await act(d,"support",{message:msg.value,request_key:supportKeys.get(dk).key});supportKeys.delete(dk);drafts.delete(dk);renderList();message("Support request saved. The reply will appear here.");
 });};box.append(f);
}
function renderTickets(d,box,operator){
 if(!d.tickets.length)return;
 box.append(el("h3","Support"));
 for(const t of d.tickets){
  const ticket=el("div",undefined,"ticket");ticket.append(el("strong",t.state==="open"?"Open request":"Resolved"),el("p",t.message));
  if(t.reply)ticket.append(el("p",t.reply));
  if(operator&&t.state==="open"){
   const f=el("form"),dk=key(d,"reply:"+t.id),[l,reply]=input("Reply in Terra","textarea","",dk,{required:true,maxLength:2000,rows:2});f.append(l,el("button","Reply and resolve"));
   f.onsubmit=e=>{e.preventDefault();run(async()=>{await act(d,"resolve",{ticket_id:t.id,reply:reply.value});drafts.delete(dk);message("Reply saved in the customer’s request.");});};ticket.append(f);
  }box.append(ticket);
 }
}
$("refresh").onclick=()=>run(refresh);
$("new-request").onclick=()=>{$("intake-panel").hidden=false;$("use-case").focus();};
$("close-intake").onclick=()=>{$("intake-panel").hidden=true;};
$("use-case").addEventListener("input",()=>{inquiryKey=crypto.randomUUID();});
$("offer").addEventListener("change",()=>{inquiryKey=crypto.randomUUID();});
$("intake").onsubmit=e=>{e.preventDefault();run(async()=>{
 const d=await api("/sales/inquiries","POST",{use_case:$("use-case").value,offer:state.config.demo?$("offer").value:"free_beta",request_key:inquiryKey});
 state.selected=d.id;inquiryKey=crypto.randomUUID();$("use-case").value="";await refresh();message("Request saved. The operator can now prepare your plan.");
});};
$("switch-role").onclick=()=>run(async()=>{await api("/sales-demo/session","POST",{role:$("role").value});await refresh();message("Using the exercise "+($("role").value==="demo-operator"?"operator":"customer")+" account.");});
$("logout").onclick=()=>run(async()=>{await api("/logout","POST",{});await refresh();});
$("auth-toggle").onclick=()=>{
 state.register=!state.register;$("name-label").hidden=!state.register;$("auth-name").required=state.register;
 $("auth-submit").textContent=state.register?"Create account":"Sign in";$("auth-toggle").textContent=state.register?"Use an existing account":"Create an account";
 $("auth-password").autocomplete=state.register?"new-password":"current-password";
};
$("auth-form").onsubmit=e=>{e.preventDefault();run(async()=>{
 await api(state.register?"/register":"/login","POST",{name:$("auth-name").value,email:$("auth-email").value,password:$("auth-password").value});
 $("auth-password").value="";await refresh();
});};
run(async()=>{
 try{state.config=await api("/sales/config");}catch(error){if(error.status===404)throw Error("The sales preview is not enabled on this deployment.");throw error;}
 $("offer").value=state.config.default_offer;await refresh();
});
