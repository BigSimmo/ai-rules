"""In-memory preflight for exact legacy key searches. Never reads or writes pages."""


def unique_page(candidates, *, project, key, complete):
    """Return one unambiguous page ID or None. Include every search hit, across pages."""
    if complete is not True or not all(isinstance(s, str) and s.strip() for s in (key, project)):
        return None
    selected = None
    for row in candidates:
        if not isinstance(row, dict) or row.get("project") != project or row.get("key") != key:
            return None
        page = row.get("page_id")
        if not isinstance(page, str) or not page.strip() or page != page.strip():
            return None
        if selected is not None and page != selected:
            return None
        selected = page
    return selected
