"""Petit serveur pour lancer Betanova Mobile sur l'iPhone avec a-Shell.

Dans a-Shell :   jump betanova   puis   python3 serve.py
Puis Safari :    http://localhost:8000

Le serveur intégré à Python (python3 -m http.server) plante parfois sur iOS
quand a-Shell est mis en pause : il perd l'adresse de Safari et s'arrête sur
« 'NoneType' object is not subscriptable ». Celui-ci ignore ce cas.
"""
import http.server
import os
import socket
import sys

PORT = 8000  # toujours le même : tes données sont liées à cette adresse


class Page(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                      '.webmanifest': 'application/manifest+json', '.js': 'text/javascript', '.mjs': 'text/javascript'}

    def address_string(self):
        return 'iphone'

    def log_message(self, *args):
        pass  # rien à afficher : moins de travail pour a-Shell

    def end_headers(self):
        self.send_header('Cache-Control', 'no-cache')
        super().end_headers()


class Serveur(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        pass  # une connexion coupée par iOS n'est pas grave : on continue


def demarrer():
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    if not os.path.exists('index.html'):
        sys.exit('index.html introuvable : lance serve.py depuis le dossier betanova-mobile.')
    try:
        Serveur.address_family = socket.AF_INET6
        srv = Serveur(('::', PORT), Page)
        try:
            srv.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        except OSError:
            pass
    except OSError as e:
        if getattr(e, 'errno', None) in (48, 98):
            sys.exit('Le port 8000 est déjà utilisé : Betanova Mobile tourne déjà. Ouvre simplement l’app.')
        Serveur.address_family = socket.AF_INET
        srv = Serveur(('127.0.0.1', PORT), Page)
    print('Betanova Mobile est prêt : ouvre http://localhost:8000 dans Safari (ou l’icône sur l’écran d’accueil).')
    print('Laisse a-Shell ouvert pendant la première installation. Pour arrêter : Ctrl+C.')
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print('\nArrêté.')


if __name__ == '__main__':
    demarrer()
