// Les trois API de Bêta pour une appli web (Bêta Nova) : à copier dans l'appli, sans aucune dépendance.
// Chacune a sa clé, à créer et révoquer à part :
//   - Bêta Home (la maison)            : Bêta home › Options › Routines › Clés d'API (bh_…)
//   - Bêta Hub  (le quotidien)         : https://betanova-pont.TON-TAILNET.ts.net:8800/hub/ › onglet « Clés » (hub_…)
//   - Bêta Tool (les outils)           : Bêta Tool › Réglages › API (bt_…)
//
//   import { BetaApi } from "./beta-api.js";
//   const beta = new BetaApi({
//     home: { url: "https://betanova-pont.TON-TAILNET.ts.net:8800", cle: "bh_…" },
//     hub:  { url: "https://betanova-pont.TON-TAILNET.ts.net:8800", cle: "hub_…" },
//     tool: { url: "https://betanova-pont.TON-TAILNET.ts.net:8080", jeton: "bt_…" },
//   });
//   await beta.afficher(document.querySelector("#beta"));   // cartes toutes prêtes : maison, journée, champ pour parler à Bêta
//
// Encore plus simple, sans rien coder : ouvre (ou mets en iframe) https://betanova-pont.TON-TAILNET.ts.net:8800/hub/ (Bêta Hub).
// Ou seulement les données : await beta.hubTout(), await beta.resume(), await beta.parler("allume le salon").
// Ne mets pas les clés dans un dépôt public : garde-les dans les réglages de l'appli (localStorage du téléphone).

export class BetaApi {
  constructor({ home, hub, tool } = {}) {
    this.home = home || null;
    this.hub = hub || null;
    this.tool = tool || null;
  }

  async #appel(base, secret, chemin, options = {}) {
    if (!base) throw new Error("Adresse non réglée");
    const r = await fetch(base.url.replace(/\/$/, "") + chemin, {
      ...options,
      headers: { Authorization: `Bearer ${secret}`, ...(options.body ? { "Content-Type": "application/json" } : {}) },
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || d.error || `Erreur ${r.status}`);
    return d;
  }
  #home(chemin, options) { return this.#appel(this.home, this.home?.cle, chemin, options); }
  #tool(chemin, options) { return this.#appel(this.tool, this.tool?.jeton, "/api/v1" + chemin, options); }

  // --- Bêta home
  moi() { return this.#home("/v1/moi"); }                                     // test de connexion : nom et droits de la clé
  resume() { return this.#home("/v1/resume"); }                                // { texte } : météo, maison, voiture, trajet
  maison() { return this.#home("/v1/maison/etat"); }                           // appareils, personnes, météo, borne…
  parler(texte) { return this.#home("/v1/texte", { method: "POST", body: JSON.stringify({ texte }) }); }  // { reponse }

  // --- Bêta Hub (le quotidien). Les adresses de photos, vidéos et fichiers sont complétées : on peut les mettre telles
  // quelles dans <img>, <video> ou <audio> (signées, valables 1 à 12 h, sans clé).
  #hub(chemin, options) { return this.#appel(this.hub, this.hub?.cle, "/hub/api" + chemin, options); }
  #complet(d) {
    const base = this.hub.url.replace(/\/$/, "");
    const fix = (x) => {
      if (Array.isArray(x)) return x.forEach(fix);
      if (!x || typeof x !== "object") return;
      for (const [k, v] of Object.entries(x)) {
        if (typeof v === "string" && v.startsWith("/hub/api/f?")) x[k] = base + v;
        else fix(v);
      }
    };
    fix(d);
    return d;
  }
  hubMoi() { return this.#hub("/moi"); }
  async hubTout() { return this.#complet(await this.#hub("/tout")); }        // maison en bref, mails, agenda, tâches, colis, notes, recettes, courses, papiers, photos
  async hubMedias() { return this.#complet(await this.#hub("/medias")); }    // vidéos, musique, radios, Plex, photos
  hubNote(id) { return this.#hub(`/notes/${encodeURIComponent(id)}`); }
  async hubRecette(id) { return this.#complet(await this.#hub(`/recettes/${encodeURIComponent(id)}`)); }
  async hubFichiers(racine, chemin = "") {                                    // droit « fichiers »
    return this.#complet(await this.#hub(`/fichiers?racine=${encodeURIComponent(racine)}&chemin=${encodeURIComponent(chemin)}`));
  }
  #envoi(chemin, fichier, champs = {}) {                                      // droit « envoi »
    const fd = new FormData();
    for (const [k, v] of Object.entries(champs)) fd.append(k, v);
    fd.append("fichier", fichier);
    return fetch(this.hub.url.replace(/\/$/, "") + "/hub/api" + chemin, { method: "POST", body: fd, headers: { Authorization: `Bearer ${this.hub.cle}` } })
      .then(async (r) => { const d = await r.json().catch(() => ({})); if (!r.ok) throw new Error(d.detail || `Erreur ${r.status}`); return d; });
  }
  envoyerPhoto(fichier) { return this.#envoi("/photos", fichier); }           // → Immich
  scanner(fichier) { return this.#envoi("/scan", fichier); }                  // → Paperasse
  envoyerFichier(fichier, racine, chemin = "") { return this.#envoi("/fichiers", fichier, { racine, chemin }); }
  pageHub() { return this.hub.url.replace(/\/$/, "") + "/hub/"; }

  // --- Bêta Tool
  journee() { return this.#tool("/widget"); }                                  // rendez-vous, tâches, poubelles, colis, mails
  commandeTool(text) { return this.#tool("/command", { method: "POST", body: JSON.stringify({ text }) }); }  // { speech }
  courses() { return this.#tool("/courses"); }

  // --- Affichage simple (cartes) dans un élément de la page
  async afficher(el) {
    const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
    const carte = (titre, corps) => `<section style="border:1px solid #8884;border-radius:14px;padding:12px 14px;margin:10px 0"><h3 style="margin:0 0 6px;font-size:16px">${titre}</h3>${corps}</section>`;
    const [resume, journee] = await Promise.allSettled([this.home ? this.resume() : null, this.tool ? this.journee() : null]);
    let html = "";
    if (this.home) html += carte("🏠 Maison", resume.status === "fulfilled" ? `<p style="margin:0">${esc(resume.value.texte)}</p>` : `<p>⚠️ ${esc(resume.reason.message)}</p>`);
    if (this.tool) {
      if (journee.status === "fulfilled") {
        const j = journee.value, w = j.weather;
        html += carte("📅 Ma journée", `${w ? `<p style="margin:0 0 6px">${esc(w.emoji)} ${esc(w.min)}° / ${esc(w.max)}°</p>` : ""}
          <ul style="margin:0;padding-left:18px">${j.events.map((e) => `<li>${esc(e.time)} ${esc(e.title)}</li>`).join("") || "<li>Rien de prévu</li>"}</ul>
          ${j.bins.length ? `<p style="margin:6px 0 0">♻️ Ce soir : ${esc(j.bins.join(", "))}</p>` : ""}
          <p style="margin:6px 0 0;opacity:.75">${[j.tasks_count && `${j.tasks_count} tâche(s)`, j.unread && `${j.unread} mail(s)`, j.parcels && `${j.parcels} colis`].filter(Boolean).join(" · ") || "Tout est à jour"}</p>`);
      } else html += carte("📅 Ma journée", `<p>⚠️ ${esc(journee.reason.message)}</p>`);
    }
    if (this.home) html += carte("💬 Bêta", `<form style="display:flex;gap:8px"><input name="t" placeholder="Allume le salon, mode cinéma…" style="flex:1;padding:8px;border-radius:10px;border:1px solid #8886">
      <button style="padding:8px 12px;border-radius:10px">Envoyer</button></form><p data-rep style="margin:8px 0 0"></p>`);
    el.innerHTML = html;
    const form = el.querySelector("form");
    if (form) form.onsubmit = async (e) => {
      e.preventDefault();
      const rep = el.querySelector("[data-rep]"), texte = form.t.value.trim();
      if (!texte) return;
      rep.textContent = "…";
      try { rep.textContent = (await this.parler(texte)).reponse; form.t.value = ""; } catch (err) { rep.textContent = "⚠️ " + err.message; }
    };
  }
}
