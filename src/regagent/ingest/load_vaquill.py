"""I/O only: download a Vaquill regulator parquet and return it untouched."""
from pathlib import Path

import pandas as pd
from huggingface_hub import hf_hub_download

REPO_ID = "vaquill/open-india-law"
REGULATOR_FILES = {"rbi": "in_rbi_regulations.parquet"}


def load_regulator_raw(regulator: str = "rbi", raw_dir: Path = Path("data/raw")) -> pd.DataFrame:
    """Download (cached by huggingface_hub) and read the raw regulator file."""
    try:
        filename = REGULATOR_FILES[regulator.lower()]
    except KeyError:
        raise ValueError(f"unknown regulator {regulator!r}; known: {sorted(REGULATOR_FILES)}") from None
    raw_dir.mkdir(parents=True, exist_ok=True)
    path = hf_hub_download(REPO_ID, filename, repo_type="dataset", local_dir=raw_dir)
    return pd.read_parquet(path)