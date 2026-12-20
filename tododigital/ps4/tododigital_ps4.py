#!/usr/bin/env python3
"""Prueba aislada de TodoDigital PS4. No consolida ni publica datos en producción."""

import csv
import json
import logging
import random
import re
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urldefrag

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://tododigitalshop.com"
CATEGORY_URL = f"{BASE_URL}/juegos-digitales-ps4/"
CATEGORY = "PS4"
OUTPUT_DIR = Path("resultados_tododigital_ps4")
MAX_PAGES = 100
REQUEST_TIMEOUT = 45
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36",
    "Accept-Language": "es-AR,es;q=0.9,en;q=0.8",
}

def setup_logger():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("tododigital_ps4")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")
    file_handler = logging.FileHandler(OUTPUT_DIR / "scraper.log", encoding="utf-8")
    stream_handler = logging.StreamHandler()
    file_handler.setFormatter(formatter)
    stream_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    return logger

def parse_price(price_text):
    if not price_text:
        return None
    cleaned = re.sub(r"[^0-9,.\\-]", "", price_text.replace("\\xa0", " "))
    if not cleaned:
        return None
    # WooCommerce normalmente presenta coma decimal o punto de miles.
    if "," in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif cleaned.count(".") > 1:
        cleaned = cleaned.replace(".", "")
    try:
        return float(cleaned)
    except ValueError:
        return None

def detect_currency(price_text):
    text = (price_text or "").strip().upper()
    if "US$" in text or "USD" in text:
        return "USD"
    if "ARS" in text or "AR$" in text:
        return "ARS"
    if "UYU" in text or "U$U" in text:
        return "UYU"
    if "€" in text or "EUR" in text:
        return "EUR"
    if "$" in text:
        # El símbolo $ por sí solo no permite distinguir ARS, UYU o USD.
        return "UNKNOWN"
    return "UNKNOWN"

def extract_products(html, page_url, logger):
    soup = BeautifulSoup(html, "html.parser")
    products = []
    selectors = [
        ".product-small",
        "li.product",
        ".product",
    ]
    cards = []
    for selector in selectors:
        cards = soup.select(selector)
        if cards:
            logger.info("Selector de tarjetas: %s (%s tarjetas)", selector, len(cards))
            break

    for card in cards:
        link = card.select_one(
            ".name.product-title.woocommerce-loop-product__title a, "
            "a.woocommerce-LoopProduct-link, a[href]"
        )
        if not link:
            continue
        name = link.get_text(" ", strip=True)
        href = link.get("href")
        if not name or not href:
            continue
        product_url = urldefrag(urljoin(page_url, href))[0]
        price_el = card.select_one(".woocommerce-Price-amount, .price")
        raw_price = price_el.get_text(" ", strip=True) if price_el else ""
        products.append({
            "source": "TodoDigital",
            "category": CATEGORY,
            "name": name,
            "price": parse_price(raw_price),
            "currency": detect_currency(raw_price),
            "price_raw": raw_price,
            "url": product_url,
            "page_url": page_url,
        })
    return products

def find_next_url(html, current_url):
    soup = BeautifulSoup(html, "html.parser")
    next_el = soup.select_one('a.next, a.next.page-number, .pagination a.next, link[rel="next"]')
    href = next_el.get("href") if next_el else None
    return urljoin(current_url, href) if href else None

def main():
    logger = setup_logger()
    session = requests.Session()
    session.headers.update(HEADERS)
    products_by_url = {}
    visited_pages = set()
    page_url = CATEGORY_URL
    status = "OK"
    pages_ok = 0

    logger.info("=== TODO DIGITAL | PRUEBA AISLADA PS4 ===")
    logger.info("URL inicial: %s", CATEGORY_URL)

    for page_number in range(1, MAX_PAGES + 1):
        if page_url in visited_pages:
            logger.warning("URL repetida; se detiene para evitar un bucle: %s", page_url)
            break
        visited_pages.add(page_url)
        logger.info("PS4 | página %s | %s", page_number, page_url)

        try:
            response = session.get(page_url, timeout=REQUEST_TIMEOUT, allow_redirects=True)
        except requests.RequestException as exc:
            logger.error("Error de conexión en página %s: %s", page_number, exc)
            status = "ERROR_CONEXION"
            break

        logger.info("HTTP %s | %s caracteres", response.status_code, len(response.text))
        if response.status_code in (403, 429):
            logger.error("Bloqueo o limitación HTTP %s.", response.status_code)
            status = "BLOQUEADO"
            break
        if response.status_code == 404:
            if page_number == 1:
                logger.error("La categoría PS4 devolvió 404 en la primera página.")
                status = "ERROR_404_INICIAL"
            else:
                logger.info("Fin de paginación: HTTP 404.")
            break
        if response.status_code != 200:
            logger.error("HTTP inesperado: %s", response.status_code)
            status = f"ERROR_HTTP_{response.status_code}"
            break

        found = extract_products(response.text, page_url, logger)
        if not found:
            logger.warning("No se encontraron productos en esta página.")
            if page_number == 1:
                status = "SIN_PRODUCTOS_O_CAMBIO_HTML"
            break

        new_count = 0
        for product in found:
            if product["url"] not in products_by_url:
                products_by_url[product["url"]] = product
                new_count += 1
        pages_ok += 1
        logger.info("Encontrados: %s | nuevos: %s | acumulado único: %s",
                    len(found), new_count, len(products_by_url))

        next_url = find_next_url(response.text, page_url)
        if not next_url or next_url == page_url:
            logger.info("No hay enlace a página siguiente.")
            break
        page_url = next_url
        time.sleep(random.uniform(2.0, 4.0))
    else:
        logger.warning("Se alcanzó el límite de seguridad de %s páginas.", MAX_PAGES)

    products = list(products_by_url.values())
    csv_path = OUTPUT_DIR / "productos_ps4.csv"
    json_path = OUTPUT_DIR / "productos_ps4.json"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as file:
        fields = ["source", "category", "name", "price", "currency", "price_raw", "url", "page_url"]
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(products)
    json_path.write_text(json.dumps(products, ensure_ascii=False, indent=2), encoding="utf-8")

    currency_counts = dict(Counter(p["currency"] for p in products))
    missing_prices = sum(p["price"] is None for p in products)
    summary = {
        "source": "TodoDigital",
        "category": "PS4",
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "pages_ok": pages_ok,
        "unique_products": len(products),
        "missing_prices": missing_prices,
        "currency_counts": currency_counts,
        "csv": str(csv_path),
        "json": str(json_path),
    }
    (OUTPUT_DIR / "resumen.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    logger.info("=== RESUMEN ===")
    logger.info("Estado: %s | páginas OK: %s | productos únicos: %s",
                status, pages_ok, len(products))
    logger.info("Precios faltantes: %s | monedas detectadas: %s",
                missing_prices, currency_counts)
    logger.info("Resultados guardados en %s", OUTPUT_DIR)

    if status != "OK" or not products:
        raise SystemExit(1)

if __name__ == "__main__":
    main()
