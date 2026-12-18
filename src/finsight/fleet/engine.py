"""Sizing decisions and what-if simulation.

Everything here is a pure function of the observations it is given. The overview, the
backtest and paper mode all call the same code, so a backtest tests what actually runs.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median
from typing import Callable, Dict, List, Optional, Sequence

from finsight.fleet.catalog import Catalog, InstanceType
from finsight.fleet.models import Decision, Observation, Policy, Resource

MIN_MONTHLY_GROWTH = 0.02


@dataclass(frozen=True)
class Forecast:
    high: float                  # highest demand expected within the horizon
    recent_high: float
    daily_growth: float          # 0 when there is no reliable upward trend

    def days_until(self, capacity: float) -> Optional[int]:
        if self.recent_high >= capacity:
            return 0
        if self.daily_growth <= 0:
            return None
        return max(0, int((capacity - self.recent_high) / self.daily_growth))


def forecast(points: Sequence[tuple], horizon: int) -> Optional[Forecast]:
    """Project peak demand from (day, value) pairs in day order.

    Growth is the median change between weekly highs, so quiet weekends do not hide it and one
    spike or jump does not look like it. Decline is not projected: the recent high stays the
    floor, because removing capacity on a guess that demand keeps falling is the costly mistake.
    """
    if not points:
        return None
    last = points[-1][0]
    recent_high = max(v for _, v in points)
    weeks: Dict[int, List[float]] = {}
    for day, value in points:
        weeks.setdefault((last - day).days // 7, []).append(value)
    highs = [max(weeks[w]) for w in sorted(weeks, reverse=True) if len(weeks[w]) >= 5]
    changes = [b - a for a, b in zip(highs, highs[1:])]
    growth = 0.0
    if len(changes) >= 3 and sum(c > 0 for c in changes) >= 0.7 * len(changes):
        growth = median(changes) / 7
    # Ignore drift too small to matter.
    if growth * 30 < MIN_MONTHLY_GROWTH * recent_high:
        growth = 0.0
    return Forecast(recent_high + growth * horizon, recent_high, growth)


@dataclass(frozen=True)
class Demand:
    """Recent demand in absolute units, so it can be compared with any instance size."""
    days: int
    cpu: Optional[Forecast]
    cpu_avg: Optional[float]
    memory: Optional[Forecast]
    memory_complete: bool
    # Lowest page life expectancy per GB of memory.
    ple_per_gb: Optional[float]


def measure(history: Sequence[Observation], day: date, lookback: int, horizon: int, catalog: Catalog) -> Demand:
    """Summarise the lookback window ending on `day`. Later observations are ignored."""
    start = day - timedelta(days=lookback)
    cpu, cpu_avg, memory, ple = [], [], [], []
    for obs in history:
        if not start < obs.day <= day:
            continue
        size = catalog.get(obs.instance_type)
        if size is None or obs.cpu_peak is None:
            continue
        cpu.append((obs.day, obs.cpu_peak / 100 * size.vcpu))
        if obs.cpu_avg is not None:
            cpu_avg.append(obs.cpu_avg / 100 * size.vcpu)
        if obs.mem_peak is not None:
            memory.append((obs.day, obs.mem_peak / 100 * size.memory_gb))
        if obs.ple_min is not None:
            ple.append(obs.ple_min / size.memory_gb)
    return Demand(
        days=len(cpu),
        cpu=forecast(cpu, horizon),
        cpu_avg=max(cpu_avg) if cpu_avg else None,
        memory=forecast(memory, horizon),
        memory_complete=bool(cpu) and len(memory) >= 0.9 * len(cpu),
        ple_per_gb=min(ple) if cpu and len(ple) >= 0.9 * len(cpu) else None,
    )


def _pct(value: float) -> str:
    return f"{value:.0f}%"


@dataclass(frozen=True)
class _Fit:
    """How forecast demand would load any instance size, judged against the policy."""
    demand: Demand
    held: InstanceType
    policy: Policy
    is_db: bool
    # None when memory cannot be judged: databases (SQL Server fills whatever memory it has,
    # so its percentage says nothing about need) or too few memory readings.
    memory: Optional[Forecast]

    @classmethod
    def of(cls, resource: Resource, demand: Demand, held: InstanceType, policy: Policy) -> "_Fit":
        is_db = resource.role == "db"
        memory = None if is_db or not demand.memory_complete else demand.memory
        return cls(demand, held, policy, is_db, memory)

    def cpu_pct(self, size: InstanceType) -> float:
        return self.demand.cpu.high / size.vcpu * 100

    def mem_pct(self, size: InstanceType) -> Optional[float]:
        return self.memory.high / size.memory_gb * 100 if self.memory else None

    def page_life(self, size: InstanceType) -> Optional[float]:
        """Expected SQL Server page life expectancy on this size, in seconds."""
        if not self.is_db or self.demand.ple_per_gb is None:
            return None
        return self.demand.ple_per_gb * size.memory_gb

    def sustained_ok(self, size: InstanceType) -> bool:
        """Burstable sizes can only sustain a baseline share of their CPU."""
        if size.cpu_baseline is None:
            return True
        return self.demand.cpu_avg is not None and self.demand.cpu_avg / size.vcpu <= size.cpu_baseline

    def fits(self, size: InstanceType) -> bool:
        if self.cpu_pct(size) > self.policy.cpu_target_pct or not self.sustained_ok(size):
            return False
        if self.is_db:
            page_life = self.page_life(size)
            if page_life is None:
                return size.memory_gb >= self.held.memory_gb  # need unknown: never less memory
            return page_life >= self.policy.ple_safe_seconds
        mem = self.mem_pct(size)
        if mem is None:
            return size.memory_gb >= self.held.memory_gb  # need unknown: never less memory
        return mem <= self.policy.mem_target_pct

    def facts(self, size: InstanceType) -> dict:
        mem, page_life = self.mem_pct(size), self.page_life(size)
        return {
            "cpu_peak_pct": round(self.cpu_pct(size), 1),
            "mem_peak_pct": None if mem is None else round(mem, 1),
            "ple_seconds": None if page_life is None else round(page_life),
        }


def decide(
    resource: Resource,
    history: Sequence[Observation],
    held: InstanceType,
    day: date,
    policy: Policy,
    catalog: Catalog,
    last_change: Optional[date] = None,
) -> Decision:
    """The fused rule: the cheapest size that still fits forecast demand.

    1. Too little data: keep.
    2. The current size has a problem: move to the cheapest larger size that fits.
    3. Changed recently: keep, so a change can settle before the next one.
    4. A cheaper size fits, at most half as big: move to it.
    5. Otherwise keep.
    """
    demand = measure(history, day, policy.lookback_days, policy.horizon_days, catalog)
    if demand.days < policy.min_data_days or demand.cpu is None:
        return Decision("keep", held.name, f"Needs {policy.min_data_days} days of usage data; has {demand.days}")

    fit = _Fit.of(resource, demand, held, policy)
    evidence = _evidence(fit)
    pool = catalog.candidates(held, same_family=fit.is_db)

    problems = _problems(fit)
    if problems:
        return _grow(fit, pool, problems, evidence)
    if last_change and (day - last_change).days < policy.cooldown_days:
        return Decision("keep", held.name, "Changed recently; waiting before reducing", evidence)
    return _shrink(fit, pool, evidence)


def _evidence(fit: _Fit) -> dict:
    """What the decision is based on: data volume, days until a limit, load on the current size."""
    held, policy = fit.held, fit.policy
    runway = [fit.demand.cpu.days_until(held.vcpu * policy.cpu_limit_pct / 100)]
    if fit.memory:
        runway.append(fit.memory.days_until(held.memory_gb * policy.mem_limit_pct / 100))
    known = [days for days in runway if days is not None]
    return {
        "days_of_data": fit.demand.days,
        "days_to_limit": min(known) if known else None,
        "now": fit.facts(held),
    }


def _problems(fit: _Fit) -> List[str]:
    """Why the current size will not hold forecast demand, if it will not."""
    held, policy = fit.held, fit.policy
    problems = []
    cpu, mem, page_life = fit.cpu_pct(held), fit.mem_pct(held), fit.page_life(held)
    if cpu > policy.cpu_limit_pct:
        problems.append(f"CPU is heading for {_pct(cpu)} of this size")
    if mem is not None and mem > policy.mem_limit_pct:
        problems.append(f"memory is heading for {_pct(mem)} of this size")
    if page_life is not None and page_life < policy.ple_limit_seconds:
        problems.append(f"database memory is under pressure (page life {page_life:.0f}s)")
    if not fit.sustained_ok(held) and fit.demand.cpu_avg is not None:
        problems.append("average CPU is above what this burstable size can sustain")
    return problems


def _grow(fit: _Fit, pool: List[InstanceType], problems: List[str], evidence: dict) -> Decision:
    held = fit.held
    reason = "; ".join(problems)
    reason = reason[0].upper() + reason[1:]
    choice = next((t for t in pool if t.hourly_usd > held.hourly_usd and fit.fits(t)), None)
    if choice is None:
        return Decision("keep", held.name, f"{reason}. No larger size in the catalog fits; review by hand", evidence)
    return Decision("add", choice.name, reason, {**evidence, "after": fit.facts(choice)})


def _shrink(fit: _Fit, pool: List[InstanceType], evidence: dict) -> Decision:
    held, policy = fit.held, fit.policy
    ceiling = held.hourly_usd * (1 - policy.min_saving_pct / 100)
    cheaper = [t for t in pool if t.hourly_usd <= ceiling]

    def at_most_half_smaller(size: InstanceType) -> bool:
        return size.vcpu * 2 >= held.vcpu and size.memory_gb * 2 >= held.memory_gb

    choice = next((t for t in cheaper if at_most_half_smaller(t) and fit.fits(t)), None)
    if choice:
        after = fit.facts(choice)
        reason = f"A cheaper size still fits: peak CPU would be {_pct(after['cpu_peak_pct'])}"
        if after["mem_peak_pct"] is not None:
            reason += f" and peak memory {_pct(after['mem_peak_pct'])}"
        if after["ple_seconds"] is not None:
            reason += f" and page life about {after['ple_seconds']}s"
        return Decision("reduce", choice.name, reason, {**evidence, "after": after})
    if cheaper and fit.cpu_pct(held) < policy.cpu_target_pct / 2:
        return Decision("keep", held.name, "CPU is low, but a cheaper size would be short on memory", evidence)
    return Decision("keep", held.name, "The right size for expected demand", evidence)


def decide_cost_only(resource, history, held, day, policy, catalog, last_change=None) -> Decision:
    """Comparison rule: what a bill plus average CPU suggests. Halve when average CPU is under 25%."""
    start = day - timedelta(days=14)
    used = []
    for obs in history:
        size = catalog.get(obs.instance_type)
        if start < obs.day <= day and size and obs.cpu_avg is not None:
            used.append(obs.cpu_avg / 100 * size.vcpu)
    if len(used) < 10 or (last_change and (day - last_change).days < 14):
        return Decision("keep", held.name, "Waiting for data")
    average = sum(used) / len(used) / held.vcpu * 100
    if average >= 25:
        return Decision("keep", held.name, "Average CPU is 25% or more")
    smaller = [
        t for t in catalog.candidates(held, same_family=True)
        if t.hourly_usd < held.hourly_usd and t.vcpu * 2 >= held.vcpu and t.memory_gb * 2 >= held.memory_gb
    ]
    if not smaller:
        return Decision("keep", held.name, "Already the smallest size")
    return Decision("reduce", smaller[0].name, f"Average CPU is {_pct(average)}")


def decide_capacity_only(resource, history, held, day, policy, catalog, last_change=None) -> Decision:
    """Comparison rule: protect performance without looking at cost. Grow at 70%, never shrink."""
    demand = measure(history, day, 14, 0, catalog)
    if demand.days < 10 or demand.cpu is None:
        return Decision("keep", held.name, "Waiting for data")
    cpu = demand.cpu.recent_high / held.vcpu * 100
    use_memory = resource.role != "db" and demand.memory is not None
    mem = demand.memory.recent_high / held.memory_gb * 100 if use_memory else 0
    ple = demand.ple_per_gb * held.memory_gb if resource.role == "db" and demand.ple_per_gb is not None else None
    if cpu <= 70 and mem <= 80 and (ple is None or ple >= policy.ple_safe_seconds):
        return Decision("keep", held.name, "Within limits")
    larger = [t for t in catalog.candidates(held, same_family=True) if t.hourly_usd > held.hourly_usd]
    if not larger:
        return Decision("keep", held.name, "Already the largest size")
    return Decision("add", larger[0].name, f"Peak CPU is {_pct(cpu)}")


Rule = Callable[..., Decision]


@dataclass(frozen=True)
class DayResult:
    cost_usd: float
    measured: bool
    short: bool
    causes: List[str]


def simulate_day(
    resource: Resource, obs: Observation, held: InstanceType, policy: Policy, catalog: Catalog
) -> DayResult:
    """What this day would have cost, and whether capacity would have held, on another size.

    Cost scales with list price, which keeps the discounts and markup already in the real cost.
    """
    actual = catalog.get(obs.instance_type)
    cost = obs.cost_usd or 0.0
    if actual is None:
        return DayResult(cost, False, False, [])
    cost *= held.hourly_usd / actual.hourly_usd
    if obs.cpu_peak is None:
        return DayResult(cost, False, False, [])
    causes = []
    if obs.cpu_peak * actual.vcpu / held.vcpu > policy.cpu_limit_pct:
        causes.append("CPU")
    if resource.role == "db":
        if obs.ple_min is not None and obs.ple_min * held.memory_gb / actual.memory_gb < policy.ple_limit_seconds:
            causes.append("database memory")
    elif obs.mem_peak is not None and obs.mem_peak * actual.memory_gb / held.memory_gb > policy.mem_limit_pct:
        causes.append("memory")
    return DayResult(cost, True, bool(causes), causes)
