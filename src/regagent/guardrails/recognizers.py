"""Custom and hardened Presidio recognizers for Indian KYC and DPDP identifiers."""
from __future__ import annotations

import re
from collections.abc import Sequence

import phonenumbers
import spacy
import tldextract
from presidio_analyzer import AnalysisExplanation, EntityRecognizer, RecognizerResult
from presidio_analyzer.nlp_engine import NlpArtifacts, SpacyNlpEngine
from presidio_analyzer.predefined_recognizers import (
    EmailRecognizer,
    InAadhaarRecognizer,
    InGstinRecognizer,
)
from spacy.tokens import Doc

_DEFAULT_CONTEXT_WINDOW = 64

_AADHAAR_CONTEXT_RE = re.compile(
    r"\b(?:aadhaar|aadhar|uidai|e-?aadhaar|vid|kyc\s+(?:id|number))\b"
    r"|आधार(?:\s*(?:नंबर|कार्ड|संख्या))?|यूआईडीएआई",
    re.IGNORECASE,
)
_ACCOUNT_CONTEXT_RE = re.compile(
    r"\b(?:account(?:\s+(?:no|num(?:ber)?|id|#))?|a/c(?:\s*no\.?)?|ac\s*no\.?|acct(?:\s*no\.?)?"
    r"|bank\s+(?:account|a/c)|savings\s+a/?c|current\s+a/?c|beneficiary\s+(?:account|a/c)"
    r"|khata(?:\s*(?:no\.?|num(?:ber)?|sankhya))?|ifsc|neft|rtgs|imps)\b"
    r"|खाता(?:\s*(?:संख्या|नंबर|न\.?))?|बैंक\s+खाता|बचत\s+खाता",
    re.IGNORECASE,
)
_PAN_CONTEXT_RE = re.compile(
    r"\b(?:pan(?:\s+(?:card|no\.?|num(?:ber)?))?|permanent\s+account(?:\s+number)?|form\s*60|income\s+tax)\b"
    r"|पैन(?:\s*(?:नंबर|कार्ड|संख्या))?|स्थायी\s+खाता(?:\s+संख्या)?",
    re.IGNORECASE,
)
_IFSC_CONTEXT_RE = re.compile(
    r"\b(?:ifsc(?:\s*code)?|neft|rtgs|imps|branch\s+code|bank\s+code)\b|आईएफएससी",
    re.IGNORECASE,
)
_UPI_CONTEXT_RE = re.compile(
    r"\b(?:upi(?:\s*(?:id|handle|vpa))?|vpa|gpay|google\s+pay|phonepe|paytm|bhim|collect\s+request)\b|यूपीआई",
    re.IGNORECASE,
)
_PHONE_CONTEXT_RE = re.compile(
    r"\b(?:phone|mobile|mob\.?|cell|tel\.?|telephone|helpline|toll[- ]?free|contact(?:\s+no\.?)?|whatsapp|fax|sms|sampark)\b"
    r"|मोबाइल(?:\s*(?:नंबर|संख्या))?|फ़ोन|फोन|टेलीफोन|हेल्पलाइन",
    re.IGNORECASE,
)
_PASSPORT_CONTEXT_RE = re.compile(
    r"\b(?:passport(?:\s*(?:no\.?|num(?:ber)?))?|travel\s+document|ovd)\b|पासपोर्ट",
    re.IGNORECASE,
)
_VOTER_CONTEXT_RE = re.compile(
    r"\b(?:voter(?:\s*(?:id|card|no\.?))?|epic(?:\s*(?:id|no\.?))?|elector(?:'s)?\s+photo)\b"
    r"|मतदाता\s*(?:पहचान|पत्र)|वोटर\s*आईडी",
    re.IGNORECASE,
)
_CURRENCY_PREFIX_RE = re.compile(r"(?:₹|rs\.?|inr)\s*$", re.IGNORECASE)

_KNOWN_UPI_HANDLES = frozenset(
    {
        "upi",
        "ybl",
        "ibl",
        "axl",
        "okicici",
        "okhdfcbank",
        "okaxis",
        "oksbi",
        "paytm",
        "ptyes",
        "ptsbi",
        "pthdfc",
        "ptaxis",
        "apl",
        "rapl",
        "waaxis",
        "waicici",
        "wahdfcbank",
        "wasbi",
        "pingpay",
        "fam",
        "cred",
        "slice",
        "jupiteraxis",
        "freecharge",
        "airtel",
        "jio",
        "sbi",
        "icici",
        "hdfc",
        "icicibank",
        "hdfcbank",
        "kotak",
        "indus",
        "federal",
        "rbl",
        "yesbank",
        "pnb",
        "cnrb",
        "barodampay",
        "unionbank",
        "idbi",
        "idfcfirst",
        "abfspay",
        "timecosmos",
        "postbank",
        "naviaxis",
    }
)

_PAN_ENTITY_LETTERS = frozenset({"A", "B", "C", "F", "G", "H", "J", "L", "P", "T"})
_OFFLINE_TLD_EXTRACTOR = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)


class OfflineEmailRecognizer(EmailRecognizer):
    """Email recognizer using bundled Public Suffix List with zero network fetches."""

    def validate_result(self, pattern_text: str) -> bool:
        return _OFFLINE_TLD_EXTRACTOR(pattern_text).fqdn != ""


class LocalBlankEnglishNlpEngine(SpacyNlpEngine):
    """Offline zero-download spaCy English engine with lowercase lemma fallback.

    Presidio's `LemmaContextAwareEnhancer` reads `NlpArtifacts.lemmas`, which
    `spacy.blank("en")` normally leaves blank; populating lowercase surface
    forms keeps context-aware scoring functional at <25 MB memory.
    """

    def __init__(self, model_name: str = "spacy.blank.en") -> None:
        super().__init__(models=[{"lang_code": "en", "model_name": model_name}])
        self.nlp: dict[str, spacy.Language] = {}

    def load(self) -> None:
        if "en" not in self.nlp:
            self.nlp = {"en": spacy.blank("en")}

    def _doc_to_nlp_artifact(self, doc: Doc, language: str) -> NlpArtifacts:
        artifacts = super()._doc_to_nlp_artifact(doc, language)
        if any(not lemma for lemma in artifacts.lemmas):
            artifacts.lemmas = [tok.lemma_ or tok.text.lower() for tok in doc]
        return artifacts


def _has_context(
    text: str,
    start: int,
    end: int,
    pattern: re.Pattern[str],
    window: int = _DEFAULT_CONTEXT_WINDOW,
) -> bool:
    left = max(0, start - window)
    right = min(len(text), end + window)
    return bool(pattern.search(text[left:right]))


def _has_left_context(
    text: str,
    start: int,
    pattern: re.Pattern[str],
    window: int = 28,
) -> bool:
    return bool(pattern.search(text[max(0, start - window) : start]))


def _make_result(
    entity_type: str,
    start: int,
    end: int,
    score: float,
    recognizer_name: str,
    explanation: str,
) -> RecognizerResult:
    return RecognizerResult(
        entity_type=entity_type,
        start=start,
        end=end,
        score=score,
        analysis_explanation=AnalysisExplanation(
            recognizer=recognizer_name,
            original_score=score,
            textual_explanation=explanation,
        ),
    )


_LABEL_SLASH_PREFIX_RE = re.compile(
    r"(?:aadhaar|uidai|pan|mobile|phone|mob|tel|acct|account)\s*[:#-]?\s*/$",
    re.IGNORECASE,
)


def _adjacent_slash(text: str, start: int, end: int) -> bool:
    prev_ch = text[start - 1] if start > 0 else ""
    next_ch = text[end] if end < len(text) else ""
    if prev_ch == "/" and _LABEL_SLASH_PREFIX_RE.search(text[max(0, start - 20) : start]):
        return next_ch == "/"
    return prev_ch == "/" or next_ch == "/"


def _digits_only(raw: str) -> str:
    return "".join(ch for ch in raw if ch.isdigit())


# Allow single-digit list/case prefix (e.g. "case 1 367598346016") while rejecting
# multi-digit prefixes (e.g. "1234 567890123456"). Also permit labeled slash prefixes
# like "Aadhaar/367598346016" and "PAN/ABCPE1234F".
_LEFT_NUM_BOUNDARY = r"(?<![0-9A-Za-z])(?<![0-9][.-])(?<![0-9]{2} )"
_RIGHT_NUM_BOUNDARY = r"(?![0-9A-Za-z/])(?![.-][0-9A-Za-z])"
_SPACED_RIGHT_NUM_BOUNDARY = r"(?![0-9A-Za-z/])(?![.-][0-9A-Za-z])(?! \d)"


class IndiaAadhaarRecognizer(EntityRecognizer):
    """Detects 12-digit Indian Aadhaar numbers for user/memory/output inputs."""

    _COMPACT_RE = re.compile(rf"{_LEFT_NUM_BOUNDARY}[2-9]\d{{11}}{_RIGHT_NUM_BOUNDARY}")
    _GROUPED_444_RE = re.compile(
        rf"{_LEFT_NUM_BOUNDARY}[2-9](?:"
        rf"\d{{3}}(?:(?:[ \t.:-]+|[ \t]*\r?\n[ \t]*)\d{{4}}(?:[ \t.:-]+|[ \t]*\r?\n[ \t]*)|/\d{{4}}/|,\d{{4}},)\d{{4}}"
        rf"|\d{{5}}[ \t-]\d{{6}}"
        rf"|\d{{3}}[ \t-]\d{{8}}"
        rf"|\d{{7}}[ \t-]\d{{4}}"
        rf"){_RIGHT_NUM_BOUNDARY}"
    )
    _SPACED_DIGITS_RE = re.compile(
        rf"(?<!\+){_LEFT_NUM_BOUNDARY}[2-9](?:[ -]\d){{11}}{_SPACED_RIGHT_NUM_BOUNDARY}"
    )

    def __init__(self) -> None:
        super().__init__(
            supported_entities=["IN_AADHAAR"],
            supported_language="en",
            name="IndiaAadhaarRecognizer",
        )

    def load(self) -> None:
        return None

    @staticmethod
    def is_valid_verhoeff(digits: str) -> bool:
        """Return True if `digits` is a valid 12-digit non-palindrome UIDAI Aadhaar."""
        if len(digits) != 12 or not digits.isdigit() or int(digits[0]) < 2:
            return False
        if len(set(digits)) == 1 or InAadhaarRecognizer._is_palindrome(digits):
            return False
        return InAadhaarRecognizer._is_verhoeff_number(int(digits))

    def analyze(
        self,
        text: str,
        entities: Sequence[str],
        nlp_artifacts: NlpArtifacts,
    ) -> list[RecognizerResult]:
        if entities and "IN_AADHAAR" not in entities:
            return []

        results: list[RecognizerResult] = []
        seen_spans: set[tuple[int, int]] = set()

        for pat, require_context_for_verhoeff, is_grouped_444 in (
            (self._COMPACT_RE, False, False),
            (self._GROUPED_444_RE, False, True),
            (self._SPACED_DIGITS_RE, False, False),
        ):
            for m in pat.finditer(text):
                span = (m.start(), m.end())
                if span in seen_spans or _adjacent_slash(text, *span):
                    continue
                digits = _digits_only(m.group(0))
                if (
                    len(digits) != 12
                    or len(set(digits)) == 1
                    or InAadhaarRecognizer._is_palindrome(digits)
                ):
                    continue

                has_aadhaar_ctx = _has_context(text, *span, _AADHAAR_CONTEXT_RE)
                has_acct_ctx = _has_context(text, *span, _ACCOUNT_CONTEXT_RE, window=48)
                verhoeff_ok = self.is_valid_verhoeff(digits)

                if verhoeff_ok:
                    if require_context_for_verhoeff and not has_aadhaar_ctx:
                        continue
                    # Explicit "Account No: <12-digit>" keeps IN_BANK_ACCOUNT label priority
                    # while still ensuring all 12 digits are redacted cleanly.
                    if has_acct_ctx and not has_aadhaar_ctx:
                        score = 0.65
                    else:
                        score = 0.95 if has_aadhaar_ctx else 0.90
                    seen_spans.add(span)
                    results.append(
                        _make_result(
                            "IN_AADHAAR",
                            span[0],
                            span[1],
                            score,
                            self.name,
                            "UIDAI Verhoeff-validated 12-digit Aadhaar number",
                        )
                    )
                elif (is_grouped_444 or has_aadhaar_ctx) and not has_acct_ctx:
                    # Redact 4-4-4 shaped typos/synthetics or context-labeled Aadhaar numbers.
                    score = 0.85 if has_aadhaar_ctx else 0.72
                    seen_spans.add(span)
                    results.append(
                        _make_result(
                            "IN_AADHAAR",
                            span[0],
                            span[1],
                            score,
                            self.name,
                            "Probable 12-digit Aadhaar (4-4-4 shape or context-confirmed)",
                        )
                    )

        return results


class IndiaPanRecognizer(EntityRecognizer):
    """Detects Indian PANs (`AAAAA9999A`), fixing Presidio's noisy numeric fallback."""

    _COMPACT_RE = re.compile(
        r"(?<![A-Za-z0-9])[A-Za-z]{5}\d{4}[A-Za-z](?![A-Za-z0-9/])"
    )
    _SEPARATED_RE = re.compile(
        r"(?<![A-Za-z0-9])(?:[A-Za-z](?:[ -][A-Za-z]){4}(?:[ -]\d){4}[ -][A-Za-z]"
        r"|[A-Za-z]{5}[ -]\d{4}[ -][A-Za-z]"
        r"|[A-Za-z]{5}[ -]\d{4}[A-Za-z]"
        r"|[A-Za-z]{5}\d{4}[ -][A-Za-z])(?![A-Za-z0-9/])"
    )

    def __init__(self) -> None:
        super().__init__(
            supported_entities=["IN_PAN"],
            supported_language="en",
            name="IndiaPanRecognizer",
        )

    def load(self) -> None:
        return None

    def analyze(
        self,
        text: str,
        entities: Sequence[str],
        nlp_artifacts: NlpArtifacts,
    ) -> list[RecognizerResult]:
        if entities and "IN_PAN" not in entities:
            return []

        results: list[RecognizerResult] = []
        for pat, is_separated in ((self._COMPACT_RE, False), (self._SEPARATED_RE, True)):
            for m in pat.finditer(text):
                s, e = m.start(), m.end()
                if _adjacent_slash(text, s, e):
                    continue
                compact = re.sub(r"[ -]", "", m.group(0)).upper()
                if len(compact) != 10:
                    continue

                has_ctx = _has_context(text, s, e, _PAN_CONTEXT_RE)
                valid_fourth = compact[3] in _PAN_ENTITY_LETTERS

                if not is_separated and valid_fourth:
                    score = 0.95 if has_ctx else 0.85
                elif has_ctx:
                    score = 0.75
                else:
                    continue

                results.append(
                    _make_result(
                        "IN_PAN",
                        s,
                        e,
                        score,
                        self.name,
                        "Indian Permanent Account Number (PAN)",
                    )
                )
        return results


class IndiaGstinRecognizer(InGstinRecognizer):
    """Hardened Indian GSTIN recognizer supporting state code 38 (Ladakh) and territories."""

    _FULL_PAT = re.compile(
        r"(?<![A-Za-z0-9])(?:0[1-9]|[12]\d|3[0-8]|97|99)[A-Za-z]{3}[ABCFGHJLPTabcfghjlpt][A-Za-z]\d{4}[A-Za-z][1-9A-Za-z]Z[0-9A-Za-z](?![A-Za-z0-9])"
    )

    def analyze(
        self,
        text: str,
        entities: Sequence[str],
        nlp_artifacts: NlpArtifacts,
    ) -> list[RecognizerResult]:
        if entities and "IN_GSTIN" not in entities:
            return []
        results = [r for r in super().analyze(text, entities, nlp_artifacts) if r.score > 0]
        seen = {(r.start, r.end) for r in results}
        for m in self._FULL_PAT.finditer(text):
            span = (m.start(), m.end())
            if span not in seen:
                results.append(
                    _make_result(
                        "IN_GSTIN",
                        span[0],
                        span[1],
                        0.95,
                        self.name,
                        "Validated 15-character Indian GSTIN",
                    )
                )
        return results


class IndiaIfscRecognizer(EntityRecognizer):
    """Detects 11-character Indian Financial System Codes (`XXXX0YYYYYY`)."""

    _COMPACT_RE = re.compile(
        r"(?<![A-Za-z0-9/])[A-Za-z]{4}0[A-Za-z0-9]{6}(?![A-Za-z0-9/])"
    )
    _HYPHEN_RE = re.compile(
        r"(?<![A-Za-z0-9/])[A-Za-z]{4}[ -]0[A-Za-z0-9]{6}(?![A-Za-z0-9/])"
    )

    def __init__(self) -> None:
        super().__init__(
            supported_entities=["IN_IFSC"],
            supported_language="en",
            name="IndiaIfscRecognizer",
        )

    def load(self) -> None:
        return None

    def analyze(
        self,
        text: str,
        entities: Sequence[str],
        nlp_artifacts: NlpArtifacts,
    ) -> list[RecognizerResult]:
        if entities and "IN_IFSC" not in entities:
            return []

        results: list[RecognizerResult] = []
        for pat, is_sep in ((self._COMPACT_RE, False), (self._HYPHEN_RE, True)):
            for m in pat.finditer(text):
                s, e = m.start(), m.end()
                if _adjacent_slash(text, s, e):
                    continue
                compact = re.sub(r"[ -]", "", m.group(0))
                branch_tail = compact[5:]
                digit_count = sum(ch.isdigit() for ch in branch_tail)
                has_ctx = _has_context(text, s, e, _IFSC_CONTEXT_RE)

                if is_sep and not has_ctx:
                    continue
                if digit_count < 2 and not has_ctx:
                    continue

                score = 0.95 if has_ctx else 0.85
                results.append(
                    _make_result("IN_IFSC", s, e, score, self.name, "Indian IFSC branch code")
                )
        return results


class IndiaUpiRecognizer(EntityRecognizer):
    """Detects NPCI UPI Virtual Payment Addresses without colliding with emails or @handles."""

    _VPA_RE = re.compile(
        r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._-]{2,64}@([A-Za-z0-9]{2,32})(?![A-Za-z0-9._-])"
    )

    def __init__(self) -> None:
        super().__init__(
            supported_entities=["IN_UPI_ID"],
            supported_language="en",
            name="IndiaUpiRecognizer",
        )

    def load(self) -> None:
        return None

    def analyze(
        self,
        text: str,
        entities: Sequence[str],
        nlp_artifacts: NlpArtifacts,
    ) -> list[RecognizerResult]:
        if entities and "IN_UPI_ID" not in entities:
            return []

        results: list[RecognizerResult] = []
        for m in self._VPA_RE.finditer(text):
            s, e = m.start(), m.end()
            psp = m.group(1).lower()
            has_ctx = _has_context(text, s, e, _UPI_CONTEXT_RE)
            if psp in _KNOWN_UPI_HANDLES:
                score = 0.95 if has_ctx else 0.90
            elif has_ctx:
                score = 0.70
            else:
                continue
            results.append(
                _make_result("IN_UPI_ID", s, e, score, self.name, "Indian NPCI UPI VPA")
            )
        return results


class IndiaBankAccountRecognizer(EntityRecognizer):
    """Detects context-backed 9-to-18-digit Indian bank account numbers."""

    _ACCT_RE = re.compile(
        rf"{_LEFT_NUM_BOUNDARY}(?:\d{{9,18}}|\d{{2,6}}(?:[- ]\d{{2,6}}){{1,4}}){_RIGHT_NUM_BOUNDARY}"
    )
    _PHONE_PREFIX_RE = re.compile(r"(?:\+91|91)[ -]?$")

    def __init__(self) -> None:
        super().__init__(
            supported_entities=["IN_BANK_ACCOUNT"],
            supported_language="en",
            name="IndiaBankAccountRecognizer",
        )

    def load(self) -> None:
        return None

    def analyze(
        self,
        text: str,
        entities: Sequence[str],
        nlp_artifacts: NlpArtifacts,
    ) -> list[RecognizerResult]:
        if entities and "IN_BANK_ACCOUNT" not in entities:
            return []

        results: list[RecognizerResult] = []
        for m in self._ACCT_RE.finditer(text):
            s, e = m.start(), m.end()
            raw_tok = m.group(0)
            if _adjacent_slash(text, s, e):
                continue
            prefix = text[max(0, s - 12) : s]
            if _CURRENCY_PREFIX_RE.search(prefix) or self._PHONE_PREFIX_RE.search(prefix):
                continue

            digits = _digits_only(raw_tok)
            if not (9 <= len(digits) <= 18) or len(set(digits)) == 1:
                continue

            # Hyphenated tokens like 2026-08-26 only have 8 digits so already excluded,
            # while DD-MM-YYYY etc. remain < 9 digits too.
            has_acct_ctx = _has_context(text, s, e, _ACCOUNT_CONTEXT_RE, window=80)
            if not has_acct_ctx:
                continue

            # Only defer to Aadhaar/Phone recognizers when the number itself is preceded by an
            # Aadhaar/Phone label without an intervening account label (avoid mutual exclusion).
            acct_left = list(_ACCOUNT_CONTEXT_RE.finditer(text[max(0, s - 48) : s]))
            phone_left = list(_PHONE_CONTEXT_RE.finditer(text[max(0, s - 28) : s]))
            aadhaar_left = list(_AADHAAR_CONTEXT_RE.finditer(text[max(0, s - 36) : s]))
            last_acct_pos = max((m.end() - 48 for m in acct_left), default=-999)
            last_phone_pos = max((m.end() - 28 for m in phone_left), default=-999)
            last_aadhaar_pos = max((m.end() - 36 for m in aadhaar_left), default=-999)
            if max(last_phone_pos, last_aadhaar_pos) > last_acct_pos:
                continue

            results.append(
                _make_result(
                    "IN_BANK_ACCOUNT",
                    s,
                    e,
                    0.80,
                    self.name,
                    "Context-validated Indian bank account number",
                )
            )
        return results


class IndiaPhoneRecognizer(EntityRecognizer):
    """Detects Indian mobile and STD landline numbers without RBI circular false positives."""

    _MOBILE_RE = re.compile(
        rf"{_LEFT_NUM_BOUNDARY}(?:\+91[- .]?|91[- .]?|0)?(?:[6-9]\d{{9}}|[6-9]\d{{4}}[- .]\d{{5}}|[6-9]\d{{2}}[- .]\d{{3}}[- .]\d{{4}}|[6-9]\d(?:[- ]\d{{2}}){{4}}|[6-9](?: \d){{9}}){_RIGHT_NUM_BOUNDARY}"
    )
    _LANDLINE_RE = re.compile(
        rf"{_LEFT_NUM_BOUNDARY}(?:\(0(?:11|20|22|33|40|44|79|80|[1-9]\d{{1,2}})\)[ \t]*[- ]?[ \t]*|0(?:11|20|22|33|40|44|79|80|[1-9]\d{{1,2}})(?:[ \t]*-[ \t]*|[ \t]+)?)(?:\d{{3,4}}[- ]\d{{4}}|\d{{6,8}}){_RIGHT_NUM_BOUNDARY}"
    )

    def __init__(self) -> None:
        super().__init__(
            supported_entities=["IN_PHONE"],
            supported_language="en",
            name="IndiaPhoneRecognizer",
        )

    def load(self) -> None:
        return None

    def analyze(
        self,
        text: str,
        entities: Sequence[str],
        nlp_artifacts: NlpArtifacts,
    ) -> list[RecognizerResult]:
        if entities and "IN_PHONE" not in entities:
            return []

        results: list[RecognizerResult] = []
        seen_spans: set[tuple[int, int]] = set()

        for pat, is_landline in ((self._MOBILE_RE, False), (self._LANDLINE_RE, True)):
            for m in pat.finditer(text):
                s, e = m.start(), m.end()
                if (s, e) in seen_spans:
                    continue
                if _adjacent_slash(text, s, e) or "/" in m.group(0):
                    continue
                prefix = text[max(0, s - 12) : s]
                if _CURRENCY_PREFIX_RE.search(prefix):
                    continue
                # Let IndiaBankAccountRecognizer own 10-digit numbers directly labeled as accounts.
                if _has_left_context(text, s, _ACCOUNT_CONTEXT_RE, window=28) and not _has_left_context(
                    text, s, _PHONE_CONTEXT_RE, window=28
                ):
                    continue

                raw_tok = m.group(0)
                digits = _digits_only(raw_tok)
                if len(set(digits)) == 1:
                    continue

                has_ctx = _has_context(text, s, e, _PHONE_CONTEXT_RE)
                if is_landline:
                    # Require separator or phone context on landlines so bare 10-digit numbers aren't confused.
                    if not (10 <= len(digits) <= 11):
                        continue
                    if "-" not in raw_tok and " " not in raw_tok and "(" not in raw_tok and not has_ctx:
                        continue
                    score = 0.80 if has_ctx else 0.70
                else:
                    try:
                        parsed = phonenumbers.parse(raw_tok, "IN")
                    except phonenumbers.NumberParseException:
                        continue
                    if not phonenumbers.is_valid_number(parsed):
                        continue
                    explicit_prefix = raw_tok.startswith(("+", "91", "0"))
                    score = 0.90 if (has_ctx or explicit_prefix) else 0.75

                seen_spans.add((s, e))
                results.append(
                    _make_result("IN_PHONE", s, e, score, self.name, "Validated Indian telephone number")
                )
        return results


class IndiaPassportRecognizer(EntityRecognizer):
    """Detects 8-character Indian passports near passport/OVD context."""

    _PASSPORT_RE = re.compile(
        r"(?<![A-Za-z0-9/])[A-PR-WYa-pr-wy][1-9]\d\s?\d{4}[1-9](?![A-Za-z0-9/])"
    )

    def __init__(self) -> None:
        super().__init__(
            supported_entities=["IN_PASSPORT"],
            supported_language="en",
            name="IndiaPassportRecognizer",
        )

    def load(self) -> None:
        return None

    def analyze(
        self,
        text: str,
        entities: Sequence[str],
        nlp_artifacts: NlpArtifacts,
    ) -> list[RecognizerResult]:
        if entities and "IN_PASSPORT" not in entities:
            return []

        results: list[RecognizerResult] = []
        for m in self._PASSPORT_RE.finditer(text):
            s, e = m.start(), m.end()
            if _adjacent_slash(text, s, e) or not _has_context(text, s, e, _PASSPORT_CONTEXT_RE):
                continue
            results.append(
                _make_result(
                    "IN_PASSPORT",
                    s,
                    e,
                    0.75,
                    self.name,
                    "Context-validated Indian Passport number",
                )
            )
        return results


class IndiaVoterIdRecognizer(EntityRecognizer):
    """Detects 10-character ECI EPIC / Voter IDs (`AAA9999999`)."""

    _EPIC_RE = re.compile(r"(?<![A-Za-z0-9/-])[A-Za-z]{3}\d{7}(?![A-Za-z0-9/-])")

    def __init__(self) -> None:
        super().__init__(
            supported_entities=["IN_VOTER_ID"],
            supported_language="en",
            name="IndiaVoterIdRecognizer",
        )

    def load(self) -> None:
        return None

    def analyze(
        self,
        text: str,
        entities: Sequence[str],
        nlp_artifacts: NlpArtifacts,
    ) -> list[RecognizerResult]:
        if entities and "IN_VOTER_ID" not in entities:
            return []

        results: list[RecognizerResult] = []
        for m in self._EPIC_RE.finditer(text):
            s, e = m.start(), m.end()
            has_ctx = _has_context(text, s, e, _VOTER_CONTEXT_RE)
            score = 0.85 if has_ctx else 0.55
            results.append(
                _make_result(
                    "IN_VOTER_ID",
                    s,
                    e,
                    score,
                    self.name,
                    "Indian Election Commission EPIC / Voter ID",
                )
            )
        return results


def build_india_recognizers() -> list[EntityRecognizer]:
    """Return the complete ordered recognizer list for Indian KYC and DPDP PII."""
    return [
        IndiaAadhaarRecognizer(),
        IndiaGstinRecognizer(supported_entity="IN_GSTIN"),
        IndiaPanRecognizer(),
        IndiaIfscRecognizer(),
        IndiaUpiRecognizer(),
        IndiaBankAccountRecognizer(),
        IndiaPhoneRecognizer(),
        IndiaPassportRecognizer(),
        IndiaVoterIdRecognizer(),
        OfflineEmailRecognizer(supported_entity="EMAIL_ADDRESS"),
    ]
