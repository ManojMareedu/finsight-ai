install:
	pip install -r requirements.txt

# Exact versions of every package for the Space's processor, from requirements.txt.
# Versions already in the lock are kept unless requirements.txt forces a change.
lock:
	uv pip compile requirements.txt --python-version 3.11.18 \
		--python-platform x86_64-unknown-linux-gnu --torch-backend cpu \
		--no-annotate --custom-compile-command "make lock" \
		-o requirements.lock > /dev/null
	printf '%s\n' '--extra-index-url https://download.pytorch.org/whl/cpu' | cat - requirements.lock > .lock.tmp
	mv .lock.tmp requirements.lock

run-api:
	uvicorn src.api.main:app --reload --host 0.0.0.0 --port 8000

run-ui:
	streamlit run src/ui/app.py

test:
	pytest tests/ -v

lint:
	ruff check src tests && black --check src tests && mypy src

eval:
	python -m src.evaluation.ragas_eval

benchmark:
	python -m src.evaluation.benchmark

product-eval:
	python -m src.evaluation.report_eval

eval-dataset:
	python -m src.evaluation.dataset check

# 50-question 10-K trust set: RAGAS (4 metrics) + retrieval + Langfuse ops stats
trust-eval:
	CHROMA_PERSIST_DIR=./data/chroma_eval_sections python -m src.evaluation.trust_eval run

retrieval-bench:
	python -m src.evaluation.retrieval_bench

trust-gate:
	python -m src.evaluation.trust_eval check-qual && python -m src.evaluation.trust_eval gate

.PHONY: install lock run-api run-ui test lint eval benchmark product-eval eval-dataset trust-eval retrieval-bench trust-gate