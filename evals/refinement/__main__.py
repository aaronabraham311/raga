import argparse
from pathlib import Path

from evals.refinement.runner import run_offline


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Rehearse paired draft review offline with fixed KEEP responses and a simulated measurement."
    )
    parser.add_argument("pairs", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "datasets",
        nargs="+",
        type=Path,
        help="Development directories containing manifest.json",
    )
    args = parser.parse_args()
    reports = run_offline(args.pairs, args.datasets, args.output)
    print(
        f"Offline rehearsal: {len(reports)} pairs, {2 * len(reports)} reviews, no provider or sandbox calls"
    )


if __name__ == "__main__":
    main()
