"""https de la maison : certificat « Bêta maison », renouvellement, téléchargement et vrai serveur TLS."""

import socket
import ssl
import time

from cryptography import x509
from fastapi.testclient import TestClient

from app import https_local


def _sans(chemin):
    cert = x509.load_pem_x509_certificate(chemin.read_bytes())
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    return {str(v) for v in san.get_values_for_type(x509.IPAddress)} | set(san.get_values_for_type(x509.DNSName)), cert


def test_certificats_crees_puis_renouveles(tmp_path):
    noms = https_local.noms_voulus("192.168.1.20, nas.local, google.com, 8.8.8.8")
    assert noms == ["192.168.1.20", "nas.local", "localhost", "127.0.0.1"]  # jamais un vrai site
    ca, crt, cle = https_local.preparer(tmp_path, noms)
    assert (cle.stat().st_mode & 0o777) == 0o600 and ((tmp_path / "autorite.key").stat().st_mode & 0o777) == 0o600
    sans, cert = _sans(crt)
    assert sans == set(noms)
    assert (cert.not_valid_after_utc - cert.not_valid_before_utc).days <= 825  # limite d'iOS
    autorite = x509.load_pem_x509_certificate(ca.read_bytes())
    assert autorite.extensions.get_extension_for_class(x509.BasicConstraints).value.ca and cert.issuer == autorite.subject
    limites = autorite.extensions.get_extension_for_class(x509.NameConstraints)
    assert limites.critical and x509.DNSName("local") in limites.value.permitted_subtrees
    # Même adresses : rien ne change ; nouvelle adresse du NAS : nouveau certificat, même autorité
    avant = crt.read_bytes()
    https_local.preparer(tmp_path, noms)
    assert crt.read_bytes() == avant
    https_local.preparer(tmp_path, https_local.noms_voulus("192.168.1.30"))
    assert "192.168.1.30" in _sans(crt)[0] and ca.read_bytes() == autorite.public_bytes(__import__("cryptography.hazmat.primitives.serialization", fromlist=["x"]).Encoding.PEM)


def _port_libre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_serveur_https_et_certificat(monkeypatch, tmp_path):
    from app import main
    port = _port_libre()
    for k, v in {"BETA_TOKEN": "secret", "BETA_CONFIG": str(tmp_path / "absent.yaml"), "OLLAMA_URL": "http://127.0.0.1:9", "ALERTES": "non",
                 "BETA_DONNEES": str(tmp_path / "donnees"), "HTTPS_PORT": str(port), "HTTPS_NOMS": "192.168.1.20"}.items():
        monkeypatch.setenv(k, v)
    with TestClient(main.app) as client:
        for _ in range(50):  # le certificat se crée, puis le serveur https démarre
            if (tmp_path / "donnees" / "https" / "autorite.crt").exists() and getattr(main.etat.get("https"), "started", False):
                break
            time.sleep(0.1)
        r = client.get("/certificat")
        assert r.status_code == 200 and b"BEGIN CERTIFICATE" in r.content and b"PRIVATE" not in r.content
        assert "Beta-maison.crt" in r.headers["content-disposition"]
        # Un vrai client TLS qui ne fait confiance qu'à l'autorité « Bêta maison »
        contexte = ssl.create_default_context(cafile=str(tmp_path / "donnees" / "https" / "autorite.crt"))
        with socket.create_connection(("127.0.0.1", port), timeout=5) as brut, contexte.wrap_socket(brut, server_hostname="localhost") as tls:
            tls.sendall(b"GET /carte/ HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
            reponse = b""
            while chunk := tls.recv(65536):
                reponse += chunk
        assert reponse.startswith(b"HTTP/1.1 200") and b"navigation guid" in reponse
        assert client.get("/v1/carte/config", headers={"Authorization": "Bearer secret"}).json()["https_port"] == port


def test_certificat_absent_sans_https(monkeypatch, tmp_path):
    from app import main
    for k, v in {"BETA_TOKEN": "secret", "BETA_CONFIG": str(tmp_path / "absent.yaml"), "OLLAMA_URL": "http://127.0.0.1:9", "ALERTES": "non",
                 "BETA_DONNEES": str(tmp_path / "donnees")}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("HTTPS_PORT", raising=False)
    with TestClient(main.app) as client:
        assert client.get("/certificat").status_code == 404
