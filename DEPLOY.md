# Desplegar en una URL pública (Render)

Esta guía deja la app online 24/7 en una URL estable, gratis, usando **Render**.
La app ya está lista para la nube: incluye `Dockerfile` (con ffmpeg), `render.yaml` y
binding al puerto del hosting.

> ⚠️ **Antes de compartir el link:** sin contraseña, cualquiera que lo tenga puede usar
> la app y gastar tu crédito de OpenAI, además de subir datos sensibles. No publiques la
> URL. Para protegerla, seteá la variable `APP_PASSWORD` (ver paso 5).

---

## Resumen del flujo
1. Subir el código a un repositorio de GitHub.
2. Crear un servicio en Render conectado a ese repo.
3. Cargar tu `OPENAI_API_KEY` como variable de entorno.
4. Render construye el Dockerfile y publica la URL.

---

## Paso 1 — Subir el código a GitHub

Necesitás una cuenta de GitHub (gratis): https://github.com/signup

Ya inicialicé el repositorio local con un primer commit. Solo falta crear el repo remoto
y empujarlo:

1. Creá un repo nuevo (vacío, sin README) en https://github.com/new
   - Nombre sugerido: `auditor-llamadas`
   - Dejalo **privado** (recomendado, por los datos).
2. GitHub te muestra la URL del repo. En la terminal, dentro de la carpeta del proyecto:

   ```bash
   cd ~/Desktop/auditor-llamadas
   git remote add origin https://github.com/TU_USUARIO/auditor-llamadas.git
   git branch -M main
   git push -u origin main
   ```

   (Reemplazá `TU_USUARIO` por tu usuario de GitHub. Te va a pedir login/token.)

---

## Paso 2 — Crear cuenta en Render

https://render.com → "Get Started" → registrate (podés usar tu cuenta de GitHub).
El plan **Free** no requiere tarjeta.

---

## Paso 3 — Crear el servicio (Blueprint)

Como el proyecto incluye `render.yaml`, Render lo configura solo:

1. En el panel de Render: **New +** → **Blueprint**.
2. Conectá tu cuenta de GitHub y elegí el repo `auditor-llamadas`.
3. Render lee `render.yaml` y propone el servicio `auditor-llamadas` (Docker, plan Free).
4. **Apply** / **Create**.

> Alternativa sin Blueprint: **New +** → **Web Service** → elegí el repo → Render detecta
> el `Dockerfile` automáticamente. Runtime: Docker. Plan: Free.

---

## Paso 4 — Cargar la API key

En la página del servicio → pestaña **Environment** → **Add Environment Variable**:

- **Key:** `OPENAI_API_KEY`
- **Value:** tu clave `sk-...`

Guardá. Render reinicia y vuelve a desplegar.

---

## Paso 5 — (Recomendado) Poner contraseña

En la misma pestaña **Environment**, agregá:

- **Key:** `APP_PASSWORD`
- **Value:** la contraseña que quieras

Con eso, al abrir la URL el navegador pedirá usuario y clave (el usuario puede ser
cualquiera; la clave es la que pusiste). Para volver a dejarla abierta, borrá la variable.

---

## Listo

Render te da una URL del tipo `https://auditor-llamadas.onrender.com`. Esa es tu URL
compartible.

### Notas
- **Plan Free:** el servicio se "duerme" tras ~15 min sin uso; la primera visita después
  tarda ~30–60 s en despertar. Normal en el plan gratuito.
- **Actualizar la app:** cada vez que hagas `git push`, Render vuelve a desplegar solo.
- **Almacenamiento:** las transcripciones que guarda en `data/` son temporales en el plan
  Free (se borran al redeploy). Para tu uso de prueba alcanza.
- **Costos de OpenAI:** los pagás aparte, por uso, igual que en local.
