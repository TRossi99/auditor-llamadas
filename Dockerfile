FROM python:3.11-slim

# ffmpeg: necesario para comprimir audios > 25 MB en el servidor (Linux).
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# La plataforma de hosting inyecta el puerto en $PORT (default 8000 para local).
ENV PORT=8000
CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT:-8000}"]
