FROM python:3.11-slim
WORKDIR /app
# Build context should contain the sibling repositories (see README).
COPY tetravite-runtime /deps/tetravite-runtime
COPY tetravite-orchestrator /deps/tetravite-orchestrator
COPY tetravite-api /app
RUN pip install --no-cache-dir /deps/tetravite-runtime /deps/tetravite-orchestrator /app
EXPOSE 8000
CMD ["uvicorn","tetravite_api.main:app","--host","0.0.0.0","--port","8000"]
