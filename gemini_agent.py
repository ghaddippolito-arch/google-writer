"""
Módulo para interactuar con la API de Gemini utilizando google-genai SDK y búsqueda web en tiempo real.
Soporta modelos activos (gemini-3.1-flash-lite, gemini-3-flash-preview, gemini-3.5-flash, gemini-3.8-flash)
con búsqueda web en vivo en tiempo real (vía ddgs y Google Search Grounding), precisión de calendario y fechas,
citas E-E-A-T naturales integradas para SEO/GEO y limpieza estructural del Markdown resultante.
"""

import os
import re
import json
import calendar
from datetime import datetime, date, timedelta
from typing import Dict, Any, List, Optional, Tuple
from google import genai
from google.genai import types


SPANISH_WEEKDAYS = [
    "Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"
]
SPANISH_WEEKDAYS_SHORT = [
    "Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"
]
SPANISH_MONTHS = [
    "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
    "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"
]

CALENDAR_KEYWORDS_RE = re.compile(
    r"\b(feriados?|calendario|puentes?|no\s+laborables?|asuetos?|festivos?|"
    r"fines\s+de\s+semana\s+largos?|semana\s+santa|carnaval|fechas\s+especiales|"
    r"holidays?|calendar)\b",
    re.IGNORECASE,
)

# Límites recomendados SEO / GEO para Google SERP
MAX_META_TITLE_CHARS = 60
MIN_META_TITLE_CHARS = 42
MAX_META_TITLE_PX = 580

MAX_META_DESC_CHARS = 155
MIN_META_DESC_CHARS = 120
MAX_META_DESC_PX = 920

# Palabras inconclusas con las que JAMÁS puede terminar un Metatitle o frase truncada
DANGLING_END_WORDS = {
    "a", "al", "ante", "bajo", "cabe", "como", "cómo", "con", "contra", "cual", "cuál",
    "cuando", "cuándo", "de", "del", "desde", "donde", "dónde", "durante", "e", "el",
    "en", "entre", "es", "esta", "está", "este", "estos", "estas", "guía", "guia",
    "completa", "completo", "hacia", "hasta", "la", "las", "lo", "los", "más", "mas",
    "mediante", "mi", "mis", "muy", "ni", "no", "o", "para", "pero", "por", "qué",
    "que", "quien", "quién", "se", "según", "segun", "sin", "so", "sobre", "su", "sus",
    "tan", "todo", "todos", "toda", "todas", "tras", "tu", "tus", "u", "un", "una",
    "unas", "unos", "versus", "vs", "y",
    "the", "of", "for", "to", "in", "on", "with", "and", "or", "by", "from", "at", "an",
    "your", "our", "how", "what", "best", "complete", "guide", "em", "com", "dos", "das",
    "do", "da", "os", "as", "um", "uma", "pour", "avec", "dans", "les", "des", "du", "per",
}


def is_complete_seo_title(title: str) -> bool:
    """
    Verifica que un Metatitle tenga sentido cerrado y no esté cortado a mitad de frase
    (no termine en preposiciones, artículos, conectores ni puntuación abierta).
    """
    if not title or not title.strip():
        return False
    clean = title.strip()
    if clean[-1] in (":", ";", ",", "-", "–", "—", "|", "/", "(", "[", "¿", "¡"):
        return False
    tokens = re.findall(r"[\wáéíóúÁÉÍÓÚñÑüÜ]+", clean)
    if len(tokens) < 4:
        return False
    last_word = tokens[-1].lower()
    if last_word in DANGLING_END_WORDS:
        return False
    # Detectar patrón típico truncado ": Guía completa" / ": Todo sobre" sin objeto
    lower_clean = clean.lower()
    bad_suffixes = (
        ": guía completa", ": guia completa", ": todo sobre", ": todo lo que",
        ": cómo", ": como", ": mejores", ": los mejores", ": las mejores",
    )
    if any(lower_clean.endswith(bs) for bs in bad_suffixes):
        return False
    return True


def estimate_serp_pixels(text: str, font_size_px: int = 20) -> int:
    """
    Calcula el ancho estimado en píxeles en Google SERP (tipografía Arial proporcional).
    - Title en Google Desktop: ~20px Arial (límite seguro: <= 580px, máx. truncamiento ~600px).
    - Meta Description en Google Desktop: ~14px Arial (límite seguro: <= 920px).
    """
    if not text:
        return 0

    scale = font_size_px / 20.0
    narrow_chars = set("ilj!.,:;'| ")
    semi_narrow_chars = set("tfr-()[]{}/\\\"")
    compact_lower_chars = set("sczvxykJ1")
    wide_lower_chars = set("mw")
    wide_upper_chars = set("MWGOQ@%&")

    total_px = 0.0
    for ch in text:
        if ch in narrow_chars:
            w = 5.0
        elif ch in semi_narrow_chars:
            w = 6.3
        elif ch in compact_lower_chars:
            w = 10.0
        elif ch in wide_upper_chars:
            w = 16.8
        elif ch in wide_lower_chars:
            w = 16.0
        elif ch.isupper():
            w = 13.2
        elif ch.isdigit():
            w = 11.1
        else:
            w = 11.0
        total_px += w * scale

    return int(round(total_px))


def extract_and_strip_seo_metadata(raw_text: str) -> Tuple[str, str, str]:
    """
    Extrae META_TITLE y META_DESCRIPTION del inicio o final de la respuesta del modelo
    y los elimina por completo del cuerpo Markdown del artículo para no contaminar el texto.
    Retorna (clean_body_markdown, meta_title, meta_description).
    """
    if not raw_text:
        return "", "", ""

    text = raw_text.strip()
    fence_match = re.match(r"^```(?:markdown|md)?\s*\n([\s\S]*?)\n```\s*$", text, re.IGNORECASE)
    if fence_match:
        text = fence_match.group(1).strip()

    meta_title = ""
    meta_desc = ""
    kept_lines: List[str] = []

    mt_re = re.compile(
        r"^\s*(?:[-*#>]+\s*)?(?:\*\*)?META[_\s-]?TITLE(?:\*\*)?\s*:\s*(.+)$",
        re.IGNORECASE,
    )
    md_re = re.compile(
        r"^\s*(?:[-*#>]+\s*)?(?:\*\*)?META[_\s-]?DESCRIPTION(?:\*\*)?\s*:\s*(.+)$",
        re.IGNORECASE,
    )

    for line in text.replace("\r\n", "\n").split("\n"):
        m_title = mt_re.match(line)
        if m_title and not meta_title:
            val = m_title.group(1).strip().strip('"').strip("'").strip("*").strip()
            meta_title = val
            continue

        m_desc = md_re.match(line)
        if m_desc and not meta_desc:
            val = m_desc.group(1).strip().strip('"').strip("'").strip("*").strip()
            meta_desc = val
            continue

        kept_lines.append(line)

    return "\n".join(kept_lines).strip(), meta_title, meta_desc


def _default_cta_for_language(language: str) -> str:
    lang = (language or "Español").lower()
    if "ingl" in lang:
        return "Read the full guide!"
    if "portugu" in lang:
        return "Confira o guia completo!"
    if "franc" in lang:
        return "Consultez le guide complet !"
    if "ital" in lang:
        return "Scopri la guida completa!"
    if "alem" in lang:
        return "Jetzt den kompletten Guide lesen!"
    return "¡Consulta la guía completa aquí!"


def _fallback_clamp_meta_title(candidate: str, fallback_title: str, thematic: str = "") -> str:
    """
    Respaldo determinístico sin truncar frases a la mitad.
    Nunca deja preposiciones o conectores colgando al final (como '... Guía completa para').
    """
    raw = re.sub(r"\s+", " ", (candidate or fallback_title or thematic or "").strip()).strip('"')
    if (
        raw
        and len(raw) <= MAX_META_TITLE_CHARS
        and estimate_serp_pixels(raw, 20) <= MAX_META_TITLE_PX
        and is_complete_seo_title(raw)
    ):
        return raw

    # 1. Si hay separador (: | - –), usar la parte principal izquierda y, si cabe, un cierre semántico corto
    for sep in [": ", " | ", " - ", " – "]:
        if sep in raw:
            parts = raw.split(sep)
            left = parts[0].strip()
            right = sep.join(parts[1:]).strip()
            # Si la parte derecha tiene un sustantivo corto inicial completo, probar conservarlo
            if 22 <= len(left) <= MAX_META_TITLE_CHARS and estimate_serp_pixels(left, 20) <= MAX_META_TITLE_PX:
                is_cal = bool(CALENDAR_KEYWORDS_RE.search(raw) or CALENDAR_KEYWORDS_RE.search(thematic or ""))
                smart_suffixes = (
                    [": Calendario y Puentes", ": Calendario Oficial", ": Fechas Clave"]
                    if is_cal
                    else [": Requisitos y Costos", ": Datos y Consejos", ": Claves de Viaje"]
                )
                for sfx in smart_suffixes:
                    combined = f"{left}{sfx}"
                    if (
                        len(combined) <= MAX_META_TITLE_CHARS
                        and estimate_serp_pixels(combined, 20) <= MAX_META_TITLE_PX
                        and is_complete_seo_title(combined)
                    ):
                        return combined
                if len(left) >= 34 and is_complete_seo_title(left):
                    return left

    # 2. Recortar por palabras eliminando recursivamente conectores finales colgantes
    words = raw.split()
    kept: List[str] = []
    for w in words:
        nxt = " ".join(kept + [w]).strip()
        if len(nxt) <= MAX_META_TITLE_CHARS and estimate_serp_pixels(nxt, 20) <= MAX_META_TITLE_PX:
            kept.append(w)
        else:
            break

    while kept:
        candidate_str = " ".join(kept).rstrip(",;:-–| ")
        if is_complete_seo_title(candidate_str):
            return candidate_str
        kept.pop()

    return raw[:MAX_META_TITLE_CHARS].rstrip(",;:-–| ")


def _fallback_clamp_meta_desc(candidate: str, article_text: str, language: str) -> str:
    """Asegura que la Metadescription respete <=155 chars / <=920px e incluya un CTA final."""
    cta = _default_cta_for_language(language)
    desc = re.sub(r"\s+", " ", (candidate or "").strip()).strip('"')

    if not desc:
        # Construir desde el primer párrafo útil del artículo
        for line in (article_text or "").splitlines():
            st_line = line.strip()
            if st_line and not st_line.startswith("#") and not st_line.startswith("|") and not st_line.startswith(">"):
                clean_p = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", st_line)
                clean_p = re.sub(r"[*_`]", "", clean_p)
                desc = clean_p
                break

    if (
        desc
        and len(desc) <= MAX_META_DESC_CHARS
        and estimate_serp_pixels( desc, 13) <= MAX_META_DESC_PX
    ):
        return desc

    # Reservar espacio para el CTA al final
    max_body_chars = MAX_META_DESC_CHARS - len(cta) - 1
    sentences = re.split(r"(?<=[\.\!\?])\s+", desc)
    base = ""
    for s in sentences:
        s_clean = s.strip()
        if not s_clean:
            continue
        candidate_base = f"{base} {s_clean}".strip()
        full_try = f"{candidate_base} {cta}".strip()
        if len(full_try) <= MAX_META_DESC_CHARS and estimate_serp_pixels(full_try, 13) <= MAX_META_DESC_PX:
            base = candidate_base
        else:
            break

    if not base:
        words = desc.split()
        acc = ""
        for w in words:
            nxt = f"{acc} {w}".strip()
            full_try = f"{nxt.rstrip('.,;:- ')}. {cta}"
            if len(nxt) <= max_body_chars and len(full_try) <= MAX_META_DESC_CHARS and estimate_serp_pixels(full_try, 13) <= MAX_META_DESC_PX:
                acc = nxt
            else:
                break
        base = acc.rstrip(".,;:- ") + "."

    if not base.endswith((".", "!", "?")):
        base += "."
    return f"{base} {cta}".strip()


def ensure_optimal_seo_metadata(
    client: genai.Client,
    model_name: str,
    meta_title: str,
    meta_desc: str,
    article_title: str,
    article_text: str,
    thematic: str,
    country: str,
    language: str,
    target_year: int,
    force_regenerate: bool = False,
) -> Tuple[str, str]:
    """
    Genera o valida el Metatitle (45-60 chars, <=580px, idea 100% completa y cerrada)
    y la Metadescription (125-155 chars, <=920px, valor concreto + CTA persuasivo al final).
    Solicita 3 variantes escalonadas en JSON para elegir siempre una redacción humana
    100% completa dentro del límite exacto de píxeles, sin recortar palabras a mitad de frase.
    """
    title_ok = (
        not force_regenerate
        and bool(meta_title)
        and MIN_META_TITLE_CHARS <= len(meta_title) <= MAX_META_TITLE_CHARS
        and estimate_serp_pixels(meta_title, 20) <= MAX_META_TITLE_PX
        and is_complete_seo_title(meta_title)
    )
    desc_ok = (
        not force_regenerate
        and bool(meta_desc)
        and MIN_META_DESC_CHARS <= len(meta_desc) <= MAX_META_DESC_CHARS
        and estimate_serp_pixels(meta_desc, 13) <= MAX_META_DESC_PX
        and not meta_desc.lower().startswith("el año ")
    )

    if title_ok and desc_ok:
        return meta_title, meta_desc

    refine_prompt = f"""
Eres un especialista sénior en SEO On-Page, CTR en Google SERP y GEO (Generative Engine Optimization).
Genera 3 opciones escalonadas de Metatitle y Metadescription para el siguiente artículo:

- Temática exacta: {thematic}
- Título H1 del artículo: {article_title}
- País de la audiencia: {country}
- Idioma: {language}
- Año objetivo: {target_year}

REGLAS CRÍTICAS PARA UN METATITLE PERFECTO:
1. SENTIDO 100% COMPLETO Y CERRADO: Cada Metatitle debe ser un titular autónomo, natural y gramaticalmente completo. PROHIBIDO cortar frases o terminar en preposiciones/conectores ("...para", "...de", "...con") y PROHIBIDO usar muletillas vacías como "Guía completa para...".
2. KEYWORD + VALOR ESPECÍFICO DE ALTO CTR: Coloca la palabra clave principal y año al inicio y suma el gancho concreto que busca el usuario.
   - Ejemplo EXCELENTE (56 chars): "Feriados 2027 en Argentina: Calendario Oficial y Puentes"
   - Ejemplo EXCELENTE (55 chars): "Feriados Nacionales 2027 Argentina: Fechas y Fin Largos" -> mejor aún: "Feriados Nacionales 2027 Argentina: Calendario y Puentes" (56 chars)
   - Ejemplo PROHIBIDO (inconcluso/genérico): "Feriados Nacionales 2027 en Argentina: Guía completa para"
3. LONGITUD ESCALONADA EN LAS 3 OPCIONES (para garantizar encaje exacto en píxeles):
   - Opción 1: entre 52 y 58 caracteres (máx. absoluto 60 caracteres).
   - Opción 2: entre 47 y 54 caracteres.
   - Opción 3: entre 42 y 49 caracteres.

REGLAS CRÍTICAS PARA UNA METADESCRIPTION PERFECTA:
1. RESPUESTA DIRECTA DE VALOR (NO COPIES LA INTRODUCCIÓN): Prohibido empezar con frases genéricas como "El año 2027 se perfila como...". Ve directo a los datos concretos que incluye el artículo (ej. "Conoce todos los feriados nacionales 2027 en Argentina: calendario oficial, puentes turísticos, fines de semana largos y días no laborables. ¡Planifica tu viaje hoy!").
2. CTA OBLIGATORIO AL FINAL: Termina siempre con un llamado a la acción persuasivo y natural acorde al tema (ej. "¡Consulta el calendario completo!", "¡Organiza tus escapadas hoy!", "¡Revisa todas las fechas aquí!").
3. LONGITUD ESCALONADA EN LAS 3 OPCIONES:
   - Opción 1: entre 140 y 153 caracteres (máx. absoluto 155 caracteres).
   - Opción 2: entre 130 y 144 caracteres.
   - Opción 3: entre 120 y 134 caracteres.

Responde ÚNICAMENTE con un objeto JSON válido con esta estructura exacta:
{{
  "candidates": [
    {{"meta_title": "...", "meta_description": "..."}},
    {{"meta_title": "...", "meta_description": "..."}},
    {{"meta_title": "...", "meta_description": "..."}}
  ]
}}
""".strip()

    mt_candidates: List[str] = []
    md_candidates: List[str] = []
    if title_ok:
        mt_candidates.append(meta_title)
    if desc_ok:
        md_candidates.append(meta_desc)

    models_try = [model_name, "gemini-3.1-flash-lite", "gemini-3-flash-preview"]
    seen_m = set()
    for m_try in models_try:
        if not m_try or m_try in seen_m:
            continue
        seen_m.add(m_try)
        try:
            cfg = types.GenerateContentConfig(
                temperature=0.35,
                max_output_tokens=500,
                response_mime_type="application/json",
            )
            resp = client.models.generate_content(
                model=m_try,
                contents=refine_prompt,
                config=cfg,
            )
            raw_json = (resp.text or "").strip()
            raw_json = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_json, flags=re.IGNORECASE).strip()
            parsed = json.loads(raw_json)
            for item in parsed.get("candidates", []):
                if isinstance(item, dict):
                    c_mt = str(item.get("meta_title", "")).strip().strip('"')
                    c_md = str(item.get("meta_description", "")).strip().strip('"')
                    if c_mt:
                        mt_candidates.append(c_mt)
                    if c_md:
                        md_candidates.append(c_md)
            if mt_candidates and md_candidates:
                break
        except Exception as e_ref:
            print(f"[META] Intento JSON en '{m_try}' omitido: {e_ref}", flush=True)
            continue

    # Seleccionar el mejor Metatitle 100% completo y dentro de límites de caracteres y píxeles
    best_title = ""
    best_title_score = -1
    for c_mt in mt_candidates:
        c_clean = re.sub(r"\s+", " ", c_mt).strip()
        px = estimate_serp_pixels(c_clean, 20)
        if 38 <= len(c_clean) <= MAX_META_TITLE_CHARS and px <= MAX_META_TITLE_PX and is_complete_seo_title(c_clean):
            # Priorizar el punto dulce entre 48 y 58 caracteres
            score = 100 - abs(54 - len(c_clean))
            if score > best_title_score:
                best_title_score = score
                best_title = c_clean

    # Seleccionar la mejor Metadescription dentro de límites de caracteres y píxeles
    best_desc = ""
    best_desc_score = -1
    for c_md in md_candidates:
        c_clean = re.sub(r"\s+", " ", c_md).strip()
        px = estimate_serp_pixels(c_clean, 13)
        if 115 <= len(c_clean) <= MAX_META_DESC_CHARS and px <= MAX_META_DESC_PX and c_clean[-1:] in (".", "!", "?"):
            score = 100 - abs(145 - len(c_clean))
            if score > best_desc_score:
                best_desc_score = score
                best_desc = c_clean

    final_title = best_title or _fallback_clamp_meta_title(
        mt_candidates[0] if mt_candidates else meta_title,
        article_title,
        thematic=thematic,
    )
    final_desc = best_desc or _fallback_clamp_meta_desc(
        md_candidates[0] if md_candidates else meta_desc,
        article_text,
        language,
    )
    return final_title, final_desc


def generate_standalone_seo_metadata(
    api_key: str,
    article_title: str,
    article_text: str,
    thematic: str,
    country: str = "Argentina",
    language: str = "Español",
    model_name: str = "gemini-3.1-flash-lite",
) -> Tuple[str, str]:
    """
    Genera o regenera de forma independiente un Metatitle y una Metadescription
    perfectos con Gemini (útil tanto para el botón 'Regenerar Metadatos' como
    para actualizar artículos antiguos guardados en Memoria).
    """
    if not api_key or not api_key.strip():
        return (
            _fallback_clamp_meta_title("", article_title, thematic=thematic),
            _fallback_clamp_meta_desc("", article_text, language),
        )
    client = genai.Client(api_key=api_key.strip())
    target_year = extract_target_year(thematic or article_title, datetime.now().year)
    return ensure_optimal_seo_metadata(
        client=client,
        model_name=model_name,
        meta_title="",
        meta_desc="",
        article_title=article_title,
        article_text=article_text,
        thematic=thematic or article_title,
        country=country,
        language=language,
        target_year=target_year,
        force_regenerate=True,
    )


def extract_target_year(thematic: str, default_year: int) -> int:
    """
    Detecta si la temática especifica un año objetivo explícito (ej. 2027).
    Si no se menciona ninguno, retorna el año actual por defecto.
    """
    matches = re.findall(r"\b(202[5-9]|203[0-5])\b", thematic or "")
    if matches:
        # Priorizar el año futuro o específico mencionado en la temática
        years = [int(y) for y in matches]
        for y in years:
            if y != default_year:
                return y
        return years[0]
    return default_year


def compute_easter_sunday(year: int) -> date:
    """
    Calcula la fecha exacta del Domingo de Pascua en el calendario gregoriano
    mediante el algoritmo astronómico de Meeus/Jones/Butcher.
    """
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def build_calendar_reference(year: int) -> str:
    """
    Construye una referencia exacta del calendario gregoriano para el año indicado
    (incluyendo fechas móviles exactas de Carnaval y Semana Santa y el día de la semana
    exacto de cada fecha del año) para evitar errores de cálculo de días en el modelo.
    """
    easter = compute_easter_sunday(year)
    carnival_mon = easter - timedelta(days=48)
    carnival_tue = easter - timedelta(days=47)
    holy_thu = easter - timedelta(days=3)
    good_fri = easter - timedelta(days=2)

    def fmt_date(d: date) -> str:
        wd = SPANISH_WEEKDAYS[d.weekday()]
        m_name = SPANISH_MONTHS[d.month - 1].lower()
        return f"{wd} {d.day} de {m_name} de {d.year}"

    lines = [
        f"### 📅 REFERENCIA EXACTA DEL CALENDARIO GREGORIANO {year} (VERIFICADA MATEMÁTICAMENTE):",
        "Usa estrictamente estos días de la semana exactos para cada fecha; NO adivines días de la semana:",
        f"- **Lunes de Carnaval {year}:** {fmt_date(carnival_mon)}",
        f"- **Martes de Carnaval {year}:** {fmt_date(carnival_tue)}",
        f"- **Jueves Santo {year}:** {fmt_date(holy_thu)}",
        f"- **Viernes Santo {year}:** {fmt_date(good_fri)}",
        f"- **Domingo de Pascua {year}:** {fmt_date(easter)}",
        f"\n**Mapa completo de días de la semana en {year}:**",
    ]

    for month_idx in range(1, 13):
        _, num_days = calendar.monthrange(year, month_idx)
        month_name = SPANISH_MONTHS[month_idx - 1]
        day_entries = []
        for day_num in range(1, num_days + 1):
            wd_short = SPANISH_WEEKDAYS_SHORT[date(year, month_idx, day_num).weekday()]
            day_entries.append(f"{day_num}:{wd_short}")
        lines.append(f"- **{month_name} {year}:** " + " ".join(day_entries))

    return "\n".join(lines)


def fetch_live_web_sources(
    thematic: str,
    subcategory: str,
    country: str,
    year: int
) -> Tuple[List[Dict[str, str]], List[str]]:
    """
    Realiza búsquedas web en vivo adaptadas a la intención real y al año objetivo de la temática.
    Retorna una lista de fuentes con título, url y snippet, junto con las consultas ejecutadas.
    """
    target_year = extract_target_year(thematic, year)
    is_calendar_topic = bool(
        CALENDAR_KEYWORDS_RE.search(thematic or "")
        or CALENDAR_KEYWORDS_RE.search(subcategory or "")
    )

    STOPWORDS = {
        "de", "del", "la", "las", "el", "los", "en", "con", "todos", "todas",
        "todo", "toda", "para", "por", "un", "una", "unos", "unas", "y", "e",
        "o", "u", "que", "como", "sobre", "guia", "guía", "the", "and", "for", "with"
    }
    raw_words = re.sub(r"[^\w\sáéíóúÁÉÍÓÚñÑüÜ]", " ", thematic).split()
    kw_words = [w for w in raw_words if w.lower() not in STOPWORDS]
    if not kw_words:
        kw_words = raw_words

    concise_thematic = " ".join(kw_words[:7])
    core_thematic = " ".join(kw_words[:5])

    country_clean = "" if not country or "Global" in country else country.strip()
    country_in_concise = bool(country_clean and country_clean.lower() in concise_thematic.lower())
    country_in_core = bool(country_clean and country_clean.lower() in core_thematic.lower())
    year_in_concise = str(target_year) in concise_thematic
    year_in_core = str(target_year) in core_thematic

    raw_queries: List[str] = []
    if is_calendar_topic:
        q1_parts = [
            concise_thematic,
            "" if country_in_concise else country_clean,
            "" if year_in_concise else str(target_year),
        ]
        raw_queries.append(" ".join(p for p in q1_parts if p))

        target_country = country_clean or ""
        raw_queries.append(
            f"feriados {target_country} {target_year} calendario oficial inamovibles trasladables".strip()
        )
        raw_queries.append(
            f"fines de semana largos feriados puente {target_country} {target_year}".strip()
        )
    else:
        q1 = " ".join(
            p for p in [concise_thematic, "" if country_in_concise else country_clean, "" if year_in_concise else str(target_year)] if p
        )
        q2 = " ".join(
            p for p in [core_thematic, subcategory, "" if country_in_core else country_clean, "" if year_in_core else str(target_year)] if p
        )
        q3 = " ".join(
            p for p in [core_thematic, "oficial", "" if country_in_core else country_clean, "" if year_in_core else str(target_year)] if p
        )
        raw_queries.extend([q1, q2, q3])

    # Deduplicar consultas limpiando espacios múltiples
    queries: List[str] = []
    for rq in raw_queries:
        norm_q = re.sub(r"\s+", " ", rq).strip()
        if norm_q and norm_q not in queries:
            queries.append(norm_q)

    sources: List[Dict[str, str]] = []
    executed_queries: List[str] = []
    seen_urls = set()

    try:
        from ddgs import DDGS
        ddgs = DDGS()
        for q in queries:
            try:
                executed_queries.append(q)
                results = list(ddgs.text(q, max_results=5))
                for item in results:
                    url = item.get("href") or item.get("url")
                    title = item.get("title") or "Fuente oficial"
                    body = item.get("body") or item.get("snippet") or ""
                    if url and url.startswith("http") and url not in seen_urls:
                        if not any(banned in url for banned in ["duckduckgo.com", "google.com/search", "bing.com"]):
                            seen_urls.add(url)
                            sources.append({
                                "title": title.strip(),
                                "url": url.strip(),
                                "snippet": body.strip()[:420]
                            })
            except Exception as e_query:
                print(f"[SEARCH] Consulta '{q}' omitida: {e_query}", flush=True)
                continue
    except Exception as e_ddg:
        print(f"[SEARCH] Error al inicializar búsqueda en vivo: {e_ddg}", flush=True)

    return sources, executed_queries


def normalize_markdown_structure(markdown_text: str) -> str:
    """
    Normaliza saltos de línea alrededor de encabezados, listas y tablas Markdown
    para que tanto Streamlit como la conversión HTML y Google Docs rendericen
    todas las tablas, listas y bloques sin romper párrafos.
    """
    if not markdown_text:
        return ""

    text = markdown_text.strip()

    # Eliminar bloques de código envolventes ```markdown ... ``` si el modelo los incluyó por error
    fence_match = re.match(r"^```(?:markdown|md)?\s*\n([\s\S]*?)\n```\s*$", text, re.IGNORECASE)
    if fence_match:
        text = fence_match.group(1).strip()

    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: List[str] = []

    def is_table_line(s: str) -> bool:
        st_line = s.strip()
        return st_line.startswith("|") and st_line.count("|") >= 2

    def is_list_line(s: str) -> bool:
        return bool(re.match(r"^\s*(?:[-*+]\s+|\d+\.\s+)", s))

    def is_heading_line(s: str) -> bool:
        return bool(re.match(r"^#{1,6}\s+", s.strip()))

    def is_blockquote_line(s: str) -> bool:
        return s.strip().startswith(">")

    for i, line in enumerate(lines):
        prev = out[-1] if out else ""
        prev_nonempty = prev.strip() != ""

        if prev_nonempty:
            # Asegurar línea en blanco antes de encabezados
            if is_heading_line(line):
                out.append("")
            # Asegurar línea en blanco antes del inicio de una tabla Markdown
            elif is_table_line(line) and not is_table_line(prev):
                out.append("")
            # Asegurar línea en blanco después del final de una tabla Markdown
            elif not is_table_line(line) and line.strip() != "" and is_table_line(prev):
                out.append("")
            # Asegurar línea en blanco antes del inicio de una lista
            elif is_list_line(line) and not is_list_line(prev) and not is_heading_line(prev):
                out.append("")
            # Asegurar línea en blanco antes de un blockquote
            elif is_blockquote_line(line) and not is_blockquote_line(prev):
                out.append("")

        out.append(line)

    cleaned = "\n".join(out)
    # Colapsar 3 o más saltos de línea consecutivos a máximo 2
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned


def clean_generated_markdown(markdown_text: str) -> str:
    """
    Aplica salvaguardas editoriales sobre el Markdown generado:
    1. Elimina prefijos explícitos tipo 'Sección 1:', 'Parte 2:', 'Capítulo 1:' en encabezados.
    2. Elimina cualquier bloque o sección explícita de 'Fuentes consultadas' / 'Bibliografía'.
    3. Elimina subtítulos de cierre genéricos como 'Conclusión y Recomendaciones Finales'.
    4. Normaliza el espaciado de tablas, listas y encabezados.
    """
    if not markdown_text:
        return ""

    text = normalize_markdown_structure(markdown_text)
    lines = text.split("\n")
    filtered_lines: List[str] = []

    section_prefix_re = re.compile(
        r"^(#{1,6}\s+)(?:Secci[oó]n|Parte|Bloque|Cap[ií]tulo|Apartado)\s*\d+(?:\.\d+)?\s*[:\.\-–—]\s*(.+)$",
        re.IGNORECASE,
    )
    sources_heading_re = re.compile(
        r"^#{1,6}\s*(?:🌐\s*|🔗\s*|📚\s*)?(?:Fuentes(?:\s+y\s+enlaces)?(?:\s+oficiales)?(?:\s+consultad[oa]s)?|"
        r"Referencias(?:\s+oficiales|\s+bibliogr[aá]ficas)?|Bibliograf[ií]a|Enlaces\s+oficiales\s+consultados)"
        r"(?:\s*\(\d{4}\))?\s*:?\s*$",
        re.IGNORECASE,
    )
    conclusion_heading_re = re.compile(
        r"^#{1,6}\s*(?:Conclusi[oó]n(?:\s+y\s+recomendaciones(?:\s+finales)?)?|"
        r"Recomendaciones\s+finales|Reflexi[oó]n\s+final|Palabras\s+finales|En\s+conclusi[oó]n|"
        r"Cierre\s+y\s+recomendaciones)\s*:?\s*$",
        re.IGNORECASE,
    )
    explicit_sources_para_re = re.compile(
        r"^(?:\*\*)?(?:Fuentes(?:\s+consultadas|\s+oficiales)?|Referencias)(?:\*\*)?\s*:\s+",
        re.IGNORECASE,
    )

    skipping_block = False
    skip_level = 0

    for line in lines:
        stripped = line.strip()
        heading_match = re.match(r"^(#{1,6})\s+", stripped)

        if skipping_block:
            if heading_match:
                curr_level = len(heading_match.group(1))
                if curr_level <= skip_level:
                    skipping_block = False
                else:
                    continue
            else:
                continue

        # 1. Omitir sección explícita de Fuentes si el modelo la generó
        if sources_heading_re.match(stripped):
            skipping_block = True
            skip_level = len(heading_match.group(1)) if heading_match else 2
            continue

        # 2. Omitir sección/subtítulo de Conclusión y Recomendaciones Finales
        if conclusion_heading_re.match(stripped):
            skipping_block = True
            skip_level = len(heading_match.group(1)) if heading_match else 2
            continue

        # 3. Omitir párrafo suelto de "Fuentes consultadas: ..."
        if explicit_sources_para_re.match(stripped):
            continue

        # 4. Limpiar prefijo "Sección X:" de cualquier encabezado conservando el subtítulo real
        sec_m = section_prefix_re.match(stripped)
        if sec_m:
            hashes, rest = sec_m.group(1), sec_m.group(2).strip()
            if rest:
                rest = rest[0].upper() + rest[1:]
                filtered_lines.append(f"{hashes}{rest}")
                continue

        filtered_lines.append(line)

    return normalize_markdown_structure("\n".join(filtered_lines))


def build_prompt(
    thematic: str,
    language: str,
    country: str,
    category: str,
    subcategory: str,
    live_sources: Optional[List[Dict[str, str]]] = None,
    current_year: Optional[int] = None
) -> str:
    """
    Construye un prompt editorial avanzado para generar artículos de +1500 palabras
    siguiendo Google Helpful Content, E-E-A-T, SEO y GEO (Generative Engine Optimization).
    """
    if current_year is None:
        current_year = datetime.now().year

    target_year = extract_target_year(thematic, current_year)
    is_calendar_topic = bool(
        CALENDAR_KEYWORDS_RE.search(thematic or "")
        or CALENDAR_KEYWORDS_RE.search(subcategory or "")
    )
    is_assistance_topic = (
        "asistencia" in (category or "").lower()
        or "assist card" in (subcategory or "").lower()
        or "salud" in (subcategory or "").lower()
        or "asistencia" in (thematic or "").lower()
    )

    # Bloque de referencia matemática del calendario si el artículo involucra fechas/feriados/calendario
    calendar_block = ""
    if is_calendar_topic:
        calendar_block = "\n---\n\n" + build_calendar_reference(target_year) + "\n"

    # Bloque de fuentes web verificadas
    sources_context = ""
    if live_sources and len(live_sources) > 0:
        sources_context = f"### 🔍 DATOS Y FUENTES OFICIALES VERIFICADAS EN TIEMPO REAL ({target_year}):\n"
        for idx, s in enumerate(live_sources[:10], 1):
            sources_context += (
                f"{idx}. **{s['title']}**\n"
                f"   - URL verificada: {s['url']}\n"
                f"   - Extracto: {s.get('snippet', '')}\n"
            )
    else:
        sources_context = (
            "### 🔍 FUENTES OFICIALES A UTILIZAR:\n"
            "Utiliza portales gubernamentales oficiales (.gob / .gov), textos de leyes vigentes, "
            "ministerios de turismo o interior, organismos migratorios y entidades oficiales reconocidas."
        )

    # Instrucciones específicas de tablas y exhaustividad según intención
    is_argentina = "argentina" in (country or "").lower() or "argentina" in (thematic or "").lower()
    argentina_checklist = (
        f"\n   - **LISTA DE CONTROL OBLIGATORIA PARA ARGENTINA ({target_year} - Ley 27.399 y Decreto 614/2025):** "
        f"La tabla cronológica principal DEBE incluir sin excepción cada una de estas fechas verificando su día exacto en el mapa {target_year}: "
        f"1 de enero (Año Nuevo - inamovible), Lunes y Martes de Carnaval (inamovibles), "
        f"24 de marzo (Día Nacional de la Memoria por la Verdad y la Justicia - inamovible), "
        f"Jueves Santo (día no laborable) y Viernes Santo (inamovible), "
        f"2 de abril (Día del Veterano y de los Caídos en la Guerra de Malvinas - inamovible), "
        f"24 de abril (Día de Acción por la Tolerancia y el Respeto entre los Pueblos - día no laborable), "
        f"1 de mayo (Día del Trabajador - inamovible), "
        f"25 de mayo (Día de la Revolución de Mayo - inamovible), "
        f"17 de junio (Paso a la Inmortalidad del Gral. Martín Miguel de Güemes - trasladable: martes/miércoles pasa al lunes anterior; jueves/viernes pasa al lunes siguiente), "
        f"20 de junio (Paso a la Inmortalidad del Gral. Manuel Belgrano - inamovible), "
        f"9 de julio (Día de la Independencia - inamovible), "
        f"17 de agosto (Paso a la Inmortalidad del Gral. José de San Martín - trasladable), "
        f"12 de octubre (Día del Respeto a la Diversidad Cultural - trasladable), "
        f"20 de noviembre (Día de la Soberanía Nacional - trasladable; contemplando también el Decreto 614/2025 cuando cae en sábado o domingo), "
        f"8 de diciembre (Inmaculada Concepción de María - inamovible) y "
        f"25 de diciembre (Navidad - inamovible), además de explicar los días no laborables para las comunidades judía (Pésaj, Rosh Hashaná, Iom Kipur) e islámica, los asuetos administrativos habituales (24 y 31 de diciembre) y la facultad de Jefatura de Gabinete de fijar hasta 3 días con fines turísticos / puente en lunes o viernes."
        if is_argentina
        else ""
    )

    if is_calendar_topic:
        table_and_completeness_rules = f"""
### 📊 REGLA CRÍTICA DE EXHAUSTIVIDAD Y TABLAS PARA CALENDARIOS / FERIADOS ({target_year}):
1. **TABLA PRINCIPAL COMPLETA Y OBLIGATORIA:** Tu primera sección principal H2 DEBE incluir el **calendario completo de enero a diciembre de {target_year} en formato Tabla Markdown** (`| Fecha | Día de la semana | Conmemoración / Motivo | Categoría legal | Impacto / Fin de semana largo |`).
2. **100% DE LOS FERIADOS DEL AÑO (PROHIBIDO OMITIR FECHAS):**
   - Está **TERMINANTEMENTE PROHIBIDO** resumir dando solo 2 o 3 ejemplos. Debes listar **ABSOLUTAMENTE TODOS** los feriados nacionales de enero a diciembre de {target_year} correspondientes a {country if 'Global' not in country else 'la jurisdicción solicitada'}.
   - Incluye todos los **feriados inamovibles**, todos los **feriados trasladables** (indicando con exactitud qué día caen originalmente en {target_year} y a qué fecha se trasladan según la ley vigente), los **feriados puente / con fines turísticos** (distinguiendo con rigor periodístico cuáles están confirmados por decreto y cuáles son los lunes/viernes candidatos legales cuando un inamovible cae martes o jueves), además de los **días no laborables** y **asuetos** solicitados.{argentina_checklist}
3. **SEGUNDA TABLA MARKDOWN DE FINES DE SEMANA LARGOS:** Presenta en una segunda tabla Markdown específica **todos los fines de semana largos de 3 y 4 días de {target_year}**, indicando fechas exactas de inicio y fin, cantidad de días y motivo.
4. **VERIFICACIÓN ESTRICTA DE DÍAS DE LA SEMANA:** Verifica cada fecha contra el bloque `REFERENCIA EXACTA DEL CALENDARIO GREGORIANO {target_year}` incluido en este prompt para que ningún día de la semana tenga errores.
5. **ENFOQUE 100% PERTINENTE AL TEMA:** No rellenes el artículo con secciones irrelevantes (como trámites de visado, equipaje de aerolíneas o seguros médicos internacionales cuando el tema trata sobre el calendario nacional de feriados). Dedica cada sección H2 a desarrollar a fondo el calendario {target_year}, los traslados, días puente, diferencias laborales/salariales entre feriado nacional, día no laborable y asueto, planificación estratégica de escapadas en cada fin de semana largo y preguntas frecuentes específicas del calendario {target_year}.
"""
    else:
        table_and_completeness_rules = f"""
### 📊 REGLA DE EXHAUSTIVIDAD Y TABLAS MARKDOWN ESTRUCTURADAS:
1. **CUMPLIMIENTO TOTAL DE LA PROMESA DEL TÍTULO:** Cubre de forma completa y exhaustiva todos los elementos solicitados en `"{thematic}"`, sin resumir listados a la mitad ni dejar puntos prometidos sin desarrollar.
2. **TABLAS MARKDOWN DE ALTO VALOR:** Incluye al menos **una tabla Markdown completa, bien estructurada y con datos concretos reales** adaptada directamente a lo que pide la temática (por ejemplo: tabla de costos desglosados, tabla comparativa de requisitos, cronograma/itinerario día por día, comparativa de zonas de alojamiento o calendario climático mes a mes, según corresponda al tema). Nunca insertes tablas genéricas desconectadas de la búsqueda del lector.
"""

    brand_instruction = (
        "- Si resulta útil al hablar de cobertura médica o imprevistos de salud, puedes enlazar de forma natural una sola vez a un servicio reconocido como Assist Card sin tono publicitario invasivo."
        if is_assistance_topic
        else "- NO fuerces menciones ni enlaces repetitivos a marcas comerciales o seguros de viaje si la temática central no lo requiere; prioriza siempre fuentes primarias, gubernamentales y oficiales."
    )

    temporal_focus = (
        f"El año calendario actual es {current_year}, pero el usuario solicita información específica sobre **{target_year}**. "
        f"Enfoca todo el artículo, los subtítulos y las tablas directamente en **{target_year}** sin repetir muletillas como 'Estamos en pleno {current_year}' ni agregar '(Contexto {current_year}-{target_year})' en los subtítulos."
        if target_year != current_year
        else f"Estamos en el año **{current_year}**. Todos los datos, normativas, precios y referencias temporales deben estar estrictamente actualizados a {current_year} (nunca trates 2024 o 2025 como tiempo presente)."
    )

    return f"""
Actúa como un periodista y editor sénior especializado en viajes, turismo y estrategia SEO/GEO (Generative Engine Optimization) con más de 12 años de experiencia redactando para medios digitales líderes.
Tu misión es escribir un artículo exhaustivo, riguroso, ameno y de **MÁS DE 1500 PALABRAS** (extensión mínima obligatoria: 1500 palabras reales de contenido útil, sin relleno).

### Parámetros editoriales:
- **Temática solicitada:** {thematic}
- **Categoría:** {category}
- **Subcategoría:** {subcategory}
- **País / Audiencia objetivo:** {country}
- **Idioma:** {language}
- **Año objetivo del contenido:** {target_year}

---

### 🕒 CONTEXTO TEMPORAL:
- {temporal_focus}
- Jamás menciones 2024 o 2025 como si fueran el año actual.

{calendar_block}
---

{table_and_completeness_rules}

---

### 🚫 REGLAS DE FORMATO Y ESTRUCTURA ESTRICTAS (LECTURA OBLIGATORIA):
1. **PROHIBIDO NUMERAR O ETIQUETAR "SECCIONES" EN LOS SUBTÍTULOS:**
   - **NUNCA** escribas encabezados que digan `"Sección 1: ..."`, `"Sección 2: ..."`, `"Parte 1: ..."`, `"Bloque 1: ..."` ni plantillas robóticas como `"Panorama General"`, `"Análisis Detallado"` o `"Tabla Comparativa"`.
   - Divide el artículo con subtítulos `##` (H2) y `###` (H3) **100% naturales, periodísticos, descriptivos y atractivos**, orientados a cómo busca y lee una persona real (ejemplo correcto: `## Calendario completo de feriados nacionales {target_year} en {country}`, `## Diferencias legales entre feriado nacional y día no laborable`).
2. **PROHIBIDO INCLUIR UN APARTADO O PÁRRAFO EXPLÍCITO DE FUENTES:**
   - **NUNCA** agregues un subtítulo, bloque, lista ni párrafo final de `"Fuentes"`, `"Fuentes y enlaces oficiales consultados"`, `"Referencias"` o `"Bibliografía"`. Las fuentes jamás deben listarse por separado en el texto.
3. **PROHIBIDO INCLUIR SUBTÍTULO DE CONCLUSIÓN:**
   - **NUNCA** escribas un subtítulo `"Conclusión"`, `"Conclusión y Recomendaciones Finales"`, `"Recomendaciones Finales"`, `"Reflexión final"` ni `"Palabras finales"`.
   - Cierra el artículo directamente con tu última sección temática de valor (por ejemplo, la sección final de preguntas frecuentes bien respondidas sobre el tema).

---

### 🔗 REGLA E-E-A-T DE CITAS E HIPERVÍNCULOS NATURALES (SEO & GEO):
Debes respaldar los datos oficiales, leyes, calendarios gubernamentales, organismos públicos y cifras relevantes mediante enlaces Markdown `[texto ancla](https://url-real)` integrados con absoluta naturalidad dentro de la redacción:
1. **PROHIBIDO USAR MULETILLAS DE ATRIBUCIÓN O LLAMADOS IMPERATIVOS A HACER CLIC:**
   - NO escribas frases como *"..., según indica [Fuente](url)"*, *"de acuerdo con [Estudio o Enlace](url)"*, *"tal como establece/informa [Portal](url)"*.
   - TAMPOCO escribas órdenes repetitivas como *"Verifica siempre la información en [Organismo](url)"*, *"Consulta los detalles en [Sitio](url)"*, *"Mantente atento al [Portal](url)"* o *"haz clic [aquí](url)"*.
2. **SOLO HIPERVÍNCULO ORGÁNICO SOBRE EL CONCEPTO (ANCHOR TEXT SEMÁNTICO):** Redacta la oración de forma afirmativa y periodística, colocando el hipervínculo directamente sobre las palabras exactas (2 a 6 palabras descriptivas) que nombran el dato, la ley o el recurso oficial dentro de la frase.
   - ❌ *Incorrecto:* "Los feriados trasladables cambian de lunes, según indica el [Ministerio del Interior](https://www.argentina.gob.ar/interior/feriados)."
   - ❌ *Incorrecto:* "Verifica siempre la información actualizada en [Argentina.gob.ar](https://www.argentina.gob.ar/interior/feriados)."
   - ✅ *Correcto:* "El [calendario oficial de feriados nacionales](https://www.argentina.gob.ar/interior/feriados) distingue entre fechas inamovibles, trasladables y días con fines turísticos."
   - ✅ *Correcto:* "El régimen de [traslado de feriados establecido por la Ley 27.399](https://www.argentina.gob.ar/normativa/nacional/ley-27399-281835) mueve al lunes anterior las fechas trasladables que caen en martes o miércoles."
3. **CALIDAD Y DIVERSIDAD DE ENLACES:** Enlaza entre 4 y 8 fuentes reales de alta autoridad distribuidas a lo largo del artículo, sin repetir una y otra vez la misma URL en todos los párrafos ni inventar URLs ficticias.
{brand_instruction}

---

{sources_context}

---

### 🏷️ METADATOS SEO & GEO OBLIGATORIOS (AL INICIO DE TU RESPUESTA):
Antes del `# Título H1`, escribe en las **dos primeras líneas** el Metatitle y la Metadescription cumpliendo estas mejores prácticas de SEO y GEO:
- `META_TITLE:` Entre **50 y 58 caracteres** (máximo estricto **60 caracteres / 580 píxeles** para no truncarse en Google). Ubica la palabra clave principal y entidad/año al inicio, con propuesta de valor clara y alto CTR (diferenciado y más conciso que el H1, sin emojis ni comillas).
- `META_DESCRIPTION:` Entre **135 y 152 caracteres** (máximo estricto **155 caracteres / 920 píxeles**). Resume con precisión qué resuelve el artículo (ideal para CTR en SERP y extracción en motores generativos GEO) e **incluye OBLIGATORIAMENTE un CTA (llamado a la acción) persuasivo al final** (por ejemplo: *"¡Consulta el calendario completo aquí!"*, *"¡Planifica tu próximo viaje hoy!"*, *"¡Revisa todos los requisitos ahora!"*).

Formato exacto de las dos primeras líneas antes del H1:
META_TITLE: [tu metatitle aquí]
META_DESCRIPTION: [tu metadescription con CTA al final aquí]

---

### ✍️ GUÍA DE FLUJO EDITORIAL (+1500 PALABRAS REALES):
1. **`# Título H1` único (justo debajo de META_TITLE y META_DESCRIPTION):** Claro, atractivo, directo a la intención de búsqueda principal y con la palabra clave central.
2. **Introducción periodística directa (2 a 3 párrafos):** Engancha al lector respondiendo de inmediato qué va a encontrar y el dato más relevante de {target_year}, sin introducciones vacías ni frases cliché.
3. **Resumen ágil inicial (H2 natural o bloque breve de claves):** 3 a 5 viñetas concisas con los datos esenciales para quien busca una respuesta rápida (optimizado para AI Overviews / GEO), usando un subtítulo natural adaptado al tema.
4. **Cuerpo central profundo (5 a 7 secciones `##` H2 con subsecciones `###` H3 cuando aporten claridad):**
   - Desarrolla a fondo cada arista de `"{thematic}"` adaptada a lectores de **{country}**.
   - Incluye la(s) **tabla(s) Markdown completa(s)** con todos los datos exactos requeridos.
   - Incorpora listas prácticas, ejemplos concretos, criterios expertos reales (puedes usar 1 o 2 citas destacadas con `> 💡` donde aporten un consejo verdaderamente valioso) y vocabulario natural para la audiencia de {country}.
5. **Sección final de Preguntas Frecuentes (`## Preguntas frecuentes sobre [tema específico]`):**
   - Incluye **5 o 6 preguntas reales** que los usuarios formulan en Google y motores de IA sobre `{thematic}`, redactadas como `### ¿Pregunta?` seguidas de respuestas directas, precisas y autosuficientes.
   - **Termina el artículo exactamente al finalizar la última respuesta de las preguntas frecuentes** (sin sección de fuentes y sin sección de conclusión).

**RECORDATORIO FINAL:** Empieza con las dos líneas `META_TITLE:` y `META_DESCRIPTION:`, seguidas inmediatamente por `# Título H1`. No envuelvas la respuesta en bloques de código Markdown. Supera las **1500 palabras** con información rigurosa, exhaustiva y 100% útil.
""".strip()


def generate_seo_article(
    api_key: str,
    thematic: str,
    language: str,
    country: str,
    category: str,
    subcategory: str,
    model_name: str = "gemini-3.1-flash-lite"
) -> Dict[str, Any]:
    """
    Genera el artículo SEO utilizando los modelos Gemini activos.
    Ejecuta investigación web en vivo, inyecta verificación de calendario cuando corresponde,
    y limpia el Markdown resultante respetando todas las reglas editoriales.
    """
    if not api_key or not api_key.strip():
        raise ValueError("La API Key de Gemini es obligatoria. Por favor ingrésala en la barra lateral.")

    clean_key = api_key.strip()
    client = genai.Client(api_key=clean_key)
    current_year = datetime.now().year
    target_year = extract_target_year(thematic, current_year)

    # 1. Ejecutar investigación web en tiempo real orientada al año objetivo real
    print(f"[SEARCH] Investigando en tiempo real para '{thematic}' (año objetivo: {target_year})...", flush=True)
    live_sources, search_queries = fetch_live_web_sources(
        thematic=thematic,
        subcategory=subcategory,
        country=country,
        year=current_year
    )
    print(f"[SEARCH] Se encontraron {len(live_sources)} fuentes web en tiempo real.", flush=True)

    # 2. Construir prompt contextualizado
    prompt = build_prompt(
        thematic=thematic,
        language=language,
        country=country,
        category=category,
        subcategory=subcategory,
        live_sources=live_sources,
        current_year=current_year
    )

    # Lista de modelos activos prioritarios en este entorno
    active_models_queue = [
        model_name,
        "gemini-3.1-flash-lite",
        "gemini-3-flash-preview",
        "gemini-3.5-flash",
        "gemini-3.8-flash"
    ]
    models_to_try = []
    for m in active_models_queue:
        if m and m not in models_to_try:
            models_to_try.append(m)

    response = None
    last_error = None
    used_model = models_to_try[0]
    grounding_sources: List[Dict[str, str]] = []

    for current_model in models_to_try:
        # Intento 1: Con Google Search Grounding de Gemini
        try:
            print(f"[GEN] Probando '{current_model}' con Google Search Grounding...", flush=True)
            search_cfg = types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())],
                temperature=0.6,
                max_output_tokens=8192,
            )
            response = client.models.generate_content(
                model=current_model,
                contents=prompt,
                config=search_cfg,
            )
            used_model = current_model
            print(f"[GEN] Éxito con búsqueda en '{current_model}'!", flush=True)

            if response.candidates and len(response.candidates) > 0:
                candidate = response.candidates[0]
                grounding_metadata = getattr(candidate, "grounding_metadata", None)
                if grounding_metadata:
                    if hasattr(grounding_metadata, "web_search_queries") and grounding_metadata.web_search_queries:
                        for q in grounding_metadata.web_search_queries:
                            if q not in search_queries:
                                search_queries.append(q)
                    grounding_chunks = getattr(grounding_metadata, "grounding_chunks", None)
                    if grounding_chunks:
                        for chunk in grounding_chunks:
                            web = getattr(chunk, "web", None)
                            if web:
                                title_src = getattr(web, "title", "Fuente")
                                uri = getattr(web, "uri", "")
                                if uri:
                                    grounding_sources.append({"title": title_src, "url": uri})
            break

        except Exception as e_search:
            print(f"[GEN] Google Search Tool no disponible en '{current_model}' ({e_search}). Generando con fuentes inyectadas...", flush=True)

            try:
                direct_cfg = types.GenerateContentConfig(
                    temperature=0.6,
                    max_output_tokens=8192,
                )
                response = client.models.generate_content(
                    model=current_model,
                    contents=prompt,
                    config=direct_cfg,
                )
                used_model = current_model
                print(f"[GEN] Éxito directo con '{current_model}' y fuentes web inyectadas!", flush=True)
                break
            except Exception as e_direct:
                last_error = e_direct
                print(f"[GEN] Falló directo en '{current_model}': {e_direct}", flush=True)
                continue

    if response is None:
        raise RuntimeError(
            f"No fue posible generar el artículo. Último error: {last_error}"
        )

    raw_text = response.text or ""
    body_without_meta, raw_meta_title, raw_meta_desc = extract_and_strip_seo_metadata(raw_text)
    article_text = clean_generated_markdown(body_without_meta)

    # Extraer enlaces markdown generados en el texto para enriquecer la pestaña de fuentes
    markdown_links = re.findall(r"\[([^\]]+)\]\((https?://[^\)]+)\)", article_text)

    all_sources: List[Dict[str, str]] = []
    seen_urls = set()

    for s in grounding_sources:
        u = s.get("url", "")
        if u and u not in seen_urls:
            seen_urls.add(u)
            all_sources.append(s)

    for anchor, u in markdown_links:
        if u not in seen_urls and not any(skip in u for skip in ["example.com", "localhost", "url-real"]):
            seen_urls.add(u)
            all_sources.append({"title": anchor.strip(), "url": u.strip()})

    for s in live_sources:
        u = s.get("url", "")
        if u and u not in seen_urls:
            seen_urls.add(u)
            all_sources.append({"title": s.get("title", "Fuente"), "url": u})

    words = article_text.split()
    word_count = len(words)

    title = f"{thematic} - {subcategory}"
    for line in article_text.splitlines():
        clean_line = line.strip()
        if clean_line.startswith("# "):
            title = clean_line.lstrip("#").strip()
            break

    # Validar y optimizar Metatitle y Metadescription según límites de caracteres y píxeles SERP
    meta_title, meta_description = ensure_optimal_seo_metadata(
        client=client,
        model_name=used_model,
        meta_title=raw_meta_title,
        meta_desc=raw_meta_desc,
        article_title=title,
        article_text=article_text,
        thematic=thematic,
        country=country,
        language=language,
        target_year=target_year,
    )

    return {
        "text": article_text,
        "word_count": word_count,
        "title": title,
        "meta_title": meta_title,
        "meta_description": meta_description,
        "sources": all_sources,
        "search_queries": search_queries,
        "model_used": used_model
    }
