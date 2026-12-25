FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src/ src/
RUN pip install --no-cache-dir '.[postgres,demo]'
COPY examples/agent_executions.py examples/durable_agent_postgres.py examples/
COPY examples/durable_pods/app.py examples/durable_pods/graph_examples.py examples/durable_pods/
COPY examples/durable_viewer/api.py examples/durable_viewer/queries.py examples/durable_viewer/traces.py examples/durable_viewer/
USER 65534:65534
CMD ["python", "-m", "uvicorn", "examples.durable_pods.app:app", "--host", "0.0.0.0", "--port", "8000"]
