FROM python:3.12-slim
RUN pip install --no-cache-dir python-dateutil==2.9.0.post0 tzdata \
 && useradd -r -u 10001 pont
WORKDIR /app
COPY pont.py /app/pont.py
COPY mobile /app/mobile
# les fichiers copiés depuis le NAS peuvent être en 600 (root) : le pont tourne avec l'utilisateur de tes fichiers
RUN chmod -R a+rX /app
USER pont
ENV PONT_CONFIG=/config/config.json PYTHONUNBUFFERED=1
EXPOSE 8790
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import socket;socket.create_connection(('127.0.0.1',8790),3)" || exit 1
CMD ["python", "/app/pont.py"]
