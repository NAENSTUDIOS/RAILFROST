"""Open the public RAILFROST Judge Workspace in a browser."""

from __future__ import annotations

import sys
import webbrowser

JUDGE_WORKSPACE_URL = (
    "https://production.d30gviqwdgrf16.amplifyapp.com/judge/workspace"
)


def main() -> int:
    print("Opening the RAILFROST Judge Workspace.")
    print("Register, verify your email, and sign in in the browser.")
    print("This tool does not issue Command Center access codes.")

    if not webbrowser.open(JUDGE_WORKSPACE_URL, new=2):
        print(f"Could not open a browser. Visit: {JUDGE_WORKSPACE_URL}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
