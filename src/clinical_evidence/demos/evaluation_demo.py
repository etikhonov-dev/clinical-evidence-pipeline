"""Run frozen evaluation from a checkout. Default to synthetic inputs only."""

import argparse
import json
from pathlib import Path

from ..evaluation import evaluation as ev
from ..evaluation.evaluation_suites import run
from ..extraction.inference import LocalClinicalNER
from ..privacy.phi_model import LocalPHI


def load_model(path, config):
    return LocalClinicalNER.load(
        path, threads=config["ner"]["threads"], batch_size=config["ner"]["batch_size"]
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    public = commands.add_parser("synthetic")
    public.add_argument("--out", type=Path, required=True)
    public.add_argument("--ner", type=Path)
    public.add_argument("--phi", type=Path)
    public.add_argument("--clinical-only", action="store_true")
    commands.add_parser("dev", help="Private development report only")
    commands.add_parser(
        "lock", help="Bind the primary inputs and environment without OCR"
    )
    primary = commands.add_parser(
        "holdout", help="One primary run under the private lock"
    )
    primary.add_argument("--confirm-primary", action="store_true", required=True)
    args = parser.parse_args(argv)
    try:
        config = ev.contract(ev.ROOT)
        if args.action != "synthetic":
            from ..evaluation import evaluation_pathology as private

            model = load_model(ev.ROOT / ".local/ner", config)
            if args.action == "lock":
                private.lock(ev.ROOT)
                print("Private run lock created. No OCR performed.")
            else:
                folder = private.run(ev.ROOT, model, primary=args.action == "holdout")
                print(f"Private results saved in {folder.name}.")
            return
        if args.clinical_only and args.phi:
            parser.error("--phi requires the privacy suite")
        model = load_model(args.ner, config) if args.ner else None
        phi = LocalPHI.load(args.phi) if args.phi else None
        args.out.mkdir(mode=0o700, parents=True)
        results = run(args.out, model, phi, full=not args.clinical_only)
        print(json.dumps(results, indent=2))
        if not results["passed"]:
            raise SystemExit(1)
    except Exception as exc:  # noqa: BLE001 - prevent private exception details reaching the console
        raise SystemExit(
            f"Evaluation stopped ({type(exc).__name__}). Check inputs, tools and output location."
        ) from None


if __name__ == "__main__":
    main()
