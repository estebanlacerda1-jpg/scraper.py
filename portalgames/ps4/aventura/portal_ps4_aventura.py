#!/usr/bin/env python3
"""Prueba aislada de PS4 Aventura en PortalGames."""
import csv
import json
import re
import time
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

START_URL = "https://portalgames.com.ar/product-category/juegos-ps4/aventura-juegos-ps4/"
OUT = Path("resultados_ps4_aventura")
RETRIES = 3
RETRY_DELAY = 8
WAIT_SECONDS = 35
MAX_PAGES = 20
BASE_URL = "https://portalgames.com.ar/"


def text(node):
    return node.get_text(" ", strip=True) if node else ""


def is_cloudflare(html):
    value = html.decode("utf-8", errors="ignore").lower()
    has_products = "product-small" in value
    signals = (
        "access denied", "attention required", "just a moment",
        "checking your browser", "verify you are human",
        "cf-chl-", "challenge-platform", "cloudflare ray id",
    )
    return not has_products and any(x in value for x in signals)


def next_page(html, current_url):
    soup = BeautifulSoup(html, "html.parser")
    selectors = (
        "a.next.page-numbers[href]",
        ".woocommerce-pagination a.next[href]",
        "a[rel='next'][href]",
        "nav.woocommerce-pagination a.next[href]",
    )
    for selector in selectors:
        link = soup.select_one(selector)
        if link:
            candidate = urljoin(current_url, link.get("href", "").strip())
            if candidate != current_url:
                return candidate
    link = soup.find("link", rel=lambda v: v and "next" in v, href=True)
    if link:
        candidate = urljoin(current_url, link.get("href", "").strip())
        if candidate != current_url:
            return candidate
    return None


def parse_products(html):
    soup = BeautifulSoup(html, "html.parser")
    container = soup.select_one(".products")
    if not container:
        raise ValueError("No se encontró el contenedor .products.")
    currency_codes = set(re.findall(r'"currency"\s*:\s*"([A-Z]{3})"', str(soup)))
    currency = next(iter(currency_codes)) if len(currency_codes) == 1 else "DESCONOCIDA"
    products = []
    seen = set()
    cards = container.select(":scope > .product-small")
    if not cards:
        cards = container.select(".product-small.col.product")
    for card in cards:
        anchor = card.select_one(".product-title a[href]")
        if not anchor:
            continue
        url = urljoin(BASE_URL, anchor.get("href", "").strip())
        if not url or url in seen:
            continue
        seen.add(url)
        price = card.select_one(".price")
        sale = price.select_one("ins .amount") if price else None
        regular = price.select_one("del .amount") if price else None
        amount = price.select_one(".amount") if price else None
        current = text(sale or amount)
        previous = text(regular)
        all_amounts = [text(x) for x in price.select(".amount") if text(x)] if price else []
        img = card.select_one(".box-image img, img")
        image = ""
        if img:
            for attr in ("data-src", "data-lazy-src", "data-original", "src"):
                candidate = (img.get(attr) or "").strip()
                if candidate and not candidate.startswith("data:"):
                    image = urljoin(BASE_URL, candidate)
                    break
        classes = set(card.get("class", []))
        sold = ("out-of-stock" in classes or "outofstock" in classes
                or bool(card.select_one(".out-of-stock-label")))
        products.append({
            "nombre": text(anchor),
            "categoria": text(card.select_one(".product-cat")),
            "precio_mostrado": current,
            "precio_anterior": previous,
            "precio_completo": " | ".join(all_amounts) if all_amounts else current,
            "moneda": currency,
            "url": url,
            "imagen": image,
            "disponibilidad": "agotado" if sold else "disponible",
        })
    return products


def save_products(products):
    if not products:
        return
    (OUT / "productos.json").write_text(
        json.dumps(products, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (OUT / "productos.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(products[0]))
        writer.writeheader()
        writer.writerows(products)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    products_by_url = {}
    visited = set()
    current_url = START_URL
    status = "OK"
    last_page = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(
            channel="chrome",
            headless=False,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        context = browser.new_context(
            locale="es-AR",
            timezone_id="America/Argentina/Buenos_Aires",
            viewport={"width": 1366, "height": 768},
        )
        page = context.new_page()
        try:
            for page_number in range(1, MAX_PAGES + 1):
                if current_url in visited:
                    status = "URL_REPETIDA"
                    print(f"URL repetida en página {page_number}; se detiene.")
                    break
                visited.add(current_url)
                page_ok = False
                html = b""

                for attempt in range(1, RETRIES + 1):
                    try:
                        page.goto(current_url, wait_until="domcontentloaded", timeout=45000)
                        try:
                            page.wait_for_selector(
                                ".products .product-small", timeout=WAIT_SECONDS * 1000
                            )
                        except Exception:
                            print(f"No apareció el catálogo en {WAIT_SECONDS}s.")
                        html = page.content().encode("utf-8")
                        (OUT / f"html_pagina_{page_number}_intento_{attempt}.html").write_bytes(html)
                        print(
                            f"Página {page_number} | intento {attempt}/{RETRIES} "
                            f"| {len(html)} bytes | {current_url}"
                        )
                        if is_cloudflare(html):
                            print("BLOQUEO_CLOUDFLARE detectado.")
                            if attempt < RETRIES:
                                time.sleep(RETRY_DELAY * attempt)
                                continue
                            status = "BLOQUEO_CLOUDFLARE"
                            break
                        page_ok = True
                        break
                    except Exception as exc:
                        print(f"Error de navegación: {type(exc).__name__}: {exc}")
                        if attempt < RETRIES:
                            time.sleep(RETRY_DELAY * attempt)
                        else:
                            status = f"ERROR_DESCARGA: {type(exc).__name__}: {exc}"

                if not page_ok:
                    if status == "OK":
                        status = "ERROR_DESCARGA"
                    print(f"{status}; se conserva el avance parcial.")
                    break

                (OUT / f"html_pagina_{page_number}.html").write_bytes(html)
                try:
                    found = parse_products(html)
                except Exception as exc:
                    status = f"ERROR_PARSE: {type(exc).__name__}: {exc}"
                    print(status)
                    break

                added = 0
                for product in found:
                    if product["url"] not in products_by_url:
                        products_by_url[product["url"]] = product
                        added += 1
                last_page = page_number
                print(f"Página {page_number}: {len(found)} productos, {added} nuevos.")
                save_products(list(products_by_url.values()))

                following = next_page(html, current_url)
                if not following:
                    print(f"Fin de paginación: página {page_number} sin enlace siguiente.")
                    break
                current_url = following
            else:
                status = "LIMITE_PAGINAS"
        finally:
            context.close()
            browser.close()

    products = list(products_by_url.values())
    save_products(products)
    print("\n===== RESUMEN PS4 AVENTURA =====")
    print(f"Estado: {status}")
    print(f"Última página procesada correctamente: {last_page}")
    print(f"Productos únicos: {len(products)}")
    print(f"Disponibles: {sum(x['disponibilidad'] == 'disponible' for x in products)}")
    print(f"Agotados: {sum(x['disponibilidad'] == 'agotado' for x in products)}")
    print(f"Sin precio: {sum(not x['precio_mostrado'] for x in products)}")
    (OUT / "resumen.json").write_text(json.dumps({
        "categoria": "PS4 Aventura",
        "url": START_URL,
        "estado": status,
        "ultima_pagina_ok": last_page,
        "productos_unicos": len(products),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    if status == "BLOQUEO_CLOUDFLARE":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
