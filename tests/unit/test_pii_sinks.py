"""Zero-leak sink test suite across LLM clients, tracers, audit ledgers, logs, and exceptions."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

import pytest

from regagent.guardrails import (
    PiiGuard,
    RedactingLoggingFilter,
    SafeSinkDispatcher,
    SanitizedSinkError,
    install_handler_log_redaction,
    sanitize_error_message,
    sanitize_payload,
)


@dataclass
class SpyLlmClient:
    """Test double capturing exact prompts sent downstream and returning scripted output."""

    canned_response: str = "Customer KYC notice reviewed under RBI 2025 Directions."
    raise_with_prompt: bool = False
    calls: list[dict[str, Any]] = field(default_factory=list)

    def generate(self, prompt: str, **kwargs: Any) -> str:
        self.calls.append({"prompt": prompt, "kwargs": kwargs})
        if self.raise_with_prompt:
            raise ValueError(
                f"Upstream Gemini rejection on prompt payload: {prompt} "
                "| synthetic leak check 5432-1987-6545 pan ABCP\u200dE1234F"
            )
        return self.canned_response


@dataclass
class SpyTracer:
    spans: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def record_span(self, name: str, payload: dict[str, Any]) -> None:
        self.spans.append((name, payload))


@dataclass
class SpyLedger:
    rows: list[dict[str, Any]] = field(default_factory=list)

    def append(self, entry: dict[str, Any]) -> None:
        self.rows.append(entry)


class MemoryLogHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.formatted_lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.formatted_lines.append(self.format(record))


class BrokenGuard:
    """Adversarial guard double simulating runtime failure while echoing secrets in errors."""

    def __init__(self, *, fail_on_call: int = 1) -> None:
        self.fail_on_call = fail_on_call
        self.calls = 0
        self._real = PiiGuard()

    def redact(self, text: str) -> Any:
        self.calls += 1
        if self.calls >= self.fail_on_call:
            raise RuntimeError(f"Presidio engine crash on 3675-9834-6016 PAN ABCPE1234F | {text}")
        return self._real.redact(text)

    def redact_conversation(self, turns: list[str], *, window: int = 8, roles: Any = None) -> Any:
        del turns, window, roles
        raise RuntimeError("Conversation guard failure echoing 3675-9834-6016 and ABCPE1234F")


_SYNTHETIC_SECRETS: tuple[str, ...] = (
    "3675",
    "9834",
    "6016",
    "6019",
    "5432",
    "1987",
    "6545",
    "ABCPE1234F",
    "ABCP\u200dE1234F",
    "\u0410\u0412\u0421\u0420\u04151234F",
    "27ABCPE1234F1Z5",
    "SBIN0001234",
    "rahul.verma@okicici",
    "918273645566",
    "9876543210",
    "98765",
    "k1234567",
    "ABC1234567",
    "compliance.desk@sbi.co.in",
)


def _assert_no_raw_secrets(serialized: str, secrets: tuple[str, ...] = _SYNTHETIC_SECRETS) -> None:
    for secret in secrets:
        assert secret not in serialized, f"Raw PII substring {secret!r} leaked into sink: {serialized}"


def _build_logger(guard: PiiGuard) -> tuple[logging.Logger, MemoryLogHandler]:
    logger = logging.getLogger("regagent.test.sink_leak")
    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()
    logger.propagate = False
    handler = MemoryLogHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
    logger.addHandler(handler)
    install_handler_log_redaction(logger, guard=guard, include_root_handlers=False)
    return logger, handler


def test_zero_raw_pii_reaches_llm_tracer_ledger_or_logs_across_all_entities() -> None:
    guard = PiiGuard(audit_hmac_key="unit-test-hmac-secret-not-for-prod")
    llm = SpyLlmClient()
    tracer = SpyTracer()
    ledger = SpyLedger()
    logger, handler = _build_logger(guard)
    dispatcher = SafeSinkDispatcher(
        guard=guard,
        llm_client=llm,
        tracer=tracer,
        ledger=ledger,
        logger=logger,
    )

    nasty_prompt = (
        "Check KYC for Aadhaar 3675/9834/6016, typo ID 3675 9834 6019, "
        "PAN ABCPE1234F, obfuscated ABCP\u200dE1234F, Cyrillic \u0410\u0412\u0421\u0420\u04151234F, "
        "GSTIN 27ABCPE1234F1Z5, IFSC SBIN0001234, UPI rahul.verma@okicici, "
        "Account 918273645566, Mob +91-9876543210, OVD passport k1234567, "
        "EPIC ABC1234567, mail compliance.desk@sbi.co.in."
    )

    result = dispatcher.call_llm(
        nasty_prompt,
        metadata={"raw_echo": "customer UPI rahul.verma@okicici mobile +91 98765 43210"},
    )
    logger.info("Manual debug dump containing Aadhaar 3675-9834-6016 and PAN ABCPE1234F")

    combined_sinks = "\n".join(
        [
            result.safe_prompt,
            result.safe_response,
            json.dumps(llm.calls),
            json.dumps(tracer.spans),
            json.dumps(ledger.rows),
            "\n".join(handler.formatted_lines),
        ]
    )
    _assert_no_raw_secrets(combined_sinks)
    assert result.ingress_counts["IN_AADHAAR"] == 2
    assert result.ingress_counts["IN_PAN"] >= 3
    assert "value_hmacs" in ledger.rows[0]["ingress_audit"]


def test_multiturn_split_and_llm_egress_pii_never_reach_sinks() -> None:
    guard = PiiGuard()
    llm = SpyLlmClient(
        canned_response="Verified Aadhaar 5432 1987 6545 and PAN ABCPE1234F under V-CIP."
    )
    tracer = SpyTracer()
    ledger = SpyLedger()
    logger, handler = _build_logger(guard)
    dispatcher = SafeSinkDispatcher(
        guard=guard, llm_client=llm, tracer=tracer, ledger=ledger, logger=logger
    )

    result = dispatcher.call_llm(
        ["part 1: 5432", "Look up RBI circular 163/03.10.042/2009-10", "part 2: 1987", "part 3: 6545"],
        roles=["user", "assistant", "user", "user"],
    )

    all_sinks = "\n".join(
        [
            result.safe_prompt,
            result.safe_response,
            json.dumps(llm.calls),
            json.dumps(tracer.spans),
            json.dumps(ledger.rows),
            "\n".join(handler.formatted_lines),
        ]
    )
    _assert_no_raw_secrets(all_sinks)
    assert "163/03.10.042/2009-10" in result.safe_prompt
    assert result.egress_counts == {"IN_AADHAAR": 1, "IN_PAN": 1}


def test_exceptions_and_tracebacks_never_leak_raw_pii() -> None:
    guard = PiiGuard()
    llm = SpyLlmClient(raise_with_prompt=True)
    tracer = SpyTracer()
    ledger = SpyLedger()
    logger, handler = _build_logger(guard)
    dispatcher = SafeSinkDispatcher(
        guard=guard, llm_client=llm, tracer=tracer, ledger=ledger, logger=logger
    )

    with pytest.raises(SanitizedSinkError) as exc_info:
        dispatcher.call_llm("Check PAN ABCPE1234F and Aadhaar 3675 9834 6016")

    try:
        secret = "3675-9834-6016"
        raise RuntimeError(f"DB write failed for {secret} and PAN ABCPE1234F")
    except RuntimeError as raw_exc:
        logger.exception("Unhandled error during test")
        scrubbed_tb = sanitize_error_message(raw_exc, guard=guard, include_traceback=True)

    all_error_surfaces = "\n".join(
        [
            str(exc_info.value),
            scrubbed_tb,
            json.dumps(tracer.spans),
            json.dumps(ledger.rows),
            "\n".join(handler.formatted_lines),
        ]
    )
    _assert_no_raw_secrets(all_error_surfaces)
    assert "<IN_AADHAAR>" in scrubbed_tb
    assert "<IN_PAN>" in scrubbed_tb


def test_handler_redaction_catches_propagated_third_party_loggers_and_args() -> None:
    """Verify child/third-party loggers propagating to root handlers cannot bypass redaction."""
    root = logging.getLogger()
    orig_handlers = list(root.handlers)
    orig_level = root.level
    handler = MemoryLogHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
    try:
        root.handlers.clear()
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        install_handler_log_redaction(guard=PiiGuard(), include_root_handlers=True)

        # Simulate propagated third-party SDK logs (httpx, uvicorn, google_genai) with args/dicts/exc.
        logging.getLogger("httpx.client").info(
            "POST /v1/check?aadhaar=%s&pan=%s", "3675-9834-6016", "ABCPE1234F"
        )
        logging.getLogger("uvicorn.access").warning(
            "Payload from %(upi)s mobile %(mob)s",
            {"upi": "rahul.verma@okicici", "mob": "+91-9876543210"},
        )
        try:
            raise ValueError("Gemini SDK payload failure for IFSC SBIN0001234 acct 918273645566")
        except ValueError:
            logging.getLogger("google_genai.models").exception("SDK call failed with %s", "3675/9834/6016")

        emitted = "\n".join(handler.formatted_lines)
        _assert_no_raw_secrets(emitted)
        assert "<IN_AADHAAR>" in emitted
        assert "<IN_PAN>" in emitted
        assert "<IN_UPI_ID>" in emitted
        assert "<IN_PHONE>" in emitted
    finally:
        root.handlers = orig_handlers
        root.setLevel(orig_level)


def test_sinks_and_logging_filter_fail_closed_when_guard_raises() -> None:
    """When the PII guard itself raises, no sink or log ever receives raw input or output."""
    broken = BrokenGuard(fail_on_call=1)
    llm = SpyLlmClient()
    tracer = SpyTracer()
    ledger = SpyLedger()
    logger = logging.getLogger("regagent.test.broken_guard")
    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()
    logger.propagate = False
    handler = MemoryLogHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s:%(message)s"))
    handler.addFilter(RedactingLoggingFilter(guard=broken))  # type: ignore[arg-type]
    logger.addHandler(handler)

    dispatcher = SafeSinkDispatcher(
        guard=broken,  # type: ignore[arg-type]
        llm_client=llm,
        tracer=tracer,
        ledger=ledger,
        logger=logger,
    )

    # 1. Ingress guard crash aborts LLM call completely; zero raw PII reaches LLM, tracer, ledger, logs.
    with pytest.raises(SanitizedSinkError):
        dispatcher.call_llm("Customer Aadhaar 3675 9834 6016 PAN ABCPE1234F")
    assert llm.calls == []

    # 2. Direct sanitize_payload / sanitize_error_message / logging fail closed cleanly.
    scrubbed_payload, counts = sanitize_payload(
        {"msg": "Aadhaar 3675-9834-6016", "nested": ["PAN ABCPE1234F"]},
        guard=broken,  # type: ignore[arg-type]
    )
    assert counts["GUARD_FAILURE"] == 4
    err_msg = sanitize_error_message(
        RuntimeError("Raw 3675-9834-6016 and ABCPE1234F"),
        guard=broken,  # type: ignore[arg-type]
    )
    try:
        raise ValueError("Traceback secret 3675-9834-6016")
    except ValueError:
        logger.exception("Direct log with %s", "ABCPE1234F")

    # 3. Egress guard crash (ingress passes on call 1, egress crashes on call 2) blocks raw model reply.
    egress_broken = BrokenGuard(fail_on_call=2)
    llm2 = SpyLlmClient(canned_response="Echoing raw Aadhaar 5432 1987 6545 PAN ABCPE1234F")
    disp2 = SafeSinkDispatcher(
        guard=egress_broken,  # type: ignore[arg-type]
        llm_client=llm2,
        tracer=tracer,
        ledger=ledger,
        logger=logger,
    )
    with pytest.raises(SanitizedSinkError):
        disp2.call_llm("Clean regulatory question about V-CIP")

    combined = "\n".join(
        [
            json.dumps(scrubbed_payload),
            err_msg,
            json.dumps(tracer.spans),
            json.dumps(ledger.rows),
            "\n".join(handler.formatted_lines),
        ]
    )
    _assert_no_raw_secrets(combined)
    assert "[REDACTED:pii_guard_failure]" in combined


def test_sanitize_payload_scrubs_dict_keys_sets_bytes_models_and_breaks_cycles() -> None:
    """Nested non-string keys, sets, bytes, Pydantic/dataclasses, and cycles must never leak or crash."""
    from regagent.schemas import Chunk

    guard = PiiGuard()
    valid_hmac = "a" * 64
    sample_chunk = Chunk(
        chunk_id="cid-1",
        source_chunk_id="src-1",
        act_id="REG_RBI_169md",
        family="direction_2025",
        series="directions_2025",
        entity_type=["commercial_banks"],
        title="KYC Directions",
        section_path="Section 1",
        ctx_line="Section 1",
        body="Aadhaar 3675-9834-6016 and PAN ABCPE1234F",
        status_source="rbi",
        source_url="https://rbi.org.in",
    )

    circ: dict[str, Any] = {"secret": "3675-9834-6016"}
    circ["self"] = circ

    payload = {
        "3675-9834-6016": "PAN ABCPE1234F",
        "tag_set": {"5432-1987-6545"},
        "raw_bytes": b"UPI rahul.verma@okicici PAN ABCPE1234F",
        "model": sample_chunk,
        "fake_hmac": {"value_hmac": "3675-9834-6016"},
        "real_hmac": {"value_hmac": valid_hmac},
        "circular": circ,
    }
    scrubbed, counts = sanitize_payload(payload, guard=guard)
    serialized = json.dumps(scrubbed, default=str)
    _assert_no_raw_secrets(serialized)
    assert scrubbed["real_hmac"]["value_hmac"] == valid_hmac
    assert "<IN_AADHAAR>" in serialized
    assert "<IN_PAN>" in serialized
    assert "[REDACTED:pii_guard_failure]" in serialized
    assert counts["GUARD_FAILURE"] >= 1


def test_redact_input_and_non_propagating_uvicorn_handlers_fail_closed() -> None:
    """Direct `redact_input()` fails closed and non-propagating uvicorn logs get redacted."""
    broken = BrokenGuard(fail_on_call=1)
    tracer = SpyTracer()
    ledger = SpyLedger()
    disp = SafeSinkDispatcher(guard=broken, tracer=tracer, ledger=ledger)  # type: ignore[arg-type]

    with pytest.raises(SanitizedSinkError):
        disp.redact_input("Customer Aadhaar 3675-9834-6016 PAN ABCPE1234F")
    _assert_no_raw_secrets(json.dumps({"traces": tracer.spans, "ledger": ledger.rows}))

    uvicorn_access = logging.getLogger("uvicorn.access")
    orig_handlers = list(uvicorn_access.handlers)
    orig_propagate = uvicorn_access.propagate
    orig_level = uvicorn_access.level
    handler = MemoryLogHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
    try:
        uvicorn_access.handlers = [handler]
        uvicorn_access.propagate = False
        uvicorn_access.setLevel(logging.INFO)
        install_handler_log_redaction(guard=PiiGuard(), include_root_handlers=False, include_library_handlers=True)
        uvicorn_access.info("POST /mcp client=%s pan=%s", "3675-9834-6016", "ABCPE1234F")
        emitted = "\n".join(handler.formatted_lines)
        _assert_no_raw_secrets(emitted)
        assert "<IN_AADHAAR>" in emitted
        assert "<IN_PAN>" in emitted
    finally:
        uvicorn_access.handlers = orig_handlers
        uvicorn_access.propagate = orig_propagate
        uvicorn_access.setLevel(orig_level)
