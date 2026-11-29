"""Fixture: strings that must not be reported as model dependencies."""

CHATTER = "gpt-4 is a family of models; claude-3 is a different family."


def describe() -> None:
    print("model catalogue: gpt-3.5-turbo appears in prose only")


# model: "gpt-4" in a comment must not be reported either.
