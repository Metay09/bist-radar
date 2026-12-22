from pathlib import Path


def test_production_compose_never_uses_fixture_environment() -> None:
    compose = (Path(__file__).parents[2] / "docker-compose.yml").read_text(encoding="utf-8")
    assert compose.count("DATA_ENVIRONMENT: research") == 3
    assert "DATA_ENVIRONMENT: fixture" not in compose
