ARG A2N_IMAGE=a2n-table-base
FROM ${A2N_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m pip install --retries 3 --timeout 40 --no-cache-dir --only-binary=:all: \
        "markitdown==0.1.10" "mcp==2.3.0" "uvicorn==0.58.0" && \
    python -m pip install --no-deps --no-cache-dir --only-binary=:all: "markitdown-mcp==0.0.1a9" && \
    python -c "from markitdown_mcp.__main__ import main; import a2n_sdk.version as v; print(v.__version__)"
WORKDIR /work
COPY examples/table_markdown/agent.py examples/table_markdown/trial.py examples/table_markdown/compare.py ./
USER 65534:65534
CMD ["python", "-u", "compare.py", "--execute", "--reference"]
