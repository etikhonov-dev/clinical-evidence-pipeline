import argparse
from pathlib import Path

from .publication.demo import build


def main():
    parser = argparse.ArgumentParser(
        description="Build a new synthetic CEA candidate from the repository root."
    )
    parser.add_argument("command", choices=["demo"])
    parser.add_argument("--out", type=Path, default=Path("runs/cea"))
    args = parser.parse_args()
    build(Path("fixtures/cea.json").read_bytes(), args.out)
    print(f"Validated synthetic candidate in {args.out}. No release published.")
