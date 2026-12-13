-- 01_create_tables.sql
-- Esquema estrella e idempotente para indicadores socioeconómicos del INE

-- 1. Dimensión Geográfica (Comunidades y Ciudades Autónomas)
CREATE TABLE IF NOT EXISTS dim_territory (
    territory_id SERIAL PRIMARY KEY,
    ine_code VARCHAR(10) UNIQUE,                  -- Ej: '01', '09', '13'
    territory_name VARCHAR(100) NOT NULL UNIQUE,  -- Ej: 'Andalucía', 'Cataluña', 'Madrid, Comunidad de'
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- 2. Dimensión de Indicadores / Métricas
CREATE TABLE IF NOT EXISTS dim_indicator (
    indicator_id SERIAL PRIMARY KEY,
    indicator_code VARCHAR(50) NOT NULL UNIQUE,   -- Ej: 'IPV_GENERAL_INDEX', 'IPV_GENERAL_YOY', 'ECV_NET_INCOME_PERSON'
    source_table_id INTEGER NOT NULL,             -- Ej: 79563, 9947
    source_table_code VARCHAR(50) NOT NULL,       -- Ej: 'IPV_CCAA', 'ECV_CCAA'
    indicator_name VARCHAR(255) NOT NULL,
    domain VARCHAR(50) NOT NULL,                  -- Ej: 'housing', 'living_conditions'
    frequency VARCHAR(20) NOT NULL,               -- Ej: 'quarterly', 'annual'
    unit VARCHAR(50) NOT NULL,                    -- Ej: 'Index (Base 2025=100)', '%', 'EUR'
    base_reference VARCHAR(100),                  -- Ej: 'Base 2025', 'Base 2013 (Metodología ECV)'
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- 3. Tabla de Hechos: Observaciones Socioeconómicas
CREATE TABLE IF NOT EXISTS fact_socioeconomic_observations (
    observation_id BIGSERIAL PRIMARY KEY,
    territory_id INTEGER NOT NULL REFERENCES dim_territory(territory_id),
    indicator_id INTEGER NOT NULL REFERENCES dim_indicator(indicator_id),
    ine_series_code VARCHAR(30) NOT NULL,         -- Ej: 'IPV1594', 'ECV3907'
    year INTEGER NOT NULL CHECK (year BETWEEN 1990 AND 2100),
    quarter SMALLINT NOT NULL DEFAULT 0 CHECK (quarter BETWEEN 0 AND 4), -- 0 = Anual, 1..4 = Trimestral
    period_label VARCHAR(15) NOT NULL,            -- Ej: '2026T3' o '2025'
    value NUMERIC(14, 4) NOT NULL,
    is_secret BOOLEAN NOT NULL DEFAULT FALSE,
    extracted_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,

    -- Clave natural única para garantizar cargas idempotentes (UPSERT)
    CONSTRAINT uq_fact_observation UNIQUE (territory_id, indicator_id, year, quarter)
);

-- Índices para acelerar cruces analíticos por tiempo y territorio
CREATE INDEX IF NOT EXISTS idx_fact_year_quarter ON fact_socioeconomic_observations(year, quarter);
CREATE INDEX IF NOT EXISTS idx_fact_territory ON fact_socioeconomic_observations(territory_id);
CREATE INDEX IF NOT EXISTS idx_fact_indicator ON fact_socioeconomic_observations(indicator_id);

-- 4. Tabla de Auditoría de Ejecuciones ETL
CREATE TABLE IF NOT EXISTS etl_pipeline_runs (
    run_id SERIAL PRIMARY KEY,
    pipeline_name VARCHAR(100) NOT NULL,
    started_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TIMESTAMP WITH TIME ZONE,
    status VARCHAR(20) NOT NULL CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED')),
    rows_extracted INTEGER DEFAULT 0,
    rows_validated INTEGER DEFAULT 0,
    rows_upserted INTEGER DEFAULT 0,
    error_message TEXT
);
