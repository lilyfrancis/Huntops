"""How much of the supply a machine could actually apply to.

Run this before deciding whether to build an agent. It reads every open
listing, works out how an application to it would have to be made, and
prints the distribution. No model call, no network, no writes — arithmetic
over your own table.

    python -m app.scripts.filing_survey
    python -m app.scripts.filing_survey --market Nigeria

The number that matters is the automatable share. Building an agent that
covers 8% of the queue is a month spent to save an afternoon a week. At 60%
it is the most valuable thing on the roadmap. Those are different decisions
and nothing but this distinguishes them.
"""

import argparse
import sys
from collections import Counter

from app.db.base import SessionLocal
from app.models.enums import JobStatus
from app.models.job import Job
from app.services.filing_routes import route_for


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--market", default=None, help="Only listings for one market.")
    parser.add_argument("--limit", type=int, default=0, help="Sample N rows instead of all.")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        query = db.query(Job).filter(Job.status == JobStatus.active)
        if args.market:
            query = query.filter(Job.market == args.market)
        if args.limit:
            query = query.limit(args.limit)

        counts: Counter[str] = Counter()
        why: dict[str, str] = {}
        automatable = 0
        total = 0
        examples: dict[str, str] = {}

        for job in query.yield_per(500):
            total += 1
            route = route_for(source_url=job.source_url, description=job.description)
            counts[route.channel] += 1
            why.setdefault(route.channel, route.why)
            if route.automatable:
                automatable += 1
            if route.channel not in examples and job.source_url:
                examples[route.channel] = job.source_url

        if not total:
            print("No open listings to survey.")
            return 0

        scope = f" in {args.market}" if args.market else ""
        print(f"\n{total:,} open listing(s){scope}\n")
        print(f"{'route':<16}{'count':>8}{'share':>8}  how")
        print("-" * 78)
        for channel, n in counts.most_common():
            print(f"{channel:<16}{n:>8,}{n / total:>7.0%}  {why[channel]}")

        print("-" * 78)
        print(f"\nA machine could apply to {automatable:,} of {total:,} ({automatable / total:.0%}).\n")

        if automatable / total < 0.2:
            print(
                "Under a fifth. An agent would leave most of the queue to a person\n"
                "anyway, so the queue has to work well regardless — which is the\n"
                "cheaper thing to build and the one that pays off either way."
            )
        elif automatable / total < 0.5:
            print(
                "Worth building for the email share first: composing and sending a\n"
                "message is a day's work against a form-filler's months, and it\n"
                "breaks when nobody's terms are involved."
            )
        else:
            print(
                "Most of the supply. This is the most valuable thing available —\n"
                "start with email, which is both the largest and the safest slice."
            )

        if examples:
            print("\nOne example of each, to check the classification by eye:")
            for channel, url in examples.items():
                print(f"  {channel:<16}{url[:70]}")
        print()
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
