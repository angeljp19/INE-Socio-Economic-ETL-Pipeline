# INE Socio-Economic ETL Pipeline (Housing Price Index & Living Conditions)

An end-to-end, containerized ETL data engineering pipeline that extracts regional socio-economic data from the Spanish National Statistics Institute (**INE**) REST API, transforms and normalizes mixed temporal granularities (quarterly and annual series), loads the results idempotently into a **PostgreSQL 16** star schema, and exposes analytical views for **Power BI** consumption.

---

## Table of Contents

1. [Architecture Overview](#architecture-overview)
2. [Data Sources](#data-sources)
3. [Project Structure](#project-structure)
4. [Database Star Schema & Views](#database-star-schema--views)
5. [Setup & Execution](#setup--execution)
6. [Analytical SQL Queries](#analytical-sql-queries)
7. [Power BI Data Model](#power-bi-data-model)

---

## Architecture Overview

```text
+-------------------+       +-----------------------+       +---------------------------+
|   INE JSON API    | ----> |  Python ETL Pipeline  | ----> |  PostgreSQL 16 (Docker)   |
| - Table 79563     |       | - extract.py          |       | - Star Schema (Dim/Fact)  |
| - Table 9947      |       | - transform.py        |       | - etl_pipeline_runs audit |
+-------------------+       | - load.py (UPSERT)    |       | - Analytical SQL Views    |
                            +-----------------------+       +-------------+-------------+
                                                                          |
                                                                          v
                                                            +---------------------------+
                                                            |     Power BI Desktop      |
                                                            | - Star Model (1:* Dim)    |
                                                            +---------------------------+
```

### Key Engineering Features

* **Declarative Configuration (`config/series.yaml`):** Target INE tables, territorial filters (19 Autonomous Communities and Cities), unit normalization, and indicator metadata are decoupled from core Python logic.
* **Mixed-Granularity Normalization:** Reconciles quarterly housing price data (`quarter` $1 \dots 4$) with annual household income metrics (`quarter` $0$) inside a unified fact table.
* **Idempotent Loading (`UPSERT`):** Uses PostgreSQL `ON CONFLICT` clauses so repeated pipeline runs update existing observations safely without creating duplicates.
* **Pipeline Observability:** Logs execution timestamps, row counts, and run statuses in `etl_pipeline_runs`.

---

## Data Sources

Data is fetched directly from the official INE JSON endpoints (`servicios.ine.es/wstempus/js/ES/DATOS_TABLA/{table_id}`):

| Source Code | INE Table ID | Dataset Name | Frequency | Extracted Metrics |
| :--- | :--- | :--- | :--- | :--- |
| **`IPV_CCAA`** | `79563` | Housing Price Index (*Índice de Precios de Vivienda*) by Autonomous Community | Quarterly (`T1`–`T4`) | General Index (`Base 2025=100`) & YoY Variation (`%`) |
| **`ECV_CCAA`** | `9947` | Living Conditions Survey (*Encuesta de Condiciones de Vida*) by Autonomous Community | Annual (`quarter = 0`) | Average Net Income per Person (`EUR`) |

* **Coverage:** 19 Spanish territories (17 Autonomous Communities + Ceuta and Melilla), 3 core indicators (57 series), and 798 historical and current observations.

---

## Project Structure

```text
.
├── config/
│   └── series.yaml              # Declarative table, territory, and indicator rules
├── data/
│   └── raw/                     # Timestamped raw JSON payloads from INE API
├── sql/
│   ├── 01_init_schema.sql       # Star schema DDL (dimensions, fact, audit table)
│   └── 02_create_views.sql      # Analytical views for BI consumption
├── src/
│   ├── config.py                # Environment & YAML configuration loader
│   ├── extract.py               # INE API HTTP client and raw JSON persistence
│   ├── transform.py             # Filtering, period parsing, and schema mapping
│   └── load.py                  # Transactional PostgreSQL UPSERT & audit logging
├── docker-compose.yml           # PostgreSQL 16 container configuration
├── run_pipeline.py              # Single-command end-to-end ETL orchestrator
├── requirements.txt             # Python dependencies
└── .env.example                 # Environment variable template
```

---

## Database Star Schema & Views

### Core Tables (`sql/01_init_schema.sql`)

* **`dim_territory`:** Master dimension of the 19 Spanish Autonomous Communities and Cities (`territory_id`, `ine_code`, `territory_name`).
* **`dim_indicator`:** Metadata for each metric (`indicator_id`, `indicator_code`, `indicator_name`, `domain`, `frequency`, `unit`, `base_reference`, `source_table_id`, `source_table_code`).
* **`fact_socioeconomic_observations`:** Central fact table storing `territory_id`, `indicator_id`, `ine_series_code`, `year`, `quarter`, `period_label`, `value`, and `is_secret`, enforced by a unique composite constraint for idempotency.
* **`etl_pipeline_runs`:** Audit log tracking every execution (`pipeline_name`, `started_at`, `finished_at`, `status`, `rows_upserted`).

### Analytical Views (`sql/02_create_views.sql`)

1. **`vw_ccaa_annual_housing_income`:** Aggregates quarterly IPV metrics to annual averages and joins them with annual ECV net income per person by `territory_id` and `year`. Includes `has_both_metrics` to filter overlapping years cleanly.
2. **`vw_ccaa_quarterly_housing`:** Provides quarterly IPV index and YoY percentage changes alongside window-function benchmarks (`ccaa_avg_yoy_pct`, `spread_vs_ccaa_avg_pp`, and `quarter_yoy_rank`).
3. **`vw_observations_flat`:** Denormalized view joining facts with full territory and indicator attributes for ad-hoc querying.

---

## Setup & Execution

### 1. Prerequisites

* Docker & Docker Compose
* Python 3.11+

### 2. Environment Configuration

Copy `.env.example` to `.env` and adjust credentials if needed:

```bash
cp .env.example .env
```

### 3. Start PostgreSQL & Initialize Schema

```bash
docker compose up -d
```

Apply the analytical views (PowerShell):

```powershell
Get-Content sql/02_create_views.sql -Raw | docker compose exec -T postgres psql -U etl_user -d ine_etl
```

*(Bash/Linux/macOS equivalent)*:

```bash
docker compose exec -T postgres psql -U etl_user -d ine_etl < sql/02_create_views.sql
```

### 4. Run the ETL Pipeline

Install Python dependencies and execute the orchestrator:

```bash
pip install -r requirements.txt
python run_pipeline.py
```

### 5. Verify Data in PostgreSQL

```bash
docker compose exec postgres psql -U etl_user -d ine_etl -c "\dv"
```

---

## Analytical SQL Queries

Query `vw_ccaa_annual_housing_income` to compare net income levels against housing price acceleration in the latest overlapping year:

```sql
SELECT
    territory_name,
    year,
    net_income_per_person_eur,
    ipv_yoy_avg_pct,
    ipv_yoy_q4_pct
FROM vw_ccaa_annual_housing_income
WHERE has_both_metrics = TRUE
  AND year = (SELECT MAX(year) FROM vw_ccaa_annual_housing_income WHERE has_both_metrics = TRUE)
ORDER BY net_income_per_person_eur DESC;
```

---

## Power BI Data Model

The PostgreSQL database connects directly to **Power BI Desktop** (`localhost:5432`, database `ine_etl`, Import mode) using a star-schema relationship layout:

* `public.dim_territory[territory_id]` (**1**) $\rightarrow$ `public.vw_ccaa_annual_housing_income[territory_id]` (**\***)
* `public.dim_territory[territory_id]` (**1**) $\rightarrow$ `public.vw_ccaa_quarterly_housing[territory_id]` (**\***)

Using `dim_territory[territory_name]` in report slicers enables synchronized cross-filtering across both annual income comparisons and quarterly housing price trends.