"""
Prerender router — crawler-friendly HTML for a client-side React SPA.

The storefront is a Create-React-App SPA: the initial HTML is an empty
shell, and products load via JavaScript. Human browsers run that JS and
see everything, but Googlebot (and other crawlers) mostly see the empty
shell plus a "please enable JavaScript" message, so category and product
pages get classified "Crawled - currently not indexed" and never rank.

This router serves a fully-rendered, content-rich HTML version of the
indexable pages — product listings, product details, collections — with
real product names, prices, descriptions, images, meta tags and JSON-LD.
Vercel rewrites ONLY crawler traffic (matched by user-agent in
vercel.json) to these endpoints; real users keep getting the fast SPA.

Mounted at /api/prerender/* . So Vercel maps, bot-only:
    /products                      -> /api/prerender/products
    /products?category=pooja       -> /api/prerender/products?category=pooja
    /products/<id>                 -> /api/prerender/products/<id>
    /collection/<slug>             -> /api/prerender/collection/<slug>

Everything here is read-only and public — same data the public products
API already returns. No auth, no writes.
"""
from fastapi import APIRouter, Response, Query
from typing import Optional
from datetime import datetime, timezone, timedelta
import html

router = APIRouter(prefix="/prerender", tags=["Prerender"])

_db = None

def init_router(db):
    global _db
    _db = db

BASE_URL = "https://www.paridhaancreations.xyz"
SITE_NAME = "Paridhaan Creations"
DEFAULT_DESC = (
    "Shop authentic Indian handicrafts, brass pooja articles, Laddu Gopal "
    "dresses and traditional decor at Paridhaan Creations. Handcrafted by "
    "artisans from Vrindavan. Free shipping above Rs.999."
)


def _esc(value) -> str:
    """HTML-escape any value for safe insertion into markup."""
    if value is None:
        return ""
    return html.escape(str(value), quote=True)


def _price(value) -> str:
    try:
        return f"{float(value):,.0f}"
    except (TypeError, ValueError):
        return ""


def _page(title: str, description: str, canonical_path: str, body: str,
          extra_head: str = "") -> str:
    """
    Wrap body content in a complete, crawlable HTML document with the
    meta tags Google needs. canonical_path starts with '/'.
    """
    canonical = f"{BASE_URL}{canonical_path}"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(title)}</title>
<meta name="description" content="{_esc(description)}">
<meta name="robots" content="index, follow, max-image-preview:large">
<link rel="canonical" href="{_esc(canonical)}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{_esc(SITE_NAME)}">
<meta property="og:title" content="{_esc(title)}">
<meta property="og:description" content="{_esc(description)}">
<meta property="og:url" content="{_esc(canonical)}">
<meta property="og:locale" content="en_IN">
{extra_head}
</head>
<body>
<header>
<a href="{BASE_URL}/"><strong>{_esc(SITE_NAME)}</strong></a>
<nav aria-label="Primary">
<a href="{BASE_URL}/">Home</a>
<a href="{BASE_URL}/products">All Products</a>
<a href="{BASE_URL}/astro">Astro</a>
<a href="{BASE_URL}/support">Support</a>
</nav>
</header>
<main>
{body}
</main>
<footer>
<p>&copy; {datetime.now(timezone.utc).year} {_esc(SITE_NAME)}. Handcrafted in Vrindavan, India.</p>
</footer>
</body>
</html>"""


def _product_card(p: dict) -> str:
    """One product as crawlable HTML with a link to its real page."""
    pid = p.get("product_id") or p.get("id") or ""
    name = p.get("name") or "Product"
    price = _price(p.get("price"))
    compare = _price(p.get("compare_at_price")) if p.get("compare_at_price") else ""
    img = (p.get("images") or [None])[0]
    desc = (p.get("description") or "")[:160]
    in_stock = (p.get("stock") or 0) > 0

    img_html = (
        f'<img src="{_esc(img)}" alt="{_esc(name)}" width="300" height="300" loading="lazy">'
        if img else ""
    )
    price_html = f"₹{price}"
    if compare:
        price_html = f'₹{price} <del>₹{compare}</del>'

    return f"""<li>
<a href="{BASE_URL}/products/{_esc(pid)}">
{img_html}
<h2>{_esc(name)}</h2>
</a>
<p>{price_html} &middot; {'In stock' if in_stock else 'Out of stock'}</p>
<p>{_esc(desc)}</p>
</li>"""


@router.get("/products", response_class=Response)
async def prerender_products(
    category: Optional[str] = None,
    subcategory: Optional[str] = None,
    search: Optional[str] = None,
):
    """Crawlable HTML for the product listing (optionally filtered)."""
    query = {"is_active": {"$ne": False}}
    if category:
        query["category"] = category
    if subcategory:
        query["subcategory"] = subcategory
    if search:
        query["$or"] = [
            {"name": {"$regex": search, "$options": "i"}},
            {"description": {"$regex": search, "$options": "i"}},
        ]

    products = []
    cat_name = None
    if _db is not None:
        products = await _db.products.find(query, {"_id": 0}).limit(100).to_list(100)
        if category:
            cat = await _db.categories.find_one({"slug": category}, {"_id": 0, "name": 1})
            cat_name = cat.get("name") if cat else None

    heading = cat_name or (f'Search: "{search}"' if search else "All Products")
    canonical_path = "/products"
    if category:
        canonical_path += f"?category={category}"
        if subcategory:
            canonical_path += f"&subcategory={subcategory}"

    title = f"{heading} | {SITE_NAME}"
    desc = (
        f"Browse {heading.lower()} at {SITE_NAME}. "
        f"{len(products)} authentic handcrafted products. "
        "Free shipping above Rs.999, COD available."
    ) if products else DEFAULT_DESC

    if products:
        items = "\n".join(_product_card(p) for p in products)
        body = f"""<h1>{_esc(heading)}</h1>
<p>{len(products)} products available at {_esc(SITE_NAME)}.</p>
<ul>
{items}
</ul>"""
    else:
        body = f"""<h1>{_esc(heading)}</h1>
<p>No products are currently listed in this category. Browse
<a href="{BASE_URL}/products">all products</a>.</p>"""

    # ItemList JSON-LD so Google understands the collection
    list_items = []
    for i, p in enumerate(products[:30], start=1):
        pid = p.get("product_id") or ""
        list_items.append(
            '{"@type":"ListItem","position":%d,"url":"%s/products/%s","name":"%s"}'
            % (i, BASE_URL, _esc(pid), _esc((p.get("name") or "").replace('"', "'")))
        )
    jsonld = (
        '<script type="application/ld+json">'
        '{"@context":"https://schema.org","@type":"ItemList","itemListElement":['
        + ",".join(list_items) + "]}</script>"
    ) if list_items else ""

    htmlout = _page(title, desc, canonical_path, body, extra_head=jsonld)
    return Response(content=htmlout, media_type="text/html; charset=utf-8",
                    headers={"Cache-Control": "public, max-age=1800, s-maxage=1800"})


@router.get("/products/{product_id}", response_class=Response)
async def prerender_product_detail(product_id: str):
    """Crawlable HTML for a single product detail page."""
    product = None
    if _db is not None:
        product = await _db.products.find_one({"product_id": product_id}, {"_id": 0})

    if not product:
        body = (f'<h1>Product not found</h1><p>Browse '
                f'<a href="{BASE_URL}/products">all products</a>.</p>')
        htmlout = _page(f"Product not found | {SITE_NAME}", DEFAULT_DESC,
                        f"/products/{product_id}", body)
        return Response(content=htmlout, media_type="text/html; charset=utf-8",
                        status_code=404)

    name = product.get("name") or "Product"
    desc_full = product.get("description") or name
    price = _price(product.get("price"))
    compare = _price(product.get("compare_at_price")) if product.get("compare_at_price") else ""
    images = product.get("images") or []
    in_stock = (product.get("stock") or 0) > 0
    material = product.get("material")
    tags = product.get("tags") or []
    canonical_path = f"/products/{product_id}"

    title = f"{name} - Buy Online | {SITE_NAME}"
    meta_desc = (f"{desc_full[:150]}. Price: Rs.{price}. "
                 f"{'In Stock' if in_stock else 'Out of Stock'}. "
                 "Free shipping above Rs.999.")

    imgs_html = "\n".join(
        f'<img src="{_esc(u)}" alt="{_esc(name)} - image {i+1}" width="500" height="500">'
        for i, u in enumerate(images[:5])
    )
    price_html = f"₹{price}"
    if compare:
        price_html = f'₹{price} <del>₹{compare}</del>'
    extra = ""
    if material:
        extra += f"<p>Material: {_esc(material)}</p>"
    if tags:
        extra += "<p>Tags: " + ", ".join(_esc(t) for t in tags) + "</p>"

    body = f"""<article>
<h1>{_esc(name)}</h1>
{imgs_html}
<p><strong>{price_html}</strong></p>
<p>{'In stock — ready to ship' if in_stock else 'Currently out of stock'}</p>
<h2>Description</h2>
<p>{_esc(desc_full)}</p>
{extra}
<p><a href="{BASE_URL}/products/{_esc(product_id)}">View this product and buy at {_esc(SITE_NAME)}</a></p>
<p><a href="{BASE_URL}/products">Browse all products</a></p>
</article>"""

    # Product JSON-LD
    valid_until = (datetime.now(timezone.utc) + timedelta(days=30)).strftime("%Y-%m-%d")
    img_json = ",".join('"%s"' % _esc(u) for u in images[:5])
    jsonld = (
        '<script type="application/ld+json">'
        '{"@context":"https://schema.org","@type":"Product",'
        f'"name":"{_esc(name).replace(chr(34), chr(39))}",'
        f'"description":"{_esc(desc_full[:300]).replace(chr(34), chr(39))}",'
        f'"image":[{img_json}],'
        f'"sku":"{_esc(product_id)}",'
        f'"brand":{{"@type":"Brand","name":"{_esc(SITE_NAME)}"}},'
        '"offers":{"@type":"Offer",'
        f'"url":"{BASE_URL}/products/{_esc(product_id)}",'
        f'"price":"{price or 0}","priceCurrency":"INR",'
        f'"priceValidUntil":"{valid_until}",'
        f'"availability":"https://schema.org/{"InStock" if in_stock else "OutOfStock"}",'
        '"itemCondition":"https://schema.org/NewCondition"}}'
        "</script>"
    )

    htmlout = _page(title, meta_desc, canonical_path, body, extra_head=jsonld)
    return Response(content=htmlout, media_type="text/html; charset=utf-8",
                    headers={"Cache-Control": "public, max-age=1800, s-maxage=1800"})


@router.get("/collection/{slug}", response_class=Response)
async def prerender_collection(slug: str):
    """Crawlable HTML for a collection page."""
    coll = None
    products = []
    if _db is not None:
        coll = await _db.collections.find_one({"slug": slug}, {"_id": 0})
        if coll:
            pids = coll.get("product_ids") or []
            if pids:
                products = await _db.products.find(
                    {"product_id": {"$in": pids}, "is_active": {"$ne": False}},
                    {"_id": 0}
                ).limit(100).to_list(100)

    name = (coll or {}).get("name") or slug.replace("-", " ").title()
    title = f"{name} | {SITE_NAME}"
    desc = (coll or {}).get("description") or f"Shop the {name} collection at {SITE_NAME}."

    if products:
        items = "\n".join(_product_card(p) for p in products)
        body = f"<h1>{_esc(name)}</h1><p>{_esc(desc)}</p><ul>{items}</ul>"
    else:
        body = (f"<h1>{_esc(name)}</h1><p>{_esc(desc)}</p>"
                f'<p>Browse <a href="{BASE_URL}/products">all products</a>.</p>')

    htmlout = _page(title, desc[:160], f"/collection/{slug}", body)
    return Response(content=htmlout, media_type="text/html; charset=utf-8",
                    headers={"Cache-Control": "public, max-age=1800, s-maxage=1800"})
