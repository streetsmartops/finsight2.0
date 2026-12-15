"""Instance sizes and list prices. Edit data/instance_catalog.csv to change them."""
import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional


@dataclass(frozen=True)
class InstanceType:
    name: str
    vcpu: float
    memory_gb: float
    hourly_usd: float
    # Types in the same group have comparable cores, so CPU demand carries over between them.
    group: str
    # Share of CPU a burstable type can sustain, or None for other types.
    cpu_baseline: Optional[float] = None

    @property
    def family(self) -> str:
        return self.name.split(".")[0]


class Catalog:
    def __init__(self, types: List[InstanceType]):
        self._types: Dict[str, InstanceType] = {t.name: t for t in types}

    @classmethod
    def load(cls, path: Path) -> "Catalog":
        with open(path, newline="") as handle:
            types = [
                InstanceType(
                    name=row["instance_type"],
                    vcpu=float(row["vcpu"]),
                    memory_gb=float(row["memory_gb"]),
                    hourly_usd=float(row["hourly_usd"]),
                    group=row["interchange_group"],
                    cpu_baseline=float(row["cpu_baseline_pct"]) / 100 if row["cpu_baseline_pct"] else None,
                )
                for row in csv.DictReader(handle)
            ]
        bad = [t.name for t in types if min(t.vcpu, t.memory_gb, t.hourly_usd) <= 0]
        if bad:
            raise ValueError(f"Catalog values must be above zero: {', '.join(bad)}")
        return cls(types)

    def get(self, name: Optional[str]) -> Optional[InstanceType]:
        return self._types.get(name or "")

    def candidates(self, current: InstanceType, same_family: bool) -> List[InstanceType]:
        """Types that could replace the current one, cheapest first."""
        pool = [
            t for t in self._types.values()
            if (t.family == current.family if same_family else t.group == current.group)
        ]
        return sorted(pool, key=lambda t: (t.hourly_usd, -t.memory_gb))
