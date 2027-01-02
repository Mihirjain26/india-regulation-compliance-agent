"""Generate synthetic unseen evaluation draft candidates using DeepEval Synthesizer + Groq.

Why an isolated venv is used:
- `deepeval>=4.0` requires `click>=8.0.0,<8.4.0`, while `regagent[ingest]` (`huggingface-hub>=2.6.0`)
  requires `click>=8.4.2`. Running this script inside an isolated venv (`deepeval==4.3.7`) avoids
  downgrading `deepeval` to `0.21.28` or disturbing `pyproject.toml` / `uv.lock`.

Safety & honesty invariants:
- Always calls `Synthesizer.generate_goldens_from_docs(..., _send_data=False)` (zero Confident AI upload).
- Uses Groq (`GROQ_API_KEY`) across three separate free-tier models (`openai/gpt-oss-120b` generator,
  `openai/gpt-oss-20b` filtration critic, `qwen/qwen3.8-27b` context critic) so generation stays
  independent from Gemini.
- Uses a deterministic local hashed TF-IDF embedder (`LocalHashEmbedder`) — zero OpenAI/Gemini calls.
- Strips ASP.NET `__VIEWSTATE` / nav chrome from `eval_sources/*.html` into clean temporary `.txt` files.
- Writes ONLY draft outputs (`eval/v2/deepeval_raw_draft.json` and
  `eval/v2/unseen_synthetic_draft.jsonl`). Never overwrites or freezes `eval/v2/unseen.jsonl` or
  `eval/v2/UNSEEN_SHA256.txt`.
- Flags low-overlap matches against `data/interim/chunks.parquet` (`v2026.08` snapshot) because some
  `eval_sources/*.html` files were fetched later and may include post-`2026-08-26` amendments.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
from bs4 import BeautifulSoup
from deepeval.models import DeepEvalBaseEmbeddingModel, DeepEvalBaseLLM
from deepeval.synthesizer import Synthesizer
from deepeval.synthesizer.config import (
    ContextConstructionConfig,
    EvolutionConfig,
    FiltrationConfig,
    StylingConfig,
)
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[1]
EVAL_SOURCES_DIR = REPO_ROOT / "eval_sources"
CHUNKS_PATH = REPO_ROOT / "data" / "interim" / "chunks.parquet"
DEV_GOLDEN_PATH = REPO_ROOT / "eval" / "golden" / "golden_v1.jsonl"
REGRESSION_PATH = REPO_ROOT / "eval" / "v2" / "regression.jsonl"
DEFAULT_RAW_OUT = REPO_ROOT / "eval" / "v2" / "deepeval_raw_draft.json"
DEFAULT_DRAFT_OUT = REPO_ROOT / "eval" / "v2" / "unseen_synthetic_draft.jsonl"
GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"

REPRESENTATIVE_SOURCES: tuple[str, ...] = (
    "13141_REG_RBI_169md.html",
    "13109_REG_RBI_200md.html",
    "13090_REG_RBI_218md.html",
    "13064_REG_RBI_243md.html",
    "13040_REG_RBI_266mdb4bd80de4b394a50808e81acc3a2358e.html",
    "13014_REG_RBI_291mde108e59ac43d4c13b2d06598b296c877.html",
    "12988_REG_RBI_316mdc827ac45bd1248dfb272637379d4128c.html",
    "12969_REG_RBI_335mdb36143cac69041858f40094b961ad8d1.html",
    "12943_REG_RBI_361md1e2f8ea063454ad5afa1d02a1ba5aca7.html",
    "12927_REG_RBI_377mdc2c0b12bf5fa4716b1186cbafbaee6dc.html",
    "13233_REG_RBI_nt157bd14cba3310840b382fed88371e675ca.html",
    "13239_REG_RBI_nt163838c872ef1554d30a341f7773a621e15.html",
    "9848_REG_RBI_42am69d4f812cc124178937dfd5cfd37fe7e.html",
    "9914_REG_RBI_108kyf7989c864e6f41f1be1b5326c9ba5212.html",
    "8982_REG_RBI_27ubdm240614.html",
    "8766_REG_RBI_up50060314ra.html",
    "10808_REG_RBI_bank3e531d5f98a343768c4e3396654fffb5.html",
    "12213_REG_RBI_not144ed8cd10e7a134b159c395d06b02d8db0.html",
    "dpdp_act_2023.pdf",
    "dpdp_rules_2025.pdf",
)

SOURCE_TO_ACT_ID: dict[str, str] = {
    "dpdp_act_2023.pdf": "IND_central_22037",
    "dpdp_rules_2025.pdf": "IN_MEITY_DPDP_RULES_2025",
}

_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "that", "this", "with", "from", "shall", "have", "has",
        "are", "was", "were", "been", "being", "under", "into", "such", "their",
        "there", "which", "where", "when", "what", "who", "may", "must", "can",
        "not", "all", "any", "per", "its", "than", "then", "also", "other", "more",
    }
)


def _act_id_from_source_name(name: str) -> str:
    if name in SOURCE_TO_ACT_ID:
        return SOURCE_TO_ACT_ID[name]
    stem = Path(name).stem
    m = re.match(r"^\d+_(REG_RBI_.+)$", stem)
    return m.group(1) if m else stem


def _tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall((text or "").lower()) if t not in _STOPWORDS]


class LocalHashEmbedder(DeepEvalBaseEmbeddingModel):
    """Offline deterministic 512d signed word+bigram embedder for DeepEval context grouping."""

    def __init__(self, dim: int = 512) -> None:
        self._dim = dim

    def load_model(self) -> LocalHashEmbedder:
        return self

    def get_model_name(self) -> str:
        return f"local-hash-tfidf-{self._dim}d"

    def _embed_one(self, text: str) -> list[float]:
        toks = _tokenize(text)
        feats = list(toks) + [f"{toks[i]}_{toks[i + 1]}" for i in range(len(toks) - 1)]
        vec = np.zeros(self._dim, dtype=np.float32)
        for feat, count in Counter(feats).items():
            h = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(h[:4], "little") % self._dim
            sign = 1.0 if (h[4] & 1) == 0 else -1.0
            vec[idx] += sign * (1.0 + math.log1p(count))
        norm = float(np.linalg.norm(vec))
        if norm > 0.0:
            vec /= norm
        return vec.tolist()

    def embed_text(self, text: str) -> list[float]:
        return self._embed_one(text)

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]

    async def a_embed_text(self, text: str) -> list[float]:
        return self.embed_text(text)

    async def a_embed_texts(self, texts: list[str]) -> list[list[float]]:
        return self.embed_texts(texts)


class GroqDeepEvalLLM(DeepEvalBaseLLM):
    """DeepEvalBaseLLM wrapper over Groq's OpenAI-compatible endpoint with TPM pacing."""

    def __init__(
        self,
        api_key: str,
        *,
        model: str = "openai/gpt-oss-120b",
        fallback_models: tuple[str, ...] = (),
        min_interval_seconds: float = 3.5,
        max_tokens: int = 2048,
        timeout_seconds: float = 60.0,
    ) -> None:
        if not api_key:
            raise ValueError("GROQ_API_KEY is required.")
        self._api_key = api_key
        self._model = model
        self._fallback_models = tuple(m for m in fallback_models if m != model)
        self._min_interval = min_interval_seconds
        self._max_tokens = max_tokens
        self._timeout = timeout_seconds
        self._lock = threading.Lock()
        self._last_call_at = 0.0
        self.calls_by_model: Counter[str] = Counter()
        self._exhausted_models: set[str] = set()

    def load_model(self) -> str:
        return self._model

    def get_model_name(self) -> str:
        return f"groq:{self._model}"

    def _pace(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self._min_interval - (now - self._last_call_at)
            if wait > 0:
                time.sleep(wait)
            self._last_call_at = time.monotonic()

    def _pick_model(self) -> str:
        for cand in (self._model, *self._fallback_models):
            if cand not in self._exhausted_models:
                return cand
        raise RuntimeError(f"All configured Groq models exhausted quota: {(self._model, *self._fallback_models)}")

    def _call(self, prompt: str, schema: type[Any] | None = None) -> Any:
        eff_prompt = prompt
        use_json = schema is not None
        if schema is not None:
            schema_json = json.dumps(schema.model_json_schema(), ensure_ascii=False)
            eff_prompt = (
                f"{prompt}\n\n"
                "Respond ONLY with valid JSON matching this exact JSON Schema:\n"
                f"{schema_json}"
            )

        last_err: Exception | None = None
        for attempt in range(5):
            model = self._pick_model()
            self._pace()
            payload: dict[str, Any] = {
                "model": model,
                "temperature": 0.2 if schema is None else 0.0,
                "max_tokens": self._max_tokens,
                "messages": [{"role": "user", "content": eff_prompt}],
            }
            if use_json:
                payload["response_format"] = {"type": "json_object"}
            try:
                resp = httpx.post(
                    GROQ_CHAT_URL,
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    json=payload,
                    timeout=self._timeout,
                )
            except httpx.HTTPError as exc:
                last_err = exc
                time.sleep(4.0 * (attempt + 1))
                continue

            if resp.status_code == 429:
                body_low = resp.text.lower()
                if "per day" in body_low or "rpd" in body_low or "requests per day" in body_low:
                    print(f"[groq] {model} hit daily quota; marking exhausted.", flush=True)
                    self._exhausted_models.add(model)
                    continue
                retry_hdr = resp.headers.get("retry-after") or resp.headers.get("x-ratelimit-reset-tokens") or "12"
                wait_s = 12.0
                m_num = re.search(r"([0-9]+(?:\.[0-9]+)?)", retry_hdr)
                if m_num:
                    wait_s = min(65.0, max(5.0, float(m_num.group(1)) + 2.0))
                print(f"[groq] {model} 429 TPM; sleeping {wait_s:.1f}s (attempt {attempt + 1})", flush=True)
                time.sleep(wait_s)
                last_err = RuntimeError(f"Groq 429: {resp.text[:200]}")
                continue

            if resp.status_code >= 500:
                last_err = RuntimeError(f"Groq {resp.status_code}: {resp.text[:200]}")
                time.sleep(4.0 * (attempt + 1))
                continue

            if resp.status_code == 400 and use_json:
                # Groq occasionally rejects json_object when strict schema wording trips grammar.
                use_json = False
                last_err = RuntimeError(f"Groq 400 json_object: {resp.text[:200]}")
                continue

            resp.raise_for_status()
            data = resp.json()
            self.calls_by_model[model] += 1
            content = str(data["choices"][0]["message"].get("content") or "").strip()
            if schema is None:
                return content
            return _parse_schema(content, schema)

        raise RuntimeError(f"Groq call failed after retries: {last_err}")

    def generate(self, prompt: str, schema: type[Any] | None = None) -> Any:
        return self._call(prompt, schema=schema)

    async def a_generate(self, prompt: str, schema: type[Any] | None = None) -> Any:
        return self._call(prompt, schema=schema)


def _parse_schema(text: str, schema: type[Any]) -> Any:
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)\s*```", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        return schema.model_validate_json(cleaned)
    except Exception:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            return schema.model_validate_json(cleaned[start : end + 1])
        raise


def _extract_clean_html_text(html_path: Path) -> str:
    raw = html_path.read_text(encoding="utf-8", errors="replace")
    soup = BeautifulSoup(raw, "html.parser")
    root = soup.find("td", class_="tablecontent2") or soup.find("table", class_="tablebg") or soup.body or soup
    for tag in root(["script", "style", "input", "noscript"]):
        tag.decompose()
    lines = [ln.strip() for ln in root.get_text("\n").splitlines() if ln.strip()]
    return "\n".join(lines)


def _prepare_clean_docs(source_names: list[str], tmp_dir: Path) -> tuple[list[str], dict[str, str]]:
    """Return `(doc_paths, temp_path_stem -> original_filename)`."""
    paths: list[str] = []
    origin_map: dict[str, str] = {}
    for name in source_names:
        src = EVAL_SOURCES_DIR / name
        if not src.exists():
            print(f"[warn] Missing source file: {src}", flush=True)
            continue
        if src.suffix.lower() == ".html":
            text = _extract_clean_html_text(src)
            if len(text) < 200:
                print(f"[warn] Skipping tiny HTML extraction ({len(text)} chars): {name}", flush=True)
                continue
            dst = tmp_dir / f"{src.stem}.txt"
            dst.write_text(text, encoding="utf-8")
            paths.append(str(dst))
            origin_map[dst.name] = name
        else:
            paths.append(str(src))
            origin_map[src.name] = name
    return paths, origin_map


def _norm_q(text: str) -> str:
    return " ".join((text or "").lower().split())


def _load_existing_queries() -> set[str]:
    existing: set[str] = set()
    for p in (DEV_GOLDEN_PATH, REGRESSION_PATH):
        if not p.exists():
            continue
        for line in p.read_text(encoding="utf-8").split("\n"):
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("query"):
                existing.add(_norm_q(str(row["query"])))
    return existing


def _best_chunk_match(
    df_act: pd.DataFrame,
    context_text: str,
    query_text: str,
) -> tuple[dict[str, Any] | None, float]:
    if df_act.empty:
        return None, 0.0
    target_toks = set(_tokenize(context_text)) | set(_tokenize(query_text))
    if not target_toks:
        return None, 0.0
    best_row: dict[str, Any] | None = None
    best_score = -1.0
    for row in df_act.itertuples(index=False):
        c_toks = set(_tokenize(f"{row.section_path} {row.body}"))
        if not c_toks:
            continue
        inter = len(target_toks & c_toks)
        if inter == 0:
            continue
        # Recall of chunk tokens inside DeepEval context + precision weighting.
        score = inter / max(1, min(len(target_toks), len(c_toks)))
        if score > best_score:
            best_score = score
            best_row = {
                "chunk_id": str(row.chunk_id),
                "act_id": str(row.act_id),
                "section_path": str(row.section_path),
                "family": str(row.family),
                "entity_type": list(row.entity_type) if hasattr(row.entity_type, "__iter__") and not isinstance(row.entity_type, str) else [str(row.entity_type)],
                "edition_date": str(row.edition_date or ""),
            }
    return best_row, max(0.0, round(best_score, 4))


def _infer_draft_metadata(match: dict[str, Any], query_text: str, expected_output: str) -> tuple[str, str | None, str | None, list[str]]:
    family = match["family"]
    ents = [e for e in match["entity_type"] if e != "all_regulated_entities"]
    entity = ents[0] if len(ents) == 1 else None
    q_low = query_text.lower()
    flags: list[str] = []
    qtype = "direct_lookup"
    as_of: str | None = "2026-08-26"

    if family in ("direction_2025", "amendment"):
        qtype = "direct_lookup"
    elif family == "edition":
        qtype = "stale_status"
        flags = ["stale_source", "superseded"]
    elif family == "interim_circular":
        qtype = "gap_2016_2025"
        flags = ["corpus_gap"]
        as_of = match["edition_date"][:10] if match["edition_date"] else "2021-12-30"
    elif family == "statute":
        qtype = "as_of_temporal"
        entity = "all_regulated_entities"
        flags = ["not_yet_effective"]

    if qtype == "direct_lookup" and re.search(
        r"\b(?:rbi/\d{4}-\d{2}/\d+|paragraph\s+\d+|section\s+\d+|rule\s+\d+|s\.o\.\s*\d+)\b",
        q_low,
    ):
        qtype = "exact_identifier"
    del expected_output
    return qtype, entity, as_of, flags


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate synthetic unseen draft goldens with DeepEval + Groq.")
    parser.add_argument("--limit-docs", type=int, default=20, help="Number of representative docs from eval_sources/.")
    parser.add_argument("--contexts-per-doc", type=int, default=1)
    parser.add_argument("--goldens-per-context", type=int, default=2)
    parser.add_argument("--num-evolutions", type=int, default=0)
    parser.add_argument("--chunk-size", type=int, default=1024)
    parser.add_argument("--model", default="openai/gpt-oss-120b")
    parser.add_argument("--filtration-model", default="openai/gpt-oss-20b")
    parser.add_argument("--context-critic-model", default="qwen/qwen3.8-27b")
    parser.add_argument("--raw-out", type=Path, default=DEFAULT_RAW_OUT)
    parser.add_argument("--draft-out", type=Path, default=DEFAULT_DRAFT_OUT)
    args = parser.parse_args()

    load_dotenv(REPO_ROOT / ".env")
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    if not groq_key:
        raise RuntimeError("GROQ_API_KEY missing from .env")

    selected_sources = list(REPRESENTATIVE_SOURCES[: max(1, args.limit_docs)])
    gen_llm = GroqDeepEvalLLM(
        groq_key,
        model=args.model,
        fallback_models=("qwen/qwen3.8-27b", "openai/gpt-oss-20b"),
        min_interval_seconds=6.5,
        max_tokens=2048,
    )
    filt_llm = GroqDeepEvalLLM(
        groq_key,
        model=args.filtration_model,
        fallback_models=("qwen/qwen3.8-27b", "openai/gpt-oss-120b"),
        min_interval_seconds=4.5,
        max_tokens=1024,
    )
    ctx_llm = GroqDeepEvalLLM(
        groq_key,
        model=args.context_critic_model,
        fallback_models=("openai/gpt-oss-20b", "openai/gpt-oss-120b"),
        min_interval_seconds=4.5,
        max_tokens=1024,
    )
    embedder = LocalHashEmbedder(dim=512)

    styling = StylingConfig(
        scenario="Indian bank, NBFC, cooperative bank, ARC, or compliance analyst checking RBI KYC/AML and DPDP Act/Rules duties.",
        task="Ask a specific, answerable regulatory compliance question grounded strictly in the provided provision.",
        input_format="Natural language compliance question mentioning the relevant entity category or rule identifier without copying headings verbatim.",
        expected_output_format="Concise factual summary citing the key thresholds, timelines, or conditions present in the context.",
    )
    synthesizer = Synthesizer(
        model=gen_llm,
        async_mode=False,
        filtration_config=FiltrationConfig(
            critic_model=filt_llm,
            synthetic_input_quality_threshold=0.5,
            max_quality_retries=1,
        ),
        evolution_config=EvolutionConfig(num_evolutions=max(0, args.num_evolutions)),
        styling_config=styling,
    )

    with tempfile.TemporaryDirectory(prefix="regagent_deepeval_") as td:
        doc_paths, origin_map = _prepare_clean_docs(selected_sources, Path(td))
        print(f"Synthesizing from {len(doc_paths)} cleaned documents (_send_data=False)...", flush=True)
        goldens = synthesizer.generate_goldens_from_docs(
            document_paths=doc_paths,
            include_expected_output=True,
            max_goldens_per_context=max(1, args.goldens_per_context),
            context_construction_config=ContextConstructionConfig(
                embedder=embedder,
                critic_model=ctx_llm,
                max_contexts_per_document=max(1, args.contexts_per_doc),
                min_contexts_per_document=1,
                max_context_length=2,
                min_context_length=1,
                chunk_size=args.chunk_size,
                chunk_overlap=100,
                context_quality_threshold=0.4,
                context_similarity_threshold=0.0,
                max_retries=1,
                allow_cross_file_contexts=False,
            ),
            _send_data=False,
        )

    raw_records: list[dict[str, Any]] = []
    for g in goldens:
        src_name = Path(g.source_file).name if g.source_file else ""
        orig_name = origin_map.get(src_name, src_name)
        raw_records.append(
            {
                "input": g.input,
                "expected_output": g.expected_output,
                "context": list(g.context or []),
                "source_file": orig_name,
                "act_id": _act_id_from_source_name(orig_name),
            }
        )

    args.raw_out.parent.mkdir(parents=True, exist_ok=True)
    args.raw_out.write_text(
        json.dumps(
            {
                "generator": "deepeval.synthesizer.Synthesizer (4.3.7)",
                "models": {
                    "generator": args.model,
                    "filtration_critic": args.filtration_model,
                    "context_critic": args.context_critic_model,
                },
                "embedder": embedder.get_model_name(),
                "calls_by_model": {
                    "gen": dict(gen_llm.calls_by_model),
                    "filt": dict(filt_llm.calls_by_model),
                    "ctx": dict(ctx_llm.calls_by_model),
                },
                "n_goldens": len(raw_records),
                "sent_to_confident_ai": False,
                "goldens": raw_records,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # Map raw goldens to GoldenQuery draft JSONL verified against chunks.parquet.
    cdf = pd.read_parquet(
        CHUNKS_PATH,
        columns=["chunk_id", "act_id", "family", "entity_type", "section_path", "body", "edition_date"],
    )
    existing_qs = _load_existing_queries()
    draft_rows: list[dict[str, Any]] = []
    skipped_dup = 0
    unmatched = 0
    for rec in raw_records:
        q_text = str(rec.get("input") or "").strip()
        if not q_text or _norm_q(q_text) in existing_qs:
            skipped_dup += 1
            continue
        existing_qs.add(_norm_q(q_text))
        act_id = str(rec["act_id"])
        df_act = cdf[cdf["act_id"] == act_id]
        ctx_joined = "\n".join(str(c) for c in (rec.get("context") or []))
        match, overlap = _best_chunk_match(df_act, ctx_joined, q_text)
        if match is None:
            unmatched += 1
            continue
        qtype, entity, as_of, flags = _infer_draft_metadata(match, q_text, str(rec.get("expected_output") or ""))
        warn_tag = " [CHECK_POST_SNAPSHOT_DRIFT]" if overlap < 0.45 else ""
        draft_rows.append(
            {
                "id": f"syn_{len(draft_rows) + 1:02d}",
                "query": q_text,
                "type": qtype,
                "as_of": as_of,
                "entity": entity,
                "score_level": "section",
                "gold": [
                    {
                        "act_id": match["act_id"],
                        "section_path": match["section_path"],
                        "chunk_id": match["chunk_id"],
                    }
                ],
                "equivalents": [],
                "gold_acts": [match["act_id"]],
                "gold_mode": "any_of",
                "answer_facts": [str(rec.get("expected_output") or "").strip()[:240]] if rec.get("expected_output") else [],
                "must_contain": [],
                "expected": "answer",
                "expected_flags": flags,
                "notes": (
                    f"[SYNTHETIC DRAFT - HUMAN REVIEW REQUIRED]{warn_tag} "
                    f"source={rec['source_file']} corpus_overlap={overlap}"
                ),
                "split": "heldout",
            }
        )

    args.draft_out.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in draft_rows) + ("\n" if draft_rows else ""),
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "raw_out": str(args.raw_out),
                "draft_out": str(args.draft_out),
                "n_raw": len(raw_records),
                "n_draft": len(draft_rows),
                "skipped_dup": skipped_dup,
                "unmatched": unmatched,
                "low_overlap_warnings": sum(1 for r in draft_rows if "CHECK_POST_SNAPSHOT_DRIFT" in r["notes"]),
                "calls_gen": dict(gen_llm.calls_by_model),
                "calls_filt": dict(filt_llm.calls_by_model),
                "calls_ctx": dict(ctx_llm.calls_by_model),
            },
            indent=2,
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
