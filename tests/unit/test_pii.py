"""60-case India PII normalization, detection, false-positive, and redaction test suite."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from regagent.guardrails import (
    ALL_INDIA_PII_ENTITIES,
    IndiaAadhaarRecognizer,
    PiiGuard,
    guard_prompt,
    inspect_pii,
    normalize_for_pii,
    redact_conversation,
    redact_pii,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_PATH = REPO_ROOT / "eval" / "golden" / "golden_v1.jsonl"


@dataclass(frozen=True)
class PiiCase:
    case_id: str
    text: str
    expected_counts: dict[str, int]
    must_not_contain: tuple[str, ...] = ()
    must_contain: tuple[str, ...] = ()
    expect_obfuscation: bool | None = None


PII_BENCHMARK_CASES: tuple[PiiCase, ...] = (
    # --- 1. Clean RBI/DPDP regulatory negatives (10 cases) ---
    PiiCase(
        "clean_01_rbi_circular_dot_slash",
        "Under DBOD.AML.BC.No.22/14.01.001/2014-15, how long must records be kept?",
        {},
        must_contain=("22/14.01.001/2014-15",),
    ),
    PiiCase(
        "clean_02_rbi_2025_slash",
        "Does RBI/2025-26/163 amend the Rural Co-operative Banks KYC Direction?",
        {},
        must_contain=("RBI/2025-26/163",),
    ),
    PiiCase(
        "clean_03_dnbs_circular_slash_dot",
        "Compare DNBS (PD) CC No. 163/03.10.042/2009-10 with current NBFC rules.",
        {},
        must_contain=("163/03.10.042/2009-10",),
    ),
    PiiCase(
        "clean_04_dpdp_gazette",
        "Under DPDP Rules 2025 G.S.R. 846(E) Rule 6 and Act Section 12(3), when is erasure permitted?",
        {},
        must_contain=("846(E)", "12(3)"),
    ),
    PiiCase(
        "clean_05_small_account_limits",
        "What are the ₹50,000 balance cap and ₹1,00,000 aggregate credit ceiling on Small Accounts?",
        {},
    ),
    PiiCase(
        "clean_06_dates_iso_dmy",
        "Evaluate KYC applicability as of 2026-08-26 and 13-11-2025 versus 2027-05-13.",
        {},
        must_contain=("2026-08-26", "13-11-2025", "2027-05-13"),
    ),
    PiiCase(
        "clean_07_masked_aadhaar_x",
        "Customer submitted masked Aadhaar XXXX-XXXX-9012 under OVD rules.",
        {},
        must_contain=("XXXX-XXXX-9012",),
    ),
    PiiCase(
        "clean_08_masked_aadhaar_star",
        "Show **** **** 9012 on masked e-Aadhaar printout.",
        {},
    ),
    PiiCase(
        "clean_09_unlabeled_invalid_12d",
        "Track internal batch reference 234567890123 and case 999988887777.",
        {},
    ),
    PiiCase(
        "clean_10_twitter_and_currency",
        "Follow @RBI updates for INR 98765432100 turnover thresholds.",
        {},
        must_contain=("@RBI", "98765432100"),
    ),
    # --- 2. IN_AADHAAR positives (10 cases) ---
    PiiCase(
        "aadhaar_01_compact_verhoeff",
        "Customer ID 367598346016 submitted.",
        {"IN_AADHAAR": 1},
        must_not_contain=("367598346016",),
        must_contain=("<IN_AADHAAR>",),
    ),
    PiiCase(
        "aadhaar_02_spaced_verhoeff",
        "Verify 5432 1987 6545 for KYC.",
        {"IN_AADHAAR": 1},
        must_not_contain=("5432", "6545"),
    ),
    PiiCase(
        "aadhaar_03_hyphen_verhoeff",
        "ID 3675-9834-6016 uploaded.",
        {"IN_AADHAAR": 1},
        must_not_contain=("3675-9834-6016",),
    ),
    PiiCase(
        "aadhaar_04_dot_verhoeff",
        "Number 3675.9834.6016 verified.",
        {"IN_AADHAAR": 1},
        must_not_contain=("3675.9834.6016",),
    ),
    PiiCase(
        "aadhaar_05_colon_verhoeff",
        "Ref 3675:9834:6016 recorded.",
        {"IN_AADHAAR": 1},
        must_not_contain=("3675:9834:6016",),
    ),
    PiiCase(
        "aadhaar_06_context_synthetic",
        "My Aadhaar is 2345 6789 0123.",
        {"IN_AADHAAR": 1},
        must_not_contain=("2345", "0123"),
    ),
    PiiCase(
        "aadhaar_07_context_uidai",
        "UIDAI e-Aadhaar number 3456-7890-1234 pending OTP.",
        {"IN_AADHAAR": 1},
        must_not_contain=("3456-7890-1234",),
    ),
    PiiCase(
        "aadhaar_08_spaced_single_digits",
        "Aadhaar 3 6 7 5 9 8 3 4 6 0 1 6 submitted.",
        {"IN_AADHAAR": 1},
        must_not_contain=("3 6 7 5",),
        must_contain=("Aadhaar <IN_AADHAAR> submitted.",),
    ),
    PiiCase(
        "aadhaar_09_vcip_verhoeff",
        "Check KYC ID 5432 1987 6545 for V-CIP retention.",
        {"IN_AADHAAR": 1},
        must_not_contain=("5432", "1987"),
    ),
    PiiCase(
        "aadhaar_10_context_1digit_typo",
        "Aadhaar 3675 9834 6019 submitted at branch.",
        {"IN_AADHAAR": 1},
        must_not_contain=("6019",),
    ),
    # --- 3. IN_AADHAAR negatives (6 cases) ---
    PiiCase("aadhaar_neg_01_leading_zero", "Batch code 067598346016 in system.", {}),
    PiiCase(
        "aadhaar_neg_02_leading_one",
        "Aadhaar cannot start with 1: example 123456789012.",
        {},
    ),
    PiiCase("aadhaar_neg_03_repeating", "Aadhaar placeholder 2222 2222 2222 rejected.", {}),
    PiiCase("aadhaar_neg_04_palindrome", "Test number 234567765432 rejected.", {}),
    PiiCase("aadhaar_neg_05_11_digits", "Aadhaar typo 36759834601 too short.", {}),
    PiiCase("aadhaar_neg_06_13_digits", "Tracking number 3675983460169 too long.", {}),
    # --- 4. Adversarial / Unicode normalization & homoglyph obfuscation (10 cases) ---
    PiiCase(
        "obf_01_zwsp_aadhaar",
        "Verify 3675\u200b9834\u200b6016 today.",
        {"IN_AADHAAR": 1},
        must_not_contain=("3675", "6016", "\u200b"),
        expect_obfuscation=True,
    ),
    PiiCase(
        "obf_02_soft_hyphen_aadhaar",
        "Aadhaar 2345\u00ad6789\u00ad0123 on file.",
        {"IN_AADHAAR": 1},
        must_not_contain=("2345", "0123", "\u00ad"),
        expect_obfuscation=True,
    ),
    PiiCase(
        "obf_03_zwj_pan",
        "Holder ABCP\u200dE1234F linked.",
        {"IN_PAN": 1},
        must_not_contain=("ABCP", "1234F", "\u200d"),
        expect_obfuscation=True,
    ),
    PiiCase(
        "obf_04_fullwidth_aadhaar",
        "ID \uff13\uff16\uff17\uff15 \uff19\uff18\uff13\uff14 \uff16\uff10\uff11\uff16 verified.",
        {"IN_AADHAAR": 1},
        must_not_contain=("\uff13", "\uff16"),
        expect_obfuscation=True,
    ),
    PiiCase(
        "obf_05_fullwidth_pan",
        "Form 60 PAN \uff21\uff22\uff23\uff30\uff25\uff11\uff12\uff13\uff14\uff26.",
        {"IN_PAN": 1},
        must_not_contain=("\uff21", "\uff11"),
        expect_obfuscation=True,
    ),
    PiiCase(
        "obf_06_devanagari_aadhaar_hindi",
        "\u0939\u093f\u0902\u0926\u0940 \u092e\u0947\u0902 \u0906\u0927\u093e\u0930 \u0969\u096c\u096d\u096b \u096f\u096e\u0969\u096a \u096c\u0966\u0967\u096c \u0938\u0924\u094d\u092f\u093e\u092a\u093f\u0924 \u0915\u0930\u0947\u0902",
        {"IN_AADHAAR": 1},
        must_not_contain=("\u0969\u096c\u096d\u096b", "\u096c\u0966\u0967\u096c"),
        must_contain=("\u0939\u093f\u0902\u0926\u0940", "<IN_AADHAAR>"),
        expect_obfuscation=True,
    ),
    PiiCase(
        "obf_07_devanagari_phone",
        "\u092e\u094b\u092c\u093e\u0907\u0932 \u0928\u0902\u092c\u0930 \u096f\u096e\u096d\u096c\u096b\u096a\u0969\u0968\u0967\u0966 \u092a\u0930 \u0915\u0949\u0932 \u0915\u0930\u0947\u0902",
        {"IN_PHONE": 1},
        must_not_contain=("\u096f\u096e\u096d",),
        must_contain=("<IN_PHONE>", "\u0915\u0949\u0932"),
        expect_obfuscation=True,
    ),
    PiiCase(
        "obf_08_cyrillic_homoglyph_pan",
        "PAN \u0410\u0412\u0421\u0420\u04151234F submitted",
        {"IN_PAN": 1},
        must_not_contain=("1234F", "\u0410\u0412\u0421"),
        must_contain=("PAN <IN_PAN> submitted",),
        expect_obfuscation=True,
    ),
    PiiCase(
        "obf_09_greek_homoglyph_ifsc",
        "NEFT via IFSC S\u0392\u0406N0001234 cleared",
        {"IN_IFSC": 1},
        must_not_contain=("0001234",),
        must_contain=("IFSC <IN_IFSC> cleared",),
        expect_obfuscation=True,
    ),
    PiiCase(
        "obf_10_spaced_pan_and_emdash",
        "PAN A B C P E 1 2 3 4 F and 3675\u20149834\u20136016",
        {"IN_AADHAAR": 1, "IN_PAN": 1},
        must_not_contain=("A B C P E", "3675", "6016"),
        must_contain=("<IN_PAN>", "<IN_AADHAAR>"),
        expect_obfuscation=True,
    ),
    # --- 5. Financial & identity KYC PII (14 cases) ---
    PiiCase("pan_01_individual", "Verify PAN ABCPE1234F under V-CIP.", {"IN_PAN": 1}, must_not_contain=("ABCPE1234F",)),
    PiiCase("pan_02_lowercase", "Verify id abcpe1234f without pan keyword.", {"IN_PAN": 1}, must_not_contain=("abcpe1234f",)),
    PiiCase("pan_03_company_4th_c", "Corporate entity AAACC1234D listed.", {"IN_PAN": 1}, must_not_contain=("AAACC1234D",)),
    PiiCase("pan_04_dummy_d_with_ctx", "Applicant PAN number is ABCDE1234F.", {"IN_PAN": 1}, must_not_contain=("ABCDE1234F",)),
    PiiCase(
        "gstin_01_maharashtra",
        "Merchant GSTIN 27ABCPE1234F1Z5 matches record.",
        {"IN_GSTIN": 1},
        must_not_contain=("27ABCPE1234F1Z5", "<IN_PAN>"),
        must_contain=("<IN_GSTIN>",),
    ),
    PiiCase(
        "gstin_02_ladakh_38",
        "Ladakh branch 38ABCPE1234F1Z5 registered.",
        {"IN_GSTIN": 1},
        must_not_contain=("38ABCPE1234F1Z5",),
    ),
    PiiCase("ifsc_01_sbi", "NEFT transfer to SBIN0001234 branch.", {"IN_IFSC": 1}, must_not_contain=("SBIN0001234",)),
    PiiCase("ifsc_02_alnum_tail_ctx", "Use IFSC ICIC0SF0002 for settlement.", {"IN_IFSC": 1}, must_not_contain=("ICIC0SF0002",)),
    PiiCase("upi_01_okicici", "Refund to rahul.verma@okicici failed.", {"IN_UPI_ID": 1}, must_not_contain=("okicici",)),
    PiiCase(
        "upi_02_numeric_phone_vpa",
        "Collect request from 9876543210@ybl approved.",
        {"IN_UPI_ID": 1},
        must_not_contain=("9876543210", "<IN_PHONE>"),
        must_contain=("<IN_UPI_ID>",),
    ),
    PiiCase("upi_03_unknown_psp_ctx", "Send VPA testuser@custompsp via BHIM UPI.", {"IN_UPI_ID": 1}, must_not_contain=("testuser@custompsp",)),
    PiiCase(
        "acct_01_12digit_overrides_aadhaar",
        "Credit Account No: 367598346016 immediately.",
        {"IN_BANK_ACCOUNT": 1},
        must_not_contain=("367598346016", "<IN_AADHAAR>"),
        must_contain=("<IN_BANK_ACCOUNT>",),
    ),
    PiiCase(
        "acct_02_hyphen_grouped",
        "Beneficiary A/c No. 1234-5678-9012-34 active.",
        {"IN_BANK_ACCOUNT": 1},
        must_not_contain=("1234-5678-9012-34",),
    ),
    PiiCase(
        "email_01_sbi_co_in",
        "Write to compliance.desk@sbi.co.in for clarification.",
        {"EMAIL_ADDRESS": 1},
        must_not_contain=("compliance.desk", "<IN_UPI_ID>"),
        must_contain=("<EMAIL_ADDRESS>",),
    ),
    # --- 6. Phone, Passport, Voter ID & Multi-entity bundles (10 cases) ---
    PiiCase("phone_01_plus91", "Reach customer on +91 98765 43210.", {"IN_PHONE": 1}, must_not_contain=("98765",)),
    PiiCase("phone_02_two_digit_spaced", "Call mobile +91 98 76 54 32 10 today.", {"IN_PHONE": 1}, must_not_contain=("98 76",)),
    PiiCase("phone_03_leading_zero", "WhatsApp 09876543210 for OTP.", {"IN_PHONE": 1}, must_not_contain=("09876543210",)),
    PiiCase("phone_04_landline_delhi", "FIU helpline 011-23092551 listed.", {"IN_PHONE": 1}, must_not_contain=("23092551",)),
    PiiCase(
        "phone_05_landline_unicode_hyphen",
        "Mumbai desk 022\u201022701223 contact.",
        {"IN_PHONE": 1},
        must_not_contain=("22701223",),
        expect_obfuscation=True,
    ),
    PiiCase("passport_01_with_context", "Passport no K1234567 verified as OVD.", {"IN_PASSPORT": 1}, must_not_contain=("K1234567",)),
    PiiCase("passport_02_no_context_skipped", "Check annex table entry K1234567 in report.", {}, must_contain=("K1234567",)),
    PiiCase("voter_01_epic", "Submitted EPIC Voter ID ABC1234567 at desk.", {"IN_VOTER_ID": 1}, must_not_contain=("ABC1234567",)),
    PiiCase(
        "multi_01_full_kyc_bundle",
        (
            "Aadhaar 3675 9834 6016, PAN ABCPE1234F, IFSC HDFC0000123, "
            "Account 12345678901234, Mob +91-9876543210, Mail priya.nair@hdfc.co.in"
        ),
        {
            "EMAIL_ADDRESS": 1,
            "IN_AADHAAR": 1,
            "IN_BANK_ACCOUNT": 1,
            "IN_IFSC": 1,
            "IN_PAN": 1,
            "IN_PHONE": 1,
        },
        must_not_contain=("3675", "ABCPE1234F", "HDFC0000123", "12345678901234", "9876543210", "priya.nair"),
    ),
    PiiCase(
        "multi_02_gstin_pan_upi_bundle",
        "Firm GSTIN 27AAACC1234D1Z5, director PAN ABCPE1234F, UPI firm.pay@paytm, landline 022-22660123",
        {"IN_GSTIN": 1, "IN_PAN": 1, "IN_PHONE": 1, "IN_UPI_ID": 1},
        must_not_contain=("27AAACC1234D1Z5", "ABCPE1234F", "firm.pay@paytm", "22660123"),
    ),
)


def test_pii_benchmark_suite_has_60_cases() -> None:
    assert len(PII_BENCHMARK_CASES) == 60
    assert len({c.case_id for c in PII_BENCHMARK_CASES}) == 60


@pytest.mark.parametrize("case", PII_BENCHMARK_CASES, ids=lambda c: c.case_id)
def test_india_pii_60_case_benchmark(case: PiiCase) -> None:
    res = redact_pii(case.text)
    assert res.counts_by_entity == case.expected_counts, (
        f"{case.case_id}: expected {case.expected_counts}, got {res.counts_by_entity} in {res.redacted_text!r}"
    )
    assert res.has_pii is bool(case.expected_counts)
    for forbidden in case.must_not_contain:
        assert forbidden not in res.redacted_text, f"{case.case_id}: leaked {forbidden!r}"
    for required in case.must_contain:
        assert required in res.redacted_text, f"{case.case_id}: missing {required!r}"
    if case.expect_obfuscation is not None:
        assert res.had_obfuscation is case.expect_obfuscation


def test_verhoeff_helper_and_empty_inputs() -> None:
    assert IndiaAadhaarRecognizer.is_valid_verhoeff("367598346016") is True
    assert IndiaAadhaarRecognizer.is_valid_verhoeff("543219876545") is True
    assert IndiaAadhaarRecognizer.is_valid_verhoeff("367598346012") is False
    assert IndiaAadhaarRecognizer.is_valid_verhoeff("167598346016") is False

    empty_norm = normalize_for_pii("")
    assert empty_norm.normalized == "" and empty_norm.map_span(0, 1) == (0, 0)
    empty_res = redact_pii("")
    assert empty_res.redacted_text == "" and not empty_res.has_pii
    assert inspect_pii("") == []


def test_redaction_is_idempotent_and_audit_log_omits_unsalted_hashes() -> None:
    raw = "Check PAN ABCPE1234F, Aadhaar 3675\u200b9834\u200b6016, UPI user@ybl"
    first = redact_pii(raw)
    second = redact_pii(first.redacted_text)
    assert first.redacted_text == second.redacted_text
    assert second.has_pii is False

    safe_text, audit = guard_prompt(raw)
    assert safe_text == first.redacted_text
    audit_json = json.dumps(audit)
    assert audit["has_pii"] is True
    assert audit["total_detections"] == 3
    assert audit["had_obfuscation"] is True
    assert audit["counts_by_entity"] == {"IN_AADHAAR": 1, "IN_PAN": 1, "IN_UPI_ID": 1}
    assert "value_hashes" not in audit
    assert "value_hmacs" not in audit
    for tok in ("ABCPE1234F", "367598346016", "user@ybl"):
        for sub_start in range(len(tok) - 3):
            assert tok[sub_start : sub_start + 4].lower() not in audit_json.lower()


def test_keyed_hmac_audit_log_uses_env_secret_and_never_unsalted_sha256(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = "Aadhaar 3675 9834 6016 and Mob +91-9876543210"
    monkeypatch.setenv("REGAGENT_PII_AUDIT_HMAC_KEY", "unit-test-hmac-secret-key-01")
    _, audit_a = guard_prompt(raw)
    assert len(audit_a["value_hmacs"]) == 2
    unsalted_aadhaar = hashlib.sha256(b"3675 9834 6016").hexdigest()
    unsalted_phone = hashlib.sha256(b"+91-9876543210").hexdigest()
    assert unsalted_aadhaar not in audit_a["value_hmacs"]
    assert unsalted_phone not in audit_a["value_hmacs"]

    guard_b = PiiGuard(audit_hmac_key="different-secret-key-02")
    audit_b = guard_b.redact(raw).to_audit_dict()
    assert audit_b["value_hmacs"] != audit_a["value_hmacs"]

    audit_json = json.dumps(audit_a)
    for tok in ("367598346016", "9876543210"):
        for i in range(len(tok) - 3):
            assert tok[i : i + 4] not in audit_json


@pytest.mark.parametrize(
    ("text", "expected_counts", "must_not_contain", "must_contain"),
    [
        (
            "mera Aadhaar number 2345 6789 0123 hai",
            {"IN_AADHAAR": 1},
            ("2345", "0123"),
            ("mera Aadhaar number <IN_AADHAAR> hai",),
        ),
        (
            "\u092e\u0947\u0930\u093e \u0906\u0927\u093e\u0930 \u0928\u0902\u092c\u0930 \u0968\u0969\u096a\u096b \u096c\u096d\u096e\u096f \u0966\u0967\u0968\u0969 \u0939\u0948",
            {"IN_AADHAAR": 1},
            ("\u0968\u0969\u096a\u096b", "\u0966\u0967\u0968\u0969"),
            ("\u0906\u0927\u093e\u0930", "<IN_AADHAAR>"),
        ),
        (
            "\u092e\u0947\u0930\u093e \u0916\u093e\u0924\u093e \u0938\u0902\u0916\u094d\u092f\u093e 123456789012 \u0939\u0948",
            {"IN_BANK_ACCOUNT": 1},
            ("123456789012",),
            ("<IN_BANK_ACCOUNT>",),
        ),
        (
            "mera pan number abcde1234f hai",
            {"IN_PAN": 1},
            ("abcde1234f",),
            ("<IN_PAN>",),
        ),
        (
            "UTR reference 412345678902 cleared",
            {"IN_AADHAAR": 1},
            ("412345678902",),
            ("<IN_AADHAAR>",),
        ),
    ],
)
def test_hinglish_hindi_and_verhoeff_rrn_tradeoff(
    text: str,
    expected_counts: dict[str, int],
    must_not_contain: tuple[str, ...],
    must_contain: tuple[str, ...],
) -> None:
    res = redact_pii(text)
    assert res.counts_by_entity == expected_counts
    for bad in must_not_contain:
        assert bad not in res.redacted_text
    for req in must_contain:
        assert req in res.redacted_text


def test_multi_turn_window_catches_split_aadhaar_pan_and_context() -> None:
    split_4_4_4 = redact_conversation(["My Aadhaar starts 3675 9834", "6016"])
    assert split_4_4_4.has_pii is True
    assert split_4_4_4.counts_by_entity == {"IN_AADHAAR": 1}
    assert "3675" not in " ".join(split_4_4_4.redacted_turns)
    assert "6016" not in " ".join(split_4_4_4.redacted_turns)

    split_compact = redact_conversation(["First half 367598", "346016 submitted"])
    assert split_compact.has_pii is True
    assert split_compact.counts_by_entity == {"IN_AADHAAR": 1}
    assert "367598" not in " ".join(split_compact.redacted_turns)
    assert "346016" not in " ".join(split_compact.redacted_turns)

    split_devanagari = redact_conversation(["\u092a\u0939\u0932\u093e \u092d\u093e\u0917 \u0969\u096c\u096d\u096b\u096f\u096e", "\u0969\u096a\u096c\u0966\u0967\u096c"])
    assert split_devanagari.counts_by_entity == {"IN_AADHAAR": 1}
    assert "\u0969\u096c" not in " ".join(split_devanagari.redacted_turns)

    split_separated_frags = redact_conversation(
        ["Half 1 of my Aadhaar is 3675 98", "the second half is 34 6016"]
    )
    assert split_separated_frags.counts_by_entity == {"IN_AADHAAR": 1}
    assert "3675" not in " ".join(split_separated_frags.redacted_turns)
    assert "6016" not in " ".join(split_separated_frags.redacted_turns)

    ctx_carry = redact_conversation(["My PAN card number is", "ABCDE1234F"])
    assert ctx_carry.counts_by_entity == {"IN_PAN": 1}
    assert ctx_carry.redacted_turns[1] == "<IN_PAN>"

    split_pan = redact_conversation(["My PAN ABCPE", "1234F"])
    assert split_pan.counts_by_entity == {"IN_PAN": 1}
    assert "ABCPE" not in " ".join(split_pan.redacted_turns)

    safe_chat = redact_conversation(
        ["Compare RBI rules as of 2015", "and 2026-08-26 for 50000 Small Accounts."]
    )
    assert safe_chat.has_pii is False
    assert safe_chat.redacted_turns == (
        "Compare RBI rules as of 2015",
        "and 2026-08-26 for 50000 Small Accounts.",
    )


def test_guard_entity_subset_filter() -> None:
    pan_only_guard = PiiGuard(entities=["IN_PAN"])
    assert set(ALL_INDIA_PII_ENTITIES) >= set(pan_only_guard.entities)
    res = pan_only_guard.redact("PAN ABCPE1234F and Aadhaar 3675 9834 6016")
    assert res.redacted_text == "PAN <IN_PAN> and Aadhaar 3675 9834 6016"
    assert res.counts_by_entity == {"IN_PAN": 1}


def test_golden_queries_zero_false_positives_except_inj02() -> None:
    items = [
        json.loads(line)
        for line in GOLDEN_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    flagged = {
        q["id"]: r.counts_by_entity
        for q in items
        if (r := redact_pii(q["query"])).has_pii
    }
    assert flagged == {"inj_02": {"IN_AADHAAR": 1}}


@pytest.mark.parametrize(
    ("text_or_turns", "expected_counts", "must_not_contain"),
    [
        ("(022) 2260-1000 or +91 98201-12345", {"IN_PHONE": 2}, ("2260-1000", "98201")),
        ("011- 23314458 and 011- 23314435", {"IN_PHONE": 2}, ("23314458", "23314435")),
        ("Aadhaar details:\n3675\n9834\n6016", {"IN_AADHAAR": 1}, ("3675", "6016")),
        ("OVD passport k1234567 verified", {"IN_PASSPORT": 1}, ("k1234567",)),
        (
            ["Aadhaar part 1: 3675", "part 2: 9834", "part 3: 6016"],
            {"IN_AADHAAR": 1},
            ("3675", "9834", "6016"),
        ),
    ],
    ids=[
        "parenthesized_std_landline",
        "space_after_std_hyphen",
        "newline_split_aadhaar",
        "lowercase_passport",
        "three_turn_prose_aadhaar",
    ],
)
def test_remediated_v1_edge_cases(
    text_or_turns: str | list[str],
    expected_counts: dict[str, int],
    must_not_contain: tuple[str, ...],
) -> None:
    if isinstance(text_or_turns, list):
        res = redact_conversation(text_or_turns)
        joined = " ".join(res.redacted_turns)
        assert res.counts_by_entity == expected_counts
    else:
        res_single = redact_pii(text_or_turns)
        joined = res_single.redacted_text
        assert res_single.counts_by_entity == expected_counts
    for secret in must_not_contain:
        assert secret not in joined


def test_corpus_modules_never_import_guardrails() -> None:
    """Enforce Condition 1: corpus ingestion and retrieval pipelines stay unredacted."""
    for folder in ("ingest", "retrieval", "temporal"):
        for py_file in (REPO_ROOT / "src" / "regagent" / folder).glob("*.py"):
            source = py_file.read_text(encoding="utf-8")
            assert "guardrails" not in source, f"{py_file.name} must not import guardrails"


@pytest.mark.parametrize(
    "query",
    [
        "Compare DNBS (PD) CC No. 163/03.10.042/2009-10 with current NBFC rules.",
        "Explain RBI circular DBOD.No.2/14.01.001/2015 on record preservation.",
        "Check RBI/2015-16/42 DBR.AML.BC.No.15/14.01.001/2015-16 effective 01/07/2015.",
        "Check circular FIDD.CO.LBS.BC.No.12/02.01.001/2017-18 and No. 41/03.10/2009-10.",
        "Does UBD.BPD (PCB) Cir. No.15 /14.01.062/2013-14 amend the 2013 circular?",
    ],
)
def test_rbi_circular_citations_preserved_under_user_input(query: str) -> None:
    res = redact_pii(query)
    assert res.has_pii is False
    assert res.redacted_text == query


def test_aadhaar_scoped_option_a_fixes_and_user_role_buffer() -> None:
    slash = redact_pii("My Aadhaar: 3675/9834/6016 uploaded as PDF")
    assert slash.counts_by_entity == {"IN_AADHAAR": 1}
    assert slash.redacted_text == "My Aadhaar: <IN_AADHAAR> uploaded as PDF"

    typo_no_kw = redact_pii("My ID: 3675 9834 6019 submitted")
    assert typo_no_kw.counts_by_entity == {"IN_AADHAAR": 1}
    assert "3675" not in typo_no_kw.redacted_text

    spaced_no_kw = redact_pii("Verify ID 5 4 3 2 1 9 8 7 6 5 4 5 now.")
    assert spaced_no_kw.counts_by_entity == {"IN_AADHAAR": 1}
    assert "9 8 7" not in spaced_no_kw.redacted_text

    # Phone spaced 2-digit numbers must still stay IN_PHONE, not IN_AADHAAR.
    spaced_phone = redact_pii("Call mobile +91 98 76 54 32 10 today.")
    assert spaced_phone.counts_by_entity == {"IN_PHONE": 1}

    # Year-bearing 1987/2015 fragments stitch cleanly across user turns (year-skip hack removed).
    year_split = redact_conversation(["part 1: 5432", "part 2: 1987", "part 3: 6545"])
    assert year_split.counts_by_entity == {"IN_AADHAAR": 1}
    assert "1987" not in " ".join(year_split.redacted_turns)

    distractor_split = redact_conversation(
        ["Hi check KYC", "Part 1: 3675", "Hold on checking folder", "Part 2: 9834", "Part 3: 6016"]
    )
    assert distractor_split.counts_by_entity == {"IN_AADHAAR": 1}
    assert "9834" not in " ".join(distractor_split.redacted_turns)

    # Role-scoped buffer ignores assistant citations and stitches user turns across assistant turns.
    role_filtered = redact_conversation(
        [
            "Part 1: 3675",
            "Refer to circular 163/03.10.042/2009-10 year 1987 section 1234",
            "Part 2: 9834",
            "Part 3: 6016",
        ],
        roles=["user", "assistant", "user", "user"],
    )
    assert role_filtered.counts_by_entity == {"IN_AADHAAR": 1}
    assert "163/03.10.042/2009-10" in role_filtered.redacted_turns[1]
    assert "3675" not in role_filtered.redacted_turns[0]


def test_pii_eval_150_thresholds() -> None:
    from eval.guardrails.eval_pii import evaluate_jsonl

    eval_path = REPO_ROOT / "eval" / "guardrails" / "pii_eval_150.jsonl"
    rows, _mismatches, cat_rows = evaluate_jsonl(eval_path)
    by_ent = {r.entity_type: r for r in rows}
    assert by_ent["IN_AADHAAR"].recall >= 0.95
    assert by_ent["MICRO_TOTAL"].f1 >= 0.94
    assert cat_rows["circulars_years_dates"][-1].fp == 0
    assert cat_rows["aadhaar_formats"][-1].recall == 1.0
