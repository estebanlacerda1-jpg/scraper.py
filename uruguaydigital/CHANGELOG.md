# UruguayDigital — prueba mult categoría

## 2026-12-30
- Se amplía la prueba PS4 a un scraper mult categoría con la misma lógica de extracción validada.
- Categorías configuradas: PS3, PS4, PS5, Xbox, PC, Nintendo, Gift Cards, PlayStation Plus, Xbox Game Pass y Robux.
- Se excluyen estrenos, packs y preventas. También se omiten listados promocionales como más vendidos.
- Se conserva la estructura CSV: source, category, name, price, currency, price_raw, url.
- La deduplicación se realiza por URL + categoría para no borrar la clasificación legítima de un producto en varias categorías.
- Cada categoría registra su propio estado; HTTP 403/404 en la primera página se marca como categoría no accesible y no como categoría vacía normal.
- Se guardan HTML de diagnóstico por categoría y página.
- No se modifica Main. Todo queda en la rama prueba/uruguaydigital-ps4.
- Pendiente de validar en ejecución real los slugs de Xbox Game Pass y Robux; si no coinciden con el sitio, el log los marcará como HTTP 404 y se ajustarán antes de darlo por terminado.
