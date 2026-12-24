FROM docker.io/grafana/alloy:v1.23.0@sha256:b209f37fad4426ba7ce4bc9911a5b4db3d369502543558845c7d3699fd48fb74

USER root

# The upstream image intentionally omits HTTP clients. Upgrade Ubuntu base
# packages for security patches and install only curl for Compose healthchecks.
RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends curl \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/*

COPY --chown=473:473 config.alloy /etc/alloy/config.alloy

USER 473:473

EXPOSE 12345

CMD ["run", "--server.http.listen-addr=0.0.0.0:12345", "--disable-reporting", "/etc/alloy/config.alloy"]
