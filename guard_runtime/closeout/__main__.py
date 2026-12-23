"""Run the offline governance demonstration."""

import argparse
import sys

from .demo import run_demo, start_in_child


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--reject", action="store_true", help="reject the archive read")
    group.add_argument("--start-in", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.start_in:
        start_in_child(args.start_in)
    else:
        if not sys.stdout.isatty() and hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        run_demo(not args.reject)


if __name__ == "__main__":
    main()
