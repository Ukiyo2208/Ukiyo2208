"""Thèmes communs au Budget et à Paperasse : les mêmes onglets dans les deux outils (Logement & maison, Énergie & eau,
Santé…), et dans chacun tout ce qui s'y rapporte : opérations des relevés, factures et papiers rangés.

Les catégories propres à chaque outil ne changent pas (dossiers du NAS, règles du Budget) : un thème les regroupe."""

from collections import defaultdict
from datetime import date

from flask import Blueprint, g, jsonify, request

bp = Blueprint("themes", __name__)

# (id, nom, icône, couleur, catégories du Budget, catégories de Paperasse, types de Paperasse)
THEMES = [
    ("logement", "Logement & maison", "home", "ambre", {"Logement"}, {"Logement", "Maison"}, {"Charges de copropriété", "Bail"}),
    ("energie", "Énergie & eau", "flame", "ambre", {"Énergie"}, set(), {"Facture d'énergie", "Facture d'eau"}),
    ("telecom", "Internet & téléphone", "wifi", "bleu", {"Internet & téléphone"}, set(), {"Facture internet / téléphone"}),
    ("assurances", "Assurances", "shield", "bleu-vert", {"Assurances"}, {"Assurances"}, {"Assurance"}),
    ("sante", "Santé", "heart", "rose", {"Santé"}, {"Santé"}, set()),
    ("transports", "Transports & véhicule", "car", "violet", {"Transports"}, {"Véhicule"}, set()),
    ("abonnements", "Abonnements", "refresh", "violet", {"Abonnements"}, {"Abonnements"}, {"Abonnement", "Résiliation"}),
    ("impots", "Impôts", "landmark", "rose", {"Impôts"}, {"Impôts"}, {"Amende"}),
    ("enfants", "Enfants & école", "users", "vert", {"Enfants"}, {"Scolarité"}, set()),
    ("achats", "Courses & achats", "cart", "ambre", {"Courses", "Shopping"}, {"Achats & garanties"}, set()),
    ("loisirs", "Sorties & loisirs", "sparkles", "violet", {"Restaurants", "Loisirs"}, set(), set()),
    ("travail", "Travail & revenus", "briefcase", "vert", {"Revenus"}, {"Travail"}, set()),
    ("banque", "Banque & épargne", "chart", "vert", {"Frais bancaires", "Épargne", "Retraits", "Virements"}, {"Banque"}, set()),
    ("famille", "Identité & famille", "user", "violet", set(), {"Identité & famille"}, set()),
    ("autres", "Autres", "file", "", {"Autres"}, {"Autres"}, set()),
]
PAR_ID = {t[0]: t for t in THEMES}


def theme_budget(categorie):
    return next((t[0] for t in THEMES if categorie in t[4]), "autres")


def theme_papier(doc):
    """Le thème d'un papier : d'après son type (facture d'énergie…), sinon sa catégorie ; une facture générique
    d'après son émetteur (mêmes règles que le Budget : « Orange » → Internet & téléphone)."""
    typ, cat = doc.get("type"), doc.get("category")
    for t in THEMES:
        if typ in t[6]:
            return t[0]
    if cat == "Factures":
        import budget
        return theme_budget(budget.categorize(doc.get("issuer") or doc.get("name") or "", -1))
    for t in THEMES:
        if cat in t[5]:
            return t[0]
    return "autres"


def _donnees(user, depuis):
    import budget
    import paperasse
    d = budget.load(user["name"])
    docs = paperasse.visibles(user)
    papiers_budget = budget.papiers_du_budget(d, docs)
    ops = [t for t in d["tx"] + papiers_budget if t["date"] >= depuis]
    return d, [x for x in docs if x.get("status") == "filed"], ops


@bp.get("/api/themes")
def liste():
    """Les onglets, avec pour chacun le nombre de papiers et ce qui est sorti du compte sur 12 mois."""
    an = date.today().replace(day=1)
    depuis = date(an.year - 1, an.month, 1).isoformat()
    _, docs, ops = _donnees(g.user, depuis)
    papiers, montants = defaultdict(int), defaultdict(float)
    for x in docs:
        papiers[theme_papier(x)] += 1
    for t in ops:
        if t["category"] not in budget_non_depenses():
            montants[theme_budget(t["category"])] -= t["amount"]
        elif t["category"] == "Revenus":
            montants["travail"] += t["amount"]
    return jsonify(themes=[{"id": i, "nom": n, "icone": ic, "couleur": c, "papiers": papiers[i], "montant": round(montants[i], 2)}
                           for i, n, ic, c, *_ in THEMES])


def budget_non_depenses():
    import budget
    return budget.NOT_SPENDING


@bp.get("/api/themes/<tid>")
def detail(tid):
    """Tout un thème : opérations (relevés + factures de Paperasse pas encore prélevées) des 12 derniers mois ou de
    l'année demandée, total par mois, et tous les papiers rangés (visibles par le compte)."""
    if tid not in PAR_ID:
        raise ValueError("Thème inconnu")
    annee = request.args.get("annee")
    if annee and not annee.isdigit():
        annee = None
    debut = f"{annee}-01-01" if annee else date(date.today().year - 1, date.today().month, 1).isoformat()
    fin = f"{annee}-12-31" if annee else "9999"
    d, docs, ops = _donnees(g.user, debut)
    accs = {a["id"]: a["name"] for a in d["accounts"]}
    mes_ops = [t | {"account_name": accs.get(t.get("account"), "Paperasse" if t.get("papier") else "")}
               for t in ops if t["date"] <= fin and theme_budget(t["category"]) == tid]
    mes_ops.sort(key=lambda t: t["date"], reverse=True)
    par_mois = defaultdict(float)
    for t in mes_ops:
        par_mois[t["date"][:7]] += -t["amount"] if tid != "travail" else t["amount"]
    mes_docs = [x for x in docs if theme_papier(x) == tid and (not annee or (x.get("date") or "").startswith(annee))]
    mes_docs.sort(key=lambda x: (x.get("date") or "", x.get("added") or 0), reverse=True)
    import paperasse
    i, n, ic, c, cats_b, cats_p, _ = PAR_ID[tid]
    sortie = sum(-t["amount"] for t in mes_ops if t["amount"] < 0)
    entree = sum(t["amount"] for t in mes_ops if t["amount"] > 0)
    a_payer = [x for x in mes_docs if x.get("due") and not x.get("paid")]
    annees = sorted({(x.get("date") or "")[:4] for x in docs if x.get("date")} | {t["date"][:4] for t in d["tx"]}, reverse=True)
    return jsonify(theme={"id": i, "nom": n, "icone": ic, "couleur": c, "budget": sorted(cats_b), "paperasse": sorted(cats_p)},
                   operations=mes_ops[:400], nb_operations=len(mes_ops), sorties=round(sortie, 2), entrees=round(entree, 2),
                   par_mois=[{"mois": m, "total": round(v, 2)} for m, v in sorted(par_mois.items())],
                   papiers=[paperasse.public(x) for x in mes_docs[:400]], nb_papiers=len(mes_docs),
                   a_payer=[{"id": x["id"], "nom": x.get("issuer") or x.get("title"), "due": x["due"], "amount": x.get("amount")} for x in a_payer],
                   annees=[a for a in annees if a], annee=annee)
