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
    parser.add_argument(
        "--oracle",
        action="store_true",
        help="Development diagnostic only. Fix the passage using draft scoring and skip clips without primary errors.",
    )
    args = parser.parse_args()
    reports = run_offline(args.pairs, args.datasets, args.output, oracle=args.oracle)
    if args.oracle:
        print(
            f"Oracle diagnostic only, {len(list(args.output.glob('*/oracle-skip.json')))} skipped"
        )
    print(
        f"Offline rehearsal: {len(reports)} pairs, {2 * len(reports)} reviews, no provider or sandbox calls"
    )


if __name__ == "__main__":
    main()
