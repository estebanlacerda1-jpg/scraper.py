"""
DigitalWorld: scraper independiente integrado al esquema de ABC Gaming.

Expone scrapear_todo() para que el catálogo central pueda importar los
productos y conserva una ejecución directa de cuarentena para pruebas.
"""

import json
import re
import time
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

try:
    from curl_cffi import requests as curl_requests
except ImportError:
    curl_requests = None


CATEGORIAS = {
    "DigitalWorld PS4": "https://digitalworldpsn.com/es/juegos-digitales-ps4/",
    "DigitalWorld PS5": "https://digitalworldpsn.com/es/juegos-digitales-ps5/",
    "DigitalWorld Switch": "https://digitalworldpsn.com/es/juegos-digitales-switch/",
    "DigitalWorld VR": "https://digitalworldpsn.com/es/juegos-ps-vr-vr2/",
    "DigitalWorld Xbox One": "https://digitalworldpsn.com/es/juegos-digitales-xbox-one/",
    "DigitalWorld Xbox Series": "https://digitalworldpsn.com/es/juegos-digitales-xbox-series/",
    "DigitalWorld Fortnite": "https://digitalworldpsn.com/fortnite/",
}
PARAM = "?v=1b23f8a4c97c"
PAUSA_SEGUNDOS = 1

# DigitalWorld Uruguay muestra los importes con "$" sin código ISO.
# El usuario confirmó que ese símbolo corresponde a UYU en este proveedor.
MONEDA_POR_DEFECTO = "UYU"
TASAS_A_UYU = {
    "UYU": 1.0,
    "USD": 40.0,
    "ARS": 0.035,
}
CATEGORIAS_VACIAS_VALIDAS = {"DigitalWorld Fortnite"}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
}


def _log(mensaje, logger=print):
    if logger:
        logger(mensaje)


def obtener_html(url, logger=print, session=None):
    """Intenta primero Chrome impersonado y luego requests convencional."""
    if curl_requests is not None:
        try:
            respuesta = curl_requests.get(
                url, headers=HEADERS, impersonate="chrome", timeout=40
            )
            if respuesta.status_code == 200 and len(respuesta.text) > 10000:
                return respuesta.text, respuesta.status_code
            _log(
                f"curl_cffi HTTP {respuesta.status_code}; probando requests",
                logger,
            )
        except Exception as exc:
            _log(f"curl_cffi ERROR: {exc}; probando requests", logger)

    try:
        cliente = session or requests
        respuesta = cliente.get(url, headers=HEADERS, timeout=40)
        return respuesta.text, respuesta.status_code
    except Exception as exc:
        _log(f"requests ERROR: {exc}", logger)
        return "", 0


def extraer_precio_real(card):
    """
    Devuelve el precio vigente de WooCommerce.
    Si hay oferta, prioriza <ins> para no tomar el precio tachado.
    """
    selectores = (
        ".price ins bdi",
        ".price ins .amount",
        ".price ins",
        ".price bdi",
        "bdi",
        ".price .amount",
        ".amount",
        ".price",
    )
    for selector in selectores:
        elemento = card.select_one(selector)
        if elemento:
            texto = elemento.get_text(" ", strip=True)
            if texto:
                return texto
    return None


def detectar_moneda(texto, moneda_por_defecto=MONEDA_POR_DEFECTO):
    """
    Detecta códigos/símbolos explícitos. "$" solo es ambiguo:
    en DigitalWorld se interpreta según MONEDA_POR_DEFECTO (UYU).
    Para otro proveedor se debe configurar su moneda por defecto.
    """
    valor = str(texto or "").upper().replace(" ", "")
    if any(m in valor for m in ("ARS", "AR$", "ARG$")):
        return "ARS"
    if any(m in valor for m in ("USD", "US$", "U$S")):
        return "USD"
    if any(m in valor for m in ("UYU", "UY$", "U$")):
        return "UYU"
    # El símbolo "$" es ambiguo y solo se acepta por la configuración
    # explícita del proveedor. Cualquier otro formato queda sin clasificar.
    if "$" in valor and moneda_por_defecto in TASAS_A_UYU:
        return moneda_por_defecto
    return "DESCONOCIDA"


def convertir_a_uyu(precio, moneda):
    """Convierte únicamente monedas con tipo de cambio configurado."""
    tasa = TASAS_A_UYU.get(moneda)
    if precio is None or tasa is None:
        return None
    return round(precio * tasa, 2)


def limpiar_numero(texto):
    """Convierte formatos 1.278,00 / 1,278.00 / 278,00 / 14.01."""
    numero = re.sub(r"[^\d.,]", "", str(texto or ""))
    if not numero:
        return None

    if "," in numero and "." in numero:
        if numero.rfind(",") > numero.rfind("."):
            numero = numero.replace(".", "").replace(",", ".")
        else:
            numero = numero.replace(",", "")
    elif "," in numero:
        partes = numero.split(",")
        if len(partes) == 2 and len(partes[-1]) == 2:
            numero = numero.replace(",", ".")
        else:
            numero = numero.replace(",", "")
    elif "." in numero:
        partes = numero.split(".")
        if not (len(partes) == 2 and len(partes[-1]) == 2):
            numero = numero.replace(".", "")

    try:
        return float(numero)
    except (TypeError, ValueError):
        return None


def _extraer_imagen(card):
    imagen = card.select_one("img")
    if not imagen:
        return ""
    for atributo in ("data-src", "data-lazy-src", "data-original", "src"):
        valor = imagen.get(atributo)
        if valor and not valor.startswith("data:image"):
            return valor.strip()
    srcset = imagen.get("data-srcset") or imagen.get("srcset") or ""
    if srcset:
        return srcset.split(",")[0].strip().split(" ")[0]
    return ""


def extraer_productos(html, categoria, url_pagina):
    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select("li.product, ul.products li.product")
    productos = []

    for card in cards:
        try:
            nombre_el = card.select_one(
                "h2, h3, h4, .product-title, "
                ".woocommerce-loop-product__title, .wd-entities-title"
            )
            precio_original = extraer_precio_real(card)
            if not nombre_el or not precio_original:
                continue

            nombre = nombre_el.get_text(" ", strip=True)
            precio = limpiar_numero(precio_original)
            if not nombre or precio is None or precio < 1:
                continue

            link_el = card.select_one(
                "a.woocommerce-LoopProduct-link[href], a[href]"
            )
            link = urljoin(url_pagina, link_el["href"]) if link_el else url_pagina

            imagen = _extraer_imagen(card)
            if imagen:
                imagen = urljoin(url_pagina, imagen)

            moneda = detectar_moneda(precio_original)
            precio_uyu = convertir_a_uyu(precio, moneda)

            productos.append({
                "nombre": nombre,
                "precio_original": precio_original,
                "precio": precio,
                "moneda": moneda,
                "precio_uyu": precio_uyu,
                "link": link,
                "imagen": imagen,
                "categoria": categoria,
            })
        except Exception:
            # Una tarjeta mal formada no debe interrumpir la categoría.
            continue

    return productos


def scrapear_categoria(categoria, base_url, logger=print, session=None):
    """Recorre páginas hasta detectar fin, repetición o error."""
    _log(f"\n===== {categoria} =====", logger)
    productos_categoria = []
    vistos = set()

    pagina = 1
    while True:
        if pagina == 1:
            url = base_url.rstrip("/") + "/" + PARAM
        else:
            url = f"{base_url.rstrip('/')}/page/{pagina}/{PARAM}"

        _log(f"[{categoria}] Página {pagina}: {url}", logger)
        html, status = obtener_html(url, logger=logger, session=session)
        _log(f"HTTP {status} | HTML {len(html)} bytes", logger)

        # El 404 es la señal normal de fin de paginación.
        if pagina > 1 and status == 404:
            _log("HTTP 404: fin de paginación", logger)
            break

        # Un 403 u otro error no significa que el catálogo haya terminado:
        # se marca la categoría como incompleta para no ocultar páginas faltantes.
        if status != 200:
            return productos_categoria, False, f"HTTP {status} en página {pagina}"

        productos_pagina = extraer_productos(html, categoria, url)
        _log(f"Productos detectados: {len(productos_pagina)}", logger)

        monedas_desconocidas = [
            p for p in productos_pagina if p.get("moneda") == "DESCONOCIDA"
        ]
        for producto in monedas_desconocidas:
            _log(
                "MONEDA DESCONOCIDA: "
                f"{producto['nombre']} | precio original: "
                f"{producto['precio_original']} | categoría: {categoria} | "
                f"página: {pagina}. Se conserva el producto sin convertir.",
                logger,
            )

        if not productos_pagina:
            if pagina == 1 and categoria in CATEGORIAS_VACIAS_VALIDAS:
                _log(
                    f"{categoria}: categoría vacía; 0 productos es un resultado válido",
                    logger,
                )
                return productos_categoria, True, ""
            return productos_categoria, False, (
                f"Página {pagina} respondió 200 pero no se detectaron productos; "
                "no se toma como fin porque se espera un 404"
            )

        nuevos = 0
        for producto in productos_pagina:
            clave = (producto["nombre"].casefold(), producto["link"])
            if clave in vistos:
                continue
            vistos.add(clave)
            producto["pagina"] = pagina
            productos_categoria.append(producto)
            nuevos += 1

        _log(f"Productos nuevos: {nuevos}", logger)
        if nuevos == 0:
            return productos_categoria, False, (
                f"La página {pagina} repitió todos los productos; "
                "se detiene para evitar un bucle y se marca como incompleta"
            )

        pagina += 1
        time.sleep(PAUSA_SEGUNDOS)

    return productos_categoria, True, ""


def scrapear_todo(logger=print, session=None):
    """
    Interfaz para el catálogo central.
    Devuelve (productos, reporte), sin escribir archivos; conserva precio original
    y moneda detectada, y calcula precio_uyu con las tasas configuradas.
    """
    todos = []
    reporte = {}

    for categoria, url in CATEGORIAS.items():
        productos, correcta, error = scrapear_categoria(
            categoria, url, logger=logger, session=session
        )
        reporte[categoria] = {
            "productos": len(productos),
            "correcta": correcta,
            "error": error,
        }
        todos.extend(productos)

    return todos, reporte


def main():
    salida = Path(__file__).resolve().parent
    salida.mkdir(parents=True, exist_ok=True)
    log_path = salida / "digitalworld.log.txt"
    json_path = salida / "digitalworld.json"

    with log_path.open("w", encoding="utf-8") as archivo_log:
        def logger(mensaje):
            print(mensaje)
            archivo_log.write(str(mensaje) + "\n")
            archivo_log.flush()

        logger("DIGITALWORLD - PRUEBA DE CUARENTENA")
        productos, reporte = scrapear_todo(logger=logger)

        json_path.write_text(
            json.dumps(productos, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        logger("\n===== RESUMEN =====")
        for categoria, datos in reporte.items():
            logger(
                f"{categoria}: {datos['productos']} productos | "
                f"{'OK' if datos['correcta'] else 'ERROR'}"
            )
            if datos["error"]:
                logger(f"  Motivo: {datos['error']}")
        desconocidas = [p for p in productos if p.get("moneda") == "DESCONOCIDA"]
        logger(f"TOTAL: {len(productos)} productos")
        logger(f"PRODUCTOS CON MONEDA DESCONOCIDA: {len(desconocidas)}")
        logger(f"JSON: {json_path}")


if __name__ == "__main__":
    main()
