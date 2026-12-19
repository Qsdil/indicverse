# Ollama for a computer without a GPU. The official image has large GPU libraries.
# Build: docker build -t jnana-ollama-cpu:0.40.24 - < docker/ollama-cpu.Dockerfile
FROM debian:trixie-slim AS build
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl zstd \
    && rm -rf /var/lib/apt/lists/*
SHELL ["/bin/bash", "-euo", "pipefail", "-c"]
ARG OLLAMA_VERSION=0.40.24
ARG OLLAMA_SHA256=0c19ca9dd31b1c942442ddbe2eb901a9961ee55d127e3d0828f34cb4beef2245
# Read the file as a stream. The disk gets only the program and the CPU libraries.
# If the SHA-256 is different, the step fails and Docker keeps no layer.
RUN mkdir /out && mkfifo /tmp/copy; \
    sha256sum </tmp/copy >/tmp/sum & \
    curl -fsSL "https://github.com/ollama/ollama/releases/download/v${OLLAMA_VERSION}/ollama-linux-amd64.tar.zst" \
      | tee /tmp/copy | zstd -dc \
      | tar -x -C /out --exclude='*cuda*' --exclude='*vulkan*' --exclude='*rocm*' --exclude='*mlx*'; \
    wait $!; \
    echo "${OLLAMA_SHA256}  -" | cmp - /tmp/sum

FROM debian:trixie-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /out/ /usr/
ENV OLLAMA_HOST=0.0.0.0:11434
EXPOSE 11434
ENTRYPOINT ["/usr/bin/ollama"]
CMD ["serve"]
