"""
Módulo de conversión de artículos Markdown a código HTML semántico y limpio,
con contenedor centrado y márgenes laterales responsivos listos para pegar en
cualquier CMS (Assist Card CMS, WordPress, Ghost, Webflow, Drupal, Sitecore, etc.)
o procesador de código.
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


def _apply_cms_editorial_styles(html_body: str) -> str:
    """
    Aplica estilos inline de espaciado, tablas responsivas y citas destacadas
    respetando la tipografía y los colores de marca nativos del CMS.
    """
    styled = html_body

    # Encabezados y párrafos con márgenes verticales limpios (sin pisar font-family ni color del CMS)
    styled = re.sub(
        r"<h1>",
        '<h1 style="margin-top: 0; margin-bottom: 20px; line-height: 1.25;">',
        styled,
    )
    styled = re.sub(
        r"<h2>",
        '<h2 style="margin-top: 36px; margin-bottom: 16px; line-height: 1.3;">',
        styled,
    )
    styled = re.sub(
        r"<h3>",
        '<h3 style="margin-top: 26px; margin-bottom: 12px; line-height: 1.35;">',
        styled,
    )
    styled = re.sub(
        r"<p>",
        '<p style="margin-top: 0; margin-bottom: 16px; line-height: 1.7;">',
        styled,
    )

    # Listas con sangría cómoda para que las viñetas nunca queden pegadas al borde
    styled = re.sub(
        r"<ul>",
        '<ul style="margin-top: 0; margin-bottom: 20px; padding-left: 24px; line-height: 1.7;">',
        styled,
    )
    styled = re.sub(
        r"<ol>",
        '<ol style="margin-top: 0; margin-bottom: 20px; padding-left: 24px; line-height: 1.7;">',
        styled,
    )
    styled = re.sub(
        r"<li>",
        '<li style="margin-bottom: 8px;">',
        styled,
    )

    # Tablas responsivas con scroll horizontal en móviles y celdas con padding claro
    styled = re.sub(
        r"<table>",
        '<div style="width: 100%; overflow-x: auto; margin: 24px 0;">\n'
        '<table style="width: 100%; border-collapse: collapse; margin: 0;">',
        styled,
    )
    styled = re.sub(
        r"</table>",
        "</table>\n</div>",
        styled,
    )
    styled = re.sub(
        r"<th(?:\s+style=\"[^\"]*\")?>",
        '<th style="text-align: left; padding: 12px 14px; background-color: #f4f6f8; '
        'border-bottom: 2px solid #d0d7de; font-weight: 700;">',
        styled,
    )
    styled = re.sub(
        r"<td(?:\s+style=\"[^\"]*\")?>",
        '<td style="text-align: left; padding: 10px 14px; border-bottom: 1px solid #e5e7eb; '
        'vertical-align: top;">',
        styled,
    )

    # Blockquotes (ej. Consejo de experto) con recuadro editorial limpio
    def style_blockquote(match: re.Match) -> str:
        inner = match.group(1).strip()
        # Quitar margin-bottom extra al último párrafo dentro del blockquote
        inner = re.sub(
            r'<p style="margin-top: 0; margin-bottom: 16px; line-height: 1.7;">([\s\S]*?)</p>\s*$',
            r'<p style="margin: 0; line-height: 1.7;">\1</p>',
            inner,
        )
        return (
            '<blockquote style="margin: 24px 0; padding: 16px 20px; '
            'border-left: 4px solid #475569; background-color: #f8f9fa; '
            'border-radius: 0 6px 6px 0;">\n'
            f"{inner}\n"
            "</blockquote>"
        )

    styled = re.sub(
        r"<blockquote>\s*([\s\S]*?)\s*</blockquote>",
        style_blockquote,
        styled,
    )

    return styled


def markdown_to_cms_html(
    markdown_text: str,
    title: str = "Artículo SEO",
    open_links_new_tab: bool = True,
    omit_h1: bool = False,
    full_document: bool = False,
    include_container: bool = True,
    language: str = "Español",
    meta_title: str = "",
    meta_description: str = "",
) -> str:
    """
    Convierte el contenido Markdown del artículo en código HTML5 limpio, semántico
    y bien estructurado listo para pegar en un CMS o editor de código.

    Parámetros:
    - open_links_new_tab: agrega target="_blank" rel="noopener noreferrer" en enlaces externos.
    - omit_h1: elimina el primer <h1>...</h1> si el CMS ya gestiona el título H1 por separado.
    - include_container: envuelve el artículo en un contenedor centrado con márgenes laterales
      responsivos (max-width: 980px; margin: 0 auto; padding lateral) y formato de tablas/citas,
      evitando que el texto quede pegado a los bordes de la pantalla en CMS de ancho completo.
    - full_document: si es True, envuelve el contenido en <!DOCTYPE html> autónomo.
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

    # Mejorar legibilidad separando bloques principales con salto limpio
    body_html = re.sub(
        r"(</(?:h1|h2|h3|p|ul|ol|table|blockquote)>)\n(<(?:h1|h2|h3|table|blockquote)\b)",
        r"\1\n\n\2",
        body_html,
    )

    if include_container:
        styled_inner = _apply_cms_editorial_styles(body_html)
        wrapped_body = (
            '<div class="container aci-article-container" style="display: block; width: 92%; '
            'max-width: 980px; margin: 0 auto; padding: 32px 24px 56px 24px; '
            'box-sizing: border-box;">\n'
            f"{styled_inner}\n"
            "</div>"
        )
    else:
        wrapped_body = body_html

    if not full_document:
        return wrapped_body

    lang_code = LANG_ISO_MAP.get(language, "es")
    escaped_title = html.escape(meta_title or title or "Artículo SEO")
    meta_desc_tag = (
        f'\n  <meta name="description" content="{html.escape(meta_description)}">'
        if meta_description
        else ""
    )

    return f"""<!DOCTYPE html>
<html lang="{lang_code}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{escaped_title}</title>{meta_desc_tag}
  <style>
    body {{
      font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      line-height: 1.7;
      color: #1f2937;
      margin: 0;
      padding: 0;
      background-color: #ffffff;
    }}
    a {{ color: #1a73e8; text-decoration: underline; }}
  </style>
</head>
<body>
<article>
{wrapped_body if include_container else _apply_cms_editorial_styles(body_html)}
</article>
</body>
</html>"""
