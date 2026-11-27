// Browser-only demo adjustments, loaded AFTER app.js.
(function () {
  "use strict";
  // Downloads are blocked in the hosted viewer: copy to the clipboard instead.
  window.download = function (name, text) {
    const ok = () => notify(`${name} copied to the clipboard.`, "ok");
    try {
      navigator.clipboard.writeText(text).then(ok, () => fallback());
    } catch (_) { fallback(); }
    function fallback() {
      const ta = document.createElement("textarea");
      ta.value = text; document.body.appendChild(ta); ta.select();
      notify(`Copy blocked by the browser – the ${name} text is selected; press Ctrl+C.`, "error");
      setTimeout(() => ta.remove(), 15000);
    }
  };
  document.getElementById("btn-save").textContent = "Copy project JSON";
  document.getElementById("btn-export").textContent = "Copy table (CSV)";
  const banner = document.createElement("div");
  banner.className = "demo-banner";
  banner.innerHTML = "Browser demo: the engine runs in your browser and the preloaded databases are " +
    "<b>synthetic records</b> for illustration. You can upload your own PEER .AT2 files and metadata .csv.";
  document.querySelector("nav.tabs").after(banner);

  // Open in a working state: example target, a few criteria, and results ready.
  window.THSS_DEMO_READY.then(async () => {
    await new Promise((r) => setTimeout(r, 50));
    if (!project.target.rows.length) {
      document.getElementById("btn-example").click();
      Object.assign(project.criteria, {
        mw: { enabled: true, target: 7.0, min: 5.5, max: 9.0 },
        rrup: { enabled: true, target: 40, min: 0, max: 150 },
        d595: { enabled: true, target: 20, min: 5, max: 90 },
      });
      Object.assign(project.scaling, { n: { crustal: 7, interface: 4, intraslab: 0 }, sfMax: 5 });
      saveProject();
      renderCriteria(); renderSetup();
    }
    document.getElementById("btn-run").click();
  });
})();
