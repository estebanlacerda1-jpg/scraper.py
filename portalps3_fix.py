import asyncio
import csv
import os
import random
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urldefrag

from bs4 import BeautifulSoup
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeoutError

# Inventario histórico validado: 18 PS3, 19 PS4, 8 PS5 y 1 Switch.
CATEGORIES = [
    ("PS3", "Anime", "https://portalgames.com.ar/product-category/juegos-ps3/anime/"),
    ("PS3", "Aventura", "https://portalgames.com.ar/product-category/juegos-ps3/aventura/"),
    ("PS3", "Baile", "https://portalgames.com.ar/product-category/juegos-ps3/baile/"),
    ("PS3", "Carreras", "https://portalgames.com.ar/product-category/juegos-ps3/carreras/"),
    ("PS3", "Combos", "https://portalgames.com.ar/product-category/juegos-ps3/combos/"),
    ("PS3", "Deportes", "https://portalgames.com.ar/product-category/juegos-ps3/deportes/"),
    ("PS3", "Estrategia", "https://portalgames.com.ar/product-category/juegos-ps3/estrategia-juegos-ps3/"),
    ("PS3", "Ideal para juntadas", "https://portalgames.com.ar/product-category/juegos-ps3/ideal-para-juntadas/"),
    ("PS3", "Lucha", "https://portalgames.com.ar/product-category/juegos-ps3/lucha/"),
    ("PS3", "Multi Jugador Local", "https://portalgames.com.ar/product-category/juegos-ps3/multi-jugador-local/"),
    ("PS3", "Para niños", "https://portalgames.com.ar/product-category/juegos-ps3/para-ninos/"),
    ("PS3", "Plataformas", "https://portalgames.com.ar/product-category/juegos-ps3/plataformas/"),
    ("PS3", "Retro", "https://portalgames.com.ar/product-category/juegos-ps3/retro/"),
    ("PS3", "Shooter", "https://portalgames.com.ar/product-category/juegos-ps3/shooter/"),
    ("PS3", "Terror", "https://portalgames.com.ar/product-category/juegos-ps3/terror/"),
    ("PS3", "Zombies", "https://portalgames.com.ar/product-category/juegos-ps3/zombies/"),
    ("PS3", "DLC", "https://portalgames.com.ar/product-category/juegos-ps3/dlc/"),
    ("PS3", "Season Pass", "https://portalgames.com.ar/product-category/juegos-ps3/season-pass/"),
    ("PS4", "Anime", "https://portalgames.com.ar/product-category/juegos-ps4/anime-juegos-ps4/"),
    ("PS4", "Aventura", "https://portalgames.com.ar/product-category/juegos-ps4/aventura-juegos-ps4/"),
    ("PS4", "Baile", "https://portalgames.com.ar/product-category/juegos-ps4/baile-juegos-ps4/"),
    ("PS4", "Carreras", "https://portalgames.com.ar/product-category/juegos-ps4/carreras-juegos-ps4/"),
    ("PS4", "Combos", "https://portalgames.com.ar/product-category/juegos-ps4/combos-juegos-ps4/"),
    ("PS4", "Deportes", "https://portalgames.com.ar/product-category/juegos-ps4/deportes-juegos-ps4/"),
    ("PS4", "Estrategia", "https://portalgames.com.ar/product-category/juegos-ps4/estrategia/"),
    ("PS4", "Ideal para juntadas", "https://portalgames.com.ar/product-category/juegos-ps4/ideal-para-juntadas-juegos-ps4/"),
    ("PS4", "Lucha", "https://portalgames.com.ar/product-category/juegos-ps4/lucha-juegos-ps4/"),
    ("PS4", "Multijugador Local", "https://portalgames.com.ar/product-category/juegos-ps4/multijugador-local/"),
    ("PS4", "Para niños", "https://portalgames.com.ar/product-category/juegos-ps4/para-ninos-juegos-ps4/"),
    ("PS4", "Plataformas", "https://portalgames.com.ar/product-category/juegos-ps4/plataformas-juegos-ps4/"),
    ("PS4", "Preventas", "https://portalgames.com.ar/product-category/juegos-ps4/preventas/"),
    ("PS4", "Realidad Virtual", "https://portalgames.com.ar/product-category/juegos-ps4/realidad-virtual/"),
    ("PS4", "Retro", "https://portalgames.com.ar/product-category/juegos-ps4/retro-juegos-ps4/"),
    ("PS4", "Shooter", "https://portalgames.com.ar/product-category/juegos-ps4/shooter-juegos-ps4/"),
    ("PS4", "Simuladores", "https://portalgames.com.ar/product-category/juegos-ps4/simuladores-juegos-ps4/"),
    ("PS4", "Terror", "https://portalgames.com.ar/product-category/juegos-ps4/terror-juegos-ps4/"),
    ("PS4", "Zombies", "https://portalgames.com.ar/product-category/juegos-ps4/zombies-juegos-ps4/"),
    ("PS5", "Aventura", "https://portalgames.com.ar/product-category/juegos-ps5/aventuraps5/"),
    ("PS5", "Baile", "https://portalgames.com.ar/product-category/juegos-ps5/baileps5/"),
    ("PS5", "Carreras", "https://portalgames.com.ar/product-category/juegos-ps5/carrerasps5/"),
    ("PS5", "Deportes", "https://portalgames.com.ar/product-category/juegos-ps5/deportesps5/"),
    ("PS5", "Lucha", "https://portalgames.com.ar/product-category/juegos-ps5/luchaps5/"),
    ("PS5", "Para niños", "https://portalgames.com.ar/product-category/juegos-ps5/ninosps5/"),
    ("PS5", "Plataformas", "https://portalgames.com.ar/product-category/juegos-ps5/plataformasps5/"),
    ("PS5", "Shooter", "https://portalgames.com.ar/product-category/juegos-ps5/shooterps5/"),
    ("Switch", "Juegos", "https://portalgames.com.ar/product-category/nintendo-switch/juegos/"),
]

BASE_DIR = Path(__file__).resolve().parent
LOG_FILE = BASE_DIR / "portalgames_definitivo.log.txt"
SUMMARY_CSV = BASE_DIR / "portalgames_categorias.csv"
PRODUCTS_CSV = BASE_DIR / "portalgames_productos.csv"
STATE_FILE = Path(os.getenv("PORTALGAMES_STATE_FILE", "/tmp/portalgames_state.json"))

HEADLESS = os.getenv("HEADLESS", "1") != "0"
USE_REAL_CHROME = os.getenv("REAL_CHROME", "0") == "1"
CATEGORY_DELAY = (5, 9)
PAGE_DELAY = (3, 5)
MAX_PAGES_PER_CATEGORY = 100
RETRIES_PER_PAGE = 2
CHALLENGE_WAIT_SECONDS = 20
MAX_RUNTIME_SECONDS = int(os.getenv("MAX_RUNTIME_SECONDS", "2400"))  # corta solo a los 40 min
MAX_CONSECUTIVE_BLOCKS = int(os.getenv("MAX_CONSECUTIVE_BLOCKS", "3"))  # corta si Cloudflare bloquea N categorías seguidas
PROXY_URL = os.getenv("PROXY_URL", "")  # opcional: http://user:pass@host:port
START_TS = time.monotonic()

def time_left():
    return MAX_RUNTIME_SECONDS - (time.monotonic() - START_TS)

CF_MARKERS = (
    "just a moment", "cf-mitigated", "challenge-platform",
    "checking your browser", "enable javascript and cookies to continue",
    "attention required", "verify you are human",
)

def log(message):
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {message}"
    print(line, flush=True)
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(line + "\n")

def normalize_url(url):
    return urldefrag((url or "").strip())[0]

def parse_amount(raw):
    text = (raw or "").strip()
    if not text:
        return None, ""
    upper = text.upper()
    if "U$S" in upper or "USD" in upper or "US$" in upper:
        currency = "USD"
    elif "UYU" in upper or "$U" in upper:
        currency = "UYU"
    elif "ARS" in upper or "$" in text:
        # El dominio y la tienda son argentinos; el símbolo $ sin otra marca
        # se interpreta como ARS, nunca como UYU.
        currency = "ARS"
    else:
        return None, "NO_IDENTIFICADA"

    cleaned = re.sub(r"[^\d,.\-]", "", text)
    if not cleaned:
        return None, currency
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        tail = cleaned.rsplit(",", 1)[-1]
        cleaned = cleaned.replace(",", ".") if len(tail) in (1, 2) else cleaned.replace(",", "")
    elif "." in cleaned:
        tail = cleaned.rsplit(".", 1)[-1]
        if len(tail) == 3:
            cleaned = cleaned.replace(".", "")
    try:
        return float(cleaned), currency
    except ValueError:
        return None, currency

def stock_status(card):
    classes = " ".join(card.get("class", [])).lower()
    text = card.get_text(" ", strip=True).lower()
    if "outofstock" in classes or "out-of-stock" in classes:
        return "AGOTADO"
    if any(x in text for x in ("agotado", "sin stock", "no disponible", "out of stock")):
        return "AGOTADO"
    if "instock" in classes or "in-stock" in classes:
        return "DISPONIBLE"
    if any(x in text for x in ("disponible", "en stock", "hay existencias")):
        return "DISPONIBLE"
    return "NO_VERIFICADO"

def first_attr(node, attrs):
    if not node:
        return ""
    for attr in attrs:
        value = node.get(attr)
        if value and not value.startswith("data:image"):
            return value.strip()
    return ""

def extract_products(html, page_url, platform, category, page_number):
    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select(".product-small, li.product, .product")
    products = []
    for card in cards:
        name_node = card.select_one(
            ".name.product-title a, .woocommerce-loop-product__title a, "
            "a.woocommerce-LoopProduct-link, a[href*='/product/']"
        )
        if not name_node:
            continue
        name = name_node.get_text(" ", strip=True)
        product_url = normalize_url(urljoin(page_url, name_node.get("href", "")))
        if not name or not product_url:
            continue

        price_nodes = card.select(".price ins .woocommerce-Price-amount, .price ins .amount")
        if not price_nodes:
            price_nodes = card.select(".price .woocommerce-Price-amount, .price .amount, .woocommerce-Price-amount")
        price_raw = price_nodes[-1].get_text(" ", strip=True) if price_nodes else ""
        price, currency = parse_amount(price_raw)

        image = card.select_one("img")
        image_url = first_attr(image, ("data-src", "data-lazy-src", "data-original", "src"))
        if image_url:
            image_url = urljoin(page_url, image_url)

        cat_node = card.select_one(".product-cat, .posted_in, .category")
        product_category = cat_node.get_text(" ", strip=True) if cat_node else category

        products.append({
            "platform": platform,
            "category": category,
            "name": name,
            "price": price,
            "price_raw": price_raw,
            "currency": currency,
            "stock": stock_status(card),
            "url": product_url,
            "image_url": image_url,
            "category_origin": category,
            "page": page_number,
            "product_category": product_category,
        })
    return products, soup

def cloudflare_detected(html, title=""):
    sample = f"{title}\n{html[:25000]}".lower()
    return any(marker in sample for marker in CF_MARKERS)

def next_page_url(soup, current_url):
    selectors = (
        "a.next.page-numbers", ".woocommerce-pagination a.next",
        "a[rel='next']", "a.next", "nav.woocommerce-pagination a.next",
    )
    for selector in selectors:
        node = soup.select_one(selector)
        href = node.get("href") if node else None
        if href:
            candidate = normalize_url(urljoin(current_url, href))
            if candidate != normalize_url(current_url):
                return candidate

    pagination = soup.select_one(".woocommerce-pagination, nav.pagination, .pagination")
    if pagination:
        current = pagination.select_one(".page-numbers.current")
        current_num = int(current.get_text(strip=True)) if current and current.get_text(strip=True).isdigit() else None
        if current_num is not None:
            for node in pagination.select("a.page-numbers"):
                label = node.get_text(strip=True)
                if label.isdigit() and int(label) == current_num + 1 and node.get("href"):
                    return normalize_url(urljoin(current_url, node["href"]))
    return None

async def close_popups(page):
    for selector in (
        "button:has-text('Aceptar')", "button:has-text('Cerrar')",
        "button:has-text('No, gracias')", ".mfp-close", "[aria-label='Close']",
    ):
        try:
            nodes = page.locator(selector)
            for index in range(min(await nodes.count(), 4)):
                item = nodes.nth(index)
                if await item.is_visible():
                    await item.click(timeout=1200)
        except Exception:
            pass

async def wait_for_challenge(page):
    deadline = CHALLENGE_WAIT_SECONDS
    for _ in range(deadline):
        try:
            title = await page.title()
            html = await page.content()
            if not cloudflare_detected(html, title):
                return True
        except Exception:
            pass
        await page.wait_for_timeout(1000)
    return False

async def fetch_page(page, url):
    last_status = None
    for attempt in range(1, RETRIES_PER_PAGE + 1):
        try:
            response = await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            last_status = response.status if response else None
            log(f"HTTP {last_status} | intento {attempt}/{RETRIES_PER_PAGE} | {url}")
            await page.wait_for_timeout(random.randint(1800, 3200))
            await close_popups(page)

            html = await page.content()
            title = await page.title()
            if cloudflare_detected(html, title):
                log(f"Cloudflare/desafío detectado. Esperando hasta {CHALLENGE_WAIT_SECONDS}s.")
                solved = await wait_for_challenge(page)
                if not solved:
                    log("El desafío sigue presente al terminar la espera.")
                    if attempt < RETRIES_PER_PAGE:
                        await asyncio.sleep(random.randint(12, 22))
                        continue
                    return None, last_status, "CLOUDFLARE_NO_RESUELTO"
                html = await page.content()

            if last_status == 404:
                return None, last_status, "HTTP_404"
            if last_status in (403, 429, 503) and not BeautifulSoup(html, "html.parser").select_one(".product-small, li.product, .product"):
                log(f"HTTP {last_status} sin tarjetas de producto; respuesta bloqueada o incompleta.")
                if attempt < RETRIES_PER_PAGE:
                    await asyncio.sleep(random.randint(12, 22))
                    continue
                return None, last_status, f"HTTP_{last_status}_SIN_PRODUCTOS"

            if last_status in (403, 429, 503) and not html:
                if attempt < RETRIES_PER_PAGE:
                    await asyncio.sleep(random.randint(12, 22))
                    continue
            return html, last_status, ""
        except PlaywrightTimeoutError as exc:
            log(f"Timeout navegando {url}: {exc}")
        except Exception as exc:
            log(f"Error navegando {url}: {type(exc).__name__}: {exc}")
        if attempt < RETRIES_PER_PAGE:
            await asyncio.sleep(random.randint(10, 20))
    return None, last_status, "ERROR_TRAS_REINTENTOS"

async def scrape_category(page, platform, category, start_url):
    log("=" * 72)
    log(f"INICIO {platform} | {category} | {start_url}")
    result = {
        "platform": platform, "category": category, "url": start_url,
        "http_status": "", "pages": 0, "products_found": 0,
        "unique_products": 0, "status": "OK", "products": [],
    }
    visited = set()
    current_url = start_url
    category_products = {}

    for page_number in range(1, MAX_PAGES_PER_CATEGORY + 1):
        if time_left() <= 0:
            result["status"] = "TIMEOUT_GLOBAL"
            log("Tiempo máximo global alcanzado; se corta la categoría.")
            break
        current_url = normalize_url(current_url)
        if not current_url or current_url in visited:
            log("Paginación detenida: URL vacía o repetida.")
            break
        visited.add(current_url)

        if page_number > 1:
            await asyncio.sleep(random.randint(*PAGE_DELAY))

        html, status, error = await fetch_page(page, current_url)
        result["http_status"] = status if status is not None else ""
        if html is None:
            result["status"] = error or "ERROR"
            log(f"Categoría interrumpida en página {page_number}: {result['status']}")
            break

        products, soup = extract_products(html, current_url, platform, category, page_number)
        result["pages"] = page_number
        result["products_found"] += len(products)
        for product in products:
            key = product["url"]
            if key in category_products:
                continue
            category_products[key] = product

        log(f"Página {page_number}: {len(products)} productos; acumulado único categoría: {len(category_products)}")
        following = next_page_url(soup, current_url)
        if not following:
            log("No se encontró enlace de página siguiente; fin de categoría.")
            break
        if following in visited:
            log("El enlace siguiente apunta a una página ya visitada; se corta el ciclo.")
            break
        current_url = following
    else:
        result["status"] = "LIMITE_PAGINAS"

    result["products"] = list(category_products.values())
    result["unique_products"] = len(result["products"])
    if result["pages"] == 0 and result["status"] == "OK":
        result["status"] = "SIN_PAGINAS"
    result["products_found"] = result["unique_products"]
    log(f"FIN {platform} | {category} | páginas={result['pages']} | únicos={result['unique_products']} | estado={result['status']}")
    return result

def write_csvs(results):
    summary_fields = ["platform", "category", "url", "http_status", "pages", "products_found", "status"]
    with SUMMARY_CSV.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=summary_fields)
        writer.writeheader()
        for item in results:
            writer.writerow({key: item.get(key, "") for key in summary_fields})

    unique = {}
    category_sources = {}
    for result in results:
        for product in result["products"]:
            url = product["url"]
            category_sources.setdefault(url, [])
            origin = f"{product['platform']} - {product['category']}"
            if origin not in category_sources[url]:
                category_sources[url].append(origin)
            if url not in unique:
                unique[url] = product

    product_fields = [
        "platform", "category", "name", "price", "price_raw", "currency",
        "stock", "url", "image_url", "category_origin", "categories",
        "page", "product_category",
    ]
    with PRODUCTS_CSV.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=product_fields)
        writer.writeheader()
        for url, product in unique.items():
            row = dict(product)
            row["categories"] = " | ".join(category_sources[url])
            writer.writerow(row)
    return len(unique)

async def main():
    LOG_FILE.write_text("", encoding="utf-8")
    log("PORTALGAMES - CUARENTENA | SCRAPER COMPLETO")
    log(f"Categorías configuradas: {len(CATEGORIES)} (PS3=18, PS4=19, PS5=8, Switch=1)")
    log(f"Headless={HEADLESS} | Chrome real={USE_REAL_CHROME} | límite páginas/categoría={MAX_PAGES_PER_CATEGORY}")

    async with async_playwright() as playwright:
        launch = {
            "headless": HEADLESS,
            "args": ["--disable-blink-features=AutomationControlled", "--no-sandbox", "--disable-dev-shm-usage"],
        }
        if USE_REAL_CHROME:
            launch["channel"] = "chrome"
        if PROXY_URL:
            launch["proxy"] = {"server": PROXY_URL}
        browser = await playwright.chromium.launch(**launch)

        context_options = {
            "viewport": {"width": 1366, "height": 768},
            "locale": "es-AR",
            "timezone_id": "America/Argentina/Buenos_Aires",
            "java_script_enabled": True,
            "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36",
        }
        if USE_REAL_CHROME:
            # Con Chrome real se usa su user agent nativo: uno falso (Windows/140) no coincide con el navegador y delata el bot.
            context_options.pop("user_agent", None)
        if STATE_FILE.exists():
            try:
                context_options["storage_state"] = str(STATE_FILE)
                log("Se carga estado de sesión previo desde almacenamiento temporal.")
            except Exception as exc:
                log(f"No se pudo preparar estado previo: {exc}")

        context = await browser.new_context(**context_options)
        await context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
        async def block_heavy(route):
            if route.request.resource_type in ("image", "media", "font"):
                await route.abort()
            else:
                await route.continue_()
        await context.route("**/*", block_heavy)
        page = await context.new_page()
        results = []
        blocked_streak = 0
        try:
            for index, (platform, category, url) in enumerate(CATEGORIES):
                if time_left() <= 0:
                    log("Tiempo máximo global alcanzado; se guardan resultados parciales.")
                    break
                if blocked_streak >= MAX_CONSECUTIVE_BLOCKS:
                    log(f"{blocked_streak} categorías seguidas bloqueadas por Cloudflare/HTTP; se aborta y se guarda lo parcial.")
                    break
                if index:
                    delay = random.randint(*CATEGORY_DELAY)
                    log(f"Espera entre categorías: {delay}s")
                    await asyncio.sleep(delay)
                res = await scrape_category(page, platform, category, url)
                results.append(res)
                st = res["status"]
                if st.startswith("CLOUDFLARE") or st.startswith("HTTP_4") or st.startswith("HTTP_5") or st.startswith("ERROR"):
                    if st != "HTTP_404":
                        blocked_streak += 1
                else:
                    blocked_streak = 0
                try:
                    await context.storage_state(path=str(STATE_FILE))
                except Exception as exc:
                    log(f"No se pudo guardar estado de sesión temporal: {exc}")
        finally:
            await context.close()
            await browser.close()

    unique_count = write_csvs(results)
    log("=" * 72)
    log("RESUMEN FINAL POR PLATAFORMA")
    for platform in ("PS3", "PS4", "PS5", "Switch"):
        subset = [r for r in results if r["platform"] == platform]
        log(f"{platform}: {sum(r['products_found'] for r in subset)} productos por categoría; {len(subset)} categorías")
    log(f"Categorías completadas: {sum(1 for r in results if r['status'] == 'OK')}/{len(CATEGORIES)}")
    log(f"Productos únicos globales por URL: {unique_count}")
    log(f"CSV categorías: {SUMMARY_CSV}")
    log(f"CSV productos: {PRODUCTS_CSV}")
    log(f"LOG: {LOG_FILE}")

if __name__ == "__main__":
    asyncio.run(main())