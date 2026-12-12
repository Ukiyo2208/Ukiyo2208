"""HTTPS de la maison : un certificat créé par Bêta lui-même, pour que les navigateurs donnent le GPS à Bêta Map.

Les navigateurs ne donnent la position (et ne gardent l'écran allumé) qu'aux pages en https. Bêta crée donc une
petite autorité de certification « Bêta maison » (data/https/autorite.*, gardée 10 ans) et signe un certificat pour
les adresses du NAS (HTTPS_NOMS, écrit par l'installateur). On installe une fois l'autorité sur le téléphone
(http://IP_DU_NAS:8800/certificat), puis on ouvre https://IP_DU_NAS:8443/carte/. Rien ne sort de la maison, et la
clé de l'autorité ne quitte jamais le NAS (seul le certificat public se télécharge).
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import logging
import os
from pathlib import Path

log = logging.getLogger("beta.https")

DUREE_SERVEUR = 800  # jours : iOS refuse au-delà de 825 jours, même avec une autorité installée à la main
RENOUVELER_AVANT = 30
# L'autorité ne peut signer QUE pour la maison : réseaux privés, VPN (Tailscale 100.64/10) et noms .local.
# Même volée, sa clé ne permettrait pas d'imiter un vrai site (banque, Google…) sur le téléphone.
RESEAUX_PERMIS = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "127.0.0.0/8", "fc00::/7", "fe80::/10", "::1/128")
NOMS_PERMIS = ("local", "localhost", "home.arpa", "lan")


def permis(nom: str) -> bool:
    if _est_ip(nom):
        ip = ipaddress.ip_address(nom)
        return any(ip in ipaddress.ip_network(r) for r in RESEAUX_PERMIS)
    nom = nom.lower().rstrip(".")
    return any(nom == n or nom.endswith("." + n) for n in NOMS_PERMIS)


def noms_voulus(texte: str) -> list[str]:
    noms = []
    for n in (texte or "").replace(";", ",").split(","):
        n = n.strip()
        if n and permis(n):
            noms.append(n)
        elif n:
            log.warning("HTTPS_NOMS : %s ignoré (seulement adresses privées et noms .local)", n)
    for n in ("localhost", "127.0.0.1"):
        if n not in noms:
            noms.append(n)
    return noms


def _est_ip(nom: str) -> bool:
    try:
        ipaddress.ip_address(nom)
        return True
    except ValueError:
        return False


def preparer(dossier: Path, noms: list[str]) -> tuple[Path, Path, Path]:
    """Crée (ou renouvelle) l'autorité et le certificat du serveur. Rend (autorité, certificat, clé)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    dossier.mkdir(parents=True, exist_ok=True)
    ca_crt, ca_cle = dossier / "autorite.crt", dossier / "autorite.key"
    srv_crt, srv_cle = dossier / "serveur.crt", dossier / "serveur.key"
    maintenant = dt.datetime.now(dt.timezone.utc)

    def ecrire_cle(chemin: Path, cle) -> None:
        chemin.write_bytes(cle.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                             serialization.NoEncryption()))
        os.chmod(chemin, 0o600)

    if ca_crt.exists() and ca_cle.exists():
        autorite = x509.load_pem_x509_certificate(ca_crt.read_bytes())
        autorite_cle = serialization.load_pem_private_key(ca_cle.read_bytes(), None)
    else:
        autorite_cle = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        nom = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Bêta maison"), x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Bêta")])
        autorite = (x509.CertificateBuilder().subject_name(nom).issuer_name(nom).public_key(autorite_cle.public_key())
                    .serial_number(x509.random_serial_number()).not_valid_before(maintenant - dt.timedelta(days=1))
                    .not_valid_after(maintenant + dt.timedelta(days=3650))
                    .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                    .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                                                 key_encipherment=False, data_encipherment=False, key_agreement=False,
                                                 encipher_only=False, decipher_only=False), critical=True)
                    .add_extension(x509.NameConstraints(
                        permitted_subtrees=[x509.IPAddress(ipaddress.ip_network(r)) for r in RESEAUX_PERMIS]
                        + [x509.DNSName(n) for n in NOMS_PERMIS], excluded_subtrees=None), critical=True)
                    .add_extension(x509.SubjectKeyIdentifier.from_public_key(autorite_cle.public_key()), critical=False)
                    .sign(autorite_cle, hashes.SHA256()))
        ecrire_cle(ca_cle, autorite_cle)
        ca_crt.write_bytes(autorite.public_bytes(serialization.Encoding.PEM))
        srv_crt.unlink(missing_ok=True)
        log.info("Autorité « Bêta maison » créée")

    a_refaire = True
    if srv_crt.exists() and srv_cle.exists():
        actuel = x509.load_pem_x509_certificate(srv_crt.read_bytes())
        try:
            san = actuel.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            presents = {str(v) for v in san.get_values_for_type(x509.IPAddress)} | set(san.get_values_for_type(x509.DNSName))
        except x509.ExtensionNotFound:
            presents = set()
        a_refaire = (presents != set(noms) or actuel.issuer != autorite.subject
                     or actuel.not_valid_after_utc - maintenant < dt.timedelta(days=RENOUVELER_AVANT))
    if a_refaire:
        cle = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        alt = [x509.IPAddress(ipaddress.ip_address(n)) if _est_ip(n) else x509.DNSName(n) for n in noms]
        cert = (x509.CertificateBuilder()
                .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, noms[0])]))
                .issuer_name(autorite.subject).public_key(cle.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(maintenant - dt.timedelta(days=1)).not_valid_after(maintenant + dt.timedelta(days=DUREE_SERVEUR))
                .add_extension(x509.SubjectAlternativeName(alt), critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                .add_extension(x509.KeyUsage(digital_signature=True, key_encipherment=True, key_cert_sign=False, crl_sign=False,
                                             content_commitment=False, data_encipherment=False, key_agreement=False,
                                             encipher_only=False, decipher_only=False), critical=True)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(autorite_cle.public_key()), critical=False)
                .sign(autorite_cle, hashes.SHA256()))
        ecrire_cle(srv_cle, cle)
        # Le serveur présente sa chaîne complète (certificat + autorité)
        srv_crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM) + autorite.public_bytes(serialization.Encoding.PEM))
        log.info("Certificat https du NAS créé pour %s", ", ".join(noms))
    return ca_crt, srv_crt, srv_cle


def serveur(app, port: int, certificat: Path, cle: Path):
    """Un second serveur uvicorn (même application, même état) en https, dans la boucle de Bêta."""
    import contextlib

    import uvicorn

    class Serveur(uvicorn.Server):
        @contextlib.contextmanager
        def capture_signals(self):  # le serveur principal gère déjà Ctrl+C et l'arrêt du conteneur
            yield

    conf = uvicorn.Config(app, host="0.0.0.0", port=port, ssl_certfile=str(certificat), ssl_keyfile=str(cle),
                          lifespan="off", log_level="warning")
    return Serveur(conf)
