// Outil « Photos (Immich) » : la photothèque Immich dans Bêta Tool (chronologie, albums, favoris, visionneuse).
import { $, esc, icon, toast } from "../ui.js";
import { api } from "../state.js";
import { pageHead } from "../main.js";

const mini = id => `/api/immich/miniature/${id}`;
const grande = id => `/api/immich/miniature/${id}?taille=grande`;
let liste = [], page = 1, suite = false, vue = "chrono", chargement = false;

export async function render(root, parts) {
  vue = parts[0] === "albums" ? (parts[1] ? "album" : "albums") : parts[0] === "favoris" ? "favoris" : "chrono";
  const e = await api("/api/immich").catch(err => ({ relie: false, erreur: err.message }));
  root.innerHTML = pageHead("immich", e.relie ? `<a class="btn ghost" href="${esc(e.adresse)}" target="_blank" rel="noopener">${icon("external")}Ouvrir Immich</a>` : "") + `
    ${e.relie ? `<nav class="tabs"><a href="#/immich" class="${vue === "chrono" ? "on" : ""}">${icon("clock")}Chronologie</a>
      <a href="#/immich/albums" class="${vue.startsWith("album") ? "on" : ""}">${icon("folder")}Albums</a>
      <a href="#/immich/favoris" class="${vue === "favoris" ? "on" : ""}">${icon("star")}Favoris</a></nav>` : ""}
    <div id="im-body"></div>`;
  if (!e.relie || e.erreur) return relier($("#im-body"), e);
  if (vue === "albums") return albums($("#im-body"));
  if (vue === "album") return album($("#im-body"), parts[1]);
  liste = []; page = 1; suite = true;
  $("#im-body").innerHTML = `<div id="im-grille"></div><div id="im-plus" class="im-plus"></div>`;
  await plus();
  const fin = $("#im-plus");
  if (fin) new IntersectionObserver(es => { if (es[0].isIntersecting) plus(); }, { rootMargin: "600px" }).observe(fin);
}

function relier(el, e) {
  el.innerHTML = `<div class="card im-relier"><div class="card-title">${icon("image")}Relier Immich à Bêta Tool</div>
    ${e.erreur ? `<p class="hint err">${icon("alert")} ${esc(e.erreur)}</p>` : ""}
    <ol class="tuto">
      <li><b>Ouvre Immich</b><span><a class="btn small" href="${esc(e.adresse)}" target="_blank" rel="noopener">${icon("external")}${esc(e.adresse.replace(/^https?:\/\//, ""))}</a> et connecte-toi (ou crée ton compte la première fois).</span></li>
      <li><b>Crée une clé d'API</b><span>Avatar en haut à droite › Paramètres du compte › Clés API › Nouvelle clé, nomme-la « Bêta Tool ».</span></li>
      <li><b>Colle-la ici</b><span>Elle reste sur le NAS : ton navigateur ne la revoit jamais.</span></li></ol>
    <form class="im-cle"><input type="password" name="cle" placeholder="Clé d'API Immich" autocomplete="off" required>
      <button class="btn">${icon("check")}Relier</button></form></div>`;
  el.querySelector("form").onsubmit = async ev => {
    ev.preventDefault();
    try { const r = await api("/api/immich/cle", { method: "PUT", json: { cle: ev.target.cle.value } }); toast(`Immich relié${r.nom ? " · " + r.nom : ""}`); location.hash = "#/immich"; window.dispatchEvent(new HashChangeEvent("hashchange")); }
    catch (err) { toast(err.message, "err"); }
  };
}

async function plus() {
  if (chargement || !suite) return;
  chargement = true;
  const fin = $("#im-plus");
  if (fin) fin.innerHTML = `<span class="spinner"></span>`;
  try {
    const d = await api(`/api/immich/photos?page=${page}${vue === "favoris" ? "&favoris=1" : ""}`);
    liste = liste.concat(d.photos); suite = d.suite; page += 1;
    peindre();
  } catch (err) { toast(err.message, "err"); suite = false; }
  chargement = false;
  if ($("#im-plus")) $("#im-plus").innerHTML = !suite && !liste.length ? `<div class="empty">${icon("image")}<b>Aucune photo</b>Installe l'appli Immich sur ton téléphone et active la sauvegarde.</div>` : "";
}

const mois = d => d ? new Date(d).toLocaleDateString("fr-FR", { month: "long", year: "numeric" }) : "Sans date";
function vignette(p, i) {
  return `<button class="im-v" data-i="${i}" title="${esc(p.nom || "")}"><img src="${mini(p.id)}" alt="" loading="lazy">
    ${p.type === "video" ? `<span class="im-badge">${icon("play")}${esc((p.duree || "").replace(/^0:0?|\.\d+$/g, ""))}</span>` : ""}${p.favori ? `<span class="im-fav">${icon("star")}</span>` : ""}</button>`;
}
function peindre() {
  const g = $("#im-grille");
  if (!g) return;
  let html = "", courant = null;
  liste.forEach((p, i) => {
    const m = mois(p.date);
    if (m !== courant) { html += `${courant ? "</div>" : ""}<h3 class="im-mois">${esc(m)}</h3><div class="im-grille">`; courant = m; }
    html += vignette(p, i);
  });
  g.innerHTML = html + (courant ? "</div>" : "");
  g.onclick = e => { const b = e.target.closest("[data-i]"); if (b) visionneuse(+b.dataset.i); };
}

async function albums(el) {
  el.innerHTML = `<p class="meta"><span class="spinner"></span></p>`;
  try {
    const d = await api("/api/immich/albums");
    el.innerHTML = d.albums.length ? `<div class="im-albums">${d.albums.map(a => `<a class="im-album" href="#/immich/albums/${esc(a.id)}">
      ${a.couverture ? `<img src="${mini(a.couverture)}" alt="" loading="lazy">` : `<span class="im-vide">${icon("image")}</span>`}
      <b>${esc(a.nom)}</b><small class="meta">${a.nombre} élément${a.nombre > 1 ? "s" : ""}${a.partage ? " · partagé" : ""}</small></a>`).join("")}</div>`
      : `<div class="card"><div class="empty">${icon("folder")}<b>Aucun album</b>Crée tes albums dans Immich : ils apparaîtront ici.</div></div>`;
  } catch (err) { el.innerHTML = `<div class="card"><p class="hint">${esc(err.message)}</p></div>`; }
}

async function album(el, id) {
  el.innerHTML = `<p class="meta"><span class="spinner"></span></p>`;
  try {
    const d = await api(`/api/immich/albums/${encodeURIComponent(id)}`);
    liste = d.photos; suite = false;
    el.innerHTML = `<div class="im-tete"><a class="btn ghost small" href="#/immich/albums">${icon("left")}Albums</a><h2>${esc(d.nom || "Album")}</h2>
      <span class="meta">${liste.length} élément${liste.length > 1 ? "s" : ""}</span></div>${d.description ? `<p class="hint">${esc(d.description)}</p>` : ""}<div id="im-grille"></div>`;
    peindre();
  } catch (err) { el.innerHTML = `<div class="card"><p class="hint">${esc(err.message)}</p></div>`; }
}

// --- Visionneuse : flèches, clavier, glisser, vidéos, favori, téléchargement -------------------------------
function visionneuse(i) {
  const v = document.createElement("div");
  v.className = "im-visio";
  document.body.appendChild(v);
  let x0 = null;
  const montrer = () => {
    const p = liste[i];
    v.innerHTML = `<div class="im-barre"><span class="grow">${esc(p.nom || "")} · ${p.date ? esc(new Date(p.date).toLocaleString("fr-FR", { dateStyle: "long", timeStyle: "short" })) : ""}</span>
        <button class="icon-btn plain" data-a="fav" title="Favori">${icon("star")}</button>
        <a class="icon-btn plain" href="/api/immich/original/${p.id}?dl=1" title="Télécharger l'original">${icon("download")}</a>
        <button class="icon-btn plain" data-a="x" title="Fermer (Échap)">${icon("x")}</button></div>
      <button class="im-nav g" data-a="g" ${i ? "" : "hidden"}>${icon("left")}</button>
      <div class="im-media">${p.type === "video" ? `<video src="/api/immich/video/${p.id}" poster="${grande(p.id)}" controls autoplay playsinline></video>` : `<img src="${grande(p.id)}" alt="">`}</div>
      <button class="im-nav d" data-a="d" ${i < liste.length - 1 ? "" : "hidden"}>${icon("right")}</button>`;
    v.querySelector("[data-a=fav]").classList.toggle("on", p.favori);
    if (liste[i + 1]) new Image().src = grande(liste[i + 1].id);  // la suivante est déjà prête
  };
  const aller = d => { if (liste[i + d]) { i += d; montrer(); if (i > liste.length - 6) plus(); } };
  const fermer = () => { v.remove(); document.removeEventListener("keydown", clavier); };
  const clavier = e => { if (e.key === "Escape") fermer(); if (e.key === "ArrowLeft") aller(-1); if (e.key === "ArrowRight") aller(1); };
  v.onclick = async e => {
    const a = e.target.closest("[data-a]")?.dataset.a;
    if (a === "x" || e.target === v) fermer();
    if (a === "g") aller(-1);
    if (a === "d") aller(1);
    if (a === "fav") {
      const p = liste[i];
      try { p.favori = (await api(`/api/immich/favori/${p.id}`, { method: "PUT", json: { favori: !p.favori } })).favori; montrer(); peindre(); }
      catch (err) { toast(err.message, "err"); }
    }
  };
  v.addEventListener("touchstart", e => { x0 = e.touches[0].clientX; }, { passive: true });
  v.addEventListener("touchend", e => { if (x0 === null) return; const dx = e.changedTouches[0].clientX - x0; if (Math.abs(dx) > 50) aller(dx < 0 ? 1 : -1); x0 = null; });
  document.addEventListener("keydown", clavier);
  montrer();
}
