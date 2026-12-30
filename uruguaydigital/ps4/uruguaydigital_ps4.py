import csv
import logging
import os
import re
import time
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE = "https://uruguayjuegosdigitales.com"
SOURCE = "UruguayDigital"
TIMEOUT = 45
RETRIES = 3
DELAY = 0.8
OUT_DIR = "resultados_uruguaydigital"
CSV_PATH = f"{OUT_DIR}/uruguaydigital.csv"

# Categorías principales del menú. Se excluyen deliberadamente estrenos,
# packs, preventas, más vendidos y subcategorías promocionales.
CATEGORIES = [
    ("PS3", "/product-category/juegos-digitales-ps3/"),
    ("PS4", "/product-category/juegos-digitales-ps4/"),
    ("PS5", "/product-category/juegos-digitales-ps5/"),
    ("Xbox", "/product-category/juegos-digitales-xbox/"),
    ("PC", "/product-category/juegos-digitales-pc/"),
    ("Nintendo", "/product-category/juegos-nintendo/"),
    ("Gift Cards", "/product-category/gift-cards/"),
    ("PlayStation Plus", "/product-category/gift-cards/psn-plus-usa/"),
    ("Xbox Game Pass", "/product-category/xbox-game-pass/"),
    ("Robux", "/product-category/robux/"),
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
    "Accept-Language": "es-UY,es;q=0.9,en;q=0.8",
}

os.makedirs(OUT_DIR, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[
        logging.FileHandler(f"{OUT_DIR}/uruguaydigital.log.txt", encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger("uruguaydigital")


def clean(value):
    return re.sub(r"\\s+", " ", value or "").strip()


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
        currency = "UNKNOWN"
    else:
        currency = "UNKNOWN"

    number = re.sub(r"[^0-9,.\\-]", "", raw)
    if "," in number and "." in number:
        if number.rfind(",") > number.rfind("."):
            number = number.replace(".", "").replace(",", ".")
        else:
            number = number.replace(",", "")
    elif "," in number:
        number = number.replace(",", ".")
    elif "." in number:
        # En el catálogo observado, el punto separa miles.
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


def extract_products(html, category):
    soup = BeautifulSoup(html, "html.parser")
    products = []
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
        current_amount = None
        if price_node:
            current_amount = price_node.select_one(":scope > .woocommerce-Price-amount")
            if current_amount is None:
                current_amount = price_node.select_one("ins .woocommerce-Price-amount")
            if current_amount is None:
                current_amount = price_node.select_one(".woocommerce-Price-amount")

        price, currency, raw_price = parse_price(
            current_amount.get_text(" ", strip=True) if current_amount else ""
        )
        if name and url:
            products.append({
                "source": SOURCE,
                "category": category,
                "name": name,
                "price": price,
                "currency": currency,
                "price_raw": raw_price,
                "url": url,
            })

    return soup, products, len(cards)


def next_page(soup):
    link = soup.select_one('link[rel="next"], a.next.page-numbers[href], a.next[href]')
    return absolute_url(link.get("href")) if link and link.get("href") else ""


def scrape_category(session, category, path):
    category_url = absolute_url(path)
    current_url = category_url
    visited_pages = set()
    # URL + categoría: el mismo producto puede pertenecer legítimamente
    # a más de una categoría y se conserva su clasificación.
    seen_products = {}
    page_number = 0
    successful_pages = 0
    status = "OK"

    log.info("-" * 72)
    log.info("CATEGORÍA %s | %s", category, category_url)

    while current_url and current_url not in visited_pages:
        visited_pages.add(current_url)
        page_number += 1
        log.info("[%s] Página %s | %s", category, page_number, current_url)

        try:
            response = fetch(session, current_url)
        except Exception as exc:
            log.error("[%s] Error de conexión: %s", category, exc)
            status = "ERROR_CONEXION"
            break

        if response.status_code in (403, 404):
            if page_number == 1:
                log.error("[%s] Categoría no accesible: HTTP %s", category, response.status_code)
                status = f"HTTP_{response.status_code}"
            else:
                log.info("[%s] HTTP %s en página posterior: fin de paginación", category, response.status_code)
            break

        html_path = f"{OUT_DIR}/{re.sub(r'[^a-z0-9]+', '_', category.lower()).strip('_')}_pagina_{page_number}.html"
        with open(html_path, "w", encoding="utf-8") as html_file:
            html_file.write(response.text)

        soup, products, card_count = extract_products(response.text, category)
        log.info(
            "[%s] Diagnóstico | title=%r | cards=%s | bytes=%s | final_url=%s",
            category,
            clean(soup.title.get_text(" ", strip=True)) if soup.title else "",
            card_count,
            len(response.content),
            response.url,
        )

        successful_pages += 1
        if not products:
            log.error("[%s] Página accesible sin productos extraíbles. Cards: %s", category, card_count)
            status = "SIN_PRODUCTOS_EXTRAIBLES"
            break

        new_count = 0
        for product in products:
            key = (product["url"], product["category"])
            if key not in seen_products:
                seen_products[key] = product
                new_count += 1

        log.info(
            "[%s] Cards=%s | extraídos=%s | nuevos=%s | únicos categoría=%s",
            category, card_count, len(products), new_count, len(seen_products)
        )

        current_url = next_page(soup)
        if current_url:
            time.sleep(DELAY)
        else:
            log.info("[%s] Sin enlace rel=next. Fin de categoría.", category)

    return list(seen_products.values()), {
        "category": category,
        "status": status,
        "pages_ok": successful_pages,
        "products": len(seen_products),
    }


def main():
    session = requests.Session()
    session.headers.update(HEADERS)
    all_rows = []
    summaries = []

    log.info("=" * 72)
    log.info("URUGUAYDIGITAL | SCRAPER MULTICATEGORÍA")
    log.info("Categorías configuradas: %s", len(CATEGORIES))
    log.info("Estrenos, packs y preventas: EXCLUIDOS")
    log.info("El símbolo '$' sin moneda explícita queda UNKNOWN.")
    log.info("=" * 72)

    for category, path in CATEGORIES:
        rows, summary = scrape_category(session, category, path)
        all_rows.extend(rows)
        summaries.append(summary)

    fields = ["source", "category", "name", "price", "currency", "price_raw", "url"]
    with open(CSV_PATH, "w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(all_rows)

    unknown = sum(1 for row in all_rows if row["currency"] == "UNKNOWN")
    no_price = sum(1 for row in all_rows if not row["price"])

    log.info("=" * 72)
    log.info("RESUMEN POR CATEGORÍA")
    for item in summaries:
        log.info(
            "%s | estado=%s | páginas OK=%s | productos=%s",
            item["category"], item["status"], item["pages_ok"], item["products"]
        )
    log.info(
        "TOTAL | categorías=%s | productos=%s | moneda UNKNOWN=%s | sin precio=%s",
        len(summaries), len(all_rows), unknown, no_price
    )
    log.info("CSV: %s", CSV_PATH)
    log.info("=" * 72)


if __name__ == "__main__":
    main()
