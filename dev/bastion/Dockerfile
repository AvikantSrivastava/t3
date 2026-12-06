FROM alpine:3

RUN apk add --no-cache bash curl jq

COPY t3-cluster /usr/local/bin/t3-cluster

CMD ["tail", "-f", "/dev/null"]
