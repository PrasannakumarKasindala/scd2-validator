FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[yaml]"
RUN useradd --create-home scd2
USER scd2
ENTRYPOINT ["scd2-validate"]
CMD ["--help"]
