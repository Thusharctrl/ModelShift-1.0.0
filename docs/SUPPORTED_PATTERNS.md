# Supported detection matrix

This is the complete list of what ModelShift may report. It is implemented in
`src/modelshift/patterns.py` and `src/modelshift/scanner.py`, and mirrored by fixtures and
tests. Anything outside this matrix is out of scope for the MVP; unknown references are
reported as skipped or unresolved rather than guessed.

## Files

| Kind | Extensions | Parser |
| --- | --- | --- |
| Python | `.py` | `ast` plus `tokenize` |
| JSON | `.json` | `json` |
| YAML | `.yaml`, `.yml` | `yaml.safe_load_all` |
| TOML | `.toml` | `tomllib` |
| Example env | `.env.example`, `*.env.example`, `.env.sample`, `.env.template`, `example.env` | line parser |

Everything else is counted as `unsupported file type` and listed in the report.

Skipped without being decoded: `.env`, `.env.*` (except examples), `*.pem`, `*.key`,
`*.p12`, `*.pfx`, `*.jks`, `.npmrc`, `.netrc`, `id_rsa`, `id_dsa`, `id_ecdsa`,
`id_ed25519`, `credentials.json`, and `*secret*.{json,yaml,yml,toml,txt}`.

Skipped directories: `.git`, `.hg`, `.svn`, `__pycache__`, `.venv`, `venv`, `env`, `ENV`,
`node_modules`, `vendor`, `dist`, `build`, `.mypy_cache`, `.pytest_cache`, `.ruff_cache`,
`.tox`, `.eggs`, `htmlcov`, `.modelshift`, `site-packages`, `.idea`, `.vscode`.

Additional rules: files over `scan.max_file_bytes` (2 MB default) and binary or
undecodable files are skipped with a counted reason. Symlinks are not followed.

## Model identifiers

A value is treated as a model ID only when it matches one of these anchored patterns
(case-insensitive, 2–80 characters allowed, optional `models/` prefix normalised away):

| Provider | Pattern |
| --- | --- |
| OpenAI | `gpt-<0-9>…`, `gpt-<letter>…`, `o1`/`o3`/`o4` (optional suffix), `chatgpt-…`, `text-davinci-003`, `curie/babbage/ada-…`, `davinci-…`, `text-embedding-…`, `text-moderation-…`, `omni-moderation-…`, `dall-e-<n>`, `whisper-<n>`, `tts-<n>` |
| Anthropic | `claude-…` |
| Google | `gemini-…`, `gemma-…`, `text-bison`, `chat-bison`, `code-bison`, `text-unicorn`, optional `models/` prefix |

Anything else that occupies a model-named key (for example an Azure deployment label) is
reported as a **review candidate** with `model_id: null` — never as a confirmed model.

## Python patterns

| Pattern | Detection type | Confidence | Review state |
| --- | --- | --- | --- |
| Keyword argument named `model`, `model_name`, `model_id`, `llm_model`, `default_model`, `model_deployment`, `deployment_name`, `deployment`, `engine` with a literal model ID | `sdk_call` | high | confirmed |
| Same keyword with a literal that is not a model ID but whose call is an OpenAI/Azure/Anthropic/Google client, or whose value names a known family | `sdk_call` | medium | review candidate |
| First positional argument of `GenerativeModel(...)` / `ChatCompletion(...)` with a literal model ID | `positional_model_arg` | high | confirmed |
| Module-level or local assignment to a model-ish name (`MODEL`, `*_MODEL`, `*_MODEL_NAME`, `MODEL_*`, `DEPLOYMENT`, `ENGINE`) with a literal model ID | `model_constant` | high | confirmed |
| Same assignment with a non-model literal on a model-ish name | `model_constant` | medium | review candidate |
| Dict literal with a model key and literal value, e.g. `{"model": "gpt-4o"}` | `config_key` | high | confirmed |
| Function parameter default on a model-ish parameter, e.g. `def run(model="gpt-4")` | `model_constant` | high | confirmed |
| Model-ID string literal in a model-ish context that the AST passes did not claim (e.g. `settings["model"] = "gpt-4o-mini"`) | `string_literal` | medium | confirmed |
| Dynamic expression in a model key (`os.getenv(...)`, attribute, f-string, subscript) | `sdk_call` / `model_constant` | low | unresolved |
| Literal model ID nested inside that dynamic expression (e.g. a `getenv` default) | `model_constant` | low | review candidate |

Comments and docstrings are not scanned. Strings are only considered in a model context:
the line must contain a model word and the literal must follow `=` or `:`.

Provider inference order for a call: an `azure` token in the call target →
known SDK root (`openai`, `anthropic`, `claude`, `google`, `genai`, `vertexai`, `gemini`) →
a tracked client binding (`client = OpenAI()`) → the model-ID pattern → `unknown`.

## Configuration patterns

| Source | Rule | Detection type |
| --- | --- | --- |
| JSON/YAML/TOML | String value under a model key (same list as above) | `config_key` |
| JSON/YAML/TOML | Non-string values are ignored | – |
| Env example | Key matching `MODEL`, `MODEL_NAME`, `LLM_MODEL`, `DEPLOYMENT`, `ENGINE` with a non-placeholder value | `env_example` |

Provider inference for configuration: key path (e.g. `azure.deployment`), then the value
pattern, then `unknown`. A `deployment`/`engine` value with no provider evidence and no
known model family is **not** reported, so unrelated keys such as `deployment: prod-support`
or SQLAlchemy `engine` values do not create noise.

`MODELSHIFT`-style placeholders (`${VAR}`, `<your-model>`, `changeme`, `todo`, `none`) are
skipped in env examples. Line numbers for structured configs are located by scanning for
the key (best effort; structured parsers do not expose positions).

## False-positive policy

- A model ID alone is not a dependency. The value must sit in a model-ish position.
- A near-miss against the registry (similar string, different ID) is shown as a
  review-only suggestion and never raises a retirement alert.
- A value that matches no model-ID pattern stays a review candidate with `model_id: null`
  and is excluded from lifecycle matching.
- A reference that cannot be resolved statically is listed as unresolved; the tool does not
  guess the runtime value.

## Adding a pattern

1. Add the value pattern or key to `src/modelshift/patterns.py`.
2. Add a positive and a negative fixture (fixtures are the specification).
3. Add or update a test in `tests/test_scanner.py` or `tests/test_config_scanning.py`.
4. Regenerate the sample ground truth: `python scripts/derive_expected_findings.py`, and
   review the diff — a change means detection behaviour changed.
