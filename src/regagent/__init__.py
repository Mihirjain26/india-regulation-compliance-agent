"""India Regulatory Temporal & Entity-Aware KYC Agent package."""


def main() -> None:
    """Launch the FastAPI compliance server (`regagent` CLI entrypoint)."""
    from regagent.api.app import main as api_main

    api_main()

