"""Mammouth AI : une seule clé pour GPT, Claude, Gemini, Mistral, Grok, DeepSeek…

API compatible OpenAI (https://api.mammouth.ai/v1). La clé vient de MAMMOUTH_API_KEY (.env) ou de la page
(enregistrée sur le NAS, jamais renvoyée). Ce qu'on écrit dans l'onglet part chez Mammouth : c'est voulu.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

URL = "https://api.mammouth.ai/v1"

# Si la liste en ligne ne répond pas
MODELES_CONNUS = ["gpt-4.1", "gpt-4.1-mini", "claude-sonnet-4-5", "gemini-2.5-flash", "gemini-2.5-pro", "mistral-medium-3",
                  "grok-4", "deepseek-v3"]


class ErreurMammouth(RuntimeError):
    pass


class Mammouth:
    def __init__(self, cle: str = "", url: str = URL):
        self.cle, self.url = cle, url.rstrip("/")
        self._client = httpx.AsyncClient(timeout=120)
        self._modeles: tuple[float, list[str]] | None = None

    @property
    def configure(self) -> bool:
        return bool(self.cle)

    def _entetes(self) -> dict:
        if not self.cle:
            raise ErreurMammouth("Clé Mammouth manquante : colle-la dans la carte Mammouth AI de Bêta IA")
        return {"Authorization": f"Bearer {self.cle}"}

    async def modeles(self) -> list[str]:
        if self._modeles and self._modeles[0] > time.time():
            return self._modeles[1]
        try:
            r = await self._client.get(f"{self.url}/models", headers=self._entetes(), timeout=15)
            r.raise_for_status()
            liste = sorted({m["id"] for m in r.json().get("data", []) if m.get("id")})
        except (httpx.HTTPError, ValueError, KeyError):
            liste = []
        liste = liste or MODELES_CONNUS
        self._modeles = (time.time() + 3600, liste)
        return liste

    async def discuter(self, modele: str, messages: list[dict], systeme: str = "", max_tokens: int = 2048) -> dict[str, Any]:
        corps = {"model": modele, "max_tokens": max_tokens,
                 "messages": ([{"role": "system", "content": systeme}] if systeme else []) +
                             [{"role": m["role"], "content": str(m["content"])} for m in messages if m.get("role") in ("user", "assistant")]}
        try:
            r = await self._client.post(f"{self.url}/chat/completions", json=corps, headers=self._entetes())
        except httpx.HTTPError as e:
            raise ErreurMammouth(f"Mammouth injoignable : {type(e).__name__}") from e
        if r.status_code in (401, 403):
            raise ErreurMammouth("Mammouth refuse la clé")
        if r.status_code == 429:
            raise ErreurMammouth("Quota Mammouth atteint pour ce modèle : essaie un autre modèle ou attends")
        if r.status_code >= 400:
            raise ErreurMammouth(f"Mammouth {r.status_code} : {r.text[:200]}")
        d = r.json()
        choix = (d.get("choices") or [{}])[0]
        return {"texte": ((choix.get("message") or {}).get("content") or "").strip(), "modele": d.get("model", modele),
                "jetons": (d.get("usage") or {}).get("total_tokens")}

    async def fermer(self) -> None:
        await self._client.aclose()
