"""Reading usage and cost from a CSV file, one server-day per line."""
from datetime import date
from typing import Tuple

from finsight.fleet.models import Observation, Resource

REQUIRED = ("resource_id", "day", "instance_type")
NUMBERS = ("cost_usd", "cpu_avg", "cpu_peak", "mem_peak", "ple_min", "active_users")
PERCENTAGES = ("cpu_avg", "cpu_peak", "mem_peak")


class CsvRowError(ValueError):
    """A line that cannot be read. The message names the line for the user."""


def parse_row(row: dict, line: int) -> Tuple[Resource, Observation]:
    """One CSV line as a server and its day of usage. Raises CsvRowError naming the line."""
    def text(column: str) -> str:
        return (row.get(column) or "").strip()

    try:
        day = date.fromisoformat((row["day"] or "").strip())
        values = {n: float(row[n]) if text(n) else None for n in NUMBERS}
    except ValueError as error:
        raise CsvRowError(f"Line {line}: {error}") from error
    if any(v is not None and not 0 <= v < 1e12 for v in values.values()):
        raise CsvRowError(f"Line {line}: numbers must be zero or more")
    if any(values[n] is not None and values[n] > 100 for n in PERCENTAGES):
        raise CsvRowError(f"Line {line}: CPU and memory are percentages, so they cannot be above 100")
    rid, size = (row["resource_id"] or "").strip(), (row["instance_type"] or "").strip()
    if not rid or not size:
        raise CsvRowError(f"Line {line}: resource_id and instance_type are required")
    resource = Resource(
        rid, text("name") or rid, text("service") or "untagged", text("team"),
        text("environment"), text("account_id"), text("region"),
        "db" if text("role").lower() == "db" else "app",
    )
    return resource, Observation(day=day, instance_type=size, **values)
