"""Mot de passe du bot : avant de parler à Bêta Nova ou d'utiliser une commande, chaque personne autorisée le
donne une fois ; Bêta reste ouvert pour elle DISCORD_DEVERROUILLAGE minutes (10 par défaut), puis le redemande.

Le mot de passe se donne dans une fenêtre (rien n'est écrit dans le salon), ou tapé dans le salon de Bêta Nova :
le message est effacé aussitôt (il faut au bot la permission « Gérer les messages » dans ce salon ; en message
privé, Discord ne lui permet pas d'effacer tes messages : utilise la fenêtre). Les boutons des notifications
(accepter la charge…) n'en ont pas besoin. 5 erreurs : 10 minutes de pause.
"""
from __future__ import annotations

import hashlib
import hmac
import time

ESSAIS_MAX = 5
PAUSE = 600
ATTENTE = 120  # après « mot de passe ? », le message suivant est pris pour le mot de passe pendant 2 minutes


def _empreinte(texte: str) -> bytes:
    return hashlib.sha256(texte.strip().encode()).digest()


class Verrou:
    def __init__(self, mot_de_passe: str, minutes: float = 10, horloge=time.monotonic):
        self._empreinte = _empreinte(mot_de_passe) if mot_de_passe.strip() else None
        self.duree = max(1.0, float(minutes)) * 60
        self._horloge = horloge
        self._ouverts: dict[int, float] = {}
        self._essais: dict[int, tuple[int, float]] = {}
        self.attente: dict[int, tuple[object, float]] = {}  # demande mise de côté en attendant le mot de passe

    @property
    def actif(self) -> bool:
        return self._empreinte is not None

    def ouvert(self, qui: int) -> bool:
        if not self.actif:
            return True
        fin = self._ouverts.get(qui, 0)
        if fin <= self._horloge():
            self._ouverts.pop(qui, None)
            return False
        return True

    def bloque(self, qui: int) -> bool:
        n, depuis = self._essais.get(qui, (0, 0.0))
        return n >= ESSAIS_MAX and self._horloge() - depuis < PAUSE

    def correspond(self, texte: str) -> bool:
        """Le texte est-il le mot de passe ? (sans compter d'erreur : un message ordinaire n'est pas un essai)"""
        return self.actif and hmac.compare_digest(_empreinte(texte or ""), self._empreinte)

    def essayer(self, qui: int, texte: str) -> bool:
        """Vrai si c'est le mot de passe (et ouvre pour `duree`). Compte les erreurs."""
        if not self.actif:
            return True
        maintenant = self._horloge()
        if self.bloque(qui):
            return False
        if hmac.compare_digest(_empreinte(texte or ""), self._empreinte):
            self._essais.pop(qui, None)
            self._ouverts[qui] = maintenant + self.duree
            return True
        n, depuis = self._essais.get(qui, (0, 0.0))
        self._essais[qui] = (n + 1 if maintenant - depuis < PAUSE else 1, maintenant)
        return False

    def restants(self, qui: int) -> int:
        return max(0, ESSAIS_MAX - self._essais.get(qui, (0, 0.0))[0])

    def fermer(self, qui: int) -> None:
        self._ouverts.pop(qui, None)

    # ------------------------------------------------------------ salon de Bêta Nova
    def mettre_en_attente(self, qui: int, demande) -> None:
        self.attente[qui] = (demande, self._horloge())

    def en_attente(self, qui: int):
        """La demande mise de côté (encore valable), sinon None."""
        d = self.attente.get(qui)
        if not d or self._horloge() - d[1] > ATTENTE:
            self.attente.pop(qui, None)
            return None
        return d[0]

    def reprendre(self, qui: int):
        d = self.en_attente(qui)
        self.attente.pop(qui, None)
        return d
