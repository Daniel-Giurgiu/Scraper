import csv
import json
import requests

API_URL = 'http://localhost:8000/api/match'
CSV_PATH = 'csv_files/API-input-sample.csv'

def main():
    rows = []
    with open(CSV_PATH, newline='', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append(row)

    print(f'Testing API with {len(rows)} inputs from {CSV_PATH}\n')
    print(f'{"#":<3} {"Input Name":<42} {"Matched Domain":<35} {"Score":<8} {"Details"}')
    print('-' * 130)

    matched = 0
    total = len(rows)
    results = []

    for i, row in enumerate(rows, 1):
        payload = {
            'name': row.get('input name', '').strip() or None,
            'phone': row.get('input phone', '').strip() or None,
            'website': row.get('input website', '').strip() or None,
            'facebook': row.get('input_facebook', '').strip() or None,
        }

        resp = requests.post(API_URL, json=payload, timeout=10)

        if resp.status_code == 200 and resp.json() is not None:
            data = resp.json()
            matched += 1
            details_str = ', '.join(f'{k}' for k, v in data['match_details'].items() if k != 'total_confidence')
            print(f'{i:<3} {(payload["name"] or ""):<42} {data["domain"]:<35} {data["match_score"]:<8} {details_str}')
            results.append({
                'input': payload,
                'match': data,
            })
        else:
            print(f'{i:<3} {(payload["name"] or ""):<42} {"NO MATCH":<35}')
            results.append({
                'input': payload,
                'match': None,
            })

    print('-' * 130)
    print(f'\nMATCH RATE: {matched}/{total} ({100*matched/total:.1f}%)')
    print(f'No match:   {total - matched}/{total}')

    scores = [r['match']['match_score'] for r in results if r['match']]
    if scores:
        avg = sum(scores) / len(scores)
        high = sum(1 for s in scores if s >= 30)
        medium = sum(1 for s in scores if 15 <= s < 30)
        low = sum(1 for s in scores if s < 15)
        print(f'\nConfidence distribution (matched only):')
        print(f'  Average score:   {avg:.1f}')
        print(f'  High (>=30):     {high}')
        print(f'  Medium (15-29):  {medium}')
        print(f'  Low (<15):       {low}')

    output_path = 'csv_files/api_test_results.json'
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    print(f'\nDetailed results saved to {output_path}')

if __name__ == '__main__':
    main()
