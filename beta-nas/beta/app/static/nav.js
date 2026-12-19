/* Barre commune du site de Bêta (http://IP_DU_NAS:8800), sur chaque page :
   - les onglets Bêta Home (/home/) · Bêta Hub (/hub/ : le quotidien) · Bêta IA (/) · Bêta Map (/carte/) · Bêta Média (/media/ : Plex, musique) · Bêta Tool (port 8080) · Plus
     (Papiers du NAS, Marques en direct, Tableau de bord, réglages) : en haut sur ordinateur, en bas de l'écran sur téléphone ;
   - le style commun (static/beta.css) s'il manque ;
   - le fond d'écran « Japon » (static/fonds/), le même partout, rendu comme dans Bêta Tool : il suit l'heure
     (jour, coucher de soleil, nuit) et la saison (cerisiers, été et lucioles, érables, neige).
     ?fond=nuit garde la nuit de printemps sur cet appareil, ?fond=auto revient au fond qui change ;
   - l'écran de veille (static/veille.js, activé avec ?veille=1). */
(function () {
  if (document.querySelector("nav.beta-sections")) return;
  const chemin = location.pathname;
  const actif = chemin.startsWith("/home") ? "home" : chemin.startsWith("/hub") ? "hub" : chemin.startsWith("/media") ? "media" : chemin.startsWith("/carte") ? "carte"
    : chemin.startsWith("/dev") || chemin.startsWith("/tableau") || chemin.startsWith("/tri") ? "plus" : "ia";
  const ico = (d) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
  const outil = `${location.protocol}//${location.hostname}:8080`;
  // [id, lien, nom complet, nom court (barre du bas sur téléphone), icône]
  const SECTIONS = [
    ["home", "/home/", "Bêta Home", "Home", ico('<path d="M3 11l9-7 9 7v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z"/><path d="M9 21v-6h6v6"/>')],
    ["hub", "/hub/", "Bêta Hub", "Hub", ico('<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>')],
    ["ia", "/", "Bêta IA", "IA", ico('<path d="M9 4a3 3 0 0 0-3 3 3 3 0 0 0-2 5 3 3 0 0 0 2 5 3 3 0 0 0 6 1V5a2 2 0 0 0-3-1zM15 4a3 3 0 0 1 3 3 3 3 0 0 1 2 5 3 3 0 0 1-2 5 3 3 0 0 1-6 1"/>')],
    ["carte", "/carte/", "Bêta Map", "Map", ico('<path d="M9 4L3 6v14l6-2 6 2 6-2V4l-6 2z"/><path d="M9 4v14M15 6v14"/>')],
    ["media", "/media/", "Bêta Média", "Média", ico('<rect x="3" y="5" width="18" height="12" rx="2"/><path d="M10 9l5 2-5 2zM8 21h8"/>')],
    ["tool", `${outil}/`, "Bêta Tool", "Tool", ico('<path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-.6-.6-2.4z"/>')],
  ];
  // Le menu « Plus » : les pages techniques, qui ne servent pas tous les jours
  const PLUS = [
    ["/hub/#outil/paperasse/nas", "Papiers du NAS", "Paperasse (Bêta Hub) : factures, impôts…", ico('<path d="M4 4h6l2 2h8v4H4z"/><path d="M4 10h16v10H4z"/><path d="M9 15h6"/>')],
    ["/dev/", "Marques en direct", "appareils sans Home Assistant", ico('<path d="M8 7l-5 5 5 5M16 7l5 5-5 5"/>')],
    ["/tableau", "Tableau de bord", "état du NAS, routes, IA", ico('<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>')],
    [`${outil}/#/reglages`, "Réglages de Bêta Tool", "comptes, sauvegardes", ico('<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>')],
  ];
  const icoPlus = ico('<circle cx="5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="19" cy="12" r="1.6"/>');

  // Le style commun, si la page ne l'a pas déjà chargé
  if (!document.querySelector('link[href$="/static/beta.css"]')) {
    const lien = document.createElement("link"); lien.rel = "stylesheet"; lien.href = "/static/beta.css"; document.head.prepend(lien);
  }

  const memoire = (k, v) => { try { return v === undefined ? localStorage.getItem(k) : localStorage.setItem(k, v); } catch (_) { return null; } };
  const choixFond = new URLSearchParams(location.search).get("fond");
  if (choixFond) memoire("beta_fond", choixFond === "nuit" ? "nuit" : "auto");
  function fondDuMoment(d = new Date()) {
    if (memoire("beta_fond") === "nuit") return "/static/fond-japon.svg";
    const m = d.getMonth() + 1, h = d.getHours() + d.getMinutes() / 60;
    const saison = m >= 3 && m <= 5 ? "printemps" : m >= 6 && m <= 8 ? "ete" : m >= 9 && m <= 11 ? "automne" : "hiver";
    const [lever, coucher] = { printemps: [7, 20], ete: [6, 21.5], automne: [7.5, 18.5], hiver: [8.25, 17.25] }[saison];
    const moment = h >= lever + 1 && h < coucher - 1 ? "jour" : h >= lever - 0.75 && h < coucher + 0.75 ? "soir" : "nuit";
    return `/static/fonds/japon-${saison}-${moment}.svg`;
  }
  window.betaFond = fondDuMoment;
  // Exactement le rendu de Bêta Tool (thème sombre) : halo bleu, voile, scène du moment, fond #030816
  function fond() {
    document.body.style.setProperty("background",
      "radial-gradient(1400px 700px at 50% -15%, rgba(47, 134, 255, .26), transparent 70%)," +
      "linear-gradient(180deg, rgba(3, 8, 22, .35), rgba(3, 8, 22, .72))," +
      `url("${fondDuMoment()}") center bottom / cover fixed, #030816`, "important");
  }
  fond();
  window.addEventListener("hashchange", fond);
  setInterval(fond, 10 * 60000);  // le fond suit l'heure
  const style = document.createElement("style");
  style.textContent = `
    nav.beta-sections { position: sticky; top: 0; z-index: 60; display: flex; justify-content: center; padding: 10px 12px 6px; pointer-events: none; }
    nav.beta-sections .barre { pointer-events: auto; display: flex; gap: 4px; padding: 5px; border-radius: 999px; background: var(--verre-nav);
      border: 1px solid rgba(110, 160, 255, .25); backdrop-filter: var(--flou); -webkit-backdrop-filter: var(--flou);
      box-shadow: 0 8px 24px rgba(0, 0, 0, .35); max-width: 100%; }
    nav.beta-sections a, nav.beta-sections button { display: flex; align-items: center; gap: 8px; padding: 8px 16px; border-radius: 999px; border: 0;
      background: none; white-space: nowrap; color: #aab6e6; text-decoration: none; font: 600 14px/1.2 var(--police); cursor: pointer; }
    nav.beta-sections a:hover, nav.beta-sections button:hover { color: #fff; }
    nav.beta-sections .actif { color: #fff; background: var(--degrade); box-shadow: var(--lueur); }
    nav.beta-sections svg { width: 18px; height: 18px; flex: none; }
    nav.beta-sections .court { display: none; }
    .beta-plus { position: fixed; z-index: 80; width: min(320px, calc(100vw - 24px)); padding: 6px; border-radius: 18px; background: rgba(12, 20, 60, .94);
      border: 1px solid var(--bord-fort); backdrop-filter: var(--flou); -webkit-backdrop-filter: var(--flou); box-shadow: 0 18px 40px rgba(0, 0, 0, .5); }
    .beta-plus a { display: flex; align-items: center; gap: 12px; padding: 10px 12px; border-radius: 12px; color: var(--texte); text-decoration: none; }
    .beta-plus a:hover, .beta-plus a.actif { background: rgba(47, 139, 255, .18); }
    .beta-plus a svg { width: 20px; height: 20px; flex: none; color: var(--cyan); }
    .beta-plus small { display: block; color: var(--doux); font-size: 12px; }
    body.mural nav.beta-sections { display: none; }
    /* Téléphone : la barre passe en bas de l'écran, comme une appli */
    @media (max-width: 700px) {
      :root { --barre-bas: calc(66px + env(safe-area-inset-bottom)); }
      body.mural { --barre-bas: 0px; }
      body { padding-bottom: var(--barre-bas); }
      nav.beta-sections { position: fixed; top: auto; left: 0; right: 0; bottom: 0; padding: 0; z-index: 70; }
      nav.beta-sections .barre { width: 100%; border-radius: 20px 20px 0 0; border-width: 1px 0 0; padding: 6px 6px calc(6px + env(safe-area-inset-bottom));
        justify-content: space-around; gap: 0; box-shadow: 0 -8px 24px rgba(0, 0, 0, .35); }
      nav.beta-sections a, nav.beta-sections button { flex: 1; flex-direction: column; gap: 3px; padding: 6px 2px; border-radius: 14px; font-size: 11px; min-width: 0; }
      nav.beta-sections svg { width: 22px; height: 22px; }
      nav.beta-sections .actif { background: none; box-shadow: none; color: #fff; }
      nav.beta-sections .actif svg { color: var(--cyan); filter: drop-shadow(0 0 6px rgba(79, 209, 255, .7)); }
      nav.beta-sections .long { display: none; } nav.beta-sections .court { display: inline; }
      .beta-plus { left: 12px; right: 12px; width: auto; bottom: calc(var(--barre-bas) + 8px) !important; top: auto !important; }
    }`;
  const nav = document.createElement("nav");
  nav.className = "beta-sections";
  nav.setAttribute("aria-label", "Sections de Bêta");
  nav.innerHTML = `<div class="barre">${SECTIONS.map(([id, href, nom, court, svg]) =>
    `<a href="${href}" class="${id === actif ? "actif" : ""}" ${id === actif ? 'aria-current="page"' : ""}>${svg}<span class="long">${nom}</span><span class="court">${court}</span></a>`).join("")}
    <button type="button" class="${actif === "plus" ? "actif" : ""}" aria-haspopup="true" aria-expanded="false" data-plus>${icoPlus}<span class="long">Plus</span><span class="court">Plus</span></button></div>`;
  const menu = document.createElement("div");
  menu.className = "beta-plus"; menu.hidden = true; menu.setAttribute("role", "menu");
  menu.innerHTML = PLUS.map(([href, nom, sous, svg]) => `<a role="menuitem" href="${href}" class="${chemin.startsWith(href.replace(/\/$/, "")) && href.startsWith("/") ? "actif" : ""}">${svg}<span>${nom}<small>${sous}</small></span></a>`).join("");
  const bouton = nav.querySelector("[data-plus]");
  const fermer = () => { menu.hidden = true; bouton.setAttribute("aria-expanded", "false"); };
  bouton.addEventListener("click", (ev) => {
    ev.stopPropagation();
    if (!menu.hidden) return fermer();
    const r = bouton.getBoundingClientRect();
    menu.style.top = `${r.bottom + 8}px`; menu.style.left = `${Math.max(12, Math.min(r.right - 320, innerWidth - 332))}px`;
    menu.hidden = false; bouton.setAttribute("aria-expanded", "true");
  });
  document.addEventListener("click", (ev) => { if (!menu.contains(ev.target)) fermer(); });
  document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") fermer(); });
  document.head.append(style);
  document.body.prepend(nav);
  document.body.append(menu);
  const veille = document.createElement("script");
  veille.src = "/static/veille.js";
  document.body.append(veille);
})();
