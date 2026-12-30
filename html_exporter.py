"""
Módulo de conversión de artículos Markdown a código HTML semántico y limpio,
optimizado para copiar y pegar directamente en cualquier CMS (WordPress, Ghost,
Webflow, Drupal, HubSpot, Shopify, etc.) o procesador de código.
"""

import html
import re
from typing import List
import markdown


LANG_ISO_MAP = {
    "Español": "es",
    "Inglés": "en",
    "Portugués": "pt",
    "Francés": "fr",
    "Italiano": "it",
    "Alemán": "de",
}


def normalize_markdown_for_html(markdown_text: str) -> str:
    """
    Asegura líneas en blanco adecuadas antes y después de encabezados, tablas,
    listas y citas para que el parser Markdown genere etiquetas HTML semánticas
    válidas (<table>, <ul>, <ol>, <blockquote>) en el 100% de los casos.
    """
    if not markdown_text:
        return ""

    text = markdown_text.strip()
    fence_match = re.match(r"^```(?:markdown|md|html)?\s*\n([\s\S]*?)\n```\s*$", text, re.IGNORECASE)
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

    for line in lines:
        prev = out[-1] if out else ""
        if prev.strip() != "":
            if is_heading_line(line):
                out.append("")
            elif is_table_line(line) and not is_table_line(prev):
                out.append("")
            elif not is_table_line(line) and line.strip() != "" and is_table_line(prev):
                out.append("")
            elif is_list_line(line) and not is_list_line(prev) and not is_heading_line(prev):
                out.append("")
            elif is_blockquote_line(line) and not is_blockquote_line(prev):
                out.append("")
        out.append(line)

    cleaned = "\n".join(out)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def _add_external_link_attrs(html_body: str) -> str:
    """
    Añade target="_blank" y rel="noopener noreferrer" a los enlaces externos http(s)
    que aún no tengan atributos target/rel definidos.
    """
    def replacer(match: re.Match) -> str:
        attrs = match.group(1)
        if "target=" not in attrs.lower():
            attrs += ' target="_blank"'
        if "rel=" not in attrs.lower():
            attrs += ' rel="noopener noreferrer"'
        return f"<a {attrs}>"

    return re.sub(
        r'<a\s+([^>]*href=["\']https?://[^"\']+["\'][^>]*)>',
        replacer,
        html_body,
        flags=re.IGNORECASE,
    )


def markdown_to_cms_html(
    markdown_text: str,
    title: str = "Artículo SEO",
    open_links_new_tab: bool = True,
    omit_h1: bool = False,
    full_document: bool = False,
    language: str = "Español",
) -> str:
    """
    Convierte el contenido Markdown del artículo en código HTML5 limpio, semántico
    y bien estructurado listo para pegar en un CMS o editor de código.

    Parámetros:
    - open_links_new_tab: agrega target="_blank" rel="noopener noreferrer" en enlaces externos.
    - omit_h1: elimina el primer <h1>...</h1> si el CMS ya gestiona el título H1 por separado.
    - full_document: si es True, envuelve el contenido en <!DOCTYPE html> con estilos CSS base;
      si es False (por defecto), entrega únicamente las etiquetas semánticas limpias del cuerpo.
    """
    normalized = normalize_markdown_for_html(markdown_text)
    if not normalized:
        return ""

    body_html = markdown.markdown(
        normalized,
        extensions=["extra", "tables", "sane_lists"],
        output_format="html5",
    ).strip()

    if omit_h1:
        body_html = re.sub(
            r"^\s*<h1[^>]*>[\s\S]*?</h1>\s*",
            "",
            body_html,
            count=1,
            flags=re.IGNORECASE,
        ).strip()

    if open_links_new_tab:
        body_html = _add_external_link_attrs(body_html)

    # Mejorar legibilidad del código HTML separando bloques principales con salto limpio
    body_html = re.sub(
        r"(</(?:h1|h2|h3|p|ul|ol|table|blockquote)>)\n(<(?:h1|h2|h3|table|blockquote)\b)",
        r"\1\n\n\2",
        body_html,
    )

    if not full_document:
        return body_html

    lang_code = LANG_ISO_MAP.get(language, "es")
    escaped_title = html.escape(title or "Artículo SEO")

    return f"""<!DOCTYPE html>
<html lang="{lang_code}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{escaped_title}</title>
  <style>
    body {{
      font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      line-height: 1.65;
      color: #1f2937;
      max-width: 860px;
      margin: 2rem auto;
      padding: 0 1.25rem;
    }}
    h1 {{ font-size: 2rem; line-height: 1.25; margin-bottom: 1rem; color: #111827; }}
    h2 {{ font-size: 1.5rem; margin-top: 2rem; margin-bottom: 0.75rem; color: #111827; }}
    h3 {{ font-size: 1.2rem; margin-top: 1.5rem; margin-bottom: 0.5rem; color: #1f2937; }}
    p, ul, ol {{ margin-bottom: 1rem; }}
    li {{ margin-bottom: 0.4rem; }}
    a {{ color: #1a73e8; text-decoration: underline; }}
    blockquote {{
      border-left: 4px solid #1a73e8;
      background: #f8fafc;
      margin: 1.25rem 0;
      padding: 0.75rem 1rem;
      color: #334155;
    }}
    table {{
      width: 100%;
      border-collapse: collapse;
      margin: 1.5rem 0;
      font-size: 0.95rem;
    }}
    th, td {{
      border: 1px solid #cbd5e1;
      padding: 0.65rem 0.85rem;
      text-align: left;
    }}
    th {{
      background-color: #f1f5f9;
      font-weight: 600;
    }}
    tr:nth-child(even) td {{
      background-color: #f8fafc;
    }}
  </style>
</head>
<body>
<article>
{body_html}
</article>
</body>
</html>"""
