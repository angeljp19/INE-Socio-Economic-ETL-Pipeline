from pathlib import Path
import sys
import time

from src.config import AppConfig, load_app_config
from src.extract import extract_all_tables
from src.load import load_dataset
from src.transform import TransformedDataset, transform_files


def run_full_pipeline(config: AppConfig | None = None) -> dict[str, object]:
    start_time = time.perf_counter()
    cfg = config or load_app_config()

    print(f"[START] Pipeline: {cfg.pipeline.name}")

    # 1. Extract
    print("[STAGE 1/3] Extrayendo datos desde la API del INE...")
    raw_files: list[Path] = extract_all_tables(cfg)
    if not raw_files:
        raise RuntimeError("La etapa de extracción no generó archivos raw.")

    # 2. Transform
    print("[STAGE 2/3] Transformando y filtrando datos por CCAA...")
    dataset: TransformedDataset = transform_files(raw_files, cfg)
    print(
        f"[TRANSFORM] Territorios: {len(dataset.territories)} | "
        f"Indicadores: {len(dataset.indicators)} | "
        f"Observaciones: {len(dataset.observations)}"
    )

    # 3. Load
    print("[STAGE 3/3] Cargando en PostgreSQL (UPSERT idempotente)...")
    load_summary = load_dataset(cfg, dataset)

    elapsed = time.perf_counter() - start_time
    result = {
        "pipeline_name": cfg.pipeline.name,
        "raw_files_count": len(raw_files),
        "territories": len(dataset.territories),
        "indicators": len(dataset.indicators),
        "observations_transformed": len(dataset.observations),
        "load_summary": load_summary,
        "elapsed_seconds": round(elapsed, 2),
    }

    print(f"[SUCCESS] Pipeline completado en {result['elapsed_seconds']}s.")
    return result


def main() -> None:
    try:
        run_full_pipeline()
    except Exception as exc:
        print(f"[ERROR] Falló la ejecución del pipeline: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
