PACKAGES=core data retrieval ingestion prompts
PKG_ROOT=../../packages

# Native wheels (pymupdf, lxml, python-docx, openpyxl) must match the Lambda's
# runtime, not the build host. Production is arm64; on a Mac a plain uv sync
# installs Mach-O binaries and on an x86_64 CI runner it installs x86_64 wheels,
# both of which fail to import in the arm64 Lambda. Override DEP_PLATFORM for an
# x86_64 local Floci stack if needed.
DEP_PLATFORM ?= aarch64-manylinux_2_28
LAMBDA_PYTHON ?= 3.14

package:
	rm -rf dist
	mkdir -p dist
	cp handler.py dist/
	@if [ -d src ]; then cp -R src dist/; fi
	@# The worker uploads train/ to S3 as the SageMaker submit-directory tarball
	@# (Hugging Face DLC contract), so the source must ship inside the Lambda zip.
	cp -R train dist/train
	for p in $(PACKAGES); do cp -R "$(PKG_ROOT)/$$p" "dist/$$p"; done
	# Install Python dependencies resolved for the Lambda's platform.
	if [ -f pyproject.toml ]; then \
		uv export --project . --no-dev --format requirements-txt --no-hashes --no-emit-project -o .requirements.txt --quiet || { echo "uv export failed - dependencies were not resolved" >&2; exit 1; }; \
		uv pip install --target dist --python-platform $(DEP_PLATFORM) --python-version $(LAMBDA_PYTHON) -r .requirements.txt --quiet || { echo "uv pip install failed - dependencies were not installed" >&2; exit 1; }; \
		rm -f .requirements.txt; \
		rm -rf dist/bin dist/*.pth dist/INSTALLER dist/_virtualenv.py; \
	fi
	@# The worker imports the shared document extractors during Prepare; verify
	@# their native wheels are actually in the bundle, not only the Python code.
	@test -d dist/pymupdf || test -d dist/fitz || { echo "pymupdf missing from the zip — Prepare cannot read PDFs" >&2; exit 1; }
	@test -d dist/docx || { echo "python-docx missing from the zip — Prepare cannot read DOCX" >&2; exit 1; }
	@test -d dist/openpyxl || { echo "openpyxl missing from the zip — Prepare cannot read XLSX" >&2; exit 1; }
	@test -f dist/train/train.py || { echo "train/train.py missing from the zip — SageMaker has no submit script" >&2; exit 1; }
	@bad="$$(find dist \( -name '*darwin*.so' -o -name '*.dylib' -o -name '*x86_64*linux*.so' \) -print | head -5)"; \
	[ -z "$$bad" ] || { echo "host-platform wheels in the zip — expected $(DEP_PLATFORM):" >&2; echo "$$bad" >&2; exit 1; }
	find dist -type d -name __pycache__ -prune -exec rm -rf {} +
	@# Keep .dist-info (minus RECORD): libraries read their own version metadata
	@# at import time, and stripping it broke production packaging elsewhere.
	find dist -type d -name "*.dist-info" -exec rm -f {}/RECORD {}/RECORD.jws \;
	find dist -type d -name tests -prune -exec rm -rf {} +
	cd dist && zip -qXr function.zip .

# Unit tests live in ./tests (stdlib unittest). No-op when the app has none.
test:
	@if [ -d tests ]; then PYTHONPATH="$(PKG_ROOT):." uv run --project . --python $(LAMBDA_PYTHON) python -m unittest discover -s tests -t tests -v; else echo "no unit tests for $(notdir $(CURDIR))"; fi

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
