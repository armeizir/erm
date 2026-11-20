
/* BOD_EXECUTIVE_DASHBOARD_V3_JS */
(function(){
 const root=document.getElementById("bodExecutiveV3"); if(!root)return;
 const esc=v=>{const d=document.createElement("div");d.textContent=String(v??"");return d.innerHTML};
 const n=v=>String(v??"").replace(/\s+/g," ").trim().toLowerCase(), c=v=>String(v??"").replace(/\s+/g," ").trim();
 const num=v=>{if(v==null||String(v).trim()==="")return null;let s=String(v).replace(/%/g,"").replace(/\s/g,"").replace(/[^\d.,-]/g,"");if(s.includes(",")&&s.includes("."))s=s.lastIndexOf(",")>s.lastIndexOf(".")?s.replace(/\./g,"").replace(",","."):s.replace(/,/g,"");else if(s.includes(","))s=s.replace(",",".");let x=Number(s);return Number.isFinite(x)?x:null};
 const set=(id,v)=>{let e=document.getElementById(id);if(e)e.textContent=v??"–"};
 function stat(label){let e=[...document.querySelectorAll(".stat-label")].find(x=>n(x.textContent)===n(label));if(!e)return null;let card=e.closest(".stat-card")||e.parentElement;let v=card.querySelector(".stat-value")||card.querySelector("strong,b");return v?c(v.textContent):null}
 function tableByTitle(title){let h=[...document.querySelectorAll("h1,h2,h3,h4,strong,b")].filter(x=>!root.contains(x)).find(x=>n(x.textContent).includes(n(title)));if(!h)return null;let p=h;for(let i=0;p&&i<5;i++,p=p.parentElement){let t=p.querySelector("table");if(t&&!root.contains(t))return t}return null}
 function rows(t){if(!t)return[];let hs=[...t.querySelectorAll("thead th")].map(x=>n(x.textContent));return[...t.querySelectorAll("tbody tr")].map(tr=>{let r={};[...tr.querySelectorAll("td")].forEach((td,i)=>r[hs[i]||"c"+i]=c(td.textContent));return r})}
 function pick(r,a){for(let z of a){let k=Object.keys(r).find(k=>n(k)===n(z))||Object.keys(r).find(k=>n(k).includes(n(z)));if(k)return r[k]}return""}
 function sev(l,s){l=n(l);s=num(s);if(l.includes("sangat tinggi")||l.includes("very high")||l.includes("critical"))return 5;if(l==="high"||l.includes("tinggi"))return 4;if(l.includes("moderate")||l.includes("moderat")||l.includes("sedang"))return 3;if(l.includes("low")||l.includes("rendah"))return 2;if(s!=null){if(s>=20)return 5;if(s>=16)return 4;if(s>=10)return 3;if(s>=5)return 2;if(s>=1)return 1}return 0}
 const total=num(stat("Total Risiko RCC")||stat("Profil Risiko Korporat")), mapped=num(stat("Sudah Dipetakan")), unmapped=num(stat("Belum Dipetakan")), reported=num(stat("Unit Melapor")), kpmr=stat("Rata-rata KPMR"), katt=num(stat("KPMR Perlu Atensi"));
 set("bodTotal",total==null?"–":Math.round(total));set("bodUnmapped",unmapped==null?"–":Math.round(unmapped));set("bodKpmrAtt",katt==null?"–":Math.round(katt));set("bodKpmrAvg","Rata-rata KPMR: "+(kpmr||"–"));set("bodHKpmr",kpmr||"–");
 let modeSel=document.getElementById("mode"),mode=modeSel?c(modeSel.options[modeSel.selectedIndex]?.text||modeSel.value):"–";set("bodMode","Mode: "+mode);
 let mon=rows(tableByTitle("Monitoring Profil Risiko Bidang/Unit Bisnis")),units=mon.length||null;
 if(reported!=null&&units){let pct=Math.max(0,Math.min(100,reported/units*100));set("bodCoverage",Math.round(pct)+"%");set("bodCoverageNote","Unit melapor: "+Math.round(reported)+"/"+units);set("bodHReport",Math.round(reported)+"/"+units)}else{set("bodCoverage",reported==null?"–":Math.round(reported));set("bodHReport",reported??"–")}
 let ready=total&&mapped!=null?mapped/total*100:(total&&unmapped!=null?(total-unmapped)/total*100:null);if(ready!=null)ready=Math.max(0,Math.min(100,ready));set("bodReady",ready==null?"–":Math.round(ready)+"%");set("bodHMapped",mapped!=null&&total!=null?Math.round(mapped)+"/"+Math.round(total):"–");document.getElementById("bodBar").style.width=(ready||0)+"%";
 if(unmapped&&unmapped>0){let w=document.getElementById("bodWarn");w.hidden=false;w.innerHTML="<strong>Data belum lengkap:</strong> "+Math.round(unmapped)+' risiko belum dipetakan. Angka 0 pada heatmap tidak berarti "tidak ada risiko".'}
 let risk=rows(tableByTitle("Drilldown Risiko")).map((r,i)=>{let event=pick(r,["peristiwa risiko","risiko"]),owner=pick(r,["pemilik"]),score=pick(r,["skor"]),level=pick(r,["level"]),status=pick(r,["status"]);return{i,event,owner,score,level,status,s:sev(level,score)}}).filter(x=>x.event);
 risk.sort((a,b)=>(b.s-a.s)||((num(b.score)||-1)-(num(a.score)||-1))||(a.i-b.i));let high=risk.filter(x=>x.s>=4);set("bodHigh",high.length);
 let top=document.getElementById("bodTop");top.innerHTML="";(risk.slice(0,5).length?risk.slice(0,5):[{event:"Belum ada skor/level risiko yang dapat diprioritaskan."}]).forEach((r,i)=>{let tr=document.createElement("tr");if(!r.level&&!r.score){tr.innerHTML='<td colspan="6">'+esc(r.event)+"</td>"}else{let cl=r.s>=4?"high":r.s===3?"medium":r.s>0?"low":"";tr.innerHTML="<td><strong>"+(i+1)+"</strong></td><td>"+esc(r.event)+"</td><td>"+esc(r.owner||"–")+"</td><td>"+esc(r.score||"–")+'</td><td><span class="bodx-level '+cl+'">'+esc(r.level||"Belum dipetakan")+"</span></td><td>"+esc(r.status||"–")+"</td>"}top.appendChild(tr)});
 let att=[];high.slice(0,3).forEach(r=>att.push(["red",r.event,"Level "+(r.level||"tinggi")+(r.score?" · skor "+r.score:"")+". Perlu prioritas mitigasi dan eskalasi."]));if(unmapped>0)att.push(["amber",Math.round(unmapped)+" risiko belum dipetakan","Lengkapi penilaian agar keputusan BoD tidak menggunakan heatmap yang masih kosong."]);if(katt>0)att.push(["amber",Math.round(katt)+" unit KPMR perlu atensi","Rata-rata KPMR saat ini "+(kpmr||"belum tersedia")+"."]);if(reported!=null&&units&&reported<units)att.push(["amber","Reporting belum lengkap ("+Math.round(reported)+"/"+units+" unit)","Perlu percepatan pelaporan agar posisi risiko korporat mencerminkan seluruh unit."]);if(!att.length)att.push(["green","Tidak ada exception utama yang terdeteksi","Tetap review Top Corporate Risks dan detail RCC."]);
 let al=document.getElementById("bodAtt");al.innerHTML="";att.slice(0,6).forEach(a=>{let d=document.createElement("div");d.className="bodx-att-item";d.innerHTML='<span class="bodx-sig '+a[0]+'"></span><div><div class="bodx-atitle">'+esc(a[1])+'</div><div class="bodx-atext">'+esc(a[2])+"</div></div>";al.appendChild(d)});set("bodAttCount",att.length);
 /* BOD_EXECUTIVE_DASHBOARD_STANDALONE_LINK_V1 */
 const bodExecutiveUrl=(tvMode,financeMode=false)=>{
   const current=new URLSearchParams(window.location.search);
   const params=new URLSearchParams();

   const yearControl=document.querySelector('[name="year"]');
   const riskControl=document.querySelector('[name="risk"]');

   const year=(yearControl?.value || current.get("year") || "").trim();
   const riskId=(riskControl?.value || current.get("risk") || "").trim();

   if(year) params.set("year",year);
   if(riskId) params.set("risk",riskId);
   if(tvMode) params.set("tv","1");
   if(financeMode) params.set("finance","1");

   const query=params.toString();
   return "{% url 'executive_risk_dashboard' %}" + (query ? "?" + query : "");
 };

 const bodExecutiveOpen=document.getElementById("bodExecutiveOpen");
 if(bodExecutiveOpen){
   bodExecutiveOpen.onclick=()=>{
     window.location.href=bodExecutiveUrl(false);
   };
 }

 const bodFinancialOpen=document.getElementById("bodFinancialOpen");
 if(bodFinancialOpen){
   bodFinancialOpen.onclick=()=>{
     window.location.href=bodExecutiveUrl(false,true);
   };
 }

 const bodExecutiveTv=document.getElementById("bodExecutiveTv");
 if(bodExecutiveTv){
   bodExecutiveTv.onclick=()=>{
     window.open(bodExecutiveUrl(true), "_blank", "noopener");
   };
 }

 /* BOD_EXECUTIVE_DASHBOARD_PHASE3_1_FINAL_POLISH_V2 */
 let rb=document.getElementById("bodResidual");
 if(rb&&modeSel){
   let isResidual=n(mode).includes("residual");
   rb.disabled=false;
   rb.classList.add("primary");
   rb.textContent=isResidual?"Lihat Inheren":"Gunakan Residual";
   rb.onclick=()=>{
     let target=isResidual?"inheren":"residual";
     let o=[...modeSel.options].find(x=>n(x.textContent).includes(target));
     if(o){
       modeSel.value=o.value;
       modeSel.closest("form")?.submit();
     }
   };
 }
 document.getElementById("bodDetail").onclick=()=>document.querySelector("form.filters")?.scrollIntoView({behavior:"smooth"});
})();
