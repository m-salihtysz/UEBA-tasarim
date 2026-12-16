FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir hatchling
COPY pyproject.toml README.md ./
COPY src ./src
COPY config ./config
RUN pip install --no-cache-dir ".[api]"
EXPOSE 8000
CMD ["uvicorn", "ueba.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
