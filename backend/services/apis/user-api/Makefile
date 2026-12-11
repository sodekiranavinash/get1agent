PACKAGES=core data retrieval prompts
# Resolved from the Makefile's own location, because `make -C <dir>` leaves
# CURDIR at the invocation directory — a relative ../../../packages breaks there.
USER_API_DIR:=$(realpath $(CURDIR)/$(dir $(lastword $(MAKEFILE_LIST))))
PKG_ROOT:=$(USER_API_DIR)/../../../packages

# The Lambda is **arm64 / python3.14** (backend/registry.json), while the build
# host need not be: CI runs x86_64 Linux and a developer's Mac is arm64-darwin.
# The evaluation lab pulls RAGAS, which drags in native wheels (pydantic-core,
# numpy, tiktoken, regex, pillow, aiohttp, charset-normalizer, multidict, yarl,
# frozenlist, …). A plain `uv sync` copies *host* wheels — `*-darwin.so` on a
# Mac, `*-x86_64-linux-gnu.so` on the runner — and those fail to import inside
# the Lambda, so dependencies are resolved for the Lambda's own platform. The
# `ingestion-extract` app installs its pymupdf wheels the same way.
LAMBDA_PLATFORM := aarch64-manylinux_2_28
LAMBDA_PYTHON := 3.14

# RAGAS declares a large optional stack that its metric code paths never import
# for single-sample scoring. Bundling it would cost ~40 MB unzipped and a big
# chunk of the 50 MB zip ceiling for nothing — and `scikit-network` has no
# arm64/Linux wheel for 3.14, so installing it at all means a source build. The
# export is filtered before install, and the directories are removed again after
# (belt and braces). The `datasets` import is stood in for at run time by
# `src/evals/ragas_metrics._install_datasets_shim`.
#
# `PIL`/`pillow.libs` are reachable only from RAGAS' multi-modal faithfulness
# helpers, `networkx` only from a graph metric, and `pygments` only from `rich`'s
# syntax highlighting. None is imported by the single-turn metrics the lab
# builds (verified by scoring a case with each removed); together they are ~9 MB
# of the zip, and the zip has a hard 50 MB ceiling.
RAGAS_TRIM_RE := ^(datasets|pyarrow|pandas|scipy|scikit-network|sknetwork|sqlalchemy|langchain|langchain-classic|langchain-community|langgraph|jinja2|ormsgpack|huggingface-hub|hf-xet|multiprocess|dill|fsspec|filelock|zstandard|pillow|networkx|pygments)([=<>!]|$$)
RAGAS_TRIM=datasets pyarrow pandas scipy scikit_network sknetwork sqlalchemy \
	langchain langchain_classic langchain_community langgraph jinja2 ormsgpack \
	huggingface_hub hf_xet multiprocess dill fsspec filelock zstandard \
	pillow PIL networkx pygments

# Resolved host-platform, used by `test` only: the unit suite runs on the build
# machine, so it wants host wheels — the zip below deliberately does not.
sync-deps:
	uv sync --project . --quiet --python $(LAMBDA_PYTHON) \
		|| { echo "uv sync failed — dependencies were not installed" >&2; exit 1; }

package:
	rm -rf dist
	mkdir -p dist/unpacked
	cp handler.py dist/unpacked/
	@if [ -d src ]; then cp -R src dist/unpacked/; fi
	rm -rf dist/unpacked/src/__pycache__
	for p in $(PACKAGES); do cp -R "$(PKG_ROOT)/$$p" "dist/unpacked/$$p"; done
	@# The AI Assistant eval set belongs to that service (it is generated there),
	@# so it is copied, not duplicated: one committed source, bundled where the
	@# worker that scores it runs.
	cp "$(PKG_ROOT)/../ai-assistant/tools/eval/ai-assistant-eval.jsonl" \
		dist/unpacked/ai_assistant_eval.jsonl
	uv export --project . --no-dev --format requirements-txt --no-hashes --no-emit-project -o dist/requirements.txt --quiet \
		|| { echo "uv export failed — dependencies were not resolved" >&2; exit 1; }
	grep -viE '$(RAGAS_TRIM_RE)' dist/requirements.txt > dist/requirements-trimmed.txt \
		|| { echo "filtering the RAGAS bundle failed" >&2; exit 1; }
	@# `--no-deps`: the exported file is already the fully resolved set, and
	@# without it uv would re-resolve each root and pull the trimmed packages
	@# back in (scikit-network, langchain, datasets, …).
	uv pip install --no-deps --target dist/unpacked --python-platform $(LAMBDA_PLATFORM) --python-version $(LAMBDA_PYTHON) -r dist/requirements-trimmed.txt --quiet \
		|| { echo "uv pip install failed — dependencies were not installed" >&2; exit 1; }
	rm -f dist/requirements.txt dist/requirements-trimmed.txt
	@for x in $(RAGAS_TRIM); do rm -rf "dist/unpacked/$$x" "dist/unpacked/$$x"-*.dist-info; done
	rm -rf dist/unpacked/bin dist/unpacked/*.pth dist/unpacked/INSTALLER dist/unpacked/_virtualenv.py
	@# Import-time proof that the bundle is complete: the evaluation lab needs
	@# RAGAS + the Bedrock LangChain wrappers, and `redis` backs the exact cache,
	@# the semantic cache and the limiter — a zip missing any of them still
	@# deploys and only fails on the first scoring run.
	@for mod in ragas langchain_aws langchain_core openai instructor appdirs redis; do \
		[ -e "dist/unpacked/$$mod" ] || [ -e "dist/unpacked/$$mod.py" ] || { echo "$$mod missing from the zip — dependencies were not bundled" >&2; exit 1; }; \
	done
	@# ...and the AI Assistant eval set, which the admin evaluation runs.
	@[ -s dist/unpacked/ai_assistant_eval.jsonl ] || { echo "ai_assistant_eval.jsonl missing from the zip" >&2; exit 1; }
	@# ...and every native module has to be the Lambda's, or the breakage only
	@# shows up on the first invocation, after the apply has already gone green.
	@bad="$$(find dist/unpacked \( -name '*darwin*.so' -o -name '*.dylib' -o -name '*x86_64*linux*.so' \) -print | head -5)"; \
	[ -z "$$bad" ] || { echo "host-platform wheels in the zip — expected $(LAMBDA_PLATFORM):" >&2; echo "$$bad" >&2; exit 1; }
	@# A build stamp, so no two builds are byte-identical and Terraform's
	@# `source_code_hash` can never plan "no change" over changed code.
	@printf '{"commit":"%s","builtAt":"%s"}\n' \
		"$$(git rev-parse --short HEAD 2>/dev/null || echo unknown)" \
		"$$(date -u +%Y-%m-%dT%H:%M:%SZ)" > dist/unpacked/build-info.json
	@# Keep the unpacked copy as `dist/pkg/`, which is also the zip's source —
	@# this is the contract Floci's provisioning and the infra workflow expect.
	mv dist/unpacked dist/pkg
	@# Keep every `.dist-info` directory (minus the file list): packages resolve
	@# their own version with `importlib.metadata.version(...)` at import time —
	@# `httpx2/__version__.py` does exactly that, and RAGAS reaches it through
	@# `langchain_openai` → `openai`. Stripping the metadata entirely made the
	@# whole RAGAS import fail in the packaged Lambda with
	@# `PackageNotFoundError: httpx2`, which no host test could see because a
	@# venv always has it. `RECORD` is the only large file and metadata never
	@# reads it.
	find dist/pkg -type d -name __pycache__ -prune -exec rm -rf {} +
	find dist/pkg -type d -name "*.dist-info" -exec rm -f {}/RECORD {}/RECORD.jws \;
	find dist/pkg -type d -name tests -prune -exec rm -rf {} +
	@# The metadata has to survive, or RAGAS dies on import in the Lambda.
	@ls -d dist/pkg/httpx2-*.dist-info >/dev/null 2>&1 || { echo "httpx2 metadata missing — RAGAS would fail to import" >&2; exit 1; }
	cd dist/pkg && zip -qXr ../function.zip .
	@echo "user-api zip: $$(du -h dist/function.zip | cut -f1) (unzipped $$(du -sh dist/pkg | cut -f1))"

# Unit tests live in ./tests (stdlib unittest). No-op when the app has none.
test: sync-deps
	@if [ -d tests ]; then PYTHONPATH="$(PKG_ROOT):$(USER_API_DIR):." .venv/bin/python -m unittest discover -s tests -t tests -v; else echo "no unit tests for $(notdir $(CURDIR))"; fi

clean:
	rm -rf dist .venv

# Check if source files are newer than package
check-rebuild:
	@if [ -f dist/function.zip ]; then \
		latest_src="$$(find . -name "*.py" -o -name "*.js" -o -name "*.mjs" -o -name "Makefile" -o -name "pyproject.toml" 2>/dev/null | xargs ls -1t 2>/dev/null | head -1)"; \
		if [ -n "$$latest_src" ] && [ "$$latest_src" -nt dist/function.zip ]; then \
			echo "Source files newer than package in $(basename $(PWD))"; \
			exit 0; \
		else \
			exit 1; \
		fi; \
	else \
		echo "No package found in $(basename $(PWD))"; \
		exit 0; \
	fi
