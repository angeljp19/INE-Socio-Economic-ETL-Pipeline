from contextlib import contextmanager
import re
from typing import Any, Iterator
import unicodedata

import psycopg

from src.config import AppConfig, PostgresConfig, load_app_config
from src.transform import TransformedDataset, main as run_transform


# Mapeo oficial de FK_Periodo del INE a trimestre (0 = anual, 1..4 = trimestral)
INE_PERIOD_TO_QUARTER: dict[int, int] = {
    19: 1,
    20: 2,
    21: 3,
    22: 4,
    28: 0,
}

# Catálogo básico de unidades frecuentes en INE (FK_Unidad -> etiqueta legible)
INE_UNIT_LABELS: dict[int, str] = {
    7: "EUR",
    133: "Index (Base 2025=100)",
    135: "%",
}


@contextmanager
def get_db_connection(pg_cfg: PostgresConfig) -> Iterator[psycopg.Connection]:
    conn = psycopg.connect(
        host=pg_cfg.host,
        port=pg_cfg.port,
        dbname=pg_cfg.database,
        user=pg_cfg.user,
        password=pg_cfg.password,
    )
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _slugify_code(text: str, max_len: int = 40) -> str:
    normalized = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", normalized).strip("_").upper()
    return cleaned[:max_len] or "UNKNOWN"


def _build_indicator_code(table_code: str, indicator_name: str) -> str:
    prefix = _slugify_code(table_code, max_len=15)
    suffix = _slugify_code(indicator_name, max_len=34)
    return f"{prefix}_{suffix}"[:50]


def _resolve_unit_and_base(indicator: dict[str, Any]) -> tuple[str, str | None]:
    name = str(indicator.get("indicator_name", ""))
    name_cf = name.casefold()
    unit_id = indicator.get("unit_id")

    if "variación" in name_cf or "tasa" in name_cf or "%" in name_cf:
        unit = "%"
    elif isinstance(unit_id, int) and unit_id in INE_UNIT_LABELS:
        unit = INE_UNIT_LABELS[unit_id]
    elif "índice" in name_cf or "indice" in name_cf:
        unit = "Index"
    elif "renta" in name_cf or "euro" in name_cf:
        unit = "EUR"
    else:
        unit = f"INE_UNIT_{unit_id}" if unit_id is not None else "N/A"

    base_match = re.search(r"(Base\s+\d{4}(?:\s*\([^)]+\))?)", name, flags=re.IGNORECASE)
    base_reference = base_match.group(1) if base_match else None
    return unit[:50], (base_reference[:100] if base_reference else None)


def _resolve_quarter_and_label(year: int, period_id: Any, frequency: str) -> tuple[int, str]:
    freq_cf = frequency.casefold().strip()
    if freq_cf == "annual":
        return 0, str(year)

    if period_id is not None and int(period_id) in INE_PERIOD_TO_QUARTER:
        quarter = INE_PERIOD_TO_QUARTER[int(period_id)]
    else:
        raise ValueError(f"FK_Periodo no reconocido para frecuencia '{frequency}': {period_id}")

    if quarter == 0:
        return 0, str(year)
    return quarter, f"{year}T{quarter}"


def start_pipeline_run(pg_cfg: PostgresConfig, pipeline_name: str) -> int:
    with get_db_connection(pg_cfg) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO etl_pipeline_runs (pipeline_name, status)
                VALUES (%s, 'RUNNING')
                RETURNING run_id;
                """,
                (pipeline_name,),
            )
            row = cur.fetchone()
            return int(row[0])


def finish_pipeline_run(
    pg_cfg: PostgresConfig,
    run_id: int,
    status: str,
    rows_extracted: int = 0,
    rows_validated: int = 0,
    rows_upserted: int = 0,
    error_message: str | None = None,
) -> None:
    with get_db_connection(pg_cfg) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE etl_pipeline_runs
                SET finished_at = CURRENT_TIMESTAMP,
                    status = %s,
                    rows_extracted = %s,
                    rows_validated = %s,
                    rows_upserted = %s,
                    error_message = %s
                WHERE run_id = %s;
                """,
                (
                    status,
                    rows_extracted,
                    rows_validated,
                    rows_upserted,
                    error_message,
                    run_id,
                ),
            )


def upsert_territories(
    conn: psycopg.Connection,
    territories: list[dict[str, Any]],
) -> dict[str, int]:
    """Inserta o recupera territorios en dim_territory y devuelve {territory_name: territory_id}."""
    territory_map: dict[str, int] = {}
    if not territories:
        return territory_map

    query = """
        INSERT INTO dim_territory (territory_name)
        VALUES (%(territory_name)s)
        ON CONFLICT (territory_name)
        DO UPDATE SET territory_name = EXCLUDED.territory_name
        RETURNING territory_id, territory_name;
    """

    with conn.cursor() as cur:
        for item in territories:
            cur.execute(query, {"territory_name": item["territory_name"]})
            row = cur.fetchone()
            if row:
                territory_map[str(row[1])] = int(row[0])

    return territory_map


def upsert_indicators(
    conn: psycopg.Connection,
    indicators: list[dict[str, Any]],
) -> dict[tuple[str, int], int]:
    """
    Agrupa series autonómicas bajo su indicator_code lógico en dim_indicator
    y devuelve {(series_code, table_id): indicator_id}.
    """
    series_to_indicator_id: dict[tuple[str, int], int] = {}
    if not indicators:
        return series_to_indicator_id

    query = """
        INSERT INTO dim_indicator (
            indicator_code,
            source_table_id,
            source_table_code,
            indicator_name,
            domain,
            frequency,
            unit,
            base_reference
        )
        VALUES (
            %(indicator_code)s,
            %(source_table_id)s,
            %(source_table_code)s,
            %(indicator_name)s,
            %(domain)s,
            %(frequency)s,
            %(unit)s,
            %(base_reference)s
        )
        ON CONFLICT (indicator_code)
        DO UPDATE SET
            source_table_id = EXCLUDED.source_table_id,
            source_table_code = EXCLUDED.source_table_code,
            indicator_name = EXCLUDED.indicator_name,
            domain = EXCLUDED.domain,
            frequency = EXCLUDED.frequency,
            unit = EXCLUDED.unit,
            base_reference = EXCLUDED.base_reference
        RETURNING indicator_id;
    """

    with conn.cursor() as cur:
        for ind in indicators:
            table_id = int(ind["table_id"])
            table_code = str(ind["table_code"])
            indicator_name = str(ind["indicator_name"])
            indicator_code = _build_indicator_code(table_code, indicator_name)
            unit, base_reference = _resolve_unit_and_base(ind)

            cur.execute(
                query,
                {
                    "indicator_code": indicator_code,
                    "source_table_id": table_id,
                    "source_table_code": table_code,
                    "indicator_name": indicator_name[:255],
                    "domain": str(ind["domain"])[:50],
                    "frequency": str(ind["frequency"])[:20],
                    "unit": unit,
                    "base_reference": base_reference,
                },
            )
            row = cur.fetchone()
            if row:
                series_to_indicator_id[(str(ind["series_code"]), table_id)] = int(row[0])

    return series_to_indicator_id


def upsert_observations(
    conn: psycopg.Connection,
    observations: list[dict[str, Any]],
    indicators: list[dict[str, Any]],
    territory_map: dict[str, int],
    indicator_map: dict[tuple[str, int], int],
) -> tuple[int, int]:
    """Valida y hace UPSERT en fact_socioeconomic_observations. Devuelve (validadas, insertadas/actualizadas)."""
    if not observations:
        return 0, 0

    freq_by_series = {
        (str(ind["series_code"]), int(ind["table_id"])): str(ind["frequency"])
        for ind in indicators
    }

    fact_rows: list[dict[str, Any]] = []
    skipped = 0

    for obs in observations:
        series_code = str(obs["series_code"])
        table_id = int(obs["table_id"])
        territory_id = territory_map.get(obs["territory_name"])
        indicator_id = indicator_map.get((series_code, table_id))
        raw_value = obs.get("value")
        year = obs.get("year")

        if territory_id is None or indicator_id is None or raw_value is None or year is None:
            skipped += 1
            continue

        frequency = freq_by_series.get((series_code, table_id), "annual")
        quarter, period_label = _resolve_quarter_and_label(
            year=int(year),
            period_id=obs.get("period_id"),
            frequency=frequency,
        )

        fact_rows.append(
            {
                "territory_id": territory_id,
                "indicator_id": indicator_id,
                "ine_series_code": series_code[:30],
                "year": int(year),
                "quarter": quarter,
                "period_label": period_label[:15],
                "value": float(raw_value),
                "is_secret": bool(obs.get("is_secret", False)),
                "extracted_at": obs.get("extracted_at_utc"),
            }
        )

    if skipped:
        print(f"[WARN] Se omitieron {skipped} observaciones sin valor numérico o clave válida.")

    if not fact_rows:
        return 0, 0

    query = """
        INSERT INTO fact_socioeconomic_observations (
            territory_id,
            indicator_id,
            ine_series_code,
            year,
            quarter,
            period_label,
            value,
            is_secret,
            extracted_at,
            updated_at
        )
        VALUES (
            %(territory_id)s,
            %(indicator_id)s,
            %(ine_series_code)s,
            %(year)s,
            %(quarter)s,
            %(period_label)s,
            %(value)s,
            %(is_secret)s,
            COALESCE(%(extracted_at)s::timestamptz, CURRENT_TIMESTAMP),
            CURRENT_TIMESTAMP
        )
        ON CONFLICT ON CONSTRAINT uq_fact_observation
        DO UPDATE SET
            ine_series_code = EXCLUDED.ine_series_code,
            period_label = EXCLUDED.period_label,
            value = EXCLUDED.value,
            is_secret = EXCLUDED.is_secret,
            extracted_at = EXCLUDED.extracted_at,
            updated_at = CURRENT_TIMESTAMP;
    """

    with conn.cursor() as cur:
        cur.executemany(query, fact_rows)

    validated_count = len(fact_rows)
    return validated_count, validated_count


def load_dataset(config: AppConfig, dataset: TransformedDataset) -> dict[str, int]:
    run_id = start_pipeline_run(config.postgres, config.pipeline.name)
    extracted_count = len(dataset.observations)

    try:
        with get_db_connection(config.postgres) as conn:
            territory_map = upsert_territories(conn, dataset.territories)
            indicator_map = upsert_indicators(conn, dataset.indicators)
            validated_count, upserted_count = upsert_observations(
                conn,
                dataset.observations,
                dataset.indicators,
                territory_map,
                indicator_map,
            )

        finish_pipeline_run(
            config.postgres,
            run_id=run_id,
            status="SUCCESS",
            rows_extracted=extracted_count,
            rows_validated=validated_count,
            rows_upserted=upserted_count,
        )

        summary = {
            "run_id": run_id,
            "territories": len(territory_map),
            "indicators": len(set(indicator_map.values())),
            "observations": upserted_count,
        }
        print(
            f"[OK] Carga completada (run_id={run_id}) -> "
            f"Territorios: {summary['territories']} | "
            f"Indicadores únicos en dim_indicator: {summary['indicators']} | "
            f"Observaciones upserted: {summary['observations']}"
        )
        return summary

    except Exception as exc:
        finish_pipeline_run(
            config.postgres,
            run_id=run_id,
            status="FAILED",
            rows_extracted=extracted_count,
            error_message=str(exc),
        )
        raise


def main(config: AppConfig | None = None) -> dict[str, int]:
    cfg = config or load_app_config()
    dataset = run_transform(cfg)
    return load_dataset(cfg, dataset)


if __name__ == "__main__":
    main()
