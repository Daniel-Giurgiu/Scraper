import csv
import json

from elasticsearch import Elasticsearch, helpers

ES_HOST = 'http://localhost:9200'
INDEX_NAME = 'companies'

RESULTS_PATH = 'csv_files/results.json'
NAMES_CSV_PATH = 'csv_files/sample-websites-company-names.csv'

def load_scraped_results() -> dict[str, dict]:
    with open(RESULTS_PATH, encoding='utf-8') as f:
        data = json.load(f)
    return {item['domain']: item for item in data}

def load_company_names() -> dict[str, dict]:
    names: dict[str, dict] = {}
    with open(NAMES_CSV_PATH, newline='', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            domain = row.get('domain', '').strip()
            if domain:
                names[domain] = {
                    'company_commercial_name': row.get('company_commercial_name', '').strip(),
                    'company_legal_name': row.get('company_legal_name', '').strip(),
                    'company_all_available_names': row.get('company_all_available_names', '').strip(),
                }
    return names

def merge_data(scraped: dict[str, dict], names: dict[str, dict]) -> list[dict]:
    merged: list[dict] = []

    all_domains = set(scraped.keys()) | set(names.keys())

    for domain in sorted(all_domains):
        doc = {'domain': domain}
        name_info = names.get(domain, {})
        doc['company_commercial_name'] = name_info.get('company_commercial_name', '')
        doc['company_legal_name'] = name_info.get('company_legal_name', '')
        doc['company_all_available_names'] = name_info.get('company_all_available_names', '')
        scrape = scraped.get(domain, {})
        doc['phones'] = scrape.get('phones', [])
        doc['social_links'] = scrape.get('social_links', [])
        doc['address'] = scrape.get('address') or ''
        doc['crawl_success'] = scrape.get('success', False)

        merged.append(doc)

    return merged

def create_index(es: Elasticsearch):
    mapping = {
        'mappings': {
            'properties': {
                'domain':                    {'type': 'keyword'},
                'company_commercial_name':   {'type': 'text', 'fields': {'keyword': {'type': 'keyword'}}},
                'company_legal_name':        {'type': 'text', 'fields': {'keyword': {'type': 'keyword'}}},
                'company_all_available_names': {'type': 'text'},
                'phones':                    {'type': 'keyword'},
                'social_links':              {'type': 'keyword'},
                'address':                   {'type': 'text'},
                'crawl_success':             {'type': 'boolean'},
            }
        }
    }

    if es.indices.exists(index=INDEX_NAME):
        es.indices.delete(index=INDEX_NAME)
        print(f'Deleted existing index "{INDEX_NAME}"')

    es.indices.create(index=INDEX_NAME, body=mapping)
    print(f'Created index "{INDEX_NAME}"')

def index_documents(es: Elasticsearch, docs: list[dict]):
    actions = [
        {
            '_index': INDEX_NAME,
            '_id': doc['domain'],
            '_source': doc,
        }
        for doc in docs
    ]

    success, errors = helpers.bulk(es, actions, raise_on_error=False)
    print(f'Indexed {success} documents, {len(errors)} errors')
    return success, errors

def main():
    print('Loading scraped results...')
    scraped = load_scraped_results()
    print(f'  -> {len(scraped)} scraped domains')

    print('Loading company names...')
    names = load_company_names()
    print(f'  -> {len(names)} company name entries')

    print('Merging data...')
    merged = merge_data(scraped, names)
    print(f'  -> {len(merged)} total company profiles')

    with_phones = sum(1 for d in merged if d['phones'])
    with_social = sum(1 for d in merged if d['social_links'])
    with_address = sum(1 for d in merged if d['address'])
    with_name = sum(1 for d in merged if d['company_commercial_name'])

    print(f'\n{"="*50}')
    print('MERGED DATA SUMMARY')
    print(f'{"="*50}')
    print(f'Total profiles:           {len(merged)}')
    print(f'With commercial name:     {with_name}')
    print(f'With phone numbers:       {with_phones}')
    print(f'With social media links:  {with_social}')
    print(f'With address:             {with_address}')
    print(f'{"="*50}\n')

    merged_path = 'csv_files/merged_companies.json'
    with open(merged_path, 'w', encoding='utf-8') as f:
        json.dump(merged, f, indent=2, ensure_ascii=False)
    print(f'Saved merged data to {merged_path}')

    print(f'\nConnecting to ElasticSearch at {ES_HOST}...')
    es = Elasticsearch(ES_HOST)
    info = es.info()
    print(f'  -> Connected to ES {info["version"]["number"]}')

    create_index(es)
    index_documents(es, merged)
    es.indices.refresh(index=INDEX_NAME)
    count = es.count(index=INDEX_NAME)['count']
    print(f'\nVerification: {count} documents in index "{INDEX_NAME}"')
    print('Done!')

if __name__ == '__main__':
    main()
