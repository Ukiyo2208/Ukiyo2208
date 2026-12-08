FROM python:3.12-slim

# ffmpeg : images et vidéo en direct des caméras ONVIF / RTSP et de l'écran Android
# adb : pilote l'appareil Android de Bêta home › Android (paquet Debian)
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg adb && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app

EXPOSE 8800
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8800"]
