# Auditor de llamadas de venta con IA

Prototipo standalone que replica el núcleo del MVP del PFI (Transcendence Latam), pero
desacoplado del CRM: **ingesta un audio (.mp3 / .mp4) → lo transcribe → lo evalúa contra
criterios → emite un dictamen** (Aprobada / Rechazada + score + criterios con evidencia).

```
audio  →  Whisper (texto)  →  LLM (evaluación por criterio)  →  dictamen estructurado
```

## Requisitos

- Python 3.9+ (ya lo tenés)
- Una **API key de OpenAI** (cubre transcripción Whisper + evaluación con LLM)

## Cómo correrlo

1. Conseguí tu API key en https://platform.openai.com/api-keys
2. En una terminal:

   ```bash
   cd ~/Desktop/auditor-llamadas
   export OPENAI_API_KEY='sk-...tu-key...'
   ./run.sh
   ```

   La primera vez crea el entorno virtual e instala dependencias (~1 min).

3. Abrí **http://localhost:8000** en el navegador.
4. Subí un audio → **Transcribir** → revisá/editá criterios → **Auditar llamada**.

## Cómo funciona (mapeo con tu PFI)

| Tu PFI (sección 5) | En este prototipo |
|---|---|
| Identificar llamada en el CRM | Subir archivo .mp3 / .mp4 |
| Transcripción (Whisper) | `POST /api/transcribe` → `whisper-1` |
| Evaluación por criterios (LLM) | `POST /api/audit` → GPT-4o devuelve cumple/evidencia/observación por criterio |
| Criterios obligatorios / complementarios | Campo `tipo` en `criterios.json` (editable en la UI) |
| Hard stop por obligatorio incumplido | Lógica de dictamen en `app.py` |
| Score global | Suma ponderada de criterios cumplidos |
| Salida estructurada | JSON guardado en `data/` + tabla en pantalla |

## Personalización

- **Criterios**: editá `criterios.json` (o directo en la pantalla). Cada criterio tiene
  `categoria`, `nombre`, `criterio`, `tipo` (`obligatorio`/`complementario`) y `peso`.
- **Umbral de aprobación**: `export UMBRAL_APROBACION=70` antes de correr.
- **Modelos**: `export MODELO_EVALUACION=gpt-4o-mini` (más barato) / `MODELO_TRANSCRIPCION`.

Los criterios por defecto ya vienen cargados con los de tu PFI (saludo, aviso de
grabación, cierre con precio, aceptación explícita del cliente, número de tarjeta, etc.)
y el prompt está calibrado para evitar el exceso de rigidez que detectaste en la fase
"Check" (acepta tarjeta en bloques, interpreta intención, distingue roles agente/cliente).

## Archivos grandes (> 25 MB)

La API de Whisper acepta hasta 25 MB. Si subís un archivo más pesado (típicamente un mp4
con video o un audio de alta tasa), **la app lo comprime automáticamente** a AAC mono de
baja tasa usando `afconvert` (nativo de macOS, no hay que instalar nada). Con eso entra
holgadamente incluso una llamada de más de una hora. No tenés que hacer nada manual.

Si la llamada fuera tan larga que ni comprimida entra, conviene recortarla o dividirla.

## Privacidad

Los audios se borran apenas se transcriben. Las transcripciones y resultados se guardan
**localmente** en `data/`. Igual que en tu PFI: la info viaja a la API de OpenAI solo en el
contexto de cada request (acceso por credencial, no entra a datasets públicos). Para datos
muy sensibles, la alternativa es Whisper local — lo charlamos si querés esa versión.
