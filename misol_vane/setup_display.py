"""Plain-text progress indicators for interactive setup terminals."""


def _is_terminal(out) -> bool:
    return bool(getattr(out, "isatty", lambda: False)())


def heading(out, number: int, title: str, total: int = 5) -> None:
    if _is_terminal(out):
        out.write(f"\n== Step {number} of {total}: {title} ==\n\n")
        out.flush()


def progress(out, label: str, completed: int, total: int) -> None:
    if _is_terminal(out):
        width = 16
        filled = width * completed // total
        percent = 100 * completed // total
        bar = "#" * filled + "-" * (width - filled)
        out.write(f"  {label} [{bar}] {completed}/{total} ({percent}%)\n")
        out.flush()


def status(out, message: str) -> None:
    if _is_terminal(out):
        out.write(f"  [OK] {message}\n")
        out.flush()


def error_hint(out, err, message: str) -> None:
    if _is_terminal(out):
        err.write(f"  Next step: {message}\n")
