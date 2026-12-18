.PHONY: install dev_install check test
install:
	python -m pip install -r requirements.txt

dev_install: install
	python -m pip install -r dev-requirements.txt

check:
	python -m ruff check module utils tests tools ci media_downloader.py setup.py

test:
	python ci/verify.py test $(if $(WHEELHOUSE),--wheelhouse "$(WHEELHOUSE)")
