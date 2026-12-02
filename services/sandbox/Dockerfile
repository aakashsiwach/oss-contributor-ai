FROM python:3.12-slim

RUN groupadd -g 65532 sandbox && useradd -u 65532 -g sandbox -m sandbox
USER 65532:65532
WORKDIR /workspace

CMD ["python", "--version"]
