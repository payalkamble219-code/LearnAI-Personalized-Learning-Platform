"""Display formatting helpers."""


def fmt_marks(value) -> str:
    """Render a marks value without trailing decimal zeros.

    ``10.0`` -> ``"10"``, ``7.5`` -> ``"7.5"``, ``None`` -> ``"0"``.
    Genuine fractional marks are preserved.
    """
    if value is None:
        return "0"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if number.is_integer():
        return str(int(number))
    return f"{number:g}"
