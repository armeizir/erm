
/* BOD_EXECUTIVE_DASHBOARD_PHASE3_V3_JS */
(function(){
  const set=(id,v)=>{const e=document.getElementById(id);if(e)e.textContent=(v??"–")};
  const esc=(v)=>{const d=document.createElement("div");d.textContent=String(v??"");return d.innerHTML};

  async function loadPhase3(){
    const params=new URLSearchParams(window.location.search);
    const tahun=params.get("tahun")||new Date().getFullYear();
    const bulan=params.get("bulan")||"";
    const url=new URL("/api/bod-phase2/",window.location.origin);
    url.searchParams.set("tahun",tahun);
    if(bulan)url.searchParams.set("bulan",bulan);

    try{
      const response=await fetch(url,{headers:{"X-Requested-With":"XMLHttpRequest"}});
      if(!response.ok)return;
      const data=await response.json();
      const a=data.risk_appetite||{};
      const e=data.treatment_effectiveness||{};
      const q=data.kri_quality||{};

      const totalCorporate=Number(document.getElementById("bodTotal")?.textContent||15);
      set("p3Covered",String(a.covered_corporate_risks??0)+"/"+String(totalCorporate||15));
      set("p3Assessed",String(a.assessed??0)+"/"+String(a.covered_corporate_risks??0));
      set("p3Within",a.within??0);
      set("p3Breach",a.breach??0);
      set("p3NotAssessed",a.not_assessed??0);
      set("p3LossValue",String(a.value_filled??0)+"/"+String(a.total_metrics??0));

      set("p3Effective",e.effective??0);
      set("p3Adequate",e.adequate??0);
      set("p3Ineffective",e.ineffective??0);
      set("p3EffNotAssessed",(e.not_assessed||0)+(e.other||0));

      const quality=q.nonblank?Math.round((q.recognized/q.nonblank)*100):0;
      set("p3KriQuality",String(q.recognized||0)+"/"+String(q.nonblank||0)+" ("+quality+"%)");
      set("p3CorporateMap",String(data.corporate_contribution||0)+"/"+String(data.items_used||0));

      if((a.total_metrics||0)>0){
        set("p2Appetite","Parsial");
        set("p2AppetiteNote",
          String(a.covered_corporate_risks||0)+" risiko ter-cover; "+
          String(a.assessed||0)+" sudah dapat diuji terhadap appetite."
        );
      }

      const body=document.getElementById("p3AppetiteRows");
      if(body){
        body.innerHTML="";
        const rows=a.assessments||[];

        if(!rows.length){
          body.innerHTML='<tr><td colspan="6">Belum ada assessment appetite.</td></tr>';
        }else{
          rows.forEach(r=>{
            const tr=document.createElement("tr");
            let cls="na",label="Belum Dinilai";
            if(r.status==="within"){cls="within";label="Within Appetite";}
            if(r.status==="breach"){cls="breach";label="Appetite Breach";}

            const prob=r.probability_not_achieve==null
              ?"–"
              :Number(r.probability_not_achieve).toFixed(2)+"%";
            const threshold=r.threshold==null
              ?"–"
              :Number(r.threshold).toFixed(2)+"%";

            let head="–";
            if(r.headroom!=null){
              const h=Number(r.headroom);
              head=(h>=0?"+":"")+h.toFixed(2)+"%";
            }

            tr.innerHTML=
              "<td>"+esc(r.risk)+"</td>"+
              "<td>"+esc(r.metric_name)+(r.is_target_metric?" <small>Target Utama</small>":"")+"</td>"+
              "<td>"+prob+"</td>"+
              "<td>"+threshold+"</td>"+
              '<td><span class="bodp3-status '+cls+'">'+label+"</span></td>"+
              "<td>"+head+"</td>";
            body.appendChild(tr);
          });
        }
      }
    }catch(_err){}
  }

  loadPhase3();
})();
