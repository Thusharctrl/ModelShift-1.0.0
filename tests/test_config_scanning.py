"""JSON, YAML, TOML and example-env parsing."""

from __future__ import annotations

from modelshift.configfiles import (
    scan_config,
    scan_env_example,
    scan_json,
    scan_toml,
    scan_yaml,
)
from modelshift.models import Provider, ReviewState


def test_json_model_key_line():
    text = '{\n  "llm": {\n    "model": "gpt-4o"\n  }\n}\n'
    findings, notices = scan_json(text, "config/app.json")
    assert notices == []
    assert len(findings) == 1
    assert findings[0].model_id == "gpt-4o"
    assert findings[0].provider is Provider.openai
    assert findings[0].detection_type == "config_key"
    assert findings[0].line == 3


def test_yaml_nested_key_and_provider_inference():
    text = "provider: openai\nmodel: gpt-3.5-turbo\nfallback:\n  model_name: claude-3-5-sonnet-20241022\n"
    findings, _ = scan_yaml(text, "config/settings.yaml")
    assert {(finding.line, finding.model_id) for finding in findings} == {
        (2, "gpt-3.5-turbo"),
        (4, "claude-3-5-sonnet-20241022"),
    }
    providers = {finding.model_id: finding.provider for finding in findings}
    assert providers["claude-3-5-sonnet-20241022"] is Provider.anthropic


def test_toml_engine_key():
    text = '[llm]\nmodel_name = "gemini-1.5-pro"\n\n[deployment]\nengine = "gemini-1.5-pro"\n'
    findings, _ = scan_toml(text, "config/service.toml")
    assert [finding.line for finding in findings] == [2, 5]
    assert all(finding.provider is Provider.google for finding in findings)


def test_deployment_label_without_provider_is_not_reported():
    findings, _ = scan_yaml("deployment: prod-support\n", "config/app.yaml")
    assert findings == []


def test_azure_deployment_label_is_a_review_candidate():
    text = "azure:\n  deployment: support-bot-prod\n"
    findings, _ = scan_yaml(text, "config/azure.yaml")
    assert len(findings) == 1
    assert findings[0].provider is Provider.azure_openai
    assert findings[0].review_state is ReviewState.review_candidate
    assert findings[0].model_id is None


def test_non_string_model_values_are_ignored():
    findings, _ = scan_yaml("model: 4\n", "config/weird.yaml")
    assert findings == []


def test_invalid_documents_report_a_notice():
    findings, notices = scan_json('{"model": "gpt-4o",}', "config/broken.json")
    assert findings == []
    assert notices and "invalid JSON" in notices[0]
    findings, notices = scan_yaml("model: [unclosed\n", "config/broken.yaml")
    assert findings == []
    assert notices and "invalid YAML" in notices[0]
    findings, notices = scan_toml("model = \n", "config/broken.toml")
    assert findings == []
    assert notices and "invalid TOML" in notices[0]


def test_env_example_detects_model_keys_only():
    text = (
        "# comment\n"
        "OPENAI_API_KEY=sk-abcdef0123456789\n"
        "OPENAI_MODEL=gpt-4o\n"
        "AZURE_OPENAI_DEPLOYMENT=support-bot-prod\n"
    )
    findings, _ = scan_env_example(text, ".env.example")
    assert [finding.line for finding in findings] == [3, 4]
    assert findings[0].model_id == "gpt-4o"
    assert findings[0].detection_type == "env_example"
    assert findings[1].provider is Provider.azure_openai
    assert findings[1].review_state is ReviewState.review_candidate


def test_env_example_placeholders_are_skipped():
    text = "OPENAI_MODEL=${OPENAI_MODEL}\nGEMINI_MODEL=<your-model>\nANTHROPIC_MODEL=changeme\n"
    findings, _ = scan_env_example(text, ".env.example")
    assert findings == []


def test_scan_config_dispatches_by_kind():
    for kind, text in (
        ("json", '{"model": "gpt-4o"}'),
        ("yaml", "model: gpt-4o\n"),
        ("toml", 'model = "gpt-4o"\n'),
        ("env", "OPENAI_MODEL=gpt-4o\n"),
    ):
        findings, _ = scan_config(text, f"config/file.{kind}", kind)
        assert findings and findings[0].model_id == "gpt-4o", kind
