"""Sync once and exit. Run daily from cron: python -m finsight.fleet.sync"""
import json
import sys

from finsight.fleet.config import get_config
from finsight.fleet.service import Service, UserError


def main() -> int:
    try:
        result = Service(get_config()).sync()
    except UserError as error:
        print(error, file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0 if all(s["ok"] for s in result["sources"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
