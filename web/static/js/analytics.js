"use strict";
(() => {
  const requests = new WeakMap();
  const libraryURL=document.currentScript.dataset.libraryUrl;
  let library;
  function requireCharts() {
    if(typeof Chart!=="undefined") return Promise.resolve();
    if(!library) library=new Promise((resolve,reject)=>{
      const url=new URL(libraryURL,location.href);
      if(url.origin!==location.origin) {reject(new Error("Invalid chart library origin"));return;}
      const script=document.createElement("script");script.src=url.href;script.dataset.chartLibrary="true";
      script.onload=resolve;script.onerror=()=>reject(new Error("Chart library unavailable"));document.head.append(script);
    });
    return library;
  }
  function palette() {
    const style=getComputedStyle(document.documentElement);
    return {primary:style.getPropertyValue("--primary").trim(),text:style.getPropertyValue("--muted").trim(),border:style.getPropertyValue("--border").trim(),font:Math.max(14,parseFloat(style.fontSize)*.875)};
  }
  function theme(chart) {
    const colors=palette();
    chart.data.datasets.forEach(set=>{set.backgroundColor=colors.primary;set.borderColor=colors.primary;});
    chart.options.color=colors.text;
    chart.options.font={size:colors.font};
    for(const axis of ["x","y"]) {chart.options.scales[axis].ticks.color=colors.text;chart.options.scales[axis].ticks.font={size:colors.font};chart.options.scales[axis].grid.color=colors.border;chart.options.scales[axis].title.color=colors.text;}
  }
  async function init(root = document) {
    for (const container of root.querySelectorAll("[data-chart-url]")) {
      if (requests.has(container)) continue;
      const controller = new AbortController();
      requests.set(container, controller);
      try {
        await requireCharts();
        if(!container.isConnected) continue;
        const url = new URL(container.dataset.chartUrl, location.href);
        if (url.origin !== location.origin) continue;
        const response = await fetch(url, {credentials: "same-origin", signal: controller.signal, headers: {Accept: "application/json"}});
        if (!response.ok) throw new Error("Chart data unavailable");
        const data = await response.json();
        if (!container.isConnected) continue;
        for (const chart of data.charts) {
          const canvas = Array.from(container.querySelectorAll("canvas[data-chart-key]")).find(el => el.dataset.chartKey === chart.key);
          if (!canvas) continue;
          Chart.getChart(canvas)?.destroy();
          const instance=new Chart(canvas, {
            type: chart.kind,
            data: {labels: chart.rows.map(r => r.label), datasets: [{label: chart.unit, data: chart.rows.map(r => r.value), backgroundColor: "#315ee8", borderColor: "#315ee8", borderWidth: 2, tension: 0.2}]},
            options: {responsive: true, maintainAspectRatio: false, animation: false, plugins: {legend: {display: false}}, scales: {x: {ticks:{maxRotation:35,callback:function(value){const label=this.getLabelForValue(value);return label.length>32 ? label.slice(0,30)+"…" : label;}},title: {display: true, text: chart.kind === "line" ? "Дата тестирования" : "Категория"}}, y: {ticks:{precision:chart.unit==="шт." ? 0 : undefined},beginAtZero: true, title: {display: true, text: chart.unit}}}}
          });
          theme(instance);instance.update("none");
        }
      } catch (error) {
        if (error.name !== "AbortError" && container.isConnected) {
          const message = document.createElement("p");
          message.setAttribute("role", "status");
          message.textContent = "Графики недоступны. Значения доступны в таблицах под графиками.";
          container.prepend(message);
        }
      }
    }
  }
  document.addEventListener("DOMContentLoaded", () => init());
  document.addEventListener("htmx:afterSwap", event => init(document.getElementById(event.detail.target?.id) || event.detail.target));
  document.addEventListener("htmx:historyRestore",()=>init());
  document.addEventListener("navisense:preferences",()=>{if(typeof Chart!=="undefined") Object.values(Chart.instances).forEach(chart=>{theme(chart);chart.resize();chart.update("none");});});
  document.addEventListener("htmx:beforeCleanupElement", event => {
    const element = event.detail.elt;
    if (element.matches?.("[data-chart-url]")) requests.get(element)?.abort();
    if (element.tagName === "CANVAS" && typeof Chart !== "undefined") Chart.getChart(element)?.destroy();
  });
})();
