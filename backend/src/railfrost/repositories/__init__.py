"""Repository key patterns and AWS persistence/fixture adapters."""

from railfrost.repositories.dynamo_keys import (
    POWERTOOLS_IDEMPOTENCY_PK,
    SCENARIO_INDEX_PK,
    api_idempotency_key,
    compute_ttl_epoch,
    engine_result_key,
    event_idempotency_key,
    powertools_idempotency_key,
    scenario_index_key,
    scenario_meta_key,
    scenario_summary_key,
)
from railfrost.repositories.dynamo_repo import DynamoDBScenarioRepository
from railfrost.repositories.s3_fixtures import (
    REQUIRED_DATASET_FILES,
    CorridorDatasetBundle,
    S3FixtureRepository,
    build_s3_object_key,
    validate_dataset_document,
)

__all__ = [
    "CorridorDatasetBundle",
    "DynamoDBScenarioRepository",
    "POWERTOOLS_IDEMPOTENCY_PK",
    "REQUIRED_DATASET_FILES",
    "SCENARIO_INDEX_PK",
    "S3FixtureRepository",
    "api_idempotency_key",
    "build_s3_object_key",
    "compute_ttl_epoch",
    "engine_result_key",
    "event_idempotency_key",
    "powertools_idempotency_key",
    "scenario_index_key",
    "scenario_meta_key",
    "scenario_summary_key",
    "validate_dataset_document",
]
