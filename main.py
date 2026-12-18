import sys

from app.commands.cli import main


def _configure_console_output() -> None:
    """Use UTF-8 for CLI output so real-world text is safe on Windows."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is None:
        return
    try:
        reconfigure(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        # Some embedded/test streams expose reconfigure but do not allow it.
        pass


if __name__ == "__main__":
    _configure_console_output()
    raise SystemExit(main())
