from importlib.metadata import distribution

import canon


def test_typed_distribution() -> None:
    package = distribution("canon-app")
    assert package.metadata["Name"] == "canon-app"
    assert canon.__name__ == "canon"
