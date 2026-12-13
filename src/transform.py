from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any

from src.config import AppConfig, TableConfig, load_app_config


@dataclass(frozen=True)
class TransformedDataset:
    territories: list[dict[str, Any]]
    indicators: list[dict[str, Any]]
    observations: list[dict[str, Any]]


def _clean_text(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", value).strip().rstrip(".")


def _normalize_match(value: str) -> str:
    return _clean_text(value).casefold()


def _split_name_parts(serie_name: str) -> list[str]:
    cleaned = _clean_text(serie_name)
    if not cleaned:
        return []
    return [_clean_text(part) for part in cleaned.split(".") if _clean_text(part)]


def _extract_territory_from_name(serie_name: str) -> str:
    parts = _split_name_parts(serie_name)
    return parts[0] if parts else ""


def _is_excluded_territory(territory_name: str, exclude_territories: list[str]) -> bool:
    if not territory_name:
        return True
    norm_territory = _normalize_match(territory_name)
    excluded_norm = {_normalize_match(item) for item in exclude_territories if item}
    return norm_territory in excluded_norm


def _matches_allowed_list(parts: list[str], allowed_values: list[str]) -> bool:
    if not allowed_values:
        return True
    norm_parts = {_normalize_match(part) for part in parts}
    norm_allowed = {_normalize_match(val) for val in allowed_values if val}
    if not norm_allowed:
        return True
    return bool(norm_parts.intersection(norm_allowed))


def _matches_table_filters(serie_name: str, filters: dict[str, Any]) -> bool:
    parts = _split_name_parts(serie_name)
    if not parts:
        return False

    territory_name = parts[0]
    exclude_territories = list(filters.get("exclude_territories") or [])
    if _is_excluded_territory(territory_name, exclude_territories):
        return False

    # Claves de listas permitidas configurables en series.yaml por tabla
    allowed_list_keys = ("housing_types", "metrics", "income_types", "subtypes")
    for key in allowed_list_keys:
        allowed_values = list(filters.get(key) or [])
        if not _matches_allowed_list(parts, allowed_values):
            return False

    return True


def _epoch_ms_to_utc_date(epoch_ms: Any) -> str | None:
    if epoch_ms is None:
        return None
    try:
        dt = datetime.fromtimestamp(float(epoch_ms) / 1000.0, tz=timezone.utc)
        return dt.date().isoformat()
    except (ValueError, TypeError, OSError):
        return None


def _build_indicator_name(serie_name: str, territory_name: str) -> str:
    parts = _split_name_parts(serie_name)
    if len(parts) > 1:
        return ". ".join(parts[1:])
    cleaned = _clean_text(serie_name)
    if territory_name and _normalize_match(cleaned).startswith(_normalize_match(territory_name)):
        remainder = _clean_text(cleaned[len(territory_name) :])
        if remainder:
            return remainder
    return cleaned


def transform_raw_payload(
    raw_doc: dict[str, Any],
    table_cfg: TableConfig,
    dataset: TransformedDataset,
) -> None:
    table_id = table_cfg.id
    table_code = table_cfg.code
    domain = table_cfg.domain
    frequency = table_cfg.frequency
    filters = table_cfg.filters or {}
    extracted_at = raw_doc.get("extracted_at_utc")
    series_list = raw_doc.get("data") or []

    seen_territories = {t["territory_name"] for t in dataset.territories}
    seen_indicators = {
        (i["series_code"], i["table_id"]) for i in dataset.indicators
    }

    for serie in series_list:
        if not isinstance(serie, dict):
            continue

        series_code = _clean_text(str(serie.get("COD", "")))
        raw_name = str(serie.get("Nombre", ""))
        territory_name = _extract_territory_from_name(raw_name)

        if not series_code or not _matches_table_filters(raw_name, filters):
            continue

        indicator_name = _build_indicator_name(raw_name, territory_name)
        unit_id = serie.get("FK_Unidad")
        scale_id = serie.get("FK_Escala")

        if territory_name not in seen_territories:
            seen_territories.add(territory_name)
            dataset.territories.append(
                {
                    "territory_name": territory_name,
                    "territory_level": "CCAA",
                }
            )

        indicator_key = (series_code, table_id)
        if indicator_key not in seen_indicators:
            seen_indicators.add(indicator_key)
            dataset.indicators.append(
                {
                    "series_code": series_code,
                    "indicator_name": indicator_name,
                    "full_series_name": _clean_text(raw_name),
                    "domain": domain,
                    "frequency": frequency,
                    "table_id": table_id,
                    "table_code": table_code,
                    "unit_id": unit_id,
                    "scale_id": scale_id,
                }
            )

        for obs in serie.get("Data") or []:
            if not isinstance(obs, dict):
                continue

            dataset.observations.append(
                {
                    "series_code": series_code,
                    "table_id": table_id,
                    "territory_name": territory_name,
                    "year": obs.get("Anyo"),
                    "period_id": obs.get("FK_Periodo"),
                    "data_type_id": obs.get("FK_TipoDato"),
                    "observation_date": _epoch_ms_to_utc_date(obs.get("Fecha")),
                    "value": obs.get("Valor"),
                    "is_secret": bool(obs.get("Secreto", False)),
                    "extracted_at_utc": extracted_at,
                }
            )


def get_latest_raw_files(raw_data_dir: Path) -> list[Path]:
    json_files = sorted(raw_data_dir.glob("*.json"))
    if not json_files:
        return []

    latest_by_prefix: dict[str, Path] = {}
    for path in json_files:
        parts = path.stem.split("_")
        prefix = "_".join(parts[:-2]) if len(parts) >= 3 else path.stem
        latest_by_prefix[prefix] = path

    return sorted(latest_by_prefix.values())


def _find_table_config(raw_doc: dict[str, Any], cfg: AppConfig) -> TableConfig | None:
    doc_table_id = raw_doc.get("table_id")
    doc_table_code = str(raw_doc.get("table_code", "")).upper()

    for table in cfg.tables:
        if doc_table_id is not None and int(doc_table_id) == table.id:
            return table
        if doc_table_code and doc_table_code == table.code.upper():
            return table
    return None


def transform_files(raw_files: list[Path], cfg: AppConfig) -> TransformedDataset:
    dataset = TransformedDataset(
        territories=[],
        indicators=[],
        observations=[],
    )

    for file_path in raw_files:
        with file_path.open("r", encoding="utf-8") as f:
            raw_doc = json.load(f)

        table_cfg = _find_table_config(raw_doc, cfg)
        if table_cfg is None or not table_cfg.enabled:
            continue

        transform_raw_payload(raw_doc, table_cfg, dataset)

    return dataset


def main(config: AppConfig | None = None) -> TransformedDataset:
    cfg = config or load_app_config()
    latest_files = get_latest_raw_files(cfg.raw_data_dir)
    if not latest_files:
        print(f"[WARN] No se encontraron archivos JSON en {cfg.raw_data_dir}")
        return TransformedDataset([], [], [])

    dataset = transform_files(latest_files, cfg)
    print(
        f"[OK] Transformación completada desde {len(latest_files)} archivo(s) -> "
        f"Territorios (CCAA): {len(dataset.territories)} | "
        f"Indicadores: {len(dataset.indicators)} | "
        f"Observaciones: {len(dataset.observations)}"
    )
    return dataset


if __name__ == "__main__":
    main()
