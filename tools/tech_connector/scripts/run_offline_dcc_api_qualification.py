"""Write the host-free official API qualification report."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from tech_connector.game_engine.integration.dcc_offline_api_qualification_service import (
    qualify_offline_dcc_api_contracts,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    report = qualify_offline_dcc_api_contracts()
    output = Path(args.output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], indent=2, sort_keys=True))
    return 0 if report["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
