"""Single cooperative POSIX writer. Pin CURRENT once per reader operation."""

import fcntl
import json
import os
import re
import stat
import subprocess
from collections import Counter
from contextlib import contextmanager
from datetime import UTC, date, datetime
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from ..demos.reconciliation_demo import PIN, load_inputs
from ..reconciliation.reconcile import select
from . import projection
from .demo import MAP
from .release import MAPPING_PIN, prepare, trusted
from .release_audit import check_source
from .release_validation import require, validate

FILES = {projection.DB, "bundle.json", "lineage.json", "validation.json"}
JAR = "ffbde7e60e6a949a0bc6f73461732f06f47fad96e2df13bd95094c83e5143e37"


def _id(name):
    require(
        isinstance(name, str) and re.fullmatch(r"R[1-9][0-9]{0,8}", name), "release_id"
    )
    return name


def _digest(path):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


PKG_ROOT = Path(__file__).resolve().parents[1]


def _code():
    h = sha256()
    for path in sorted([*PKG_ROOT.rglob("*.py"), *PKG_ROOT.rglob("*.sql")]):
        rel = path.relative_to(PKG_ROOT).as_posix()
        h.update(rel.encode() + b"\0" + _digest(path).encode())
    return h.hexdigest()


def _save(path, data):
    # Only clean up a file we successfully created, including partial writes.
    created = False
    try:
        with open(
            path, "x", opener=lambda name, flags: os.open(name, flags, 0o600)
        ) as stream:
            created = True
            json.dump(data, stream, sort_keys=True, indent=2)
            stream.write("\n")
    except BaseException:
        if created:
            path.unlink(missing_ok=True)
        raise


def _sync(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def locked(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root / ".writer.lock").open("a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("busy") from None
        yield


def _read(directory, pin):
    try:
        require(
            not directory.is_symlink()
            and {x.name for x in directory.iterdir()} == FILES | {"manifest.json"},
            "integrity",
        )
        require(
            all(x.is_file() and not x.is_symlink() for x in directory.iterdir()),
            "integrity",
        )
        manifest = directory / "manifest.json"
        require(_digest(manifest) == pin, "integrity")
        m = json.loads(manifest.read_bytes())
        require(
            m["release"] == directory.name
            and m["artifacts"] == {k: _digest(directory / k) for k in FILES},
            "integrity",
        )
        return m
    except (OSError, ValueError, TypeError, KeyError):
        raise ValueError("integrity") from None


def _state(root, *, writing=False):
    """Pin one pointer. Legacy pointers remain readable but cannot prove continuity."""
    try:
        path = root / "CURRENT"
        require(not path.is_symlink(), "invalid_current")
        pointer = json.loads(path.read_bytes())
        version = _id(pointer["release"])
        directory = root / "releases" / version
        _read(directory, pointer["manifest_sha256"])
        if writing or "head" in pointer or "head_sha256" in pointer:
            head = _id(pointer["head"])
            require(pointer["rollback"] is (head != version), "invalid_current")
            if head == version:
                require(
                    pointer["head_sha256"] == pointer["manifest_sha256"],
                    "invalid_current",
                )
            else:
                _read(root / "releases" / head, pointer["head_sha256"])
        return pointer
    except (OSError, ValueError, TypeError, KeyError):
        raise ValueError("invalid_current") from None


def current(root):
    """Return one immutable, verified directory. Use it for BOTH reads."""
    return root / "releases" / _state(root)["release"]


def _switch(root, version, pin, head, head_pin):
    tmp = root / (".current-" + uuid4().hex)
    try:
        _save(
            tmp,
            {
                "release": version,
                "manifest_sha256": pin,
                "head": head,
                "head_sha256": head_pin,
                "rollback": version != head,
            },
        )
        _sync(tmp)
        os.replace(tmp, root / "CURRENT")
        try:
            _sync(root)
        except OSError:
            # The rename was visible. A caller must re-read CURRENT before retrying.
            raise RuntimeError("committed_durability_unknown") from None
    finally:
        tmp.unlink(missing_ok=True)


def _hl7(local, directory):
    if local is None:
        return "not_run"
    local = local.resolve()
    jar = local / "validator_cli.jar"
    try:
        require(_digest(jar) == JAR, "hl7")
        with TemporaryDirectory(dir=directory.parent) as tmp:
            outcome = Path(tmp).resolve() / "outcome.json"
            java = os.getenv("JAVA21", "/opt/homebrew/opt/openjdk@21/bin/java")
            subprocess.run(
                [
                    java,
                    "-Xmx1g",
                    f"-Duser.home={local / 'home'}",
                    "-jar",
                    str(jar),
                    str((directory / "bundle.json").resolve()),
                    "-version",
                    "4.0.1",
                    "-tx",
                    "n/a",
                    "-no-http-access",
                    "-output",
                    str(outcome),
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=120,
            )
            result = json.loads(outcome.read_bytes())
            levels = [x["severity"] for x in result["issue"]]
            require(
                result["resourceType"] == "OperationOutcome"
                and levels
                and set(levels) <= {"warning", "information"},
                "hl7",
            )
            return {
                "version": "7.0.10",
                "terminology": "offline",
                "errors": 0,
                "warnings": levels.count("warning"),
            }
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        raise ValueError("hl7") from None


def _manifest(stage, version, previous, reference, p):
    return {
        "release": version,
        "previous": previous,
        "restricted_manifest": reference,
        "origin": "synthetic",
        "built_at": datetime.now(UTC).isoformat(),
        "code_sha256": _code(),
        "mapping_sha256": MAPPING_PIN,
        "vocabulary": MAP["snapshot"],
        "mapping_policy": MAP["policy"],
        "registry_policy": p.registry.policy,
        "date_policy": "synthetic-v1",
        "projection_policy": "publication-v1",
        "model": "rules_only",
        "extractors": sorted({s.extractor for s in p.evidence}),
        "artifacts": {k: _digest(stage / k) for k in FILES},
    }


def _checksum(details):
    return sha256(json.dumps(details, sort_keys=True).encode()).hexdigest()


def _private(path, *, directory):
    try:
        info = path.lstat()
    except OSError:
        raise ValueError("history_drift") from None
    require(
        info.st_uid == os.geteuid()
        and (
            stat.S_ISDIR(info.st_mode)
            if directory
            else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
        )
        and stat.S_IMODE(info.st_mode) == (0o700 if directory else 0o600),
        "insecure_storage",
    )


def _receipt(path):
    _private(path.parent, directory=True)
    _private(path, directory=False)
    try:
        details = json.loads(path.read_bytes())
        pin = details.pop("checksum")
        require(pin == _checksum(details), "history_drift")
        return details
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise ValueError("history_drift") from None


def _visible(rows, cutoff, crosswalk):
    # Reconciliation alone decides which originals were known. Normalize only
    # transport time, retaining issuer, subject, revision, payload and scope.
    revisions, _, _ = select(rows, cutoff, crosswalk)
    clinical = {r.model_copy(update={"received": r.available}) for r in revisions}
    deliveries = Counter(r for r in rows if r.received <= cutoff)
    return clinical, deliveries


def publish(root, version, rows, as_of, *, hl7=None):
    _id(version)
    if type(as_of) is not date:
        raise ValueError("invalid_cutoff")
    with locked(root):
        pointer = root / "CURRENT"
        require(not pointer.is_symlink(), "invalid_current")
        previous = _state(root, writing=True)["head"] if pointer.exists() else None
        releases = root / "releases"
        staging = root / "staging"
        private = root / "restricted"
        for path in (releases, staging, private):
            require(not path.is_symlink(), "invalid_root")
            path.mkdir(mode=0o700, exist_ok=True)
            if path in (staging, private):
                _private(path, directory=True)
        if previous is None:
            require(
                not any(releases.iterdir()) and not any(private.iterdir()),
                "invalid_current",
            )
        target = releases / version
        receipt = private / (version + ".json")
        require(not target.exists() and not receipt.exists(), "exists")
        data, names = trusted(rows)
        rows = data.select(names)
        if previous:
            prior = _receipt(private / (previous + ".json"))
            cutoff = date.fromisoformat(prior["as_of"])
            require(as_of >= cutoff, "stale")
            if prior["source_pin"] != PIN or prior["manifest_sha256"] != _digest(
                releases / previous / "manifest.json"
            ):
                raise ValueError("history_drift")
            old = data.select(prior["names"])
            require([r.digest for r in old] == prior["hashes"], "history_drift")
            known, receipts = _visible(old, cutoff, data.crosswalk)
            retained, received = _visible(rows, as_of, data.crosswalk)
            require(known <= retained and receipts <= received, "missing_history")
        plan = prepare(rows, as_of)
        check_source(plan, rows, as_of, data)
        reference = uuid4().hex
        with TemporaryDirectory(dir=staging) as tmp:
            stage = Path(tmp)
            projection.write(stage, plan)
            original = {
                path.name: _digest(path)
                for path in stage.iterdir()
                if path.is_file() and not path.is_symlink()
            }
            validate(stage, plan)
            checks = {
                "readback": "passed",
                "fhir": "R4 4.0.1",
                "omop": "5.4 subset",
                "privacy": "synthetic allowlist",
                "hl7": _hl7(hl7, stage),
            }
            _save(stage / "validation.json", checks)
            require(
                {x.name for x in stage.iterdir()} == FILES
                and all(x.is_file() and not x.is_symlink() for x in stage.iterdir()),
                "unexpected_artifact",
            )
            manifest = _manifest(stage, version, previous, reference, plan)
            require(
                original.keys() == FILES - {"validation.json"}
                and all(manifest["artifacts"][k] == v for k, v in original.items()),
                "changed_candidate",
            )
            _save(stage / "manifest.json", manifest)
            pin = _digest(stage / "manifest.json")
            for path in stage.iterdir():
                _sync(path)
            _sync(stage)
            details = {
                "reference": reference,
                "manifest_sha256": pin,
                "source_pin": PIN,
                "as_of": as_of.isoformat(),
                "names": names,
                "hashes": [data.documents[k].digest for k in names],
            }
            # Keep even the checksum of this small-domain private input here.
            _save(receipt, {**details, "checksum": _checksum(details)})
            try:
                _private(receipt, directory=False)
                _sync(receipt)
                _sync(private)
                stage.rename(target)
            except BaseException:
                # After finalization the receipt belongs to an immutable release.
                if not target.exists():
                    receipt.unlink(missing_ok=True)
                    _sync(private)
                raise
            _sync(releases)
            _read(target, pin)
            _switch(root, version, pin, version, pin)
        return target


def rollback(root, version):
    """Explicit stale selection, limited to a previously linked, reproducible release."""
    _id(version)
    with locked(root):
        state = _state(root, writing=True)
        cursor = state["head"]
        # A finalized orphan has no path from CURRENT.
        seen = set()
        while True:
            require(cursor not in seen, "invalid_history")
            seen.add(cursor)
            receipt = _receipt(root / "restricted" / (cursor + ".json"))
            target = root / "releases" / cursor
            pin = receipt["manifest_sha256"]
            m = _read(target, pin)
            if cursor == version:
                break
            require(m["previous"] is not None, "unknown_release")
            cursor = _id(m["previous"])
        require(
            receipt["reference"] == m["restricted_manifest"]
            and receipt["source_pin"] == PIN
            and m["code_sha256"] == _code()
            and m["mapping_sha256"] == MAPPING_PIN,
            "history_drift",
        )
        data = load_inputs()
        rows = data.select(receipt["names"])
        require([r.digest for r in rows] == receipt["hashes"], "history_drift")
        cutoff = date.fromisoformat(receipt["as_of"])
        plan = prepare(rows, cutoff)
        check_source(plan, rows, cutoff, data)
        validate(target, plan)
        _switch(root, version, pin, state["head"], state["head_sha256"])
        return target
