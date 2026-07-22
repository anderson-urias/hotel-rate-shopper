from jobs.scan_runner import run_scan_jobs_with_concurrency
from datetime import datetime
from pathlib import Path

if __name__ == "__main__":
    # Exemplo de uso
    request_scan_json = [
        {
            "hotel_ids": ["dom-pedro-palace", "bella-italia-centro"],
            "target_date": ["2026-12-01", "2026-12-02"]
        }
    ]
    results = run_scan_jobs_with_concurrency(request_scan_json, max_concurrent_jobs=3)
    
    for result in results:
        # Salva em json o resultado de cada hotel
        with open(f"resultado_{result[0]['hotel_id']}_{result[0]['target_date']}.json", "w", encoding="utf-8") as f:
            import json
            f.write(json.dumps(result[0], ensure_ascii=False, indent=4))
            print(f"💾 Resultado salvo em 'resultado_{result[0]['hotel_id']}_{result[0]['target_date']}.json'")