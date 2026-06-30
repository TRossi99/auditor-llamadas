"""
Auditor de llamadas de venta asistido por IA — prototipo standalone.

Replica el núcleo del MVP del PFI (transcripción + evaluación por criterios + scoring)
pero desacoplado del CRM: ingesta archivos .mp3 / .mp4, los transcribe con Whisper
y los evalúa con un LLM contra una matriz de criterios editable.

Flujo:  audio  ->  Whisper (texto)  ->  LLM (evaluación por criterio)  ->  dictamen
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import shutil
import subprocess
import time
import uuid
from pathlib import Path

from typing import Optional

from fastapi import FastAPI, File, Form, UploadFile, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from openai import OpenAI

BASE_DIR = Path(__file__).parent
UPLOAD_DIR = BASE_DIR / "uploads"
DATA_DIR = BASE_DIR / "data"
CRITERIOS_FILE = BASE_DIR / "criterios.json"

# Límite duro de la API de Whisper: 25 MB por archivo.
MAX_BYTES = 25 * 1024 * 1024

# Modelos (cloud). El valor por defecto se puede cambiar por variable de entorno,
# pero además el usuario puede elegir cualquiera de la lista desde la interfaz.
MODEL_TRANSCRIPCION = os.getenv("MODELO_TRANSCRIPCION", "gpt-4o-transcribe-diarize")
MODEL_EVALUACION = os.getenv("MODELO_EVALUACION", "gpt-4o")

# Opciones disponibles que se muestran en los menús desplegables.
# gpt-4o-transcribe-diarize identifica hablantes (diarización real) al mismo precio.
MODELOS_TRANSCRIPCION = [
    "gpt-4o-transcribe-diarize",
    "whisper-1",
    "gpt-4o-transcribe",
    "gpt-4o-mini-transcribe",
]
MODELO_DIARIZE = "gpt-4o-transcribe-diarize"
MODELOS_EVALUACION = ["gpt-4o", "gpt-4o-mini", "gpt-4.1", "gpt-4.1-mini"]

# Modelo para identificar interlocutores (tarea mecánica → conviene uno barato).
MODEL_DIARIZACION = os.getenv("MODELO_DIARIZACION", "gpt-4o-mini")

# Umbral de score para aprobar (cuando se cumplen todos los obligatorios).
UMBRAL_APROBACION = float(os.getenv("UMBRAL_APROBACION", "60"))

# Contraseña de acceso OPCIONAL. Si la variable está vacía, la app queda abierta.
# Para protegerla, seteá APP_PASSWORD en el entorno (el navegador pedirá usuario/clave;
# el usuario puede ser cualquiera, la clave es la que definas).
APP_PASSWORD = os.getenv("APP_PASSWORD", "")

app = FastAPI(title="Auditor de llamadas de venta con IA")


@app.middleware("http")
async def proteger_con_password(request: Request, call_next):
    if APP_PASSWORD:
        encabezado = request.headers.get("authorization", "")
        autorizado = False
        if encabezado.startswith("Basic "):
            try:
                usuario_clave = base64.b64decode(encabezado[6:]).decode("utf-8")
                _, _, clave = usuario_clave.partition(":")
                autorizado = secrets.compare_digest(clave, APP_PASSWORD)
            except Exception:  # noqa: BLE001
                autorizado = False
        if not autorizado:
            return Response(
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="Auditor"'},
                content="Acceso restringido.",
            )
    return await call_next(request)


@app.exception_handler(Exception)
async def errores_no_manejados(request: Request, exc: Exception):
    """Devuelve siempre JSON con el error real, en vez de 'Internal Server Error'."""
    return JSONResponse(status_code=500, content={"detail": f"{type(exc).__name__}: {exc}"})


def comprimir_audio(origen: Path) -> Path | None:
    """Comprime el audio a AAC mono de baja tasa para entrar en el límite de 25 MB.

    Usa ffmpeg si está disponible (servidores Linux / nube) o afconvert (nativo de
    macOS, para correr localmente). Devuelve la ruta al archivo comprimido, o None
    si no hay ninguna herramienta disponible o falla la conversión.
    """
    destino = origen.with_suffix(".comp.m4a")

    # 1) ffmpeg — disponible en el contenedor de despliegue (Linux).
    if shutil.which("ffmpeg"):
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-i", str(origen), "-vn", "-ac", "1",
                 "-c:a", "aac", "-b:a", "32k", str(destino)],
                check=True,
                capture_output=True,
            )
            if destino.exists():
                return destino
        except subprocess.CalledProcessError:
            pass

    # 2) afconvert — nativo de macOS, para ejecución local.
    if shutil.which("afconvert"):
        for args in (
            ["afconvert", "-f", "m4af", "-d", "aac", "-b", "32000", "--mix", "-c", "1",
             str(origen), str(destino)],
            ["afconvert", "-f", "m4af", "-d", "aac", "-b", "32000", str(origen), str(destino)],
        ):
            try:
                subprocess.run(args, check=True, capture_output=True)
                if destino.exists():
                    return destino
            except subprocess.CalledProcessError:
                continue

    return None


def get_client() -> OpenAI:
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        raise HTTPException(
            status_code=400,
            detail="Falta la variable de entorno OPENAI_API_KEY. "
            "Configurala antes de iniciar el servidor (ver README).",
        )
    return OpenAI(api_key=key)


DIARIZACION_PROMPT = """Recibís la transcripción en texto plano de una llamada telefónica de venta
entre un AGENTE (vendedor) y un CLIENTE. Reformateá el texto identificando quién habla en cada turno.

Reglas:
- Iniciá cada turno con la etiqueta exacta "Agente:" o "Cliente:" seguida de lo que dijo.
- NO inventes, resumas ni cambies las palabras: solo segmentá el texto en turnos y etiquetá.
- Inferí el rol por el contexto: el agente se presenta, ofrece el producto, menciona precio/condiciones
  y pide los datos; el cliente responde, pregunta y acepta o rechaza.
- Cada turno en una línea nueva.
Devolvé únicamente la transcripción etiquetada, sin comentarios adicionales."""


def etiquetar_interlocutores(client: OpenAI, texto: str) -> str:
    """Reformatea una transcripción en turnos 'Agente:' / 'Cliente:' usando un LLM barato.

    Para modelos sin diarización: infiere los turnos a partir del texto plano.
    """
    resp = client.chat.completions.create(
        model=MODEL_DIARIZACION,
        temperature=0,
        messages=[
            {"role": "system", "content": DIARIZACION_PROMPT},
            {"role": "user", "content": texto},
        ],
    )
    return resp.choices[0].message.content.strip()


def transcribir_diarizado(client: OpenAI, path: Path) -> str:
    """Transcribe con gpt-4o-transcribe-diarize: separa hablantes por voz real.

    Devuelve el texto con etiquetas 'Hablante 1:', 'Hablante 2:', etc., en orden de aparición.
    """
    with open(path, "rb") as fh:
        resp = client.audio.transcriptions.create(
            model=MODELO_DIARIZE,
            file=fh,
            response_format="diarized_json",
            chunking_strategy="auto",  # requerido para audios de más de 30 s
        )
    segmentos = getattr(resp, "segments", None) or []
    if not segmentos:
        # Fallback: si no vinieron segmentos, devolvemos el texto plano disponible.
        return getattr(resp, "text", "") or ""

    mapa: dict[str, str] = {}
    lineas: list[str] = []
    for s in segmentos:
        spk = str(getattr(s, "speaker", "") or "?")
        txt = (getattr(s, "text", "") or "").strip()
        if not txt:
            continue
        if spk not in mapa:
            mapa[spk] = f"Hablante {len(mapa) + 1}"
        lineas.append(f"{mapa[spk]}: {txt}")
    return "\n".join(lineas)


ROLES_PROMPT = """Te paso la transcripción de una llamada de venta YA segmentada por hablante,
con etiquetas como 'Hablante 1:', 'Hablante 2:'. Determiná cuál corresponde al AGENTE (vendedor:
se presenta, ofrece el producto, menciona precio y condiciones, pide los datos) y cuál al CLIENTE
(responde, pregunta, acepta o rechaza).

Reescribí la transcripción reemplazando ÚNICAMENTE las etiquetas por 'Agente:' y 'Cliente:'.
No cambies el texto ni la segmentación. Devolvé solo la transcripción reescrita."""


def mapear_roles(client: OpenAI, texto_segmentado: str) -> str:
    """Reemplaza 'Hablante N' por 'Agente'/'Cliente' sobre una transcripción ya segmentada por voz."""
    resp = client.chat.completions.create(
        model=MODEL_DIARIZACION,
        temperature=0,
        messages=[
            {"role": "system", "content": ROLES_PROMPT},
            {"role": "user", "content": texto_segmentado},
        ],
    )
    return resp.choices[0].message.content.strip()


def transcribir_plano(client: OpenAI, path: Path, modelo: str) -> str:
    """Transcripción normal (sin diarización) con whisper-1 / gpt-4o-transcribe / etc."""
    with open(path, "rb") as fh:
        resp = client.audio.transcriptions.create(
            model=modelo,
            file=fh,
            language="es",
            prompt="Llamada telefónica de venta de seguros/asistencia entre un agente y un cliente.",
        )
    return resp.text


def es_error_duracion(e: Exception) -> bool:
    """Detecta el error 'audio duration ... is longer than ... maximum for this model'."""
    s = str(e).lower()
    return "longer than" in s or "maximum for this model" in s


# ---------------------------------------------------------------------------
# Criterios
# ---------------------------------------------------------------------------
@app.get("/api/criterios")
def get_criterios():
    return json.loads(CRITERIOS_FILE.read_text(encoding="utf-8"))


@app.get("/api/config")
def get_config():
    """Modelos y parámetros activos, para mostrarlos en la interfaz."""
    return {
        "modelo_transcripcion": MODEL_TRANSCRIPCION,
        "modelo_evaluacion": MODEL_EVALUACION,
        "modelos_transcripcion": MODELOS_TRANSCRIPCION,
        "modelos_evaluacion": MODELOS_EVALUACION,
        "umbral": UMBRAL_APROBACION,
    }


# ---------------------------------------------------------------------------
# Transcripción  (Whisper)
# ---------------------------------------------------------------------------
@app.post("/api/transcribe")
async def transcribe(
    file: UploadFile = File(...),
    modelo: str = Form(""),
    diarizar: str = Form(""),
):
    modelo_usado = modelo.strip() or MODEL_TRANSCRIPCION
    quiere_diarizar = diarizar.strip().lower() in {"true", "1", "on", "si", "sí"}
    ext = Path(file.filename or "").suffix.lower()
    if ext not in {".mp3", ".mp4", ".m4a", ".wav", ".mpeg", ".mpga", ".webm"}:
        raise HTTPException(400, f"Formato no soportado: {ext or 'desconocido'}")

    contenido = await file.read()

    UPLOAD_DIR.mkdir(exist_ok=True)
    tmp_path = UPLOAD_DIR / f"{uuid.uuid4().hex}{ext}"
    tmp_path.write_bytes(contenido)

    comprimido = None
    archivo_a_enviar = tmp_path

    # Si supera el límite de 25 MB, intentamos comprimir automáticamente.
    if len(contenido) > MAX_BYTES:
        comprimido = comprimir_audio(tmp_path)
        if comprimido is None:
            tmp_path.unlink(missing_ok=True)
            mb = len(contenido) / 1024 / 1024
            raise HTTPException(
                413,
                f"El archivo pesa {mb:.1f} MB y no se pudo comprimir automáticamente. "
                "Convertí el audio a mp3 (ver 'Archivos grandes' en el README) y reintentá.",
            )
        if comprimido.stat().st_size > MAX_BYTES:
            mb = comprimido.stat().st_size / 1024 / 1024
            tmp_path.unlink(missing_ok=True)
            comprimido.unlink(missing_ok=True)
            raise HTTPException(
                413,
                f"Incluso comprimido el audio pesa {mb:.1f} MB (la llamada es muy larga). "
                "Recortalo o dividilo en partes.",
            )
        archivo_a_enviar = comprimido

    client = get_client()
    modelo_efectivo = modelo_usado
    nota = ""
    try:
        t0 = time.perf_counter()
        if modelo_usado == MODELO_DIARIZE:
            try:
                # Diarización real por voz. Las etiquetas vienen como 'Hablante 1/2'.
                texto = transcribir_diarizado(client, archivo_a_enviar)
                if quiere_diarizar and texto.strip():
                    texto = mapear_roles(client, texto)
            except Exception as e:  # noqa: BLE001
                if not es_error_duracion(e):
                    raise
                # Audio más largo que el límite del modelo de diarización (~23 min):
                # caemos a whisper-1 con identificación de interlocutores por texto.
                modelo_efectivo = "whisper-1"
                nota = ("El audio supera el límite del modelo de diarización (~23 min). "
                        "Se transcribió con whisper-1 y los interlocutores se identificaron por texto.")
                texto = transcribir_plano(client, archivo_a_enviar, "whisper-1")
                if quiere_diarizar and texto.strip():
                    texto = etiquetar_interlocutores(client, texto)
        else:
            texto = transcribir_plano(client, archivo_a_enviar, modelo_usado)
            # Modelos sin diarización: inferimos los turnos a partir del texto.
            if quiere_diarizar and texto.strip():
                texto = etiquetar_interlocutores(client, texto)
        segundos = round(time.perf_counter() - t0, 1)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"Error al transcribir: {e}")
    finally:
        tmp_path.unlink(missing_ok=True)
        if comprimido is not None:
            comprimido.unlink(missing_ok=True)

    return {
        "transcripcion": texto,
        "modelo": modelo_efectivo,
        "segundos": segundos,
        "comprimido": comprimido is not None,
        "diarizado": quiere_diarizar,
        "nota": nota,
    }


# ---------------------------------------------------------------------------
# Auditoría  (LLM evalúa criterio por criterio)
# ---------------------------------------------------------------------------
class AuditRequest(BaseModel):
    transcripcion: str
    criterios: list[dict]
    modelo: Optional[str] = None


SYSTEM_PROMPT = """Sos un auditor de calidad de llamadas de venta de seguros y servicios de asistencia.
Recibís la transcripción de una llamada y una lista de criterios de auditoría.
Evaluás CADA criterio de forma independiente y devolvés tu análisis en JSON.

Reglas de evaluación:
- Para cada criterio devolvé: "cumple" (true/false), "evidencia" (cita textual MUY breve de la transcripción, máximo ~15 palabras, o "" si no hay) y "observacion" (explicación breve, máximo ~20 palabras). Sé conciso para no generar texto de más.
- Sé equilibrado, no excesivamente estricto. Interpretá la INTENCIÓN del agente y del cliente, no solo coincidencias literales de palabras.
- Aceptá variantes válidas de un mismo hecho. Ejemplo: un número de tarjeta dictado en bloques, dígito por dígito, o donde el agente dice unos dígitos y el cliente completa el resto, todos cuentan como cumplido.
- Distinguí los roles: identificá quién habla (agente vs. cliente) por el contexto. La aceptación del producto debe provenir del CLIENTE.
- Si la transcripción no contiene evidencia suficiente sobre un criterio, marcá "cumple": false y explicalo en la observación.

Devolvé EXCLUSIVAMENTE un objeto JSON con esta forma:
{"resultados": [{"id": "<id del criterio>", "cumple": true, "evidencia": "...", "observacion": "..."}, ...]}
Incluí un objeto por cada criterio recibido, usando el mismo "id"."""


@app.post("/api/audit")
def audit(req: AuditRequest):
    if not req.transcripcion.strip():
        raise HTTPException(400, "La transcripción está vacía.")
    if not req.criterios:
        raise HTTPException(400, "No se enviaron criterios.")

    criterios_txt = "\n".join(
        f'- id: {c["id"]} | [{c.get("tipo","complementario")}] {c.get("nombre","")}: {c.get("criterio","")}'
        for c in req.criterios
    )
    user_prompt = (
        f"CRITERIOS A EVALUAR:\n{criterios_txt}\n\n"
        f"TRANSCRIPCIÓN DE LA LLAMADA:\n{req.transcripcion}"
    )

    modelo_usado = (req.modelo or "").strip() or MODEL_EVALUACION

    # Techo de tokens de salida, proporcional a la cantidad de criterios
    # (con holgura para el JSON de cada uno). Evita respuestas innecesariamente largas.
    max_salida = 200 + 150 * len(req.criterios)

    client = get_client()
    usage = None
    try:
        resp = client.chat.completions.create(
            model=modelo_usado,
            temperature=0,
            max_tokens=max_salida,
            response_format={"type": "json_object"},
            messages=[
                # El prompt de sistema (constante) va primero: habilita el prompt caching
                # de OpenAI sobre el prefijo estable cuando se auditan varias llamadas.
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        )
        data = json.loads(resp.choices[0].message.content)
        usage = resp.usage
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"Error al evaluar con el LLM: {e}")

    resultados_llm = {
        r.get("id"): r for r in data.get("resultados", []) if isinstance(r, dict) and r.get("id")
    }

    # --- Lógica de dictamen (replica el MVP del PFI) ---
    detalle = []
    peso_total = 0
    peso_cumplido = 0
    hay_obligatorio_incumplido = False

    for c in req.criterios:
        r = resultados_llm.get(c["id"], {})
        cumple = bool(r.get("cumple", False))
        peso = float(c.get("peso", 1))
        es_obligatorio = c.get("tipo", "complementario") == "obligatorio"

        peso_total += peso
        if cumple:
            peso_cumplido += peso
        elif es_obligatorio:
            hay_obligatorio_incumplido = True

        detalle.append(
            {
                "id": c["id"],
                "categoria": c.get("categoria", ""),
                "nombre": c.get("nombre", ""),
                "tipo": c.get("tipo", "complementario"),
                "peso": peso,
                "cumple": cumple,
                "evidencia": r.get("evidencia", ""),
                "observacion": r.get("observacion", ""),
            }
        )

    score = round(100 * peso_cumplido / peso_total, 1) if peso_total else 0.0

    if hay_obligatorio_incumplido:
        estado = "RECHAZADA"
        motivo = "Se incumplió al menos un criterio obligatorio (hard stop)."
    elif score >= UMBRAL_APROBACION:
        estado = "APROBADA"
        motivo = f"Todos los criterios obligatorios se cumplen y el score ({score}) supera el umbral ({UMBRAL_APROBACION})."
    else:
        estado = "RECHAZADA"
        motivo = f"Criterios obligatorios cumplidos, pero el score ({score}) no alcanza el umbral ({UMBRAL_APROBACION})."

    resultado = {
        "estado": estado,
        "motivo": motivo,
        "score": score,
        "umbral": UMBRAL_APROBACION,
        "modelo": modelo_usado,
        "tokens": {
            "entrada": usage.prompt_tokens,
            "salida": usage.completion_tokens,
            "total": usage.total_tokens,
        } if usage else None,
        "criterios": detalle,
    }

    # Persistencia simple (igual que el PFI: se guarda para análisis posterior).
    DATA_DIR.mkdir(exist_ok=True)
    (DATA_DIR / f"auditoria_{uuid.uuid4().hex}.json").write_text(
        json.dumps({"transcripcion": req.transcripcion, "resultado": resultado}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return JSONResponse(resultado)


# ---------------------------------------------------------------------------
# Frontend
# ---------------------------------------------------------------------------
@app.get("/")
def index():
    return FileResponse(BASE_DIR / "static" / "index.html")


app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
