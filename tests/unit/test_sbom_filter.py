"""The SBOM filter keeps packages and drops Syft's build-path entries."""

import importlib.util
from pathlib import Path


def _module():
    path = Path(__file__).resolve().parents[2] / "scripts" / "filter_sbom.py"
    spec = importlib.util.spec_from_file_location("filter_sbom", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestFilterFileComponents:
    def test_file_components_are_removed(self):
        # Arrange
        module = _module()
        data = {
            "components": [
                {"type": "library", "name": "fixwire"},
                {
                    "type": "file",
                    "name": (
                        "/tmp/release-smoke/lib/python3.11/site-packages/"
                        "x/METADATA"
                    ),
                },
                {"type": "library", "name": "pydantic"},
            ]
        }

        # Act
        removed = module.filter_file_components(data)

        # Assert
        assert removed == 1
        assert [c["name"] for c in data["components"]] == [
            "fixwire",
            "pydantic",
        ]

    def test_a_clean_sbom_is_unchanged(self):
        # Arrange
        module = _module()
        data = {"components": [{"type": "library", "name": "fixwire"}]}

        # Act
        removed = module.filter_file_components(data)

        # Assert
        assert removed == 0
        assert data["components"] == [{"type": "library", "name": "fixwire"}]

    def test_an_empty_inventory_is_tolerated(self):
        # Arrange
        module = _module()
        data: dict = {}

        # Act
        removed = module.filter_file_components(data)

        # Assert
        assert removed == 0
        assert data["components"] == []
