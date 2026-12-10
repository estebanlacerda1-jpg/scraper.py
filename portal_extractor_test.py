#!/usr/bin/env python3
"""Extractor aislado de PortalGames para validar HTML guardado.
No realiza requests ni modifica el scraper general.
"""
from __future__ import annotations
import argparse, csv, json, re
from pathlib import Path
from urllib.parse import urljoin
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
    currencies = set(re.findall(r'"currency"\\s*:\\s*"([A-Z]{3})"', str(soup)))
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
    return current, previous, clean_text(price)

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

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("html", type=Path)
    parser.add_argument("--out", type=Path, default=Path("portal_ps3_anime_prueba"))
    args = parser.parse_args()
    if not args.html.is_file():
        raise SystemExit(f"No se encontró el HTML de prueba: {args.html}")
    products = parse_html(args.html)
    if not products:
        raise SystemExit("El extractor no encontró productos; se considera fallo de la prueba.")
    args.out.mkdir(parents=True, exist_ok=True)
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
