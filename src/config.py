from dataclasses import dataclass
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
import yaml


# Rutas base del proyecto (independientes de dónde ejecutes el script)
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "series.yaml"
DEFAULT_ENV_PATH = PROJECT_ROOT / ".env"
DEFAULT_RAW_DATA_DIR = PROJECT_ROOT / "data" / "raw"


@dataclass(frozen=True)
class PostgresConfig:
    host: str
    port: int
    database: str
    user: str
    password: str


@dataclass(frozen=True)
class PipelineConfig:
    name: str
    base_url: str
    request_timeout_seconds: int
    max_retries: int
    default_nult: int


@dataclass(frozen=True)
class TableConfig:
    id: int
    code: str
    name: str
    domain: str
    frequency: str
    endpoint_type: str
    nult: int
    enabled: bool
    filters: dict[str, Any]


@dataclass(frozen=True)
class AppConfig:
    pipeline: PipelineConfig
    tables: list[TableConfig]
    postgres: PostgresConfig
    raw_data_dir: Path


def _require_key(mapping: dict[str, Any], key: str, context: str) -> Any:
    if key not in mapping or mapping[key] is None:
        raise ValueError(f"Falta la clave obligatoria '{key}' en {context}.")
    return mapping[key]


def load_app_config(
    config_path: Path = DEFAULT_CONFIG_PATH,
    env_path: Path = DEFAULT_ENV_PATH,
) -> AppConfig:
    # 1. Cargar variables de entorno desde .env (si existe)
    if env_path.exists():
        load_dotenv(env_path)

    # 2. Verificar y cargar config/series.yaml
    if not config_path.exists():
        raise FileNotFoundError(f"No se encontró el archivo YAML: {config_path}")

    with config_path.open("r", encoding="utf-8") as file:
        raw_data = yaml.safe_load(file) or {}

    if not isinstance(raw_data, dict):
        raise ValueError("El contenido de series.yaml debe ser un mapeo clave-valor.")

    pipeline_raw = _require_key(raw_data, "pipeline", "series.yaml")
    tables_raw = _require_key(raw_data, "tables", "series.yaml")

    if not isinstance(tables_raw, list) or not tables_raw:
        raise ValueError("'tables' en series.yaml debe ser una lista no vacía.")

    # 3. Construir PipelineConfig
    pipeline_cfg = PipelineConfig(
        name=str(_require_key(pipeline_raw, "name", "pipeline")),
        base_url=str(_require_key(pipeline_raw, "base_url", "pipeline")).rstrip("/"),
        request_timeout_seconds=int(pipeline_raw.get("request_timeout_seconds", 20)),
        max_retries=int(pipeline_raw.get("max_retries", 3)),
        default_nult=int(_require_key(pipeline_raw, "default_nult", "pipeline")),
    )

    # 4. Construir la lista de TableConfig
    tables_cfg: list[TableConfig] = []
    for idx, item in enumerate(tables_raw):
        if not isinstance(item, dict):
            raise ValueError(f"El elemento #{idx} de 'tables' no es un objeto válido.")

        ctx = f"tables[{idx}]"
        tables_cfg.append(
            TableConfig(
                id=int(_require_key(item, "id", ctx)),
                code=str(_require_key(item, "code", ctx)),
                name=str(_require_key(item, "name", ctx)),
                domain=str(_require_key(item, "domain", ctx)),
                frequency=str(_require_key(item, "frequency", ctx)),
                endpoint_type=str(item.get("endpoint_type", "DATOS_TABLA")),
                nult=int(item.get("nult", pipeline_cfg.default_nult)),
                enabled=bool(item.get("enabled", True)),
                filters=dict(item.get("filters") or {}),
            )
        )

    # 5. Construir PostgresConfig desde variables de entorno
    postgres_cfg = PostgresConfig(
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
        database=os.getenv("POSTGRES_DB", "ine_etl"),
        user=os.getenv("POSTGRES_USER", "etl_user"),
        password=os.getenv("POSTGRES_PASSWORD", ""),
    )

    # 6. Asegurar que exista la carpeta para archivos crudos
    DEFAULT_RAW_DATA_DIR.mkdir(parents=True, exist_ok=True)

    return AppConfig(
        pipeline=pipeline_cfg,
        tables=tables_cfg,
        postgres=postgres_cfg,
        raw_data_dir=DEFAULT_RAW_DATA_DIR,
    )
