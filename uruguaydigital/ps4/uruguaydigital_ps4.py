import csv
import logging
import re
import time
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE = "https://uruguayjuegosdigitales.com"
CATEGORY_URL = f"{BASE}/product-category/juegos-digitales-ps4/"
SOURCE = "UruguayDigital"
TIMEOUT = 45
RETRIES = 3
DELAY = 0.8
OUT_DIR = "resultados_uruguaydigital_ps4"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
    "Accept-Language": "es-UY,es;q=0.9,en;q=0.8",
}

import os
os.makedirs(OUT_DIR, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[
        logging.FileHandler(f"{OUT_DIR}/uruguaydigital_ps4.log.txt", encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger("uruguaydigital_ps4")


def clean(value):
    return re.sub(r"\s+", " ", value or "").strip()


def absolute_url(value):
    return urljoin(BASE, value or "").split("#", 1)[0]


def parse_price(text):
    raw = clean(text)
    if not raw:
        return "", "UNKNOWN", raw

    upper = raw.upper()
    if "US$" in upper or "USD" in upper:
        currency = "USD"
    elif "U$U" in upper or "UYU" in upper or "PESOS URUGUAYOS" in upper:
        currency = "UYU"
    elif "AR$" in upper or "ARS" in upper:
        currency = "ARS"
    elif "€" in raw or "EUR" in upper:
        currency = "EUR"
    elif "$" in raw:
        # El símbolo $ solo no permite distinguir UYU de ARS.
        currency = "UNKNOWN"
    else:
        currency = "UNKNOWN"

    number = re.sub(r"[^0-9,.\-]", "", raw)
    if "," in number and "." in number:
        if number.rfind(",") > number.rfind("."):
            number = number.replace(".", "").replace(",", ".")
        else:
            number = number.replace(",", "")
    elif "," in number:
        number = number.replace(",", ".")
    elif "." in number:
        # En esta tienda el punto separa miles: 1.247 UYU = 1247 UYU.
        number = number.replace(".", "")
    try:
        normalized = f"{float(number):.2f}"
    except (ValueError, TypeError):
        normalized = ""
    return normalized, currency, raw


def fetch(session, url):
    last_error = None
    for attempt in range(1, RETRIES + 1):
        try:
            response = session.get(url, timeout=TIMEOUT, allow_redirects=True)
            if response.status_code in (200, 403, 404):
                return response
            last_error = RuntimeError(f"HTTP {response.status_code}")
        except requests.RequestException as exc:
            last_error = exc
        log.warning("Intento %s/%s fallido: %s | %s", attempt, RETRIES, last_error, url)
        if attempt < RETRIES:
            time.sleep(attempt * 2)
    raise last_error


def extract_products(html):
    soup = BeautifulSoup(html, "html.parser")
    products = []
    # Solo tarjetas principales; cada una contiene un .product-small.box interno.
    cards = soup.select(".products > .product-small.product")
    for card in cards:
        anchor = card.select_one(
            ".woocommerce-loop-product__title a, "
            ".name.product-title.woocommerce-loop-product__title a, "
            "h2.woocommerce-loop-product__title a, "
            "h3.woocommerce-loop-product__title a"
        )
        if anchor:
            name = clean(anchor.get_text(" ", strip=True))
            url = absolute_url(anchor.get("href"))
        else:
            title = card.select_one(
                ".woocommerce-loop-product__title, "
                ".name.product-title.woocommerce-loop-product__title"
            )
            anchor = card.select_one("a[href]")
            name = clean(title.get_text(" ", strip=True)) if title else ""
            url = absolute_url(anchor.get("href")) if anchor else ""

        price_node = card.select_one(".price")
        if price_node:
            # El importe vigente está fuera de <del>; allí queda el precio anterior.
            current_amount = price_node.select_one(":scope > .woocommerce-Price-amount")
            if current_amount is None:
                current_amount = price_node.select_one("ins .woocommerce-Price-amount")
            if current_amount is None:
                current_amount = price_node.select_one(".woocommerce-Price-amount")
        else:
            current_amount = None
        price_value, currency, raw_price = parse_price(
            current_amount.get_text(" ", strip=True) if current_amount else ""
        )
        if name and url:
            products.append({
                "source": SOURCE,
                "category": "PS4",
                "name": name,
                "price": price_value,
                "currency": currency,
                "price_raw": raw_price,
                "url": url,
            })
    return soup, products, len(cards)


def next_page(soup):
    link = soup.select_one('link[rel="next"], a.next.page-numbers[href], a.next[href]')
    return absolute_url(link.get("href")) if link and link.get("href") else ""


def main():
    import os
    os.makedirs(OUT_DIR, exist_ok=True)

    session = requests.Session()
    session.headers.update(HEADERS)
    current_url = CATEGORY_URL
    visited_pages = set()
    seen_products = {}
    page_number = 0
    successful_pages = 0

    log.info("=" * 68)
    log.info("URUGUAYDIGITAL | PRUEBA AISLADA PS4")
    log.info("URL inicial: %s", CATEGORY_URL)
    log.info("La moneda se detecta desde el texto; '$' ambiguo queda UNKNOWN.")
    log.info("=" * 68)

    while current_url and current_url not in visited_pages:
        visited_pages.add(current_url)
        page_number += 1
        log.info("[PS4] Página %s | %s", page_number, current_url)

        try:
            response = fetch(session, current_url)
        except Exception as exc:
            log.error("[PS4] Error de conexión: %s", exc)
            break

        if response.status_code in (403, 404):
            if page_number == 1:
                log.error("[PS4] La primera página devolvió HTTP %s", response.status_code)
            else:
                log.info("[PS4] HTTP %s en página posterior: fin de paginación", response.status_code)
            break

        # Guardar el HTML original recibido para inspeccionar la estructura real del sitio.
        html_path = f"{OUT_DIR}/uruguaydigital_ps4_pagina_{page_number}.html"
        with open(html_path, "w", encoding="utf-8") as html_file:
            html_file.write(response.text)
        log.info("[PS4] HTML guardado para diagnóstico: %s | bytes=%s", html_path, len(response.content))
        log.info("[PS4] URL final: %s | Content-Type: %s", response.url, response.headers.get("Content-Type", ""))

        soup, products, card_count = extract_products(response.text)
        log.info("[PS4] Diagnóstico HTML | title=%r | .product-small=%s | li.product=%s | article=%s | .products=%s | body=%s",
                 clean(soup.title.get_text(" ", strip=True)) if soup.title else "",
                 len(soup.select(".products > .product-small.product")),
                 len(soup.select("li.product")),
                 len(soup.select("article")),
                 len(soup.select(".products")),
                 len(soup.select("body")))
        successful_pages += 1
        if not products:
            log.error("[PS4] Página accesible pero sin productos extraíbles. Cards detectadas: %s", card_count)
            break

        new_count = 0
        for product in products:
            # En esta prueba solo se recorre PS4; se conserva un registro por URL.
            if product["url"] not in seen_products:
                seen_products[product["url"]] = product
                new_count += 1

        log.info(
            "[PS4] Cards: %s | Extraídos: %s | Nuevos: %s | Total único: %s",
            card_count, len(products), new_count, len(seen_products)
        )
        current_url = next_page(soup)
        if current_url:
            time.sleep(DELAY)
        else:
            log.info("[PS4] No hay enlace rel=next. Fin.")

    rows = list(seen_products.values())
    csv_path = f"{OUT_DIR}/uruguaydigital_ps4.csv"
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as file:
        fields = ["source", "category", "name", "price", "currency", "price_raw", "url"]
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

    unknown = sum(1 for row in rows if row["currency"] == "UNKNOWN")
    no_price = sum(1 for row in rows if not row["price"])
    log.info("=" * 68)
    log.info(
        "RESUMEN | páginas OK=%s | productos únicos=%s | moneda UNKNOWN=%s | sin precio=%s",
        successful_pages, len(rows), unknown, no_price
    )
    log.info("CSV: %s", csv_path)
    log.info("=" * 68)


if __name__ == "__main__":
    main()
