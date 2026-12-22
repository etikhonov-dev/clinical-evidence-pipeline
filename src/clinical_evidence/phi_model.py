"""Optional synthetic PHI comparison. No remote execution or silent truncation."""

from hashlib import file_digest
from pathlib import Path

from .privacy import Blocked, Detection, Span

REVISION = "d2c629e162c16be3a8ccc6e8e4a61405dde93cc2"
DIGESTS = {
    "config.json": "9f3c28fd88e975c51188faedb317e07e22a498a228f1cbba7d2b50094105be30",
    "tokenizer.json": "b2483683abef8e8e23353c9311589d0f3f01e707f5b72726095c137ed865c57a",
    "tokenizer_config.json": "c6df5fcf863128d7e4dd62fffaa928b8208557789cfbaae96cab3c54f46ccc7f",
    "special_tokens_map.json": "303df45a03609e4ead04bc3dc1536d0ab19b5358db685b6f3da123d05ec200e3",
    "vocab.txt": "eeaa9875b23b04b4c54ef759d03db9d1ba1554838f8fb26c5d96fa551df93d02",
    "pytorch_model.bin": "842d9f0d394c71528bb73f87748c580a9a3ea82973a18e0871fd579e3eb21c6b",
}
LABELS = {
    "AGE": "AGE",
    "DATE": "DATE",
    "EMAIL": "EMAIL",
    "HOSP": "FACILITY",
    "ID": "ID",
    "LOC": "LOCATION",
    "OTHERPHI": "PHI",
    "PATIENT": "PATIENT",
    "PATORG": "FACILITY",
    "PHONE": "PHONE",
    "STAFF": "PROVIDER",
}


def decode(tokens):
    """Keep broken chains as separate sensitive fragments, even at a type switch."""
    hits = []
    previous = 0
    chain = None
    for start, end, tag in tokens:
        if start < previous or end <= start:
            raise Blocked("invalid_model_offsets")
        previous = end
        if tag == "O":
            chain = None
            continue
        prefix, _, kind = tag.partition("-")
        if kind not in LABELS or prefix not in ("B", "I", "L", "U"):
            raise Blocked("invalid_model_tag")
        if prefix in ("I", "L") and chain == kind:
            start = hits.pop().span.start
        hits.append(
            Detection(
                category=LABELS[kind],
                span=Span(start=start, end=end),
                detector="obi-v1",
            )
        )
        chain = kind if prefix in ("B", "I") else None
    return tuple(hits)


class LocalPHI:
    def __init__(self, tokenizer, model):
        self.tokenizer = tokenizer
        self.model = model

    @classmethod
    def load(cls, path: Path):
        if not path.is_dir() or {p.name for p in path.iterdir()} != DIGESTS.keys():
            raise Blocked("unverified_model")
        for name, digest in DIGESTS.items():
            f = path / name
            if f.is_symlink() or not f.is_file():
                raise Blocked("unverified_model")
            with f.open("rb") as stream:
                if file_digest(stream, "sha256").hexdigest() != digest:
                    raise Blocked("unverified_model")
        import torch
        from transformers import AutoModelForTokenClassification, AutoTokenizer

        torch.set_num_threads(2)
        options = {"local_files_only": True, "trust_remote_code": False}
        tok = AutoTokenizer.from_pretrained(path, use_fast=True, **options)
        model = (
            AutoModelForTokenClassification.from_pretrained(
                path, weights_only=True, use_safetensors=False, **options
            )
            .cpu()
            .eval()
        )
        tags = [f"{prefix}-{k}" for prefix in "BILU" for k in LABELS]
        tags.insert(33, "O")
        if (
            not tok.is_fast
            or model.config.id2label != dict(enumerate(tags))
            or model.config.max_position_embeddings != 512
        ):
            raise Blocked("incompatible_model")
        return cls(tok, model)

    def predict(self, text):
        import torch

        if len(text) > 16384:
            raise Blocked("oversized_input")
        encoded = self.tokenizer(
            text,
            return_offsets_mapping=True,
            return_tensors="pt",
            truncation=False,
            verbose=False,
        )
        offsets = encoded.pop("offset_mapping")[0].tolist()
        if len(offsets) > 512:
            raise Blocked("oversized_input")
        with torch.inference_mode():
            logits = self.model(**encoded).logits
            if (
                logits.shape != (1, len(offsets), 45)
                or not torch.isfinite(logits).all()
            ):
                raise Blocked("invalid_logits")
            ids = logits.argmax(dim=-1)[0].tolist()
        tags = [self.model.config.id2label[i] for i in ids]
        return decode(word_predictions(encoded.word_ids(), offsets, tags))


def word_predictions(word_ids, offsets, tags):
    """The upstream i2b2 configuration sets label_all_tokens=false."""
    words = []
    previous = None
    for word, (a, b), tag in zip(word_ids, offsets, tags, strict=True):
        if word is None:
            if (a, b) != (0, 0):
                raise Blocked("invalid_model_offsets")
            previous = None
            continue
        if not 0 <= a < b or (words and a < words[-1][1]):
            raise Blocked("invalid_model_offsets")
        if word == previous:
            start, _, first = words[-1]
            words[-1] = (start, b, first)
        else:
            words.append((a, b, tag))
        previous = word
    return words
