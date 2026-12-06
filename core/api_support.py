from datetime import date


def page_options(params, *, default=50, maximum=100):
    try:
        offset = int(params.get("offset", 0))
        limit = int(params.get("limit", default))
    except (ValueError, TypeError):
        raise ValueError("Use whole numbers for limit and offset.") from None
    if not 0 <= offset <= 100000 or not 1 <= limit <= maximum:
        raise ValueError(f"Use a limit from 1 to {maximum} and an offset from 0 to 100000.")
    return offset, limit


def after_page(offset, limit, records):
    return offset + limit if len(records) > limit else None


def iso_day(value):
    if not isinstance(value, str) or len(value) != 10:
        raise ValueError("Use an ISO date in YYYY-MM-DD format.")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise ValueError("Use an ISO date in YYYY-MM-DD format.") from None
    if parsed.isoformat() != value:
        raise ValueError("Use an ISO date in YYYY-MM-DD format.")
    return parsed
