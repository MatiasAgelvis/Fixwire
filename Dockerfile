# syntax=docker/dockerfile:1

# --- build ---------------------------------------------------------------
FROM ghcr.io/astral-sh/uv:python3.11-bookworm-slim AS build

WORKDIR /src
COPY pyproject.toml README.md ./
COPY src ./src

# Install the project and its runtime dependencies into a directory the
# runtime image can copy. Using ``--target`` instead of a virtualenv keeps
# the image free of a Python path that only exists in the builder.
RUN uv pip install --target /opt/fixwire .

# --- runtime -------------------------------------------------------------
FROM gcr.io/distroless/python3-debian12:nonroot

COPY --from=build /opt/fixwire /opt/fixwire
ENV PYTHONPATH=/opt/fixwire
WORKDIR /app

EXPOSE 9876 8080

# Distroless has no shell and no curl. The probe is the CLI itself, and it
# answers in the same network namespace the container runs in.
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 CMD ["/usr/bin/python3", "-m", "fixwire", "healthcheck", "--config", "/etc/fixwire/fixwire.toml"]

ENTRYPOINT ["/usr/bin/python3", "-m", "fixwire"]
CMD ["serve", "--config", "/etc/fixwire/fixwire.toml"]
