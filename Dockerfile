FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends openssl && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY server.py qr.py qti.py lti.py ./
COPY quizzes ./quizzes
COPY templates ./templates
COPY web ./web
ENV COPYTRAP_DATA=/data COPYTRAP_PORT=7410 COPYTRAP_CLOUD=1
VOLUME ["/data"]
EXPOSE 7410
CMD ["python3", "server.py", "--cloud"]
