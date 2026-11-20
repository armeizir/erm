
/* BOD_EXECUTIVE_DASHBOARD_PHASE2_JS */
(function(){
  const monthNames=["","Jan","Feb","Mar","Apr","Mei","Jun","Jul","Agu","Sep","Okt","Nov","Des"];
  const set=(id,v)=>{const e=document.getElementById(id);if(e)e.textContent=(v??"–")};
  const esc=(v)=>{const d=document.createElement("div");d.textContent=String(v??"");return d.innerHTML};

  async function loadPhase2(){
    const params=new URLSearchParams(window.location.search);
    const tahun=params.get("tahun")||new Date().getFullYear();
    const bulan=params.get("bulan")||"";
    const url=new URL("/api/bod-phase2/",window.location.origin);
    url.searchParams.set("tahun",tahun);
    if(bulan)url.searchParams.set("bulan",bulan);

    let data;
    try{
      const response=await fetch(url,{headers:{"X-Requested-With":"XMLHttpRequest"}});
      if(!response.ok)throw new Error("HTTP "+response.status);
      data=await response.json();
    }catch(err){
      const box=document.getElementById("p2Signals");
      if(box)box.innerHTML='<div class="bodx-note">Phase 2 API belum dapat dibaca: '+esc(err.message)+'</div>';
      return;
    }

    set("p2KriRed",data.kri.red); set("p2KriRed2",data.kri.red);
    set("p2KriYellow",data.kri.yellow); set("p2KriGreen",data.kri.green);
    set("p2Overdue",data.mitigation.overdue);
    set("p2Incomplete",data.mitigation.incomplete);
    set("p2Completed",data.mitigation.completed);
    set("p2Decision",data.decision_required);
    set("p2Period",data.selected_month?monthNames[data.selected_month]+" "+data.year:"Tidak ada data");

    if(data.risk_appetite.integrated){
      set("p2Appetite","Tersedia");
      set("p2AppetiteNote","Field appetite/tolerance/limit terdeteksi pada schema.");
    }else{
      set("p2Appetite","Belum");
      set("p2AppetiteNote","Belum ada field explicit appetite/tolerance/limit; tidak dibuat status dummy.");
    }

    const trend=document.getElementById("p2Trend");
    if(trend){
      trend.innerHTML="";
      const max=Math.max(1,...data.trend.flatMap(x=>[x.high_risk,x.kri_red]));
      data.trend.slice(-12).forEach(x=>{
        const col=document.createElement("div"); col.className="bodp2-month";
        const hh=Math.max(2,Math.round((x.high_risk/max)*100));
        const kh=Math.max(2,Math.round((x.kri_red/max)*100));
        col.innerHTML='<div class="bodp2-bars" title="High: '+x.high_risk+' | KRI merah: '+x.kri_red+'">'+
          '<span class="bodp2-bar-high" style="height:'+hh+'%"></span>'+
          '<span class="bodp2-bar-kri" style="height:'+kh+'%"></span></div>'+
          '<div class="bodp2-month-label">'+monthNames[x.month]+'</div>';
        trend.appendChild(col);
      });
      if(!data.trend.length)trend.innerHTML='<div class="bodx-note">Belum ada histori bulanan untuk tahun ini.</div>';
    }

    const list=document.getElementById("p2Signals");
    if(list){
      list.innerHTML="";
      if(!data.signals.length){
        list.innerHTML='<div class="bodx-note">Tidak ada signal High/KRI merah/mitigasi overdue pada data bulan terpilih.</div>';
      }else{
        data.signals.forEach(s=>{
          const item=document.createElement("div"); item.className="bodp2-signal";
          item.innerHTML='<div><strong>'+esc(s.risk)+'</strong><span>Owner/PIC: '+esc(s.owner)+'</span></div>'+
            '<div><strong>'+esc(s.reason)+'</strong><span>Level: '+esc(s.level||"–")+' · KRI: '+esc(s.kri_status||"–")+'</span></div>'+
            '<div><strong>Management follow-up</strong><small>'+esc(s.management_action)+'</small></div>';
          list.appendChild(item);
        });
      }
    }
  }
  loadPhase2();
})();
