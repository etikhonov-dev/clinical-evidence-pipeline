"""Offline inference for the pinned d4data checkpoint. Optional imports only on load."""

from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import file_digest
from itertools import batched
from pathlib import Path

from .ner import ModelProposal, Rejection, TokenPrediction, decode
from .normalization import POLICY

REVISION = "015a4050c9ac99722e61c547aa9b4282bcbedc7f"
DIGESTS = {
    "config.json": "8441374a5e33099b00da344bd19eb6ed67e697bd54c0720d0e97e714981e20ed",
    "model.safetensors": "d744b846a71ce6ccdb49d7bfe5097eadc41e766ffd28481e1636ed796e820165",
    "special_tokens_map.json": "b6d346be366a7d1d48332dbc9fdf3bf8960b5d879522b7799ddba59e76237ee3",
    "tokenizer.json": "435667fab0c06c165b1283ecb422497c37124f2d6a35b2ac73dc876332fc9518",
    "tokenizer_config.json": "7070b097c5c26dd42e3810db48bf58a9ed1785440cf3b9cf5cded238b7e6382e",
    "vocab.txt": "07eced375cec144d27c900241f3e339478dec958f92fddbc551f295c992038a3",
}
CONTENT = 510
OVERLAP = 64


def verify_labels(labels: dict[int, str]):
    begin_only = {
        "Sex",
        "Non[biological](Detailed_description",
        "Personal_[back](Biological_structure",
    }
    expected = (
        ["O"]
        + ["B-" + k for k in sorted(POLICY)]
        + ["I-" + k for k in sorted(POLICY.keys() - begin_only)]
    )
    if labels != dict(enumerate(expected)):
        raise ValueError("unexpected label inventory or order")


@dataclass(frozen=True, slots=True)
class Prediction:
    """Restricted trace. Windows retain all token scores including overlapping votes."""

    windows: tuple[tuple[TokenPrediction, ...], ...]
    proposals: tuple[ModelProposal, ...]
    rejected: tuple[Rejection, ...]
    clipped: tuple[ModelProposal, ...]


def _combine(text, windows):
    # Decode windows separately. Never manufacture an entity by joining two votes.
    best = {}
    rejected = []
    clipped = []
    for i, window in enumerate(windows):
        decoded = decode(text, window)
        rejected.extend(decoded.rejected)
        if not decoded.proposals:
            continue
        first = next(t.start for t in window if t.end)
        last = next(t.end for t in reversed(window) if t.end)
        for p in decoded.proposals:
            left = p.span.start - first if i else len(text)
            right = last - p.span.end if i + 1 < len(windows) else len(text)
            margin = min(left, right)
            if margin <= 0:
                clipped.append(p)
                continue
            key = (p.span.start, p.span.end, p.label)
            if key not in best or margin > best[key][0]:
                best[key] = (margin, p)
    proposals = tuple(best[k][1] for k in sorted(best))
    return Prediction(tuple(windows), proposals, tuple(rejected), tuple(clipped))


def _windows(tokenize, texts):
    for index, text in enumerate(texts):
        encoded = tokenize(
            text,
            add_special_tokens=False,
            return_offsets_mapping=True,
            truncation=False,
            verbose=False,
        )
        ids, offsets = encoded["input_ids"], encoded["offset_mapping"]
        if len(ids) != len(offsets):
            raise ValueError("token and offset count mismatch")
        for start in range(0, len(ids), CONTENT - OVERLAP):
            stop = start + CONTENT
            yield index, ids[start:stop], offsets[start:stop]
            if stop >= len(ids):
                break


def _positive(value):
    if type(value) is not int or value < 1:
        raise ValueError("expected a positive integer")
    return value


class LocalClinicalNER:
    def __init__(self, tokenize, classify, *, batch_size: int):
        self.tokenize = tokenize
        self.classify = classify
        self.batch_size = _positive(batch_size)

    @classmethod
    def load(cls, path: Path, *, threads: int = 2, batch_size: int = 4):
        """Load once per worker. The CPU thread setting is process-wide."""
        _positive(threads)
        _positive(batch_size)
        if any(
            f.is_symlink() or f.name not in DIGESTS or not f.is_file()
            for f in path.iterdir()
        ):
            raise ValueError("unexpected file in pinned checkpoint directory")
        for name, digest in DIGESTS.items():
            with (path / name).open("rb") as f:
                if file_digest(f, "sha256").hexdigest() != digest:
                    raise ValueError("unexpected checkpoint digest for " + name)

        import torch
        from transformers import AutoModelForTokenClassification, AutoTokenizer

        torch.set_num_threads(threads)
        tok = AutoTokenizer.from_pretrained(
            path, local_files_only=True, use_fast=True, trust_remote_code=False
        )
        model = (
            AutoModelForTokenClassification.from_pretrained(
                path,
                local_files_only=True,
                trust_remote_code=False,
                use_safetensors=True,
            )
            .cpu()
            .eval()
        )
        labels = model.config.id2label
        verify_labels(labels)
        if not tok.is_fast or model.config.max_position_embeddings != CONTENT + 2:
            raise ValueError("incompatible tokenizer or window size")

        @torch.inference_mode()
        def classify(rows):
            # This checkpoint uses exactly CLS + content + SEP and right padding.
            width = max(map(len, rows)) + 2
            ids = torch.full((len(rows), width), tok.pad_token_id, dtype=torch.long)
            mask = torch.zeros_like(ids)
            for i, row in enumerate(rows):
                n = len(row) + 2
                ids[i, :n] = torch.tensor([tok.cls_token_id, *row, tok.sep_token_id])
                mask[i, :n] = 1
            logits = model(input_ids=ids, attention_mask=mask).logits
            if (
                logits.shape != (*ids.shape, len(labels))
                or not torch.isfinite(logits).all()
            ):
                raise ValueError("invalid token classifier output")
            scores, indices = logits.softmax(-1).max(-1)
            return [
                [
                    (labels[k], v)
                    for k, v in zip(
                        keys[1 : len(row) + 1], values[1 : len(row) + 1], strict=True
                    )
                ]
                for row, keys, values in zip(
                    rows, indices.tolist(), scores.tolist(), strict=True
                )
            ]

        return cls(tok, classify, batch_size=batch_size)

    def predict(self, text: str) -> Prediction:
        return self.predict_batch([text])[0]

    def predict_batch(self, texts: Sequence[str]) -> tuple[Prediction, ...]:
        """Pass a bounded group of documents. Only batch_size windows run at once."""
        if isinstance(texts, str):
            raise TypeError("use predict for one document")
        texts = tuple(texts)
        windows = [[] for _ in texts]
        for batch in batched(_windows(self.tokenize, texts), self.batch_size):
            outputs = self.classify([row for _, row, _ in batch])
            for (index, _, offsets), votes in zip(batch, outputs, strict=True):
                windows[index].append(
                    tuple(
                        TokenPrediction(start=a, end=b, label=label, score=score)
                        for (a, b), (label, score) in zip(offsets, votes, strict=True)
                    )
                )
        return tuple(_combine(text, w) for text, w in zip(texts, windows, strict=True))
