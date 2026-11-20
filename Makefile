PYTHON ?= python
# A PublicDataToolkit checkout. Or `pip install -e $(PDT)` and run `pdt check`.
PDT ?= ../PublicDataToolkit
# Data jobs run under a memory cap (PublicDataToolkit's board, working rules).
CAP ?= systemd-run --user --scope -p MemoryMax=6G -p MemorySwapMax=0 --quiet

.PHONY: download data build views check

## Fetch the sources into data/raw. Read the terms (dataset.yaml) first, then: make download ARGS=--accept-terms
download:
	PYTHONPATH=$(PDT)/lib $(PYTHON) scripts/download.py $(ARGS)

## Write the common-format parquet files in data/processed (the data release)
data:
	$(CAP) env PYTHONPATH=$(PDT)/lib $(PYTHON) scripts/build_data.py

## Build records, links, histories and series from data/raw (build/report.md, build/links_report.md)
build:
	$(CAP) env PYTHONPATH=$(PDT)/lib $(PYTHON) build/build_records.py
	PYTHONPATH=$(PDT)/lib $(PYTHON) build/build_links.py
	PYTHONPATH=$(PDT)/lib $(PYTHON) build/build_histories.py
	PYTHONPATH=$(PDT)/lib $(PYTHON) build/build_series.py

## Generate agent/, docs/ and export/ from the records (pdt views)
views:
	PYTHONPATH=$(PDT)/lib $(PYTHON) -m pdt views .

## Check the repo against the PublicDataToolkit standard (pdt check)
check:
	$(CAP) env PYTHONPATH=$(PDT)/lib $(PYTHON) -m pdt check .
