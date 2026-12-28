"""Zero-leak PII boundaries across LLM prompts/outputs, tracers, audit ledgers, logs, and errors.

Implements DPDP data minimization before outbound LLM calls and makes single-layer
misses survivable by also redacting LLM outputs, persistence payloads, structured traces,
Python log records (via handlers / record factory), and exception messages/tracebacks.
All sanitizer failures FAIL CLOSED — raw text is never passed through on guard errors.
"""
from __future__ import annotations

import dataclasses
import hashlib
import logging
import re
import threading
import traceback
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from regagent.guardrails.pii import PiiGuard, get_default_guard

_PRESERVED_FINGERPRINT_KEYS = frozenset({"value_hmac", "value_hmacs", "prompt_sha256"})
_HEX_64_RE = re.compile(r"^[0-9a-f]{64}$")
_FAIL_CLOSED_TOKEN = "[REDACTED:pii_guard_failure]"
_MAX_SANITIZE_DEPTH = 64
_LOG_FILTER_STATE = threading.local()
_STANDARD_LOG_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
        "taskName",
    }
)
_DEFAULT_LIBRARY_LOGGER_NAMES: tuple[str, ...] = (
    "uvicorn",
    "uvicorn.error",
    "uvicorn.access",
    "httpx",
    "httpcore",
    "google_genai",
    "fastmcp",
    "mcp",
    "qdrant_client",
)


class LlmClient(Protocol):
    """Minimal synchronous text generation protocol used across Phase 5 adapters."""

    def generate(self, prompt: str, **kwargs: Any) -> str: ...


class TraceSink(Protocol):
    """Minimal observability span protocol (e.g., Langfuse test double or client)."""

    def record_span(self, name: str, payload: dict[str, Any]) -> None: ...


class LedgerSink(Protocol):
    """Minimal persistence audit ledger protocol (e.g., Postgres/SQLite test double)."""

    def append(self, entry: dict[str, Any]) -> None: ...


class SanitizedSinkError(RuntimeError):
    """Exception whose message and traceback have been scrubbed by `PiiGuard`."""


class CircuitOpenError(RuntimeError):
    """Raised when an upstream LLM circuit breaker is open after repeated transient failures."""


@dataclass(frozen=True)
class SafeLlmCallResult:
    """Outcome of a sink-guarded LLM call (safe prompt sent, safe output returned)."""

    safe_prompt: str
    safe_response: str
    ingress_counts: dict[str, int]
    egress_counts: dict[str, int]


def _redact_fail_closed(text: str, guard: PiiGuard) -> tuple[str, dict[str, int], bool]:
    """Redact `text` and fail closed (`_FAIL_CLOSED_TOKEN`) if the guard itself raises."""
    try:
        res = guard.redact(text)
        return res.redacted_text, dict(res.counts_by_entity), True
    except Exception:  # noqa: BLE001 - intentional fail-closed boundary
        return _FAIL_CLOSED_TOKEN, {"GUARD_FAILURE": 1}, False


def _is_valid_hmac_digest(value: Any) -> bool:
    if isinstance(value, str):
        return bool(_HEX_64_RE.match(value))
    if isinstance(value, (list, tuple)):
        return all(isinstance(item, str) and bool(_HEX_64_RE.match(item)) for item in value)
    return False


def _decode_bytes_for_pii(raw: bytes) -> str:
    """Decode UTF-8 or UTF-16 byte payloads cleanly so NUL padding cannot bypass redaction."""
    if len(raw) >= 4 and len(raw) % 2 == 0 and raw.count(b"\x00") >= len(raw) // 4:
        for enc in ("utf-16", "utf-16-le", "utf-16-be"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
    return raw.decode("utf-8", errors="replace")


def sanitize_payload(
    value: Any,
    *,
    guard: PiiGuard | None = None,
) -> tuple[Any, dict[str, int]]:
    """Recursively redact strings in nested containers, keys, bytes, and models; fails closed."""
    active_guard = guard or get_default_guard()
    totals: dict[str, int] = {}
    active_ids: set[int] = set()

    def _merge(counts: dict[str, int]) -> None:
        for ent, cnt in counts.items():
            totals[ent] = totals.get(ent, 0) + cnt

    def _walk(node: Any, key_name: str | None = None, depth: int = 0) -> Any:
        if key_name in _PRESERVED_FINGERPRINT_KEYS and _is_valid_hmac_digest(node):
            return node
        if node is None or isinstance(node, (bool, float)):
            return node
        if isinstance(node, int):
            if len(str(abs(node))) >= 10:
                scrubbed, counts, ok = _redact_fail_closed(str(node), active_guard)
                if not ok or counts:
                    _merge(counts)
                    return scrubbed
            return node
        if isinstance(node, str):
            scrubbed, counts, _ok = _redact_fail_closed(node, active_guard)
            _merge(counts)
            return scrubbed
        if isinstance(node, (bytes, bytearray)):
            decoded = _decode_bytes_for_pii(bytes(node))
            scrubbed, counts, _ok = _redact_fail_closed(decoded, active_guard)
            _merge(counts)
            return scrubbed
        if isinstance(node, BaseException):
            scrubbed, counts, _ok = _redact_fail_closed(str(node), active_guard)
            _merge(counts)
            return f"{type(node).__name__}: {scrubbed}"

        if depth >= _MAX_SANITIZE_DEPTH:
            _merge({"GUARD_FAILURE": 1})
            return _FAIL_CLOSED_TOKEN

        obj_id = id(node)
        if obj_id in active_ids:
            _merge({"GUARD_FAILURE": 1})
            return _FAIL_CLOSED_TOKEN

        active_ids.add(obj_id)
        try:
            if isinstance(node, Mapping):
                out_map: dict[Any, Any] = {}
                for raw_k, raw_v in node.items():
                    if raw_k is None or isinstance(raw_k, (bool, float)):
                        safe_k = raw_k
                    elif isinstance(raw_k, (int, str, bytes, bytearray, BaseException)):
                        safe_k = _walk(raw_k, depth=depth + 1)
                    else:
                        safe_k, k_counts, _ = _redact_fail_closed(str(raw_k), active_guard)
                        _merge(k_counts)
                    safe_v = _walk(raw_v, str(raw_k), depth=depth + 1)
                    out_map[safe_k] = safe_v
                return out_map
            if isinstance(node, list):
                return [_walk(item, depth=depth + 1) for item in node]
            if isinstance(node, tuple):
                return tuple(_walk(item, depth=depth + 1) for item in node)
            if isinstance(node, (set, frozenset)):
                scrubbed_items = [_walk(item, depth=depth + 1) for item in node]
                try:
                    return set(scrubbed_items) if isinstance(node, set) else frozenset(scrubbed_items)
                except TypeError:
                    return scrubbed_items
            if hasattr(node, "model_dump") and callable(node.model_dump):
                try:
                    dumped = node.model_dump()
                except Exception:  # noqa: BLE001 - fail closed on circular/broken Pydantic models
                    _merge({"GUARD_FAILURE": 1})
                    return _FAIL_CLOSED_TOKEN
                return _walk(dumped, depth=depth + 1)
            if dataclasses.is_dataclass(node) and not isinstance(node, type):
                try:
                    field_map = {f.name: getattr(node, f.name) for f in dataclasses.fields(node)}
                except Exception:  # noqa: BLE001 - fail closed on raising dataclass getters
                    _merge({"GUARD_FAILURE": 1})
                    return _FAIL_CLOSED_TOKEN
                return _walk(field_map, depth=depth + 1)

            try:
                raw_repr = repr(node)
            except Exception:  # noqa: BLE001 - fail closed if __repr__ raises
                _merge({"GUARD_FAILURE": 1})
                return _FAIL_CLOSED_TOKEN
            scrubbed, counts, _ok = _redact_fail_closed(raw_repr, active_guard)
            _merge(counts)
            return scrubbed
        finally:
            active_ids.discard(obj_id)

    return _walk(value), dict(sorted(totals.items()))


def sanitize_error_message(
    exc: BaseException | str,
    *,
    guard: PiiGuard | None = None,
    include_traceback: bool = False,
) -> str:
    """Scrub PII from an exception string/traceback, failing closed if the guard raises."""
    active_guard = guard or get_default_guard()
    raw_msg = str(exc) if isinstance(exc, BaseException) else exc
    if include_traceback and isinstance(exc, BaseException):
        tb_text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        raw_msg = f"{type(exc).__name__}: {raw_msg}\n{tb_text}"
    elif isinstance(exc, BaseException):
        raw_msg = f"{type(exc).__name__}: {raw_msg}"
    scrubbed, _counts, ok = _redact_fail_closed(raw_msg, active_guard)
    if not ok:
        exc_label = type(exc).__name__ if isinstance(exc, BaseException) else "Error"
        return f"{exc_label}: {_FAIL_CLOSED_TOKEN}"
    return scrubbed


def _scrub_record_arg(arg: Any, guard: PiiGuard) -> Any:
    if arg is None or isinstance(arg, (bool, float)):
        return arg
    if isinstance(arg, int) and len(str(abs(arg))) < 10:
        return arg
    if isinstance(arg, str):
        scrubbed, _c, _ok = _redact_fail_closed(arg, guard)
        return scrubbed
    scrubbed, _c = sanitize_payload(arg, guard=guard)
    return scrubbed


class RedactingLoggingFilter(logging.Filter):
    """Handler-level filter that scrubs `msg`, `args`, `exc_info`, and `exc_text` fail-closed.

    Attaching to logging `Handler` instances (rather than only a single `Logger`) guarantees
    records propagated from child/third-party loggers (`httpx`, `uvicorn`, `google_genai`)
    cannot bypass redaction.
    """

    def __init__(self, guard: PiiGuard | None = None) -> None:
        super().__init__()
        self._guard = guard

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(_LOG_FILTER_STATE, "active", False):
            # Suppress re-entrant library logs (e.g., Presidio/spaCy DEBUG logs triggered
            # while redacting) so internal telemetry never loops or leaks in-flight payloads.
            record.msg = _FAIL_CLOSED_TOKEN
            record.args = ()
            record.exc_info = None
            record.exc_text = None
            return False

        _LOG_FILTER_STATE.active = True
        try:
            guard = self._guard or get_default_guard()

            # Scrub `args` (including dict keys) and `msg` cleanly before formatting.
            if record.args:
                if isinstance(record.args, Mapping):
                    record.args = {
                        _scrub_record_arg(k, guard): _scrub_record_arg(v, guard)
                        for k, v in record.args.items()
                    }
                elif isinstance(record.args, tuple):
                    record.args = tuple(_scrub_record_arg(a, guard) for a in record.args)
                else:
                    record.args = _scrub_record_arg(record.args, guard)

            try:
                if isinstance(record.msg, (bytes, bytearray)):
                    raw_msg = _decode_bytes_for_pii(bytes(record.msg))
                else:
                    raw_msg = str(record.msg)
            except Exception:  # noqa: BLE001 - fail closed if __str__ raises
                raw_msg = _FAIL_CLOSED_TOKEN

            scrubbed_msg, _c, ok_msg = _redact_fail_closed(raw_msg, guard)
            record.msg = scrubbed_msg if ok_msg else _FAIL_CLOSED_TOKEN

            if ok_msg:
                try:
                    rendered = record.getMessage()
                    final_msg, _c2, ok_rendered = _redact_fail_closed(rendered, guard)
                    record.msg = final_msg if ok_rendered else _FAIL_CLOSED_TOKEN
                    record.args = ()
                except Exception:  # noqa: BLE001 - fail closed if printf formatting fails
                    record.msg = _FAIL_CLOSED_TOKEN
                    record.args = ()
            else:
                record.args = ()

            if record.exc_info:
                exc_type, exc_val, exc_tb = record.exc_info
                if exc_val is not None:
                    try:
                        tb_str = "".join(traceback.format_exception(exc_type, exc_val, exc_tb))
                        scrubbed_tb, _c3, ok_tb = _redact_fail_closed(tb_str, guard)
                        record.exc_text = scrubbed_tb if ok_tb else _FAIL_CLOSED_TOKEN
                    except Exception:  # noqa: BLE001 - fail closed on traceback formatting crash
                        record.exc_text = _FAIL_CLOSED_TOKEN
                record.exc_info = None
            elif record.exc_text:
                scrubbed_et, _c4, ok_et = _redact_fail_closed(record.exc_text, guard)
                record.exc_text = scrubbed_et if ok_et else _FAIL_CLOSED_TOKEN

            if getattr(record, "stack_info", None):
                scrubbed_si, _c5, ok_si = _redact_fail_closed(str(record.stack_info), guard)
                record.stack_info = scrubbed_si if ok_si else _FAIL_CLOSED_TOKEN

            for extra_k in list(record.__dict__.keys()):
                if extra_k not in _STANDARD_LOG_ATTRS:
                    record.__dict__[extra_k] = _scrub_record_arg(record.__dict__[extra_k], guard)
            return True
        finally:
            _LOG_FILTER_STATE.active = False


def install_handler_log_redaction(
    target_logger: logging.Logger | None = None,
    *,
    guard: PiiGuard | None = None,
    include_root_handlers: bool = True,
    include_library_handlers: bool | None = None,
) -> RedactingLoggingFilter:
    """Attach `RedactingLoggingFilter` to root, target, and non-propagating library handlers."""
    filt = RedactingLoggingFilter(guard=guard)
    seen_handlers: set[int] = set()
    loggers: list[logging.Logger] = []
    if include_root_handlers:
        loggers.append(logging.getLogger())
    attach_libs = include_root_handlers if include_library_handlers is None else include_library_handlers
    if attach_libs:
        for lib_name in _DEFAULT_LIBRARY_LOGGER_NAMES:
            loggers.append(logging.getLogger(lib_name))
    if target_logger is not None:
        loggers.append(target_logger)

    for lg in loggers:
        for handler in lg.handlers:
            if id(handler) in seen_handlers:
                continue
            seen_handlers.add(id(handler))
            # Avoid duplicate filters from previous calls.
            handler.filters = [f for f in handler.filters if not isinstance(f, RedactingLoggingFilter)]
            handler.addFilter(filt)
    return filt


def _merge_count_dicts(a: dict[str, int], b: dict[str, int]) -> dict[str, int]:
    merged = dict(a)
    for k, v in b.items():
        merged[k] = merged.get(k, 0) + v
    return dict(sorted(merged.items()))


class SafeSinkDispatcher:
    """Centralizes fail-closed ingress/egress PII redaction across LLM, trace, ledger, and logs."""

    def __init__(
        self,
        *,
        guard: PiiGuard | None = None,
        llm_client: LlmClient | None = None,
        tracer: TraceSink | None = None,
        ledger: LedgerSink | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.guard = guard or get_default_guard()
        self.llm_client = llm_client
        self.tracer = tracer
        self.ledger = ledger
        self.logger = logger

    def redact_input(
        self,
        prompt_or_turns: str | Sequence[str],
        *,
        roles: Sequence[str] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Redact single-turn or multi-turn input prior to downstream sinks; fails closed on error."""
        try:
            if isinstance(prompt_or_turns, str):
                res = self.guard.redact(prompt_or_turns)
                return res.redacted_text, res.to_audit_dict()

            conv = self.guard.redact_conversation(list(prompt_or_turns), roles=roles)
            joined = "\n".join(conv.redacted_turns)
            post = self.guard.redact(joined)
            audit = conv.to_audit_dict()
            audit["counts_by_entity"] = _merge_count_dicts(
                audit.get("counts_by_entity", {}), post.counts_by_entity
            )
            audit["entity_types"] = sorted(audit["counts_by_entity"])
            audit["has_pii"] = bool(audit["counts_by_entity"])
            return post.redacted_text, audit
        except SanitizedSinkError:
            raise
        except Exception as exc:  # noqa: BLE001 - fail closed if called directly outside call_llm()
            safe_err = sanitize_error_message(exc, guard=self.guard)
            self.write_trace(
                "redact_input_guard_blocked",
                {"status": "blocked_guard_error", "error": safe_err},
            )
            self.write_ledger(
                {"status": "blocked_guard_error", "error": safe_err},
            )
            if self.logger is not None:
                self.logger.error("Direct redact_input failed closed: %s", safe_err)
            raise SanitizedSinkError("PII ingress guard failed; input aborted safely.") from None

    def write_trace(self, span_name: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Sanitize and record an observability span without raw PII (fail-closed)."""
        safe_payload, counts = sanitize_payload(payload, guard=self.guard)
        if self.tracer is not None:
            self.tracer.record_span(span_name, safe_payload)
        if counts and self.logger is not None:
            self.logger.warning("Trace %s scrubbed PII counts=%s", span_name, counts)
        return safe_payload

    def write_ledger(self, entry: dict[str, Any]) -> dict[str, Any]:
        """Sanitize and append an audit/memory entry without raw PII (fail-closed)."""
        safe_entry, _counts = sanitize_payload(entry, guard=self.guard)
        if self.ledger is not None:
            self.ledger.append(safe_entry)
        return safe_entry

    def call_llm(
        self,
        prompt_or_turns: str | Sequence[str],
        *,
        roles: Sequence[str] | None = None,
        metadata: dict[str, Any] | None = None,
        redact_prompt: bool = True,
        **llm_kwargs: Any,
    ) -> SafeLlmCallResult:
        """Fail closed if PII redaction errors; otherwise scrub ingress, egress, traces & logs.

        Set `redact_prompt=False` ONLY when the caller has already redacted the user query
        and embeds read-only regulatory corpus passages (`<retrieved_evidence>`) where
        `PiiGuard` false positives (e.g., RBI circular numbers) would corrupt quotes.
        """
        if self.llm_client is None:
            raise RuntimeError("SafeSinkDispatcher requires an `llm_client` for `call_llm()`.")

        if redact_prompt:
            try:
                safe_prompt, ingress_audit = self.redact_input(prompt_or_turns, roles=roles)
            except Exception as exc:  # noqa: BLE001 - abort outbound call if ingress guard fails
                safe_err = sanitize_error_message(exc, guard=self.guard)
                self.write_trace(
                    "llm_call_guard_blocked",
                    {"status": "blocked_guard_error", "error": safe_err, "metadata": metadata or {}},
                )
                self.write_ledger(
                    {"status": "blocked_guard_error", "error": safe_err}
                )
                if self.logger is not None:
                    self.logger.error("Ingress PII guard failed closed: %s", safe_err)
                raise SanitizedSinkError("Ingress PII guard failed; outbound LLM call aborted safely.") from None
        else:
            if not isinstance(prompt_or_turns, str):
                raise TypeError("redact_prompt=False requires a single pre-sanitized string prompt.")
            safe_prompt = prompt_or_turns
            ingress_audit = {"has_pii": False, "counts_by_entity": {}, "pre_sanitized": True}

        ingress_counts = dict(ingress_audit.get("counts_by_entity", {}))

        try:
            raw_reply = self.llm_client.generate(safe_prompt, **llm_kwargs)
        except CircuitOpenError:
            self.write_trace(
                "llm_circuit_open",
                {"status": "circuit_open", "ingress_audit": ingress_audit, "metadata": metadata or {}},
            )
            raise
        except Exception as exc:  # noqa: BLE001 - scrub arbitrary downstream client failures
            scrubbed_err = sanitize_error_message(exc, guard=self.guard, include_traceback=True)
            self.write_trace(
                "llm_call_error",
                {"error": scrubbed_err, "ingress_audit": ingress_audit, "metadata": metadata or {}},
            )
            self.write_ledger({"status": "error", "error": scrubbed_err, "audit": ingress_audit})
            if self.logger is not None:
                self.logger.error("LLM dispatch failed safely: %s", scrubbed_err)
            raise SanitizedSinkError(
                sanitize_error_message(exc, guard=self.guard, include_traceback=False)
            ) from None

        try:
            egress_res = self.guard.redact(raw_reply)
        except Exception as exc:  # noqa: BLE001 - never return unredacted output on guard error
            safe_err = sanitize_error_message(exc, guard=self.guard)
            self.write_trace(
                "llm_egress_guard_blocked",
                {"status": "blocked_egress_guard_error", "error": safe_err, "ingress_audit": ingress_audit},
            )
            self.write_ledger(
                {"status": "blocked_egress_guard_error", "error": safe_err, "audit": ingress_audit}
            )
            if self.logger is not None:
                self.logger.error("Egress PII guard failed closed: %s", safe_err)
            raise SanitizedSinkError("Egress PII guard failed; model output suppressed safely.") from None

        safe_reply = egress_res.redacted_text
        egress_counts = dict(egress_res.counts_by_entity)
        prompt_summary: dict[str, Any] = (
            {"prompt": safe_prompt}
            if redact_prompt
            else {
                "prompt_sha256": hashlib.sha256(safe_prompt.encode("utf-8")).hexdigest(),
                "prompt_chars": len(safe_prompt),
            }
        )

        self.write_trace(
            "llm_call",
            {
                **prompt_summary,
                "response": safe_reply,
                "ingress_audit": ingress_audit,
                "egress_counts": egress_counts,
                "metadata": metadata or {},
            },
        )
        self.write_ledger(
            {
                "status": "ok",
                **prompt_summary,
                "response": safe_reply,
                "ingress_audit": ingress_audit,
                "egress_counts": egress_counts,
            }
        )
        if self.logger is not None:
            self.logger.info(
                "Completed guarded LLM call; ingress=%s egress=%s",
                ingress_counts,
                egress_counts,
            )

        return SafeLlmCallResult(
            safe_prompt=safe_prompt,
            safe_response=safe_reply,
            ingress_counts=ingress_counts,
            egress_counts=egress_counts,
        )
