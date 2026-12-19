#!/usr/bin/env python3
"""Extractor aislado de PortalGames.
- HTML local: parsea directo.
- URL: descarga con urllib (suele dar 403 desde GitHub Actions) o, con --browser,
  usa Chrome real vía Playwright (en CI correr con xvfb-run).
"""
from __future__ import annotations
import argparse, csv, json, re, time, urllib.request, urllib.error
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
        page_text = clean_text(soup).lower()
        empty_markers = (
            "no se han encontrado productos",
            "no se encontraron productos",
            "no hay productos",
            "no products were found",
            "no products found",
            "no products were found matching your selection",
        )
        if any(marker in page_text for marker in empty_markers):
            return []
        raise ValueError("No se encontró .products ni un mensaje explícito de catálogo vacío; HTML inesperado.")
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
    """Detecta páginas de bloqueo/desafío, sin confundirlas con un catálogo."""
    text = html.decode("utf-8", errors="ignore").lower()
    has_catalog = "product-small" in text
    signals = (
        "access denied", "attention required", "just a moment",
        "checking your browser", "verify you are human",
        "cf-chl-", "challenge-platform", "cloudflare ray id",
    )
    return (not has_catalog) and any(signal in text for signal in signals)


def save_category_products(out_dir: Path, products: list[dict[str, str]]) -> None:
    """Guarda el avance después de cada página para no perder resultados parciales."""
    if not products:
        return
    (out_dir / "productos.json").write_text(
        json.dumps(products, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (out_dir / "productos.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(products[0]))
        writer.writeheader()
        writer.writerows(products)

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

class BrowserSession:
    """Chrome persistente con contexto renovable entre categorías y reintentos."""
    def __init__(self, browser):
        self.browser = browser
        self.context = None
        self.page = None
        self.reset()

    def reset(self):
        # Cierra cookies/sesión anteriores y crea un contexto limpio.
        if self.context:
            self.context.close()
        self.context = self.browser.new_context(
            locale="es-AR",
            timezone_id="America/Argentina/Buenos_Aires",
            viewport={"width": 1366, "height": 768},
        )
        self.page = self.context.new_page()

    def close(self):
        if self.context:
            self.context.close()


@contextmanager
def browser_session():
    """Mantiene Chrome abierto y renueva el contexto cuando hace falta."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(
            channel="chrome",
            headless=False,  # en CI correr con xvfb-run
            args=["--no-sandbox"],
        )
        session = BrowserSession(browser)
        try:
            yield session
        finally:
            session.close()
            browser.close()

def fetch_browser(session, url: str, wait_seconds: int = 35) -> bytes:
    """Carga una página con Chrome; el contexto puede renovarse entre intentos."""
    session.page.goto(url, wait_until="domcontentloaded", timeout=60000)
    try:
        session.page.wait_for_selector(".products .product-small", timeout=wait_seconds * 1000)
    except Exception:
        print(f"Aviso: no apareció el catálogo en {wait_seconds} segundos para {url}.")
    html = session.page.content().encode("utf-8")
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

def extract_category(url: str, out_dir: Path, args, browser_page=None) -> tuple[list[dict[str, str]], str]:
    """Extrae una categoría completa; devuelve productos y estado sin detener el lote."""
    out_dir.mkdir(parents=True, exist_ok=True)
    products_by_url = {}
    page_url = url
    visited_pages = set()
    status = "OK"

    last_page = 0
    for page_number in range(1, args.max_pages + 1):
        if page_url in visited_pages:
            status = "URL_REPETIDA"
            print(f"Fin de paginación: URL repetida en página {page_number}.")
            break
        visited_pages.add(page_url)

        html = b""
        page_ok = False
        for attempt in range(1, args.retries + 1):
            try:
                html = fetch_browser(browser_page, page_url, args.wait_seconds) if args.browser else fetch_urllib(page_url)
                (out_dir / f"html_pagina_{page_number}_intento_{attempt}.html").write_bytes(html)
                if is_challenge(html):
                    print(f"Cloudflare/bloqueo detectado | página {page_number} | intento {attempt}/{args.retries}.")
                    if attempt < args.retries:
                        # Renovar contexto y dar tiempo al servidor antes del siguiente intento.
                        if args.browser and browser_page is not None:
                            browser_page.reset()
                        pause = args.retry_delay * attempt
                        print(f"Renovando sesión y esperando {pause}s antes de reintentar.")
                        time.sleep(pause)
                        continue
                    status = "BLOQUEO_CLOUDFLARE"
                    break
                page_ok = True
                break
            except Exception as exc:
                print(f"Error de descarga | página {page_number} | intento {attempt}/{args.retries}: {type(exc).__name__}: {exc}")
                if attempt < args.retries:
                    pause = args.retry_delay * attempt
                    print(f"Esperando {pause}s antes del siguiente intento.")
                    time.sleep(pause)
                else:
                    status = f"ERROR_DESCARGA: {type(exc).__name__}: {exc}"
        if not page_ok:
            if status == "OK":
                status = "ERROR_DESCARGA"
            print(f"{status}: se conserva lo recuperado y se pasa a la siguiente categoría.")
            break

        (out_dir / f"html_pagina_{page_number}.html").write_bytes(html)

        try:
            page_products = parse_html(out_dir / f"html_pagina_{page_number}.html")
        except Exception as exc:
            status = f"ERROR_PARSE: {type(exc).__name__}: {exc}"
            print(status)
            break

        new_count = 0
        for product in page_products:
            if product["url"] not in products_by_url:
                products_by_url[product["url"]] = product
                new_count += 1

        last_page = page_number
        print(f"Página {page_number}: {len(page_products)} productos detectados, {new_count} nuevos.")
        save_category_products(out_dir, list(products_by_url.values()))
        next_url = next_page_url(html, page_url)
        if not next_url:
            print(f"Fin de paginación: página {page_number} sin enlace siguiente.")
            break
        page_url = next_url
    else:
        status = "LIMITE_PAGINAS"
        print(f"Aviso: se alcanzó el límite de {args.max_pages} páginas.")

    products = list(products_by_url.values())
    if products:
        save_category_products(out_dir, products)
    elif status == "OK":
        status = "VACIA"
        print("Categoría vacía: página válida sin productos.")
    print(f"Última página procesada correctamente: {last_page}")
    return products, status


def save_batch_report(out_dir: Path, report: list[dict]) -> None:
    (out_dir / "informe_categorias.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (out_dir / "informe_categorias.csv").open("w", newline="", encoding="utf-8-sig") as f:
        fields = ["plataforma", "categoria", "url", "estado", "productos_unicos", "disponibles", "agotados", "sin_precio", "sin_imagen"]
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(report)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", nargs="?", help="Ruta a HTML local o URL de una categoría")
    parser.add_argument("--categories-file", type=Path, help="JSON con categorías para prueba masiva")
    parser.add_argument("--out", type=Path, default=Path("resultados_portalgames"))
    parser.add_argument("--browser", action="store_true", help="Usar Chrome real (Playwright)")
    parser.add_argument("--max-pages", type=int, default=20, help="Máximo de páginas por categoría")
    parser.add_argument("--wait-seconds", type=int, default=35, help="Espera máxima del catálogo por intento")
    parser.add_argument("--retries", type=int, default=3, help="Intentos máximos por página")
    parser.add_argument("--retry-delay", type=int, default=8, help="Pausa base entre reintentos, en segundos")
    args = parser.parse_args()

    if args.categories_file:
        categories = json.loads(args.categories_file.read_text(encoding="utf-8"))
        if not isinstance(categories, list) or not categories:
            raise SystemExit("El archivo de categorías debe contener una lista JSON no vacía.")
        report = []
        all_products = {}
        session = browser_session() if args.browser else nullcontext(None)
        with session as browser_page:
            for index, category in enumerate(categories, start=1):
                name = category["categoria"]
                platform = category["plataforma"]
                url = category["url"]
                slug = re.sub(r"[^a-z0-9]+", "-", f"{platform}-{name}".lower()).strip("-")
                print(f"\n===== [{index}/{len(categories)}] {platform} | {name} =====")
                # Cada categoría empieza con un contexto limpio para aislar sesiones.
                if args.browser and browser_page is not None:
                    browser_page.reset()
                products, status = extract_category(
                    url, args.out / slug, args, browser_page
                )
                for product in products:
                    all_products.setdefault(product["url"], product)
                report.append({
                    "plataforma": platform,
                    "categoria": name,
                    "url": url,
                    "estado": status,
                    "productos_unicos": len(products),
                    "disponibles": sum(p["disponibilidad"] == "disponible" for p in products),
                    "agotados": sum(p["disponibilidad"] == "agotado" for p in products),
                    "sin_precio": sum(not p["precio_mostrado"] for p in products),
                    "sin_imagen": sum(not p["imagen"] for p in products),
                })
                print(f"Resultado categoría: {status} | {len(products)} productos únicos")

        args.out.mkdir(parents=True, exist_ok=True)
        save_batch_report(args.out, report)
        merged = list(all_products.values())
        if merged:
            (args.out / "todos_los_productos.json").write_text(
                json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            with (args.out / "todos_los_productos.csv").open("w", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(f, fieldnames=list(merged[0]))
                writer.writeheader()
                writer.writerows(merged)
        print("\n===== RESUMEN DEL LOTE =====")
        print(f"Categorías procesadas: {len(report)}")
        print(f"Categorías OK: {sum(x['estado'] == 'OK' for x in report)}")
        print(f"Con bloqueo Cloudflare: {sum(x['estado'] == 'BLOQUEO_CLOUDFLARE' for x in report)}")
        print(f"Categorías vacías: {sum(x['estado'] == 'VACIA' for x in report)}")
        print(f"Sin productos (estado legado): {sum(x['estado'] == 'SIN_PRODUCTOS' for x in report)}")
        print(f"Con errores de descarga/parseo: {sum(x['estado'].startswith(('ERROR_', 'URL_REPETIDA', 'LIMITE_')) for x in report)}")
        print(f"Productos únicos globales: {len(merged)}")
        return

    if not args.source:
        parser.error("Indicá una URL/HTML o --categories-file.")
    args.out.mkdir(parents=True, exist_ok=True)
    if args.source.startswith(("http://", "https://")):
        session = browser_session() if args.browser else nullcontext(None)
        with session as browser_page:
            products, status = extract_category(args.source, args.out, args, browser_page)
        if not products:
            raise SystemExit(f"El extractor no encontró productos. Estado: {status}")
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
