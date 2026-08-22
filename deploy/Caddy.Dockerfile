FROM caddy:2.10-alpine

RUN addgroup -S -g 10001 caddy-runtime \
    && adduser -S -D -H -u 10001 -G caddy-runtime caddy-runtime \
    && chown -R 10001:10001 /data /config

USER 10001:10001
