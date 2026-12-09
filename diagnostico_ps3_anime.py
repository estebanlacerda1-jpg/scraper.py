import asyncio
import json
import os
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

URL = "https://portalgames.com.ar/product-category/juegos-ps3/anime/"
OUT = Path("diagnostico_ps3_anime")
OUT.mkdir(exist_ok=True)

def log(message):
    line = f"[{datetime.now().isoformat(timespec='seconds')}] {message}"
    print(line, flush=True)

async def main():
    report = {
        "url": URL,
        "started_at": datetime.now().isoformat(),
        "response_status": None,
        "response_headers": {},
        "title": "",
        "final_url": "",
        "html_bytes": 0,
        "selector_counts": {},
        "product_like_links": [],
        "body_text_excerpt": "",
        "errors": [],
    }
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=os.getenv("HEADLESS", "0") != "0",
            channel="chrome" if os.getenv("REAL_CHROME", "1") == "1" else None,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        context = await browser.new_context(
            viewport={"width": 1366, "height": 900},
            locale="es-AR",
            timezone_id="America/Argentina/Buenos_Aires",
        )
        page = await context.new_page()
        responses = []

        page.on("response", lambda response: responses.append({
            "status": response.status,
            "url": response.url,
            "content_type": response.headers.get("content-type", ""),
        }) if "portalgames.com.ar" in response.url else None)

        try:
            response = await page.goto(URL, wait_until="domcontentloaded", timeout=60000)
            report["response_status"] = response.status if response else None
            report["response_headers"] = await response.all_headers() if response else {}
            log(f"HTTP inicial: {report['response_status']}")

            try:
                await page.wait_for_load_state("networkidle", timeout=20000)
            except Exception as exc:
                report["errors"].append(f"networkidle: {type(exc).__name__}: {exc}")
            await page.wait_for_timeout(12000)

            report["title"] = await page.title()
            report["final_url"] = page.url
            html = await page.content()
            report["html_bytes"] = len(html.encode("utf-8"))
            (OUT / "respuesta.html").write_text(html, encoding="utf-8")
            await page.screenshot(path=str(OUT / "captura.png"), full_page=True)

            soup = BeautifulSoup(html, "html.parser")
            selectors = [
                ".product-small", "li.product", ".product",
                ".products .product", "ul.products > li",
                ".woocommerce-loop-product__title",
                "a[href*='/product/']", ".price",
                ".woocommerce-pagination", ".page-numbers",
            ]
            for selector in selectors:
                report["selector_counts"][selector] = len(soup.select(selector))

            links = []
            seen = set()
            for node in soup.select("a[href]"):
                href = urljoin(page.url, node.get("href", ""))
                text = node.get_text(" ", strip=True)
                if "/product/" in href and href not in seen:
                    seen.add(href)
                    links.append({"text": text[:200], "url": href})
            report["product_like_links"] = links[:250]

            body = soup.body.get_text(" ", strip=True) if soup.body else soup.get_text(" ", strip=True)
            report["body_text_excerpt"] = body[:5000]
            report["cloudflare_markers"] = {
                marker: marker in (report["title"] + " " + html[:30000]).lower()
                for marker in ["just a moment", "cf-mitigated", "challenge-platform",
                               "checking your browser", "verify you are human"]
            }
            report["same_domain_responses"] = responses[:300]
            log(f"Título: {report['title']}")
            log(f"URL final: {report['final_url']}")
            log(f"HTML: {report['html_bytes']} bytes")
            log("Selectores: " + json.dumps(report["selector_counts"], ensure_ascii=False))
            log(f"Enlaces /product/: {len(links)}")
        except Exception as exc:
            report["errors"].append(f"{type(exc).__name__}: {exc}")
            log(f"ERROR: {type(exc).__name__}: {exc}")
            try:
                await page.screenshot(path=str(OUT / "captura_error.png"), full_page=True)
                (OUT / "respuesta_error.html").write_text(await page.content(), encoding="utf-8")
            except Exception:
                pass
        finally:
            await context.close()
            await browser.close()

    report["finished_at"] = datetime.now().isoformat()
    (OUT / "informe.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    log("Diagnóstico finalizado. Archivos en diagnostico_ps3_anime/")

if __name__ == "__main__":
    asyncio.run(main())
