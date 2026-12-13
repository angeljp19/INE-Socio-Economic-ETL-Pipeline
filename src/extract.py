from datetime import datetime, timezone
import json
from pathlib import Path
import time
from typing import Any

import requests

from src.config import AppConfig, PipelineConfig, TableConfig, load_app_config


def build_ine_table_url(pipeline_cfg: PipelineConfig, table_cfg: TableConfig) -> str:
    endpoint = table_cfg.endpoint_type.strip("/")
    base = pipeline_cfg.base_url.rstrip("/")
    return f"{base}/{endpoint}/{table_cfg.id}?nult={table_cfg.nult}"


def _is_retryable_status(status_code: int) -> bool:
    return status_code == 429 or 500 <= status_code < 600


def fetch_json_with_retries(
    url: str,
    timeout_seconds: int,
    max_retries: int,
    table_code: str,
) -> Any:
    last_error: Exception | None = None

    for attempt in range(1, max_retries + 1):
        try:
            response = requests.get(
                url,
                timeout=timeout_seconds,
                headers={"Accept": "application/json", "User-Agent": "ine-socioeconomic-etl/1.0"},
            )

            if _is_retryable_status(response.status_code):
                raise requests.HTTPError(
                    f"Estado HTTP reintentable {response.status_code} para {table_code}.",
                    response=response,
                )

            response.raise_for_status()
            payload = response.json()

            if payload is None or (isinstance(payload, (list, dict)) and len(payload) == 0):
                raise ValueError(f"La API del INE devolvió un JSON vacío para {table_code}.")

            return payload

        except (requests.RequestException, ValueError, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt < max_retries:
                backoff_seconds = min(2 ** (attempt - 1), 10)
                print(
                    f"[WARN] Intento {attempt}/{max_retries} fallido para {table_code}: {exc}. "
                    f"Reintentando en {backoff_seconds}s..."
                )
                time.sleep(backoff_seconds)
            else:
                break

    raise RuntimeError(
        f"No se pudieron obtener datos de {table_code} tras {max_retries} intentos: {last_error}"
    )


def save_raw_payload(
    payload: Any,
    table_cfg: TableConfig,
    raw_data_dir: Path,
    timestamp: str,
) -> Path:
    raw_data_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{table_cfg.code.lower()}_{table_cfg.id}_{timestamp}.json"
    output_path = raw_data_dir / filename

    wrapped_payload = {
        "extracted_at_utc": datetime.now(timezone.utc).isoformat(),
        "table_id": table_cfg.id,
        "table_code": table_cfg.code,
        "domain": table_cfg.domain,
        "frequency": table_cfg.frequency,
        "endpoint_type": table_cfg.endpoint_type,
        "nult": table_cfg.nult,
        "data": payload,
    }

    with output_path.open("w", encoding="utf-8") as file:
        json.dump(wrapped_payload, file, ensure_ascii=False, indent=2)

    return output_path


def extract_all_tables(config: AppConfig) -> list[Path]:
    saved_files: list[Path] = []
    run_timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

    enabled_tables = [table for table in config.tables if table.enabled]
    if not enabled_tables:
        print("[WARN] No hay tablas habilitadas en la configuración.")
        return saved_files

    for table in enabled_tables:
        url = build_ine_table_url(config.pipeline, table)
        print(f"[INFO] Extrayendo {table.code} (tabla {table.id}, nult={table.nult}) desde: {url}")

        payload = fetch_json_with_retries(
            url=url,
            timeout_seconds=config.pipeline.request_timeout_seconds,
            max_retries=config.pipeline.max_retries,
            table_code=table.code,
        )

        output_path = save_raw_payload(
            payload=payload,
            table_cfg=table,
            raw_data_dir=config.raw_data_dir,
            timestamp=run_timestamp,
        )
        print(f"[OK] Guardado JSON crudo en: {output_path}")
        saved_files.append(output_path)

    return saved_files


def main() -> None:
    config = load_app_config()
    files = extract_all_tables(config)
    print(f"[DONE] Extracción completada. Archivos generados: {len(files)}")


if __name__ == "__main__":
    main()
