"use strict";
(() => {
  const swaps = new Map();
  let opener;
  let previewURL;
  const announce = text => {const region=document.getElementById("dynamic-status"); if(region) region.textContent=text;};
  function syncPreferences() {
    const values = window.NaviPreferences.get();
    const form = document.getElementById("preferences-form");
    if (form) {
      form.elements.theme.value=values.theme;
      form.elements.text.value=values.text;
      form.elements.contrast.checked=values.contrast;
      form.elements.motion.checked=values.motion;
    }
    const layout=document.querySelector(".workspace-layout");
    layout?.classList.toggle("sidebar-collapsed", values.sidebar);
    document.querySelectorAll("[data-sidebar-toggle]").forEach(button => {
      button.setAttribute("aria-expanded",String(!values.sidebar));
      button.textContent=values.sidebar ? "Показать панель" : "Свернуть панель";
    });
  }
  function init(root=document) {
    root.querySelectorAll('input[type="file"][name="image"]').forEach(input=>input.accept="image/jpeg,image/png");
    root.querySelectorAll("[data-mobile-collapse]").forEach(element=>{
      if(!element.dataset.mobileReady && matchMedia("(max-width: 767px)").matches && element.dataset.filtered!=="true") element.open=false;
      element.dataset.mobileReady="true";
    });
    root.querySelectorAll("[data-json-source]").forEach(element => {
      const source=document.getElementById(element.dataset.jsonSource);
      if(source) {try {element.textContent=JSON.stringify(JSON.parse(source.textContent),null,2);} catch (_) {}}
    });
    root.querySelectorAll(".table-responsive").forEach(element => {
      if(element.scrollWidth>element.clientWidth) {element.tabIndex=0; element.setAttribute("role","region"); element.setAttribute("aria-label","Таблица. Прокрутка по горизонтали");}
    });
  }
  function syncAnalyticsLinks() {
    const navigation=document.querySelector("[data-analytics-filters]");
    if(!navigation) return;
    const keys=navigation.dataset.analyticsFilters.split(","), current=new URLSearchParams(location.search);
    document.querySelectorAll("[data-analytics-section],[data-export-section]").forEach(link=>{
      const url=new URL(link.href,location.href), section=link.dataset.exportSection||link.dataset.analyticsSection;
      url.search="";
      keys.forEach(key=>{if(current.has(key) && !(section==="versions" && key==="app")) url.searchParams.set(key,current.get(key));});
      if(link.dataset.exportSection) {
        url.searchParams.set("section",section);
        if(section==="versions") for(const key of ["versions","baseline"]) current.getAll(key).forEach(value=>url.searchParams.append(key,value));
      }
      link.href=url.pathname+url.search;
    });
  }
  document.addEventListener("DOMContentLoaded", () => {
    init(); syncPreferences();
    syncAnalyticsLinks();
    document.getElementById("form-errors")?.focus();
  });
  document.addEventListener("close",event=>{if(event.target.id==="accessibility-dialog") opener?.focus();},true);
  document.addEventListener("navisense:preferences", syncPreferences);
  document.addEventListener("click", event => {
    const button=event.target.closest("button,a");
    if(!button) return;
    if(button.matches("[data-open-preferences]")) {opener=button;syncPreferences();document.getElementById("accessibility-dialog").showModal();}
    if(button.matches("[data-close-preferences]")) document.getElementById("accessibility-dialog").close();
    if(button.matches("[data-reset-preferences]")) {window.NaviPreferences.reset();document.getElementById("preferences-status").textContent="Настройки сброшены. Используется системная тема.";}
    if(button.matches("[data-sidebar-toggle]")) window.NaviPreferences.set({sidebar:!window.NaviPreferences.get().sidebar});
    if(button.matches("[data-dismiss-error]")) document.getElementById("network-error").classList.add("d-none");
    if(button.matches("[data-copy]")) {
      const value=button.dataset.copy, label=(button.dataset.label??=button.textContent);
      const show=text=>{announce(text);button.textContent=text;clearTimeout(button.copyTimer);button.copyTimer=setTimeout(()=>{button.textContent=label;},2500);};
      const legacy=()=>{
        const field=document.createElement("textarea");
        field.value=value;field.setAttribute("readonly","");field.className="visually-hidden";
        document.body.append(field);field.select();
        let copied=false;try{copied=document.execCommand("copy");}catch(_){copied=false;}
        field.remove();button.focus();return copied;
      };
      const done=()=>show(button.dataset.copied||"Скопировано");
      const failed=()=>legacy()?done():show("Не удалось скопировать: "+value);
      if(navigator.clipboard&&window.isSecureContext) navigator.clipboard.writeText(value).then(done,failed); else failed();
    }
    if(button.matches("[data-reply]")) {
      const field=document.getElementById("id_parent");
      const body=document.getElementById("id_body");
      if(field) field.value=button.dataset.reply;
      const state=document.getElementById("reply-state");
      if(state) {state.hidden=false;state.querySelector("span").textContent="Ответ на комментарий #"+button.dataset.reply;}
      const cancel=document.querySelector("[data-cancel-reply]");if(cancel) cancel.hidden=false;
      body?.focus();
    }
    if(button.matches("[data-cancel-reply]")) {document.getElementById("id_parent").value="";document.getElementById("reply-state").hidden=true;button.hidden=true;document.getElementById("id_body").focus();}
  });
  document.addEventListener("submit", event => {
    if(event.target.id==="preferences-form") {event.preventDefault();document.getElementById("accessibility-dialog").close();}
  });
  document.addEventListener("change", event => {
    const field=event.target;
    if(field.closest("#preferences-form")) {
      const form=field.form;
      const saved=window.NaviPreferences.set({theme:form.elements.theme.value,text:form.elements.text.value,contrast:form.elements.contrast.checked,motion:form.elements.motion.checked});
      document.getElementById("preferences-status").textContent=saved ? "Настройки сохранены в этом браузере." : "Настройки применены. Браузер не разрешает их сохранить.";
    }
    if(field.matches("input[type=file][name=report]")) {
      const status=document.getElementById("selected-file");
      if(status) status.textContent=field.files[0] ? "Выбран файл: "+field.files[0].name+" · "+Math.ceil(field.files[0].size/1024)+" КБ" : "Файл пока не выбран.";
    }
    if(field.matches("[data-device-choice]")) {
      const choices=Array.from(document.querySelectorAll("[data-device-choice]:checked"));
      if(choices.length>10) {field.checked=false;announce("Можно выбрать не более 10 моделей устройств.");}
      const input=document.getElementById("id_compare_devices");
      if(input) input.value=Array.from(document.querySelectorAll("[data-device-choice]:checked")).map(el=>el.value).join(",");
    }
    if(field.matches("input[type=file][name=image]")) {
      const preview=document.getElementById("upload-preview");
      if(previewURL) URL.revokeObjectURL(previewURL);
      const file=field.files[0];
      if(!preview) return;
      if(!file || !["image/jpeg","image/png"].includes(file.type) || file.size>10*1024*1024) {preview.classList.add("d-none");return;}
      previewURL=URL.createObjectURL(file);preview.src=previewURL;preview.classList.remove("d-none");
    }
  });
  document.addEventListener("htmx:configRequest", event => {
    const token=document.querySelector('input[name="csrfmiddlewaretoken"]');
    if(token) event.detail.headers["X-CSRFToken"]=token.value;
  });
  document.addEventListener("htmx:beforeRequest", event => {
    const target=event.detail.target, source=event.detail.elt;
    document.getElementById("network-error")?.classList.add("d-none");
    target?.setAttribute("aria-busy","true");
    if(target?.id && source && target.contains(source)) {
      const controls=Array.from(target.querySelectorAll("button,a,input,select,textarea"));
      swaps.set(target.id,controls.indexOf(target.contains(document.activeElement) ? document.activeElement : source.querySelector("button")));
    }
    const status=document.getElementById("import-progress");
    if(status && source?.closest("#import-result")) status.textContent="Загрузка и проверка отчёта…";
  });
  document.addEventListener("htmx:xhr:progress",event=>{
    const status=document.getElementById("import-progress");
    if(status && event.detail.lengthComputable) status.textContent="Загрузка: "+Math.round(event.detail.loaded/event.detail.total*100)+"%. Затем отчёт будет проверен.";
  });
  document.addEventListener("htmx:beforeSwap",event=>{
    const target=event.detail.target;
    if(target?.id && target.contains(document.activeElement)) swaps.set(target.id,Array.from(target.querySelectorAll("button,a,input,select,textarea")).indexOf(document.activeElement));
  });
  document.addEventListener("htmx:afterSettle",event=>{
    syncAnalyticsLinks();
    const previous=event.detail.target;
    const target=document.getElementById(previous?.id)||previous;
    if(!target) return;
    target.removeAttribute("aria-busy");
    init(target);
    if(target.matches("[tabindex='-1']") && (swaps.has(target.id)||event.detail.requestConfig?.verb!=="get")) target.focus({preventScroll:true});
    else if(swaps.has(target.id)) target.querySelectorAll("button,a,input,select,textarea")[Math.max(0,swaps.get(target.id))]?.focus({preventScroll:true});
    swaps.delete(target.id);
    announce(target.querySelector("[role=alert]") ? "Проверьте сообщения об ошибках." : "Содержимое обновлено.");
  });
  function networkError(event) {
    const block=document.getElementById("network-error");
    if(!block) return;
    const code=event.detail.xhr?.status;
    const text=code===403 ? "Нет доступа или срок действия формы истёк. Обновите страницу и войдите в аккаунт." : code===429 ? "Слишком много действий. Подождите и повторите попытку." : "Проверьте подключение и повторите попытку. Введённые данные сохранены в форме.";
    block.querySelector("[data-network-message]").textContent=text;block.classList.remove("d-none");
    event.detail.target?.removeAttribute("aria-busy");
    announce(text);
  }
  for(const name of ["htmx:responseError","htmx:sendError","htmx:timeout"]) document.addEventListener(name,networkError);
  document.addEventListener("htmx:historyRestore",()=>{init();syncPreferences();syncAnalyticsLinks();});
  document.addEventListener("htmx:beforeCleanupElement",event=>{
    const element=event.detail.elt;
    if(typeof bootstrap!=="undefined" && element.matches?.("[data-bs-toggle=dropdown],.offcanvas,.offcanvas-lg,.collapse,.modal")) {
      for(const name of ["Dropdown","Offcanvas","Collapse","Modal"]) bootstrap[name]?.getInstance(element)?.dispose();
    }
  });
})();
