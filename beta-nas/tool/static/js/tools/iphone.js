// Outil « Sur mon téléphone » : Bêta Tool dans les applis de l'iPhone (Calendrier, Contacts, Fichiers, Photos…),
// sans ouvrir le site. Chaque carte dit quelle appli installer et la règle en un geste quand c'est possible.
import { $, esc, icon, toast } from "../ui.js";
import { api } from "../state.js";
import { pageHead } from "../main.js";

const store = nom => `itms-apps://search.itunes.apple.com/WebObjects/MZSearch.woa/wa/search?media=software&term=${encodeURIComponent(nom)}`;
const appli = (nom, gratuit = true) => `<a class="btn ghost small" href="${store(nom)}">${icon("download")}${esc(nom)}${gratuit ? "" : " (payant)"}</a>`;
const copie = (texte, label = "Copier") => `<button class="btn ghost small" data-copie="${esc(texte)}">${icon("copy")}${label}</button>`;
const iOS = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);

export async function render(root) {
  const e = await api("/api/iphone");
  const carte = (ic, tile, titre, corps) => `<div class="card ip-carte"><div class="card-title"><span class="tile ${tile}">${icon(ic)}</span>${titre}</div>${corps}</div>`;
  root.innerHTML = pageHead("iphone") + `
    ${!e.https ? `<div class="card ip-alerte">${icon("alert")}<span>Adresse de la maison (${esc(e.adresse.replace(/^https?:\/\//, ""))}) : marche en Wi-Fi. Pour partout, refais ces réglages depuis ton adresse https ou le VPN.</span></div>` : ""}
    ${!e.comptes ? `<div class="card ip-alerte">${icon("lock")}<span>Calendrier, Contacts et Fichiers demandent des <b>comptes</b> (Réglages › Comptes) : chaque personne se connecte avec les siens.</span></div>` : ""}
    <div class="ip-grille">
    ${carte("calendar", "bleu", "Calendrier, Rappels et Contacts", `
      <p>Ton agenda Bêta Tool (et l'agenda Famille) dans <b>Calendrier</b>, tes listes de <a href="#/taches">Tâches</a> (et celles partagées avec la maison) dans <b>Rappels</b>, tes contacts dans <b>Contacts</b>, synchronisés dans les deux sens.</p>
      <ol class="tuto"><li><b>Sur l'iPhone, dans Safari</b><span>Ouvre cette page puis touche le bouton ci-dessous.</span></li>
        <li><b>Installe le profil</b><span>Réglages › « Profil téléchargé » › Installer (le mot de passe de synchronisation est déjà dedans).</span></li></ol>
      <p><button class="btn" id="ip-profil">${icon("download")}Installer sur ${iOS ? "cet iPhone" : "l'iPhone (ouvre cette page sur l'iPhone)"}</button></p>
      <p class="hint">${e.synchro ? "Un mot de passe de synchronisation existe déjà : en créer un nouveau débranche les appareils déjà reliés (il faudra les relier à nouveau). " : ""}
        Sur Android : appli <b>DAVx⁵</b> (+ <b>jtx Board</b> ou <b>Tasks.org</b> pour les tâches) avec l'adresse <code>${esc(e.adresse)}/dav/</code>.</p><div id="ip-mdp"></div>`)}
    ${carte("folder", "ambre", "Mes fichiers et mes papiers", e.webdav ? `
      <p>Tes fichiers perso et tes papiers rangés (factures, fiches de paie, santé…) dans une appli de fichiers, comme un dossier du téléphone.</p>
      <ol class="tuto"><li><b>Installe une appli WebDAV gratuite</b><span>${appli("FE File Explorer")} ${appli("Documents Readdle")} ${appli("Owlfiles")}</span></li>
        <li><b>Ajoute un serveur « WebDAV »</b><span>Identifiant et mot de passe de Bêta Tool (${esc(e.utilisateur)}).</span></li></ol>
      <dl class="kv ip-adr"><dt>Mes fichiers</dt><dd><code>${esc(e.dossiers.fichiers)}</code> ${copie(e.dossiers.fichiers)}</dd>
        <dt>Mes papiers <small class="meta">(lecture seule)</small></dt><dd><code>${esc(e.dossiers.papiers)}</code> ${copie(e.dossiers.papiers)}</dd></dl>
      <p class="hint">Seulement les papiers que ton compte peut voir. L'appli Fichiers d'Apple ne parle pas WebDAV : elle sait ouvrir le NAS en SMB, mais alors sans les règles de Bêta Tool.</p>`
      : `<p class="hint">Disponible avec des comptes (Réglages › Comptes).</p>`)}
    ${carte("image", "rose", "Photos", `
      <p>Sauvegarde automatique des photos et vidéos du téléphone sur le NAS, avec une appli aussi agréable que Photos.</p>
      <p>${appli("Immich")}</p><dl class="kv ip-adr"><dt>Adresse du serveur</dt><dd><code>${esc(e.immich)}</code> ${copie(e.immich)}</dd></dl>
      <p class="hint">Dans l'appli : connecte-toi, puis Sauvegarde › choisis les albums. Tes photos se voient aussi dans Bêta Tool › <a href="#/immich">Photos</a>.</p>`)}
    ${carte("bell", "violet", "Notifications", `
      <p>Les alertes de Bêta et Bêta Tool (colis, factures à payer, papiers à renouveler, maison…) sur le téléphone, même site fermé.</p>
      <p>${appli("ntfy")} ${appli("Home Assistant")}</p>
      <p class="hint">${e.ntfy ? "ntfy est déjà réglé dans les notifications." : "Dans ntfy, abonne-toi à un sujet secret (ex. beta-maison-x7k2), puis ajoute <code>ntfy:https://ntfy.sh/ton-sujet</code> dans Réglages › Notifications."}
        Avec l'appli Home Assistant, les notifications arrivent par <code>ha:notify.mobile_app_…</code>.</p>`)}
    ${carte("home", "bleu-vert", "La maison", `
      <p>Lumières, chauffage, caméras et capteurs dans l'appli officielle, avec widgets et Apple Watch.</p>
      <p>${appli("Home Assistant")}</p><dl class="kv ip-adr"><dt>Adresse</dt><dd><code>${esc(e.homeassistant)}</code> ${copie(e.homeassistant)}</dd></dl>`)}
    ${carte("mic", "vert", "Siri et widget", `
      <p>« Dis Siri, ajoute du lait à la liste de courses », « retrouve ma facture EDF », et le résumé du jour en widget sur l'écran d'accueil.</p>
      <p>${appli("Raccourcis")} ${appli("Scriptable")}</p>
      <p class="hint">Crée un jeton « assistant » dans <a href="#/reglages/api">Réglages › API</a> : tu y trouves le raccourci Siri et le script du widget.</p>`)}
    ${e.coffre ? carte("lock", "", "Mots de passe", `<p>Le Coffre de la maison (Vaultwarden) avec remplissage automatique dans Safari et les applis.</p>
      <p>${appli("Bitwarden")}</p><dl class="kv ip-adr"><dt>Serveur auto-hébergé</dt><dd><code>${esc(e.coffre)}</code> ${copie(e.coffre)}</dd></dl>`) : ""}
    ${carte("phone", "", "Sauvegarde du téléphone", `
      <p>Documents, captures, enregistrements… envoyés dans ton dossier du NAS (outil <a href="#/sauvegarde-tel">Téléphones</a>).</p>
      <dl class="kv ip-adr"><dt>Dossier WebDAV</dt><dd><code>${esc(e.dossiers.telephone)}</code> ${copie(e.dossiers.telephone)}</dd></dl>
      <p class="hint">Avec les applis de fichiers ci-dessus, ou PhotoSync (payant) pour tout automatiser.</p>`)}
    ${carte("download", "", "Bêta Tool comme une appli", `
      <p>Pour tout le reste (Paperasse, Budget, Mails…), ajoute Bêta Tool sur l'écran d'accueil : il s'ouvre en plein écran, comme une appli, avec ses notifications.</p>
      <p class="hint">Safari › bouton Partager › « Sur l'écran d'accueil ».</p>`)}
    </div>`;
  root.onclick = async ev => {
    const c = ev.target.closest("[data-copie]");
    if (c) return navigator.clipboard?.writeText(c.dataset.copie).then(() => toast("Copié"), () => toast("Copie impossible", "err"));
    if (ev.target.closest("#ip-profil")) {
      if (e.synchro && !confirm("Créer un nouveau mot de passe de synchronisation ? Les appareils déjà reliés devront être reliés à nouveau.")) return;
      try {
        const r = await api("/api/iphone/profil", { json: {} });
        $("#ip-mdp").innerHTML = `<p class="hint">${icon("check")} Profil prêt (valable 10 minutes). À la main : identifiant <code>${esc(r.login)}</code>, mot de passe <code>${esc(r.mot_de_passe)}</code>, serveur <code>${esc(e.adresse.replace(/^https?:\/\//, ""))}</code>.</p>`;
        location.href = r.lien;  // Safari propose d'installer le profil
      } catch (err) { toast(err.message, "err"); }
    }
  };
}
