# Ybot

## Instalación en un VPS con Docker Compose

Configura `.env` en la carpeta del proyecto y limita sus permisos con `chmod 600 .env`. Usa `MONGO_URL` para la URI de MongoDB Atlas; la base del bot se llama `bot`. Autoriza la IP de salida del VPS en la lista de acceso del proyecto de Atlas. No subas `.env` al repositorio.

```
docker compose config --quiet
docker compose up -d --build
```

## Estado y registros

```
docker compose ps
docker compose logs --tail=50 bot
```
