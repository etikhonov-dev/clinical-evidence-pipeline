import argparse
from pathlib import Path

from .demo import Lab, build


def main():
    parser = argparse.ArgumentParser(
        description="Build a new synthetic CEA candidate from the repository root."
    )
    parser.add_argument("command", choices=["demo"])
    parser.add_argument("--out", type=Path, default=Path("runs/cea"))
    args = parser.parse_args()
    lab = Lab.model_validate_json(Path("fixtures/cea.json").read_bytes())
    build(lab, args.out)
    print(f"Validated synthetic candidate in {args.out}. No release published.")
