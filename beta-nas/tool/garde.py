"""Connexions refusées : trop d'essais ratés depuis la même adresse → pause de 15 min et message aux administrateurs.

- 5 mots de passe (ou codes) faux en 10 minutes depuis une adresse d'Internet : l'adresse est bloquée
  15 minutes (rien de définitif) et les administrateurs reçoivent une alerte avec l'adresse et le compte visé.
- Depuis le réseau de la maison, rien n'est bloqué (pour ne pas enfermer la famille dehors) : seule l'alerte part.
Derrière un proxy (tunnel, Nginx…) sur le réseau local, l'adresse vue est celle donnée par le proxy (X-Forwarded-For)."""

import ipaddress
import threading
import time

ESSAIS = 5
FENETRE = 600
BLOCAGE = 900
_essais = {}  # ip -> [horodatages des échecs]
_bloques = {}  # ip -> fin du blocage
_verrou = threading.Lock()


def locale(ip):
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.is_private or a.is_loopback or a.is_link_local


def ip_client(remote, forwarded=""):
    """Adresse du visiteur. Les en-têtes de proxy ne sont crus que si la requête vient elle-même du réseau local."""
    if remote and locale(remote) and forwarded:
        derniere = forwarded.split(",")[-1].strip()
        try:
            ipaddress.ip_address(derniere)
            return derniere
        except ValueError:
            pass
    return remote or "?"


def attente(ip, maintenant=None):
    """Secondes de blocage restantes pour cette adresse (0 = libre)."""
    maintenant = maintenant or time.time()
    with _verrou:
        fin = _bloques.get(ip, 0)
        if fin <= maintenant:
            _bloques.pop(ip, None)
            return 0
        return int(fin - maintenant) + 1


def echec(ip, maintenant=None):
    """Note un échec. Renvoie True quand le seuil vient d'être atteint (une alerte à envoyer)."""
    maintenant = maintenant or time.time()
    with _verrou:
        liste = [t for t in _essais.get(ip, []) if maintenant - t < FENETRE] + [maintenant]
        _essais[ip] = liste
        for k in [k for k, v in _essais.items() if not v or maintenant - v[-1] > FENETRE]:
            del _essais[k]
        if len(liste) < ESSAIS:
            return False
        _essais.pop(ip, None)
        if not locale(ip):
            _bloques[ip] = maintenant + BLOCAGE
        return True


def reussite(ip):
    with _verrou:
        _essais.pop(ip, None)


def vider():
    with _verrou:
        _essais.clear()
        _bloques.clear()
