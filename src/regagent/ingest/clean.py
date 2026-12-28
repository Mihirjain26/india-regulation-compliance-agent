"""Pure cleaning functions for Vaquill regulator chunks. No I/O, no network."""
import re

import pandas as pd

YEAR_MIN, YEAR_MAX = 1935, 2030  # RBI founded 1935; forward headroom past snapshot v2026.08

# Two-line header, blank line, body. The second line is the dataset's own truncated
# lead-in (chapter + section + first words), so we keep it separately as ctx_line.
_TWO_LINE = re.compile(r"\A(Act: [^\n]*)\n([^\n]*)\n\n(.*)\Z", re.DOTALL)
_PICTURE_NOISE = re.compile(r"\*{0,2}==>\s*picture.*?omitted\s*<==\*{0,2}", re.IGNORECASE | re.DOTALL)
_UPDATED_AS_ON = r"Updated as on ([A-Za-z]+ \d{1,2}, \d{4})"
_ACT_REF = r"\(Act (RBI/[^)]*?) of (\d{4})\)"


def split_header_body(text: object) -> tuple[str, str, str]:
    """Return (act_line, ctx_line, body). Never raises; unknown shapes fall back safely."""
    if not isinstance(text, str):
        return "", "", ""
    m = _TWO_LINE.match(text)
    if m:
        return m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
    if text.startswith("Act:"):
        act, _, rest = text.partition("\n")
        return act.strip(), "", rest.strip()
    return "", "", text.strip()


def clean_body(body: str) -> str:
    """Remove parser noise only. Wording is never changed."""
    body = _PICTURE_NOISE.sub("", body)
    body = re.sub(r"^#{1,6}\s*", "", body, flags=re.MULTILINE)  # markdown heading marks
    body = body.replace("**", "")
    body = re.sub(r"[ \t]+\n", "\n", body)
    return re.sub(r"\n{3,}", "\n\n", body).strip()

CTX_MAX_CHARS = 300


def clean_ctx_line(ctx: str) -> str:
    """Clean the truncated lead-in line: markup, footnote markers, runaway length."""
    ctx = clean_body(ctx)
    ctx = re.sub(r"\[\d{1,4}\]", "", ctx)  # footnote markers like [103]
    ctx = re.sub(r"\s+", " ", ctx).strip()
    return ctx[:CTX_MAX_CHARS]


def drop_duplicate_instruments(df: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Drop instruments sharing (source_url, title). Keep the copy with the most chunks."""
    inst = df.groupby("act_id", as_index=False).agg(
        title=("title", "first"), source_url=("source_url", "first"), n=("chunk_id", "size")
    )
    has_url = inst["source_url"].fillna("").astype(str).str.strip() != ""
    cand = inst[has_url].sort_values(["n", "act_id"], ascending=[False, True])
    drop_ids = cand.loc[cand.duplicated(["source_url", "title"], keep="first"), "act_id"].tolist()
    return df[~df["act_id"].isin(drop_ids)].copy(), drop_ids


def clean_regulator(raw: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Return (clean_df, report). The original `text` column is kept for rebuilding variants."""
    report = {"raw_instruments": raw["act_id"].nunique(), "raw_chunks": len(raw)}

    df, dropped = drop_duplicate_instruments(raw)
    report["dropped_duplicate_instruments"] = dropped

    parts = pd.DataFrame(
        [split_header_body(t) for t in df["text"]],
        columns=["act_line", "ctx_line", "body_raw"],
        index=df.index,
    )
    df = pd.concat([df, parts], axis=1)
    df["body"] = df["body_raw"].map(clean_body)
    df = df.drop(columns="body_raw")
    df["ctx_line"] = df["ctx_line"].map(clean_ctx_line)

    year = pd.to_numeric(df["year"], errors="coerce")
    df["year"] = year.where(year.between(YEAR_MIN, YEAR_MAX)).astype("Int64")

    df["updated_as_on"] = pd.to_datetime(
        df["act_line"].str.extract(_UPDATED_AS_ON)[0], format="%B %d, %Y", errors="coerce"
    )
    ref = df["act_line"].str.extract(_ACT_REF, flags=re.IGNORECASE)
    df["circular_ref"], df["ref_year"] = ref[0], pd.to_numeric(ref[1], errors="coerce").astype("Int64")

    report |= {
        "clean_instruments": df["act_id"].nunique(),
        "clean_chunks": len(df),
        "header_parsed_pct": round((df["act_line"] != "").mean() * 100, 2),
        "ctx_line_pct": round((df["ctx_line"] != "").mean() * 100, 2),
        "updated_as_on_pct": round(df["updated_as_on"].notna().mean() * 100, 2),
        "circular_ref_pct": round(df["circular_ref"].notna().mean() * 100, 2),
        "year_missing_pct": round(df["year"].isna().mean() * 100, 2),
    }
    return df.reset_index(drop=True), report