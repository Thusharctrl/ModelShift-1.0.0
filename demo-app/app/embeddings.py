"""A tiny deterministic stand-in for a text embedding service."""


def embed_text(text: str, dimensions: int = 8) -> tuple[float, ...]:
    """Produce a stable toy vector without depending on an embedding model."""
    if not text.strip():
        raise ValueError("text must not be empty")
    if dimensions < 1:
        raise ValueError("dimensions must be positive")

    values = [0] * dimensions
    for index, character in enumerate(text.lower()):
        values[index % dimensions] = (values[index % dimensions] + ord(character)) % 997
    return tuple(value / 997 for value in values)
