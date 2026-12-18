# `demo-corridor-v1` — Synthetic Corridor Dataset Fixtures

**Dataset Version:** `demo-corridor-v1`  
**Data Mode:** `DEMO_DATA` (synthetic static fixtures only)  
**Schema Version:** `2.0.0`

> [!WARNING]
> **Strictly Synthetic Data:** All stations (`DEMO-STN-01` .. `DEMO-STN-06`), services (`DEMO-SVC-101`, `DEMO-SVC-201`, `DEMO-SVC-901`), capacities, schedules, and occupancy counts in this directory are fictional, versioned demonstration fixtures. They are **not** scraped from NTES or CRIS and **never** represent live train movements or official station infrastructure capacities.

---

## Files

1. **`dataset_metadata.json`**: Version manifest declaring `dataset_version` (`demo-corridor-v1`), `data_mode` (`DEMO_DATA`), `required_objects`, S3 prefix layout, and explicit limitations for `S3FixtureRepository` validation.
2. **`stations.json`**: Synthetic corridor stations and zones (`ZONE-CONCOURSE`, `ZONE-PF-1`, `ZONE-PF-2`, `ZONE-HOLDING`, `ZONE-WAITING-ANNEX`). Deliberately marks `DEMO-STN-03 / ZONE-WAITING-ANNEX` capacity as `"UNKNOWN"` to enforce `PLATFORMFLOW` `UNKNOWN` behavior without inventing capacities.
3. **`services.json`**: Directed corridor service legs (`DEMO-SVC-101`), connecting shuttle (`DEMO-SVC-201`) with `minimum_transfer_minutes: 15`, and disconnected branch (`DEMO-SVC-901`) on `DEMO-STN-05 -> DEMO-STN-06` to test `FOGCAST` disconnected-graph behavior.
4. **`station_graphs.json`**: Walkable accessibility graph for `DEMO-STN-03` covering all required node types (`entrance`, `concourse`, `platform`, `lift`, `ramp`, `stairs`, `toilet`, `help_point`, `waiting_zone`), including:
   - `NODE-RAMP-PF1` (`step_free: true`, `AVAILABLE`) alongside `NODE-STAIRS-PF1` (`step_free: false`)
   - `NODE-LIFT-PF2` (`availability_status: "UNKNOWN"`) so step-free routing to `NODE-PF-2` must exclude stairs and the unknown lift and return `NO_KNOWN_STEP_FREE_ROUTE` / `UNKNOWN`
   - `NODE-DETACHED-GATE` (disconnected entrance node)
   - Explicit `"UNKNOWN"` staffing status on facilities.
5. **`baseline_counts.json`**: Synthetic 15-minute baseline counts for `PLATFORMFLOW`. Includes `DEMO-STN-02 / ZONE-HOLDING` with `"UNKNOWN"` baseline occupancy and exits to exercise missing-baseline `UNKNOWN` handling.

---

## Private S3 Deployment Object Layout (Post-Approval)

During approved AWS deployment, resolve the actual CloudFormation-generated fixtures bucket name from the stack output `PlannedFixturesBucketName` (`aws cloudformation describe-stacks --stack-name railfrost-demo --query "Stacks[0].Outputs[?OutputKey=='PlannedFixturesBucketName'].OutputValue" --output text --profile nasir-admin --region ap-south-1`) and upload all five JSON dataset files verbatim under the `demo-corridor-v1/` prefix:

```text
s3://<PlannedFixturesBucketName>/demo-corridor-v1/dataset_metadata.json
s3://<PlannedFixturesBucketName>/demo-corridor-v1/stations.json
s3://<PlannedFixturesBucketName>/demo-corridor-v1/services.json
s3://<PlannedFixturesBucketName>/demo-corridor-v1/station_graphs.json
s3://<PlannedFixturesBucketName>/demo-corridor-v1/baseline_counts.json
```

In AWS Lambda execution, `S3FixtureRepository` reads strictly from private S3 via TLS and never falls back to local repository files.

---

## Privacy & Provenance Compliance

- Contains zero PII, PNRs, phone numbers, exact GPS tracks, or disability diagnoses.
- All timestamps use UTC ISO-8601 (`2026-12-17T03:00:00Z`).
- Every file carries `data_mode`, `dataset_version`, `schema_version`, `source_id`, `source_timestamp`, and `limitations`.
