#!/usr/bin/env python3
"""Extractor aislado de PortalGames.
- HTML local: parsea directo.
- URL: descarga con urllib (suele dar 403 desde GitHub Actions) o, con --browser,
  usa Chrome real vía Playwright (en CI correr con xvfb-run).
"""
from __future__ import annotations
import argparse, csv, json, re, urllib.request, urllib.error
from contextlib import contextmanager, nullcontext
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit
from bs4 import BeautifulSoup

BASE_URL = "https://portalgames.com.ar/"

def clean_text(node) -> str:
    return node.get_text(" ", strip=True) if node else ""

def image_url(card) -> str:
    img = card.select_one(".box-image img, img")
    if not img:
        return ""
    for attr in ("data-src", "data-lazy-src", "data-original", "src"):
        value = (img.get(attr) or "").strip()
        if value and not value.startswith("data:"):
            return urljoin(BASE_URL, value)
    srcset = img.get("data-srcset") or img.get("srcset") or ""
    if srcset:
        candidate = srcset.split(",")[-1].strip().split()[0]
        if candidate and not candidate.startswith("data:"):
            return urljoin(BASE_URL, candidate)
    return ""

def extract_currency(soup) -> str:
    currencies = set(re.findall(r'"currency"\s*:\s*"([A-Z]{3})"', str(soup)))
    if len(currencies) == 1:
        return next(iter(currencies))
    if len(currencies) > 1:
        raise ValueError(f"Se encontraron monedas mezcladas en el HTML: {sorted(currencies)}")
    symbols = {clean_text(x) for x in soup.select(".woocommerce-Price-currencySymbol")}
    if symbols == {"$"}:
        return "ARS"
    return "DESCONOCIDA"

def extract_price(card) -> tuple[str, str, str]:
    price = card.select_one(".price")
    if not price:
        return "", "", ""
    sale = price.select_one("ins .amount")
    regular = price.select_one("del .amount")
    if sale:
        current = clean_text(sale)
        previous = clean_text(regular) if regular else ""
    else:
        amount = price.select_one(".amount")
        current, previous = clean_text(amount), ""
    amounts = [clean_text(x) for x in price.select('.amount') if clean_text(x)]
    displayed = ' | '.join(amounts) if amounts else current
    return current, previous, displayed

def parse_html(source: Path) -> list[dict[str, str]]:
    soup = BeautifulSoup(source.read_text(encoding="utf-8", errors="replace"), "html.parser")
    currency = extract_currency(soup)
    container = soup.select_one(".products")
    if not container:
        raise ValueError("No se encontró .products; el archivo no parece ser HTML de catálogo.")
    cards = container.select(":scope > .product-small")
    if not cards:
        cards = container.select(".product-small.col.product")
    products, seen_urls = [], set()
    for card in cards:
        anchor = card.select_one(".product-title a[href]")
        if not anchor:
            continue
        url = urljoin(BASE_URL, anchor.get("href", "").strip())
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        current, previous, displayed = extract_price(card)
        classes = set(card.get("class", []))
        out = "out-of-stock" in classes or "outofstock" in classes or bool(card.select_one(".out-of-stock-label"))
        products.append({
            "nombre": clean_text(anchor),
            "categoria": clean_text(card.select_one(".product-cat")),
            "precio_mostrado": current,
            "precio_anterior": previous,
            "precio_completo": displayed,
            "moneda": currency,
            "url": url,
            "imagen": image_url(card),
            "disponibilidad": "agotado" if out else "disponible",
        })
    return products

def is_challenge(html: bytes) -> bool:
    # Solo es bloqueo si hay señales de desafío Y no hay catálogo.
    # (Antes se buscaba "Cloudflare" a secas, que da falsos positivos.)
    has_catalog = b"product-small" in html
    has_challenge = b"Just a moment" in html or b"cf-chl-" in html or b"challenge-platform" in html and not has_catalog
    return has_challenge and not has_catalog

def fetch_urllib(url: str) -> bytes:
    request = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "es-AR,es;q=0.9,en;q=0.8",
    })
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            html = response.read()
            print(f"Descarga HTTP: {response.status} | Bytes: {len(html)}")
            return html
    except urllib.error.HTTPError as exc:
        raise SystemExit(
            f"ERROR_HTTP: PortalGames respondió HTTP {exc.code}. "
            "Cloudflare bloquea clientes sin navegador real; probá con --browser."
        ) from exc
    except Exception as exc:
        raise SystemExit(f"ERROR_DESCARGA: {type(exc).__name__}: {exc}") from exc

@contextmanager
def browser_session():
    """Mantiene un único Chrome, contexto y página durante toda la extracción."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(
            channel="chrome",
            headless=False,  # en CI correr con xvfb-run
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        context = browser.new_context(
            locale="es-AR",
            timezone_id="America/Argentina/Buenos_Aires",
            viewport={"width": 1366, "height": 768},
        )
        page = context.new_page()
        try:
            yield page
        finally:
            context.close()
            browser.close()

def fetch_browser(page, url: str, wait_seconds: int = 180) -> bytes:
    """Navega usando la página persistente, conservando cookies y sesión."""
    page.goto(url, wait_until="domcontentloaded", timeout=45000)
    # Espera el catálogo; si el sitio presenta un desafío, se conserva la respuesta
    # para auditarla y el flujo principal informa el bloqueo sin intentar evadirlo.
    try:
        page.wait_for_selector(".products .product-small", timeout=wait_seconds * 1000)
    except Exception:
        print(f"Aviso: no apareció el catálogo en {wait_seconds} segundos para {url}.")
    html = page.content().encode("utf-8")
    print(f"Descarga con Chrome real | Bytes: {len(html)} | URL: {url}")
    return html

def next_page_url(html: bytes, current_url: str) -> str | None:
    """Obtiene el siguiente enlace real de WooCommerce; no inventa rutas /page/N/."""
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
            if candidate and candidate != current_url:
                return candidate
    # Algunos temas solo publican rel=next en el <head>.
    link = soup.find("link", rel=lambda value: value and "next" in value, href=True)
    if link:
        candidate = urljoin(current_url, link.get("href", "").strip())
        if candidate and candidate != current_url:
            return candidate
    return None

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", help="Ruta a un HTML local o URL de la categoría")
    parser.add_argument("--out", type=Path, default=Path("portal_ps3_anime_prueba"))
    parser.add_argument("--browser", action="store_true", help="Descargar con Chrome real (Playwright) en vez de urllib")
    parser.add_argument("--max-pages", type=int, default=20, help="Máximo de páginas a recorrer para evitar bucles")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    if args.source.startswith(("http://", "https://")):
        products_by_url = {}
        page_url = args.source
        visited_pages = set()

        session = browser_session() if args.browser else nullcontext(None)
        with session as browser_page:
            for page_number in range(1, args.max_pages + 1):
                if page_url in visited_pages:
                    print(f"Fin de paginación: URL repetida en página {page_number}.")
                    break
                visited_pages.add(page_url)
    
                html = fetch_browser(browser_page, page_url) if args.browser else fetch_urllib(page_url)
                html_path = args.out / f"html_pagina_{page_number}.html"
                html_path.write_bytes(html)  # conservar cada respuesta para auditar la paginación
    
                if is_challenge(html):
                    raise SystemExit(
                        f"BLOQUEO_CLOUDFLARE: PortalGames devolvió una página de protección "
                        f"al consultar la página {page_number}."
                    )
    
                page_products = parse_html(html_path)
                new_count = 0
                for product in page_products:
                    if product["url"] not in products_by_url:
                        products_by_url[product["url"]] = product
                        new_count += 1
    
                print(
                    f"Página {page_number}: {len(page_products)} productos detectados, "
                    f"{new_count} nuevos."
                )
    
                next_url = next_page_url(html, page_url)
                if not next_url:
                    print(f"Fin de paginación: página {page_number} sin enlace siguiente.")
                    break
                page_url = next_url
            else:
                print(f"Aviso: se alcanzó el límite de {args.max_pages} páginas.")
    

        products = list(products_by_url.values())
    else:
        source = Path(args.source)
        if not source.is_file():
            raise SystemExit(f"No se encontró el HTML de prueba: {source}")
        print(f"Fuente local: {source}")
        products = parse_html(source)

    if not products:
        raise SystemExit("El extractor no encontró productos; se considera fallo de la prueba.")
    (args.out / "productos.json").write_text(json.dumps(products, ensure_ascii=False, indent=2), encoding="utf-8")
    with (args.out / "productos.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(products[0]))
        writer.writeheader()
        writer.writerows(products)
    print(f"Productos únicos extraídos: {len(products)}")
    print(f"Disponibles: {sum(p['disponibilidad'] == 'disponible' for p in products)}")
    print(f"Agotados: {sum(p['disponibilidad'] == 'agotado' for p in products)}")
    print(f"Sin precio: {sum(not p['precio_mostrado'] for p in products)}")
    print(f"Sin imagen: {sum(not p['imagen'] for p in products)}")
    print(f"Monedas: {sorted({p['moneda'] for p in products})}")
    for p in products:
        print(f"- {p['nombre']} | {p['precio_mostrado']} {p['moneda']} | {p['disponibilidad']}")

if __name__ == "__main__":
    main()
