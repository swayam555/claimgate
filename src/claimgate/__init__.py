"""Claimgate: FNOL intake. A model (or the offline form reader) extracts the claim; fixed rules route it."""
__version__ = "0.1.0"


def main() -> None:
    from .app import main as serve
    serve()
