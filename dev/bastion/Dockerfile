FROM fedora:45

RUN dnf install -y bash curl jq python3 procps-ng iputils bind-utils iproute which \
    && dnf clean all

COPY t3-cluster blob-server /usr/local/bin/

# Dev blob store for KV-cache checkpoints
ENV BLOB_DIR=/var/lib/t3/blobs BLOB_PORT=8080
EXPOSE 8080
CMD ["blob-server"]
