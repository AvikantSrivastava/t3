FROM fedora:45

RUN dnf install -y bash curl jq python3 procps-ng iputils bind-utils iproute which \
    && dnf clean all

COPY t3-cluster /usr/local/bin/

CMD ["sleep", "infinity"]
