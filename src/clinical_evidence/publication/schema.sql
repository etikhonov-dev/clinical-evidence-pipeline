-- Three OMOP 5.4 DuckDB tables, in CDM column order. Compare with scripts/check_schema.py.
CREATE TABLE person (
    person_id INTEGER NOT NULL, gender_concept_id INTEGER NOT NULL, year_of_birth INTEGER NOT NULL,
    month_of_birth INTEGER, day_of_birth INTEGER, birth_datetime TIMESTAMP,
    race_concept_id INTEGER NOT NULL, ethnicity_concept_id INTEGER NOT NULL,
    location_id INTEGER, provider_id INTEGER, care_site_id INTEGER, person_source_value VARCHAR(50),
    gender_source_value VARCHAR(50), gender_source_concept_id INTEGER,
    race_source_value VARCHAR(50), race_source_concept_id INTEGER,
    ethnicity_source_value VARCHAR(50), ethnicity_source_concept_id INTEGER
);
CREATE TABLE observation_period (
    observation_period_id INTEGER NOT NULL, person_id INTEGER NOT NULL,
    observation_period_start_date DATE NOT NULL, observation_period_end_date DATE NOT NULL,
    period_type_concept_id INTEGER NOT NULL
);
CREATE TABLE measurement (
    measurement_id INTEGER NOT NULL, person_id INTEGER NOT NULL, measurement_concept_id INTEGER NOT NULL,
    measurement_date DATE NOT NULL, measurement_datetime TIMESTAMP, measurement_time VARCHAR(10),
    measurement_type_concept_id INTEGER NOT NULL, operator_concept_id INTEGER,
    value_as_number NUMERIC, value_as_concept_id INTEGER, unit_concept_id INTEGER,
    range_low NUMERIC, range_high NUMERIC, provider_id INTEGER, visit_occurrence_id INTEGER,
    visit_detail_id INTEGER, measurement_source_value VARCHAR(50), measurement_source_concept_id INTEGER,
    unit_source_value VARCHAR(50), unit_source_concept_id INTEGER, value_source_value VARCHAR(50),
    measurement_event_id INTEGER, meas_event_field_concept_id INTEGER
);

-- Internal relations are outside the CDM.
CREATE TABLE evidence (
    evidence_id VARCHAR PRIMARY KEY, source VARCHAR NOT NULL, revision INTEGER NOT NULL,
    origin VARCHAR NOT NULL, locator VARCHAR NOT NULL, issued DATE NOT NULL, available DATE NOT NULL,
    payload JSON NOT NULL
);
CREATE TABLE clinical_event (
    event_id VARCHAR PRIMARY KEY, patient VARCHAR NOT NULL, collected DATE NOT NULL,
    loinc VARCHAR NOT NULL, result NUMERIC NOT NULL, unit VARCHAR NOT NULL
);
CREATE TABLE event_evidence (event_id VARCHAR, evidence_id VARCHAR, role VARCHAR,
    PRIMARY KEY (event_id, evidence_id));
CREATE TABLE lineage (event_id VARCHAR PRIMARY KEY, measurement_id INTEGER UNIQUE NOT NULL,
    fhir_id VARCHAR UNIQUE NOT NULL);
