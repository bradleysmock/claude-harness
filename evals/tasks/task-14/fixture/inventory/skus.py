def normalize_sku(raw: str) -> str:
    """Canonical SKU: upper case, no spaces or hyphens, leading zeros kept."""
    return raw.replace("-", "").replace(" ", "").upper()
