"""Trusted administrative script to mint a single-use 128-bit Command Center Access Code.

Stores ONLY the salted SHA-256 hash in DynamoDB (10-minute expiry, 5 max attempts)
and prints the plaintext code once for an authorized operator. Never persists plaintext codes.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_SRC = REPO_ROOT / "backend" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from railfrost.provenance.freshness import format_utc_iso8601  # noqa: E402
from railfrost.repositories.simulation_repo import SimulationRepository  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Issue a single-use 128-bit RAILFROST Command Center Access Code (stores hash only)."
    )
    parser.add_argument("--table-name", required=True, help="DynamoDB state table name")
    parser.add_argument("--operator-username", required=True, help="Designated operator Cognito username")
    parser.add_argument("--region", default="ap-south-1", help="AWS region (default ap-south-1)")
    parser.add_argument("--dry-run", action="store_true", help="Print key derivation format without calling AWS")
    parser.add_argument("--revoke", action="store_true", help="Immediately revoke the currently active operator code")
    args = parser.parse_args()

    now_iso = format_utc_iso8601(datetime.now(timezone.utc))
    if args.dry_run:
        from railfrost.repositories.simulation_repo import generate_one_time_operator_code, hash_access_code, normalize_access_code
        import secrets

        code = generate_one_time_operator_code()
        salt = secrets.token_hex(16)
        digest = hash_access_code(normalize_access_code(code), salt)
        print(f"[DRY-RUN] Generated 128-bit code (hash-only): digest_prefix={digest[:16]}...")
        return 0

    repo = SimulationRepository(table_name=args.table_name, region_name=args.region)
    if args.revoke:
        revoked = repo.revoke_operator_access_code(now_utc=now_iso)
        print(f"REVOKED active Command Center Access Code at {revoked['revoked_at']}")
        return 0
    issued = repo.issue_operator_access_code(
        operator_username=args.operator_username,
        now_utc=now_iso,
    )
    print(f"COMMAND CENTER ACCESS CODE (10 min expiry, single-use, 5 attempts): {issued['access_code']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
