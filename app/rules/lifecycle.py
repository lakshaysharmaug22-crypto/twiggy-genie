"""Order-status simulator.

Status is worked out from the time an order was placed, not pushed forward by a background worker.
Serverless hosts have no always-on worker, and this way every server instance gives the same answer
and an order can never move backwards or skip a stage.
"""

from datetime import datetime, timedelta

STAGES = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
CANCELLABLE = {"PLACED", "ACCEPTED", "PREPARING"}  # until the rider has the food

SPEED = 6  # simulated time runs six times faster, so a 36-minute delivery takes 6 real minutes


def stage_starts(prep_minutes: int, travel_minutes: int) -> dict[str, float]:
    """Simulated minutes after placing at which each stage begins."""
    return {
        "PLACED": 0,
        "ACCEPTED": 1,
        "PREPARING": 2,
        "OUT_FOR_DELIVERY": max(prep_minutes, 3),
        "DELIVERED": max(prep_minutes, 3) + max(travel_minutes, 1),
    }


def simulated_minutes(placed_at: datetime, now: datetime, skipped_seconds: int = 0) -> float:
    return (now - placed_at + timedelta(seconds=skipped_seconds)).total_seconds() * SPEED / 60


def status_at(prep_minutes: int, travel_minutes: int, minutes: float) -> str:
    starts = stage_starts(prep_minutes, travel_minutes)
    return [stage for stage in STAGES if minutes >= starts[stage]][-1]


def seconds_to_next_stage(prep_minutes: int, travel_minutes: int, minutes: float) -> int | None:
    """Real seconds until the next stage, or None once delivered."""
    for start in stage_starts(prep_minutes, travel_minutes).values():
        if start > minutes:
            return int((start - minutes) * 60 / SPEED) + 1
    return None
