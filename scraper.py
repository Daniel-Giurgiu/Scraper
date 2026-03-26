import asyncio
import json
import re
from urllib.parse import urljoin, urlparse
import aiohttp
from bs4 import BeautifulSoup
from tqdm import tqdm

PHONE_PATTERNS = [
    re.compile(r'\+?\d{1,3}[-.\s]?\(?\d{1,4}\)?[-.\s]?\d{1,4}[-.\s]?\d{1,9}'),
    re.compile(r'\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}'),
]

SOCIAL_DOMAINS = {
    'facebook.com', 'fb.com',
    'twitter.com', 'x.com',
    'instagram.com',
    'linkedin.com',
    'youtube.com',
    'tiktok.com',
    'pinterest.com',
    'github.com',
    'snapchat.com',
    'reddit.com',
    'tumblr.com',
    'vimeo.com',
    'yelp.com',
}

HEADERS = {
    'User-Agent': (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
        'AppleWebKit/537.36 (KHTML, like Gecko) '
        'Chrome/120.0.0.0 Safari/537.36'
    ),
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'en-US,en;q=0.5',
}

CONCURRENCY = 20          
TIMEOUT_SEC = 15          
MAX_PAGES   = 5           

def clean_phone(raw: str) -> str | None:
    digits = re.sub(r'\D', '', raw)
    if len(digits) < 7 or len(digits) > 15:
        return None
    return raw.strip()


def extract_phones(soup: BeautifulSoup, text: str) -> set[str]:
    phones: set[str] = set()

    for a in soup.find_all('a', href=True):
        href = a['href']
        if href.startswith('tel:'):
            num = href.replace('tel:', '').strip()
            cleaned = clean_phone(num)
            if cleaned:
                phones.add(cleaned)

    for pat in PHONE_PATTERNS:
        for match in pat.finditer(text):
            cleaned = clean_phone(match.group())
            if cleaned:
                phones.add(cleaned)

    return phones


def extract_social_links(soup: BeautifulSoup, base_url: str) -> set[str]:
    socials: set[str] = set()
    for a in soup.find_all('a', href=True):
        href = a['href'].strip()
        if not href or href.startswith(('javascript:', '#', 'mailto:', 'tel:')):
            continue
        full = urljoin(base_url, href)
        try:
            parsed = urlparse(full)
        except Exception:
            continue
        domain = parsed.netloc.lower().lstrip('www.')
        if any(domain == sd or domain.endswith('.' + sd) for sd in SOCIAL_DOMAINS):
            clean = f"{parsed.scheme}://{parsed.netloc}{parsed.path}".rstrip('/')
            socials.add(clean)
    return socials

def extract_address(soup: BeautifulSoup, text: str) -> str | None:

    for script in soup.find_all('script', type='application/ld+json'):
        try:
            data = json.loads(script.string or '')
            items = data if isinstance(data, list) else [data]
            for item in items:
                addr = item.get('address') or item.get('location', {}).get('address')
                if isinstance(addr, dict):
                    parts = [
                        addr.get('streetAddress', ''),
                        addr.get('addressLocality', ''),
                        addr.get('addressRegion', ''),
                        addr.get('postalCode', ''),
                        addr.get('addressCountry', ''),
                    ]
                    result = ', '.join(p.strip() for p in parts if p.strip())
                    if result:
                        return result
                elif isinstance(addr, str) and len(addr) > 5:
                    return addr.strip()
        except Exception:
            continue

    addr_tag = soup.find('address')
    if addr_tag:
        addr_text = addr_tag.get_text(separator=' ', strip=True)
        if len(addr_text) > 5:
            return addr_text

    addr_re = re.compile(
        r'\d{1,5}\s+[\w\s.]+(?:St|Street|Ave|Avenue|Blvd|Boulevard|Rd|Road|Dr|Drive|Ln|Lane|Way|Ct|Court|Pl|Place|Pkwy|Hwy)'
        r'[^,\n]{0,40},\s*[A-Za-z\s]+,?\s*[A-Z]{2}\s*\d{5}',
        re.IGNORECASE,
    )
    m = addr_re.search(text)
    if m:
        return m.group().strip()

    return None

def find_internal_links(soup: BeautifulSoup, base_url: str, domain: str) -> list[str]:
    priority_keywords = ['contact', 'about', 'location', 'locations', 'reach', 'info']
    links: list[str] = []
    seen: set[str] = set()

    for a in soup.find_all('a', href=True):
        href = a['href'].strip()
        if not href or href.startswith(('javascript:', '#', 'mailto:', 'tel:')):
            continue
        full = urljoin(base_url, href)
        parsed = urlparse(full)
        if parsed.netloc.lower().lstrip('www.') != domain:
            continue
        path = parsed.path.lower().rstrip('/')
        if path in seen or path == '':
            continue
        seen.add(path)
        if any(kw in path for kw in priority_keywords):
            links.insert(0, full)
        else:
            links.append(full)

    return links[:MAX_PAGES - 1]

async def fetch(session: aiohttp.ClientSession, url: str) -> str | None:
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=TIMEOUT_SEC),
                               headers=HEADERS, ssl=False,
                               allow_redirects=True, max_redirects=5) as resp:
            if resp.status != 200:
                return None
            ct = resp.headers.get('Content-Type', '')
            if 'text/html' not in ct and 'application/xhtml' not in ct:
                return None
            return await resp.text(errors='replace')
    except Exception:
        return None

async def crawl_domain(session: aiohttp.ClientSession, domain: str) -> dict:
    result = {
        'domain': domain,
        'success': False,
        'phones': [],
        'social_links': [],
        'address': None,
    }

    all_phones: set[str] = set()
    all_socials: set[str] = set()
    address: str | None = None

    base_url = f'https://{domain}'
    html = await fetch(session, base_url)

    if html is None:
        base_url = f'http://{domain}'
        html = await fetch(session, base_url)

    if html is None:
        return result

    result['success'] = True
    soup = BeautifulSoup(html, 'lxml')
    text = soup.get_text(separator=' ', strip=True)

    all_phones |= extract_phones(soup, text)
    all_socials |= extract_social_links(soup, base_url)
    address = extract_address(soup, text)

    internal = find_internal_links(soup, base_url, domain)
    for link in internal:
        page_html = await fetch(session, link)
        if not page_html:
            continue
        page_soup = BeautifulSoup(page_html, 'lxml')
        page_text = page_soup.get_text(separator=' ', strip=True)

        all_phones |= extract_phones(page_soup, page_text)
        all_socials |= extract_social_links(page_soup, link)
        if not address:
            address = extract_address(page_soup, page_text)

    result['phones'] = sorted(all_phones)
    result['social_links'] = sorted(all_socials)
    result['address'] = address
    return result

async def crawl_worker(session: aiohttp.ClientSession, queue: asyncio.Queue,
                       results: list, pbar: tqdm):
    while True:
        domain = await queue.get()
        try:
            r = await crawl_domain(session, domain)
            results.append(r)
        except Exception:
            results.append({'domain': domain, 'success': False,
                            'phones': [], 'social_links': [], 'address': None})
        finally:
            pbar.update(1)
            queue.task_done()
