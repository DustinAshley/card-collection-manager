"""Builders for card file contents used across the tests."""


def card(name, number=None, collection=(), **details):
    """A card file's contents. Each collection item is a dict (see copy())."""
    data = {"Name": name, "Collection": list(collection), "Details": dict(details)}
    if number is not None:
        data["Details"]["number"] = str(number)
    return data


def copy(quantity=1, version="Normal", language="English", condition="Near Mint", **extra):
    """One Collection entry. Quantities are strings, as in the real files."""
    return {"quantity": str(quantity), "version": version, "language": language,
            "condition": condition, **extra}
