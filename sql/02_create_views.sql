-- 02_create_views.sql
-- Vistas analíticas listas para consumir en Power BI, Metabase o Streamlit

-- 1. Vista Anual Comparativa: Renta Neta Media (ECV) vs. Vivienda (IPV agregado anual)
-- Resuelve la diferencia de granularidad entre trimestres (IPV) y años (ECV).
CREATE OR REPLACE VIEW vw_ccaa_annual_housing_income AS
WITH ipv_yearly AS (
    SELECT
        f.territory_id,
        f.year,
        ROUND(AVG(f.value) FILTER (WHERE i.unit LIKE 'Index%'), 3) AS ipv_index_avg,
        ROUND(AVG(f.value) FILTER (WHERE i.unit = '%'), 2) AS ipv_yoy_avg_pct,
        MAX(f.value) FILTER (WHERE i.unit = '%' AND f.quarter = 4) AS ipv_yoy_q4_pct,
        COUNT(*) FILTER (WHERE i.unit = '%') AS quarters_reported
    FROM fact_socioeconomic_observations f
    JOIN dim_indicator i ON i.indicator_id = f.indicator_id
    WHERE i.source_table_code = 'IPV_CCAA'
    GROUP BY f.territory_id, f.year
),
ecv_yearly AS (
    SELECT
        f.territory_id,
        f.year,
        ROUND(MAX(f.value), 2) AS net_income_per_person_eur
    FROM fact_socioeconomic_observations f
    JOIN dim_indicator i ON i.indicator_id = f.indicator_id
    WHERE i.source_table_code = 'ECV_CCAA'
      AND f.quarter = 0
    GROUP BY f.territory_id, f.year
)
SELECT
    t.territory_id,
    t.territory_name,
    COALESCE(p.year, e.year) AS year,
    MAKE_DATE(COALESCE(p.year, e.year), 1, 1) AS year_date,
    e.net_income_per_person_eur,
    p.ipv_index_avg,
    p.ipv_yoy_avg_pct,
    p.ipv_yoy_q4_pct,
    COALESCE(p.quarters_reported, 0) AS ipv_quarters_reported,
    CASE
        WHEN e.net_income_per_person_eur IS NOT NULL AND p.ipv_yoy_avg_pct IS NOT NULL
        THEN TRUE
        ELSE FALSE
    END AS has_both_metrics
FROM dim_territory t
LEFT JOIN ipv_yearly p ON p.territory_id = t.territory_id
FULL OUTER JOIN ecv_yearly e
    ON e.territory_id = t.territory_id
    AND e.year = p.year
WHERE COALESCE(p.year, e.year) IS NOT NULL;


-- 2. Vista Trimestral de Vivienda (IPV): Series temporales y comparativa contra media autonómica
-- Ideal para gráficos de líneas, mapas de calor trimestrales y tarjetas KPI del último trimestre.
CREATE OR REPLACE VIEW vw_ccaa_quarterly_housing AS
WITH base_ipv AS (
    SELECT
        t.territory_id,
        t.territory_name,
        f.year,
        f.quarter,
        f.period_label,
        MAKE_DATE(f.year, ((f.quarter - 1) * 3) + 1, 1) AS quarter_start_date,
        MAX(f.value) FILTER (WHERE i.unit LIKE 'Index%') AS ipv_index,
        MAX(f.value) FILTER (WHERE i.unit = '%') AS ipv_yoy_pct
    FROM fact_socioeconomic_observations f
    JOIN dim_territory t ON t.territory_id = f.territory_id
    JOIN dim_indicator i ON i.indicator_id = f.indicator_id
    WHERE i.source_table_code = 'IPV_CCAA'
      AND f.quarter BETWEEN 1 AND 4
    GROUP BY t.territory_id, t.territory_name, f.year, f.quarter, f.period_label
)
SELECT
    territory_id,
    territory_name,
    year,
    quarter,
    period_label,
    quarter_start_date,
    ipv_index,
    ipv_yoy_pct,
    ROUND(AVG(ipv_yoy_pct) OVER (PARTITION BY year, quarter), 2) AS ccaa_avg_yoy_pct,
    ROUND(ipv_yoy_pct - AVG(ipv_yoy_pct) OVER (PARTITION BY year, quarter), 2) AS spread_vs_ccaa_avg_pp,
    RANK() OVER (PARTITION BY year, quarter ORDER BY ipv_yoy_pct DESC) AS quarter_yoy_rank
FROM base_ipv;


-- 3. Vista Plana (One-Big-Table) de Observaciones + Monitoreo ETL
-- Útil en Metabase o Power BI cuando quieres filtrar libremente por cualquier indicador sin modelar relaciones.
CREATE OR REPLACE VIEW vw_observations_flat AS
SELECT
    f.observation_id,
    t.territory_id,
    t.territory_name,
    i.indicator_id,
    i.indicator_code,
    i.indicator_name,
    i.domain,
    i.frequency,
    i.unit,
    i.base_reference,
    i.source_table_id,
    i.source_table_code,
    f.ine_series_code,
    f.year,
    f.quarter,
    f.period_label,
    CASE
        WHEN f.quarter = 0 THEN MAKE_DATE(f.year, 1, 1)
        ELSE MAKE_DATE(f.year, ((f.quarter - 1) * 3) + 1, 1)
    END AS period_start_date,
    f.value,
    f.is_secret,
    f.extracted_at,
    f.updated_at
FROM fact_socioeconomic_observations f
JOIN dim_territory t ON t.territory_id = f.territory_id
JOIN dim_indicator i ON i.indicator_id = f.indicator_id;
