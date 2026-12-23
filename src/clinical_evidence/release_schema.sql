CREATE TABLE drug_exposure (
    drug_exposure_id integer NOT NULL,
    person_id integer NOT NULL,
    drug_concept_id integer NOT NULL,
    drug_exposure_start_date date NOT NULL,
    drug_exposure_start_datetime TIMESTAMP NULL,
    drug_exposure_end_date date NOT NULL,
    drug_exposure_end_datetime TIMESTAMP NULL,
    verbatim_end_date date NULL,
    drug_type_concept_id integer NOT NULL,
    stop_reason varchar(20) NULL,
    refills integer NULL,
    quantity NUMERIC NULL,
    days_supply integer NULL,
    sig TEXT NULL,
    route_concept_id integer NULL,
    lot_number varchar(50) NULL,
    provider_id integer NULL,
    visit_occurrence_id integer NULL,
    visit_detail_id integer NULL,
    drug_source_value varchar(50) NULL,
    drug_source_concept_id integer NULL,
    route_source_value varchar(50) NULL,
    dose_unit_source_value varchar(50) NULL );
CREATE TABLE condition_occurrence (
    condition_occurrence_id integer NOT NULL,
    person_id integer NOT NULL,
    condition_concept_id integer NOT NULL,
    condition_start_date date NOT NULL,
    condition_start_datetime TIMESTAMP NULL,
    condition_end_date date NULL,
    condition_end_datetime TIMESTAMP NULL,
    condition_type_concept_id integer NOT NULL,
    condition_status_concept_id integer NULL,
    stop_reason varchar(20) NULL,
    provider_id integer NULL,
    visit_occurrence_id integer NULL,
    visit_detail_id integer NULL,
    condition_source_value varchar(50) NULL,
    condition_source_concept_id integer NULL,
    condition_status_source_value varchar(50) NULL );

CREATE SCHEMA audit;
CREATE TABLE audit.clinical_event (
    event_id VARCHAR PRIMARY KEY, kind VARCHAR, clinical DATE, part VARCHAR,
    state VARCHAR, concept VARCHAR, payload JSON
);
CREATE TABLE audit.evidence (
    evidence_id VARCHAR PRIMARY KEY, source_id VARCHAR, revision INTEGER, source_kind VARCHAR,
    issued DATE, available DATE, locator VARCHAR, extractor VARCHAR, origin VARCHAR, payload JSON
);
CREATE TABLE audit.event_evidence (
    event_id VARCHAR, evidence_id VARCHAR PRIMARY KEY, role VARCHAR, related VARCHAR
);
CREATE TABLE audit.projection (
    event_id VARCHAR, format VARCHAR, disposition VARCHAR, target VARCHAR, report VARCHAR,
    status VARCHAR, PRIMARY KEY (event_id, format)
);
CREATE TABLE audit.mapping_decision (
    event_id VARCHAR, system VARCHAR, edition VARCHAR, code VARCHAR, source_id INTEGER,
    targets INTEGER[], domain VARCHAR, status VARCHAR, PRIMARY KEY (event_id, system)
);
CREATE TABLE audit.registry_decision (
    policy VARCHAR, eligible BOOLEAN, qualifying VARCHAR[], lost_support VARCHAR[],
    first_qualified DATE, refuted BOOLEAN
);
CREATE TABLE audit.review (target VARCHAR, reason VARCHAR);
