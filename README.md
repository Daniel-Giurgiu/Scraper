# Company Data API

A web scraping and matching pipeline that extracts company data from websites and exposes it through a REST API for fuzzy company profile lookup.

## Architecture

```
sample-websites.csv ──→ [scraper.py / main.py] ──→ results.json
                                                         │
sample-websites-company-names.csv ─────────────┐         │
                                               ├── MERGE on domain
                                               │         │
                                               ▼         ▼
                                         [store_data.py]
                                               │
                                               ▼
                                        ElasticSearch
                                               │
                                               ▼
                                    [api.py] ── REST API
                                               │
                                               ▼
                                    POST /api/match
                                    { name, website, phone, facebook }
                                               │
                                               ▼
                                    Best matching company profile
```

## Quick Start

### Prerequisites

- Python 3.12+
- Docker (for ElasticSearch)

### Setup

```bash
# Clone and enter the project
git clone https://github.com/Daniel-Giurgiu/Scraper.git
cd scraper2

# Create virtual environment and install dependencies
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Start ElasticSearch
docker run -d --name elasticsearch \
  -p 9200:9200 \
  -e "discovery.type=single-node" \
  -e "xpack.security.enabled=false" \
  -e "ES_JAVA_OPTS=-Xms512m -Xmx512m" \
  docker.elastic.co/elasticsearch/elasticsearch:8.13.0
```

### Run the Pipeline

```bash
# 1. Scrape company data from websites (~6 minutes)
python main.py

# 2. Merge scraped data with company names and index into ElasticSearch
python store_data.py

# 3. Start the API
uvicorn api:app --host 0.0.0.0 --port 8000

# 4. Test the API against the sample input
python test_api.py
```

## Step-by-Step Explanation

### 1. Data Extraction

**Files:** `scraper.py`, `main.py`

The scraper uses **asynchronous HTTP** (`aiohttp`) with a pool of 20 concurrent workers to crawl 997 websites in under 10 minutes.

For each domain, it crawls the homepage and up to 4 internal pages (prioritizing `/contact`, `/about`, `/location` pages), extracting:

| Datapoint              | Extraction Strategy                                                                                       |
| ---------------------- | --------------------------------------------------------------------------------------------------------- |
| **Phone numbers**      | `tel:` links (most reliable) → regex on visible text                                                      |
| **Social media links** | All `<a href>` pointing to known social domains (Facebook, Instagram, LinkedIn, Twitter/X, YouTube, etc.) |
| **Address**            | JSON-LD structured data → `<address>` HTML tag → regex for US address pattern                             |

**Results:**

```
Total websites:           997
Successfully crawled:     619 (62.1%)
With phone numbers:       419 (42.0%)
With social media links:  343 (34.4%)
With address:             249 (25.0%)
```

**Scaling approach:** The async worker pool pattern with `asyncio.Queue` scales linearly — increasing `CONCURRENCY` from 20 to 50+ would crawl faster, bounded only by network I/O. The same pattern works for millions of records by partitioning the queue across multiple machines.

### 2. Data Storage

**File:** `store_data.py`

Merges scraped data (`results.json`) with company names (`sample-websites-company-names.csv`) on the `domain` key, producing 997 complete company profiles.

These are indexed into **ElasticSearch 8.13** with a typed mapping:

- `keyword` fields for exact matching (domain, phones, social_links)
- `text` fields for full-text search (company names, address)

### 3. REST API & Matching Algorithm

**File:** `api.py`

**Endpoint:** `POST /api/match`

**Input:**

```json
{
  "name": "Acorn Law P.C.",
  "website": "https://acornlawpc.com/",
  "phone": null,
  "facebook": null
}
```

**Output:** Best matching company profile with confidence score and match breakdown.

#### Matching Algorithm

The algorithm works in two phases:

**Phase 1 — Candidate Retrieval (ElasticSearch):**
A `bool/should` query combines all available signals to find up to 5 candidate matches:

| Signal                        | Boost | What it does                              |
| ----------------------------- | ----- | ----------------------------------------- |
| Domain exact match            | 50    | Extracted domain matches stored domain    |
| Phone variations              | 40    | Digits-only + formatted variants          |
| Facebook slug in social_links | 35    | Case-insensitive wildcard on stored links |
| Facebook slug as domain       | 25    | FB page name found in website domain      |
| Name fuzzy text search        | 15    | Multi-match across all name fields        |
| Name slug in domain           | 10-20 | Company name tokens found in domain       |

**Phase 2 — Confidence Scoring (re-ranking):**
Each candidate is scored on a 0-100 scale:

| Signal               | Points | Description                            |
| -------------------- | ------ | -------------------------------------- |
| Domain exact match   | 40     | Website domain matches exactly         |
| Phone match          | 30     | Normalized phone digits match          |
| Facebook exact       | 20     | FB slug matches stored social link     |
| Name-in-domain match | 15     | Significant name token found in domain |
| Name text similarity | 0-10   | Jaccard similarity on cleaned tokens   |

The highest-scoring candidate above threshold (5) is returned.

#### Input Normalization

The API handles messy real-world input:

- **URLs:** Fixes `https://https//...`, strips `www.`, filters `google.com`
- **Phones:** Strips to digits, removes US country code `+1`
- **Facebook:** Extracts page slug from various URL formats
- **Names:** Removes noise chars (`&`, `*`, `/`), filters business suffixes (`Inc.`, `LLC`, `Ltd.`)

### Test Results

```
MATCH RATE: 28/32 (87.5%)

Confidence distribution:
  Average score:   42.6
  High (>=30):     21
  Medium (15-29):  7
  Low (<15):       0
```

The 4 unmatched inputs are:

- **"Hueboost Services //"** — phone doesn't match any stored record, domain was crawled but stored no phone data
- **"NY Staffing LLC."** — `nyexecstaffing.com` is not in our 997 domains
- **"W. Works Holding(s)"** — `wworks.net` is not in our 997 domains
- **"Inc."** — garbage input (just "Inc." with no usable signal)

## Bonus: Measuring Match Accuracy

The `match_score` (0-100) and `match_details` in the API response directly measure accuracy per match. To evaluate systematically:

1. **Confidence Score Distribution** — The average score across all matches indicates overall quality. Higher averages with tighter distribution = more reliable matching.

2. **Signal Coverage** — Track which signals contributed to each match. Matches based on domain or phone (hard identifiers) are near-certain. Matches based only on name similarity are weaker and should be flagged.

3. **Precision vs. Recall Trade-off** — The `best_score < 5` threshold controls this. Lowering it increases match rate (recall) but introduces false positives. Raising it increases precision at the cost of missing valid matches. The current threshold of 5 was tuned to eliminate false positives while keeping 87.5% recall.

4. **Ground Truth Validation** — For production, create a labeled dataset of (input → expected company) pairs. Compare API output against ground truth to compute precision, recall, and F1 score. The `api_test_results.json` output from `test_api.py` provides the data needed for this.

5. **Confidence Buckets** — Categorize matches into High (>=30), Medium (15-29), Low (<15) confidence buckets. In production, low-confidence matches could trigger human review instead of being returned automatically.

## Tech Stack

- **Python 3.12** — async scraping, API
- **aiohttp** — async HTTP client for parallel crawling
- **BeautifulSoup + lxml** — HTML parsing
- **ElasticSearch 8.13** — full-text search engine for company profiles
- **FastAPI** — REST API framework
- **Docker** — ElasticSearch container

## Project Structure

```
scraper.py       — Extraction logic (phones, social links, addresses)
main.py          — Crawl orchestration (async workers, progress, stats)
store_data.py    — Merge datasets + index into ElasticSearch
api.py           — REST API with matching algorithm
test_api.py      — Test suite against API-input-sample.csv
csv_files/       — Input CSVs and output JSONs
requirements.txt — Python dependencies
```
