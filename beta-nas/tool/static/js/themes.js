// Onglets « par thème » communs au Budget et à Paperasse : Logement & maison, Énergie & eau, Santé…
// Chaque onglet montre tout ce qui s'y rapporte : opérations des relevés, factures à payer et papiers rangés.
import { esc, icon, toast } from "./ui.js";
import { api } from "./state.js";

const euros = v => (v ?? 0).toLocaleString("fr-FR", { style: "currency", currency: "EUR" });
const jour = d => d ? new Date(d + "T12:00").toLocaleDateString("fr-FR", { day: "numeric", month: "short", year: "numeric" }) : "";
const moisCourt = m => new Date(m + "-15").toLocaleDateString("fr-FR", { month: "short" });
let liste = null, annee = "";

export async function vueThemes(el, outil, tid) {
  el.innerHTML = `<p class="meta"><span class="spinner"></span></p>`;
  try { liste = (await api("/api/themes")).themes; }
  catch (err) { el.innerHTML = `<div class="card"><p class="hint">${esc(err.message)}</p></div>`; return; }
  const garde = liste.filter(t => t.papiers || t.montant);
  const actif = liste.find(t => t.id === tid) ? tid : (garde[0] || liste[0]).id;
  el.innerHTML = `<div class="th-onglets" role="tablist">${liste.map(t => `<button role="tab" class="th-onglet ${t.id === actif ? "on" : ""} ${!t.papiers && !t.montant ? "vide" : ""}" data-th="${t.id}">
      <span class="tile ${t.couleur}">${icon(t.icone)}</span><span><b>${esc(t.nom)}</b><small class="meta">${t.montant ? euros(Math.abs(t.montant)) : ""}${t.montant && t.papiers ? " · " : ""}${t.papiers ? `${t.papiers} papier${t.papiers > 1 ? "s" : ""}` : ""}${!t.montant && !t.papiers ? "rien" : ""}</small></span></button>`).join("")}</div>
    <div id="th-corps"></div>`;
  el.querySelector(".th-onglets").onclick = e => {
    const b = e.target.closest("[data-th]");
    if (!b) return;
    el.querySelectorAll(".th-onglet").forEach(x => x.classList.toggle("on", x === b));
    history.replaceState(null, "", `#/${outil}/themes/${b.dataset.th}`);
    corps(el.querySelector("#th-corps"), outil, b.dataset.th);
  };
  el.querySelector(".th-onglet.on")?.scrollIntoView({ block: "nearest", inline: "center" });
  corps(el.querySelector("#th-corps"), outil, actif);
}

async function corps(el, outil, tid) {
  el.innerHTML = `<p class="meta"><span class="spinner"></span></p>`;
  let d;
  try { d = await api(`/api/themes/${tid}${annee ? `?annee=${annee}` : ""}`); }
  catch (err) { el.innerHTML = `<div class="card"><p class="hint">${esc(err.message)}</p></div>`; return; }
  const revenus = tid === "travail";
  const max = Math.max(1, ...d.par_mois.map(m => Math.abs(m.total)));
  const periode = d.annee ? `en ${d.annee}` : "sur 12 mois";
  el.innerHTML = `
    <div class="th-tete"><div class="bg-kpis">
      <div class="card bg-kpi"><small class="meta">${revenus ? "Rentrées" : "Dépenses"} ${periode}</small><b>${euros(revenus ? d.entrees : d.sorties)}</b>
        <small class="meta">${d.nb_operations} opération${d.nb_operations > 1 ? "s" : ""}</small></div>
      <div class="card bg-kpi"><small class="meta">Papiers</small><b>${d.nb_papiers}</b><small class="meta">${d.theme.paperasse.length ? esc(d.theme.paperasse.join(", ")) : "factures de ce thème"}</small></div>
      ${d.a_payer.length ? `<div class="card bg-kpi neg"><small class="meta">À payer</small><b>${euros(d.a_payer.reduce((a, x) => a + (x.amount || 0), 0))}</b><small class="meta">${d.a_payer.length} facture${d.a_payer.length > 1 ? "s" : ""}</small></div>` : ""}
    </div>
    <select id="th-annee" aria-label="Période"><option value="">12 derniers mois</option>${d.annees.map(a => `<option ${a === d.annee ? "selected" : ""}>${a}</option>`).join("")}</select></div>
    ${d.par_mois.length ? `<div class="card th-mois">${d.par_mois.map(m => `<span class="th-col" title="${esc(moisCourt(m.mois))} : ${esc(euros(m.total))}"><i style="height:${(Math.abs(m.total) / max * 100).toFixed(1)}%"></i><small>${esc(moisCourt(m.mois))}</small></span>`).join("")}</div>` : ""}
    <div class="th-cols">
      <div class="card"><div class="card-title">${icon("list")}Opérations<span class="grow"></span>${outil === "paperasse" ? `<a class="btn ghost small" href="#/budget/themes/${tid}">${icon("chart")}Budget</a>` : ""}</div>
        ${d.operations.length ? `<div class="th-ops">${d.operations.map(t => `<${t.papier ? `a href="#/paperasse/doc/${esc(t.doc)}"` : "div"} class="th-op">
            <span class="grow"><b>${esc(t.label)}</b><small class="meta">${jour(t.date)} · ${esc(t.category)}${t.account_name ? " · " + esc(t.account_name) : ""}${t.papier ? ` · <span class="pill-warn">facture pas encore prélevée</span>` : ""}</small></span>
            <b class="${t.amount < 0 ? "" : "pos"}">${t.amount > 0 ? "+" : ""}${euros(t.amount)}</b></${t.papier ? "a" : "div"}>`).join("")}</div>`
          : `<div class="empty">${icon("chart")}<b>Aucune opération</b>Importe tes relevés dans le Budget : ce qui concerne ${esc(d.theme.nom.toLowerCase())} arrive ici.</div>`}
        ${d.nb_operations > d.operations.length ? `<p class="hint">Et ${d.nb_operations - d.operations.length} autres : choisis une année.</p>` : ""}</div>
      <div class="card"><div class="card-title">${icon("receipt")}Papiers<span class="grow"></span>${outil === "budget" ? `<a class="btn ghost small" href="#/paperasse/themes/${tid}">${icon("receipt")}Paperasse</a>` : ""}</div>
        ${d.papiers.length ? `<div class="th-papiers">${d.papiers.map(x => `<a class="th-papier" href="#/paperasse/doc/${esc(x.id)}"><img src="/api/papers/${esc(x.id)}/thumb" alt="" loading="lazy">
            <span class="grow"><b>${x.visibilite === "prive" ? icon("lock") + " " : ""}${esc(x.issuer || x.title || x.name)}</b><small class="meta">${esc(x.type || "")}${x.date ? " · " + jour(x.date) : ""}</small></span>
            ${x.amount != null ? `<b>${euros(x.amount)}</b>` : ""}${x.due && !x.paid ? `<span class="pill-warn">${icon("clock")}${jour(x.due)}</span>` : ""}</a>`).join("")}</div>`
          : `<div class="empty">${icon("receipt")}<b>Aucun papier</b>Les papiers de ce thème rangés dans Paperasse apparaissent ici.</div>`}
        ${d.nb_papiers > d.papiers.length ? `<p class="hint">Et ${d.nb_papiers - d.papiers.length} autres : choisis une année.</p>` : ""}</div>
    </div>`;
  el.querySelector("#th-annee").onchange = e => { annee = e.target.value; corps(el, outil, tid).catch(err => toast(err.message, "err")); };
}
