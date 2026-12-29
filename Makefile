install:
	pip install -r requirements.txt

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
	CHROMA_PERSIST_DIR=./data/chroma_eval python -m src.evaluation.trust_eval run

trust-gate:
	python -m src.evaluation.trust_eval check-qual && python -m src.evaluation.trust_eval gate

.PHONY: install run-api run-ui test lint eval benchmark product-eval eval-dataset trust-eval trust-gate