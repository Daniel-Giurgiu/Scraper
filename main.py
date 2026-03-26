import asyncio
import csv
import json
import time

import aiohttp
from tqdm import tqdm

from scraper import CONCURRENCY, crawl_worker


async def main():
    csv_path = 'csv_files/sample-websites.csv'

    domains: list[str] = []
    with open(csv_path, newline='', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            d = row.get('domain', '').strip()
            if d:
                domains.append(d)

    print(f'Incarc website-uri din {csv_path}...')
    print(f'  -> {len(domains)} site-uri de crawlat')

    results: list[dict] = []
    queue: asyncio.Queue = asyncio.Queue()
    for d in domains:
        await queue.put(d)

    start = time.time()

    connector = aiohttp.TCPConnector(limit=CONCURRENCY, limit_per_host=2,
                                     enable_cleanup_closed=True)
    async with aiohttp.ClientSession(connector=connector) as session:
        pbar = tqdm(total=len(domains), desc='Crawling', unit='site')
        workers = [asyncio.create_task(crawl_worker(session, queue, results, pbar))
                   for _ in range(CONCURRENCY)]

        await queue.join()
        for w in workers:
            w.cancel()
        pbar.close()

    elapsed = time.time() - start

    output_path = 'csv_files/results.json'
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(results, f, indent=2, ensure_ascii=False)

    total = len(results)
    success = sum(1 for r in results if r['success'])
    with_phones = sum(1 for r in results if r['phones'])
    with_social = sum(1 for r in results if r['social_links'])
    with_address = sum(1 for r in results if r['address'])

    print(f'Finalizat in {elapsed:.1f} secunde')
    print('=' * 50)
    print('ANALIZA REZULTATE')
    print('=' * 50)
    print(f'Total website-uri:        {total}')
    print(f'Crawlate cu succes:       {success} ({100*success/total:.1f}%)')
    print(f'Cu numere de telefon:     {with_phones} ({100*with_phones/total:.1f}%)')
    print(f'Cu linkuri social media:  {with_social} ({100*with_social/total:.1f}%)')
    print(f'Cu adresa:                {with_address} ({100*with_address/total:.1f}%)')
    print('=' * 50)
    print(f'\nRezultatele au fost salvate in {output_path}')


if __name__ == '__main__':
    asyncio.run(main())