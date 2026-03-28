import re
from urllib.parse import urlparse
from elasticsearch import Elasticsearch
from fastapi import FastAPI
from pydantic import BaseModel

ES_HOST = 'http://localhost:9200'
INDEX_NAME = 'companies'

app = FastAPI(title='Company Matching API')
es = Elasticsearch(ES_HOST)

class CompanyQuery(BaseModel):
    name: str | None = None
    website: str | None = None
    phone: str | None = None
    facebook: str | None = None

class CompanyMatch(BaseModel):
    domain: str
    company_commercial_name: str
    company_legal_name: str
    company_all_available_names: str
    phones: list[str]
    social_links: list[str]
    address: str
    match_score: float
    match_details: dict

GENERIC_DOMAINS = {'google.com', 'www.google.com', 'facebook.com', 'www.facebook.com'}
NOISE_SUFFIXES = [
    'inc', 'inc.', 'llc', 'llc.', 'ltd', 'ltd.', 'co', 'co.',
    'corp', 'corp.', 'pty', 'pty.', 'limited', 'holding', 'holdings',
    'holding(s)', 'services', 'company', 'group', 'usa', 'the',
    'staffing', 'works', 'solutions', 'consulting', 'global', 'national',
    'professional', 'management', 'technology', 'technologies', 'digital',
    'creative', 'design', 'media', 'network', 'systems', 'associates',
]

def normalize_phone(raw: str | None) -> str | None:
    if not raw:
        return None
    digits = re.sub(r'\D', '', raw)
    if len(digits) == 11 and digits.startswith('1'):
        digits = digits[1:]
    if len(digits) < 7 or len(digits) > 15:
        return None
    return digits

def extract_domain(url: str | None) -> str | None:
    if not url:
        return None

    url = url.strip()
    url = re.sub(r'https?://https?//', 'https://', url)

    if not url.startswith(('http://', 'https://')):
        url = 'https://' + url

    try:
        parsed = urlparse(url)
        domain = parsed.netloc.lower().lstrip('www.')
        if not domain:
            domain = parsed.path.split('/')[0].lower().lstrip('www.')
    except Exception:
        return None

    if domain in GENERIC_DOMAINS or not '.' in domain:
        return None

    return domain

def extract_facebook_slug(url: str | None) -> str | None:
    if not url:
        return None
    url = url.strip().rstrip('/')
    try:
        parsed = urlparse(url if '://' in url else 'https://' + url)
        host = parsed.netloc.lower().lstrip('www.')
        if 'facebook.com' not in host and 'fb.com' not in host:
            return None
        path = parsed.path.strip('/')
        if not path or path in ('pages', 'profile.php'):
            return None
        return path.lower()
    except Exception:
        return None

def clean_name(raw: str | None) -> str | None:
    if not raw:
        return None
    name = raw.strip()
    name = re.sub(r'^[&*./\s]+|[&*./\s]+$', '', name)
    if len(name) < 2:
        return None
    return name

def name_to_tokens(name: str) -> set[str]:
    tokens = set(re.findall(r'[a-z0-9]+', name.lower()))
    tokens -= {w for w in NOISE_SUFFIXES if w in tokens}
    return tokens

def build_es_query(name: str | None, domain: str | None, phone_digits: str | None,
                   fb_slug: str | None) -> dict:
    should_clauses = []
    minimum_should_match = 1

    if domain:
        should_clauses.append({
            'term': {'domain': {'value': domain, 'boost': 50}}
        })

    if phone_digits:
        phone_variations = [phone_digits]
        if len(phone_digits) == 10:
            phone_variations.append(f'{phone_digits[:3]}-{phone_digits[3:6]}-{phone_digits[6:]}')
            phone_variations.append(f'({phone_digits[:3]}) {phone_digits[3:6]}-{phone_digits[6:]}')
            phone_variations.append(f'{phone_digits[:3]}.{phone_digits[3:6]}.{phone_digits[6:]}')

        should_clauses.append({
            'terms': {'phones': phone_variations, 'boost': 40}
        })

    if fb_slug:
        should_clauses.append({
            'wildcard': {'social_links': {'value': f'*facebook.com/{fb_slug}*', 'boost': 35, 'case_insensitive': True}}
        })
        should_clauses.append({
            'wildcard': {'social_links': {'value': f'*{fb_slug}*', 'boost': 20, 'case_insensitive': True}}
        })
        fb_slug_clean = re.sub(r'[^a-z0-9]', '', fb_slug)
        if len(fb_slug_clean) >= 4:
            should_clauses.append({
                'wildcard': {'domain': {'value': f'*{fb_slug_clean}*', 'boost': 25}}
            })

    if name:
        should_clauses.append({
            'multi_match': {
                'query': name,
                'fields': [
                    'company_commercial_name^3',
                    'company_legal_name^2',
                    'company_all_available_names^2',
                ],
                'type': 'best_fields',
                'fuzziness': 'AUTO',
                'boost': 15,
            }
        })

        name_slug = re.sub(r'[^a-z0-9]', '', name.lower())
        if len(name_slug) >= 3:
            should_clauses.append({
                'wildcard': {'domain': {'value': f'*{name_slug}*', 'boost': 10}}
            })
        tokens = name_to_tokens(name)
        for token in tokens:
            if len(token) >= 5:
                should_clauses.append({
                    'wildcard': {'domain': {'value': f'*{token}*', 'boost': 20}}
                })

    if not should_clauses:
        return {'query': {'match_none': {}}}

    return {
        'query': {
            'bool': {
                'should': should_clauses,
                'minimum_should_match': minimum_should_match,
            }
        },
        'size': 5,
    }

def compute_match_confidence(hit_source: dict, name: str | None, domain: str | None,
                             phone_digits: str | None, fb_slug: str | None) -> tuple[float, dict]:
    score = 0.0
    details = {}

    if domain and hit_source.get('domain') == domain:
        score += 40
        details['domain_match'] = True
    elif domain:
        hit_domain = hit_source.get('domain', '')
        if domain in hit_domain or hit_domain in domain:
            score += 20
            details['domain_partial'] = True

    if name and not details.get('domain_match'):
        tokens = name_to_tokens(name)
        hit_domain = hit_source.get('domain', '').split('.')[0].lower()
        for token in tokens:
            if len(token) >= 5 and token in hit_domain:
                score += 15
                details['name_domain_match'] = True
                break

    if phone_digits:
        stored_phones_normalized = {re.sub(r'\D', '', p) for p in hit_source.get('phones', [])}
        stored_phones_stripped = set()
        for sp in stored_phones_normalized:
            stored_phones_stripped.add(sp)
            if len(sp) == 11 and sp.startswith('1'):
                stored_phones_stripped.add(sp[1:])

        if phone_digits in stored_phones_stripped:
            score += 30
            details['phone_match'] = True

    if fb_slug:
        social_links = hit_source.get('social_links', [])
        fb_matched = False
        for link in social_links:
            link_lower = link.lower()
            if 'facebook.com' in link_lower:
                stored_slug = link_lower.split('facebook.com/')[-1].strip('/')
                if fb_slug == stored_slug or fb_slug == stored_slug.lower():
                    score += 20
                    details['facebook_exact'] = True
                    fb_matched = True
                    break
                elif fb_slug in stored_slug.lower() or stored_slug.lower() in fb_slug:
                    score += 12
                    details['facebook_partial'] = True
                    fb_matched = True
                    break
    
        if not fb_matched:
            fb_slug_clean = re.sub(r'[^a-z0-9]', '', fb_slug)
            hit_domain_clean = re.sub(r'[^a-z0-9]', '', hit_source.get('domain', '').split('.')[0])
            if fb_slug_clean and hit_domain_clean:
                if fb_slug_clean == hit_domain_clean:
                    score += 18
                    details['facebook_domain_match'] = True
                elif fb_slug_clean in hit_domain_clean or hit_domain_clean in fb_slug_clean:
                    score += 10
                    details['facebook_domain_partial'] = True

    if name:
        cleaned = clean_name(name)
        if cleaned:
            input_tokens = name_to_tokens(cleaned)
            if input_tokens:
                best_name_score = 0
                for field in ['company_commercial_name', 'company_legal_name', 'company_all_available_names']:
                    stored_val = hit_source.get(field, '')
                    if not stored_val:
                        continue
                    stored_tokens = name_to_tokens(stored_val)
                    if not stored_tokens:
                        continue
                    overlap = input_tokens & stored_tokens
                    if overlap:
                        jaccard = len(overlap) / len(input_tokens | stored_tokens)
                        field_score = jaccard * 10
                        best_name_score = max(best_name_score, field_score)

                score += best_name_score
                if best_name_score > 0:
                    details['name_score'] = round(best_name_score, 2)

    details['total_confidence'] = round(score, 2)
    return score, details

@app.post('/api/match', response_model=CompanyMatch | None)
def match_company(query: CompanyQuery):
    cleaned_name = clean_name(query.name)
    domain = extract_domain(query.website)
    phone_digits = normalize_phone(query.phone)
    fb_slug = extract_facebook_slug(query.facebook)

    if not any([cleaned_name, domain, phone_digits, fb_slug]):
        return None

    es_query = build_es_query(cleaned_name, domain, phone_digits, fb_slug)
    result = es.search(index=INDEX_NAME, body=es_query)

    hits = result['hits']['hits']
    if not hits:
        return None

    best_match = None
    best_score = -1

    for hit in hits:
        source = hit['_source']
        confidence, details = compute_match_confidence(
            source, cleaned_name, domain, phone_digits, fb_slug
        )
        if confidence > best_score:
            best_score = confidence
            best_match = (source, details)

    if not best_match or best_score < 5:
        return None

    source, details = best_match
    return CompanyMatch(
        domain=source['domain'],
        company_commercial_name=source.get('company_commercial_name', ''),
        company_legal_name=source.get('company_legal_name', ''),
        company_all_available_names=source.get('company_all_available_names', ''),
        phones=source.get('phones', []),
        social_links=source.get('social_links', []),
        address=source.get('address', ''),
        match_score=round(best_score, 2),
        match_details=details,
    )

@app.get('/health')
def health():
    return {'status': 'ok', 'elasticsearch': es.ping()}
