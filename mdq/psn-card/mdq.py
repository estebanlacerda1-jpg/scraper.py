import csv
import re
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

BASE_DIR = Path(__file__).resolve().parent
CSV_SALIDA = BASE_DIR / "mdq.csv"
LOG_SALIDA = BASE_DIR / "mdq.log.txt"

CATEGORIAS = {
    "Juegos PS3": "https://mdqstore.com/categoria-producto/juegos-ps3/",
    "Juegos PS4": "https://mdqstore.com/categoria-producto/juegos-ps4/",
    "Juegos PS5": "https://mdqstore.com/categoria-producto/juegos-ps5/",
    "Fortnite": "https://mdqstore.com/categoria-producto/fornite/",
    "PS Plus": "https://mdqstore.com/categoria-producto/playstation-plus/",
    "PSN Card": "https://mdqstore.com/categoria-producto/psn-card/",
}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-AR,es;q=0.9,en;q=0.8",
}
TIMEOUT = 30
PAUSA = 0.7


def normalizar_numero(texto):
    """Convierte importes argentinos (19.500,00 o 19500.00) a número."""
    if not texto:
        return ""
    valor = re.sub(r"[^0-9.,]", "", str(texto)).strip()
    if not valor:
        return ""
    if "," in valor and "." in valor:
        if valor.rfind(",") > valor.rfind("."):
            valor = valor.replace(".", "").replace(",", ".")
        else:
            valor = valor.replace(",", "")
    elif "," in valor:
        valor = valor.replace(".", "").replace(",", ".")
    elif "." in valor:
        partes = valor.split(".")
        if len(partes[-1]) == 3 and all(p.isdigit() for p in partes):
            valor = "".join(partes)
    try:
        return float(Decimal(valor))
    except (InvalidOperation, ValueError):
        return ""


def texto_limpio(nodo):
    return nodo.get_text(" ", strip=True) if nodo else ""


def extraer_modalidades_precio(texto):
    """
    Extrae por separado los tres importes que publica MDQ:
    precio con tarjeta, transferencia y valor de cada cuota.
    No convierte porcentajes de descuento en precios.
    """
    plano = re.sub(r"\s+", " ", texto or " ").strip()

    def buscar(patrones):
        for patron in patrones:
            match = re.search(patron, plano, flags=re.IGNORECASE)
            if match:
                mostrado = match.group(1)
                valor = normalizar_numero(mostrado)
                if valor != "":
                    return valor, mostrado
        return "", ""

    credito = buscar([
        r"PRECIO\s+CON\s+TARJETA\s*(?:Desde\s*)?\$\s*([\d.,]+)",
    ])

    transferencia = buscar([
        r"TRANSFERENCIA\s*(?:·|\-|:)?\s*\d+\s*%\s*OFF\s*(?:Desde\s*)?\$\s*([\d.,]+)",
        r"TRANSFERENCIA\s*(?:·|\-|:)?\s*(?:Desde\s*)?\$\s*([\d.,]+)",
        r"PRECIO\s+FINAL\s+CON\s+TRANSFERENCIA[^$\d]{0,80}\$\s*([\d.,]+)",
    ])

    cuotas = buscar([
        r"(?:\d+)\s*CUOTAS?\s*SIN\s*INTER[ÉE]S[^$]{0,120}?(?:Desde\s*)?\$\s*([\d.,]+)",
        r"CUOTAS?\s*SIN\s*INTER[ÉE]S[^$]{0,120}?\d+\s*[x×]\s*\$\s*([\d.,]+)",
        r"\d+\s*[x×]\s*\$\s*([\d.,]+)",
    ])

    cantidad_cuotas = ""
    match_cantidad = re.search(
        r"(\d+)\s*CUOTAS?\s*SIN\s*INTER[ÉE]S|CUOTAS?\s*SIN\s*INTER[ÉE]S[^$]{0,120}?(\d+)\s*[x×]",
        plano,
        flags=re.IGNORECASE,
    )
    if match_cantidad:
        cantidad_cuotas = match_cantidad.group(1) or match_cantidad.group(2) or ""

    return {
        "precio_credito": credito[0],
        "precio_credito_mostrado": credito[1],
        "precio_transferencia": transferencia[0],
        "precio_transferencia_mostrado": transferencia[1],
        "precio_cuotas": cuotas[0],
        "precio_cuotas_mostrado": cuotas[1],
        "cantidad_cuotas": cantidad_cuotas,
    }


def extraer_precio_transferencia(texto):
    """Compatibilidad con la consulta puntual de fichas especiales."""
    modalidades = extraer_modalidades_precio(texto)
    return (
        modalidades["precio_transferencia"],
        modalidades["precio_transferencia_mostrado"],
    )


# Únicas fichas autorizadas para consulta individual.
FICHAS_PRECIO_ESPECIALES = {
    "https://mdqstore.com/producto/preventa-ea-sports-fc-27-acceso-anticipado-ps4/",
    "https://mdqstore.com/producto/preventa-ea-sports-fc-27-acceso-anticipado-ps5/",
}


def obtener_precio_ficha(producto_url, session, log, nombre):
    """Consulta exclusivamente las dos fichas FC 27 Ultimate autorizadas."""
    if producto_url not in FICHAS_PRECIO_ESPECIALES:
        return {}

    try:
        time.sleep(2.0)
        print(f"[MDQ] Consultando ficha especial: {nombre}", flush=True)
        response = session.get(producto_url, timeout=TIMEOUT)
        log.append(f"  Ficha especial {nombre}: HTTP {response.status_code}")
        if response.status_code != 200:
            log.append(f"  ERROR: no se pudo consultar ficha especial ({response.status_code}).")
            return {}
        soup = BeautifulSoup(response.text, "html.parser")
        texto = texto_limpio(soup)
        return extraer_modalidades_precio(texto)
    except requests.RequestException as exc:
        log.append(f"  ERROR ficha especial {nombre}: {exc}")
        return {}


def obtener_siguiente_pagina(soup, url_actual):
    selectores = [
        "a.next.page-numbers",
        "a.page-numbers.next",
        "a.next",
        "link[rel='next']",
    ]
    for selector in selectores:
        nodo = soup.select_one(selector)
        href = nodo.get("href") if nodo else None
        if href:
            return urljoin(url_actual, href)

    # Algunas plantillas muestran solo números (1, 2, 3) y no un botón "siguiente".
    ruta = urlparse(url_actual).path.rstrip("/")
    actual = re.search(r"/page/(\d+)$", ruta)
    pagina_actual = int(actual.group(1)) if actual else 1
    candidatas = []
    for nodo in soup.select("a.page-numbers, a.page-number, .woocommerce-pagination a"):
        href = nodo.get("href")
        if not href:
            continue
        absoluta = urljoin(url_actual, href)
        path = urlparse(absoluta).path.rstrip("/")
        match = re.search(r"/page/(\d+)$", path)
        if match:
            numero = int(match.group(1))
        else:
            query = dict(
                parte.split("=", 1) for parte in urlparse(absoluta).query.split("&")
                if "=" in parte
            )
            numero = int(query.get("product-page", "1")) if query.get("product-page", "1").isdigit() else 1
        if numero > pagina_actual:
            candidatas.append((numero, absoluta))
    return min(candidatas, key=lambda x: x[0])[1] if candidatas else None


def procesar_categoria(nombre_categoria, url_inicial, session, log):
    productos = []
    urls_vistas = set()
    paginas_vistas = set()
    url = url_inicial
    numero_pagina = 0
    categoria_completa = True

    log.append("")
    log.append(f"=== {nombre_categoria.upper()} ===")
    log.append(f"URL inicial: {url_inicial}")

    while url and url not in paginas_vistas:
        paginas_vistas.add(url)
        numero_pagina += 1

        try:
            response = session.get(url, timeout=TIMEOUT)
            log.append(f"HTTP página {numero_pagina}: {response.status_code} - {url}")
            print(f"[MDQ] {nombre_categoria}: página {numero_pagina} recibida (HTTP {response.status_code})", flush=True)
        except requests.RequestException as exc:
            log.append(f"ERROR conexión página {numero_pagina}: {exc}")
            categoria_completa = False
            break

        if response.status_code != 200:
            log.append(f"ERROR HTTP {response.status_code}; se detiene esta categoría.")
            categoria_completa = False
            break

        soup = BeautifulSoup(response.text, "html.parser")
        contenedores = soup.select(".product-small")
        if not contenedores:
            contenedores = soup.select("li.product, .products .product")
        log.append(f"Contenedores página {numero_pagina}: {len(contenedores)}")

        nuevos = 0
        for tarjeta in contenedores:
            enlace = tarjeta.select_one('a[href*="/producto/"]')
            if not enlace:
                continue
            producto_url = urljoin(url, enlace.get("href", "").strip())
            if not producto_url or producto_url in urls_vistas:
                continue
            urls_vistas.add(producto_url)

            nombre_tag = tarjeta.select_one(
                ".product-title a, .woocommerce-loop-product__title, h2, h3"
            )
            nombre = texto_limpio(nombre_tag)
            if not nombre:
                nombre = texto_limpio(enlace)

            texto_tarjeta = texto_limpio(tarjeta)
            modalidades = extraer_modalidades_precio(texto_tarjeta)
            precio = modalidades["precio_transferencia"]
            precio_mostrado = modalidades["precio_transferencia_mostrado"]
            if precio == "" and producto_url in FICHAS_PRECIO_ESPECIALES:
                modalidades_ficha = obtener_precio_ficha(
                    producto_url, session, log, nombre
                )
                if modalidades_ficha:
                    for clave in modalidades:
                        if modalidades_ficha.get(clave, "") != "":
                            modalidades[clave] = modalidades_ficha[clave]
                    precio = modalidades["precio_transferencia"]
                    precio_mostrado = modalidades["precio_transferencia_mostrado"]
                if precio != "":
                    log.append(f"  Precio transferencia recuperado en ficha especial: {nombre} = {precio_mostrado}")

            moneda_tag = tarjeta.select_one(".woocommerce-Price-currencySymbol")
            moneda = texto_limpio(moneda_tag)
            if moneda == "$" or (not moneda and ("$" in texto_tarjeta or precio != "")):
                # El selector de moneda de MDQ muestra ARS como moneda predeterminada.
                moneda = "ARS"

            categoria_tag = tarjeta.select_one(".product-cat")
            categoria_visible = texto_limpio(categoria_tag) or nombre_categoria

            productos.append({
                "fuente": "MDQ Store",
                "nombre": nombre,
                "categoria": nombre_categoria,
                "categoria_visible": categoria_visible,
                # "precio" se conserva como alias del precio por transferencia
                # para mantener compatibilidad con el resto del proyecto.
                "precio": precio,
                "precio_mostrado": precio_mostrado,
                "precio_credito": modalidades["precio_credito"],
                "precio_credito_mostrado": modalidades["precio_credito_mostrado"],
                "precio_transferencia": modalidades["precio_transferencia"],
                "precio_transferencia_mostrado": modalidades["precio_transferencia_mostrado"],
                "precio_cuotas": modalidades["precio_cuotas"],
                "precio_cuotas_mostrado": modalidades["precio_cuotas_mostrado"],
                "cantidad_cuotas": modalidades["cantidad_cuotas"],
                "moneda": moneda,
                "url": producto_url,
                "pagina": numero_pagina,
            })
            nuevos += 1

        log.append(f"Productos nuevos página {numero_pagina}: {nuevos}")
        siguiente = obtener_siguiente_pagina(soup, url)
        if not siguiente or siguiente in paginas_vistas:
            break
        url = siguiente
        time.sleep(PAUSA)

    sin_precio = sum(1 for p in productos if p["precio"] == "")
    log.append(f"Total únicos {nombre_categoria}: {len(productos)}")
    print(f"[MDQ] {nombre_categoria}: {len(productos)} productos; {sin_precio} sin precio", flush=True)
    log.append(f"Sin precio explícito de transferencia: {sin_precio}")
    return productos, categoria_completa


def obtener_productos():
    log = [
        "=== MDQ STORE - SCRAPER MULTICATEGORÍA ===",
        "Criterio: se guardan por separado tarjeta, transferencia y cuota individual.",
        "El campo precio se conserva como alias de transferencia para compatibilidad.",
    ]
    session = requests.Session()
    session.headers.update(HEADERS)

    todos = []
    recorrido_completo = True
    for categoria, url in CATEGORIAS.items():
        productos, categoria_completa = procesar_categoria(categoria, url, session, log)
        todos.extend(productos)
        if not categoria_completa:
            recorrido_completo = False
            log.append(
                f"ABORTADO: no se continúa con las categorías restantes tras un error en {categoria}."
            )
            break
        time.sleep(PAUSA)

    # Resumen por categoría
    log.append("")
    log.append("=== RESUMEN ===")
    for categoria in CATEGORIAS:
        subset = [p for p in todos if p["categoria"] == categoria]
        log.append(
            f"{categoria}: {len(subset)} productos; "
            f"{sum(1 for p in subset if p['precio_credito'] != '')} con precio crédito; "
            f"{sum(1 for p in subset if p['precio_transferencia'] != '')} con precio transferencia; "
            f"{sum(1 for p in subset if p['precio_cuotas'] != '')} con precio por cuota"
        )
    log.append(f"TOTAL GENERAL: {len(todos)}")
    log.append(f"RECORRIDO COMPLETO: {'SI' if recorrido_completo else 'NO'}")
    return todos, log, recorrido_completo


def guardar_csv(productos):
    campos = [
        "fuente",
        "nombre",
        "categoria",
        "categoria_visible",
        "precio",
        "precio_mostrado",
        "precio_credito",
        "precio_credito_mostrado",
        "precio_transferencia",
        "precio_transferencia_mostrado",
        "precio_cuotas",
        "precio_cuotas_mostrado",
        "cantidad_cuotas",
        "moneda",
        "url",
        "pagina",
    ]
    with open(CSV_SALIDA, "w", newline="", encoding="utf-8-sig") as archivo:
        writer = csv.DictWriter(archivo, fieldnames=campos)
        writer.writeheader()
        writer.writerows(productos)


def guardar_log(log):
    LOG_SALIDA.write_text("\n".join(log) + "\n", encoding="utf-8")


def main():
    productos, log, recorrido_completo = obtener_productos()
    if recorrido_completo:
        guardar_csv(productos)
        log.append(f"CSV actualizado correctamente: {CSV_SALIDA}")
    else:
        log.append(
            "CSV CONSERVADO: el recorrido quedó incompleto; no se sobrescribe el último CSV válido."
        )
    guardar_log(log)
    print("\n".join(log))
    if recorrido_completo:
        print(f"\nCSV generado: {CSV_SALIDA}")
    else:
        print("\nCSV anterior conservado por seguridad.")
    print(f"Total productos obtenidos: {len(productos)}")


if __name__ == "__main__":
    main()
