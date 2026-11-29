from dataclasses import dataclass


@dataclass(frozen=True)
class Product:
    sku: str
    title: str


def tokenize(text: str) -> list[str]:
    return [t for t in text.lower().split() if t]


def search(products: list[Product], query: str) -> list[Product]:
    """Products whose title contains every query token, in input order."""
    tokens = tokenize(query)
    return [p for p in products if all(t in tokenize(p.title) for t in tokens)]
